# -*- coding: utf-8 -*-
"""
Рисует всю графику приложения: иконку (.ico + .svg) и картинки кнопки.

Всё считается в «пространстве 512» и потом масштабируется, поэтому
любой размер получается чётким. Растр рисуется вчетверо крупнее нужного
и уменьшается — так края выходят гладкими, без лесенки.

Запуск: python make_assets.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).parent
ASSETS = HERE / "assets"

VIOLET = (124, 92, 255)
BLUE = (56, 132, 255)
RED_A = (239, 68, 68)
RED_B = (219, 39, 84)
GREY_A = (58, 58, 70)
GREY_B = (44, 44, 54)

SS = 4          # во сколько раз крупнее рисуем перед уменьшением

# --- геометрия микрофона в пространстве 512 ---
CAP = (200, 96, 312, 320)      # капсула
CAP_R = 56
ARC_C, ARC_R = (256, 268), 96  # дужка
STROKE = 26
STEM = (256, 364, 256, 400)    # ножка
BASE = (176, 399, 336, 425)    # подставка
MIC_TOP, MIC_BOTTOM = 96, 425
MIC_MID = (MIC_TOP + MIC_BOTTOM) / 2


def draw_mic(d: ImageDraw.ImageDraw, cx: float, cy: float, k: float,
             colour) -> None:
    """Микрофон с центром в (cx, cy), масштаб k относительно 512-й сетки."""
    def T(x, y):
        return cx + (x - 256) * k, cy + (y - MIC_MID) * k

    x0, y0 = T(CAP[0], CAP[1])
    x1, y1 = T(CAP[2], CAP[3])
    d.rounded_rectangle([x0, y0, x1, y1], radius=CAP_R * k, fill=colour)

    ax, ay = T(ARC_C[0], ARC_C[1])
    r = ARC_R * k
    cap_r = STROKE * k / 2
    # PIL наращивает толщину дуги ВНУТРЬ габарита, а в SVG обводка идёт
    # по центру линии. Расширяем габарит на полтолщины, чтобы совпало.
    outer = r + cap_r
    d.arc([ax - outer, ay - outer, ax + outer, ay + outer], start=0, end=180,
          fill=colour, width=round(STROKE * k))
    # концы дуги обрублены — скругляем их кружками ровно по радиусу
    for end_x in (ax - r, ax + r):
        d.ellipse([end_x - cap_r, ay - cap_r, end_x + cap_r, ay + cap_r],
                  fill=colour)

    sx0, sy0 = T(STEM[0] - STROKE / 2, STEM[1])
    sx1, sy1 = T(STEM[2] + STROKE / 2, STEM[3])
    d.rounded_rectangle([sx0, sy0, sx1, sy1], radius=cap_r, fill=colour)

    bx0, by0 = T(BASE[0], BASE[1])
    bx1, by1 = T(BASE[2], BASE[3])
    d.rounded_rectangle([bx0, by0, bx1, by1], radius=cap_r, fill=colour)


def diagonal_gradient(size: int, start, end) -> Image.Image:
    """Градиент по диагонали, из угла в угол."""
    small = Image.new("RGB", (64, 64))
    px = small.load()
    for y in range(64):
        for x in range(64):
            t = (x + y) / 126
            px[x, y] = tuple(round(start[i] + (end[i] - start[i]) * t)
                             for i in range(3))
    return small.resize((size, size), Image.BICUBIC)


def rounded_mask(size: int, radius: float) -> Image.Image:
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1],
                                        radius=radius, fill=255)
    return m


def build_icon() -> None:
    S = 1024
    bg = diagonal_gradient(S, VIOLET, BLUE).convert("RGBA")
    icon = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    icon.paste(bg, (0, 0), rounded_mask(S, S * 0.22))

    d = ImageDraw.Draw(icon)
    k = S / 512 * 0.78
    draw_mic(d, S / 2, S / 2, k, (255, 255, 255, 255))

    icon.save(HERE / "icon.ico", format="ICO",
              sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                     (64, 64), (128, 128), (256, 256)])
    icon.resize((512, 512), Image.LANCZOS).save(ASSETS / "icon.png")
    print("иконка:", HERE / "icon.ico")


def build_svg() -> None:
    """Векторная версия — для сайта, презентации, печати: не мылится нигде."""
    ax, ay, r = ARC_C[0], ARC_C[1], ARC_R
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="rgb{VIOLET}"/>
      <stop offset="1" stop-color="rgb{BLUE}"/>
    </linearGradient>
  </defs>
  <rect width="512" height="512" rx="113" fill="url(#g)"/>
  <g fill="none" stroke="#fff" stroke-width="{STROKE}" stroke-linecap="round">
    <path d="M {ax - r} {ay} a {r} {r} 0 0 0 {r * 2} 0"/>
    <path d="M {STEM[0]} {STEM[1]} V {STEM[3]}"/>
    <path d="M {BASE[0] + STROKE / 2} {(BASE[1] + BASE[3]) / 2} H {BASE[2] - STROKE / 2}"/>
  </g>
  <rect x="{CAP[0]}" y="{CAP[1]}" width="{CAP[2] - CAP[0]}" height="{CAP[3] - CAP[1]}" rx="{CAP_R}" fill="#fff"/>
</svg>
'''
    (HERE / "icon.svg").write_text(svg, encoding="utf-8")
    print("вектор:", HERE / "icon.svg")


def build_button(name: str, size: int, top, bottom, glyph: str,
                 ring: float = 0.0) -> None:
    """Одна картинка круглой кнопки. ring — радиус кольца сверх круга, 0..1."""
    S = size * SS
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    c = S / 2
    radius = S * 0.33

    if ring:
        rr = radius + ring * S * 0.09
        alpha = int(90 * (1 - ring))
        ImageDraw.Draw(img).ellipse([c - rr, c - rr, c + rr, c + rr],
                                    outline=top + (alpha,),
                                    width=max(2, round(S * 0.008)))

    circle = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    grad = diagonal_gradient(S, top, bottom).convert("RGBA")
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse([c - radius, c - radius, c + radius,
                                  c + radius], fill=255)
    circle.paste(grad, (0, 0), mask)
    img = Image.alpha_composite(img, circle)

    d = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    if glyph == "mic":
        draw_mic(d, c, c, radius * 2 * 0.62 / (MIC_BOTTOM - MIC_TOP), white)
    else:                                   # квадрат «стоп»
        s = radius * 0.42
        d.rounded_rectangle([c - s, c - s, c + s, c + s],
                            radius=s * 0.28, fill=white)

    img.resize((size, size), Image.LANCZOS).save(ASSETS / f"{name}.png")


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    build_icon()
    build_svg()

    build_button("btn_idle", 200, VIOLET, BLUE, "mic")
    build_button("btn_wait", 200, GREY_A, GREY_B, "mic")
    for i in range(10):
        build_button(f"btn_rec_{i:02d}", 200, RED_A, RED_B, "stop",
                     ring=i / 10)
    print("кнопки:", ASSETS)


if __name__ == "__main__":
    main()
