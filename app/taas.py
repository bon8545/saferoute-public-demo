"""도로교통공단 TAAS 교통사고정보 개방 시스템(opendata.koroad.or.kr) — 경로 위 사고다발지역.

한국도로공사 사고 CSV는 도로공사 고속도로만 담아, 출발·도착 근처 시내 도로에는 사고 자료가 없다.
TAAS 다발지역 API는 경찰 접수 사고로 만든 지점 단위 자료라 그 빈자리를 채운다(2026-11-07 실측: 거의 시내 교차로,
민자고속도로 구간에서는 거의 나오지 않음).

API는 시도·시군구 단위로만 조회되므로, 경로를 따라 TMAP 역지오코딩으로 지나는 시군구(법정동 코드 앞 5자리)를 모은 뒤
API × 시군구로 묻고, 경로선 150m 안의 지점만 남긴다. 다발지역은 해마다 갱신되는 자료라 하루 동안 저장해 두고 다시 쓴다.
"""
from __future__ import annotations

import asyncio
import json
import math
import time

import httpx

from . import config, geo

BASE = "https://opendata.koroad.or.kr/data/rest"
NEAR_M = 150  # 경로선에서 이보다 먼 지점은 이 경로의 지점이 아니다
SAMPLE_M = 6000  # 시군구를 찾을 경로 위 간격
MERGE_M = 80  # 여러 API에서 같은 곳이 나오면 하나로 합친다
TTL = 24 * 3600

# 종류: (경로, 연도 코드, 기준 설명, 항상 넣는지). 연도 코드는 TAAS 샘플 페이지의 최신값(2026-11 기준)이며 해마다 바뀐다.
APIS = {
    "지자체별": ("/frequentzone/lg", "2026134", "2025년 지자체별 교통사고 다발지역", True),
    "위험지역": ("/accident/riskArea", "2025", "2025년 링크기반 교통사고 위험지역", True),
    "음주": ("/frequentzone/drunk", "2026116", "2023~2025년 음주운전 교통사고 다발지역", True),
    "결빙": ("/frequentzone/freezing", "2026125", "2021~2025년 결빙 교통사고 다발지역", True),
    "연휴": ("/frequentzone/tmzon", "2026141", "2023~2025년 연휴기간 교통사고 다발지역", True),
    "화물차": ("/frequentzone/truck", "2026112", "2023~2025년 화물차 교통사고 다발지역", False),  # 화물차를 골랐을 때만
}

_regions: dict[tuple, tuple] = {}  # (경도, 위도 0.02° 격자) → (시도, 시군구, 이름)
_cache: dict[tuple, tuple[float, list]] = {}  # (종류, 시도, 시군구) → (시각, 지점들)


class TaasError(RuntimeError):
    pass


