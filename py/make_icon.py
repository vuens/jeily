"""把生成的原图做成应用图标：裁到圆角方块 + 透明底，输出 app.png / app.ico。

跑一次就够，产物提交到 assets/：
    python make_icon.py assets/raw_icon.png
"""

from __future__ import annotations

import os
import sys

from PIL import Image, ImageDraw, ImageFilter

SIZES = [256, 128, 96, 64, 48, 40, 32, 24, 20, 16]


def find_box(img: Image.Image) -> tuple[int, int, int, int]:
    """找蓝色底板的外接矩形：把「接近白」的像素当背景。"""
    rgb = img.convert("RGB")
    w, h = rgb.size
    px = rgb.load()
    minx, miny, maxx, maxy = w, h, -1, -1
    step = max(1, w // 400)
    for y in range(0, h, step):
        for x in range(0, w, step):
            r, g, b = px[x, y]
            if not (r > 238 and g > 238 and b > 238):
                if x < minx:
                    minx = x
                if y < miny:
                    miny = y
                if x > maxx:
                    maxx = x
                if y > maxy:
                    maxy = y
    if maxx < 0:
        return 0, 0, w, h
    return minx, miny, maxx + 1, maxy + 1


def rounded(img: Image.Image, radius_ratio: float = 0.225) -> Image.Image:
    size = img.size[0]
    mask = Image.new("L", (size * 4, size * 4), 0)
    draw = ImageDraw.Draw(mask)
    r = int(size * 4 * radius_ratio)
    draw.rounded_rectangle([0, 0, size * 4 - 1, size * 4 - 1], radius=r, fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


def main() -> int:
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join("assets", "raw_icon.png")
    here = os.path.dirname(os.path.abspath(__file__))
    src = src if os.path.isabs(src) else os.path.join(here, src)
    img = Image.open(src).convert("RGB")
    box = find_box(img)
    crop = img.crop(box)
    # 裁成正方形（居中补边）
    side = max(crop.size)
    canvas = Image.new("RGB", (side, side), (255, 255, 255))
    canvas.paste(crop, ((side - crop.size[0]) // 2, (side - crop.size[1]) // 2))
    canvas = canvas.resize((1024, 1024), Image.LANCZOS)
    # 轻微锐化，让 16/32px 下边缘更利
    canvas = canvas.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))
    icon = rounded(canvas, 0.225)

    png = os.path.join(here, "assets", "app.png")
    ico = os.path.join(here, "assets", "app.ico")
    icon.save(png, "PNG")
    icon.save(ico, "ICO", sizes=[(s, s) for s in SIZES])
    print("PNG %s %s" % (png, icon.size))
    print("ICO %s sizes=%s" % (ico, SIZES))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
