"""TMAP 장소검색과 자동차 경로안내."""
from __future__ import annotations

import asyncio
import re

import httpx

from . import config, geo

BASE = "https://apis.openapi.sk.com/tmap"

# 슬라이드 5: 추천·최소시간·고속도로 우선
SEARCH_OPTIONS = {"0": "추천", "2": "최소시간", "4": "고속도로 우선"}
TRUCK_OPTIONS = {"0": "화물차 경로"}


class TmapError(RuntimeError):
    pass


def _headers() -> dict:
    return {"appKey": config.TMAP_APP_KEY, "Accept": "application/json"}


async def search_poi(client: httpx.AsyncClient, keyword: str, count: int = 8) -> list[dict]:
    r = await client.get(
        f"{BASE}/pois",
        params={
            "version": 1,
            "searchKeyword": keyword,
            "count": count,
            "reqCoordType": "WGS84GEO",
            "resCoordType": "WGS84GEO",
        },
        headers=_headers(),
    )
    if r.status_code == 204 or not r.content:
        return []
    if r.status_code != 200:
        raise TmapError(f"TMAP 장소검색 실패 ({r.status_code}): {r.text[:200]}")
    pois = (r.json().get("searchPoiInfo") or {}).get("pois", {}).get("poi", [])
    out = []
    for p in pois:
        lat = float(p.get("frontLat") or p.get("noorLat"))
        lon = float(p.get("frontLon") or p.get("noorLon"))
        addr = " ".join(x for x in (p.get("upperAddrName"), p.get("middleAddrName"), p.get("lowerAddrName")) if x)
        out.append({"name": p.get("name"), "address": addr, "lat": lat, "lon": lon})
    return out


async def search_rest_areas(client: httpx.AsyncClient, lon: float, lat: float, radius_km: int = 33) -> list[dict]:
    """한 점 주변(반경 km, TMAP 최대 33)의 고속도로 휴게소. 매장·충전소 등은 업종(lowerBizName)으로 거른다."""
    r = await client.get(
        f"{BASE}/pois",
        params={
            "version": 1,
            "searchKeyword": "고속도로휴게소",
            "count": 200,
            "centerLon": lon,
            "centerLat": lat,
            "radius": radius_km,
            "searchtypCd": "R",
            "multiPoint": "N",
            "reqCoordType": "WGS84GEO",
            "resCoordType": "WGS84GEO",
        },
        headers=_headers(),
    )
    if r.status_code == 204 or not r.content:
        return []
    if r.status_code != 200:
        raise TmapError(f"TMAP 휴게소 검색 실패 ({r.status_code}): {_error_text(r)}")
    pois = (r.json().get("searchPoiInfo") or {}).get("pois", {}).get("poi", [])
    return [
        {"name": p.get("name") or "", "lat": float(p.get("noorLat")), "lon": float(p.get("noorLon"))}
        for p in pois
        if p.get("lowerBizName") == "고속도로휴게소" and p.get("noorLat")
    ]


async def _route(client: httpx.AsyncClient, start: dict, end: dict, option: str, vclass: dict | None = None) -> dict:
    vclass = vclass or {"carType": "1"}
    body = {
        "startX": str(start["lon"]),
        "startY": str(start["lat"]),
        "endX": str(end["lon"]),
        "endY": str(end["lat"]),
        "reqCoordType": "WGS84GEO",
        "resCoordType": "WGS84GEO",
        "searchOption": option,
        "trafficInfo": "N",
        "carType": vclass["carType"],  # 통행료 종별
    }
    path = "routes"
    if t := vclass.get("truck"):
        path = "truck/routes"  # 높이·중량 제한을 피하는 화물차 경로
        body.update(
            truckType="1",
            truckHeight=str(t["height"]),
            truckWidth=str(t["width"]),
            truckLength=str(t["length"]),
            truckWeight=str(t["load"]),
            truckTotalWeight=str(t["total"]),
        )
    r = await client.post(f"{BASE}/{path}", params={"version": 1, "format": "json"}, json=body, headers=_headers())
    if r.status_code != 200:
        raise TmapError(f"TMAP 경로 실패 (옵션 {option}, {r.status_code}): {_error_text(r)}")
    return r.json()


def _error_text(r: httpx.Response) -> str:
    """TMAP 오류 본문은 UTF-8인데 헤더에 문자셋이 없어 r.text가 깨진다. 메시지만 뽑는다."""
    text = r.content.decode("utf-8", "replace")
    m = re.search(r'"message"\s*:\s*"([^"]*)"', text)
    return m.group(1) if m else text[:200]


_GENERIC_PLACES = {"교차로", "일반도로", "도로"}


