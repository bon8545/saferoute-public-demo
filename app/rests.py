"""경로 위 고속도로 휴게소 찾기.

TMAP 경로 안내점에는 졸음쉼터는 나오지만 휴게소는 나오지 않는다(2026-11-06, 수진역→경주역·서울역→부산역 실측).
그래서 경로를 따라 약 50km마다 TMAP 장소검색(반경 33km, 업종 '고속도로휴게소')을 하고,
경로선 가까이(기본 600m)에 있으면서 진행 방향 오른쪽(우측통행)에 있는 휴게소만 고른다.
상·하행 휴게소는 도로 양쪽에 따로 있으므로, 오른쪽 판정으로 내 방향 휴게소만 남는다.
"""
from __future__ import annotations

import asyncio
import math
import re

import httpx

from . import geo, tmap

STEP_M = 50_000  # 검색 중심 간격
NEAR_M = 600  # 경로선에서 이보다 멀면 경로 위 휴게소가 아니다
_ONE_WAY = re.compile(r"방향|상행|하행|\(상\)|\(하\)")


def _project(path: list[tuple[float, float]], cum: list[float], lon: float, lat: float) -> tuple[float, float, float]:
    """(경로 시작부터 거리, 경로선까지 거리, 부호: 음수면 진행 방향 오른쪽)."""
    kx, ky = math.cos(math.radians(lat)) * 111_320, 110_540
    best = (math.inf, 0.0, 0.0)
    for i in range(len(path) - 1):
        ax, ay = (path[i][0] - lon) * kx, (path[i][1] - lat) * ky
        bx, by = (path[i + 1][0] - lon) * kx, (path[i + 1][1] - lat) * ky
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = 0.0 if seg2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / seg2))
        px, py = ax + t * dx, ay + t * dy
        d = math.hypot(px, py)
        if d < best[0]:
            # 진행 방향 (dx, dy) 기준 휴게소(원점)의 위치: 외적이 음수면 오른쪽
            cross = dx * (-py) - dy * (-px)
            best = (d, cum[i] + t * math.sqrt(seg2), cross)
    return best[1], best[0], best[2]


def label(name: str) -> str:
    """'충주휴게소 마산방향[중부내륙선]' → '충주휴게소 (마산방향)'."""
    name = re.sub(r"\[.*?\]", "", name).strip()
    m = re.match(r"(.+?휴게소)\s*(.*)$", name)
    if m and m.group(2):
        return f"{m.group(1)} ({m.group(2).strip()})"
    return name


async def along_route(client: httpx.AsyncClient, coords: list[tuple[float, float]]) -> list[dict]:
    path = geo.thin(coords, 30)
    cum = [0.0]
    for i in range(1, len(path)):
        cum.append(cum[-1] + geo.haversine(*path[i - 1], *path[i]))
    total = cum[-1]
    # 검색 중심: 시작에서 25km, 이후 50km마다 (반경 33km 원이 서로 겹쳐 빈틈이 없다)
    centers, j = [], 0
    for target in [min(total, d) for d in range(25_000, int(total) + STEP_M, STEP_M)]:
        while j < len(cum) - 1 and cum[j] < target:
            j += 1
        centers.append(path[j])
    found = await asyncio.gather(*(tmap.search_rest_areas(client, lon, lat) for lon, lat in centers))

    out: dict[str, dict] = {}
    for poi in (p for group in found for p in group):
        if poi["name"] in out:
            continue
        along, d, cross = _project(path, cum, poi["lon"], poi["lat"])
        one_way = bool(_ONE_WAY.search(poi["name"]))
        if d > NEAR_M or (one_way and cross >= 0):
            continue
        out[poi["name"]] = {"name": label(poi["name"]), "lat": poi["lat"], "lon": poi["lon"], "along": round(along), "offM": round(d)}
    return sorted(out.values(), key=lambda x: x["along"])
