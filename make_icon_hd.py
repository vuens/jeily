"""重画「捷易理」应用图标：纯代码矢量式绘制，每个尺寸单独渲染（8 倍超采样后 LANCZOS），
不再从一张 AI 位图往下缩，所以 16/24/32 也是利的。

版式照旧图实测比例（1024 设计稿）：
    外边距 158 / 格间距 68~69 / 格子 191 / 首行 y=160 / 药丸 (145,684)-(880,865) / 闪电 99×123

产物（assets/）：
    app.ico   16..256 共 10 帧（PNG 压缩帧，带 alpha）
    app.png   1024 预览图

用法：
    python make_icon_hd.py            # 出图标
    python make_icon_hd.py --sheet    # 额外出 shots/26-图标-各尺寸.png
"""

from __future__ import annotations

import io
import os
import struct
import sys

from PIL import Image, ImageDraw

import icon_layout as L

HERE = os.path.dirname(os.path.abspath(__file__))
ICO_SIZES = [256, 128, 96, 64, 48, 40, 32, 24, 20, 16]

TOP, BOTTOM, BOLT = L.TOP, L.BOTTOM, L.BOLT
WHITE = (255, 255, 255)


def _gradient(size: int) -> Image.Image:
    """竖直渐变 + 顶部极淡高光（按 alpha 渐隐，不留边线）。"""
    col = Image.new("RGB", (1, size))
    px = col.load()
    for y in range(size):
        t = y / max(1, size - 1)
        px[0, y] = tuple(int(round(TOP[i] + (BOTTOM[i] - TOP[i]) * t)) for i in range(3))
    img = col.resize((size, size), Image.BILINEAR).convert("RGBA")

    gloss = Image.new("L", (1, size))
    gp = gloss.load()
    for y in range(size):
        t = y / max(1, size - 1)
        gp[0, y] = 0 if t > 0.40 else int(round(14 * (1.0 - t / 0.40)))
    gloss = gloss.resize((size, size), Image.BILINEAR)
    overlay = Image.new("RGBA", (size, size), (255, 255, 255, 0))
    overlay.putalpha(gloss)
    img.alpha_composite(overlay)
    return img


def _rounded_mask(size: int, radius: float) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return mask


def render(size: int) -> Image.Image:
    lay = L.layout(size)
    ss = 8 if size <= 96 else 4
    W = size * ss

    canvas = _gradient(W)
    canvas.putalpha(_rounded_mask(W, L.OUTER_RADIUS * W))
    d = ImageDraw.Draw(canvas)

    margin, gap = lay["margin"] * W, lay["gap"] * W
    top_y = lay["top"] * W
    tile = (W - 2 * margin - 2 * gap) / 3.0
    tile_r = max(1.0 * ss, lay["tile_r"] * W)

    for row in range(2):
        y0 = top_y + row * (tile + gap)
        for col in range(3):
            x0 = margin + col * (tile + gap)
            d.rounded_rectangle([x0, y0, x0 + tile, y0 + tile], radius=tile_r, fill=WHITE)

    pill = lay["pill"]
    if not pill:
        return canvas.resize((size, size), Image.LANCZOS)

    pill_l, pill_y0, pill_r, pill_y1 = (v * W for v in pill)
    d.rounded_rectangle([pill_l, pill_y0, pill_r, pill_y1], radius=(pill_y1 - pill_y0) / 2.0, fill=WHITE)

    if not lay["bolt"]:
        return canvas.resize((size, size), Image.LANCZOS)

    ph = pill_y1 - pill_y0
    bh = lay["bolt"] * ph
    cx, cy = (pill_l + pill_r) / 2.0, (pill_y0 + pill_y1) / 2.0 + ph * 0.010
    d.polygon(L.bolt_points(cx, cy, bh, lay["grow"]), fill=BOLT)

    return canvas.resize((size, size), Image.LANCZOS)


def contact_sheet(frames: dict) -> Image.Image:
    pad, gap = 26, 20
    sizes = [16, 20, 24, 32, 48, 64, 96, 128, 256]
    zoom = {16: 4, 20: 4, 24: 3, 32: 2, 48: 2, 64: 1, 96: 1, 128: 1, 256: 1}
    cells = [frames[s].resize((s * zoom[s], s * zoom[s]), Image.LANCZOS) for s in sizes]
    w = pad * 2 + sum(c.size[0] for c in cells) + gap * (len(cells) - 1)
    h = max(c.size[1] for c in cells) + pad * 2
    sheet = Image.new("RGB", (w, h * 2), (250, 251, 253))
    ImageDraw.Draw(sheet).rectangle([0, h, w, h * 2], fill=(24, 26, 31))
    for r in range(2):
        x = pad
        for c in cells:
            sheet.paste(c, (x, r * h + pad), c)
            x += c.size[0] + gap
    return sheet


def _dib_bytes(img: Image.Image) -> bytes:
    """把一帧写成 32bpp DIB（BMP）载荷：老程序（.NET 的 System.Drawing.Icon 等）

    不认 PNG 压缩帧，小尺寸走 DIB 最稳。像素自底向上，AND 掩码全 0（靠 alpha）。
    """
    w, h = img.size
    px = img.convert("RGBA").load()
    rows = []
    for y in range(h - 1, -1, -1):
        row = bytearray()
        for x in range(w):
            r, g, b, a = px[x, y]
            row += bytes((b, g, r, a))
        rows.append(bytes(row))
    pixels = b"".join(rows)
    mask_row = ((w + 31) // 32) * 4
    mask = b"\x00" * (mask_row * h)
    header = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, len(pixels) + len(mask), 0, 0, 0, 0)
    return header + pixels + mask


def write_ico(path: str, frames: dict) -> None:
    """手写 ICO 容器：小尺寸塞 32bpp DIB 帧，128/256 塞 PNG 帧。

    不能用 Pillow 的 `save(ico, sizes=[...])`——那条路只吃一张图，
    内部是拿 256 往下缩，等于又变回「一张位图缩到 16px」的糊法。
    """
    sizes = sorted(frames, reverse=True)
    blobs = []
    for s in sizes:
        if s <= 96:
            blobs.append(_dib_bytes(frames[s]))
        else:
            buf = io.BytesIO()
            frames[s].save(buf, "PNG", optimize=True)
            blobs.append(buf.getvalue())

    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries, data = b"", b""
    for s, blob in zip(sizes, blobs):
        dim = 0 if s >= 256 else s
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
        data += blob
    with open(path, "wb") as fh:
        fh.write(header + entries + data)


def main() -> int:
    frames = {s: render(s) for s in ICO_SIZES}
    png = os.path.join(HERE, "assets", "app.png")
    ico = os.path.join(HERE, "assets", "app.ico")
    frames[256].resize((1024, 1024), Image.LANCZOS).save(png, "PNG")
    write_ico(ico, frames)
    print("PNG", png)
    print("ICO", ico, "sizes=", ICO_SIZES)

    if "--sheet" in sys.argv:
        out = os.path.join(HERE, "shots", "26-图标-各尺寸.png")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        contact_sheet(frames).save(out)
        print("SHEET", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
