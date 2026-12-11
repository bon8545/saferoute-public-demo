"""차종 세부 구분: 공단 위험지수 차종(01~04) 아래 통행료 종별과 TMAP 경로 요청값.

TMAP carType(통행료 종별): 1 승용차(1종), 2 중형승합(2종), 3 대형승합(3종), 4 대형화물(4종), 5 특수화물(5종), 6 경차.
실측 (2026-10-31, 서울역→대전역 추천): 1 8,600원 · 2 8,400원 · 3 8,700원 · 4 11,300원 · 5 13,200원 · 6 4,300원. 시간·거리는 같다.
화물차는 TMAP 화물차 경로(/truck/routes)를 쓴다. 높이·너비·길이·적재중량·총중량이 모두 필수이고,
탐색 옵션과 관계없이 경로 1개만 돌려준다. 제원은 종별 대표 차량 값으로 가정한다 (높이·너비·길이 cm, 중량 kg).
"""
from __future__ import annotations

# 고속도로 통행료 차종 구분(한국도로공사): 1종 승용·16인 이하 승합·2.5톤 미만 화물, 2종 17~32인 승합·2.5~5.5톤,
# 3종 33인 이상 승합·5.5~10톤, 4종 10~20톤, 5종 20톤 이상(특수 화물 포함)
CLASSES: dict[str, list[dict]] = {
    "01": [
        {"id": "car", "label": "승용차 (1종)", "carType": "1"},
        {"id": "light", "label": "경차 (통행료 50% 감면)", "carType": "6"},
    ],
    "02": [
        {"id": "bus-l", "label": "대형 승합 33인 이상 (3종)", "carType": "3"},
        {"id": "bus-m", "label": "중형 승합 17~32인 (2종)", "carType": "2"},
    ],
    "03": [
        {"id": "taxi", "label": "택시 (1종)", "carType": "1"},
    ],
    "04": [
        {"id": "t1", "label": "2.5톤 미만 (1종)", "carType": "1", "truck": {"height": 200, "width": 175, "length": 510, "load": 1000, "total": 3000}},
        {"id": "t2", "label": "2.5~5.5톤 (2종)", "carType": "2", "truck": {"height": 300, "width": 230, "length": 760, "load": 5000, "total": 10000}},
        {"id": "t3", "label": "5.5~10톤 (3종)", "carType": "3", "truck": {"height": 340, "width": 249, "length": 950, "load": 8000, "total": 16000}},
        {"id": "t4", "label": "10~20톤 (4종)", "carType": "4", "truck": {"height": 370, "width": 249, "length": 1100, "load": 15000, "total": 26000}},
        {"id": "t5", "label": "20톤 이상·특수 (5종)", "carType": "5", "truck": {"height": 380, "width": 249, "length": 1200, "load": 25000, "total": 40000}},
    ],
}


def get(vhcty: str, cls: str | None) -> dict:
    """세부 구분을 찾는다. 없거나 그 차종의 것이 아니면 첫 번째(기본값)."""
    options = CLASSES[vhcty]
    return next((c for c in options if c["id"] == cls), options[0])


def truck_note(c: dict) -> str:
    t = c.get("truck")
    if not t:
        return ""
    return f"높이 {t['height'] / 100:.1f}m · 너비 {t['width'] / 100:.2f}m · 길이 {t['length'] / 100:.1f}m · 총중량 {t['total'] / 1000:g}톤 가정"
