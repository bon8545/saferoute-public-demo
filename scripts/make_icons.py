"""앱 아이콘을 만든다: 숲색 바탕 + 민트 방패 + 방패 안의 대문자 S 모양 도로(가운데 흰 점선).

    python scripts/make_icons.py

만드는 파일(static/icons/):
  icon-192.png, icon-512.png   브라우저 탭·앱 아이콘(둥근 모서리)
  maskable-512.png             안드로이드 홈 화면(모서리 없이 꽉 채움, 그림은 안전 영역 안)
  apple-touch-icon.png         아이폰 홈 화면(180px, 꽉 채움)
  saferoute.ico                Windows 바탕화면 바로가기(16~256px)
  saferoute.svg                원본 벡터
모양은 512×512 좌표 하나로 정의하고, PNG와 SVG가 같은 좌표를 쓴다.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "static" / "icons"
INK, MINT, PAPER = "#14382b", "#7fd1a8", "#f5f7f4"


def cubic(p0, p1, p2, p3, n):
    pts = []
    for i in range(n + 1):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t**2, t**3
        pts.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return pts


# 방패: 위가 평평하고 아래가 뾰족
SHIELD = ([(256, 84), (398, 138), (398, 262)]
          + cubic((398, 262), (398, 356), (336, 414), (256, 446), 40)[1:]
          + cubic((256, 446), (176, 414), (114, 356), (114, 262), 40)[1:]
          + [(114, 138)])

# 도로 가운데 선: 영문 대문자 S 모양. 아래 왼쪽 끝(가까움)에서 시작해
# 아래 굽이 → 가운데 사선 → 위 굽이를 지나 위 오른쪽 끝(멀리)에서 끝난다. 3차 베지어 3개.
SEGS = [
    ((150, 392), (204, 446), (352, 444), (344, 352)),   # 아래 굽이(방패 아래로 살짝 나간다)
    ((344, 352), (338, 290), (184, 300), (176, 226)),   # 가운데 사선
    ((176, 226), (168, 150), (300, 132), (346, 178)),   # 위 굽이
]
HW_NEAR, HW_FAR = 40, 20  # 도로 반폭: 가까울수록 넓다(원근)

_PTS: list = []
_LEN: list = []


def _build():
    """곡선을 촘촘한 점으로 바꾸고 누적 길이를 잰다(길이 기준으로 위치를 찾게)."""
    _PTS.clear(); _LEN.clear()
    for k, seg in enumerate(SEGS):
        pts = cubic(*seg, 300)
        _PTS.extend(pts if k == 0 else pts[1:])
    total = 0.0
    for k, p in enumerate(_PTS):
        if k:
            total += math.dist(p, _PTS[k - 1])
        _LEN.append(total)


def _center(t):
    """전체 길이의 t(0~1) 위치의 점과 법선."""
    if not _PTS:
        _build()
    s = max(0.0, min(1.0, t)) * _LEN[-1]
    lo, hi = 0, len(_LEN) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if _LEN[mid] < s:
            lo = mid
        else:
            hi = mid
    seg = (_LEN[hi] - _LEN[lo]) or 1
    f = (s - _LEN[lo]) / seg
    (x0, y0), (x1, y1) = _PTS[lo], _PTS[hi]
    a, b = _PTS[max(lo - 2, 0)], _PTS[min(hi + 2, len(_PTS) - 1)]
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy) or 1
    return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f, -dy / L, dx / L


def _hw(t):
    # 멀어질수록 조금씩 좁아지게(원근감은 살리되 글자 S가 읽히도록 약하게)
    return HW_FAR + (HW_NEAR - HW_FAR) * (1 - t)


def strip(t0, t1, scale=1.0, n=120):
    """가운데 선의 t0~t1 구간을 반폭 _hw×scale로 두껍게 만든 다각형."""
    left, right = [], []
    for i in range(n + 1):
        t = t0 + (t1 - t0) * i / n
        x, y, nx, ny = _center(t)
        w = _hw(t) * scale
        left.append((x + nx * w, y + ny * w))
        right.append((x - nx * w, y - ny * w))
    return left + right[::-1]


def dashes():
    """가운데 점선: 멀어질수록 짧고 촘촘하게."""
    out, t = [], 0.04
    while t < 0.9:
        length = 0.085 * (1 - t) + 0.025
        out.append(strip(t, min(t + length * 0.55, 0.92), 0.12, 12))
        t += length
    return out


def svg() -> str:
    def path(pts):
        return "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts) + " Z"
    dash = "".join(f'<path d="{path(p)}" fill="{PAPER}"/>' for p in dashes())
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
            f'<defs><clipPath id="s"><path d="{path(SHIELD)}"/></clipPath></defs>'
            f'<rect width="512" height="512" rx="112" fill="{INK}"/>'
            f'<path d="{path(SHIELD)}" fill="{MINT}"/>'
            f'<g clip-path="url(#s)"><path d="{path(strip(0, 1, 1, 400))}" fill="{INK}"/>{dash}</g></svg>')


def draw(size: int, full: bool) -> Image.Image:
    """full=True면 모서리 없이 꽉 채우고 그림을 안전 영역(80%) 안으로 줄인다."""
    s = 4
    W = size * s
    k = (0.8 if full else 1.0) * W / 512
    o = (W - 512 * k) / 2

    def P(pts):
        return [(o + x * k, o + y * k) for x, y in pts]

    img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if full:
        d.rectangle([0, 0, W, W], fill=INK)
    else:
        d.rounded_rectangle([0, 0, W - 1, W - 1], radius=int(W * 112 / 512), fill=INK)
    d.polygon(P(SHIELD), fill=MINT)
    # 도로와 점선은 방패 밖으로 나가지 않게 방패 모양으로 잘라 붙인다
    layer = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.polygon(P(strip(0, 1, 1, 400)), fill=INK)
    for p in dashes():
        ld.polygon(P(p), fill=PAPER)
    mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(mask).polygon(P(SHIELD), fill=255)
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), mask))
    img.alpha_composite(layer)
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, size, full in [("icon-192.png", 192, False), ("icon-512.png", 512, False),
                             ("maskable-512.png", 512, True), ("apple-touch-icon.png", 180, True)]:
        draw(size, full).save(OUT / name)
        print("wrote", name)
    draw(256, False).save(OUT / "saferoute.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    (OUT / "saferoute.svg").write_text(svg(), encoding="utf-8")
    print("wrote saferoute.ico, saferoute.svg")
