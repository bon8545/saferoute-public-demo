"""도로교통공단 TAAS '고속도로구간별 도로위험지수'로 경로의 고속도로 부분 위험지수를 촘촘하게 바꾼다.

세부링크 위험지수(koroad.py)는 경로를 약 100구간으로 솎아 물어서 장거리는 1~3km 단위로 뭉뚱그려진다.
고속도로구간별 API는 노선·구간(IC~JC)을 주면 그 구간의 링크(평균 약 200m, 상·하행·연결로 포함)별 지수·등급을 준다
(2026-11-07 실측: 상주영천고속도로 17구간 → 링크 1,055개). 민자고속도로도 들어 있다.

구간 목록에는 위치가 없으므로, 노선의 모든 구간을 한 번 받아 링크 모양을 하루 동안 저장해 두고,
그 뒤로는 경로에 걸린 구간만 5분마다 새로 묻는다. 링크는 경로선 30m 안에서 경로와 같은 방향으로 놓인 것만 쓴다.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from bisect import bisect_left

import httpx

from . import config, geo

URL = "https://opendata.koroad.or.kr/data/rest/road/dgdgr/highway"
SECTIONS: dict[str, list[str]] = json.loads((config.DATA_DIR / "taas_highway_sections.json").read_text(encoding="utf-8")) \
    if (config.DATA_DIR / "taas_highway_sections.json").exists() else {}
NEAR_M = 30  # 링크 양 끝이 경로선에서 이보다 가까워야 한다
SHAPE_TTL = 30 * 24 * 3600  # 링크 모양 (도로 모양은 잘 바뀌지 않는다). 차종이 달라도 모양은 같아 함께 쓴다
VALUE_TTL = 300  # 위험지수 값 (공단 5분 단위 갱신)
BLOCK_S = 3600  # 호출이 막히면(하루 한도 초과 등) 이 시간 동안 다시 묻지 않고 저장된 값을 쓴다
MIN_COVER = 0.6  # 고속도로 구간의 이 비율 이상을 링크가 덮어야 바꾼다
GAP_JOIN_M = 100  # TAAS 링크 사이 틈이 이보다 짧으면 이어진 것으로 본다(짧은 틈에 옛 값 조각이 끼지 않게)
MERGE_GAP_M = 40
PARALLEL = 8

# TMAP 고속도로 이름과 TAAS 노선 이름이 다른 경우
_ALIASES = {
    "서산영덕고속도로": ["당진영덕고속도로"],
    "수도권제1순환고속도로": ["수도권제1순환고속도로", "서울외곽순환고속도로"],
    "서울외곽순환고속도로": ["서울외곽순환고속도로", "수도권제1순환고속도로"],
    "논산천안고속도로": ["논산천안고속도로", "천안논산고속도로"],
    "천안논산고속도로": ["천안논산고속도로", "논산천안고속도로"],
}

_cache: dict[tuple, tuple[float, list]] = {}  # (노선, 구간, 차종) → (받은 시각, 링크들)
_blocked_until = 0.0


class QuotaError(RuntimeError):
    """TAAS가 호출을 거부함 (API별 하루 2,000회 한도를 넘으면 '등록되지 않은 서비스키'(30)로 돌아온다, 2026-11-07 확인)."""
# 링크 모양은 서버를 다시 켜도 쓰도록 파일에 둔다 (없으면 첫 조회에 노선의 모든 구간을 다시 받아 수십 초가 걸린다)
CACHE_FILE = config.DATA_DIR / "cache" / "hwrisk_links.json"
_dirty = False


def _load_cache() -> None:
    try:
        raw = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    now = time.time()
    for k, (ts, links) in raw.items():
        if now - ts < SHAPE_TTL:
            road, sct, vh = k.split("|")
            _cache[(road, sct, vh)] = (ts, [{"pts": [tuple(p) for p in lk["pts"]], "value": lk["value"], "grade": lk["grade"]} for lk in links])


def _save_cache() -> None:
    global _dirty
    if not _dirty:
        return
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        now = time.time()
        data = {"|".join(k): [ts, v] for k, (ts, v) in _cache.items() if now - ts < SHAPE_TTL}
        tmp = CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(CACHE_FILE)
        _dirty = False
    except OSError:
        pass


_load_cache()


def taas_roads(tmap_name: str) -> list[str]:
    key = re.sub(r"\s+", "", tmap_name or "")
    if not key.endswith("고속도로"):
        key += "고속도로"
    return [r for r in _ALIASES.get(key, [key]) if r in SECTIONS]


def _parse_line(s: str) -> list[tuple[float, float]]:
    return [tuple(map(float, p.split()[:2])) for p in s.strip().strip("()").split(",") if p.strip()]


def _shape(road: str, sct: str) -> list | None:
    """그 구간의 링크 모양 (어느 차종으로 받았든). 모르면 None."""
    now = time.time()
    for (r, s, _), (ts, links) in _cache.items():
        if r == road and s == sct and now - ts < SHAPE_TTL:
            return links
    return None


async def _section(client: httpx.AsyncClient, road: str, sct: str, vhcty: str, sem: asyncio.Semaphore, max_age: float) -> list[dict]:
    global _blocked_until
    key = (road, sct, vhcty)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    if time.time() < _blocked_until:
        raise QuotaError("고속도로구간별 위험지수 호출이 잠시 막혀 있습니다")
    async with sem:
        r = await client.get(URL, params={"authKey": config.TAAS_AUTH_KEY, "frwyNm": road, "frwySctnNm": sct, "vhctyCd": vhcty, "type": "json"})
    j = r.json()
    code = j.get("resultCode")
    if code in ("30", "22", "31", "32"):  # 키 거부·한도 초과: 한 시간 동안 묻지 않는다
        _blocked_until = time.time() + BLOCK_S
        raise QuotaError(f"고속도로구간별 위험지수 호출 거부({j.get('resultMsg') or code}): 하루 호출 한도(2,000회)를 넘었거나 키가 막혔습니다")
    if code not in ("00", "03"):
        raise RuntimeError(f"고속도로구간별 위험지수 {road} {sct}: {j.get('resultMsg')}")
    links = []
    for it in (j.get("items") or {}).get("item") or []:
        try:
            pts = _parse_line(it["line_string"])
            links.append({"pts": pts, "value": float(it["anals_value"]), "grade": int(float(it["anals_grd"]))})
        except (KeyError, ValueError):
            continue
    global _dirty
    _cache[key] = (time.time(), links)
    _dirty = True
    return links


async def _road_links(client, road: str, vhcty: str, index: geo.PolylineIndex, sem) -> tuple[list[dict], dict]:
    """노선의 링크 중 경로에 걸린 구간의 값. (링크들, {stale: 오래된 값을 쓴 초, limited: 호출이 막혔는지})

    모양을 아는 구간은 경로에 걸린 것만 묻고, 모양을 모르는 구간만 한 번씩 받는다(모양은 30일 저장, 차종끼리 공유).
    호출이 막히면 그 차종으로 저장해 둔 값을 기간과 관계없이 쓴다.
    """
    sects = SECTIONS.get(road, [])
    shapes = {s: _shape(road, s) for s in sects}
    unknown = [s for s in sects if shapes[s] is None]
    need = [s for s in sects if shapes[s] is not None and any(_near(index, lk["pts"][len(lk["pts"]) // 2]) for lk in shapes[s])]
    ask = need + unknown
    lists = await asyncio.gather(*(_section(client, road, s, vhcty, sem, VALUE_TTL) for s in ask), return_exceptions=True)
    links, meta, now = [], {"stale": 0.0, "limited": False}, time.time()
    for s, res in zip(ask, lists):
        if not isinstance(res, Exception):
            links += res
            continue
        meta["limited"] = meta["limited"] or isinstance(res, QuotaError)
        old = _cache.get((road, s, vhcty))
        if old:  # 오래됐어도 같은 차종 값이 있으면 쓴다
            links += old[1]
            meta["stale"] = max(meta["stale"], now - old[0])
    return links, meta


def _near(index: geo.PolylineIndex, p) -> bool:
    hit = index.nearest(*p)
    return bool(hit and hit[0] <= NEAR_M)


def _on_route(index: geo.PolylineIndex, lk: dict, lo: float, hi: float):
    """링크가 경로 위(30m 안)·같은 방향이면 경로 위 [시작 m, 끝 m]."""
    a, b = index.nearest(*lk["pts"][0]), index.nearest(*lk["pts"][-1])
    if not a or not b or a[0] > NEAR_M or b[0] > NEAR_M:
        return None
    length = geo.length(lk["pts"])
    if b[1] - a[1] < 0.5 * length or b[1] - a[1] > 2 * length + 20:  # 반대 방향 차로·엉뚱한 곳에 붙은 링크
        return None
    if b[1] < lo or a[1] > hi:
        return None
    return a[1], b[1]


def _slice(coords: list, cum: list, a: float, b: float) -> list:
    """경로선에서 [a m, b m] 부분을 잘라낸다 (양 끝은 보간)."""
    def at(d):
        i = max(1, min(len(cum) - 1, bisect_left(cum, d)))
        t = 0 if cum[i] == cum[i - 1] else (d - cum[i - 1]) / (cum[i] - cum[i - 1])
        (x1, y1), (x2, y2) = coords[i - 1], coords[i]
        t = max(0.0, min(1.0, t))
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1)), i
    p0, i0 = at(a)
    p1, i1 = at(b)
    return [p0, *coords[i0:i1], p1]


async def refine(client: httpx.AsyncClient, coords: list, road_spans: list, segs: list[dict], vhcty: str,
                 sem: asyncio.Semaphore | None = None) -> tuple[list[dict], dict]:
    """경로 하나의 세부링크 구간(segs)에서 고속도로 부분을 고속도로구간별 링크로 바꾼다. (새 구간들, 요약)"""
    info = {"applied": False, "km": 0.0, "roads": [], "links": 0, "limited": False, "staleHours": 0}
    if not config.TAAS_AUTH_KEY or not SECTIONS or not road_spans:
        return segs, info
    sem = sem or asyncio.Semaphore(PARALLEL)
    index = geo.PolylineIndex(coords)
    cum = index.cum

    # 1) 노선별 링크를 받아 경로 위·같은 방향만 [시작, 끝, 값, 등급]으로
    by_name: dict[str, list] = {}
    for name, a, b in road_spans:
        by_name.setdefault(name, []).append((a, b))
    accepted = []  # 바꿀 고속도로 범위 [a, b]
    pieces = []
    for name, spans in by_name.items():
        roads = taas_roads(name)
        if not roads:
            continue
        links = []
        for road in roads:
            try:
                got, meta = await _road_links(client, road, vhcty, index, sem)
            except (httpx.HTTPError, RuntimeError, ValueError):
                continue
            links += got
            info["limited"] = info["limited"] or meta["limited"]
            info["staleHours"] = max(info["staleHours"], round(meta["stale"] / 3600, 1))
        for a, b in spans:
            got = []
            for lk in links:
                r = _on_route(index, lk, a - 200, b + 200)
                if r:
                    got.append((max(a, r[0]), min(b, r[1]), lk["value"], lk["grade"]))
            got = [g for g in got if g[1] > g[0]]
            covered = _union_len([(g[0], g[1]) for g in got])
            if b > a and covered / (b - a) >= MIN_COVER:
                # 60% 기준은 '바꿀지'만 정한다. 지우는 범위는 TAAS 링크가 실제로 덮은 곳뿐이라,
                # 덮지 못한 나머지에는 세부링크 값이 그대로 남는다(빈 구간이 생겨 점수가 낮아지지 않게).
                accepted += _union([(g[0], g[1]) for g in got], GAP_JOIN_M)
                pieces += got
                info["km"] += covered / 1000
                info["links"] += len(got)
                if name not in info["roads"]:
                    info["roads"].append(name)
    _save_cache()
    if not accepted:
        return segs, info

    # 2) 겹치는 링크(연결로 등)를 정리하고 같은 등급끼리 잇는다
    pieces.sort()
    merged: list[list] = []
    for a, b, v, g in pieces:
        if merged and a < merged[-1][1]:  # 겹치면 겹친 부분을 잘라 앞 링크를 우선
            a = merged[-1][1]
            if b <= a:
                continue
        if merged and merged[-1][3] == g and a - merged[-1][1] <= MERGE_GAP_M:
            m = merged[-1]
            la, lb = m[1] - m[0], b - a
            m[2] = (m[2] * la + v * lb) / (la + lb)
            m[4] = max(m[4], v)
            m[1] = b
        else:
            merged.append([a, b, v, g, v])

    # 3) 기존 세부링크 구간은 바꾼 고속도로 범위 밖 부분만 남긴다
    out = []
    for s in segs:
        hs, he = index.nearest(*s["coords"][0]), index.nearest(*s["coords"][-1])
        if not hs or not he:
            continue
        rest = _subtract((min(hs[1], he[1]), max(hs[1], he[1])), accepted)
        for a, b in rest:
            if b - a >= 30:
                out.append((a, b, s["value"], s["grade"], s["value"]))
    out += [tuple(m) for m in merged]
    out.sort()
    new = [{"coords": _slice(coords, cum, a, b), "value": round(v, 2), "grade": g, "maxValue": round(mx, 2)} for a, b, v, g, mx in out]
    info["applied"] = True
    info["km"] = round(info["km"], 1)
    return new, info


def _union(iv: list, gap: float = 0.0) -> list:
    """겹치거나 gap m 이하로 떨어진 구간을 이어 붙인 목록."""
    out: list = []
    for a, b in sorted(iv):
        if out and a - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _union_len(iv: list) -> float:
    total, cur = 0.0, None
    for a, b in sorted(iv):
        if cur is None or a > cur[1]:
            if cur:
                total += cur[1] - cur[0]
            cur = [a, b]
        else:
            cur[1] = max(cur[1], b)
    if cur:
        total += cur[1] - cur[0]
    return total


def _subtract(seg: tuple, cuts: list) -> list:
    parts = [seg]
    for ca, cb in cuts:
        nxt = []
        for a, b in parts:
            if cb <= a or ca >= b:
                nxt.append((a, b))
                continue
            if ca > a:
                nxt.append((a, ca))
            if cb < b:
                nxt.append((cb, b))
        parts = nxt
    return parts
