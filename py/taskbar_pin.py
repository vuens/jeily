"""捷易理 任务栏小按钮：把一枚方形图标贴在任务栏上，点一下开合面板。

位置四选一（配置项 taskbar_place）：
- "tray_left"     固定在任务栏图标左侧（那排已固定应用图标的左边，例如星标/浏览器/微信那一排）
- "start_right"   开始按钮右侧（Windows 默认开始按钮）
- "start11_right" 开始按钮右侧（Start11 的开始按钮，位置/窗口类都不一样）
- "right"         任务栏右侧（落在时钟左边的空白里，不挡时间）

Win11 的任务栏图标是 XAML 画的，EnumChildWindows 一个都拿不到、QScreen.grabWindow 抓回来是全黑，
所以「那排应用图标在哪儿」只能自己截一条任务栏、按列找彩色密集的那一段（见 icons_span）。

任务栏会被系统重建、换主题变高、换 DPI、多屏拖动，所以不缓存坐标：
每 250ms 探一次 Shell_TrayWnd 和它的子窗口，重新摆一次；探不到就藏起来。
窗口只用 Qt.Tool + 不抢焦点 + 置顶，点击落到自己身上，不挡任务栏其它区域。

两个额外规矩：
- 全屏游戏 / 放映 PPT 时整块藏起来，别浮在游戏画面上（`_fullscreen_busy`）。
- 「那排应用图标」还没画出来的那几秒（刚开机、资源管理器刚重启）先不摆，
  等锚点出来再落位；等太久（`PIN_SETTLE_SEC`）才退回托盘左边兜底。
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes

from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PyQt6.QtWidgets import QWidget

import icon_layout

PLACE_LABELS = {
    "tray_left": "固定在任务栏图标左侧",
    "start_right": "开始按钮右侧（Windows 默认）",
    "start11_right": "开始按钮右侧（Start11）",
    "right": "任务栏右侧",
}
PLACE_ORDER = ("tray_left", "start_right", "start11_right", "right")
# 老配置里的键名（开始按钮左侧 / 最初的 app_left）迁到新键上
PLACE_ALIAS = {"start_left": "start_right", "app_left": "tray_left"}

# 开机 / 任务栏刚重建时锚点还没出来，先忍住不摆的宽限期（秒）
# 短一点：任务栏按钮一般 1～2 秒就画完了，等太久用户会觉得「方块怎么还没出来」
PIN_SETTLE_SEC = 3.0

# SHQueryUserNotificationState 里「别打扰用户」的几种状态
QUNS_BUSY = 2
QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4


def _fullscreen_busy() -> bool:
    """现在是不是在全屏游戏 / 放映模式里——是的话小方块整块藏起来。

    先问系统（SHQueryUserNotificationState，全屏 D3D、放映、忙碌都会报出来），
    再补一个几何判定兜底：前台窗口盖住了整块显示器、又不是桌面/任务栏自己。
    """
    if os.name != "nt":
        return False
    try:
        state = ctypes.c_int(0)
        ctypes.WinDLL("shell32", use_last_error=True).SHQueryUserNotificationState(
            ctypes.byref(state)
        )
        if state.value in (QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE):
            return True
    except Exception:
        pass
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.restype = wintypes.HWND
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        mon = user32.MonitorFromWindow(hwnd, 2)          # MONITOR_DEFAULTTONEAREST
        if not mon:
            return False

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return False
        mon_r = mi.rcMonitor
        # 覆盖整块屏幕（容差 2px）才算全屏；桌面、任务栏、我们自己的窗口不算
        covers = (rect.left <= mon_r.left + 2 and rect.top <= mon_r.top + 2
                  and rect.right >= mon_r.right - 2 and rect.bottom >= mon_r.bottom - 2)
        if not covers:
            return False
        name = ctypes.create_unicode_buffer(96)
        user32.GetClassNameW(hwnd, name, 96)
        cls = name.value
        if cls in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                   "Windows.UI.Core.CoreWindow", "MultitaskingViewFrame"):
            return False
        if common_pid(hwnd) == os.getpid():
            return False
        # 普通的最大化窗口其实也覆盖整块屏幕（盖住任务栏），它带标题栏 + 可缩放边框；
        # 真·全屏（独占 / 无边框全屏游戏）是 WS_POPUP 且没有 WS_CAPTION。
        style = int(user32.GetWindowLongW(wintypes.HWND(ctypes.c_void_p(int(_hwnd_int(hwnd)))),
                                         -16)) & 0xFFFFFFFF
        if style & 0x00C00000:          # WS_CAPTION -> 有标题栏，是普通窗口，不算全屏
            return False
        if not (style & 0x80000000):    # WS_POPUP
            return False
        return True
    except Exception:
        return False


def _hwnd_int(hwnd) -> int:
    """把 HWND（可能是 c_void_p，也可能是 int）统一成整数。"""
    if isinstance(hwnd, int):
        return hwnd
    value = getattr(hwnd, "value", None)
    return int(value or 0)


def common_pid(hwnd) -> int:
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(
            wintypes.HWND(ctypes.c_void_p(_hwnd_int(hwnd))), ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0



def _debug(note: str) -> None:
    """排障用：设了 JIEYILI_PIN_DEBUG 就把摆位过程写进临时目录的日志。"""
    if not str(os.environ.get("JIEYILI_PIN_DEBUG") or "").strip():
        return
    try:
        import tempfile
        import time

        path = os.path.join(tempfile.gettempdir(), "jieyili_pin.log")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (time.strftime("%H:%M:%S"), note))
    except Exception:
        pass


# ---------------------------------------------------------------- 探测任务栏

def _window_rect(user32, hwnd):
    box = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(box)):
        return None
    if box.right <= box.left or box.bottom <= box.top:
        return None
    return box


def probe_taskbar() -> dict | None:
    """返回任务栏的物理像素坐标和几个锚点；拿不到就 None。"""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.EnumChildWindows.argtypes = [
            wintypes.HWND,
            ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM),
            wintypes.LPARAM,
        ]

        tray = user32.FindWindowW("Shell_TrayWnd", None)
        if not tray:
            return None
        bar = _window_rect(user32, tray)
        if bar is None:
            return None
        bar_w, bar_h = bar.right - bar.left, bar.bottom - bar.top
        if bar_h < 24 or bar_w < 160:
            return None  # 自动隐藏或正在重建，这一轮先不摆

        start = []          # Windows 默认开始按钮的矩形
        start11 = []        # Start11 的开始按钮矩形
        app_area = []
        notify = []
        clock = []

        def _sane(box) -> bool:
            """Win11 有些壳窗口会报 0xFFFF 这种假矩形，先筛掉，不然算出来的位置飞到天边。"""
            w, h = box.right - box.left, box.bottom - box.top
            return (w > 0 and h > 0
                    and box.left >= bar.left - 8 and box.right <= bar.right + 8
                    and h <= bar_h + 8)

        def _cb(hwnd, _lp):
            name = ctypes.create_unicode_buffer(96)
            user32.GetClassNameW(hwnd, name, 96)
            cls = name.value
            box = _window_rect(user32, hwnd)
            if box is None or not _sane(box):
                return True
            cw, ch = box.right - box.left, box.bottom - box.top
            low = cls.lower()
            if "start11" in low:
                start11.append(box)
            elif cls in ("Start", "StartMenu", "StartAllBackStart"):
                start.append(box)
            # Win10/11 的应用按钮区；StartAllBack 之类会换壳，按类名兜一层
            if cls in ("MSTaskSwWClass", "MSTaskListWClass", "TaskListButton",
                       "ReBarWindow32", "Taskband"):
                app_area.append(box.left)
            if cls in ("TrayNotifyWnd", "NotifyIconOverflowWindow"):
                notify.append(box.left)
            # 时钟区：右边那档要贴在时钟左边，别把时间盖住
            if "TrayClockWClass" in cls or "Clock" in cls:
                clock.append(box.left)
            # 认不出类名时：接近方形、且高度接近任务栏的，当成开始按钮
            if not low.startswith("start") and ch >= bar_h * 0.7 \
                    and abs(cw - ch) <= max(14, int(ch * 0.6)):
                start.append(box)
            return True

        CALLBACK = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumChildWindows(tray, CALLBACK(_cb), 0)

        # 默认开始按钮：取最靠左的那个（任务栏左对齐时它就在最左）
        start_box = min(start, key=lambda b: b.left) if start else None
        start11_box = min(start11, key=lambda b: b.left) if start11 else None
        # 兜底：开始按钮按"贴着任务栏左边的正方形"算，宽度取任务栏高度
        start_right = start_box.right if start_box else (bar.left + bar_h)
        # 没装 Start11（或没认出来）就退回默认开始按钮的右边，别让按钮凭空消失
        start11_right = start11_box.right if start11_box else start_right

        return {
            "left": bar.left,
            "top": bar.top,
            "right": bar.right,
            "bottom": bar.bottom,
            "height": bar_h,
            "start_left": start_box.left if start_box else bar.left,
            "start_right": start_right,
            "start11_right": start11_right,
            "has_start11": bool(start11_box),
            "app_left": min(app_area) if app_area else (start_box.left if start_box else bar.left),
            "tray_left": min(notify) if notify else bar.right,
            "clock_left": (min(clock) if clock else None),
        }
    except Exception:
        return None


# ------------------------------------------------- 认出「那排已固定的应用图标」

class _BMIH(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


def _grab_bar(left: int, top: int, right: int, bottom: int):
    """把任务栏那一条抓成 BGRA 裸数据（物理像素）。失败返回 None。

    不能用 QScreen.grabWindow：抓 Shell_TrayWnd 回来是全黑；GetDC(0)+BitBlt 才拿得到真实画面。
    """
    w, h = int(right - left), int(bottom - top)
    if w <= 0 or h <= 0 or w > 16000 or h > 400:
        return None
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        user32.GetDC.restype = ctypes.c_void_p
        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateDIBSection.restype = ctypes.c_void_p
        gdi32.CreateDIBSection.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint,
        ]
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.BitBlt.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
        ]
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]

        head = _BMIH()
        head.biSize = ctypes.sizeof(_BMIH)
        head.biWidth = w
        head.biHeight = -h          # 负数 = 自上而下，省得再翻一遍
        head.biPlanes = 1
        head.biBitCount = 32
        bits = ctypes.c_void_p()
        screen = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(screen)
        dib = gdi32.CreateDIBSection(mem, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
        if not mem or not dib or not bits:
            return None
        old = gdi32.SelectObject(mem, dib)
        gdi32.BitBlt(mem, 0, 0, w, h, screen, int(left), int(top),
                     0x00CC0020 | 0x40000000)  # SRCCOPY | CAPTUREBLT
        raw = ctypes.string_at(bits, w * h * 4)
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(dib)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, screen)
        return raw, w, h
    except Exception:
        return None


def icons_span(info: dict, exclude: tuple | None = None):
    """找「那排已固定应用图标」的 (左边缘, 右边缘)（物理像素），找不到返回 None。

    做法：截一条任务栏 → 逐列数「有颜色的行」占多少（图标是 48px 的彩色方块，占满高度；
    文字是黑字没颜色；上/左/中/右那种小胶囊只有二三十像素高）→ 相邻列并成簇 →
    取最宽的那一簇。exclude 传自己这枚按钮的 (x0,y0,x1,y1)，避免把自己算进图标里越挪越左。
    """
    if os.name != "nt" or not info:
        return None
    top, bottom = info["top"], info["bottom"]
    bar_left, bar_right = info["left"], info["right"]
    got = _grab_bar(bar_left, top, bar_right, bottom)
    if not got:
        return None
    raw, w, h = got
    if h < 16 or w < 160:
        return None
    rows = list(range(4, h - 4, 3))
    n_row = float(len(rows))
    step = 2 if w > 1200 else 1
    xs = list(range(0, w, step))
    probe_xs = xs[::12] or [0]

    ex0 = ex1 = None
    if exclude:
        ex0 = max(0, int(exclude[0]) - bar_left - 4)
        ex1 = min(w - 1, int(exclude[2]) - bar_left + 4)

    # 每一行的底色 = 这一行所有采样列的中位数（任务栏是毛玻璃渐变，逐行取才准）；
    # 图标在整条任务栏里只占一小段，中位数一定是底色，不会被图标带跑
    bg_rows = []
    mid_idx = len(probe_xs) // 2
    for y in rows:
        base = y * w * 4
        vb = sorted(raw[base + x * 4] for x in probe_xs)
        vg = sorted(raw[base + x * 4 + 1] for x in probe_xs)
        vr = sorted(raw[base + x * 4 + 2] for x in probe_xs)
        bg_rows.append((vr[mid_idx], vg[mid_idx], vb[mid_idx]))

    # 逐列算"这一列跟底色差多少"：空白的列几乎是 0，图标列是很高的整条
    limit = 55.0 * n_row
    hits = []
    for x in xs:
        if ex0 is not None and ex0 <= x <= ex1:
            hits.append(False)
            continue
        score = 0
        for y, (br, bg, bb) in zip(rows, bg_rows):
            i = (y * w + x) * 4
            score += abs(raw[i + 2] - br) + abs(raw[i + 1] - bg) + abs(raw[i] - bb)
        hits.append(score > limit)

    groups = []         # 相邻的有内容的列并成簇（容差 50px，图标之间约留 34px 空）
    start = None
    last = None
    for idx, on in enumerate(hits):
        x = idx * step
        if on:
            if start is None:
                start = x
            elif last is not None and x - last > 50:
                groups.append((start, last))
                start = x
            last = x
        elif start is not None and last is not None and x - last > 50:
            groups.append((start, last))
            start = last = None
    if start is not None and last is not None:
        groups.append((start, last))

    wide = [(a, b) for a, b in groups if b - a >= 180]
    if not wide:
        return None
    a, b = max(wide, key=lambda g: g[1] - g[0])
    # 图标本体比它占的格子窄一圈，往左让 8px 落到格子边
    return int(bar_left + max(0, a - 8)), int(bar_left + b + 8)


def side_px_for(info: dict, dpr: float, size_override: int = 0) -> int:
    """小方块边长（物理像素）。

    size_override=0 是自动：占任务栏高度的约 74%（本机 72 → 53 物理，逻辑 35）；
    给了值就按逻辑像素换算，并且别顶满任务栏（留 4px，不然会压到上下的边）。
    """
    bar_h = int(info.get("height") or 0)
    auto = max(18, int(round(bar_h - max(10, bar_h * 0.26))))
    if not size_override:
        return auto
    px = int(round(float(size_override) * (dpr or 1.0)))
    return max(12, min(px, max(12, bar_h - 4)))


def pin_rect(info: dict, place: str, side: int, gap: int,
             icons_left: int | None = None, offset_px: int = 0) -> QRect:
    """按锚点算出按钮在任务栏上的位置（物理像素）。

    icons_left 是「那排已固定应用图标的左边缘」（见 icons_span）；给不出来就退回托盘左边。
    offset_px 是配置里那个「左右微调」换算过来的物理像素，正数往右。
    """
    if not info:
        return QRect(0, 0, 0, 0)
    bar_h = info["height"]
    y = info["top"] + (bar_h - side) // 2
    if place == "start11_right":
        x = info.get("start11_right", info.get("start_right", info["left"])) + gap
    elif place == "start_right":
        x = info.get("start_right", info["left"]) + gap
    elif place == "right":
        # 先贴托盘那排的左边（右边一大片空，也不盖时间）；连托盘区都测不到才按"时钟约 2.4 倍任务栏高"让位
        tray = info.get("tray_left")
        clock = info.get("clock_left")
        if tray and tray - info["left"] > side * 3:
            x = tray - gap - side
        elif clock and clock - info["left"] > side + gap:
            x = clock - gap - side
        else:
            x = info["right"] - int(bar_h * 2.4) - gap - side
        x = max(info["left"] + gap, x)
    else:  # tray_left：那排已固定应用图标的左边（认不出来时退回托盘那排的左边）
        anchor = icons_left if icons_left else info["tray_left"]
        x = anchor - gap - side
        if x < info["left"] + gap:
            x = info["start_right"] + gap
    # 左右微调：先整个挪，再夹回任务栏里，不让人把它推出屏幕
    if offset_px:
        x += int(offset_px)
    # 别从任务栏右边溜出去
    x = min(max(x, info["left"] + 2), info["right"] - side - 2)
    return QRect(x, y, side, side)


def pin_target(info: dict, place: str, side: int, gap: int,
               icons_left: int | None = None, offset_px: int = 0,
               my_pid: int | None = None, allow_fallback: bool = False):
    """这一轮该把方块摆在哪（物理像素）；返回 None = 锚点还没出来，这轮先别摆。

    allow_fallback=False（刚开机那几秒）时，认不出「那排应用图标」就返回 None，
    宁可先不显示，也不要先掉到托盘左边、过一会儿再跳回来。
    """
    if not info:
        return None
    if place == "tray_left" and not icons_left and not allow_fallback:
        return None
    rect = pin_rect(info, place, side, gap, icons_left, offset_px)
    pid = os.getpid() if my_pid is None else my_pid
    if place in ("start_right", "start11_right"):
        # 开始按钮右边常被别的程序的任务栏按钮占着，往后挪到第一个空位
        free_x = first_free_x(info, rect.x(), side, gap, pid)
        if free_x is None:
            if not allow_fallback:
                return None
            free_x = rect.x()          # 兜底：就贴着开始按钮右边，别跑去托盘那边
        rect = QRect(free_x, rect.y(), side, side)
    elif place == "right":
        # 右端的托盘图标是 XAML 画的、探测不到，只让开时钟；被别的程序的浮窗压住时才往左挪
        free_x = first_free_x(info, rect.x(), side, gap, pid, backwards=True)
        if free_x is not None and free_x > info["right"] - int(info["height"] * 5):
            rect = QRect(free_x, rect.y(), side, side)
    return rect


# ---------------------------------------------------------------- 按钮本体

def _foreign_under(x: int, y: int, tray_hwnd: int, my_pid: int) -> bool:
    """这个点上压着的是不是"别人家的窗口"（别的程序的任务栏按钮之类）。"""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.WindowFromPoint.restype = wintypes.HWND
        hwnd = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        if not hwnd:
            return False
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == my_pid:
            return False
        user32.GetAncestor.restype = wintypes.HWND
        if user32.GetAncestor(hwnd, 2) == tray_hwnd:  # GA_ROOT：任务栏自己不算
            return False
        return True
    except Exception:
        return False


def first_free_x(info: dict, x0: int, side: int, gap: int, my_pid: int,
                 backwards: bool = False) -> int | None:
    """从 x0 往右（或往左）挪，找第一个没被别的程序占住的空位。

    任务栏这块地经常被别的程序的任务栏按钮占着（开始按钮右边、托盘左边都是热点），
    所以不能只按锚点算，得实地看一眼再落位。
    """
    if os.name != "nt":
        return x0
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.restype = wintypes.HWND
        tray = user32.FindWindowW("Shell_TrayWnd", None)
        y = info["top"] + (info["height"] - side) // 2
        step = max(6, int(side * 0.4))
        margin = max(6, gap)
        low = info["left"] + gap
        high = info["right"] - side - gap
        x = min(max(x0, low), high)
        while low <= x <= high:
            busy = False
            for dx in (-margin, side // 4, side // 2, side * 3 // 4, side + margin):
                for fy in (0.2, 0.5, 0.8):
                    if _foreign_under(x + dx, y + int(side * fy), tray, my_pid):
                        busy = True
                        break
                if busy:
                    break
            if not busy:
                return x
            x += -step if backwards else step
        return None
    except Exception:
        return x0


def paint_logo(painter: QPainter, rect: QRectF, side_px: float) -> None:
    """把「捷易理」那个图标直接画在给定矩形里（矢量，不缩放任何位图）。

    版式与 assets/app.ico 共用 icon_layout，所以缩到任务栏那么小也跟图标一致，
    而且因为是按当前 DPI 直接画，没有「取小图再放大」那一步，边缘是利的。
    """
    lay = icon_layout.layout(side_px)
    w, h = rect.width(), rect.height()
    r = icon_layout.OUTER_RADIUS * min(w, h)

    painter.save()
    path = QPainterPath()
    path.addRoundedRect(rect, r, r)
    painter.setClipPath(path)

    grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    grad.setColorAt(0.0, QColor(*icon_layout.TOP))
    grad.setColorAt(1.0, QColor(*icon_layout.BOTTOM))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(grad))
    painter.drawRoundedRect(rect, r, r)

    # 顶部极淡高光（跟 ico 里那层一样，只是这里用渐变 alpha）
    gloss = QLinearGradient(rect.topLeft(), QRectF(rect).bottomLeft())
    gloss.setColorAt(0.0, QColor(255, 255, 255, 16))
    gloss.setColorAt(0.40, QColor(255, 255, 255, 0))
    gloss.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.setBrush(QBrush(gloss))
    painter.drawRoundedRect(rect, r, r)

    white = QColor(255, 255, 255)
    painter.setBrush(white)
    margin = lay["margin"] * w
    gap = lay["gap"] * w
    top = lay["top"] * h
    tile = (w - 2 * margin - 2 * gap) / 3.0
    tile_r = max(1.0, lay["tile_r"] * min(w, h))
    for row in range(2):
        y0 = rect.top() + top + row * (tile + gap)
        for col in range(3):
            x0 = rect.left() + margin + col * (tile + gap)
            painter.drawRoundedRect(QRectF(x0, y0, tile, tile), tile_r, tile_r)

    pill = lay["pill"]
    if pill and lay["bolt"]:
        pl, pt, pr, pb = (
            rect.left() + pill[0] * w,
            rect.top() + pill[1] * h,
            rect.left() + pill[2] * w,
            rect.top() + pill[3] * h,
        )
        painter.drawRoundedRect(QRectF(pl, pt, pr - pl, pb - pt), (pb - pt) / 2.0, (pb - pt) / 2.0)
        ph = pb - pt
        bh = lay["bolt"] * ph
        cx, cy = (pl + pr) / 2.0, (pt + pb) / 2.0 + ph * 0.010
        pts = icon_layout.bolt_points(cx, cy, bh, lay["grow"])
        bolt_path = QPainterPath()
        bolt_path.moveTo(*pts[0])
        for px, py in pts[1:]:
            bolt_path.lineTo(px, py)
        bolt_path.closeSubpath()
        painter.setBrush(QColor(*icon_layout.BOLT))
        painter.drawPath(bolt_path)

    painter.restore()


def logo_pixmap(pixels: int = 64) -> QPixmap:
    """把内置那枚方块图标画成位图（配置面板里预览、或别处要位图时用）。"""
    px = max(16, int(pixels))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    try:
        paint_logo(painter, QRectF(0.0, 0.0, float(px), float(px)), float(px))
    except Exception:
        painter.fillRect(pm.rect(), QColor(70, 70, 78))
    painter.end()
    return pm


class TaskbarPin(QWidget):
    """贴在任务栏上的小方块：画图标（内置矢量那枚，或用户自定义的位图），
    左键开合面板，右键呼出托盘菜单。"""

    def __init__(self, icon: QIcon, on_click, on_menu=None):
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("捷易理 · 点一下开合面板")
        self._icon = icon
        self._on_click = on_click
        self._on_menu = on_menu
        self._pix = QPixmap()
        self.enabled = False
        self.place = "tray_left"
        self.size_px = 0        # 0 = 自动；否则逻辑像素
        self.offset_px = 0      # 左右微调，逻辑像素
        self.icon_path = ""     # 自定义图标（.ico/.png/…），空 = 用内置那个
        self._custom = None
        self._custom_key = None
        self._enabled_at = 0.0  # 这一轮「被打开」的时刻：锚点没出来时靠它算宽限
        # 同一位置开了好几个副本（主按钮 + 副本）时，靠它问到别的方块在哪儿（物理像素），
        # 好依次让开、别叠成一枚。由主程序挂一个返回 [QRect] 的函数进来。
        self.siblings = None
        self.priority = 0       # 清单里的顺序：小的先占基准位，大的让开（顺序定了才不会来回跳）
        self._rect_px = None    # 上一轮算出来的物理矩形（给 siblings 用）
        # 「那排应用图标」的左边缘：截屏算出来的，别每 250ms 都算一遍（一次要几十毫秒）
        self._icons_left = None
        self._icons_at = 0.0
        self._icons_dirty = True

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.sync)
        self._timer.start()

    # ---- 配置
    def apply(self, enabled: bool, place: str, size: int = 0, offset: int = 0,
              icon_path: str = ""):
        was_enabled = self.enabled
        self.enabled = bool(enabled)
        place = PLACE_ALIAS.get(place, place)
        icon_path = str(icon_path or "")
        before = (self.place, self._icons_left, self.size_px, self.offset_px, self.icon_path)
        self.place = place if place in PLACE_LABELS else "tray_left"
        self.size_px = max(0, int(size or 0))
        self.offset_px = int(offset or 0)
        if icon_path != self.icon_path:
            self.icon_path = icon_path
            self._custom = None
            self._custom_key = None
            self.update()
        if (self.place, self._icons_left, self.size_px, self.offset_px) != before[:4]:
            self._icons_dirty = True     # 换位置 / 第一次摆，立刻重算锚点
        if self.enabled and not was_enabled:
            self._enabled_at = time.monotonic()   # 刚被打开：重新给锚点一段宽限
        if not self.enabled:
            self._rect_px = None
            self.hide()
        else:
            self.sync()

    def _icons_anchor(self, info: dict, dpr: float):
        """那排应用图标的左边缘（物理像素）；截屏很贵，2 秒算一次，抖动超过半格才认。

        算不出来（刚开机还没画出图标、任务栏正重建）时**不算「已算过」**：
        宽限期内每个 tick 都立刻重试，别等 2 秒——不然开机时会先落错位置再跳回来；
        过了宽限就退回 2 秒一次的节奏，别一直高频截屏。
        """
        now = time.monotonic()
        if self._icons_dirty or now - self._icons_at > 2.0:
            own = None
            if self.isVisible():
                geo = self.geometry()
                own = (geo.x() * dpr, geo.y() * dpr,
                       (geo.x() + geo.width()) * dpr, (geo.y() + geo.height()) * dpr)
            span = icons_span(info, own)
            if not span:
                self._icons_dirty = True     # 没算出来，保持「待算」状态
                settling = (now - (self._enabled_at or now)) <= PIN_SETTLE_SEC
                if not settling:
                    self._icons_at = now     # 过了宽限就别每 250ms 截一次屏
                return self._icons_left
            self._icons_at = now
            self._icons_dirty = False
            # 图标一格 60 多像素，抖动超过半格才算真的变了；不然每 2 秒挪一下太闹
            if self._icons_left is None or abs(span[0] - self._icons_left) > 40:
                self._icons_left = span[0]
        return self._icons_left

    # ---- 摆位
    def sync(self):
        if not self.enabled:
            if self.isVisible():
                _debug("disabled -> hide")
                self.hide()
            return
        if _fullscreen_busy():
            # 全屏游戏 / 放映：不浮在画面上，退出后下一个 tick 自己回来
            if self.isVisible():
                _debug("fullscreen -> hide")
                self.hide()
            return
        info = probe_taskbar()
        if not info:
            _debug("probe failed -> hide")
            self.hide()
            return
        now = time.monotonic()
        if not self._enabled_at:
            self._enabled_at = now
        allow_fallback = (now - self._enabled_at) > PIN_SETTLE_SEC
        dpr = float(self.screen().devicePixelRatio() if self.screen() else 1.0) or 1.0
        # 全在物理像素里算，最后一步才换成逻辑坐标；混着算会偏出半个图标、压住托盘箭头
        side_px = side_px_for(info, dpr, self.size_px)
        gap_px = max(4, int(round(info["height"] * 0.08)))
        off_px = int(round(self.offset_px * dpr))
        icons_left = self._icons_anchor(info, dpr) if self.place == "tray_left" else None
        rect_px = pin_target(info, self.place, side_px, gap_px, icons_left, off_px,
                             my_pid=os.getpid(), allow_fallback=allow_fallback)
        if rect_px is None:
            # 锚点还没出来（开机那几秒）：先不摆，等它出来再落位，别先掉到托盘左边
            self._rect_px = None
            if self.isVisible():
                _debug("anchor not ready -> hide")
                self.hide()
            return
        rect_px = self._avoid_siblings(rect_px, info, side_px, gap_px)
        self._rect_px = rect_px
        side = max(16, int(round(side_px / dpr)))
        if self.width() != side or self.height() != side:
            self.setFixedSize(QSize(side, side))
            self._pix = QPixmap()
        self.move(QPoint(int(round(rect_px.x() / dpr)), int(round(rect_px.y() / dpr))))
        if not self.isVisible():
            self.show()
        # 任务栏自己也置顶，点一下它就会盖住我们；被压住时才再抬一次，别每轮瞎抢焦点
        self._keep_on_top(rect_px)
        _debug("place=%s dpr=%.2f side=%d bar=%s rect=%s geo=%s vis=%s"
               % (self.place, dpr, side, info, rect_px, self.geometry(), self.isVisible()))

    def _avoid_siblings(self, rect: QRect, info: dict, side: int, gap: int) -> QRect:
        """同一个位置开了好几个方块时，依次让开一格，别叠在一起只剩一枚看得见。

        往哪边让跟着摆位方向走：贴开始按钮的（start*）往右排，贴图标排 / 右端的往左排；
        让到任务栏边上还没空位就留在原地（宁可叠着，也不跑出任务栏）。
        """
        try:
            boxes = [QRect(b) for b in (self.siblings() if self.siblings else []) if b]
        except Exception:
            boxes = []
        if not boxes:
            return rect
        step = max(side + gap, side + 2)
        low = info["left"] + 2
        high = max(low, info["right"] - side - 2)
        back = self.place in ("tray_left", "right")
        out = QRect(rect)
        tried = {out.x()}
        for _ in range(24):
            if not any(box.intersects(out) for box in boxes):
                return out
            moved = False
            for nx in ((out.x() - step) if back else (out.x() + step),
                       (out.x() + step) if back else (out.x() - step)):
                if nx < low or nx > high or nx in tried:
                    continue
                tried.add(nx)
                out.moveTo(nx, out.y())
                moved = True
                break
            if not moved:
                return out
        return out

    def _keep_on_top(self, rect_px: QRect):
        """同层还有别的置顶窗口（任务栏按钮之类）会压住我们，被压住了才抬回来。"""
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            hwnd = int(self.winId())
            cx = rect_px.center().x()
            cy = rect_px.center().y()
            top = user32.WindowFromPoint(wintypes.POINT(cx, cy))
            if top and top != hwnd:
                self.raise_()
                user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # TOPMOST/NOMOVE/NOSIZE/NOACTIVATE
        except Exception:
            self.raise_()

    # ---- 画
    def _custom_pixmap(self):
        """用户自定义的图标；没设、读不出来、文件被删了就返回 None（回退内置那个）。"""
        path = self.icon_path
        if not path:
            return None
        if self._custom is not None and self._custom_key == path:
            return self._custom
        pm = QPixmap(path) if os.path.isfile(path) else QPixmap()
        self._custom_key = path
        self._custom = None if pm.isNull() else pm
        return self._custom

    def paintEvent(self, _event):
        # 任务栏是 150% DPI。以前这里先按逻辑尺寸取一张小图（45px）、再让系统放大到 67 物理像素，
        # 多了一次 1.5 倍插值，方块看着就是糊的。现在直接按**物理像素**用 QPainter 画，
        # 不缩放任何位图；拿不到版式才退回旧的取图路径。
        dpr = float(self.devicePixelRatioF() or 1.0)
        w, h = max(1, self.width()), max(1, self.height())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        radius = max(4, min(w, h) * 0.28)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 60))
        painter.drawRoundedRect(self.rect().adjusted(1, 2, -1, 0), radius, radius)
        custom = self._custom_pixmap()
        if custom is not None:
            # 自定义图标：按物理像素缩到方块里、等比、居中；不裁不拉伸
            box = QSize(max(1, int(round(w * dpr))), max(1, int(round(h * dpr))))
            scaled = custom.scaled(box, Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
            if scaled.devicePixelRatio() != dpr:
                scaled.setDevicePixelRatio(dpr)
            lw, lh = scaled.width() / dpr, scaled.height() / dpr
            painter.drawPixmap(QPointF((w - lw) / 2.0, (h - lh) / 2.0), scaled)
            painter.end()
            return
        try:
            paint_logo(painter, QRectF(0.0, 0.0, float(w), float(h)), min(w, h) * dpr)
        except Exception:
            pw, ph = max(1, int(round(w * dpr))), max(1, int(round(h * dpr)))
            if self._pix.isNull() or self._pix.width() != pw or self._pix.height() != ph:
                src = self._icon.pixmap(QSize(pw, ph))
                if src.devicePixelRatio() != 1.0:
                    src.setDevicePixelRatio(1.0)
                self._pix = src
            painter.drawPixmap(self.rect(), self._pix)
        painter.end()

    # ---- 交互
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            _debug("pin clicked")
            if self._on_click:
                self._on_click()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            _debug("pin right clicked")
            if self._on_menu:
                self._on_menu(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)
