"""한국도로공사 사고 CSV(노선명·사고발생이정·방향)를 이정 좌표 CSV로 경로선에 붙인다."""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from . import geo

NEAR_M = 120  # 이정 좌표가 경로선에서 이 거리 안이면 경로 위로 본다
MIN_SPAN_KM = 1.0  # 교차 노선이 잠깐 걸리는 것을 거르기 위한 최소 겹침 길이
MAX_GAP_KM = 2.0  # 경로 위 이정 사이 간격이 이보다 크면 끊긴 것으로 본다

_ALIASES = {
    "수도권제1순환": "서울외곽순환",
    "제1순환": "서울외곽순환",
    # 사고 CSV는 청주~영덕을 구간별 이름으로도 적지만 이정 체계는 하나다
    "청주상주": "청주영덕",
    "상주영덕": "청주영덕",
}

# 이정 좌표 CSV 도로명 → 사고 CSV 노선 키. 2025년 판 두 파일의 노선별 이정 범위를 맞대어 정했다.
_MILEPOST_ROADS = {
    "남해선(영암순천)": "남해",
    "남해선(순천부산)": "남해",
    "밀양울산선": "함양울산",
    "창녕밀양선": "함양울산",
    "완주장수선": "익산장수",
    "새만금포항선(대구~포항)": "대구포항",
    "논산천안선/호남선": "호남",
    # 논산천안선(민자)은 이정을 논산 0km부터 따로 매긴다. 호남선 사고 이정(순천 기점)과 다르므로 호남에 붙이면
    # 광주 부근 사고가 천안~논산에 잘못 올라간다(2026-11-06 확인). 사고 CSV에 이 노선 사고는 없다.
    "논산천안선": "논산천안",
    "서산영덕선(상주영덕선)": "청주영덕",
    "서산영덕선(청주상주선)": "청주영덕",
    "서산영덕선(당진대전선)": "당진대전",
    "통영대전선/중부선": "중부",
    "통영대전선": "중부",
    "동해선(삼척속초)": "동해",
    "동해선(포항영덕)": "포항영덕",
    "제2경인선(인천안양)": "제2경인",
}


def milepost_road(name: str) -> str:
    s = re.sub(r"\s+", "", str(name or ""))
    if s in _MILEPOST_ROADS:
        return _MILEPOST_ROADS[s]
    if s.startswith("수도권제1순환선("):
        return "서울외곽순환"
    return norm_road(s)


def _places(name: str) -> set[str]:
    """'남해선(영암순천)' → {'영암', '순천'}. 같은 노선 키에 이정이 따로 매겨진 구간을 방향 지명으로 가르는 데 쓴다."""
    m = re.search(r"\(([가-힣]+)\)", str(name or ""))
    if not m or len(m.group(1)) % 2:
        return set()
    t = m.group(1)
    return {t[i : i + 2] for i in range(0, len(t), 2)}


def norm_road(name: str) -> str:
    """'경부고속도로', '경부선', '경부 고속국도' → '경부'.

    도로공사 사고 CSV 원본의 오타도 바로잡는다: 'ㄱ광주대구선'(앞 자모), '서1울양양선'(낱말 사이 숫자).
    '수도권제1순환선'처럼 '제' 뒤 숫자는 유지한다.
    """
    s = re.sub(r"\s+", "", str(name or ""))
    s = re.sub(r"^[ㄱ-ㅎ]+", "", s)
    s = re.sub(r"(?<=[가-힣])(?<!제)\d(?=[가-힣])", "", s)
    s = re.sub(r"(고속도로|고속국도|도시고속도로|선)$", "", s)
    return _ALIASES.get(s, s)


def _read_csv(path: Path) -> pd.DataFrame:
    for enc in ("utf-8-sig", "cp949"):
        try:
            return pd.read_csv(path, encoding=enc, dtype=str)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"{path.name}: 인코딩을 읽을 수 없습니다 (utf-8, cp949 시도).")


def _col(df: pd.DataFrame, *cands: str) -> str | None:
    cols = {c.strip(): c for c in df.columns}
    for c in cands:
        if c in cols:
            return cols[c]
    for c in cands:
        for k, orig in cols.items():
            if c in k:
                return orig
    return None


def _exact(df: pd.DataFrame, name: str) -> str | None:
    # 'X좌표값'이 'GRS80X좌표값'에 부분 일치하지 않도록 정확히 같은 이름만 찾는다
    return next((c for c in df.columns if c.strip() == name), None)


