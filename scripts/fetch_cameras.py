"""전국 무인교통단속카메라(고정식·구간단속) 자료를 받아 data/cameras.csv로 저장한다.

    python scripts/fetch_cameras.py

출처: 공공데이터포털 「전국무인교통단속카메라표준데이터」(경찰청, https://www.data.go.kr/data/15028200/standard.do).
신청할 수 있는 오픈API가 없어서, 포털의 '파일 다운로드' 버튼이 쓰는 요청(1만 건씩 JSON)을 그대로 보낸다. 키는 필요 없다.
기관들이 올린 자료를 포털이 매월 초 합치고, 원자료는 반기마다 갱신된다 → 6개월에 한 번 다시 실행한다.
이동식 단속카메라는 이 자료에 없다(공개 자료 없음).
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import httpx

PK = "15028200"
BASE = "https://www.data.go.kr"
OUT = Path(__file__).resolve().parents[1] / "data" / "cameras.csv"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": f"{BASE}/data/{PK}/standard.do"}
PER_PAGE = 10000

# 저장할 열(원자료 코드 → 우리 이름). 관리기관 전화번호·지번주소 등 안내에 쓰지 않는 열은 뺀다.
KEEP = {
    "MNLSS_REGLT_CAMERA_MANAGE_NO": "id", "CTPRVN_NM": "sido", "SIGNGU_NM": "sigungu",
    "ROAD_KND": "road_kind", "ROAD_ROUTE_NO": "route_no", "ROAD_ROUTE_NM": "route_name", "ROAD_ROUTE_DRC": "direction",
    "RDNMADR": "address", "LATITUDE": "lat", "LONGITUDE": "lon", "ITLPC": "place",
    "REGLT_SE": "kind", "LMTT_VE": "limit", "REGLT_SCTN_LC_SE": "section_pos", "OVRSPD_REGLT_SCTN_LT": "section_len",
    "PRTCAREA_TYPE": "zone", "INSTALLATION_YEAR": "year", "REFERENCE_DATE": "ref_date",
}


def main() -> int:
    with httpx.Client(base_url=BASE, headers=HEADERS, timeout=120, follow_redirects=True) as c:
        head = c.get("/download/columList.json", params={"pk": PK, "ext": "csv"})
        head.raise_for_status()
        h = head.json()
        total = int(h["totalCount"])
        cols = h["tableVO"]["colNmList"]
        table = h["tableVO"]["svcTableNm"]
        rows: list[dict] = []
        page = 1  # 포털 화면도 1쪽부터 묻는다
        while len(rows) < total:
            r = c.get("/download/standard.json", params={
                "publicDataPk": PK, "colNmList": cols, "totalCount": total, "svcTableNm": table,
                "perPage": PER_PAGE, "page": page})
            r.raise_for_status()
            got = r.json()
            items = got.get("data", got) if isinstance(got, dict) else got
            if not items:
                break
            rows.extend(items)
            print(f"page {page}: +{len(items)} (누계 {len(rows)}/{total})")
            page += 1
    if len(rows) < total * 0.95:
        print(f"받은 건수가 너무 적습니다({len(rows)}/{total}). 저장하지 않습니다.", file=sys.stderr)
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(KEEP.values())
        for row in rows:
            low = {k.upper(): v for k, v in row.items()}
            w.writerow([("" if low.get(k) is None else str(low.get(k)).strip()) for k in KEEP])
    print(f"wrote {OUT} ({len(rows)}건)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
