"""고정식·구간 무인교통단속카메라를 경로 위에 붙인다.

자료: data/cameras.csv ← scripts/fetch_cameras.py (경찰청 「전국무인교통단속카메라표준데이터」, 반기 갱신).
이동식 단속카메라는 공개 자료가 없어 다루지 않는다.

코드표는 포털에 공개되어 있지 않아 실제 값(설치 장소 글·제한속도)으로 뜻을 정했다(2026-11 자료 기준 추정):
  단속구분 1 과속 · 2 신호(대부분 과속 겸용) · 1+2 과속+신호 · 99 기타(대부분 구간단속) · 3 기타 · 4 불법주정차
  단속구간위치구분 1 구간 시점 · 2 구간 종점
불법주정차(4)와 기타(3)는 주행 안내와 관계없어 뺀다.

구간단속은 단속구간위치구분 외에 설치 장소 글의 '시점'·'종점'으로도 알아본다(고속도로 자료 상당수가 이렇게 적혀 있다).
경로를 따라 시점 뒤에 종점이 오는 쌍만 구간으로 안내한다 → 반대 방향 구간(종점이 먼저 나온다)은 저절로 빠진다.

진행 방향(점 카메라): 일반도로는 경로선 왼쪽으로 SIDE_LEFT_M보다 먼 카메라를 반대 차로 것으로 보고 뺀다(우측 통행).
고속도로는 경로선과 카메라 좌표가 어긋나(실측 왼쪽 15~29m) 옆 거리로 거르지 않는다 → 반대 방향 카메라가 가끔 함께 안내될 수 있다.
"""
from __future__ import annotations

import csv
import math
import re
from dataclasses import dataclass
from pathlib import Path

from . import geo

NEAR_M = 30.0  # 일반도로: 경로선에서 이보다 먼 카메라는 다른 길
NEAR_HW_M = 40.0  # 고속도로(차로가 넓고 좌표가 중앙분리대 쪽인 경우가 많다)
SIDE_LEFT_M = 5.0  # 일반도로에서 왼쪽(반대 차로 쪽)으로 이보다 멀면 반대 방향 카메라로 본다 (서울 실측: 내 방향은 오른쪽 1~26m, 반대 방향은 왼쪽 8~38m)
MERGE_M = 40.0  # 같은 종류가 이 거리 안에 몇 대(차로별) 있으면 하나로
SECTION_MAX_M = 40_000.0  # 구간단속 시점에서 종점까지 이보다 멀면 짝이 아니다 (서울양양 인제양양터널 구간 약 30.5km)
SECTION_MIN_M = 1000.0  # 이보다 짧은 짝은 이웃한 두 구간의 끝·시작이 붙은 것으로 본다
CELL = 0.01  # 약 1km 격자


@dataclass
class Camera:
    lon: float
    lat: float
    kind: str  # speed | signal | both | section_start | section_end
    limit: int  # 0이면 모름
    place: str
    road: str
    highway: bool


@dataclass
class CameraSet:
    items: list[Camera]
    grid: dict[tuple[int, int], list[int]]
    ref_date: str | None  # 자료에서 가장 늦은 기준일


def _code(v: str) -> str:
    v = (v or "").strip()
    return "+".join(p.lstrip("0") or "0" for p in v.split("+")) if v else ""


SECTION_WORD = re.compile(r"(시점|종점)")


def _kind(kind: str, pos: str, limit: int, place: str = "", highway: bool = False) -> str | None:
    k, p = _code(kind), _code(pos)
    if p == "1":
        return "section_start"
    if p == "2":
        return "section_end"
    w = SECTION_WORD.search(place) if limit > 0 and k in ("1", "99") else None
    if w and (highway or re.search(r"\d\s*k(m)?\b", place, re.I) or "(" in place):
        return "section_start" if w.group(1) == "시점" else "section_end"
    if k == "1":
        return "speed"
    if k == "1+2":
        return "both"
    if k == "2":
        return "both" if limit > 0 else "signal"
    if k == "99" and limit > 0:
        return "speed"
    return None  # 3 기타, 4 불법주정차, 알 수 없음


def load_cameras(path: Path) -> CameraSet:
    items: list[Camera] = []
    ref = ""
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                lat, lon = float(row["lat"]), float(row["lon"])
            except (TypeError, ValueError):
                continue
            if not (33 < lat < 39 and 124 < lon < 132):
                continue
            try:
                limit = int(float(row.get("limit") or 0))
            except ValueError:
                limit = 0
            place, road = (row.get("place") or "").strip(), (row.get("route_name") or "").strip()
            highway = row.get("road_kind") == "고속국도" or "고속" in road
            kind = _kind(row.get("kind", ""), row.get("section_pos", ""), limit, place, highway)
            if not kind:
                continue
            items.append(Camera(lon, lat, kind, limit if 10 <= limit <= 130 else 0, place, road, highway))
            ref = max(ref, (row.get("ref_date") or "")[:10])
    grid: dict[tuple[int, int], list[int]] = {}
    for i, c in enumerate(items):
        grid.setdefault((math.floor(c.lon / CELL), math.floor(c.lat / CELL)), []).append(i)
    return CameraSet(items, grid, ref or None)


def along_route(cams: CameraSet, idx: geo.PolylineIndex) -> dict:
    """경로 위(진행 방향)의 단속카메라와 구간단속. along은 원본 경로선 기준 m."""
    seen: set[int] = set()
    for gx, gy in idx.grid:
        seen.update(cams.grid.get((gx, gy), ()))
    hits = []
    for i in seen:
        c = cams.items[i]
        h = idx.nearest_side(c.lon, c.lat)
        if not h or h[0] > (NEAR_HW_M if c.highway else NEAR_M):
            continue
        if not c.highway and c.kind in ("speed", "signal", "both") and h[2] < -SIDE_LEFT_M:
            continue
        hits.append((h[1], c))
    hits.sort(key=lambda x: x[0])

    # 차로별로 여러 대 올라온 같은 카메라를 하나로 (제한속도는 큰 쪽 — 차로별 값이 다르면 보통 같다)
    merged: list[dict] = []
    for at, c in hits:
        m = next((m for m in reversed(merged[-4:]) if m["kind"] == c.kind and at - m["at"] <= MERGE_M), None)
        if m:
            m["limit"] = max(m["limit"], c.limit)
            continue
        merged.append({"at": round(at), "kind": c.kind, "limit": c.limit, "lon": round(c.lon, 6), "lat": round(c.lat, 6),
                       "place": c.place[:60], "road": c.road})

    # 구간단속: 시점 뒤 가장 가까운 종점과 짝짓는다(사이에 다른 시점이 있으면 그 시점이 짝이 된다)
    sections = []
    starts = [m for m in merged if m["kind"] == "section_start"]
    ends = [m for m in merged if m["kind"] == "section_end"]
    for k, s in enumerate(starts):
        nxt = starts[k + 1]["at"] if k + 1 < len(starts) else math.inf
        e = next((e for e in ends if s["at"] + SECTION_MIN_M <= e["at"] <= min(nxt, s["at"] + SECTION_MAX_M)), None)
        if e:
            sections.append({"from": s["at"], "to": e["at"], "limit": s["limit"] or e["limit"], "road": s["road"] or e["road"]})
    points = [m for m in merged if m["kind"] in ("speed", "signal", "both")]
    # 짝이 없는 시점·종점(반대 방향이거나 경로가 구간 중간에서 들어오고 나감)은 안내하지 않는다
    return {"available": True, "points": points, "sections": sections}