@dataclass
class Section:
    name: str  # 이정 CSV 원래 도로명
    places: set[str]  # 괄호 안 지명 (없으면 빈 집합)
    points: list[tuple[float, float, float]]  # 이정 오름차순 (km, lon, lat)


@dataclass
class Mileposts:
    # 사고 CSV 노선 키 → 구간들. 같은 도로가 합본·분할본으로 중복 수록돼 있어 구간이 겹칠 수 있다.
    by_road: dict[str, list[Section]]
    source: str


def load_mileposts(path: Path) -> Mileposts:
    df = _read_csv(path)
    road = _col(df, "도로명", "노선명")
    km = _col(df, "이정")
    if not road or not km:
        raise ValueError(f"{path.name}: '도로명'과 '이정' 컬럼이 필요합니다. 현재 컬럼: {list(df.columns)}")
    # 경위도로 보이는 좌표 컬럼 쌍을 찾는다 (경도 124~132, 위도 33~39).
    # 도로공사 원본은 X좌표값에 위도, Y좌표값에 경도가 들어 있어 뒤바뀐 경우도 받아들인다.
    pairs = [("X좌표값", "Y좌표값"), ("경도", "위도"), ("lon", "lat")]
    xy = None
    for xc, yc in pairs:
        cx, cy = _exact(df, xc), _exact(df, yc)
        if not cx or not cy:
            continue
        x = pd.to_numeric(df[cx], errors="coerce")
        y = pd.to_numeric(df[cy], errors="coerce")
        if x.between(124, 132).mean() > 0.9 and y.between(33, 39).mean() > 0.9:
            xy = (x, y)
            break
        if y.between(124, 132).mean() > 0.9 and x.between(33, 39).mean() > 0.9:
            xy = (y, x)
            break
    if xy is None:
        raise ValueError(f"{path.name}: 경위도(WGS84) 좌표 컬럼을 찾지 못했습니다. 좌표계 변환이 필요합니다.")
    num = _col(df, "노선번호")
    nums = df[num] if num else [""] * len(df)
    groups: dict[tuple[str, str], list] = {}
    kms = pd.to_numeric(df[km], errors="coerce")
    for n, r, k, x, y in zip(nums, df[road], kms, xy[0], xy[1]):
        if pd.isna(r) or pd.isna(k) or pd.isna(x) or pd.isna(y):
            continue  # 도로명이 빈 행은 어느 노선인지 알 수 없어 뺀다
        groups.setdefault((str(n), str(r).strip()), []).append((float(k), float(x), float(y)))
    by_road: dict[str, list[Section]] = {}
    for (_, name), pts in groups.items():
        pts.sort()
        by_road.setdefault(milepost_road(name), []).append(Section(name, _places(name), pts))
    return Mileposts(by_road, path.name)


@dataclass
class Accidents:
    rows: list[dict]
    by_road: dict[str, list[dict]]
    source: str
    has_coords: bool
    period: tuple[str, str] | None = None  # 사고일자 처음·끝 (YYYY-MM-DD). 화면에 '자료 기간'으로 보여 준다


def load_accidents(path: Path) -> Accidents:
    df = _read_csv(path)
    c = {
        "year": _col(df, "사고년도"),
        "date": _col(df, "사고일자"),
        "time": _col(df, "사고시각"),
        "road": _col(df, "노선명"),
        "km": _col(df, "사고발생이정", "이정"),
        "dir": _col(df, "방향"),
        "dead": _col(df, "사망"),
        "injured": _col(df, "부상"),
        "cause": _col(df, "원인"),
        "lat": _col(df, "위도"),
        "lon": _col(df, "경도"),
    }
    if not c["road"] or not c["km"]:
        raise ValueError(f"{path.name}: '노선명'과 '사고발생이정' 컬럼이 필요합니다. 현재 컬럼: {list(df.columns)}")
    rows = []
    for i, rec in enumerate(df.to_dict("records")):
        get = lambda k: (str(rec[c[k]]).strip() if c[k] and pd.notna(rec[c[k]]) else "")
        try:
            km = float(get("km"))
        except ValueError:
            continue
        date = _norm_date(get("year"), get("date"))
        row = {
            "id": i,
            "road": get("road"),
            "roadKey": norm_road(get("road")),
            "km": km,
            "direction": get("dir"),
            "date": date,
            "time": _norm_time(get("time")),
            "dead": _int(get("dead")),
            "injured": _int(get("injured")),
            "cause": get("cause"),
        }
        if c["lat"] and c["lon"] and get("lat") and get("lon"):
            row["lat"], row["lon"] = float(get("lat")), float(get("lon"))
        rows.append(row)
    by_road: dict[str, list] = {}
    for r in rows:
        by_road.setdefault(r["roadKey"], []).append(r)
    dates = sorted(r["date"] for r in rows if re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["date"] or ""))
    period = (dates[0], dates[-1]) if dates else None
    return Accidents(rows, by_road, path.name, bool(c["lat"] and c["lon"]), period)


