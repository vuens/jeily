"""图标版式的唯一真值：渐变底色、闪电多边形、各尺寸档位比例。

两处共用：
    make_icon_hd.py  —— 出 assets/app.ico / app.png（PIL 绘制）
    taskbar_pin.py   —— 任务栏小方块（QPainter 直接按物理像素绘制，不缩放位图）
比例都以 1024 设计稿为基准（当年从旧图实测来的：外边距 158、格间距 68、格子 191、
首行 y=160、药丸 145,684–880,865、闪电 99×123）。
"""

from __future__ import annotations

TOP = (40, 82, 212)      # 顶 #2852D4
BOTTOM = (64, 142, 244)  # 底 #408EF4
BOLT = (27, 61, 186)     # 闪电：底板深色（旧图取样 29,63,189）

# 闪电多边形，坐标系 99×123
BOLT_PTS = [(72, 0), (0, 70), (46, 70), (34, 122), (99, 44), (54, 44)]

OUTER_RADIUS = 0.224


def layout(size: float) -> dict:
    """按像素尺寸给出这一档的排版。

    返回键：
        margin/gap/top   外边距、格间距、首行 y（都是相对整宽的 0~1 比例）
        tile_r           格子圆角（比例）
        pill             (左, 上, 右, 下) 比例；None = 这一档不要药丸
        bolt             闪电高 / 药丸高；0 = 不画
        grow             闪电横向加粗倍数

    32px 以下不放药丸：那个高度塞不下闪电，画出来只是「白条 + 脏点」，
    不如让 6 格本身当标记。
    """
    s = float(size)
    if s >= 128:
        return dict(margin=0.1543, gap=0.0674, top=0.1563, tile_r=0.036,
                    pill=(0.1416, 0.6680, 0.8594, 0.8447), bolt=0.676, grow=1.0)
    if s >= 96:
        return dict(margin=0.1530, gap=0.0670, top=0.1550, tile_r=0.036,
                    pill=(0.1390, 0.6660, 0.8610, 0.8460), bolt=0.740, grow=1.02)
    if s >= 64:
        return dict(margin=0.150, gap=0.066, top=0.153, tile_r=0.038,
                    pill=(0.136, 0.664, 0.864, 0.847), bolt=0.850, grow=1.05)
    if s >= 40:
        return dict(margin=0.146, gap=0.064, top=0.150, tile_r=0.042,
                    pill=(0.132, 0.660, 0.868, 0.850), bolt=0.920, grow=1.10)
    if s >= 32:
        return dict(margin=0.126, gap=0.080, top=0.125, tile_r=0.050,
                    pill=(0.112, 0.632, 0.888, 0.858), bolt=0.950, grow=1.55)
    # 16~31：只留 6 格，整体居中
    margin, gap = 0.072, 0.088
    tile = (1.0 - 2 * margin - 2 * gap) / 3.0
    return dict(margin=margin, gap=gap, top=(1.0 - (2 * tile + gap)) / 2.0,
                tile_r=0.055, pill=None, bolt=0.0, grow=1.0)


def bolt_points(cx: float, cy: float, height: float, grow: float = 1.0):
    """闪电的多边形顶点（像素坐标）。"""
    w = height * 99.0 / 123.0 * grow
    return [(cx + (x / 99.0 - 0.5) * w, cy + (y / 123.0 - 0.5) * height) for x, y in BOLT_PTS]
