"""한국도로교통공단 세부링크 도로위험지수 API (공공데이터포털 B552061/roadDgdgrLink)."""
from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from bisect import bisect_right

import httpx

from . import config, geo

URL = "https://apis.data.go.kr/B552061/roadDgdgrLink/getRestRoadDgdgrLink"
GRADE_LABEL = {1: "안전", 2: "주의", 3: "심각", 4: "위험"}
VEHICLE_TYPES = {"01": "승용차", "02": "버스", "03": "택시", "04": "화물차"}


class KoroadError(RuntimeError):
    def __init__(self, msg: str, code: str = ""):
        super().__init__(msg)
        self.code = code


# 실측 (2026-10): 입력 선의 구간마다 결과 1건을 돌려주고, 호출 1회 ≈ 0.9초 + 구간당 0.22초가 걸린다.
# 구간의 약 10%는 길이와 상관없이 INVALID_REQUEST_PARAMETER(10)·NODATA(03)·HTTP 500으로 거부되고,
# 그런 구간이 하나라도 섞이면 요청 전체가 실패한다. 그래서 작은 묶음(CHUNK_SEGS)으로 보내고,
# 실패한 묶음은 구간마다 따로 다시 묻는다 (모의 계산상 20구간 묶음·반분할보다 약 40% 빠르다).
TARGET_SEGS = 100
MIN_STEP_M = 300
CHUNK_SEGS = 3
PARALLEL = 8
SHARE_M = 30  # 다른 후보 경로와 이 거리 안에서 같은 방향으로 겹치는 구간은 다시 묻지 않는다
_RETRY_CODES = {"03", "10", "500"}


def _find_items(obj) -> list[dict]:
    """응답 외곽 구조를 가정하지 않고 anals_grd를 가진 항목을 모두 찾는다."""
    found: list[dict] = []
    if isinstance(obj, dict):
        if "anals_grd" in obj:
            found.append(obj)
        else:
            for v in obj.values():
                found.extend(_find_items(v))
    elif isinstance(obj, list):
        for v in obj:
            found.extend(_find_items(v))
    return found


def _parse(resp: httpx.Response) -> tuple[list[dict], int | None]:
    text = resp.text.strip()
    if text.startswith("<"):
        root = ET.fromstring(text)
        msg = root.findtext(".//returnAuthMsg") or root.findtext(".//resultMsg")
        code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode")
        if code and code not in ("00", "0"):
            raise KoroadError(f"위험지수 API 오류 {code}: {msg}", code)
        items = [{c.tag: c.text for c in el} for el in root.iter() if el.find("anals_grd") is not None]
        total = root.findtext(".//totalCount")
    else:
        data = resp.json()
        code = str(_first(data, "resultCode") or "00")
        if code not in ("00", "0"):
            raise KoroadError(f"위험지수 API 오류 {code}: {_first(data, 'resultMsg')}", code)
        items = _find_items(data)
        total = _first(data, "totalCount")
    return items, int(total) if total not in (None, "") else None


def _first(obj, key):
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            r = _first(v, key)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _first(v, key)
            if r is not None:
                return r
    return None


async def _call(client: httpx.AsyncClient, pts: list[tuple[float, float]], vhcty: str, sem: asyncio.Semaphore) -> list[dict]:
    """점 목록 한 번 조회 → 입력 구간 순서대로의 결과."""
    ls = "LineString(" + ",".join(f"{lon:.5f} {lat:.5f}" for lon, lat in pts) + ")"
    async with sem:
        r = await client.get(
            URL,
            params={
                "serviceKey": config.DATA_GO_KR_KEY,
                "searchLineString": ls,
                "vhctyCd": vhcty,
                "type": "json",
                "numOfRows": 1000,
                "pageNo": 1,
            },
        )
    if r.status_code != 200:
        raise KoroadError(f"위험지수 API HTTP {r.status_code}: {r.text[:200]}", str(r.status_code))
    items, _ = _parse(r)
    # index(1부터)가 있으면 그 순서를 따른다
    return sorted(items, key=lambda it: int(it.get("index") or 0))


async def _query(client, pts, vhcty, sem) -> list[dict | None]:
    """구간 수만큼 결과를 돌려준다. 서버가 거부한 구간은 None."""
    try:
        items = await _call(client, pts, vhcty, sem)
    except KoroadError as e:
        if e.code not in _RETRY_CODES:
            raise
        if len(pts) <= 2:
            return [None]
        # 어느 구간이 거부됐는지 알 수 없으므로 구간마다 따로 묻는다
        parts = await asyncio.gather(*(_query(client, pts[i : i + 2], vhcty, sem) for i in range(len(pts) - 1)))
        return [x for p in parts for x in p]
    if len(items) != len(pts) - 1:
        raise KoroadError(f"위험지수 응답 구간 수가 다릅니다 (요청 {len(pts) - 1}, 응답 {len(items)})")
    return items


def _sample(coords: list[tuple[float, float]], step: float) -> list[int]:
    """step 간격으로 고른 점의 원래 인덱스. 첫 점과 끝 점은 포함."""
    idx = [0]
    for i in range(1, len(coords) - 1):
        if geo.haversine(*coords[idx[-1]], *coords[i]) >= step:
            idx.append(i)
    idx.append(len(coords) - 1)
    return idx


