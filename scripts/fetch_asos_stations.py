"""기상청 API허브 지상관측 지점정보(stn_inf.php)로 ASOS 관측소 목록을 받아 data/asos_stations.csv를 만든다.

    python -m scripts.fetch_asos_stations            # 지금 기준
    python -m scripts.fetch_asos_stations 202301011200  # 그 시각 기준 (위치 이력 확인용, 저장하지 않음)

.env의 KMA_AUTH_KEY가 필요하다. 키는 출력하지 않는다.
"""
from __future__ import annotations

import csv
import sys
from datetime import datetime

import httpx

from app import config

URL = "https://apihub.kma.go.kr/api/typ01/url/stn_inf.php"
FIELDS = ["stnId", "name", "lat", "lon", "heightM", "address"]


def fetch(tm: str) -> list[dict]:
    if not config.KMA_AUTH_KEY:
        raise SystemExit(".env에 KMA_AUTH_KEY가 없습니다.")
    r = httpx.get(URL, params={"inf": "SFC", "stn": "", "tm": tm, "help": "0", "authKey": config.KMA_AUTH_KEY}, timeout=30)
    text = r.content.decode("euc-kr", errors="replace")
    if r.status_code != 200 or "#START7777" not in text:
        raise SystemExit(f"지점정보 응답 오류 ({r.status_code}): {text[:200].replace(config.KMA_AUTH_KEY, '<KEY>')}")
    rows = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        # STN LON LAT STN_SP HT HT_PA HT_TA HT_WD HT_RN STN_AD STN_KO STN_EN FCT_ID LAW_ID BASIN LAW_ADDR
        # 한글 지점명에는 공백이 없고, 영문 지점명에는 공백이 있을 수 있어(Jeongseon Gun) 앞뒤에서 나눈다
        p = line.split()
        head, tail = p[:11], p[11:]
        i = next(k for k, t in enumerate(tail) if len(t) == 8 and t[:2].isdigit() and t[2].isalpha())  # 예보구역코드(11D20401)
        rows.append({
            "stnId": head[0], "name": head[10], "lat": head[2], "lon": head[1], "heightM": head[4],
            "address": " ".join(tail[i + 3:]),
        })
    return rows


def main() -> None:
    tm = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d%H00")
    rows = fetch(tm)
    if len(sys.argv) > 1:
        for r in rows:
            print(r["stnId"], r["name"], r["lat"], r["lon"])
        return
    with open(config.ASOS_STATIONS_CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)}개 관측소 저장: {config.ASOS_STATIONS_CSV} (기준 {tm})")


if __name__ == "__main__":
    main()