def _turn_text(p: dict) -> str:
    """안내점 설명에서 화면에 쓸 짧은 지명을 뽑는다 (TMAP 안내판처럼).

    '염천교 앞에서 서울역 방면으로 우회전 …' → '염천교 앞'
    '문화역서울284 방면으로 오른쪽 방향 후 …' → '문화역서울284 방면'
    '교차로에서 우회전 후 청파로를 따라 …' → '청파로' (장소 이름이 없으면 들어설 도로)
    """
    if int(p.get("turnType") or 0) == 201:
        return "목적지"
    desc = (p.get("description") or "").strip()
    place = desc.split("에서 ", 1)[0].strip() if "에서 " in desc else ""
    if place and place not in _GENERIC_PLACES:
        return place
    m = re.search(r"(\S+) 방면", desc)
    if m:
        return f"{m.group(1)} 방면"
    m = re.search(r"후 (.+?)(?:을|를) 따라", desc)
    if m:
        return m.group(1).strip()
    return (p.get("nextRoadName") or p.get("name") or place or desc.split(" 후 ")[0]).strip()


def _parse_route(data: dict) -> dict:
    coords: list[tuple[float, float]] = []
    roads: dict[str, float] = {}
    summary = {}
    road_spans = []  # [고속도로 이름, 경로 시작부터 거리 m(시작), (끝)] — 사고 자료가 없는 구간을 찾을 때 쓴다
    turns = []  # 안내점: 회전 종류(turnType)·위치·짧은 지명 — 모의 주행 안내판용
    profile = []  # [경로 시작부터 거리 m, 그 도로 구간의 예상 속도 km/h] — 모의 주행 속도용
    along = 0.0
    for f in data.get("features", []):
        g, p = f.get("geometry", {}), f.get("properties", {})
        if g.get("type") == "Point":
            if "totalTime" in p:
                summary = p
            turn = int(p.get("turnType") or 0)
            if turn and turn != 200:  # 200 출발지
                x, y = g.get("coordinates", [None, None])[:2]
                turns.append({"lon": float(x), "lat": float(y), "turn": turn, "text": _turn_text(p), "desc": (p.get("description") or "").strip()})
        elif g.get("type") == "LineString":
            pts = [(float(x), float(y)) for x, y in g.get("coordinates", [])]
            seg_len = geo.length(pts)
            sec = float(p.get("time") or 0)
            if seg_len > 0 and sec > 0:
                profile.append([round(along), round(min(130.0, seg_len / sec * 3.6), 1)])
            along += seg_len
            if coords and pts and coords[-1] == pts[0]:
                pts = pts[1:]
            coords.extend(pts)
            name = (p.get("name") or "").strip()
            # roadType 0 고속국도, 1 도시고속화도로
            if name and str(p.get("roadType")) in ("0", "1"):
                roads[name] = roads.get(name, 0.0) + float(p.get("distance") or 0)
                if str(p.get("roadType")) != "0":
                    pass  # 도시고속화도로(강변북로 등)는 원래 고속도로 사고 자료 대상이 아니다
                elif road_spans and road_spans[-1][0] == name and along - seg_len - road_spans[-1][2] < 50:
                    road_spans[-1][2] = round(along)
                else:
                    road_spans.append([name, round(along - seg_len), round(along)])
    return {
        "timeSec": int(summary.get("totalTime", 0)),
        "distanceM": int(summary.get("totalDistance", 0)),
        "fare": int(summary.get("totalFare", 0) or 0),
        "coords": coords,
        "roads": [{"name": k, "km": round(v / 1000, 1)} for k, v in sorted(roads.items(), key=lambda kv: -kv[1])],
        "turns": turns,
        "profile": profile,
        "roadSpans": road_spans,
    }


async def candidate_routes(client: httpx.AsyncClient, start: dict, end: dict, vclass: dict | None = None, single: bool = False) -> list[dict]:
    """추천·최소시간·고속도로 우선을 동시에 요청하고, 같은 경로는 하나로 합친다.

    화물차 경로는 탐색 옵션과 관계없이 같은 경로 1개를 주므로 한 번만 묻는다.
    single이면 TMAP 추천 1개만 묻는다 (주행 중 경로 이탈 후 새 경로 — 운전 중에는 고르게 하지 않는다).
    """
    options = TRUCK_OPTIONS if vclass and vclass.get("truck") else SEARCH_OPTIONS
    if single:
        options = dict(list(options.items())[:1])
    results = await asyncio.gather(
        *(_route(client, start, end, opt, vclass) for opt in options), return_exceptions=True
    )
    routes: list[dict] = []
    errors = []
    for opt, res in zip(options, results):
        if isinstance(res, Exception):
            errors.append(str(res))
            continue
        r = _parse_route(res)
        if not r["coords"]:
            continue
        dup = next((x for x in routes if _same_route(x, r)), None)
        if dup:
            dup["labels"].append(options[opt])
        else:
            r["labels"] = [options[opt]]
            routes.append(r)
    if not routes:
        raise TmapError("; ".join(errors) or "경로를 찾지 못했습니다.")
    return routes


def _same_route(a: dict, b: dict) -> bool:
    if abs(a["distanceM"] - b["distanceM"]) > 50:
        return False
    # 경로선 모양 비교: 10% 지점마다 좌표가 거의 같은지 본다.
    ca, cb = a["coords"], b["coords"]
    for k in range(1, 10):
        pa, pb = ca[len(ca) * k // 10], cb[len(cb) * k // 10]
        if abs(pa[0] - pb[0]) > 0.002 or abs(pa[1] - pb[1]) > 0.002:
            return False
    return True