def utmk_to_wgs84(x: float, y: float) -> tuple[float, float]:
    """UTM-K(EPSG:5179, GRS80 횡메르카토르: 중앙 위도 38°, 경도 127.5°, 축척 0.9996, 가산 1,000,000/2,000,000) → (경도, 위도)."""
    a, f = 6378137.0, 1 / 298.257222101
    k0, lat0, lon0, fe, fn = 0.9996, math.radians(38), math.radians(127.5), 1_000_000.0, 2_000_000.0
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)

    def meridian(phi):
        return a * ((1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256) * phi
                    - (3 * e2 / 8 + 3 * e2**2 / 32 + 45 * e2**3 / 1024) * math.sin(2 * phi)
                    + (15 * e2**2 / 256 + 45 * e2**3 / 1024) * math.sin(4 * phi)
                    - (35 * e2**3 / 3072) * math.sin(6 * phi))

    mu = (meridian(lat0) + (y - fn) / k0) / (a * (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    phi1 = (mu + (3 * e1 / 2 - 27 * e1**3 / 32) * math.sin(2 * mu) + (21 * e1**2 / 16 - 55 * e1**4 / 32) * math.sin(4 * mu)
            + (151 * e1**3 / 96) * math.sin(6 * mu) + (1097 * e1**4 / 512) * math.sin(8 * mu))
    c1, t1 = ep2 * math.cos(phi1) ** 2, math.tan(phi1) ** 2
    n1 = a / math.sqrt(1 - e2 * math.sin(phi1) ** 2)
    r1 = a * (1 - e2) / (1 - e2 * math.sin(phi1) ** 2) ** 1.5
    d = (x - fe) / (n1 * k0)
    lat = phi1 - (n1 * math.tan(phi1) / r1) * (d**2 / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1**2 - 9 * ep2) * d**4 / 24
                                              + (61 + 90 * t1 + 298 * c1 + 45 * t1**2 - 252 * ep2 - 3 * c1**2) * d**6 / 720)
    lon = lon0 + (d - (1 + 2 * t1 + c1) * d**3 / 6 + (5 - 2 * c1 + 28 * t1 - 3 * c1**2 + 8 * ep2 + 24 * t1**2) * d**5 / 120) / math.cos(phi1)
    return math.degrees(lon), math.degrees(lat)


async def _region(client: httpx.AsyncClient, lon: float, lat: float):
    cell = (round(lon / 0.02), round(lat / 0.02))
    if cell in _regions:
        return _regions[cell]
    r = await client.get("https://apis.openapi.sk.com/tmap/geo/reversegeocoding",
                         params={"version": 1, "lat": lat, "lon": lon, "coordType": "WGS84GEO", "addressType": "A10"},
                         headers={"appKey": config.TMAP_APP_KEY, "Accept": "application/json"})
    a = r.json().get("addressInfo", {}) if r.status_code == 200 else {}
    code = a.get("legalDongCode") or ""
    out = (code[:2], code[2:5], f"{a.get('city_do', '')} {a.get('gu_gun', '')}".strip()) if len(code) >= 5 else None
    _regions[cell] = out
    return out


async def route_regions(client: httpx.AsyncClient, coords: list) -> dict[tuple, str]:
    pts, last = [], None
    for p in coords:
        if last is None or geo.haversine(*last, *p) >= SAMPLE_M:
            pts.append(p)
            last = p
    pts.append(coords[-1])
    found = await asyncio.gather(*(_region(client, lon, lat) for lon, lat in pts))
    return {(s, g): name for s, g, name in (x for x in found if x)}


def _parse(kind: str, it: dict) -> dict | None:
    try:
        if it.get("lo_crd"):
            lon, lat = float(it["lo_crd"]), float(it["la_crd"])
        else:
            lon, lat = utmk_to_wgs84(float(it["cntpnt_utmk_x_crd"]), float(it["cntpnt_utmk_y_crd"]))
    except (KeyError, TypeError, ValueError):
        return None
    num = lambda k: int(float(it.get(k) or 0))
    if kind == "위험지역":
        causes = it.get("cause_anals_ty_nm") or ""
        if isinstance(causes, str):
            try:
                causes = json.loads(causes.replace("'", '"'))
            except ValueError:
                causes = [c.strip(" []'\"") for c in causes.split(",")]
        causes = [c for c in (causes if isinstance(causes, list) else [causes]) if c and c != "기타"]
        return {"kind": kind, "name": "", "rule": it.get("acc_risk_area_nm") or "", "lon": lon, "lat": lat,
                "count": num("tot_acc_cnt"), "dead": num("tot_dth_dnv_cnt"),
                "injured": num("tot_se_dnv_cnt") + num("tot_sl_dnv_cnt") + num("tot_wnd_dnv_cnt"), "causes": causes}
    return {"kind": kind, "name": it.get("spot_nm") or "", "lon": lon, "lat": lat, "count": num("occrrnc_cnt"),
            "dead": num("dth_dnv_cnt"), "injured": num("se_dnv_cnt") + num("sl_dnv_cnt") + num("wnd_dnv_cnt"), "causes": []}


async def _fetch(client: httpx.AsyncClient, kind: str, sido: str, gugun: str, sem: asyncio.Semaphore) -> list[dict]:
    key = (kind, sido, gugun)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    path, year, _, _ = APIS[kind]
    async with sem:
        r = await client.get(BASE + path, params={"authKey": config.TAAS_AUTH_KEY, "searchYearCd": year, "sido": sido, "guGun": gugun,
                                                  "type": "json", "numOfRows": 1000, "pageNo": 1})
    try:
        j = r.json()
    except ValueError:
        raise TaasError(f"TAAS 응답을 읽지 못했습니다 ({kind}, {r.status_code})")
    code = j.get("resultCode")
    if code not in ("00", "03"):  # 03 = 해당 시군구에 다발지역 없음
        raise TaasError(f"TAAS {kind}: {j.get('resultMsg') or code}")
    items = [x for x in (_parse(kind, it) for it in ((j.get("items") or {}).get("item") or [])) if x]
    _cache[key] = (time.time(), items)
    return items


async def route_spots(client: httpx.AsyncClient, coords: list, truck: bool = False) -> dict:
    """경로선 150m 안의 TAAS 다발지역·위험지역. 같은 자리의 여러 종류는 하나로 합친다."""
    if not config.TAAS_AUTH_KEY:
        return {"available": False, "reason": "TAAS 인증키(TAAS_AUTH_KEY)가 없어 시내 구간 사고다발지역을 조회하지 않았습니다."}
    regions = await route_regions(client, coords)
    kinds = [k for k, v in APIS.items() if v[3] or (k == "화물차" and truck)]
    sem = asyncio.Semaphore(6)
    jobs = [(k, s, g) for k in kinds for s, g in regions]
    results = await asyncio.gather(*(_fetch(client, k, s, g, sem) for k, s, g in jobs), return_exceptions=True)
    errors = [str(x) for x in results if isinstance(x, Exception)]
    if errors and len(errors) == len(results):
        return {"available": False, "reason": errors[0]}

    idx = geo.PolylineIndex(coords)
    near = []
    for res in results:
        if isinstance(res, Exception):
            continue
        for s in res:
            hit = idx.nearest(s["lon"], s["lat"])
            if hit and hit[0] <= NEAR_M:
                near.append({**s, "along": hit[1], "offM": round(hit[0])})
    near.sort(key=lambda s: (s["along"], 0 if s["kind"] == "지자체별" else 1))

    # 같은 자리(경로 위 80m 안)의 여러 종류를 하나로: 이름·건수는 지자체별 > 위험지역 > 나머지 순으로 대표를 고른다
    order = {k: i for i, k in enumerate(APIS)}
    merged: list[dict] = []
    for s in near:
        m = next((m for m in merged if abs(m["along"] - s["along"]) <= MERGE_M and geo.haversine(m["lon"], m["lat"], s["lon"], s["lat"]) <= MERGE_M * 1.5), None)
        if m is None:
            merged.append({**s, "kinds": [s["kind"]], "detail": [_brief(s)]})
            continue
        if s["kind"] not in m["kinds"]:
            m["kinds"].append(s["kind"])
            m["detail"].append(_brief(s))
        if order[s["kind"]] < order[m["kind"]]:
            m.update({k: s[k] for k in ("kind", "count", "dead", "injured", "lon", "lat")})
        if s["name"] and not m["name"]:
            m["name"] = s["name"]
        m["causes"] = list(dict.fromkeys(m["causes"] + s["causes"]))
        if s.get("rule") and not m.get("rule"):
            m["rule"] = s["rule"]
    spots = [{
        "name": _short(m["name"]) or _rule_place(m.get("rule", "")),
        "kinds": m["kinds"], "count": m["count"], "dead": m["dead"], "injured": m["injured"], "causes": m["causes"],
        "detail": m["detail"], "lon": round(m["lon"], 6), "lat": round(m["lat"], 6), "along": round(m["along"]), "offM": m["offM"],
    } for m in merged]
    return {
        "available": True,
        "spots": spots,
        "regions": sorted(set(regions.values())),
        "basis": {k: APIS[k][2] for k in kinds},
        "partial": errors[:3],
        "source": "도로교통공단 TAAS 교통사고정보 개방 시스템",
    }


def _brief(s: dict) -> dict:
    return {"kind": s["kind"], "count": s["count"], "dead": s["dead"]}


def _short(name: str) -> str:
    """'경기 성남시 중원구 성남동(모란삼거리 부근)' → '모란삼거리 부근' (괄호 안이 없으면 동 이름까지)."""
    if "(" in name and name.endswith(")"):
        inner = name[name.index("(") + 1 : -1].strip()
        if inner and not inner[0].isdigit():
            return inner
    return " ".join(name.split()[-2:]) if name else ""


def _rule_place(rule: str) -> str:
    """'경기도 성남시 중원구내에서 2025년도에 …' → '성남시 중원구 위험지역'."""
    head = rule.split("내에서")[0].split()
    return (" ".join(head[1:]) if len(head) > 1 else " ".join(head)) + " 위험지역" if head else "위험지역"
