"""桌面窗口：桌面上那块可以自己摆东西的空白面板（主按钮配置里点「＋ 添加桌面窗口」加的）。

跟「面板」不是同一个东西：
- 面板是点一下弹出来、点外面就收起的一整块；
- 桌面窗口是长期摆在桌面上的小面板，只装你亲手拖进去的快捷方式 / 文件 / 文件夹，
  标题栏可以藏起来（藏起来就只剩一块板），位置能锁死不让拖走。

每个窗口自己一份配置（存在 cfg["windows"] 里），互不影响；
`desktwin` 只负责画和拖动/接纳拖入，落盘交给主程序。
"""
from __future__ import annotations

import os
import shutil
import subprocess
from typing import Any

from PyQt6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QRubberBand,
    QVBoxLayout,
    QWidget,
)

# 皮肤色（跟面板那两套对齐，但不 import deskbook：启动时不用把 150KB 的面板模块拉进来）
WIN_SKINS = {
    "dark": {
        "bg": (24, 27, 34, 246),
        "border": (255, 255, 255, 30),
        "title": "#E9EDF3",
        "text": "#DCE2EC",
        "hint": "#98A4B4",
        "hover": (255, 255, 255, 26),
        "press": (255, 255, 255, 40),
        "accent": "#5B9DFF",
    },
    "light": {
        "bg": (252, 253, 255, 250),
        "border": (16, 24, 40, 30),
        "title": "#1D2733",
        "text": "#28323D",
        "hint": "#5D6876",
        "hover": (16, 24, 40, 16),
        "press": (16, 24, 40, 26),
        "accent": "#2F6FEB",
    },
}

MAX_WINDOWS = 6
PAD = 12               # 卡片内边距
TITLE_H = 30           # 标题栏高度
GAP = 8                # 格子间距（行距/列距的默认值）
EDGE = 18              # 拖角改大小的热区边长（改大小只在四个角上，四边随手能拖整块）
ICON_MIN, ICON_MAX = 28, 96
COLS_MIN, COLS_MAX = 1, 30
ROWS_MIN, ROWS_MAX = 1, 20
GAP_MIN, GAP_MAX = 0, 30        # 行距 / 列距可调范围
OPACITY_MIN, OPACITY_MAX = 0.0, 1.0   # 透明度（板子底子的不透明度，能一路拉到 0%）