def _int(s: str) -> int:
    try:
        return int(float(s))
    except ValueError:
        return 0


def _norm_date(year: str, date: str) -> str:
    """'2024-03-02', '20240302', '2024.3.2', '03-02'(+연도) → 'YYYY-MM-DD'."""
    digits = re.findall(r"\d+", date)
    if len(digits) == 1 and len(digits[0]) == 8:
        d = digits[0]
        return f"{d[:4]}-{d[4:6]}-{d[6:]}"
    if len(digits) == 3:
        y, m, d = digits
        return f"{int(y):04d}-{int(m):02d}-{int(d):02d}"
    if len(digits) == 2 and year:
        return f"{int(year):04d}-{int(digits[0]):02d}-{int(digits[1]):02d}"
    return date


def _norm_time(t: str) -> str:
    digits = re.findall(r"\d+", t)
    if len(digits) >= 2:
        return f"{int(digits[0]):02d}:{int(digits[1]):02d}"
    if len(digits) == 1:
        d = digits[0]
        if len(d) <= 2:
            return f"{int(d):02d}:00"
        d = d.zfill(4)
        return f"{d[:2]}:{d[2:4]}"
    return ""


def route_spans(index: geo.PolylineIndex, mp: Mileposts) -> list[dict]:
    """경로선 위를 지나는 노선별 이정 구간. [{roadKey, fromKm, toKm, increasing, points}]"""
    x0, y0, x1, y1 = index.bbox
    pad = 0.01
    spans = []
    for road, sections in mp.by_road.items():
        for sec in sections:
            spans.extend(_section_spans(index, road, sec, (x0 - pad, y0 - pad, x1 + pad, y1 + pad)))
    return spans


def _section_spans(index: geo.PolylineIndex, road: str, sec: Section, box) -> list[dict]:
    bx0, by0, bx1, by1 = box
    on = []
    for km, lon, lat in sec.points:
        if not (bx0 <= lon <= bx1 and by0 <= lat <= by1):
            continue
        hit = index.nearest(lon, lat)
        if hit and hit[0] <= NEAR_M:
            on.append((km, lon, lat, hit[1]))
    # 연속된 이정끼리 묶는다
    spans = []
    run: list = []
    for p in on + [None]:
        if p is not None and (not run or p[0] - run[-1][0] <= MAX_GAP_KM):
            run.append(p)
            continue
        if run and run[-1][0] - run[0][0] >= MIN_SPAN_KM:
            spans.append(
                {
                    "roadKey": road,
                    "section": sec,
                    "fromKm": run[0][0],
                    "toKm": run[-1][0],
                    # 경로 진행(시작점에서 멀어짐)에 따라 이정이 커지는지
                    "increasing": run[-1][3] > run[0][3],
                    "points": run,
                }
            )
        run = [p] if p is not None else []
    return spans


def _direction_ok(direction: str, sec: Section, siblings: list[Section]) -> bool:
    """같은 노선 키에 이정이 따로 매겨진 구간이 있으면(예: 남해선 영암순천·순천부산), 방향 지명으로 구간을 가린다."""
    if not sec.places or not direction:
        return True
    if direction in sec.places:
        return True
    return not any(direction in s.places for s in siblings if s is not sec)


# ---------- 방향 ----------
# 사고 CSV '방향'은 행선지 지명(경부선: 서울·부산)이다. 지명 좌표를 그 노선 이정 위로 옮겨,
# 사고 지점에서 그 지명으로 가려면 이정이 커지는지 작아지는지로 바꾼다. 지명 좌표는 TMAP 장소검색으로 찾고 사람이 확인했다.
MID_KM = 15.0  # 지명이 노선에서 이보다 가깝고 양 끝에서 MID_PART·MID_KM보다 멀면 '구간 중간 지명'으로 본다
MID_PART = 0.25
RING_M = 3000  # 구간 시점과 종점이 이보다 가까우면 순환선으로 본다
AT_PLACE_KM = 0.5  # 지명 바로 옆 사고는 방향을 정하지 않는다


