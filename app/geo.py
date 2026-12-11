"""경위도(WGS84) 좌표 계산 도우미. 좌표는 항상 (lon, lat) 순서."""
from __future__ import annotations

import math

EARTH_R = 6_371_000.0


def haversine(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(math.sqrt(a))


def length(coords: list[tuple[float, float]]) -> float:
    return sum(haversine(*coords[i], *coords[i + 1]) for i in range(len(coords) - 1))


def thin(coords: list[tuple[float, float]], min_step_m: float) -> list[tuple[float, float]]:
    """연속 점 사이 간격이 min_step_m 이상이 되도록 점을 줄인다. 첫 점과 끝 점은 유지."""
    if len(coords) <= 2:
        return list(coords)
    out = [coords[0]]
    for c in coords[1:-1]:
        if haversine(*out[-1], *c) >= min_step_m:
            out.append(c)
    out.append(coords[-1])
    return out


def to_linestrings(coords: list[tuple[float, float]], max_chars: int = 3900) -> list[str]:
    """`LineString(lon lat,lon lat,...)` 문자열로 나눈다. 조각끼리 끝점을 공유해 구간이 끊기지 않게 한다."""
    parts: list[str] = []
    cur: list[str] = []
    for lon, lat in coords:
        token = f"{lon:.6f} {lat:.6f}"
        if cur and len("LineString()") + len(",".join(cur + [token])) > max_chars:
            parts.append(f"LineString({','.join(cur)})")
            cur = [cur[-1]]
        cur.append(token)
    if len(cur) >= 2:
        parts.append(f"LineString({','.join(cur)})")
    return parts


def parse_linestring(text: str) -> list[tuple[float, float]]:
    """'(x y,x y)' 또는 'LINESTRING(x y, x y)' 형태를 좌표 목록으로 바꾼다."""
    body = text[text.find("(") + 1 : text.rfind(")")] if "(" in text else text
    out = []
    for pair in body.split(","):
        xy = pair.split()
        if len(xy) >= 2:
            out.append((float(xy[0]), float(xy[1])))
    return out


class PolylineIndex:
    """경로선 주변 점을 빠르게 찾기 위한 격자 색인 (격자 약 1km)."""

    CELL = 0.01

    def __init__(self, coords: list[tuple[float, float]]):
        self.coords = coords
        lat0 = sum(c[1] for c in coords) / len(coords)
        self.kx = math.cos(math.radians(lat0)) * 111_320.0
        self.ky = 110_540.0
        # 경로 시작점부터 각 꼭짓점까지 누적 거리
        self.cum = [0.0]
        for i in range(len(coords) - 1):
            self.cum.append(self.cum[-1] + haversine(*coords[i], *coords[i + 1]))
        self.grid: dict[tuple[int, int], list[int]] = {}
        for i in range(len(coords) - 1):
            (x1, y1), (x2, y2) = coords[i], coords[i + 1]
            for gx in range(self._g(min(x1, x2)), self._g(max(x1, x2)) + 1):
                for gy in range(self._g(min(y1, y2)), self._g(max(y1, y2)) + 1):
                    self.grid.setdefault((gx, gy), []).append(i)
        xs = [c[0] for c in coords]
        ys = [c[1] for c in coords]
        self.bbox = (min(xs), min(ys), max(xs), max(ys))

    def _g(self, v: float) -> int:
        return math.floor(v / self.CELL)

    def nearest(self, lon: float, lat: float) -> tuple[float, float] | None:
        """(경로선까지 거리 m, 경로 시작점부터의 거리 m). 근처 격자에 선이 없으면 None."""
        hit = self.nearest_side(lon, lat)
        return hit[:2] if hit else None

    def nearest_side(self, lon: float, lat: float) -> tuple[float, float, float] | None:
        """nearest에 진행 방향 기준 옆 거리(m, 오른쪽 +, 왼쪽 -)를 더한 것."""
        gx, gy = self._g(lon), self._g(lat)
        seg_ids = set()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                seg_ids.update(self.grid.get((gx + dx, gy + dy), ()))
        best = None
        for i in seg_ids:
            (x1, y1), (x2, y2) = self.coords[i], self.coords[i + 1]
            ax, ay = (x2 - x1) * self.kx, (y2 - y1) * self.ky
            px, py = (lon - x1) * self.kx, (lat - y1) * self.ky
            seg2 = ax * ax + ay * ay
            t = 0.0 if seg2 == 0 else max(0.0, min(1.0, (px * ax + py * ay) / seg2))
            dx, dy = px - t * ax, py - t * ay
            d = math.hypot(dx, dy)
            if best is None or d < best[0]:
                side = -1.0 if ax * py - ay * px > 0 else 1.0  # 외적이 +면 진행 방향의 왼쪽
                best = (d, self.cum[i] + t * math.sqrt(seg2), side * d)
        return best
