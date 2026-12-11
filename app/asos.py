"""기상청 ASOS 시간자료 (공공데이터포털 1360000/AsosHourlyInfoService)."""
from __future__ import annotations

import csv
from datetime import datetime

import httpx

from . import config, geo

URL = "https://apis.data.go.kr/1360000/AsosHourlyInfoService/getWthrDataList"
FIELDS = {"ta": "기온(°C)", "rn": "강수량(mm)", "ws": "풍속(m/s)", "hm": "습도(%)", "vs": "시정(10m)", "dsnw": "적설(cm)"}


class AsosError(RuntimeError):
    pass


class NoData(AsosError):
    """그 시각 그 관측소 값이 없다 (관측소 개설 전, 결측 등)."""


def load_stations() -> list[dict]:
    """data/asos_stations.csv — 기상청 API허브 지상관측 지점정보로 만든 공식 목록 (scripts/fetch_asos_stations.py)."""
    with open(config.ASOS_STATIONS_CSV, encoding="utf-8") as f:
        return [
            {"stnId": r["stnId"], "name": r["name"], "lat": float(r["lat"]), "lon": float(r["lon"])}
            for r in csv.DictReader(f)
        ]


def nearest_stations(stations: list[dict], lat: float, lon: float, n: int = 3) -> list[dict]:
    """가까운 순서로 n곳. 가장 가까운 곳에 그 시각 자료가 없으면 다음 곳을 쓴다."""
    near = sorted(stations, key=lambda s: geo.haversine(lon, lat, s["lon"], s["lat"]))[:n]
    return [{**s, "distanceKm": round(geo.haversine(lon, lat, s["lon"], s["lat"]) / 1000, 1)} for s in near]


def nearest_station(stations: list[dict], lat: float, lon: float) -> dict:
    return nearest_stations(stations, lat, lon, 1)[0]


async def hourly(client: httpx.AsyncClient, stn_id: str, date: str, hour: int) -> dict:
    """date 'YYYY-MM-DD', hour 0~23 → 해당 시각 관측값. ASOS 시간자료는 전날까지만 조회된다."""
    d = datetime.strptime(date, "%Y-%m-%d").strftime("%Y%m%d")
    hh = f"{hour:02d}"
    r = await client.get(
        URL,
        params={
            "serviceKey": config.DATA_GO_KR_KEY,
            "pageNo": 1,
            "numOfRows": 10,
            "dataType": "JSON",
            "dataCd": "ASOS",
            "dateCd": "HR",
            "startDt": d,
            "startHh": hh,
            "endDt": d,
            "endHh": hh,
            "stnIds": stn_id,
        },
    )
    if r.status_code != 200 or r.text.lstrip().startswith("<"):
        raise AsosError(f"ASOS API 오류 ({r.status_code}): {r.text[:200]}")
    body = r.json().get("response", {})
    head = body.get("header", {})
    if head.get("resultCode") not in ("00", None):
        raise AsosError(f"ASOS API 오류 {head.get('resultCode')}: {head.get('resultMsg')}")
    items = (body.get("body", {}).get("items") or {}).get("item") or []
    if not items:
        raise NoData("해당 시각 관측값이 없습니다.")
    it = items[0]
    return {"tm": it.get("tm"), "values": {label: it.get(k) or "" for k, label in FIELDS.items()}}