def load_places(path: Path) -> dict[str, tuple[float, float]]:
    """방향 지명 → (경도, 위도). data/direction_places.csv (TMAP 장소검색으로 만들고 사람이 확인한 표)."""
    df = _read_csv(path)
    return {
        str(r["지명"]).strip(): (float(r["경도"]), float(r["위도"]))
        for r in df.to_dict("records")
        if pd.notna(r["지명"]) and pd.notna(r["경도"]) and pd.notna(r["위도"])
    }


def toward_increasing(sec: Section, place: tuple[float, float] | None, km: float) -> bool | None:
    """사고 지점(km)에서 지명 쪽으로 가는 길이 이정 증가 방향이면 True, 감소면 False, 정할 수 없으면 None."""
    if place is None:
        return None
    lo, hi = sec.points[0][0], sec.points[-1][0]
    length = hi - lo
    near = min(sec.points, key=lambda p: geo.haversine(place[0], place[1], p[1], p[2]))
    pk = near[0]
    first, last = sec.points[0], sec.points[-1]
    if geo.haversine(first[1], first[2], last[1], last[2]) < RING_M and length > 0:
        # 순환선: 지명까지 더 짧은 쪽으로 간다. 거의 반대편이면 정하지 않는다.
        d = (pk - km) % length
        if abs(d - length / 2) < 0.1 * length:
            return None
        return d < length / 2
    edge = max(MID_PART * length, MID_KM)
    on_road = geo.haversine(place[0], place[1], near[1], near[2]) <= MID_KM * 1000
    if on_road and pk - lo > edge and hi - pk > edge:
        # 구간 중간 지명(예: 청주영덕선의 상주): 사고 지점이 지명 앞이냐 뒤냐로 갈린다
        if abs(pk - km) < AT_PLACE_KM:
            return None
        return pk > km
    # 그 밖에는 행선지가 노선 끝 어느 쪽인지로 정한다 (시점·종점 중 직선거리가 가까운 쪽)
    return geo.haversine(place[0], place[1], last[1], last[2]) < geo.haversine(place[0], place[1], first[1], first[2])


def _locate(points: list, km: float) -> tuple[float, float]:
    kms = [p[0] for p in points]
    i = bisect_left(kms, km)
    if i <= 0:
        return points[0][1], points[0][2]
    if i >= len(points):
        return points[-1][1], points[-1][2]
    a, b = points[i - 1], points[i]
    t = 0 if b[0] == a[0] else (km - a[0]) / (b[0] - a[0])
    return a[1] + t * (b[1] - a[1]), a[2] + t * (b[2] - a[2])


CONFIRM_KM = 3.0  # 경로 고속도로 이름에 없는 노선은 이보다 길게 겹칠 때만 인정한다


def _keep_spans(spans: list[dict], route_roads: list[str] | None) -> list[dict]:
    """분기점 근처에서 잠깐 겹친 노선을 거르고, 합본·분할본으로 중복 수록된 구간은 넓은 쪽 하나만 남긴다."""
    if route_roads is not None:
        keys = {norm_road(n) for n in route_roads}
        spans = [s for s in spans if s["roadKey"] in keys or s["toKm"] - s["fromKm"] >= CONFIRM_KM]
    spans = sorted(spans, key=lambda s: s["fromKm"] - s["toKm"])  # 긴 구간부터
    kept: list[dict] = []
    for s in spans:
        inside = any(
            k["roadKey"] == s["roadKey"] and k["fromKm"] - 0.2 <= s["fromKm"] and s["toKm"] <= k["toKm"] + 0.2
            and k["section"].places == s["section"].places
            for k in kept
        )
        if not inside:
            kept.append(s)
    return kept