def _value(it: dict | None) -> tuple[float, int] | None:
    if it is None:
        return None
    try:
        return float(it.get("anals_value") or 0), int(float(it.get("anals_grd") or 0))
    except ValueError:
        return None


def _shared_with(earlier: list[geo.PolylineIndex], a, b, mid) -> tuple[int, float] | None:
    """구간 a→b가 앞선 후보 경로 위에 같은 방향으로 놓여 있으면 (그 경로 번호, 중간점의 경로상 거리)."""
    for k, index in enumerate(earlier):
        ha, hb, hm = index.nearest(*a), index.nearest(*b), index.nearest(*mid)
        if ha and hb and hm and max(ha[0], hb[0], hm[0]) <= SHARE_M and hb[1] > ha[1]:
            return k, hm[1]
    return None


async def routes_risk(
    client: httpx.AsyncClient, routes: list[list[tuple[float, float]]], vhcty: str, sem: asyncio.Semaphore | None = None
) -> list[list[dict]]:
    """후보 경로 여러 개 → 경로마다 구간별 [{coords, value, grade}]. 구간 모양은 원래 경로선을 따른다.

    후보끼리 겹치는 구간(대개 같은 고속도로)은 앞선 후보의 결과를 그대로 쓰고, 나머지만 한 번에 병렬로 묻는다.
    """
    sem = sem or asyncio.Semaphore(PARALLEL)
    plans, indexes = [], []
    for coords in routes:
        idx = _sample(coords, max(MIN_STEP_M, geo.length(coords) / TARGET_SEGS))
        pts = [coords[i] for i in idx]
        refs = {}
        for s in range(len(pts) - 1):
            hit = _shared_with(indexes, pts[s], pts[s + 1], coords[(idx[s] + idx[s + 1]) // 2])
            if hit:
                refs[s] = hit
        index = geo.PolylineIndex(coords)
        indexes.append(index)
        plans.append({"coords": coords, "idx": idx, "pts": pts, "refs": refs, "bounds": [index.cum[i] for i in idx]})

    # 직접 물을 구간을 연속한 것끼리 CHUNK_SEGS개 이하로 묶는다
    jobs = []  # (경로 번호, 첫 구간 번호, 점 목록)
    for j, pl in enumerate(plans):
        run: list[int] = []
        for s in range(len(pl["pts"]) - 1):
            if s in pl["refs"]:
                continue
            if run and (s != run[-1] + 1 or len(run) == CHUNK_SEGS):
                jobs.append((j, run[0], pl["pts"][run[0] : run[-1] + 2]))
                run = []
            run.append(s)
        if run:
            jobs.append((j, run[0], pl["pts"][run[0] : run[-1] + 2]))
    results = await asyncio.gather(*(_query(client, pts, vhcty, sem) for _, _, pts in jobs))

    values: list[dict[int, tuple[float, int] | None]] = [{} for _ in plans]
    for (j, s0, _), items in zip(jobs, results):
        for k, it in enumerate(items):
            values[j][s0 + k] = _value(it)
    # 겹친 구간은 앞선 경로에서 같은 위치를 덮는 구간의 값을 가져온다 (앞 경로부터 차례로 채워진다)
    for j, pl in enumerate(plans):
        for s, (k, along) in pl["refs"].items():
            t = max(0, min(len(plans[k]["bounds"]) - 2, bisect_right(plans[k]["bounds"], along) - 1))
            values[j][s] = values[k].get(t)

    out = []
    for j, pl in enumerate(plans):
        segs = []
        for s in range(len(pl["pts"]) - 1):
            v = values[j].get(s)
            if v is None:
                continue
            a, b = pl["idx"][s], pl["idx"][s + 1]
            segs.append({"coords": pl["coords"][a : b + 1], "value": v[0], "grade": v[1]})
        out.append(segs)
    return out


async def route_risk(
    client: httpx.AsyncClient, coords: list[tuple[float, float]], vhcty: str, sem: asyncio.Semaphore | None = None
) -> list[dict]:
    """경로선 하나 → 구간별 [{coords, value, grade}]."""
    return (await routes_risk(client, [coords], vhcty, sem))[0]


def summarize(segs: list[dict]) -> dict:
    by_grade = {g: 0.0 for g in GRADE_LABEL}
    total = wsum = gsum = 0.0
    for s in segs:
        L = geo.length(s["coords"])
        s["lengthM"] = round(L, 1)
        total += L
        wsum += s["value"] * L
        gsum += s["grade"] * L
        if s["grade"] in by_grade:
            by_grade[s["grade"]] += L
    if total == 0:
        return {"available": False, "reason": "경로에서 위험지수 구간을 받지 못했습니다."}
    mean_grade = round(gsum / total)
    return {
        "available": True,
        "meanValue": round(wsum / total, 2),
        "meanGrade": mean_grade,
        "meanGradeLabel": GRADE_LABEL.get(mean_grade, "-"),
        "gradeKm": {GRADE_LABEL[g]: round(v / 1000, 2) for g, v in by_grade.items()},
        "highKm": round((by_grade[3] + by_grade[4]) / 1000, 2),
        "coveredKm": round(total / 1000, 1),
        "segmentCount": len(segs),
    }
