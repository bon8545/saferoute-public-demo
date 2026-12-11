"""도로교통공단 TAAS '고속도로구간별 도로위험지수' API의 고속도로·구간(IC~JC) 목록을 받아 data/taas_highway_sections.json으로 저장한다.

이 목록은 TAAS 교통사고정보 개방 시스템 샘플 페이지가 쓰는 목록(selectFrwyList.do, selectFrwySctnList.do)이다. 인증키는 필요 없다.
노선이 새로 개통하거나 구간 이름이 바뀌면 다시 받는다:  python -m scripts.fetch_taas_highways
"""
import json
from pathlib import Path

import httpx

B = "https://opendata.koroad.or.kr/api"
OUT = Path(__file__).resolve().parent.parent / "data" / "taas_highway_sections.json"


def main() -> None:
    h = {"User-Agent": "Mozilla/5.0", "X-Requested-With": "XMLHttpRequest", "Accept": "application/json", "Referer": B + "/sample.do"}
    with httpx.Client(headers=h, timeout=30) as c:
        c.get(B + "/sample.do")  # 세션 쿠키
        roads = [x["frwyNm"] for x in c.get(B + "/selectFrwyList.do", params={"frwyNm": "A12"}).json()]
        out = {r: [x["frwySctnNm"] for x in c.get(B + "/selectFrwySctnList.do", params={"frwyNm": r}).json()] for r in roads}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"고속도로 {len(out)}개, 구간 {sum(map(len, out.values()))}개 → {OUT}")


if __name__ == "__main__":
    main()