def _as_int(value, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except Exception:
        return default
    return max(low, min(high, number))


def _as_float(value, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except Exception:
        return default
    return max(low, min(high, number))


def gaps(cfg: dict) -> tuple[int, int]:
    """这块板的列距、行距（像素）。老配置里没有就按默认 8。"""
    gx = _as_int(cfg.get("gap_x"), GAP, GAP_MIN, GAP_MAX)
    gy = _as_int(cfg.get("gap_y"), GAP, GAP_MIN, GAP_MAX)
    return gx, gy


def board_opacity(cfg: dict) -> float:
    """板子底子的不透明度（0.2～1.0）。字和图标始终是实的，只让底子透。"""
    return _as_float(cfg.get("opacity"), 1.0, OPACITY_MIN, OPACITY_MAX)


def _clean_item(raw: Any) -> dict | None:
    if isinstance(raw, str):
        path, label = raw, ""
    elif isinstance(raw, dict):
        path, label = str(raw.get("path") or ""), str(raw.get("label") or "")
    else:
        return None
    path = path.strip()
    if not path:
        return None
    return {"path": path, "label": label.strip()}


def _as_pos(value) -> int | None:
    """坐标：认得出的整数就夹回范围，认不出（空/脏）就当没摆过。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        return max(-20000, min(20000, int(value)))
    except Exception:
        return None


def norm_win(raw: Any, index: int = 0) -> dict:
    """把一条窗口配置整理干净（认不出的字段一律回到默认）。"""
    raw = raw if isinstance(raw, dict) else {}
    items = []
    seen = set()
    for entry in raw.get("items") or []:
        item = _clean_item(entry)
        if not item:
            continue
        key = os.path.normcase(item["path"])
        if key in seen:
            continue
        seen.add(key)
        items.append(item)
    title = str(raw.get("title") or "").strip() or window_label(index)
    return {
        "title": title[:24],
        "x": _as_pos(raw.get("x")),
        "y": _as_pos(raw.get("y")),
        "cols": _as_int(raw.get("cols"), 4, COLS_MIN, COLS_MAX),
        "rows": _as_int(raw.get("rows"), 2, ROWS_MIN, ROWS_MAX),
        "icon": _as_int(raw.get("icon"), 44, ICON_MIN, ICON_MAX),
        "gap_x": _as_int(raw.get("gap_x"), GAP, GAP_MIN, GAP_MAX),
        "gap_y": _as_int(raw.get("gap_y"), GAP, GAP_MIN, GAP_MAX),
        "opacity": round(_as_float(raw.get("opacity"), 1.0, OPACITY_MIN, OPACITY_MAX), 2),
        "title_bar": bool(raw.get("title_bar", True)),
        "locked": bool(raw.get("locked", False)),
        "visible": bool(raw.get("visible", True)),
        "board_folder": str(raw.get("board_folder") or "").strip()[:60],
        "items": items,
    }


def window_label(index: int) -> str:
    return "桌面窗口 %d" % (index + 1) if index else "桌面窗口 1"


def load_windows(cfg: dict) -> list[dict]:
    """读出所有桌面窗口（不改 cfg）。超上限的截掉。"""
    raw = cfg.get("windows")
    if not isinstance(raw, list):
        return []
    out = []
    for index, entry in enumerate(raw[:MAX_WINDOWS]):
        if isinstance(entry, dict):
            out.append(norm_win(entry, index))
    return out


# ---------------------------------------------------------------- board 目录
# 往桌面窗口里「移动」时，原件会被搬到程序目录的 board 文件夹；从板子里删掉后又
# 搬回原位。搬不回去的（来路丢了 / 原件位置又有东西）就成孤儿，攒着白占地方。
#
# 一块板子一个夹子：board\<面板名>\。几块板各自分开放，删掉一块板不会牵动别的板；
# 面板改名，夹子跟着改名，条目的路径一起改。以前都堆在 board 根上的，启动时自动归位。
_BAD_CHARS = '\\/:*?"<>|'


def board_root() -> str:
    from desk_config import data_dir

    return os.path.join(data_dir(), "board")


def board_dir() -> str:                    # 老名字，留着给别处用
    return board_root()


def folder_name(title, index: int = 0) -> str:
    """面板名直接当文件夹名：去掉 Windows 不许的字符。"""
    name = str(title or "").strip()
    for ch in _BAD_CHARS:
        name = name.replace(ch, "_")
    name = name.strip(" .")
    return name or window_label(index)


def panel_folder_names(cfg: dict) -> list[str]:
    """每块板该用的夹子名（重名时后面那块补 (2)）。"""
    out: list[str] = []
    taken: set[str] = set()
    wins = (cfg or {}).get("windows") or []
    for index, win in enumerate(wins):
        title = win.get("title") if isinstance(win, dict) else ""
        desired = folder_name(title, index)
        base, n = desired, 2
        while desired.lower() in taken:
            desired = "%s (%d)" % (base, n)
            n += 1
        taken.add(desired.lower())
        out.append(desired)
    return out


def panel_board_dir(win: dict, index: int = 0, cfg: dict | None = None) -> str:
    """这块板自己的夹子：board 下面那个跟面板同名的文件夹。"""
    stored = str(win.get("board_folder") or "")
    if stored:
        return os.path.join(board_root(), stored)
    names = panel_folder_names(cfg or {"windows": [win]})
    name = names[index] if index < len(names) else folder_name(win.get("title"), index)
    win["board_folder"] = name
    return os.path.join(board_root(), name)


def _norm(path: str) -> str:
    try:
        return os.path.normcase(os.path.abspath(str(path or "")))
    except Exception:  # noqa: BLE001
        return os.path.normcase(str(path or ""))


def _lnk_target(path: str) -> str:
    """快捷方式指向哪（认不出就返回空）。"""
    try:
        from desk_dnd import _lnk_target_fast

        return str(_lnk_target_fast(path) or "")
    except Exception:  # noqa: BLE001
        return ""


def _is_shell(path: str) -> bool:
    try:
        from desk_icons import is_shell_path

        return is_shell_path(str(path or ""))
    except Exception:  # noqa: BLE001
        return False


def _in_other_panel(path: str, cfg: dict) -> bool:
    """这个路径是不是躺在 board 下某块板的夹子里（深度 ≥ 2）。"""
    key = _norm(path)
    head = _norm(board_root()) + os.sep
    if not key.startswith(head):
        return False
    rest = key[len(head):]
    return (os.sep in rest) or ("/" in rest)


def board_in_use(cfg: dict | None = None) -> set[str]:
    """还有谁在用 board 里的东西：各块板子的条目、快捷方式指向的、以及还记着来路的搬家记录。"""
    if cfg is None:
        try:
            from desk_config import load_config

            cfg = load_config()
        except Exception:  # noqa: BLE001
            cfg = {}
    used: set[str] = set()
    for win in load_windows(cfg or []) or []:
        for it in (win.get("items") or []):
            path = str((it or {}).get("path") or "")
            if not path:
                continue
            used.add(_norm(path))
            if path.lower().endswith(".lnk"):
                target = _lnk_target(path)
                if target:
                    used.add(_norm(target))
    # 面板（shortcuts 里那些 .lnk）也可能指着 board 里的东西
    try:
        from desk_config import shortcut_dir

        for name in os.listdir(shortcut_dir()):
            if name.lower().endswith(".lnk"):
                target = _lnk_target(os.path.join(shortcut_dir(), name))
                if target:
                    used.add(_norm(target))
    except Exception:  # noqa: BLE001
        pass
    try:
        from desk_dnd import load_moved

        for dest in load_moved():
            used.add(_norm(dest))
    except Exception:  # noqa: BLE001
        pass
    return used


def _rekey_moved(old: str, new: str):
    """搬了位置，把「来路」记录跟着挪一下键。"""
    try:
        from desk_dnd import _save_moved, load_moved

        data = load_moved()
        if old in data:
            data[new] = data.pop(old)
            _save_moved(data)
    except Exception:  # noqa: BLE001
        pass


def _move_into(path: str, folder: str) -> str:
    """把 path 挪进 folder（重名换名），返回新路径；挪不动就原样返回。"""
    from desk_dnd import free_name

    try:
        os.makedirs(folder, exist_ok=True)
    except Exception:  # noqa: BLE001
        return path
    base = os.path.basename(path.rstrip("\\/"))
    stem, ext = os.path.splitext(base)
    dst = os.path.join(folder, base)
    if os.path.exists(dst):
        dst = free_name(folder, stem, ext)
    try:
        shutil.move(path, dst)
    except Exception:  # noqa: BLE001
        return path
    _rekey_moved(path, dst)
    return dst


def migrate_board(cfg: dict) -> bool:
    """把各块板搬进来的东西归到自己那块板的夹子里；面板改名时夹子跟着改。改了返回 True。"""
    wins = (cfg or {}).get("windows")
    if not isinstance(wins, list):
        return False
    root = board_root()
    names = panel_folder_names(cfg)
    changed = False
    for index, win in enumerate(wins):
        if not isinstance(win, dict):
            continue
        desired = names[index] if index < len(names) else folder_name(win.get("title"), index)
        old = str(win.get("board_folder") or "")
        target = os.path.join(root, desired)
        if old and old != desired:
            old_path = os.path.join(root, old)
            if os.path.isdir(old_path) and not os.path.exists(target):
                try:
                    os.rename(old_path, target)          # 面板改名：夹子跟着改
                    head = _norm(old_path) + os.sep
                    for it in win.get("items") or []:
                        p = str(it.get("path") or "")
                        if p and _norm(p).startswith(head):
                            newp = target + p[len(old_path):]
                            _rekey_moved(p, newp)
                            it["path"] = newp
                            changed = True
                except Exception:  # noqa: BLE001
                    pass
        try:
            os.makedirs(target, exist_ok=True)
        except Exception:  # noqa: BLE001
            continue
        # 条目一律落在这块板自己的夹子里：
        #   以前堆在 board 根上的 → 原样搬进来；夹子外的（当初「复制」/「添加」只记了路径）
        #   → 在夹子里补一个指向它的快捷方式，路径换成那个快捷方式，原件一律不动。
        panel_head = _norm(target) + os.sep
        others = []
        for it in win.get("items") or []:
            p = str(it.get("path") or "")
            if not p or _is_shell(p) or not os.path.exists(p):
                continue
            key = _norm(p)
            if key.startswith(panel_head):
                continue                     # 已经在这块板的夹子里了
            if os.path.dirname(key) == _norm(root):
                newp = _move_into(p, target)  # 老布局：真件搬进来
                if newp != p:
                    _rekey_moved(p, newp)
                    it["path"] = newp
                    changed = True
                continue
            if _in_other_panel(p, cfg):
                continue                     # 别的板的夹子里的东西，别抢
            others.append(it)
        if others:
            from desk_dnd import make_shortcuts

            got = make_shortcuts([str(it.get("path") or "") for it in others], target)
            for it, lnk in zip(others, got):
                if lnk and os.path.normcase(lnk) != os.path.normcase(str(it.get("path") or "")):
                    it["path"] = lnk
                    changed = True
        if win.get("board_folder") != desired:
            win["board_folder"] = desired
            changed = True
    return changed


def sweep_board(cfg: dict | None = None) -> list[str]:
    """board 里没人用的残留收进回收站（板子 / 快捷方式 / 搬家记录都算「在用」）。"""
    root = board_root()
    if not os.path.isdir(root):
        return []
    try:
        from desk_dnd import recycle
    except Exception:  # noqa: BLE001
        return []
    if cfg is None:
        try:
            from desk_config import load_config

            cfg = load_config()
        except Exception:  # noqa: BLE001
            cfg = {}
    used = board_in_use(cfg)
    names = {n.lower() for n in panel_folder_names(cfg)}
    gone: list[str] = []

    def _sweep_one(path: str):
        if _norm(path) in used:
            return
        if os.path.isdir(path) and not os.listdir(path):
            try:
                os.rmdir(path)                   # 空夹子直接删掉，不用进回收站
                gone.append(path)
            except OSError:
                pass
            return
        if recycle(path):
            gone.append(path)

    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if os.path.isdir(path):
            for sub in sorted(os.listdir(path)):
                _sweep_one(os.path.join(path, sub))
            if not os.listdir(path):
                try:
                    os.rmdir(path)
                except OSError:
                    pass
        else:
            _sweep_one(path)
    return gone


def _board_target(folder: str, base: str, used: set[str] | None = None) -> str:
    """这次搬进来该落在 board 里的哪个名字：同名的孤儿先收掉，把名字腾出来再另起。"""
    from desk_dnd import free_name, recycle

    if used is None:
        used = board_in_use()
    stem, ext = os.path.splitext(base)
    cand = os.path.join(folder, base)
    if not os.path.exists(cand):
        return cand
    if _norm(cand) not in used:
        recycle(cand)                       # 上次留下的孤儿，腾名字
        if not os.path.exists(cand):
            return cand
    return free_name(folder, stem, ext)


def new_window(windows: list[dict], screen: QRect | None = None) -> dict:
    """新建一块空白面板：标题按序号取，摆在已有的右边一点，别叠在一起。"""
    index = len(windows)
    win = norm_win({}, index)
    win["title"] = window_label(index)
    if screen is None or screen.isNull():
        return win
    step = 36
    win["x"] = screen.left() + 120 + step * index
    win["y"] = screen.top() + 120 + step * index
    return win


def win_size(cfg: dict) -> QSize:
    """按列数/行数/图标大小/行列距算出这块面板该多大（逻辑像素）。"""
    icon = _as_int(cfg.get("icon"), 44, ICON_MIN, ICON_MAX)
    cols = _as_int(cfg.get("cols"), 4, COLS_MIN, COLS_MAX)
    rows = _as_int(cfg.get("rows"), 2, ROWS_MIN, ROWS_MAX)
    gap_x, gap_y = gaps(cfg)
    cell_w = icon + 26
    cell_h = icon + 40            # 图标下面留两行字
    width = PAD * 2 + cols * cell_w + (cols - 1) * gap_x
    height = PAD * 2 + rows * cell_h + (rows - 1) * gap_y
    if cfg.get("title_bar", True):
        height += TITLE_H + 4
    return QSize(width, height)


class WinCell(QWidget):
    """桌面窗口里的一格：上面图标、下面名字（两行，不出现省略号）。"""

    def __init__(self, win: "DesktopWindow", item: dict):
        super().__init__(win)
        self.win = win
        self.item = item
        self.path = item["path"]
        self._hover = False
        self._down = False
        self._sel = False                 # 框选 / Ctrl+单击 选中的那一格
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setToolTip(self.label() + "\n" + self.path)
        self._pix = None

    def label(self) -> str:
        text = str(self.item.get("label") or "").strip()
        if text:
            return text
        return win_display_name(self.path)

    def icon_pixmap(self):
        if self._pix is None:
            from desk_icons import icon_for

            size = int(self.win.cfg.get("icon") or 44)
            try:
                icon = icon_for(self.path, bool(self.win.no_arrow))
                if icon is not None and not icon.isNull():
                    big = icon.pixmap(QSize(size * 2, size * 2))
                    if big is not None and not big.isNull():
                        self._pix = big.scaled(
                            size, size,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation)
            except Exception:
                self._pix = None
        return self._pix

    def drop_icon_cache(self):
        self._pix = None
        self.update()

    def selected(self) -> bool:
        return bool(self._sel)

    def set_selected(self, on: bool):
        on = bool(on)
        if on != self._sel:
            self._sel = on
            self.update()

    def enterEvent(self, event):  # noqa: N802
        self._hover = True
        # 壳项（回收站这类）状态会在别处变（清空、还原、别的地方删东西），
        # 鼠标一进来就重新取一张，省得板子上一直挂着旧图标。
        try:
            from desk_icons import is_shell_path

            if is_shell_path(self.path):
                self._pix = None
        except Exception:
            pass
        self.update()

    def leaveEvent(self, event):  # noqa: N802
        self._hover = False
        self.update()

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._down = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._down:
            self._down = False
            self.update()
            if self.rect().contains(event.position().toPoint()):
                if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                    # Ctrl+单击：只加选/取消，不打开
                    self.win.toggle_cell(self)
                else:
                    self.win.open_path(self.path)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):  # noqa: N802
        self.win.cell_menu(self, event.globalPos())
        event.accept()

    def paintEvent(self, event):  # noqa: N802
        pal = self.win.pal
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        box = self.rect().adjusted(1, 1, -1, -1)
        if self._sel:
            # 选中：淡蓝底 + 一圈强调色，跟面板那边一样的观感
            accent = QColor(pal["accent"])
            fill = QColor(accent)
            fill.setAlpha(46)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(box, 9, 9)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(accent, 2))
            p.drawRoundedRect(box, 9, 9)
        if self._hover or self._down:
            color = QColor(*pal["press"]) if self._down else QColor(*pal["hover"])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(box, 9, 9)

        icon = int(self.win.cfg.get("icon") or 44)
        pix = self.icon_pixmap()
        top = 4
        if pix is not None and not pix.isNull():
            target = QRect((self.width() - icon) // 2, top, icon, icon)
            p.drawPixmap(target, pix)
        else:
            p.setPen(QPen(QColor(pal["hint"]), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRect((self.width() - icon) // 2, top, icon, icon), 6, 6)

        text = self.label()
        area = QRect(2, top + icon + 4, self.width() - 4, self.height() - (top + icon + 4))
        font = QFont(self.font())
        for px in (11, 10, 9, 8):
            font.setPixelSize(px)
            metrics = QFontMetrics(font)
            lines = _wrap(text, area.width(), metrics, 2)
            if len(lines) * metrics.height() <= area.height() and all(
                    metrics.horizontalAdvance(line) <= area.width() for line in lines):
                break
        p.setFont(font)
        p.setPen(QColor(pal["text"]))
        metrics = QFontMetrics(font)
        line_h = metrics.height()
        y = area.top() + (area.height() - line_h * len(lines)) // 2 + metrics.ascent()
        for line in lines:
            p.drawText(QRect(area.left(), y - metrics.ascent(), area.width(), line_h),
                       int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter), line)
            y += line_h
        p.end()


def _wrap(text: str, width: int, metrics: QFontMetrics, max_lines: int) -> list[str]:
    """按宽度折行，最多 max_lines 行；超出就靠压字号，不画省略号。

    英文/数字按单词折（别把 MiStripPanel 拆成 MiStrip Pan/el），中文逐字折。
    """
    if width <= 8 or not text:
        return [text] if text else [""]
    lines: list[str] = []
    for chunk in str(text).split("\n"):
        ascii_heavy = sum(1 for ch in chunk if ord(ch) < 128) >= max(1, len(chunk) * 0.6)
        pieces = []
        if ascii_heavy:
            for word in chunk.split(" "):
                while word:
                    cut = len(word)
                    while cut > 0 and metrics.horizontalAdvance(word[:cut]) > width:
                        cut -= 1
                    if cut <= 0:
                        cut = 1
                    pieces.append(word[:cut])
                    word = word[cut:]
        else:
            rest = chunk
            while rest:
                cut = len(rest)
                while cut > 0 and metrics.horizontalAdvance(rest[:cut]) > width:
                    cut -= 1
                if cut <= 0:
                    cut = 1
                pieces.append(rest[:cut])
                rest = rest[cut:]
        if ascii_heavy:
            rows: list[str] = []
            for piece in pieces:
                if rows and metrics.horizontalAdvance(rows[-1] + " " + piece) <= width:
                    rows[-1] = rows[-1] + " " + piece
                else:
                    rows.append(piece)
            lines.extend(rows)
        else:
            lines.extend(pieces)
        if len(lines) >= max_lines and chunk is not str(text).split("\n")[-1]:
            lines = lines[:max_lines]
            return lines
    return (lines or [""])[:max_lines]


def win_display_name(path: str) -> str:
    """名字取系统的显示名（.lnk 会变成它指向的东西的名字，去掉扩展名）。"""
    try:
        from desk_icons import shell_display_name

        name = str(shell_display_name(path) or "").strip()
        if name:
            return name
    except Exception:
        pass
    base = os.path.basename(str(path).rstrip("\\/"))
    stem, ext = os.path.splitext(base)
    return stem if ext.lower() in (".lnk", ".url") and stem else base


class Grip(QWidget):
    """板子四个角那条透明热区：拖角改列数/行数（四边随手都能拖整块，改大小只在角上）。"""

    def __init__(self, win: "DesktopWindow", corner: str):
        super().__init__(win)
        self.win = win
        self.corner = corner                     # lt / rt / lb / rb
        if corner in ("lt", "rb"):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        else:
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
        self.setToolTip("拖这个角改每行几格 / 能放几行")
        self.setStyleSheet("background: transparent;")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton \
                and self.win.begin_resize(self.corner, event.globalPosition().toPoint()):
            event.accept()
            return
        event.ignore()

    def mouseMoveEvent(self, event):  # noqa: N802
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.win.resize_to(event.globalPosition().toPoint())
            event.accept()
            return
        event.ignore()

    def mouseReleaseEvent(self, event):  # noqa: N802
        self.win.end_resize()
        event.accept()


class DesktopWindow(QWidget):
    """一块桌面面板：标题栏（可藏）+ 图标格。拖文件进来就收下，位置/大小记在 cfg 里。"""

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.pal = WIN_SKINS["dark"]
        self.skin = "dark"                  # 跟全局皮肤走，由主程序换皮肤时同步
        self.no_arrow = True
        self.index = 0                      # 第几块（主程序排的序号，回调里要用）
        self.on_save = None                 # 改完（位置/增删/隐藏标题…）叫主程序落盘
        self.on_open_prefs = None           # 点小齿轮：打开配置、停在「桌面窗口 N」那一页
        self.on_remove = None               # 删除这个窗口
        self._cells: list[WinCell] = []
        self._drag_from = None
        self._drag_origin = None
        self._press_in_cell = False
        # 拖进来待处理（弹菜单必须等 drop 的鼠标抬起走完，否则菜单会被立刻关掉）
        self._pending_drop: list[str] = []
        # 框选多选
        self._sel: list[WinCell] = []
        self._band = None
        self._band_origin = QPoint()
        self._band_active = False
        # 拖边改大小
        self._rs_side = ""
        self._rs_start = QPoint()
        self._rs_cols = 0
        self._rs_rows = 0
        self._rs_geo = None
        self._grips: dict = {}
        # 壳项图标的盯梢（回收站清空后图标源会换个 ico 文件）
        self._shell_timer = None
        self._shell_marks: dict = {}

        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setAcceptDrops(True)
        self.setWindowTitle(str(cfg.get("title") or "桌面窗口"))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.title_bar = QWidget()
        self.title_bar.setFixedHeight(TITLE_H)
        bar = QHBoxLayout(self.title_bar)
        bar.setContentsMargins(PAD + 2, 7, PAD + 6, 0)
        bar.setSpacing(6)
        self.title_lbl = QLabel(str(cfg.get("title") or ""))
        self.title_lbl.setObjectName("wintitle")
        bar.addWidget(self.title_lbl, 1)
        self.gear_btn = QPushButton("⚙")
        self.gear_btn.setObjectName("wingear")
        self.gear_btn.setFixedSize(22, 22)
        self.gear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gear_btn.setToolTip("打开这个窗口的设置")
        self.gear_btn.clicked.connect(self._open_prefs)
        bar.addWidget(self.gear_btn)
        outer.addWidget(self.title_bar)
        # 标题条/标题字上的按、拖自己接过来（拖动整块板），⚙ 仍然照常收点击
        self.title_bar.installEventFilter(self)
        self.title_lbl.installEventFilter(self)

        self.holder = QWidget()
        self.grid = QGridLayout(self.holder)
        self.grid.setContentsMargins(PAD, 2 if cfg.get("title_bar", True) else PAD, PAD, PAD)
        gap_x, gap_y = gaps(cfg)
        self.grid.setHorizontalSpacing(gap_x)
        self.grid.setVerticalSpacing(gap_y)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        outer.addWidget(self.holder, 1)

        self.empty_lbl = QLabel("把快捷方式、文件、文件夹拖进来")
        self.empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_lbl.setWordWrap(True)
        self.empty_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.empty_lbl.setParent(self.holder)

        # 四个角的透明热区（放最后，压在卡片上面才收得到鼠标）
        for corner in ("lt", "rt", "lb", "rb"):
            self._grips[corner] = Grip(self, corner)
        self._layout_grips()
        self._apply_skin_qss()

    # ------------------------------------------------------------ 基本
    def _apply_skin_qss(self):
        """标题字和右上角齿轮的样式（跟着皮肤走，齿轮自带边框，位置留够不被圆角啃掉）。"""
        pal = self.pal
        dark = self.skin != "light"
        fg = "#E7ECF6" if dark else "#28304A"
        line = "rgba(255,255,255,0.18)" if dark else "rgba(20,30,60,0.18)"
        bg = "rgba(255,255,255,0.07)" if dark else "rgba(20,30,60,0.05)"
        bg_hover = "rgba(255,255,255,0.16)" if dark else "rgba(20,30,60,0.13)"
        bg_press = "rgba(255,255,255,0.24)" if dark else "rgba(20,30,60,0.2)"
        self.setStyleSheet(
            "QLabel#wintitle { color: %s; font-size: 13px; font-weight: 600;"
            " background: transparent; }"
            "QPushButton#wingear { border: 1px solid %s; border-radius: 7px;"
            " background: %s; color: %s; font-size: 13px; padding: 0px; }"
            "QPushButton#wingear:hover { background: %s; }"
            "QPushButton#wingear:pressed { background: %s; }"
            % (fg, line, bg, fg, bg_hover, bg_press))

    def refresh(self, cfg: dict | None = None):
        """按配置重画（图片/名字/行列/皮肤变了都走这里）。"""
        if cfg is not None:
            self.cfg = cfg
        self.pal = WIN_SKINS[self.skin] \
            if self.skin in WIN_SKINS else WIN_SKINS["dark"]
        self._apply_skin_qss()
        title_bar = bool(self.cfg.get("title_bar", True))
        self.title_bar.setVisible(title_bar)
        self.title_lbl.setText(str(self.cfg.get("title") or ""))
        self.setWindowTitle(str(self.cfg.get("title") or ""))
        margins = (PAD, 2, PAD, PAD) if title_bar else (PAD, PAD, PAD, PAD)
        self.grid.setContentsMargins(*margins)
        gap_x, gap_y = gaps(self.cfg)
        self.grid.setHorizontalSpacing(gap_x)
        self.grid.setVerticalSpacing(gap_y)
        self._rebuild()
        self.setFixedSize(win_size(self.cfg))
        self._place_empty_hint()
        self.update()
        # 板上有壳项（回收站这类）就开一个便宜的盯梢：图标源换文件了跟着换
        self._shell_marks = {}
        try:
            if any(self._is_shell(c.path) for c in self._cells):
                self._start_shell_watch(force=True)
        except Exception:
            pass

    def _rebuild(self):
        for cell in self._cells:
            self.grid.removeWidget(cell)
            cell.setParent(None)
            cell.deleteLater()
        self._cells = []
        self._sel = []                     # 格子都重建了，旧的选中记录作废
        cols = _as_int(self.cfg.get("cols"), 4, COLS_MIN, COLS_MAX)
        icon = _as_int(self.cfg.get("icon"), 44, ICON_MIN, ICON_MAX)
        cell_w, cell_h = icon + 26, icon + 40
        for index, item in enumerate(self.cfg.get("items") or []):
            cell = WinCell(self, item)
            cell.setFixedSize(cell_w, cell_h)
            self.grid.addWidget(cell, index // cols, index % cols)
            self._cells.append(cell)
        self.empty_lbl.setVisible(not self._cells)
        self._place_empty_hint()

    def _place_empty_hint(self):
        if not self._cells:
            self.empty_lbl.setStyleSheet("color: %s; font-size: 12px;" % self.pal["hint"])
            self.empty_lbl.setGeometry(self.holder.rect().adjusted(14, 6, -14, -6))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._place_empty_hint()
        self._layout_grips()

    def paintEvent(self, event):  # noqa: N802
        pal = self.pal
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        box = self.rect().adjusted(1, 1, -1, -1)
        radius = 14
        # 先给整块铺一层 alpha=1 的底：圆角外那点像素不透明，鼠标才点得到（否则分层窗会穿透过去）
        p.fillRect(self.rect(), QColor(0, 0, 0, 1))
        path = QPainterPath()
        path.addRoundedRect(box.toRectF(), radius, radius)
        # 透明度只压底子（卡片本身），字和图标照旧实的；能一路拉到 0%（只剩图标和名字）
        alpha = board_opacity(self.cfg)
        p.setOpacity(alpha)
        p.setPen(QPen(QColor(*pal["border"]), 1))
        p.setBrush(QColor(*pal["bg"]))
        if alpha > 0:
            p.drawPath(path)
        p.setOpacity(1.0)
        # 钉住（固定位置）不再描任何强调边——以前那道蓝框就是它，用户要求去掉
        p.end()

    # ------------------------------------------------------------ 拖动 / 改大小
    def eventFilter(self, obj, event):  # noqa: N802
        """标题条和标题字上的拖动由板子接手（⚙ 是子按钮，点它照样弹设置）。"""
        if obj is self.title_bar or obj is self.title_lbl:
            kind = event.type()
            if kind == QEvent.Type.MouseButtonPress \
                    and event.button() == Qt.MouseButton.LeftButton:
                if self.begin_drag(event.globalPosition().toPoint()):
                    return True
            elif kind == QEvent.Type.MouseMove and self._drag_from is not None:
                self.drag_to(event.globalPosition().toPoint())
                return True
            elif kind == QEvent.Type.MouseButtonRelease and self._drag_from is not None:
                self.end_drag()
                return True
            elif kind == QEvent.Type.ContextMenu:
                self.blank_menu(event.globalPos())
                return True
        return super().eventFilter(obj, event)

    def begin_drag(self, gpos: QPoint) -> bool:
        if self.cfg.get("locked"):
            return False
        self._drag_from = gpos - self.frameGeometry().topLeft()
        self._drag_origin = QPoint(self.x(), self.y())
        return True

    def drag_to(self, gpos: QPoint):
        if self._drag_from is None:
            return
        self.move(self._clamped(gpos - self._drag_from))

    def end_drag(self):
        if self._drag_from is None:
            return
        self._drag_from = None
        if self._drag_origin is not None and QPoint(self.x(), self.y()) != self._drag_origin:
            self.cfg["x"], self.cfg["y"] = int(self.x()), int(self.y())
            self._save()
        self._drag_origin = None

    def _in_margin(self, pos: QPoint) -> bool:
        """按在卡片最外那圈边距上 = 拖整块；按在格子区域里的空白 = 拉框选。"""
        w, h = self.width(), self.height()
        return (pos.x() < PAD or pos.x() >= w - PAD
                or pos.y() < PAD or pos.y() >= h - PAD)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            child = self.childAt(pos)
            self._press_in_cell = isinstance(child, WinCell)
            if not self._press_in_cell:
                if self._in_margin(pos) and self.begin_drag(event.globalPosition().toPoint()):
                    event.accept()
                    return
                # 格子区域里的空白：左键拖出虚线框，框住的格子一起选中
                self._band_begin(pos)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._band_active and event.buttons() & Qt.MouseButton.LeftButton:
            self._band_move(event.position().toPoint())
            event.accept()
            return
        if self._drag_from is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.drag_to(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if self._band_active:
            mods = event.modifiers()
            self._band_end(event.position().toPoint(),
                           bool(mods & Qt.KeyboardModifier.ControlModifier))
            event.accept()
            return
        if self._drag_from is not None:
            self.end_drag()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # ---- 框选 / 多选
    def selected_cells(self) -> list[WinCell]:
        return [c for c in self._sel if c in self._cells]

    def clear_selection(self):
        for cell in self._sel:
            try:
                cell.set_selected(False)
            except RuntimeError:
                pass
        self._sel = []

    def select_cells(self, cells, additive: bool = False):
        if not additive:
            self.clear_selection()
        for cell in cells or []:
            if cell in self._cells and cell not in self._sel:
                self._sel.append(cell)
                cell.set_selected(True)

    def toggle_cell(self, cell: WinCell):
        if cell in self._sel:
            self._sel.remove(cell)
            cell.set_selected(False)
        else:
            self._sel.append(cell)
            cell.set_selected(True)

    def select_all_cells(self):
        self.select_cells(list(self._cells))

    def _band_begin(self, pos: QPoint):
        if self._band is None:
            self._band = QRubberBand(QRubberBand.Shape.Rectangle, self)
            self._band.setStyleSheet(
                "background-color: rgba(110,170,250,40);"
                "border: 1px dashed rgba(110,170,250,220);")
        self._band_origin = QPoint(pos)
        self._band_active = True
        self._band.setGeometry(QRect(self._band_origin, QSize(0, 0)))
        self._band.show()
        self._band.raise_()

    def _band_move(self, pos: QPoint):
        if not self._band_active or self._band is None:
            return
        self._band.setGeometry(QRect(self._band_origin, QPoint(pos)).normalized())

    def _band_end(self, pos: QPoint, additive: bool = False):
        if not self._band_active:
            return
        self._band_active = False
        rect = QRect(self._band_origin, QPoint(pos)).normalized()
        if self._band is not None:
            self._band.hide()
        if rect.width() < 4 and rect.height() < 4:
            # 空白处点一下：收掉选中（拖动整块请按最外那圈边）
            if not additive:
                self.clear_selection()
            return
        picked = []
        for cell in self._cells:
            box = QRect(cell.mapTo(self, QPoint(0, 0)), cell.size())
            if box.isEmpty():
                continue                   # 还没排版好的格子不参与（几何是 0 会全中）
            if box.intersects(rect):
                picked.append(cell)
        self.select_cells(picked, additive)

    # ---- 拖角改列数 / 行数（四个角各一块热区，钉住时不动）
    def begin_resize(self, side: str, gpos: QPoint) -> bool:
        if self.cfg.get("locked"):
            return False
        self._rs_side = side
        self._rs_start = gpos
        self._rs_cols = _as_int(self.cfg.get("cols"), 4, COLS_MIN, COLS_MAX)
        self._rs_rows = _as_int(self.cfg.get("rows"), 2, ROWS_MIN, ROWS_MAX)
        self._rs_geo = QRect(self.x(), self.y(), self.width(), self.height())
        return True

    def resize_to(self, gpos: QPoint):
        if not self._rs_side:
            return
        icon = _as_int(self.cfg.get("icon"), 44, ICON_MIN, ICON_MAX)
        gap_x, gap_y = gaps(self.cfg)
        dx = int(gpos.x()) - int(self._rs_start.x())
        dy = int(gpos.y()) - int(self._rs_start.y())
        cols, rows = self._rs_cols, self._rs_rows
        if "l" in self._rs_side:
            cols = self._rs_cols + int(round(-dx / float(icon + 26 + gap_x)))
        if "r" in self._rs_side:
            cols = self._rs_cols + int(round(dx / float(icon + 26 + gap_x)))
        if "t" in self._rs_side:
            rows = self._rs_rows + int(round(-dy / float(icon + 40 + gap_y)))
        if "b" in self._rs_side:
            rows = self._rs_rows + int(round(dy / float(icon + 40 + gap_y)))
        cols = max(COLS_MIN, min(COLS_MAX, cols))
        rows = max(ROWS_MIN, min(ROWS_MAX, rows))
        if cols == self.cfg.get("cols") and rows == self.cfg.get("rows"):
            return
        self.cfg["cols"], self.cfg["rows"] = int(cols), int(rows)
        self.refresh()
        # 钉住另一边：拖左边就保持右沿、拖上边就保持下沿
        x, y = self._rs_geo.x(), self._rs_geo.y()
        if "l" in self._rs_side:
            x = self._rs_geo.x() + self._rs_geo.width() - self.width()
        if "t" in self._rs_side:
            y = self._rs_geo.y() + self._rs_geo.height() - self.height()
        self.move(self._clamped(QPoint(x, y)))
        self.cfg["x"], self.cfg["y"] = int(self.x()), int(self.y())

    def end_resize(self):
        if not self._rs_side:
            return
        self._rs_side = ""
        self._rs_geo = None
        self._save()

    def _layout_grips(self):
        """四条边那圈透明热区（拿来拖大小），跟着尺寸重排。"""
        w, h = self.width(), self.height()
        e = min(EDGE, max(8, w // 3), max(8, h // 3))
        self._grips["lt"].setGeometry(0, 0, e, e)
        self._grips["rt"].setGeometry(w - e, 0, e, e)
        self._grips["lb"].setGeometry(0, h - e, e, e)
        self._grips["rb"].setGeometry(w - e, h - e, e, e)
        for grip in self._grips.values():
            grip.raise_()

    def _clamped(self, pos: QPoint) -> QPoint:
        screen = self.screen() or self.windowHandle().screen() if self.windowHandle() else None
        if screen is None:
            return pos
        area = screen.availableGeometry()
        # 板子比屏幕还大（30 列 × 20 行那种）时，别做 min/max 取反，直接贴左上
        if self.width() >= area.width():
            x = area.left()
        else:
            x = max(area.left(), min(area.right() - self.width() + 1, pos.x()))
        if self.height() >= area.height():
            y = area.top()
        else:
            y = max(area.top(), min(area.bottom() - self.height() + 1, pos.y()))
        return QPoint(x, y)

    def move_to_saved(self):
        x, y = self.cfg.get("x"), self.cfg.get("y")
        if x is None or y is None:
            return False
        self.move(self._clamped(QPoint(int(x), int(y))))
        return True

    # ------------------------------------------------------------ 拖入
    def dragEnterEvent(self, event):  # noqa: N802
        mime = event.mimeData()
        # 「回收站」「此电脑」这类桌面外壳项拖过来时，mime 里不一定有 urls，
        # 光看 hasUrls() 会当场拒掉——手感就是「拖到板子上没反应」。
        try:
            from desk_dnd import SHELL_CIDA, drop_paths

            if drop_paths(mime) or mime.hasUrls() or mime.hasFormat(SHELL_CIDA):
                event.setDropAction(Qt.DropAction.CopyAction)
                event.acceptProposedAction()
                return
        except Exception:
            pass
        if mime.hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):  # noqa: N802
        self.dragEnterEvent(event)

    def dropEvent(self, event):  # noqa: N802
        paths: list[str] = []
        try:
            from desk_dnd import drop_paths

            paths = list(drop_paths(event.mimeData()) or [])
        except Exception:
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if not paths:
            event.ignore()
            return
        # 关键：不能在 dropEvent 里同步弹菜单。Windows 的拖放循环这时候还没把
        # 鼠标抬起那一下消化完，弹出来的 QMenu 会被立刻关掉、exec() 直接返回 None，
        # 于是看起来"根本没问"、东西也没进格子。先收下，等拖放彻底结束再问。
        self._pending_drop = paths
        event.acceptProposedAction()
        QTimer.singleShot(0, self._finish_drop_ask)

    def _finish_drop_ask(self):
        """拖放结束后再问「复制还是移动」——异步一次，事件循环回到空闲才弹。"""
        paths = list(self._pending_drop or [])
        self._pending_drop = []
        if not paths:
            return
        QTimer.singleShot(220, lambda: self._ask_and_add(paths))

    def _ask_and_add(self, paths):
        try:
            self.raise_()
        except Exception:
            pass
        from desk_icons import is_shell_path

        if paths and all(is_shell_path(p) for p in paths):
            # 回收站 / 此电脑 这类外壳项没有「原件」可搬，也就没有复制还是移动可选，直接收下
            self.add_paths(paths)
            return
        mode = ask_drop_mode(self)
        if mode not in ("copy", "move"):
            return
        # 板子自己就摆在眼前，用板子正中当「这次操作发生的位置」认屏
        anchor = self.mapToGlobal(self.rect().center())
        if mode == "move" and not ask_move_confirm(self, len(paths), anchor):
            mode = "copy"
        self.add_paths(self.stage_paths(paths, mode))

    def stage_paths(self, paths, mode: str = "copy") -> list[str]:
        """移动就把原件真的搬进这块板自己的 board 夹子（board\\<面板名>）；复制只记路径，原件不动。"""
        paths = [str(p) for p in (paths or [])]
        folder = panel_board_dir(self.cfg, int(getattr(self, "index", 0)),
                                 getattr(self, "root_cfg", None))
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception:
            return paths
        if mode != "move":
            # 「复制」= 原件不动，在夹子里放个指向它的快捷方式；面板上有几格，夹子里就有几件
            from desk_dnd import make_shortcuts

            todo = [p for p in paths if os.path.exists(p) and not _is_shell(p)]
            got = make_shortcuts(todo, folder)
            mapping = dict(zip(todo, got))
            return [mapping.get(p) or p for p in paths]
        from desk_dnd import note_moved

        used = board_in_use(getattr(self, "root_cfg", None))
        out: list[str] = []
        for path in paths:
            if not os.path.exists(path):
                out.append(path)
                continue
            base = os.path.basename(path.rstrip("\\/"))
            dst = _board_target(folder, base, used)
            try:
                shutil.move(path, dst)
                note_moved(dst, path)      # 记着来路：删板子/移出时搬回原位置
                used.add(_norm(dst))       # 这一批里刚搬进来的也算「在用」
                out.append(dst)
            except Exception:
                out.append(path)
        return out

    def _fit_capacity(self, count: int) -> bool:
        """格子不够就自动加行（行满了再加列）。否则拖进来的东西会掉到板子外面看不见。"""
        cols = _as_int(self.cfg.get("cols"), 4, COLS_MIN, COLS_MAX)
        rows = _as_int(self.cfg.get("rows"), 2, ROWS_MIN, ROWS_MAX)
        grew = False
        while cols * rows < count:
            if rows < ROWS_MAX:
                rows += 1
            elif cols < COLS_MAX:
                cols += 1
            else:
                break
            grew = True
        if grew:
            self.cfg["cols"], self.cfg["rows"] = int(cols), int(rows)
        return cols * rows >= count

    def add_paths(self, paths) -> int:
        """把路径收进这一格（同一路径只留一份）。返回真正加进去的条数。"""
        items = list(self.cfg.get("items") or [])
        have = {os.path.normcase(str(it.get("path") or "")) for it in items}
        added = 0
        for raw in paths or []:
            path = str(raw or "").strip()
            if not path:
                continue
            from desk_icons import is_shell_path

            # 外壳项（::{CLSID} 这种）本来就没有对应的文件，不能按 os.path.exists 卡掉
            if not is_shell_path(path) and not os.path.exists(path):
                continue
            key = os.path.normcase(path)
            if key in have:
                continue
            have.add(key)
            items.append({"path": path, "label": ""})
            added += 1
        if added:
            self.cfg["items"] = items
            fits = self._fit_capacity(len(items))
            self.refresh()
            self._save()
            if not fits:
                from PyQt6.QtWidgets import QMessageBox

                keep = COLS_MAX * ROWS_MAX
                QMessageBox.information(
                    self, "这块板满了",
                    "一块板最多放 %d 个（%d 列 × %d 行），多出来的放不进去了。"
                    "可以再开一块板放剩下的。" % (keep, COLS_MAX, ROWS_MAX))
        return added

    def remove_item(self, cell: WinCell):
        self.remove_items([cell])

    def rename_item(self, cell: WinCell, text: str):
        for it in self.cfg.get("items") or []:
            if os.path.normcase(str(it.get("path") or "")) == os.path.normcase(cell.path):
                it["label"] = str(text or "").strip()[:24]
        self.refresh()
        self._save()

    def release_items(self) -> int:
        """把当初「移动」搬进来的东西搬回它原来的位置（删板子 / 移出时用）。

        复制进来的本来就没动原件，不用管；返回真搬回去了几个。
        搬不回去的孤儿顺手收掉，别在 board 里越攒越多。
        """
        from desk_dnd import restore_many

        paths = [str(it.get("path") or "") for it in (self.cfg.get("items") or [])]
        back = len(restore_many(paths))
        self._sweep_board()
        return back

    def _sweep_board(self) -> list[str]:
        """board 里没人用了的收进回收站（板子 / 快捷方式 / 搬家记录都算「在用」）。"""
        try:
            return sweep_board(getattr(self, "root_cfg", None))
        except Exception:  # noqa: BLE001
            return []

    def remove_items(self, cells):
        """移出一批格子（一次落盘）。当初「移动」搬进来的会搬回原位置。"""
        keys = {os.path.normcase(str(c.path)) for c in (cells or [])}
        if not keys:
            return
        gone = [it for it in (self.cfg.get("items") or [])
                if os.path.normcase(str(it.get("path") or "")) in keys]
        keep = [it for it in (self.cfg.get("items") or [])
                if os.path.normcase(str(it.get("path") or "")) not in keys]
        self.cfg["items"] = keep
        self.clear_selection()
        self.refresh()
        self._save()
        try:
            from desk_dnd import restore_many

            restore_many([str(it.get("path") or "") for it in gone])
        except Exception:
            pass
        self._sweep_board()

    def open_many(self, cells):
        for cell in cells or []:
            self.open_path(cell.path)

    # ------------------------------------------------------------ 菜单 / 动作
    @staticmethod
    def _is_shell(path: str) -> bool:
        try:
            from desk_icons import is_shell_path

            return is_shell_path(str(path or ""))
        except Exception:
            return False

    def _cell_verbs(self, cell: WinCell) -> list:
        """这一格自己能跑的动词（回收站的「全部还原 / 清空回收站」就靠它）。"""
        path = str(cell.path or "")
        if not path:
            return []
        try:
            import desk_icons

            if desk_icons.is_shell_path(path):
                return desk_icons.shell_verbs(path)
            return desk_icons.file_verbs(path)
        except Exception:
            return []

    def _run_cell_verb(self, path: str, verb: str):
        try:
            import desk_icons

            desk_icons.run_verb(path, verb)
        except Exception:
            pass
        # 清空 / 还原是异步的（还要用户点「确定」，壳项自己也是过一会儿才换图标），
        # 所以不猜时刻：常驻一个便宜的盯梢，图标源真变了再重画（见 _tick_shell_icons）。
        self._start_shell_watch(force=True)

    # ---- 外壳项图标盯梢：清空回收站后垃圾桶得从满桶变空桶
    @staticmethod
    def _shell_marker(path: str):
        """壳项图标「源头」的指纹：DefaultIcon 指的文件 + 它的改动时间 / 大小。

        改过名的回收站（Arke 那种）是两个 ico，空桶 / 满桶各一个，
        清空后壳把注册表 DefaultIcon 换个文件指过去 —— 盯着这一条就够，不用每秒解图。
        """
        try:
            from desk_icons import shell_default_icon

            fname = str(shell_default_icon(path) or "")
            if not fname:
                return None
            st = os.stat(fname)
            return (fname, int(st.st_mtime), int(st.st_size))
        except Exception:
            return None

    def _start_shell_watch(self, force: bool = False):
        if not force and not any(self._is_shell(c.path) for c in getattr(self, "_cells", [])):
            return
        if getattr(self, "_shell_timer", None) is None:
            self._shell_timer = QTimer(self)
            self._shell_timer.timeout.connect(self._tick_shell_icons)
        # 基准先按现在这一刻记下来，之后变了才算「换了图标」
        if not getattr(self, "_shell_marks", None):
            self._shell_marks = {c.path: self._shell_marker(c.path)
                                 for c in getattr(self, "_cells", []) or []
                                 if self._is_shell(c.path)}
        self._shell_timer.start(2000)

    def _tick_shell_icons(self):
        seen = {}
        changed = []
        for cell in getattr(self, "_cells", []) or []:
            if not self._is_shell(cell.path):
                continue
            marker = self._shell_marker(cell.path)
            seen[cell.path] = marker
            if marker is not None and self._shell_marks.get(cell.path) != marker:
                changed.append(cell)
        self._shell_marks = seen
        if not seen and getattr(self, "_shell_timer", None) is not None:
            self._shell_timer.stop()
            return
        for cell in changed:
            try:
                cell.drop_icon_cache()
            except Exception:
                pass
        if changed:
            self.update()

    def _drop_icon_caches(self):
        for cell in getattr(self, "_cells", []) or []:
            try:
                cell.drop_icon_cache()
            except Exception:
                pass
        self.update()

    def cell_menu_actions(self, cell: WinCell) -> list:
        """这一格的右键菜单项（None 表示分隔线）；选中好几格时换成批量项。"""
        sel = self.selected_cells()
        if cell not in sel:
            sel = [cell]                   # 右键没选中的格子：只当这一格办事
        if len(sel) > 1:
            n = len(sel)
            return [
                ("打开所选 %d 个" % n, lambda: self.open_many(sel)),
                None,
                ("从窗口移出所选 %d 个" % n, lambda: self.remove_items(sel)),
                ("取消选择", self.clear_selection),
            ]
        out = [("打开", lambda: self.open_path(cell.path))]
        # 跟面板一致：壳项（回收站/此电脑这类）自己登记的动词也列出来，比如「清空回收站」
        for verb, label in self._cell_verbs(cell):
            out.append((label, lambda v=verb, p=str(cell.path or ""): self._run_cell_verb(p, v)))
        if not self._is_shell(cell.path):
            out.append(("打开所在位置", lambda: self.reveal(cell.path)))
        out += [
            ("改个名字…", lambda: self._ask_rename(cell)),
            None,
            ("从窗口移出", lambda: self.remove_item(cell)),
        ]
        if sel:
            out.append(("取消选择", self.clear_selection))
        return out

    def blank_menu_actions(self) -> list:
        """板子空白处（含标题栏）的右键菜单项。"""
        out = [
            ("添加文件…", lambda: self._pick(False)),
            ("添加文件夹…", lambda: self._pick(True)),
            None,
        ]
        if self._cells:
            out.append(("全选（%d 个）" % len(self._cells), self.select_all_cells))
            if self.selected_cells():
                out.append(("取消选择", self.clear_selection))
            out.append(None)
        out.append(("这个窗口的设置…", self._open_prefs))
        out.append(("清理 board 里没用的东西", self._sweep_board_ui))
        out.append(("藏起标题栏" if self.cfg.get("title_bar", True) else "显示标题栏",
                    lambda: self._toggle_title()))
        out.append(("取消固定位置" if self.cfg.get("locked") else "固定位置（钉住）",
                    lambda: self._toggle_locked()))
        out.append(None)
        out.append(("删除这个桌面窗口", self._remove))
        return out

    def cell_menu(self, cell: WinCell, gpos):
        from deskbook import menu_qss

        menu = QMenu(self)
        menu.setStyleSheet(menu_qss(self.skin))
        for entry in self.cell_menu_actions(cell):
            if entry is None:
                menu.addSeparator()
            else:
                menu.addAction(entry[0], entry[1])
        menu.exec(gpos)

    def blank_menu(self, gpos):
        from deskbook import menu_qss

        menu = QMenu(self)
        menu.setStyleSheet(menu_qss(self.skin))
        for entry in self.blank_menu_actions():
            if entry is None:
                menu.addSeparator()
            else:
                menu.addAction(entry[0], entry[1])
        menu.exec(gpos)

    def contextMenuEvent(self, event):  # noqa: N802
        self.blank_menu(event.globalPos())
        event.accept()

    def _ask_rename(self, cell: WinCell):
        from PyQt6.QtWidgets import QInputDialog

        text, ok = QInputDialog.getText(self, "改个名字",
                                       "这个名字只在这个桌面窗口里用（留空 = 用原名）：",
                                       text=cell.label())
        if ok:
            self.rename_item(cell, text)

    def _pick(self, folder: bool):
        """「添加文件/文件夹」也是复制语义：夹子里放快捷方式，格子指着它，原件不动。"""
        if folder:
            path = QFileDialog.getExistingDirectory(self, "挑一个文件夹加到这块板上")
            self.add_paths(self.stage_paths([path], "copy") if path else [])
            return
        files, _ = QFileDialog.getOpenFileNames(self, "挑要加到这块板上的文件")
        self.add_paths(self.stage_paths(files, "copy"))

    def _toggle_title(self):
        self.cfg["title_bar"] = not bool(self.cfg.get("title_bar", True))
        self.refresh()
        self._save()

    def _toggle_locked(self):
        self.cfg["locked"] = not bool(self.cfg.get("locked", False))
        # 钉住只管「拖不动」，拖进来的通道必须一直是开的（以前钉住后拖不进图标）
        self.setAcceptDrops(True)
        self.update()
        self._save()

    def _sweep_board_ui(self):
        """右键「清理 board 里没用的东西」：清完弹一条提示，说清掉了几样。"""
        gone = self._sweep_board()
        try:
            import toast

            if gone:
                toast.info("桌面窗口", "board 里没人用的 %d 样已收进回收站，需要还能还原。" % len(gone), 4500)
            else:
                toast.info("桌面窗口", "board 里没有多余的东西。", 3000)
        except Exception:  # noqa: BLE001
            pass
        return gone

    def _remove(self):
        if self.on_remove is not None:
            self.on_remove(int(self.index))
            return
        self.hide()

    def _open_prefs(self):
        if self.on_open_prefs is not None:
            self.on_open_prefs(self, int(self.index))

    def _save(self):
        if self.on_save is not None:
            self.on_save(self.cfg)

    # ------------------------------------------------------------ 打开
    def open_path(self, path: str):
        path = str(path or "")
        if not path:
            return
        try:
            from desk_icons import is_shell_path

            # 「::{CLSID}」这种壳项（回收站/此电脑）os.startfile 有时不认，也不一定走默认动词
            # （用户改名过的回收站默认动词是 0open，走它才会进那个外壳项）。
            if is_shell_path(path):
                if self._shell_execute(path):
                    return
        except Exception:
            pass
        try:
            if os.path.isdir(path):
                os.startfile(path)  # noqa: S606
                return
            if os.path.isfile(path) and os.path.splitext(path)[1].lower() in (".exe", ".bat", ".cmd", ".com"):
                subprocess.Popen([path], cwd=os.path.dirname(path) or None,
                                 creationflags=0x08000000)
                return
            os.startfile(path)  # noqa: S606
        except Exception:
            try:
                subprocess.Popen(["explorer.exe", path])
            except Exception:
                pass

    def _shell_execute(self, name: str) -> bool:
        """壳项交给 ShellExecute，先试它注册的默认动词，再试 open。"""
        try:
            import ctypes

            from desk_icons import shell_verb_default

            verb = shell_verb_default(name, "open")
            for try_verb in (verb, "open"):
                rc = ctypes.WinDLL("shell32").ShellExecuteW(
                    None, str(try_verb), str(name), None, None, 1)
                if int(rc) > 32:
                    return True
        except Exception:
            pass
        return False

    def reveal(self, path: str):
        try:
            if os.path.isdir(path):
                subprocess.Popen(["explorer.exe", os.path.normpath(path)])
                return
            from desk_icons import shell_verbs

            target = path
            if os.path.splitext(path)[1].lower() in (".lnk", ".url"):
                from desk_dnd import lnk_targets

                for src, dst in lnk_targets(os.path.dirname(path)):
                    if os.path.normcase(src) == os.path.normcase(path) and dst:
                        target = dst
                        break
            subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(target)])
        except Exception:
            pass


# ---------------------------------------------------------------- 拖入时问复制还是移动
def ask_drop_mode(parent=None) -> str:
    """拖东西进来时弹一句：复制还是移动（跟面板那边同一套说法，只有两项）。

    返回 "copy" / "move" / "skip"。点菜单外面或按 Esc 就是不放（skip）。
    自检和自动化用 JIEYILI_BOARD_DROP=copy|move|skip 跳过弹窗。
    """
    mode = str(os.environ.get("JIEYILI_BOARD_DROP") or "").strip().lower()
    if mode in ("copy", "move", "skip"):
        return mode
    from PyQt6.QtGui import QCursor

    menu = QMenu()
    menu.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    copy_act = menu.addAction("复制")
    move_act = menu.addAction("移动")
    chosen = menu.exec(QCursor.pos())
    menu.deleteLater()
    if chosen is None:
        return "skip"
    return "move" if chosen is move_act else "copy"


def ask_move_confirm(parent=None, count: int = 1, anchor=None) -> bool:
    """「确定移动吗」——独立顶层置顶框（不能挂板子当父窗口，否则被板子盖住）。"""
    mode = str(os.environ.get("JIEYILI_BOARD_MOVE_OK") or "").strip()
    if mode in ("1", "yes", "true"):
        return True
    from PyQt6.QtWidgets import QMessageBox

    from desk_dnd import _center_over_panel

    box = QMessageBox()
    box.setWindowTitle("移动到桌面窗口")
    box.setIcon(QMessageBox.Icon.Question)
    box.setText(
        "「移动」会把这 %d 样东西从原来的位置搬进程序目录的 board 文件夹，\n"
        "原位置就没有了。确定移动吗？\n\n"
        "（只想在原位置留个入口就选「否」，改走复制：原件不动）" % max(1, int(count)))
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    box.setDefaultButton(QMessageBox.StandardButton.No)
    # 顺序不能反：先模态再设 flags，否则 WindowStaysOnTopHint 会被抹掉
    box.setWindowModality(Qt.WindowModality.ApplicationModal)
    box.setWindowFlags(
        Qt.WindowType.Dialog
        | Qt.WindowType.WindowTitleHint
        | Qt.WindowType.WindowCloseButtonHint
        | Qt.WindowType.WindowStaysOnTopHint
    )
    _center_over_panel(box, parent, anchor)
    try:
        box.show()
        from desk_dnd import _reapply_pos

        _reapply_pos(box)
        box.raise_()
        box.activateWindow()
        return box.exec() == QMessageBox.StandardButton.Yes
    finally:
        box.deleteLater()