def match(
    index: geo.PolylineIndex, acc: Accidents, mp: Mileposts | None, route_roads: list[str] | None = None,
    places: dict[str, tuple[float, float]] | None = None,
) -> dict:
    """경로에 해당하는 사고 목록(최신순)과 노선별 요약. route_roads는 경로 API가 알려준 고속도로 이름들.

    places(방향 지명 좌표)가 있으면 경로 진행 방향과 반대쪽 차로의 사고는 뺀다. 방향을 정할 수 없는 사고는 남긴다.
    """
    matched: dict[int, dict] = {}  # 사고 번호 → 사고 (겹치는 구간에서 두 번 세지 않게)
    opposite: set[int] = set()  # 반대 차로라서 뺀 사고
    roads = []
    covered = []  # 사고 자료(이정)가 있는 경로 위 범위 [시작 m, 끝 m]
    if mp is not None:
        for sp in _keep_spans(route_spans(index, mp), route_roads):
            if sp["roadKey"] in acc.by_road:  # 이정 좌표만 있고 사고 기록이 없는 노선(예: 인천국제공항)은 덮인 것으로 보지 않는다
                alongs = [p[3] for p in sp["points"]]
                covered.append([min(alongs), max(alongs)])
            travel = "이정 증가 방향" if sp["increasing"] else "이정 감소 방향"
            roads.append({"road": sp["section"].name, "fromKm": sp["fromKm"], "toKm": sp["toKm"], "travel": travel})
            siblings = mp.by_road[sp["roadKey"]]
            for a in acc.by_road.get(sp["roadKey"], []):
                if a["id"] in matched or not (sp["fromKm"] - 0.05 <= a["km"] <= sp["toKm"] + 0.05):
                    continue
                if not _direction_ok(a["direction"], sp["section"], siblings):
                    continue
                same = None
                if places is not None:
                    same = toward_increasing(sp["section"], places.get(a["direction"]), a["km"])
                    if same is not None:
                        same = same == sp["increasing"]
                    if same is False:
                        opposite.add(a["id"])
                        continue
                lon, lat = _locate(sp["points"], a["km"])
                matched[a["id"]] = {**a, "lon": lon, "lat": lat, "travel": travel, "sameDir": same}
    elif acc.has_coords:
        for a in acc.rows:
            if "lat" in a:
                hit = index.nearest(a["lon"], a["lat"])
                if hit and hit[0] <= NEAR_M:
                    matched[a["id"]] = dict(a)
    opposite -= matched.keys()  # 다른 구간에서 같은 방향으로 붙은 사고는 빼지 않은 것이다
    matched = sorted(matched.values(), key=lambda a: (a["date"], a["time"]), reverse=True)
    return {
        "available": True,
        # 진행 방향 필터: applied면 반대 차로 사고(opposite건)를 뺐고, 방향을 정하지 못한 unknown건은 남겼다
        "direction": {
            "applied": places is not None and mp is not None,
            "opposite": len(opposite),
            "unknown": sum(1 for a in matched if a.get("sameDir") is None),
        },
        "total": len(matched),
        "dead": sum(a["dead"] for a in matched),
        "injured": sum(a["injured"] for a in matched),
        "spans": roads,
        "items": matched[:50],
        # 모의 주행 알림용: 매칭된 사고 전체의 위치만 가볍게
        "points": [
            {"lon": round(a["lon"], 5), "lat": round(a["lat"], 5), "dead": a["dead"], "injured": a["injured"],
             "cause": a["cause"], "date": a["date"], "time": a["time"], "road": a["road"], "km": a["km"]}
            for a in matched
            if "lon" in a
        ],
        "latest": matched[0]["date"] if matched else None,
        "covered": covered if mp is not None else None,
    }


GAP_PAD_M = 300  # 이정 점 간격·분기점 오차
GAP_MIN_M = 2000  # 이보다 짧은 빈틈은 알리지 않는다


def uncovered(road_spans: list, covered: list | None) -> list[dict]:
    """경로의 고속도로 구간 중 사고 자료(도로공사 이정)가 없는 부분. 민자고속도로가 대표적이다.

    road_spans: [[이름, 시작 m, 끝 m]] (TMAP), covered: [[시작 m, 끝 m]] (match 결과)
    """
    if covered is None:
        return []
    cov = sorted([a - GAP_PAD_M, b + GAP_PAD_M] for a, b in covered)
    merged: list = []
    for a, b in cov:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    gaps: list[dict] = []
    for name, a, b in road_spans:
        parts, cur = [], a
        for ca, cb in merged:
            if cb <= cur or ca >= b:
                continue
            if ca > cur:
                parts.append((cur, ca))
            cur = max(cur, cb)
        if cur < b:
            parts.append((cur, b))
        for pa, pb in parts:
            if gaps and gaps[-1]["name"] == name and pa - gaps[-1]["toM"] < 1000:
                gaps[-1]["toM"] = pb
            else:
                gaps.append({"name": name, "fromM": pa, "toM": pb})
    out = []
    for g in gaps:
        if g["toM"] - g["fromM"] >= GAP_MIN_M:
            out.append({"name": g["name"], "fromM": round(g["fromM"]), "toM": round(g["toM"]), "km": round((g["toM"] - g["fromM"]) / 1000, 1)})
    return out
