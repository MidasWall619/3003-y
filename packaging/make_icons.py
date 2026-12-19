"""Draw the smpak app icon and export .png / .icns / .ico.

Run from the repo root:  python packaging/make_icons.py
Needs: cairocffi, Pillow.
"""
import io
import math
import os

import cairocffi as cairo
from PIL import Image

OUT = os.path.join(os.path.dirname(__file__), "icons")
S = 1024


def rounded(ctx, x, y, w, h, r):
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    ctx.close_path()


def hexrgb(h, a=1.0):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (a,)


def draw() -> Image.Image:
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, S, S)
    c = cairo.Context(surf)
    # macOS-style tile: 824px body centred in 1024 with soft shadow
    m, body = 100, 824
    for i in range(24, 0, -2):
        rounded(c, m, m + 14, body, body, 185)
        c.set_source_rgba(0, 0, 0, 0.018 * (24 - i) / 24)
        c.set_line_width(i * 2)
        c.stroke()
    g = cairo.LinearGradient(0, m, 0, m + body)
    g.add_color_stop_rgba(0, *hexrgb("#2b2838"))
    g.add_color_stop_rgba(1, *hexrgb("#15131c"))
    rounded(c, m, m, body, body, 185)
    c.set_source(g)
    c.fill()

    # cartridge body (generic shape: wide top with grip ridges, narrower base)
    cx, top, w, h = S / 2, 230, 560, 470
    c.move_to(cx - w / 2 + 40, top)
    c.line_to(cx + w / 2 - 40, top)
    c.curve_to(cx + w / 2, top, cx + w / 2, top, cx + w / 2, top + 40)
    c.line_to(cx + w / 2, top + h - 70)
    c.line_to(cx + w / 2 - 50, top + h)
    c.line_to(cx - w / 2 + 50, top + h)
    c.line_to(cx - w / 2, top + h - 70)
    c.line_to(cx - w / 2, top + 40)
    c.curve_to(cx - w / 2, top, cx - w / 2, top, cx - w / 2 + 40, top)
    c.close_path()
    g = cairo.LinearGradient(0, top, 0, top + h)
    g.add_color_stop_rgba(0, *hexrgb("#a79ce6"))
    g.add_color_stop_rgba(1, *hexrgb("#7366bf"))
    c.set_source(g)
    c.fill_preserve()
    c.set_source_rgba(1, 1, 1, 0.25)
    c.set_line_width(4)
    c.stroke()
    # grip ridges
    c.set_line_width(10)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    for i in range(5):
        y = top + 34 + i * 20
        c.move_to(cx - w / 2 + 36, y)
        c.line_to(cx - w / 2 + 86, y)
        c.move_to(cx + w / 2 - 86, y)
        c.line_to(cx + w / 2 - 36, y)
    c.set_source_rgba(0, 0, 0, 0.18)
    c.stroke()

    # label with a stepped (BRR-style) waveform and a loop bracket
    lx, ly, lw, lh = cx - 175, top + 40, 350, 300
    rounded(c, lx, ly, lw, lh, 28)
    c.set_source_rgba(*hexrgb("#121117"))
    c.fill()
    cols = ["#e0475b", "#f2c14e", "#4f8fe8", "#47b881"]
    n = 28
    mid = ly + lh / 2 + 10
    for i in range(n):
        t = i / (n - 1)
        amp = math.sin(t * math.pi * 3.2) * math.exp(-t * 1.1) * 95
        x = lx + 30 + i * (lw - 60) / n
        bar = (lw - 60) / n - 3
        c.rectangle(x, mid - max(abs(amp), 4), bar, max(abs(amp), 4) * 2)
        c.set_source_rgba(*hexrgb(cols[int(t * 3.999)]))
        c.fill()
    # loop bracket
    c.set_source_rgba(*hexrgb("#e9e6f2", 0.9))
    c.set_line_width(7)
    bx0, bx1, by = lx + lw * 0.55, lx + lw - 30, ly + 42
    c.move_to(bx0, by + 18)
    c.line_to(bx0, by)
    c.line_to(bx1, by)
    c.line_to(bx1, by + 18)
    c.stroke()
    c.move_to(bx1 - 2, by)
    c.line_to(bx1 - 20, by - 12)
    c.line_to(bx1 - 20, by + 12)
    c.close_path()
    c.fill()

    # contact edge
    c.set_source_rgba(*hexrgb("#4a4166"))
    c.rectangle(cx - 190, top + h - 30, 380, 20)
    c.fill()
    for i in range(18):
        c.rectangle(cx - 182 + i * 21, top + h - 28, 12, 16)
        c.set_source_rgba(*hexrgb("#d8b44a"))
        c.fill()

    # four button-colour dots, bottom right of the tile
    for i, col in enumerate(cols):
        c.arc(m + body - 190 + i * 42, m + body - 70, 15, 0, 2 * math.pi)
        c.set_source_rgba(*hexrgb(col))
        c.fill()

    buf = io.BytesIO()
    surf.write_to_png(buf)
    return Image.open(io.BytesIO(buf.getvalue())).convert("RGBA")


def main():
    os.makedirs(OUT, exist_ok=True)
    img = draw()
    img.save(os.path.join(OUT, "smpak.png"))
    img.save(os.path.join(OUT, "smpak.icns"))   # Pillow writes all standard ICNS sizes
    img.save(os.path.join(OUT, "smpak.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                                                    (128, 128), (256, 256)])
    print("wrote", sorted(os.listdir(OUT)))


if __name__ == "__main__":
    main()
