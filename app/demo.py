"""TMAP 키가 없을 때 쓰는 데모(가상 데이터). 화면에는 항상 '데모'로 표시된다.

경로선은 서울역→수원역을 대략 따라 그린 가상의 선이고, 위험지수·사고·날씨 값도 모두 지어낸 값이다.
사고와 이정 좌표는 실제 CSV와 같은 컬럼 형식으로 data/sample/에 만들어, 실제 매칭 코드를 그대로 거친다.
"""
from __future__ import annotations

import csv
import hashlib
import math
import random

from . import config, geo

SAMPLE_DIR = config.DATA_DIR / "sample"
ACCIDENT_CSV = SAMPLE_DIR / "accidents_sample.csv"
MILEPOST_CSV = SAMPLE_DIR / "mileposts_sample.csv"

START = {"name": "서울역 (데모)", "lat": 37.5547, "lon": 126.9707}
END = {"name": "수원역 (데모)", "lat": 37.2659, "lon": 127.0016}

# (라벨, 꼭짓점, 고속도로 구간 [시작 idx, 끝 idx, 노선명], 평균 속도 km/h, 위험 성향)
_ROUTES = [
    (
        ["추천", "고속도로 우선"],
        [(126.9707, 37.5547), (126.9780, 37.5420), (127.0050, 37.5300), (127.0180, 37.5150), (127.0300, 37.4900),
         (127.0390, 37.4690), (127.0650, 37.4450), (127.0900, 37.4150), (127.1050, 37.3700), (127.1080, 37.3300),
         (127.1060, 37.2840), (127.0700, 37.2750), (127.0300, 37.2700), (127.0016, 37.2659)],
        (4, 10, "경부고속도로"),
        52,
        0.25,
    ),
    (
        ["최소시간"],
        [(126.9707, 37.5547), (126.9760, 37.5200), (126.9816, 37.4766), (126.9970, 37.4290), (126.9900, 37.3900),
         (126.9690, 37.3450), (126.9750, 37.3000), (127.0016, 37.2659)],
        (3, 5, "과천의왕도시고속도로"),
        46,
        0.6,
    ),
    (
        [],
        [(126.9707, 37.5547), (126.9300, 37.5300), (126.9070, 37.5160), (126.8800, 37.4700), (126.8650, 37.4160),
         (126.8900, 37.3700), (126.9300, 37.3300), (126.9600, 37.3000), (127.0016, 37.2659)],
        (4, 7, "수원광명고속도로"),
        50,
        0.4,
    ),
]


def _densify(coords: list[tuple[float, float]], step_m: float) -> list[tuple[float, float]]:
    out = [coords[0]]
    for a, b in zip(coords, coords[1:]):
        n = max(1, int(geo.haversine(*a, *b) // step_m))
        for k in range(1, n + 1):
            out.append((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n))
    return out


def _rng(*key) -> random.Random:
    return random.Random(int(hashlib.md5(repr(key).encode()).hexdigest()[:8], 16))


def routes() -> list[dict]:
    out = []
    for i, (labels, pts, hw, speed, _) in enumerate(_ROUTES):
        coords = _densify(pts, 100)
        dist = geo.length(coords) * 1.12
        hw_len = geo.length(pts[hw[0] : hw[1] + 1])
        out.append(
            {
                "labels": labels or ["대안 경로"],
                "timeSec": int(dist / (speed * 1000 / 3600)),
                "distanceM": int(dist),
                "fare": 1100 if i != 1 else 0,
                "coords": coords,
                "roads": [{"name": hw[2], "km": round(hw_len / 1000, 1)}],
            }
        )
    return out


def risk_segments(route_idx: int, coords: list[tuple[float, float]]) -> list[dict]:
    bias = _ROUTES[route_idx][4]
    rnd = _rng("risk", route_idx)
    segs = []
    step = 3  # 100m 간격 점 3개씩 ≈ 300m 구간
    for k in range(0, len(coords) - 1, step):
        part = coords[k : k + step + 1]
        x = rnd.random()
        grade = 4 if x < bias * 0.25 else 3 if x < bias * 0.6 else 2 if x < 0.55 + bias * 0.3 else 1
        segs.append({"coords": part, "grade": grade, "value": round(grade * 20 - rnd.random() * 15, 1)})
    return segs


def ensure_sample_csv() -> None:
    """실제 CSV와 같은 컬럼으로 가상 사고·이정 좌표 파일을 만든다."""
    if ACCIDENT_CSV.exists() and MILEPOST_CSV.exists():
        return
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    mp_rows, acc_rows = [], []
    causes = ["주시태만", "과속", "졸음", "안전거리미확보", "타이어파손", "기타"]
    for i, (_, pts, (a, b, name), _, bias) in enumerate(_ROUTES):
        if "도시고속" in name:
            continue  # 도로공사 관리 노선이 아니므로 사고 CSV에 없다
        line = _densify(pts[a : b + 1], 100)
        km0 = 10.0 + i * 5
        cum = 0.0
        for k, (lon, lat) in enumerate(line):
            if k:
                cum += geo.haversine(*line[k - 1], lon, lat)
            mp_rows.append({"노선번호": str(i), "도로명": name, "이정": f"{km0 + cum / 1000:.1f}",
                            "X좌표값": f"{lon:.6f}", "Y좌표값": f"{lat:.6f}"})
        span = cum / 1000
        rnd = _rng("acc", i)
        dirs = ("서울방향", "부산방향") if "경부" in name else ("광명방향", "수원방향")
        for _ in range(int(8 + bias * 20)):
            y = rnd.choice([2023, 2024, 2025])
            acc_rows.append({
                "사고년도": str(y),
                "사고일자": f"{y}-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}",
                "사고시각": f"{rnd.randint(0, 23):02d}:{rnd.choice(['00', '15', '30', '45'])}",
                "노선명": name.replace("고속도로", "선"),
                "사고발생이정": f"{km0 + rnd.random() * span:.1f}",
                "방향": rnd.choice(dirs),
                "사망": str(1 if rnd.random() < 0.1 else 0),
                "부상": str(rnd.randint(0, 3)),
                "원인": rnd.choice(causes),
            })
    for path, rows in ((MILEPOST_CSV, mp_rows), (ACCIDENT_CSV, acc_rows)):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)


def weather(accident_key: str, date: str, hour: int) -> dict:
    rnd = _rng("wx", accident_key, date, hour)
    rain = rnd.random() < 0.25
    month = int(date[5:7]) if len(date) >= 7 else 6
    temp = 12 - 14 * math.cos((month - 1) / 12 * 2 * math.pi) + rnd.uniform(-4, 4)
    return {
        "tm": f"{date} {hour:02d}:00",
        "values": {
            "기온(°C)": f"{temp:.1f}",
            "강수량(mm)": f"{rnd.uniform(0.5, 8):.1f}" if rain else "",
            "풍속(m/s)": f"{rnd.uniform(0.5, 6):.1f}",
            "습도(%)": str(rnd.randint(35, 95)),
            "시정(10m)": str(rnd.randint(300, 2000)),
            "적설(cm)": "",
        },
    }


POIS = [START, END, {"name": "판교역 (데모)", "lat": 37.3947, "lon": 127.1112}]
