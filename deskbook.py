"""捷易理 —— 面板窗口本体（1:1 复刻 MiStripPanel 的 DeskBook）。

像素公式、交互、配色全部沿用旧版；只在三处按独立软件的需要补：
1. 窗口位置记忆（win_pos + 越界纠正）；
2. 空白处（标题栏/卡片边距/底排空白）拖动移动窗口；
3. 「移动」快捷方式前多问一次（破坏性动作）。

其余一律照旧，别在这里"重构得更漂亮"。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

from PyQt6.QtCore import (
    QEvent,
    QMimeData,
    QPoint,
    QRect,
    QRectF,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
)
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QDrag,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
    QTextCursor,
    QTextOption,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QRubberBand,
    QSlider,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

import desk_dnd
import desk_icons
from desk_config import save_config, shortcut_dir
from ui_bits import add_step_pair

DESK_VIEWS = {
    "large": (116, 108, 56),
    "medium": (94, 92, 42),
    "small": (78, 80, 32),
}

DESK_SKINS = {
    "dark": {
        "stops": [(36, 40, 48), (26, 30, 37), (20, 23, 29)],
        "border": (255, 255, 255),
        "border_alpha": 26,
        "radius": 18,
        "title": "#E9EDF3",
        "hint": "#A6B2C2",
        "text": "#DCE2EC",
        "hover": (255, 255, 255, 26),
        "sel": (255, 255, 255, 38),
        "sel_border": (110, 170, 250, 215),
        "dock_bg": (255, 255, 255, 14),
        "dot": (255, 255, 255, 70),
        "dot_on": "#FFFFFF",
        "menu_bg": "#232730",
        "menu_fg": "#E6E9EF",
        "menu_border": "#3A4049",
        "menu_accent": "#3B82F6",
        "edit_bg": "#2B313B",
        "shadow": (0, 0, 0, 155),
    },
    "light": {
        "stops": [(255, 255, 255), (248, 250, 253), (240, 244, 250)],
        "border": (16, 24, 40),
        "border_alpha": 28,
        "radius": 18,
        "title": "#1D2733",
        "hint": "#39424F",
        "text": "#28323D",
        "hover": (16, 24, 40, 16),
        "sel": (16, 24, 40, 24),
        "sel_border": (59, 130, 246, 220),
        "dock_bg": (16, 24, 40, 12),
        "dot": (16, 24, 40, 60),
        "dot_on": "#111827",
        "menu_bg": "#FFFFFF",
        "menu_fg": "#1D2733",
        "menu_border": "#D8DFE9",
        "menu_accent": "#2F6FEB",
        "edit_bg": "#FFFFFF",
        "shadow": (15, 23, 42, 80),
    },
}

def menu_qss(skin_key: str = "dark") -> str:
    """QMenu 的样式（托盘菜单、面板右键菜单共用）。

    放在模块级，好让 main.py 只在托盘菜单第一次弹出时才来取 —— 面板模块
    不用跟着程序启动就加载。
    """
    key = str(skin_key or "dark").lower()
    pal = DESK_SKINS.get(key, DESK_SKINS["dark"])
    return f"""
    QMenu {{
        background: {pal["menu_bg"]}; color: {pal["menu_fg"]};
        border: 1px solid {pal["menu_border"]}; border-radius: 10px;
        padding: 6px; font-size: 12px;
    }}
    QMenu::item {{ padding: 7px 22px; border-radius: 7px; }}
    QMenu::item:selected {{ background: {pal["menu_accent"]}; color: #ffffff; }}
    QMenu::separator {{ height: 1px; background: {pal["menu_border"]}; margin: 4px 8px; }}
    """


DESKTOP_VIRTUALS = (
    ("{20D04FE0-3AEA-1069-A2D8-08002B30309D}", "此电脑"),
    ("{645FF040-5081-101B-9F08-00AA002F954E}", "回收站"),
    ("{F02C1A0D-BE21-4350-88B0-7367FC96EF3C}", "网络"),
    ("{26EE0668-A00A-44D7-9371-BEB064C98683}", "控制面板"),
)


class DeskDots(QWidget):
    """页码小圆点：页数多了就是一条小药丸，点一下直接跳那一页。"""

    def __init__(self, book):
        super().__init__(book)
        self.book = book
        self.setFixedHeight(14)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self._count = 1
        self._index = 0

    def set_pages(self, count, index):
        count = max(1, int(count))
        if (count, index) == (self._count, self._index):
            return
        self._count = count
        self._index = max(0, min(int(index), count - 1))
        self.update()

    def _dots_geometry(self):
        gap = 16
        total = self._count * gap
        left = (self.width() - total) // 2
        return left, gap

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pal = self.book.skin()
        left, gap = self._dots_geometry()
        cy = self.height() / 2.0
        for i in range(self._count):
            cx = left + gap * i + gap / 2.0
            if i == self._index:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(pal["dot_on"]))
                painter.drawRoundedRect(QRectF(cx - 7, cy - 3, 14, 6), 3, 3)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                c = pal["dot"]
                painter.setBrush(QColor(c[0], c[1], c[2], c[3] if len(c) > 3 else 255))
                painter.drawEllipse(QRectF(cx - 3, cy - 3, 6, 6))

    def mousePressEvent(self, event):
        left, gap = self._dots_geometry()
        index = int((event.position().x() - left) // gap)
        index = max(0, min(index, self._count - 1))
        if index != self._index:
            self.book.go_page(index)
        event.accept()


class DeskTab(QPushButton):
    """分页 tab：单击切页，双击就地改名，按住左右拖能换顺序。"""

    def __init__(self, text, index, book):
        super().__init__(text, book.tab_bar)
        self.index = int(index)
        self.book = book
        self.setObjectName("desktab")
        self.setCheckable(True)
        self.setFixedHeight(26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("单击切到这一页，双击改这一页的名字，按住左右拖可以换顺序")
        self.clicked.connect(self._on_click)
        self._press_global = None
        self._dragging = False

    def _on_click(self):
        self.book.go_page(self.index)
        # 点自己这一页时别把高亮取消掉
        self.setChecked(True)

    def mouseDoubleClickEvent(self, event):
        self.book._begin_title_edit(self.index)
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_global is None or not (event.buttons() & Qt.MouseButton.LeftButton):
            super().mouseMoveEvent(event)
            return
        now = event.globalPosition().toPoint()
        if not self._dragging:
            if (now - self._press_global).manhattanLength() < 6:
                return
            self._dragging = True
            self.setDown(False)          # 一进拖动就别再摆"被按住"的样子
            self.book._tab_drag_begin(self)
        self.book._tab_drag_move(self, now)
        event.accept()

    def mouseReleaseEvent(self, event):
        was_dragging = self._dragging
        self._dragging = False
        self._press_global = None
        if was_dragging:
            self.setDown(False)
            # 拖完这一下不算"点击"，否则又会切回原来那页
            self.book._tab_drag_end(self, event.globalPosition().toPoint())
            self.setChecked(self.index == self.book._page)
            event.accept()
            return
        super().mouseReleaseEvent(event)


NAME_MAX_LINES = 3          # 名字最多几行（手动换行 + 自动折行都算）
NAME_MAX_LINE_CHARS = 12    # 单行最多几个字，防止一行塞几十个字把格子撑爆


def normalize_label(text):
    """把用户输入的名字规整成「多行文本」：按回车拆行、去空行、每行限量，行间用 \\n 落盘。"""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.strip() for ln in raw.split("\n")]
    lines = [ln for ln in lines if ln][:NAME_MAX_LINES]
    return "\n".join(ln[:NAME_MAX_LINE_CHARS] for ln in lines)


class DeskCell(QWidget):
    """面板上的一格：图标 + 名字。单击就开（按住拖动是排序），右键出菜单。"""

    def __init__(self, book, path, name, icon, kind="grid"):
        super().__init__(book.dock_area if kind == "dock" else book.page_area)
        self.book = book
        self.kind = str(kind)
        self.path = str(path)
        self.name = str(name or "")
        self._icon = icon
        self._hover = False
        self._selected = False
        self._press = None
        self._dragging = False
        self._no_launch = False   # Ctrl+单击只是加选，不开程序
        self.offset = [0, 0]
        width, height, side = book.cell_metrics(self.kind)
        self._w, self._h, self._side = int(width), int(height), int(side)
        self._glyph_ready = False
        self._glyph_pix = None
        self.setFixedSize(self._w, self._h)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(self._tip())
        self.setMouseTracking(True)

    def _tip(self):
        """hover 提示：壳项别把「::{CLSID}」露给人看，换成名字 + 能干什么。"""
        if not desk_icons.is_shell_path(self.path):
            return self.path
        title = self.name or ""
        if not title or title == self.path:
            title = desk_icons.shell_display_name(self.path) or self.path
        try:
            labels = [label for _, label in desk_icons.shell_verbs(self.path)]
        except Exception:  # noqa: BLE001
            labels = []
        if len(labels) > 4:
            labels = labels[:4] + ["…"]
        line = "单击打开"
        if labels:
            line += " · 右键：" + " / ".join(labels)
        return "%s\n%s" % (title, line)

    def set_selected(self, value):
        value = bool(value)
        if value != self._selected:
            self._selected = value
            self.update()

    def rename_to(self, name):
        self.name = str(name or "")
        self.setToolTip(self._tip())
        self.update()

    def reset_press(self):
        """这次按下作废（比如已经被拖到面板外面、交给资源管理器了），抬手时别再开程序。"""
        self._press = None
        self._dragging = False
        self._no_launch = False

    def _dock_pixmap(self):
        """底排图标专用：裁掉图标文件自带的透明边再铺满格子。

        系统图标本身四周有一圈透明留白（notepad 这种在 64px 里只占 47px），
        直接画会让「底」看起来离图标 8px；裁掉后底离图标就只有 3px，
        而且底排所有图标看起来一样大。
        """
        if self._glyph_ready:
            return self._glyph_pix
        self._glyph_ready = True
        self._glyph_pix = None
        try:
            icon = self._icon
            if icon is None or icon.isNull():
                return None
            side = max(20, int(self._side))
            big = max(48, int(side * 1.5))
            raw = icon.pixmap(big, big)
            img = raw.toImage()
            w, h = img.width(), img.height()
            if w <= 0 or h <= 0:
                self._glyph_pix = raw
                return self._glyph_pix
            # 先在 64px 的小图上找不透明范围，再折算回原图，省时间
            probe = img.scaled(
                64,
                64,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            pw, ph = probe.width(), probe.height()
            minx, miny, maxx, maxy = pw, ph, -1, -1
            for y in range(ph):
                for x in range(pw):
                    if probe.pixelColor(x, y).alpha() > 12:
                        if x < minx:
                            minx = x
                        if y < miny:
                            miny = y
                        if x > maxx:
                            maxx = x
                        if y > maxy:
                            maxy = y
            if maxx < 0:
                self._glyph_pix = raw
                return self._glyph_pix
            sx, sy = w / float(max(1, pw)), h / float(max(1, ph))
            left = int(minx * sx)
            top = int(miny * sy)
            right = max(left + 1, min(w, int((maxx + 1) * sx)))
            bottom = max(top + 1, min(h, int((maxy + 1) * sy)))
            crop = img.copy(left, top, right - left, bottom - top)
            try:
                dpr = float(self.book.devicePixelRatioF()) or 1.0
            except Exception:
                dpr = 1.0
            target = max(16, int(round(side * dpr)))
            scaled = crop.scaled(
                target,
                target,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self._glyph_pix = QPixmap.fromImage(scaled)
            # 按屏幕缩放比出图，画的时候按逻辑尺寸摆，别让 150% 缩放把它缩小一半
            self._glyph_pix.setDevicePixelRatio(dpr)
            if os.environ.get("JIEYILI_DEBUG"):
                print(
                    "底排图标 %s side=%d raw=%dx%d bbox=%s crop=%dx%d final=%dx%d"
                    % (
                        os.path.basename(self.path),
                        side,
                        img.width(),
                        img.height(),
                        (minx, miny, maxx, maxy),
                        crop.width(),
                        crop.height(),
                        scaled.width(),
                        scaled.height(),
                    ),
                    flush=True,
                )
        except Exception:
            self._glyph_pix = None
        return self._glyph_pix

    def paintEvent(self, event):
        # 一格画崩了不该连带整个面板
        try:
            self._paint()
        except Exception:
            pass

    def _paint(self):
        pal = self.book.skin()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        dx, dy = self.offset
        inset = 3 if self.kind == "grid" else 1
        box = QRectF(self.rect()).adjusted(inset + dx, inset + dy, -inset + dx, -inset + dy)
        if self._selected:
            painter.setPen(QPen(QColor(*pal["sel_border"]), 1.4))
            painter.setBrush(QColor(*pal["sel"]))
            painter.drawRoundedRect(box, 12, 12)
        elif self._hover:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(*pal["hover"]))
            painter.drawRoundedRect(box, 12, 12)

        side = self._side
        x = (self.width() - side) // 2 + dx
        y = (12 if self.kind == "grid" else (self.height() - side) // 2) + dy
        if self.kind != "grid":
            pix = self._dock_pixmap()
            if pix is not None and not pix.isNull():
                ratio = float(pix.devicePixelRatio()) or 1.0
                pw, ph = int(pix.width() / ratio), int(pix.height() / ratio)
                painter.drawPixmap(x + (side - pw) // 2, y + (side - ph) // 2, pix)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(140, 150, 165, 190))
                painter.drawRoundedRect(x, y, side, side, 12, 12)
            return
        if self._icon is not None and not self._icon.isNull():
            painter.drawPixmap(x, y, self._icon.pixmap(side, side))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(140, 150, 165, 190))
            painter.drawRoundedRect(x, y, side, side, 12, 12)

        if self.kind != "grid":
            return

        painter.setPen(QColor(pal["text"]))
        font = painter.font()
        font.setBold(False)
        px0 = 11 if self._w >= 88 else 10
        area = QRectF(
            3 + dx,
            y + side + 4,
            self.width() - 6,
            max(10.0, self.height() - (y + side + 4) - 3 + dy),
        )
        lines, px = self._fit_label(area.width(), area.height(), px0)
        if not lines:
            return
        font.setPixelSize(int(px))
        painter.setFont(font)
        fm = QFontMetrics(font)
        line_h = float(fm.height())
        top = area.top() + max(0.0, (area.height() - line_h * len(lines)) / 2.0)
        for i, ln in enumerate(lines):
            painter.drawText(
                QRectF(area.left(), top + i * line_h, area.width(), line_h),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                ln,
            )

    def _manual_lines(self):
        """名字里用户手打的换行先拆出来；没写名字就按空串处理。"""
        raw = str(self.name or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = [ln.strip() for ln in raw.split("\n")]
        lines = [ln for ln in lines if ln]
        return lines or ([""] if not raw.strip() else [raw.strip()])

    @staticmethod
    def _wrap_lines(chunks, width, fm):
        """按像素宽度逐字折行（中文没有空格，按字符断最稳）。"""
        out = []
        for chunk in chunks:
            cur = ""
            for ch in chunk:
                if not cur or fm.horizontalAdvance(cur + ch) <= width:
                    cur += ch
                else:
                    out.append(cur)
                    cur = ch
            if cur:
                out.append(cur)
        return out

    def _fit_label(self, width, height, px0):
        """把名字排成多行居中：先按手动换行，再按宽度折行；装不下就压字号，绝不加省略号。

        实在塞不进那么多行时，宁可少显示一整行，也不把字截一半或写成「…」。
        """
        width = max(8.0, float(width))
        height = max(8.0, float(height))
        chunks = self._manual_lines()
        best = ([], int(px0))
        for px in (int(px0), int(px0) - 1, int(px0) - 2, 9, 8):
            if px < 8:
                break
            font = QFont(self.font())
            font.setPixelSize(int(px))
            font.setBold(False)
            fm = QFontMetrics(font)
            lines = self._wrap_lines(chunks, width, fm)
            if not lines:
                return [], int(px)
            max_lines = max(1, int(height // max(1, fm.height())))
            lines = lines[:max_lines]
            best = (lines, int(px))
            if len(lines) * fm.height() <= height + 0.5 and all(
                fm.horizontalAdvance(ln) <= width + 0.5 for ln in lines
            ):
                return lines, int(px)
        return best

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            additive = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self._no_launch = additive
            self.book.select(self, additive)
            self._press = event.globalPosition().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is not None:
            pos = event.globalPosition().toPoint()
            if not self._dragging and (pos - self._press).manhattanLength() > 7:
                self._dragging = True
                self.book.drag_start(self, pos)
            if self._dragging:
                self.book.drag_move(pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._press is not None:
            self._press = None
            launch = not self._dragging and not self._no_launch
            self._no_launch = False
            if self._dragging:
                self._dragging = False
                self.book.drag_drop(event.globalPosition().toPoint())
            elif launch:
                # 单击即开：抬手那一刻没拖动、也没按 Ctrl，就当是打开了
                self.book.clear_selection()   # 开完就收起来，别把选中框留给下次
                self.book.launch(self)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        # 单击已经开过一次了，双击的第二下别再开一遍（万一第一下没开成，这里补一次也不算错）
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        self.book.select(self)
        self.book.cell_menu(self, event.globalPos())
        event.accept()


def frost_pixmap(pix: QPixmap, strength: int = 9) -> QPixmap:
    """把桌面底图糊成毛玻璃：缩小 → 平滑放大，来回两趟近似高斯。"""
    img = pix.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    w, h = max(1, img.width()), max(1, img.height())
    step = max(2, int(strength))
    small = img.scaled(
        max(1, w // step), max(1, h // step),
        Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation,
    )
    small = small.scaled(
        max(1, w // (step * 2)), max(1, h // (step * 2)),
        Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation,
    )
    big = small.scaled(
        w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
    return QPixmap.fromImage(big)


class DeskCard(QFrame):
    """面板那块面板底：圆角自己画（抗锯齿，边缘不再是台阶），底子是毛玻璃。

    「玻璃」= 打开面板前先抓一张卡片背后那块屏幕、糊掉，再按皮肤颜色罩一层半透明色。
    抓不到（纯色壁纸/远程桌面/截屏失败）就自动退回原来那层纯渐变，不影响使用。
    """

    def __init__(self, book):
        super().__init__()
        self.book = book
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._glass = None

    def set_glass(self, pix):
        self._glass = pix
        self.update()

    def paintEvent(self, event):
        pal = self.book.skin()
        radius = float(pal.get("radius", 18))
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        p.save()
        p.setClipPath(path)

        alpha = self.book._opacity()
        c1, c2, c3 = pal["stops"]
        dark = self.book._skin_key() == "dark"
        # 有玻璃底图时，皮肤色只罩一部分，剩下的让下面的糊景透上来。
        # 亮色要罩得更厚：不然深色壁纸透上来，整块面板变成中灰，提示字（也是中灰）就糊住了
        tint_ratio = 0.62 if dark else 0.68
        tint = int(round(255 * alpha * (tint_ratio if self._glass is not None else 1.0)))

        if self._glass is not None and not self._glass.isNull():
            # 糊图也要跟着透明度淡：不然滑块拉到 21% 时面板不再是「透」，而是糊了一层
            # 全不透明的截图，底下壁纸被糊成一片灰紫，提示字压上去就糊没了
            p.setOpacity(max(0.0, min(1.0, alpha)))
            p.drawPixmap(self.rect(), self._glass)
            p.setOpacity(1.0)
            # 一层"霜"：暗色压薄薄一层白雾，亮色压厚一点，把面板提亮、糊景退后
            # 跟着透明度一起淡，不然拉到 0 还剩一块白雾，看着像没关掉
            frost = int(round((20 if dark else 168) * alpha))
            if frost > 0:
                p.fillRect(self.rect(), QColor(255, 255, 255, frost))

        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, QColor(c1[0], c1[1], c1[2], tint))
        grad.setColorAt(0.55, QColor(c2[0], c2[1], c2[2], tint))
        grad.setColorAt(1.0, QColor(c3[0], c3[1], c3[2], tint))
        p.fillRect(self.rect(), QBrush(grad))

        # 玻璃高光：上沿一道很淡的亮线，中间起渐隐，边缘因此看着更"提"
        gloss_a = int(round(26 * alpha))
        gloss = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        gloss.setColorAt(0.0, QColor(255, 255, 255, gloss_a))
        gloss.setColorAt(0.30, QColor(255, 255, 255, 0))
        gloss.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(self.rect(), QBrush(gloss))
        p.restore()

        # 1px 边框：单独描一圈，圆角是抗锯齿的，不会在键盘/浅色壁纸上出现锯齿
        b = pal["border"]
        border_alpha = int(round(min(pal["border_alpha"] + 12, 255) * alpha))
        if border_alpha <= 0:
            p.end()
            return
        pen = QPen(QColor(b[0], b[1], b[2], border_alpha), 1.0)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.end()


class HintLabel(QLabel):
    """带一圈淡描边的提示字。

    面板透明度能一路拉到 0，提示字会直接压在壁纸上，光靠字色总有一种壁纸看不清它，
    所以在字周围描一圈相反色的边（亮色皮肤描白、暗色皮肤描黑），底色是什么都读得出来。
    """

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        # 默认不描边：以前这里默认白色，而 _apply_style() 只在换皮肤/改透明度时才跑，
        # 于是暗色皮肤第一次打开时是「浅灰字 + 白描边」＝一片糊，切一下亮色再切回来才对。
        # 现在默认全透明，真正的描边色由 DeskBook._apply_style() 在启动时同步。
        self._halo = QColor(0, 0, 0, 0)

    def set_halo(self, color):
        self._halo = QColor(color)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        halo = QColor(self._halo)
        if halo.alpha() > 0 and self.text():
            painter.setPen(halo)
            rect = self.rect()
            align = self.alignment()
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                painter.drawText(rect.adjusted(dx, dy, dx, dy), align, self.text())
        painter.end()
        super().paintEvent(event)


class DeskGrip(QWidget):
    """老版右上角那枚抓手。现在改行列改成「抓住左上 / 右上两条边」，这个控件不再摆进窗口，
    留着只是为了让老配置/老截图里的引用不至于报错。"""

    def __init__(self, book):
        super().__init__(book)
        self.book = book
        self.setFixedSize(18, 18)
        self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.setToolTip("往右拖多几列 / 往左拖少几列；往上拖多几行 / 往下拖少几行")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        hover = self.underMouse()
        color = QColor(self.book.skin().get("text", "#ffffff"))
        color.setAlpha(200 if hover else 110)
        pen = QPen(color, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        w, h = self.width() - 5, self.height() - 5
        # 三道斜杠，越靠角越长：一眼能看出是「拉大小」的角标
        for k, shrink in enumerate((8, 4, 0)):
            p.drawLine(w - shrink, h, w, h - shrink)
        p.end()

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.book._resize_begin(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.book._resize is not None:
            self.book._resize_move(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.book._resize is not None:
            self.book._resize_end()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class DeskGridPreview(QWidget):
    """拖动右上角时浮出来的「虚拟行列框」：虚线框 + 里面按格子画的分隔线 + 行列数。"""

    def __init__(self):
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._cols = 7
        self._rows = 3
        self._step = (100, 110)
        self._pad = (0, 0, 0, 0)
        self._accent = QColor("#5b9dff")

    def setup(self, cols, rows, step, pad, accent):
        self._cols, self._rows = int(cols), int(rows)
        self._step = (int(step[0]), int(step[1]))
        self._pad = pad
        self._accent = QColor(accent)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        accent = QColor(self._accent)
        fill = QColor(accent)
        fill.setAlpha(26)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 11, 11)
        # 外框：虚线
        line = QPen(accent, 2)
        line.setStyle(Qt.PenStyle.DashLine)
        line.setDashPattern([5, 4])
        p.setPen(line)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 10, 10)
        # 里面按真实格子画分隔线：一眼看出会摆成几列几行
        grid = QPen(QColor(accent.red(), accent.green(), accent.blue(), 90), 1)
        grid.setStyle(Qt.PenStyle.DashLine)
        grid.setDashPattern([3, 5])
        p.setPen(grid)
        sx, sy = self._step
        left, top, right, bottom = self._pad
        for col in range(1, self._cols):
            x = left + col * sx
            if left + 2 < x < right - 2:
                p.drawLine(x, top + 4, x, h - bottom - 4)
        for row in range(1, self._rows):
            y = top + row * sy
            if top + 2 < y < h - bottom - 2:
                p.drawLine(left + 4, y, w - right - 4, y)
        # 行列数：压在框顶边上，像标题一样，别挡住里面的图标
        text = "%d 列 × %d 行" % (self._cols, self._rows)
        font = p.font()
        font.setPointSizeF(max(9.0, font.pointSizeF()))
        font.setBold(True)
        p.setFont(font)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text) + 22
        th = fm.height() + 10
        chip = QRectF((w - tw) / 2, 8, tw, th)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(26, 30, 38, 235))
        p.drawRoundedRect(chip, th / 2, th / 2)
        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue()), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(chip, th / 2, th / 2)
        p.setPen(QColor("#ffffff"))
        p.drawText(chip, Qt.AlignmentFlag.AlignCenter, text)
        p.end()


class DeskBook(QWidget):
    """手机横屏那种桌面：上面翻页放图标，下面一排固定快捷方式，右上角调外观。"""

    SHELL_CIDA = desk_dnd.SHELL_CIDA
    SIGDN_NORMALDISPLAY = desk_icons.SIGDN_NORMALDISPLAY
    SIGDN_DESKTOPABSOLUTEPARSING = desk_icons.SIGDN_DESKTOPABSOLUTEPARSING
    SIGDN_FILESYSPATH = desk_icons.SIGDN_FILESYSPATH
    SHELL_DESK_ICONS = desk_icons.SHELL_DESK_ICONS

    def __init__(self, cfg, parent=None, panel_index=0, save_hook=None, shortcut_home="",
                 root_cfg=None):
        super().__init__(parent)
        self.cfg = cfg
        # 这是第几块面板：0 = 主面板（配置在 deskbook.dat、快捷方式在 shortcuts）；
        # 1 起 = 任务栏副按钮各自那块面板（配置在 panels\panelN.dat、
        # 快捷方式在 shortcuts\副本N），落盘和拖入都按这两样走。
        self.panel_index = int(panel_index or 0)
        self._save_hook = save_hook
        self.shortcut_home = str(shortcut_home or "")
        # 主配置：副本面板清 shortcuts 时要问一句「主面板还引用着它吗」
        self._root_cfg = root_cfg if isinstance(root_cfg, dict) else cfg
        self._page = 0
        self._items = []
        self._page_map = {}            # 小写路径 → 第几页（0 起），页是「记住的」不是「算出来的」
        self._tab_marker = None        # 拖标签页时那条竖线
        self._tab_drag_to = None
        self._dock = []
        self._cells = []
        self._dock_cells = []
        self._selected = None
        self._sel = []
        self._band = None
        self._band_active = False
        self._band_origin = QPoint(0, 0)
        self._title_editing = False
        self._title_idx = None
        self._tabs = []
        self._flash_lbl = None
        # 右上角拖动改行列：拖动中只画「虚拟行列框」，松手才真改
        self._resize = None
        self._resize_target = None
        self._grid_preview = None
        self._drag_in = False
        self._pending_drop = None      # 拖进来还没问「复制/移动」的东西
        self._dialog_open = False
        self._icons = {}
        # 壳项图标的「状态签名」（DefaultIcon 指向的文件），变了就原地换图
        self._shell_sigs = {}
        self._menu_open = False
        # 主程序挂上来的「程序配置」入口（外观面板里那个按钮点了调它）
        self.on_open_prefs = None
        self._prefs_from_panel = False
        self._cols = 7
        self._rows = 3
        self._vw, self._vh, self._side = 86, 88, 42
        self._dvw, self._dvh, self._dside, self._dgx = 86, 88, 49, 6
        self._gx, self._gy = 6, 6
        self._drag_cell = None
        self._ghost = None
        self._marker = None
        self._drop = None
        self._win_drag = None
        # 鼠标停在左上 / 右上边上时要变成斜向双箭头：用它自己的 override 光标，
        # 否则会被卡片、按钮各自的光标顶掉，看着像没反应
        self._edge_cursor_on = False
        self.setMouseTracking(True)
        self._pos_timer = QTimer(self)
        self._pos_timer.setSingleShot(True)
        self._pos_timer.setInterval(400)
        self._pos_timer.timeout.connect(self._flush_pos)
        # 兜底：鼠标压在图标、底排这些子控件上时，窗口收不到 MouseMove，
        # 光靠事件就会漏掉「已经离开边上了」，所以开着面板时定时看一眼光标在哪
        self._edge_timer = QTimer(self)
        self._edge_timer.setInterval(80)
        self._edge_timer.timeout.connect(self._poll_edge_cursor)
        # 点面板外面就收起来：面板是 Tool 窗口、点别处本来不会失焦收起，
        # 所以自己轮一下左键（GetAsyncKeyState）+ 光标位置判断。60ms 一次，代价可以忽略。
        self._outside_timer = QTimer(self)
        self._outside_timer.setInterval(60)
        self._outside_timer.timeout.connect(self._poll_outside_press)
        self._mouse_down = False
        self._press_ok = True     # 这一次按下是不是从面板里开始的
        self._press_pos = None    # 按下的位置：挪远了就算拖动，松开也不收起
        self._press_dragged = False
        self._press_close_ok = False
        self._out_closed_at = 0.0
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("捷易理")
        self._build()
        self.reload()
        self._restore_position()
        # 回收站这类壳项可能被桌面菜单/资源管理器清空，面板自己不知道；
        # 每 3 秒对一次图标签名，变了就原地换图（不整盘重载，不动选中/页）。
        self._icon_timer = QTimer(self)
        self._icon_timer.setInterval(3000)
        self._icon_timer.timeout.connect(self._watch_shell_icons)
        self._icon_timer.start()

    # ---------- 外观参数
    def paintEvent(self, event):
        # 整窗铺一层几乎看不见的底色：不留 alpha=0 的"洞"，
        # 否则鼠标落在窗口边距这种全透明像素上会穿透到桌面，拖放就掉回资源管理器了
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 2))
        painter.end()

    def _data(self):
        data = self.cfg
        if not isinstance(data.get("items"), list) and data.get("items") is not None:
            data["items"] = None
        if not isinstance(data.get("dock"), list):
            data["dock"] = []
        if not isinstance(data.get("names"), dict):
            data["names"] = {}
        if not isinstance(data.get("offsets"), dict):
            data["offsets"] = {}
        if not isinstance(data.get("hidden"), list):
            data["hidden"] = []
        if not isinstance(data.get("item_pages"), dict):
            data["item_pages"] = {}
        if not isinstance(data.get("icons"), dict):
            data["icons"] = {}
        return data

    def _save(self):
        # 页号是运行期的字典，落盘前同步回配置里
        if isinstance(getattr(self, "_page_map", None), dict):
            self.cfg["item_pages"] = dict(self._page_map)
        # 已经不在面板上的条目，它自己换的那张图标也一起丢掉，别越攒越多
        icons = self.cfg.get("icons")
        if isinstance(icons, dict) and icons:
            alive = set(str(p) for p in (self.cfg.get("items") or []))
            alive |= set(str(p) for p in (self.cfg.get("dock") or []))
            self.cfg["icons"] = {k: v for k, v in icons.items() if str(k) in alive}
        hook = getattr(self, "_save_hook", None)
        if callable(hook):
            hook()                     # 副本面板落到自己那个 panelN.dat 里
            return
        save_config(self.cfg)

    def _shortcut_home(self):
        """这块面板自己的快捷方式目录（副本是 shortcuts\\副本N）。"""
        home = str(getattr(self, "shortcut_home", "") or "").strip()
        return home or shortcut_dir()

    def _skin_key(self):
        key = str(self._data().get("skin") or "dark").lower()
        return key if key in DESK_SKINS else "dark"

    def skin(self):
        return DESK_SKINS[self._skin_key()]

    def _opacity(self):
        try:
            value = float(self._data().get("opacity", 0.94))
        except Exception:
            value = 0.94
        return max(0.0, min(1.0, value))

    def _view_key(self):
        key = str(self._data().get("view") or "medium").lower()
        return key if key in DESK_VIEWS else "medium"

    def _icon_size(self):
        """图标边长；没单独设过就跟着「查看方式」的大/中/小走。"""
        data = self._data()
        try:
            value = int(data.get("icon_size") or 0)
        except Exception:
            value = 0
        if value <= 0:
            value = DESK_VIEWS[self._view_key()][2]
        return max(20, min(80, value))

    def _gaps(self):
        data = self._data()
        try:
            gap_x = int(data.get("gap_x", 6))
        except Exception:
            gap_x = 6
        try:
            gap_y = int(data.get("gap_y", 6))
        except Exception:
            gap_y = 6
        return max(0, min(30, gap_x)), max(0, min(30, gap_y))

    def _auto_arrange(self):
        return bool(self._data().get("auto_arrange", True))

    def _align_grid(self):
        return bool(self._data().get("align_grid", True))

    def cell_metrics(self, kind="grid"):
        if kind == "dock":
            # 底排格子只带 3px 边：底排那块底就是「全部格子」的外接矩形，
            # 于是底永远比图标大 3px；图标缩小、间距缩小它也跟着缩
            side = self._dock_icon_size()
            return int(side + 6), int(side + 6), int(side)
        side = self._icon_size()
        width = max(side + 44, 68)
        height = side + 46
        return int(width), int(height), int(side)

    def _dock_icon_size(self):
        """底排可以单独一套图标大小；没设过就跟网格一样。"""
        data = self._data()
        try:
            value = int(data.get("dock_icon") or 0)
        except Exception:
            value = 0
        if value <= 0:
            return self._icon_size()
        return max(20, min(80, value))

    def _dock_gap(self):
        data = self._data()
        try:
            value = int(data.get("dock_gap", -1))
        except Exception:
            value = -1
        if value < 0:
            return self._gx
        return max(0, min(60, value))

    def _dock_metrics(self):
        width, height, side = self.cell_metrics("dock")
        # 底排这块底 = 图标 + 3px（格子自带的边）+ 5px（再往外让一点），
        # 也就是底边离图标 8px；高度同样留出来，不然底会被切掉
        return width, height + 10, side, self._dock_gap()

    def _dock_pad(self):
        """底相对图标群再往外让的像素（格子自带 3px，合计 8px）。"""
        return 5

    def _qss(self):
        pal = self.skin()
        alpha = int(round(255 * self._opacity()))
        c1, c2, c3 = pal["stops"]
        border_alpha = min(pal["border_alpha"], alpha)
        border = pal["border"]
        transparent = "transparent"
        sel = pal["sel_border"]
        sel_css = "rgba(%d, %d, %d, 215)" % (sel[0], sel[1], sel[2])
        return f"""
    #deskcard {{
        background: transparent; border: none;
    }}
    #deskdock {{
        background: transparent;
    }}
    #deskdockbg {{
        background: rgba({pal["dock_bg"][0]}, {pal["dock_bg"][1]}, {pal["dock_bg"][2]}, {pal["dock_bg"][3]});
        border-radius: {max(6, int(pal["radius"] * 0.55))}px;
    }}
    QPushButton#desktitlebtn {{
        background: {transparent}; border: none; color: {pal["title"]};
        font-size: 13px; font-weight: 700; padding: 0 10px;
    }}
    QPushButton#desktitlebtn:hover {{ background: rgba(127,127,127,0.16); border-radius: 8px; }}
    QPushButton#desktab {{
        background: transparent; border: none; color: {pal["hint"]};
        font-size: 12px; padding: 0 2px; border-radius: 8px;
    }}
    QPushButton#desktab:hover {{ background: rgba(127,127,127,0.16); color: {pal["title"]}; }}
    QPushButton#desktab:checked {{
        background: rgba(127,127,127,0.30); color: {pal["title"]}; font-weight: 700;
    }}
    QLineEdit#desktitleedit {{
        background: {pal["edit_bg"]};
        border: 1px solid {sel_css};
        border-radius: 8px; color: {pal["title"]}; font-size: 13px; font-weight: 700;
        padding: 0 6px;
        selection-background-color: {pal["menu_accent"]}; selection-color: #FFFFFF;
    }}
    QLabel#deskhint {{ color: {pal["hint"]}; font-size: 11px; }}
    QLabel#deskflash {{
        background: rgba(0, 0, 0, 0.62); color: #ffffff; border-radius: 9px;
        font-size: 11px; padding: 2px 8px;
    }}
    QPushButton#deskicon {{
        background: {transparent}; border: none; color: {pal["hint"]}; font-size: 14px;
    }}
    QPushButton#deskicon:hover {{ color: {pal["title"]}; background: rgba(127,127,127,0.18); border-radius: 8px; }}
    QPushButton#deskclose {{
        background: {transparent}; border: none; color: {pal["hint"]}; font-size: 12px;
    }}
    QPushButton#deskclose:hover {{ color: #ffffff; background: #E5484D; border-radius: 8px; }}
    {self._menu_qss()}
    """

    def _menu_qss(self):
        return menu_qss(self._skin_key())

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        card = DeskCard(self)
        card.setObjectName("deskcard")
        outer.addWidget(card)
        self._card = card
        shadow = QGraphicsDropShadowEffect(self)
        _r, _g, _b, _a = self.skin()["shadow"]
        shadow.setBlurRadius(34)
        shadow.setColor(QColor(_r, _g, _b, _a))
        shadow.setOffset(0, 6)
        card.setGraphicsEffect(shadow)
        self._shadow = shadow

        body = QVBoxLayout(card)
        body.setContentsMargins(14, 8, 14, 12)
        body.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(4)
        # 顶上一排分页 tab，靠左排；一个 tab 就是一页
        self.tab_bar = QWidget()
        self.tab_bar.setFixedHeight(26)
        self.tab_lay = QHBoxLayout(self.tab_bar)
        self.tab_lay.setContentsMargins(0, 0, 0, 0)
        self.tab_lay.setSpacing(4)
        head.addWidget(self.tab_bar, 1)
        self.tab_bar.installEventFilter(self)
        # 就地改：不弹对话框，省得被这块总在最上层的面板压住
        self.title_edit = QLineEdit(self.tab_bar)
        self.title_edit.setObjectName("desktitleedit")
        self.title_edit.setFixedHeight(24)
        self.title_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_edit.setMaxLength(10)
        self.title_edit.hide()
        self.title_edit.installEventFilter(self)
        self.title_edit.editingFinished.connect(lambda: self._end_title_edit(True))
        self.page_lbl = QLabel("")
        self.page_lbl.setObjectName("deskhint")
        self.page_lbl.setVisible(False)
        head.addWidget(self.page_lbl)
        # 右上角抓手没有了：改行列改成「左上角 / 右上角那两条边」，见 _corner_zone()
        self.gear_btn = QPushButton("⚙")
        self.gear_btn.setObjectName("deskicon")
        self.gear_btn.setFixedSize(24, 24)
        self.gear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gear_btn.setToolTip("外观：暗色 / 亮色 / 透明度")
        self.gear_btn.clicked.connect(self._open_settings)
        head.addWidget(self.gear_btn)
        close = QPushButton("✕")
        close.setObjectName("deskclose")
        close.setFixedSize(22, 22)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.hide)
        head.addWidget(close)
        body.addLayout(head)

        self.page_area = QWidget()
        self.page_area.setObjectName("deskpage")
        body.addWidget(self.page_area, 0, Qt.AlignmentFlag.AlignHCenter)
        self.page_hint = HintLabel(
            "这一页还是空的\n右键 →「从桌面挑几个…」把要的加进来", self.page_area
        )
        self.page_hint.setObjectName("deskhint")
        self.page_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.page_hint.hide()

        self.dots = DeskDots(self)
        body.addWidget(self.dots)

        self.dock_area = QWidget()
        self.dock_area.setObjectName("deskdock")
        body.addWidget(self.dock_area, 0, Qt.AlignmentFlag.AlignHCenter)
        # 底排那块圆角底是单独一层，尺寸跟着图标群走：图标小了它也跟着缩
        self.dock_bg = QWidget(self.dock_area)
        self.dock_bg.setObjectName("deskdockbg")
        self.dock_bg.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.dock_hint = HintLabel("把常用的拖到这一排，它就固定在这儿了", self.dock_area)
        self.dock_hint.setObjectName("deskhint")
        self.dock_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dock_hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        # 空白处按下就是框选；从资源管理器拖快捷方式进来也收
        self.page_area.installEventFilter(self)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # 启动就用整套样式（QSS + 提示字描边 + 重画），别只上 QSS：
        # 只上 QSS 会让提示字带着默认描边出生，暗色皮肤第一眼就是糊的
        self._apply_style()

        # 独立版新增：卡片边上 / 标题栏空白 / 底排空白按住就能挪窗口
        for widget in (card, self.tab_bar, self.dock_area):
            widget.installEventFilter(self)
            # 不开鼠标跟踪的话，这些控件只在「按着键拖」时才报 MouseMove，
            # 鼠标光是移过来不会触发，边上也就永远不会变成斜向双箭头
            widget.setMouseTracking(True)

    # ---------- 数据
    def _desktop_dirs(self):
        dirs = []
        try:
            desk = QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.DesktopLocation
            )
            if desk:
                dirs.append(desk)
        except Exception:
            pass
        if not dirs:
            dirs.append(os.path.join(os.path.expanduser("~"), "Desktop"))
        public = os.environ.get("PUBLIC")
        if public:
            dirs.append(os.path.join(public, "Desktop"))
        unique = []
        for path in dirs:
            if path and path not in unique:
                unique.append(path)
        return unique

    def _scan(self):
        """桌面（含公共桌面）里能启动的东西：快捷方式、网址、程序和文件夹。"""
        found = []
        seen = set()
        exts = (".lnk", ".url", ".exe", ".bat", ".cmd", ".msc", ".appref-ms")
        for folder in self._desktop_dirs():
            try:
                names = os.listdir(folder)
            except Exception:
                continue
            for name in names:
                low = name.lower()
                if low in ("desktop.ini", "thumbs.db") or low.endswith(".tmp"):
                    continue
                path = os.path.join(folder, name)
                try:
                    st = os.stat(path)
                except Exception:
                    continue
                if getattr(st, "st_file_attributes", 0) & 0x2:
                    continue
                if low.endswith(exts) or os.path.isdir(path):
                    key = path.lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    found.append(path)
        return found

    def _label_for(self, path):
        exts = (".lnk", ".url", ".exe", ".bat", ".cmd", ".msc", ".appref-ms")
        names = self._data().get("names") or {}
        label = str(names.get(path) or "").strip()
        if label:
            return label
        if desk_icons.is_shell_path(path):
            pidl = desk_icons.shell_parse(path)
            if pidl:
                try:
                    text = desk_icons.shell_name(pidl, self.SIGDN_NORMALDISPLAY)
                finally:
                    desk_icons.shell_free(pidl)
                if text:
                    return text
            return str(path)
        base = os.path.basename(str(path).rstrip("\\/"))
        stem, ext = os.path.splitext(base)
        return stem if ext.lower() in exts else base

    def _load_lists(self, force=False):
        """面板只放用户自己挑的东西：第一次升级时把现有桌面收进来一次，之后不再自动收。"""
        data = self._data()
        if data.get("items") is None or force:
            hidden = {str(x).lower() for x in (data.get("hidden") or [])}
            items = []
            seen = set()
            for path in self._scan() + [str(p) for p in (data.get("extra") or [])]:
                if not path or not os.path.exists(path):
                    continue
                key = path.lower()
                if key in hidden or key in seen:
                    continue
                seen.add(key)
                items.append(path)
            # 老版本记过顺序的，升级时照着排，别把用户摆好的位置打乱
            order = [str(p) for p in (data.get("order") or [])]
            if order:
                rank = {p: i for i, p in enumerate(order)}
                items.sort(key=lambda p: (rank.get(p, 10 ** 6), p.lower()))
            data["items"] = items
            self._save()
        items = [str(p) for p in (data.get("items") or []) if str(p)]
        dock = [str(p) for p in (data.get("dock") or []) if str(p)]
        seen = set()
        clean_items = []
        for path in items:
            key = path.lower()
            if key in seen:
                continue
            seen.add(key)
            clean_items.append(path)
        clean_dock = []
        for path in dock:
            key = path.lower()
            if key in seen:
                continue
            seen.add(key)
            clean_dock.append(path)
        data["items"] = clean_items
        data["dock"] = clean_dock
        return clean_items, clean_dock

    def reload(self):
        # 壳项（回收站这类）的图标会跟着状态变，缓存不能跨次复用，
        # 否则清空回收站后面板里还是那张满桶图。
        self._icons = {
            key: value
            for key, value in self._icons.items()
            if not desk_icons.is_shell_path(key)
        }
        items, dock = self._load_lists()

        # 文档 7.10：源文件没了就只是"这次不显示"，配置里的记录一律保留
        # （常见于临时拔了移动硬盘 / 快捷方式所在目录还没挂上），插回来就自己回来。
        def _here(path):
            return desk_icons.is_shell_path(path) or os.path.exists(path)

        items = [p for p in items if _here(p)]
        dock = [d for d in dock if _here(d)]
        self._items = [{"path": p, "name": self._label_for(p)} for p in items]
        self._dock = [{"path": p, "name": self._label_for(p)} for p in dock]

        data = self._data()
        try:
            cols = int(data.get("cols") or 7)
        except Exception:
            cols = 7
        try:
            rows = int(data.get("rows") or 3)
        except Exception:
            rows = 3
        self._vw, self._vh, self._side = self.cell_metrics()
        self._gx, self._gy = self._gaps()
        self._dvw, self._dvh, self._dside, self._dgx = self._dock_metrics()
        # 行列不设死上限，只夹「当前屏幕放得下」
        max_cols, max_rows = self._max_grid()
        cols = max(3, min(max_cols, cols))
        rows = max(1, min(max_rows, rows))
        self._cols, self._rows = cols, rows
        self._per = max(1, cols * rows)
        if self._load_page_map(data):
            self._regroup()
            self._save()
        pages = self._page_count()
        self._page = max(0, min(self._page, pages - 1))
        self._rebuild(pages)

    # ---------- 分页归属
    def _page_of(self, path):
        key = str(path or "").lower()
        try:
            return max(0, int(self._page_map.get(key, 0)))
        except Exception:
            return 0

    def _set_page_of(self, path, page):
        key = str(path or "").lower()
        if not key:
            return
        self._page_map[key] = max(0, int(page))

    def _items_on(self, index):
        """某一页上有哪些条目（按全局顺序）。"""
        index = int(index)
        return [it for it in self._items if self._page_of(it["path"]) == index]

    def _page_full(self, index):
        return len(self._items_on(index)) >= self._per

    def _load_page_map(self, data):
        """把配置里的页号读进来；老配置没记页号的按「装满一页再翻页」补齐，看着不变。"""
        raw = data.get("item_pages")
        if not isinstance(raw, dict):
            raw = {}
            data["item_pages"] = raw
        mapping = {}
        for key, value in raw.items():
            try:
                mapping[str(key).lower()] = max(0, int(value))
            except Exception:
                continue
        # 丢弃已经不在这台机器上的条目，免得配置越攒越大
        alive = {it["path"].lower() for it in self._items}
        self._page_map = {k: v for k, v in mapping.items() if k in alive}
        changed = len(self._page_map) != len(mapping)
        for index, item in enumerate(self._items):
            key = item["path"].lower()
            if key in self._page_map:
                continue
            # 老版本是「满了自动翻页」，按当时的算法还原，升级后位置一点不变
            self._page_map[key] = index // self._per
            changed = True
        if self._normalize_pages():
            changed = True
        return changed

    def _normalize_pages(self):
        """一页最多装 _per 个；超出来的往后挤到第一个还有空位的页。"""
        counts = {}
        changed = False
        for item in self._items:
            key = item["path"].lower()
            page = self._page_of(key)
            if counts.get(page, 0) >= self._per:
                nxt = page + 1
                while counts.get(nxt, 0) >= self._per:
                    nxt += 1
                page = nxt
                self._page_map[key] = page
                changed = True
            counts[page] = counts.get(page, 0) + 1
        return changed

    def _regroup(self):
        """按页把全局列表排整齐（第 1 页的在前，第 2 页的在后），页内顺序不动。"""
        buckets = {}
        for item in self._items:
            buckets.setdefault(self._page_of(item["path"]), []).append(item)
        out = []
        for page in sorted(buckets):
            out.extend(buckets[page])
        self._items = out

    def _merge_page(self, page, page_paths, items):
        """把某一页换成新顺序，别的页原样保留（结果按页排整齐）。"""
        buckets = {}
        for path in items:
            owner = self._page_of(path)
            if owner == int(page):
                continue
            buckets.setdefault(owner, []).append(path)
        buckets[int(page)] = list(page_paths)
        out = []
        for owner in sorted(buckets):
            out.extend(buckets[owner])
        return out

    def _page_count(self):
        """页数：按记下来的页号算，另外可以手动多加空页（右键标题栏「新建标签页」）。"""
        auto = 1
        for item in self._items:
            auto = max(auto, self._page_of(item["path"]) + 1)
        try:
            want = int(self._data().get("pages") or 0)
        except Exception:
            want = 0
        return max(auto, want, 1)

    def _custom_icon(self, path):
        """这一颗自己换过的图标文件（没换过就是空串）。"""
        icons = self._data().get("icons")
        if not isinstance(icons, dict):
            return ""
        value = str(icons.get(str(path)) or "").strip()
        return value if value and os.path.exists(value) else ""

    def _icon(self, path):
        if path in self._icons:
            return self._icons[path]
        icon = None
        custom = self._custom_icon(path)
        if custom:
            icon = desk_icons.load_icon_file(custom, 256)
        if icon is None or icon.isNull():
            icon = desk_icons.icon_for(path, self._no_arrow())
        self._icons[path] = icon
        return icon

    def _watch_shell_icons(self):
        """壳项图标变了就换掉手里那张，别等下次重载。"""
        for cell in list(self._cells) + list(self._dock_cells):
            try:
                path = cell.path
            except RuntimeError:
                continue
            if not desk_icons.is_shell_path(path):
                continue
            try:
                sig = desk_icons.shell_default_icon(path)
            except Exception:
                continue
            if self._shell_sigs.get(path) == sig:
                continue
            self._shell_sigs[path] = sig
            icon = desk_icons.icon_for(path, self._no_arrow())
            if icon is None or icon.isNull():
                continue
            self._icons[path] = icon
            try:
                cell._icon = icon
                cell._glyph_ready = False
                cell._glyph_pix = None
                cell.update()
            except RuntimeError:
                continue

    def _clear_cells(self):
        for cell in self._cells + self._dock_cells:
            try:
                cell.hide()
                cell.setParent(None)
                cell.deleteLater()
            except RuntimeError:
                pass
        self._cells = []
        self._dock_cells = []
        self._selected = None
        self._sel = []
        if self._band is not None:
            try:
                self._band.hide()
            except RuntimeError:
                pass
        self._band_active = False

    def _rebuild(self, pages=None):
        if self._title_editing:
            self._end_title_edit(False)
        if pages is None:
            pages = self._page_count()
        self._clear_cells()
        offsets = self._data().get("offsets") or {}

        # 只看**这一页**自己的图标：以前是按「全局第几个 / 每页容量」切片的，
        # 新建的空页永远显示第 1 页的内容，拖进去的东西也会掉回第 1 页
        for item in self._items_on(self._page)[:self._per]:
            cell = DeskCell(self, item["path"], item["name"], self._icon(item["path"]))
            off = offsets.get(item["path"]) or [0, 0]
            if isinstance(off, list) and len(off) == 2:
                cell.offset = [int(off[0]), int(off[1])]
            self._cells.append(cell)

        for item in self._dock:
            cell = DeskCell(
                self, item["path"], item["name"], self._icon(item["path"]), kind="dock"
            )
            self._dock_cells.append(cell)

        self._layout_cells()
        self._layout_tabs(pages)
        self.page_lbl.setText("%d/%d" % (self._page + 1, pages) if pages > 1 else "")
        self.dots.set_pages(pages, self._page)
        # 换大小/换皮肤后立刻按新的内容重算窗口，不要等下一轮事件循环
        self._fit_window()

    def _chrome_margins(self):
        """窗口四周那些不随行列变的固定开销：外边距 / 卡片内边距 / 标题 / 圆点 / 底排。"""
        outer = self.layout()
        body = self._card.layout() if getattr(self, "_card", None) is not None else None
        outer_m = outer.contentsMargins() if outer is not None else None
        body_m = body.contentsMargins() if body is not None else None
        pad_x = (outer_m.left() + outer_m.right()) if outer_m else 24
        pad_y = (outer_m.top() + outer_m.bottom()) if outer_m else 24
        in_l = body_m.left() if body_m else 14
        in_r = body_m.right() if body_m else 14
        in_t = body_m.top() if body_m else 8
        in_b = body_m.bottom() if body_m else 12
        spacing = body.spacing() if body is not None else 6
        line = self._card.lineWidth() if getattr(self, "_card", None) is not None else 0
        dots_h = 14 if getattr(self, "dots", None) is not None else 0
        gear = getattr(self, "gear_btn", None)
        head_h = max(26, gear.height() if gear is not None else 24)
        return {
            "x": pad_x + 2 * line + int(in_l + in_r),
            "y_page": pad_y + 2 * line + int(in_t + in_b) + head_h + dots_h + self._dvh,
            "spacing": spacing,
        }

    def _max_grid(self):
        """当前屏幕上最多能摆几列几行（不设死上限，只保证不超出屏幕可用区）。"""
        margin = self._chrome_margins()
        screen = None
        if self.isVisible():
            screen = QGuiApplication.screenAt(self.frameGeometry().center())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return 12, 8
        area = screen.availableGeometry()
        visible_gaps = 4  # 标题 + 网格 + 圆点 + 底排（圆点行一直按占位算，宁可少一列也别顶出屏幕）
        gaps = margin["spacing"] * (visible_gaps - 1)
        budget_w = area.width() - margin["x"]
        budget_h = area.height() - margin["y_page"] - gaps
        vw, gx = max(1, self._vw), max(0, self._gx)
        vh, gy = max(1, self._vh), max(0, self._gy)
        dvw, dgx = max(1, self._dvw), max(0, self._dgx)
        by_cell = (budget_w + gx) // (vw + gx)
        by_dock = (budget_w + dgx) // (dvw + dgx)
        max_cols = max(3, min(int(by_cell), int(by_dock)))
        max_rows = max(1, int((budget_h + gy) // (vh + gy)))
        return max_cols, max_rows

    def _calc_page_size(self, cols=None, rows=None):
        cols = self._cols if cols is None else int(cols)
        rows = self._rows if rows is None else int(rows)
        return (cols * self._vw + max(0, cols - 1) * self._gx,
                rows * self._vh + max(0, rows - 1) * self._gy)

    def _calc_window_size(self, cols=None, rows=None):
        """按给定的列/行算出窗口该多大（拖动预览也用这个，保证松手前后一模一样）。"""
        outer = self.layout()
        body = self._card.layout()
        outer_m = outer.contentsMargins() if outer is not None else None
        body_m = body.contentsMargins() if body is not None else None
        pad_x = (outer_m.left() + outer_m.right()) if outer_m else 24
        pad_y = (outer_m.top() + outer_m.bottom()) if outer_m else 24
        in_l = body_m.left() if body_m else 14
        in_r = body_m.right() if body_m else 14
        in_t = body_m.top() if body_m else 8
        in_b = body_m.bottom() if body_m else 12
        spacing = body.spacing() if body is not None else 6

        cols = self._cols if cols is None else int(cols)
        rows = self._rows if rows is None else int(rows)
        page_w, page_h = self._calc_page_size(cols, rows)
        # 底排的位置一直占着（哪怕还空着），宽度按「列数 × 底排格宽」预留，
        # 这样拖图标进去面板不会突然变高、也不会只放得下一个
        dock_h = self._dvh
        dock_w = max(page_w, cols * self._dvw + max(0, cols - 1) * self._dgx)
        dots_h = 14 if self.dots.isVisible() else 0
        head_h = max(26, self.gear_btn.height())

        visible = 2 + (1 if dots_h else 0) + 1  # 标题 + 网格 + 圆点(?) + 底排
        gaps = spacing * (visible - 1)
        content_w = max(page_w, dock_w, head_h * 12)
        width = pad_x + 2 * self._card.lineWidth() + int(in_l + in_r) + content_w
        height = (
            pad_y
            + 2 * self._card.lineWidth()
            + int(in_t + in_b)
            + head_h
            + gaps
            + page_h
            + dots_h
            + dock_h
        )
        return width, height

    def _fit_window(self):
        """窗口尺寸自己算：交给 Qt 的 sizeHint 会晚一轮才更新，切图标大小时会裁掉一截。"""
        width, height = self._calc_window_size()
        if self.width() != width or self.height() != height:
            old_bottom = self.y() + self.height() if self.isVisible() else None
            self.setFixedSize(width, height)
            # 面板站着的：变高变矮要守住底边，不然会往下沉
            if old_bottom is not None:
                self.move(self.x(), old_bottom - height)
        if os.environ.get("JIEYILI_DEBUG"):
            page_w, page_h = self._calc_page_size()
            print(
                "面板重排 %s %dx%d page=%dx%d dock=%d"
                % (self._view_key(), width, height, page_w, page_h, len(self._dock_cells)),
                flush=True,
            )

    # ---------- 左上角 / 右上角拖边改行列
    # 卡片外面有 12px 透明边距，卡片里头还有 14px 内衬，两段加起来才是「摸着像边」的那圈。
    # 热区必须同时盖住这两段，不然鼠标压在看得见的卡片边上根本抓不到（上一版只盖到边距里 2px）。
    CORNER_SIDE = 22     # 左右两条边能抓多厚：12px 边距 + 卡片里 10px
    CORNER_TOP = 18      # 上边能抓多厚：压不到下面那排分页 tab（它从 20px 才开始）
    CORNER_ARM = 160     # 从角上往中间 / 往下能抓多长

    def _corner_zone(self, pos):
        """按窗口坐标判断：这一下是不是按在左上 / 右上角的边上。"""
        x, y = int(pos.x()), int(pos.y())
        w, h = self.width(), self.height()
        side, top = self.CORNER_SIDE, self.CORNER_TOP
        arm = min(self.CORNER_ARM, max(80, h // 3))
        if x <= side and y <= arm:
            return "left"
        if x >= w - side and y <= arm:
            return "right"
        if y <= top and x <= arm:
            return "left"
        if y <= top and x >= w - arm:
            return "right"
        return None

    def _corner_cursor(self, side):
        # 左上角是从右下往上左拉，右上角是往右上拉，斜向正好相反
        if side == "left":
            return Qt.CursorShape.SizeBDiagCursor
        if side == "right":
            return Qt.CursorShape.SizeFDiagCursor
        return None

    def _edge_cursor(self, side):
        """边上给斜向双箭头，离开就还原。

        走 override 光标：卡片和里面的按钮各自带自己的光标，直接在控件上设会被顶掉；
        override 是全局压在最上面的，走到哪儿都显示，所以一定要成对还原。
        """
        cur = self._corner_cursor(side)
        if cur is None:
            if self._edge_cursor_on:
                QApplication.restoreOverrideCursor()
                self._edge_cursor_on = False
            return
        if not self._edge_cursor_on:
            QApplication.setOverrideCursor(cur)
            self._edge_cursor_on = True
        else:
            QApplication.changeOverrideCursor(cur)

    def _poll_edge_cursor(self):
        """每 80ms 按真实光标位置校正一次斜箭头（事件漏掉时靠这个兜住）。"""
        if self._resize is not None:
            return
        if not self.isVisible():
            self._edge_cursor(None)
            return
        pos = self.mapFromGlobal(QCursor.pos())
        if not self.rect().contains(pos):
            self._edge_cursor(None)
            return
        self._edge_cursor(self._corner_zone(pos))

    def _resize_step(self):
        return max(8, self._vw + self._gx), max(8, self._vh + self._gy)

    def _grid_preview_win(self):
        if self._grid_preview is None:
            self._grid_preview = DeskGridPreview()
        return self._grid_preview

    def _resize_begin(self, gpos, side="right"):
        self._resize = {
            "origin": QPoint(gpos),
            "cols": self._cols,
            "rows": self._rows,
            "pos": QPoint(self.x(), self.y()),
            # 底边钉住不动（这块面板本来就贴在屏幕下方），往上长、往下收
            "bottom": self.y() + self.height(),
            "right": self.x() + self.width(),
            # 抓右上角：左边缘不动、往右长；抓左上角：右边缘不动、往左长
            "side": "left" if str(side) == "left" else "right",
        }
        self._resize_target = (self._cols, self._rows)

    def _resize_anchor_x(self, width):
        """按当次抓的是哪一头，算出松手后窗口左上角的 x。"""
        if not self._resize:
            return self.x()
        if self._resize["side"] == "left":
            return int(self._resize["right"]) - int(width)
        return int(self._resize["pos"].x())

    def _resize_preview_at(self, cols, rows):
        """把「虚拟行列框」摆到松手后窗口会占的那块地方，并画上格子。"""
        win = self._grid_preview_win()
        width, height = self._calc_window_size(cols, rows)
        start = self._resize["pos"] if self._resize else QPoint(self.x(), self.y())
        bottom = self._resize["bottom"] if self._resize else (start.y() + self.height())
        x, y = self._resize_anchor_x(width), bottom - height
        # 只在本屏可用区内预览，别画到屏幕外面去
        screen = QGuiApplication.screenAt(QPoint(x + width // 2, start.y() + self.height() // 2))
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left(), min(x, area.right() - width))
            y = max(area.top(), min(y, area.bottom() - height))
        body_m = self._card.layout().contentsMargins() if self._card.layout() else None
        outer_m = self.layout().contentsMargins() if self.layout() else None
        top = (outer_m.top() if outer_m else 12) + (body_m.top() if body_m else 8)
        left = (outer_m.left() if outer_m else 12) + (body_m.left() if body_m else 14)
        right = (outer_m.right() if outer_m else 12) + (body_m.right() if body_m else 14)
        bottom = (outer_m.bottom() if outer_m else 12) + (body_m.bottom() if body_m else 12)
        accent = self.skin().get("sel_border") or (110, 170, 250, 215)
        win.setup(cols, rows, self._resize_step(), (left, top, right, bottom),
                  QColor(accent[0], accent[1], accent[2]))
        win.setGeometry(x, y, width, height)
        win.show()
        win.raise_()
        win.update()

    def _resize_move(self, gpos):
        if not self._resize:
            return
        step_x, step_y = self._resize_step()
        delta = gpos - self._resize["origin"]
        max_cols, max_rows = self._max_grid()
        # 横：往「外侧」多列、往「内侧」少列（抓右上角往右 = 多列，抓左上角往左 = 多列）；
        # 纵：往上多行、往下少行——面板贴在屏幕下方，往上拖永远有地方走，
        # 一旦长到顶住屏幕上沿，再想「往上拖变小」就没路可走了（拖不小）。
        dx = delta.x() if self._resize["side"] != "left" else -delta.x()
        cols = max(3, min(max_cols, self._resize["cols"] + int(round(dx / step_x))))
        rows = max(1, min(max_rows, self._resize["rows"] - int(round(delta.y() / step_y))))
        if (cols, rows) == self._resize_target:
            return
        self._resize_target = (cols, rows)
        self._resize_preview_at(cols, rows)

    def _resize_end(self):
        if not self._resize:
            return
        target = self._resize_target or (self._cols, self._rows)
        box = (self._resize["side"], int(self._resize["pos"].x()), int(self._resize["right"]))
        bottom = self._resize["bottom"]
        self._resize = None
        self._resize_target = None
        self._edge_cursor(None)
        if self._grid_preview is not None:
            self._grid_preview.hide()
        cols, rows = target
        if (cols, rows) != (self._cols, self._rows):
            self._set_grid(cols, rows)      # 落盘 + 重排（重排会守住底边）
            self._fit_window()
            # 底边钉住往上长；横向上按抓的是哪一头决定哪条边不动
            side, left, right = box
            # 用「算出来的尺寸」定位，别拿刚 setFixedSize 的 width()——刚换完版面时它可能还差一截，
            # 抓左上角那条边会因此漂十几像素（抓右上角只守左边缘，所以看不出来）
            w_new, h_new = self._calc_window_size(cols, rows)
            x = right - w_new if side == "left" else left
            self.move(x, bottom - h_new)
            self._move_clamped(self.x(), self.y())
            self._save_pos_debounced()
            self._flash("%d 列 × %d 行" % (cols, rows))

    def _layout_cells(self):
        cols, rows = self._cols, self._rows
        vw, vh, gx, gy = self._vw, self._vh, self._gx, self._gy
        step_x, step_y = vw + gx, vh + gy
        page_w = cols * vw + max(0, cols - 1) * gx
        page_h = rows * vh + max(0, rows - 1) * gy
        self.page_area.setFixedSize(page_w, page_h)
        if self._cells:
            self.page_hint.hide()
        else:
            self.page_hint.setText(
                "这一页还空着\n把图标拖进来，或右键「从桌面挑几个…」"
                if self._page
                else "这一页还是空的\n右键 →「从桌面挑几个…」把要的加进来"
            )
            self.page_hint.setGeometry(0, 0, page_w, page_h)
            self.page_hint.show()
        for index, cell in enumerate(self._cells):
            cell.move((index % cols) * step_x, (index // cols) * step_y)
            cell.show()
        dvw, dvh, dgx = self._dvw, self._dvh, self._dgx
        dstep = dvw + dgx
        dock_w = max(page_w, cols * dvw + max(0, cols - 1) * dgx)
        self.dock_area.setFixedSize(dock_w, dvh)
        self.dock_area.show()
        if self._dock_cells:
            self.dock_hint.hide()
            off = self._dock_offset()
            pad = self._dock_pad()
            top_off = pad
            for index, cell in enumerate(self._dock_cells):
                cell.move(off + index * dstep, top_off)
                cell.show()
            # 底 = 所有底排格子的外接矩形，再往外让 pad（格子本身已带 3px）
            left = min(cell.x() for cell in self._dock_cells)
            right = max(cell.x() + cell.width() for cell in self._dock_cells)
            top = min(cell.y() for cell in self._dock_cells)
            bottom = max(cell.y() + cell.height() for cell in self._dock_cells)
            self.dock_bg.setGeometry(
                left - pad, top - pad, right - left + 2 * pad, bottom - top + 2 * pad
            )
            self.dock_bg.show()
        else:
            hint_h = 32
            chip_w = min(dock_w, max(240, dvw * 3))
            chip_h = min(dvh, 44)
            self.dock_bg.setGeometry(
                (dock_w - chip_w) // 2, (dvh - chip_h) // 2, chip_w, chip_h
            )
            self.dock_bg.show()
            self.dock_hint.setGeometry(0, (dvh - hint_h) // 2, dock_w, hint_h)
            self.dock_hint.show()
            self.dock_hint.raise_()
        # 分页已经在顶上用 tab 表示，圆点就不重复了
        self.dots.setVisible(False)

    # ---------- 每页标题
    DEFAULT_TITLE = "捷易理"

    def _default_page_title(self, index):
        """第 1 页的默认名＝软件名；后面几页叫「第 N 页」。"""
        idx = int(index)
        return self.DEFAULT_TITLE if idx == 0 else "第 %d 页" % (idx + 1)

    def _page_title(self, index=None):
        data = self._data()
        idx = self._page if index is None else int(index)
        titles = data.get("page_titles")
        if not isinstance(titles, dict):
            titles = {}
            data["page_titles"] = titles
        text = str(titles.get(str(idx)) or "").strip()
        if text:
            return text
        return self._default_page_title(idx)

    def _page_titles(self):
        """当前面板各页的名字，按页序排好（资源管理器右键菜单要用）。"""
        return [self._page_title(i) for i in range(self._page_count())]

    def _sync_shell_menu(self):
        """资源管理器右键菜单里那几层（面板名 / 页名）跟着改名/增页/删页立刻更新。"""
        try:
            import shell_menu

            if shell_menu.installed():
                shell_menu.install(shell_menu.panels_from(
                    self._root_cfg, {self.panel_index: self._page_titles()}
                ))
        except Exception as exc:  # noqa: BLE001
            print("右键菜单页名没跟上：%r" % (exc,), flush=True)

    def _layout_tabs(self, pages=None):
        """按页数铺一排 tab，靠左；页数多到挤不下就压窄并按需省略文字。"""
        if pages is None:
            pages = self._page_count()
        pages = max(1, int(pages))
        if self._title_editing:
            self._title_editing = False
            self._title_idx = None
            self.title_edit.hide()
        while self.tab_lay.count():
            item = self.tab_lay.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._tabs = []
        room_w = self.tab_bar.width()
        if room_w <= 0:
            room_w = self._cols * self._vw
        spacing = self.tab_lay.spacing()
        room = max(80, room_w - spacing * (pages - 1))
        wants = []
        for idx in range(pages):
            tab = DeskTab(self._page_title(idx), idx, self)
            wants.append(max(46, tab.fontMetrics().horizontalAdvance(self._page_title(idx)) + 26))
            self._tabs.append(tab)
        if sum(wants) > room:  # 挤不下：平均分，剩下的用省略号
            each = max(34, room // pages)
            widths = [min(w, each) for w in wants]
        else:
            widths = wants
        for idx, tab in enumerate(self._tabs):
            tab.setFixedWidth(widths[idx])
            text = self._page_title(idx)
            if tab.fontMetrics().horizontalAdvance(text) > widths[idx] - 8:
                text = tab.fontMetrics().elidedText(
                    text, Qt.TextElideMode.ElideRight, widths[idx] - 8
                )
            tab.setText(text)
            tab.setToolTip(
                "%s\n单击切页，双击改名，右键可新建标签页" % self._page_title(idx)
            )
            tab.setChecked(idx == self._page)
            tab.installEventFilter(self)
            self.tab_lay.addWidget(tab)
            tab.show()
        self.tab_lay.addStretch(1)
        self.tab_lay.activate()

    def _rename_page(self):
        # 不再弹输入框：那块框会被总在最上层的面板压住，看着像卡死
        self._begin_title_edit()

    def _add_page(self):
        """标题栏右键「新建标签页」：后面加一页空页，并直接切过去。"""
        total = self._page_count()
        data = self._data()
        data["pages"] = total + 1
        self._save()
        self._page = total
        self._rebuild(total + 1)
        self._sync_shell_menu()
        self._flash("新建了第 %d 页" % (total + 1))

    def _page_has_items(self, index):
        return bool(self._items_on(index))

    def _remove_page(self, index=None):
        """删掉某一页（只删空页，免得把图标弄丢）。

        index 是「右键点中的那个标签」，不传才是当前页——以前一律按当前页删，
        右键第 2 个标签却把第 1 页的名字删了，于是第 1 页又变回默认名。
        """
        total = self._page_count()
        idx = self._page if index is None else int(index)
        idx = max(0, min(idx, total - 1))
        if total <= 1:
            return
        if self._page_has_items(idx):
            self._flash("这一页还有图标，先把它们移走")
            return
        data = self._data()
        titles = data.get("page_titles")
        if isinstance(titles, dict):
            titles.pop(str(idx), None)
            # 后面的页往前挪一位，标题也得跟着挪，不然改过名的页会串名
            shifted = {}
            for key, value in list(titles.items()):
                try:
                    pos = int(key)
                except Exception:
                    continue
                if pos > idx:
                    shifted[str(pos - 1)] = value
                elif pos < idx:
                    shifted[str(pos)] = value
            titles.clear()
            titles.update(shifted)
        data["pages"] = max(1, total - 1)
        # 删的是中间页：后面那些页的图标得整体往前挪一页，不然它们会跟着"消失"
        for key, value in list(self._page_map.items()):
            if value > idx:
                self._page_map[key] = value - 1
        self._save()
        self._page = max(0, min(self._page, total - 2))
        self._rebuild(max(1, total - 1))
        self._sync_shell_menu()
        self._flash("删掉了第 %d 页" % (idx + 1))

    def _tab_menu_widget(self, index=None):
        """标题栏/tab 右键：加页、改名、删空页（都对着点中的那个标签）。"""
        idx = self._page if index is None else int(index)
        menu = QMenu(self)
        act_add = menu.addAction("新建标签页")
        act_add.triggered.connect(self._add_page)
        act_name = menu.addAction("重命名这一页")
        # triggered 会把 checked(False) 当第一个位置参数塞进来，必须显式吃掉，
        # 否则 i 被覆盖成 False，届到第 0 页上去（删第 2 页却删了第 1 页的名字就是这个）
        act_name.triggered.connect(lambda checked=False, i=idx: self._begin_title_edit(i))
        act_del = menu.addAction("删除这一页")
        act_del.setEnabled(self._page_count() > 1 and not self._page_has_items(idx))
        act_del.triggered.connect(lambda checked=False, i=idx: self._remove_page(i))
        menu.setStyleSheet(self._menu_qss())
        return menu

    def _begin_title_edit(self, index=None):
        if self._title_editing:
            return
        if not self._tabs:
            return
        idx = self._page if index is None else int(index)
        idx = max(0, min(idx, len(self._tabs) - 1))
        tab = self._tabs[idx]
        self._title_editing = True
        self._title_idx = idx
        self.title_edit.setGeometry(tab.geometry())
        self.title_edit.setText(self._page_title(idx))
        self.title_edit.show()
        self.title_edit.raise_()
        self.title_edit.setFocus()
        self.title_edit.selectAll()

    def _end_title_edit(self, commit=True):
        if not self._title_editing:
            return
        idx = self._title_idx if self._title_idx is not None else self._page
        self._title_editing = False
        self._title_idx = None
        text = self.title_edit.text()
        self.title_edit.hide()
        if commit:
            self._apply_page_title(text, idx)
        self._layout_tabs()
        self.setFocus()

    def _apply_page_title(self, text, index=None):
        data = self._data()
        titles = data.get("page_titles")
        if not isinstance(titles, dict):
            titles = {}
            data["page_titles"] = titles
        idx = self._page if index is None else int(index)
        text = str(text or "").strip()[:10]
        if not text or text == self._default_page_title(idx):
            titles.pop(str(idx), None)
        else:
            titles[str(idx)] = text
        self._save()
        self._sync_shell_menu()

    # ---------- 外观设置
    def _open_settings(self):
        menu = self._settings_menu_widget()
        origin = self.gear_btn.mapToGlobal(QPoint(0, self.gear_btn.height() + 4))
        self._exec_menu(menu, origin)
        # 面板右上角点了「程序配置」：先把外观面板关掉（close 会让上面 exec 返回），
        # 再在这儿开配置窗口——不能套在菜单自己的事件循环里，不然两层 exec 打架。
        if self._prefs_from_panel:
            self._prefs_from_panel = False
            self._open_program_config()

    def open_settings(self):
        """给托盘/快捷键用：不点齿轮也能开外观面板。"""
        self._open_settings()

    # ---------- 程序配置（外观面板右上角那个按钮）
    def _open_program_config(self):
        """「程序配置」：弹主程序那份「捷易理 · 配置」（快捷键 / 任务栏小方块）。

        面板本身是总在最上层的窗口，所以借 `_with_dialog()` 先把「总在最上层」让出去，
        免得配置窗口被面板压住看着像卡死；关掉之后再抬回来。
        """
        hook = getattr(self, "on_open_prefs", None)
        if callable(hook):
            self._with_dialog(hook)
            return
        # 单独跑面板（出图、自检）时没人接这一下：开一份临时面板，只看看不落盘
        try:
            from prefs import PrefsDialog

            self._with_dialog(lambda: PrefsDialog(dict(self.cfg), None).exec())
        except Exception:
            pass

    def _settings_menu_widget(self):
        pal = self.skin()
        menu = QMenu(self)
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(6)
        skin_btns = {}
        lbl = QLabel("皮肤")
        lbl.setStyleSheet("color:%s;font-size:12px;" % pal["hint"])
        row.addWidget(lbl)
        for key, text in (("dark", "暗色"), ("light", "亮色")):
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setChecked(self._skin_key() == key)
            btn.setFixedHeight(24)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton{background:transparent;border:1px solid %s;border-radius:7px;"
                "color:%s;font-size:12px;padding:0 10px;}"
                "QPushButton:checked{background:%s;color:#fff;border-color:%s;}"
                % (pal["menu_border"], pal["menu_fg"], pal["menu_accent"], pal["menu_accent"])
            )
            skin_btns[key] = btn
            row.addWidget(btn)

        def _pick_skin(key):
            # 两个按钮得互斥：切过去以后要把另一个复位，
            # 不然点完两个都是「选中」的蓝底（用户截图里就是这个）
            self._set_skin(key)
            for k, b in skin_btns.items():
                b.setChecked(k == self._skin_key())

        for k, b in skin_btns.items():
            b.clicked.connect(lambda _=False, kk=k: _pick_skin(kk))
        row.addStretch(1)
        # 皮肤那一行最右边：程序配置（快捷键 / 任务栏小方块），点了开「捷易理 · 配置」
        cfg_btn = QPushButton("程序配置")
        cfg_btn.setFixedHeight(24)
        cfg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cfg_btn.setToolTip("程序配置：显示/隐藏快捷键、在任务栏上显示的位置")
        cfg_btn.setStyleSheet(
            "QPushButton{background:transparent;border:1px solid transparent;"
            "border-radius:7px;color:%s;font-size:12px;padding:0 8px;}"
            "QPushButton:hover{color:%s;border-color:%s;}"
            "QPushButton:pressed{background:rgba(127,127,127,0.22);}"
            % (pal["hint"], pal["menu_fg"], pal["menu_border"])
        )

        def _cfg_clicked():
            # 只做两件事：记个标记、把这个 QMenu 关掉。
            # 真正的窗口在 _open_settings() 里等 exec 回来之后再开（见那里的注释）
            self._prefs_from_panel = True
            menu.close()

        cfg_btn.clicked.connect(_cfg_clicked)
        row.addWidget(cfg_btn)
        lay.addLayout(row)

        srow = QHBoxLayout()
        srow.setSpacing(8)
        slbl = QLabel("透明度")
        slbl.setStyleSheet("color:%s;font-size:12px;" % pal["hint"])
        slbl.setFixedWidth(56)          # 和下面几行标签对齐
        srow.addWidget(slbl)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 100)          # 0 = 全透（只剩图标），100 = 完全不透
        slider.setValue(int(round(self._opacity() * 100)))
        slider.setFixedWidth(150)
        op_minus, op_plus = add_step_pair(slider, pal, 1, "减 1%（更透）", "加 1%（更实）")
        srow.addWidget(op_minus)
        srow.addWidget(slider)
        srow.addWidget(op_plus)
        pct = QLabel("%d%%" % slider.value())
        pct.setStyleSheet("color:%s;font-size:12px;" % pal["menu_fg"])
        pct.setFixedWidth(38)
        srow.addWidget(pct)

        def _on_opacity(value):
            pct.setText("%d%%" % int(value))
            self._set_opacity(int(value) / 100.0)

        slider.valueChanged.connect(_on_opacity)
        lay.addLayout(srow)

        # 格子数：几列 × 几行
        grow = QHBoxLayout()
        grow.setSpacing(6)
        glbl = QLabel("格子")
        glbl.setStyleSheet("color:%s;font-size:12px;" % pal["hint"])
        grow.addWidget(glbl)
        # 格子铺到哪算哪：上限就是这块屏幕放得下的行列，不设死数字
        max_cols, max_rows = self._max_grid()
        cols_spin = QSpinBox()
        cols_spin.setRange(3, max_cols)
        cols_spin.setValue(min(self._cols, max_cols))
        cols_spin.setSuffix(" 列")
        rows_spin = QSpinBox()
        rows_spin.setRange(1, max_rows)
        rows_spin.setValue(min(self._rows, max_rows))
        rows_spin.setSuffix(" 行")
        # 数字可能到两三位（31 列 / 14 行），宽度按最长文本量出来再放宽一档，
        # 别把「列 / 行」切掉（用户反馈过 11 列 被截成 11 列|）
        probe = QFont(cols_spin.font())
        probe.setPixelSize(14)          # 比面板里 12px 的正文再大一点，防止样式表字号不同
        fm = QFontMetrics(probe)
        cols_spin.setFixedWidth(max(96, fm.horizontalAdvance("%d 列" % max_cols) + 36))
        rows_spin.setFixedWidth(max(96, fm.horizontalAdvance("%d 行" % max_rows) + 36))
        for box in (cols_spin, rows_spin):
            box.setFixedHeight(24)
            box.setStyleSheet(
                "QSpinBox{background:transparent;border:1px solid %s;border-radius:7px;"
                "color:%s;font-size:12px;padding:0 4px;}"
                "QSpinBox::up-button,QSpinBox::down-button{width:0;}"
                % (pal["menu_border"], pal["menu_fg"])
            )
            grow.addWidget(box)

        def _on_grid(_=None):
            self._set_grid(cols_spin.value(), rows_spin.value())

        cols_spin.valueChanged.connect(_on_grid)
        rows_spin.valueChanged.connect(_on_grid)
        grow.addStretch(1)
        lay.addLayout(grow)

        def _slider_row(title, low, high, value, suffix, on_change):
            line = QHBoxLayout()
            line.setSpacing(8)
            label = QLabel(title)
            label.setStyleSheet("color:%s;font-size:12px;" % pal["hint"])
            # 标签列定宽：不然「图标」和「底排图标」宽度不同，行宽一紧就把
            # 两侧的 −/+ 压成 17×22 的长方形
            label.setFixedWidth(56)
            line.addWidget(label)
            bar = QSlider(Qt.Orientation.Horizontal)
            bar.setRange(low, high)
            bar.setValue(int(value))
            bar.setFixedWidth(150)
            # 滑块两侧各加一个 −/+，点一下走 1，按住能连续微调
            minus, plus = add_step_pair(
                bar, pal, 1, "%s 减 1" % title, "%s 加 1" % title
            )
            line.addWidget(minus)
            line.addWidget(bar)
            line.addWidget(plus)
            readout = QLabel("%d%s" % (int(value), suffix))
            readout.setStyleSheet("color:%s;font-size:12px;" % pal["menu_fg"])
            readout.setFixedWidth(48)
            line.addWidget(readout)

            def _changed(v):
                readout.setText("%d%s" % (int(v), suffix))
                on_change(int(v))

            bar.valueChanged.connect(_changed)
            lay.addLayout(line)
            return bar

        _slider_row("图标", 20, 80, self._icon_size(), " px", self._set_icon_size)

        # 只作用于面板里这一排图标：快捷方式左下角那个小箭头藏不藏
        arrow_cb = QCheckBox("隐藏快捷方式小箭头（只影响面板）")
        arrow_cb.setChecked(self._no_arrow())
        arrow_cb.setStyleSheet("QCheckBox{color:%s;font-size:12px;}" % pal["menu_fg"])
        arrow_cb.toggled.connect(self._set_no_arrow)
        lay.addWidget(arrow_cb)
        gap_x, gap_y = self._gaps()
        _slider_row("列距", 0, 30, gap_x, " px", lambda v: self._set_gap("x", v))
        _slider_row("行距", 0, 30, gap_y, " px", lambda v: self._set_gap("y", v))
        # 底排单独一套：图标大小和间距都能跟上面不一样
        _slider_row("底排图标", 20, 80, self._dock_icon_size(), " px", self._set_dock_icon)
        _slider_row("底排间距", 0, 60, self._dock_gap(), " px", self._set_dock_gap)

        action = QWidgetAction(menu)
        action.setDefaultWidget(holder)
        menu.addAction(action)
        menu.setStyleSheet(self._menu_qss())
        return menu

    def _layout_changed(self):
        self._save()
        self.reload()

    def _set_grid(self, cols, rows):
        data = self._data()
        try:
            max_cols, max_rows = self._max_grid()
            cols = max(3, min(max_cols, int(cols)))
            rows = max(1, min(max_rows, int(rows)))
        except Exception:
            return
        if data.get("cols") == cols and data.get("rows") == rows:
            return
        data["cols"] = cols
        data["rows"] = rows
        self._layout_changed()

    def _set_icon_size(self, value):
        data = self._data()
        value = max(20, min(80, int(value)))
        if self._icon_size() == value:
            return
        data["icon_size"] = value
        # 手动拖到 20/32/42/56/80 这些点时，看看能不能对上某个预设
        data["view"] = next(
            (k for k, v in DESK_VIEWS.items() if abs(v[2] - value) <= 1), "custom"
        )
        self._icons = {}
        self._layout_changed()

    def _set_gap(self, axis, value):
        data = self._data()
        value = max(0, min(30, int(value)))
        key = "gap_x" if axis == "x" else "gap_y"
        if int(data.get(key, 6)) == value:
            return
        data[key] = value
        self._layout_changed()

    def _set_dock_icon(self, value):
        data = self._data()
        value = max(20, min(80, int(value)))
        if self._dock_icon_size() == value:
            return
        data["dock_icon"] = value
        self._icons = {}
        self._layout_changed()

    def _set_dock_gap(self, value):
        data = self._data()
        value = max(0, min(60, int(value)))
        if self._dock_gap() == value:
            return
        data["dock_gap"] = value
        self._layout_changed()

    def _set_skin(self, key):
        data = self._data()
        if data.get("skin") != key:
            data["skin"] = key
            self._save()
            self._apply_style()

    def _set_opacity(self, value):
        data = self._data()
        value = max(0.0, min(1.0, float(value)))
        if abs(float(data.get("opacity", 0.94)) - value) > 0.001:
            data["opacity"] = round(value, 2)
            self._save()
            self._apply_style()

    def _apply_style(self):
        _r, _g, _b, _a = self.skin()["shadow"]
        try:
            self._shadow.setColor(QColor(_r, _g, _b, _a))
        except Exception:
            pass
        self.setStyleSheet(self._qss())
        # 提示字的描边：亮色皮肤的字是深色，描白边；暗色皮肤的字是浅色，描黑边
        halo = QColor(255, 255, 255, 190) if self._skin_key() == "light" else QColor(0, 0, 0, 170)
        for lbl in (getattr(self, "page_hint", None), getattr(self, "dock_hint", None)):
            if hasattr(lbl, "set_halo"):
                lbl.set_halo(halo)
        try:
            self._card.update()          # 底子是自绘的（玻璃 + 圆角），换皮肤/改透明度要重画
        except Exception:
            pass
        for cell in self._cells + self._dock_cells:
            cell.update()
        self.dots.update()
        self.update()

    # ---------- 毛玻璃底
    def _refresh_glass(self):
        """开面板之前，先把卡片背后那块屏幕抓下来糊掉，当玻璃底。

        抓不到（远程桌面、纯色壁纸、DWM 不让抓）就留空，退回原来的半透明渐变，
        不影响使用；抓到了就是「桌面透上来但糊掉」的玻璃感。
        """
        card = getattr(self, "_card", None)
        if card is None or not hasattr(card, "set_glass"):
            return
        try:
            self.layout().activate()          # 还没 show 的时候先把布局算出来，尺寸才是真的
            top_left = card.mapToGlobal(QPoint(0, 0))
            w, h = max(1, card.width()), max(1, card.height())
            screen = QGuiApplication.screenAt(top_left + QPoint(w // 2, h // 2))
            if screen is None:
                screen = QGuiApplication.primaryScreen()
            if screen is None:
                return
            shot = screen.grabWindow(0, top_left.x(), top_left.y(), w, h)
            if shot is None or shot.isNull() or shot.width() < 8 or shot.height() < 8:
                card.set_glass(None)
                return
            card.set_glass(frost_pixmap(shot))
        except Exception:
            card.set_glass(None)

    # ---------- 拖动排序
    def drag_start(self, cell, pos):
        self._drag_cell = cell
        pix = cell.grab()
        ghost_pix = QPixmap(pix.size())
        ghost_pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(ghost_pix)
        painter.setOpacity(0.72)
        painter.drawPixmap(0, 0, pix)
        painter.end()
        ghost = QLabel(self)
        ghost.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        ghost.setPixmap(ghost_pix)
        ghost.setFixedSize(ghost_pix.size())
        ghost.setStyleSheet("background: transparent;")
        ghost.show()
        self._ghost = ghost
        marker = QFrame(self.page_area)
        marker.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        pal = self.skin()
        border = pal["sel_border"]
        marker.setStyleSheet(
            "background: rgba(%d,%d,%d,26); border: 1px dashed rgba(%d,%d,%d,200);"
            "border-radius: 12px;" % (border[0], border[1], border[2], border[0], border[1], border[2])
        )
        marker.hide()
        self._marker = marker
        self.drag_move(pos)

    def drag_move(self, pos):
        if self._ghost is None:
            return
        if self._drag_out_armed(pos):
            # 已经拖出面板窗口了：这次不再排序，改成往资源管理器 / 桌面里拖（等于还回去）
            self._begin_drag_out(self._drag_cell, pos)
            return
        local = self.mapFromGlobal(pos)
        self._ghost.move(
            local.x() - self._ghost.width() // 2, local.y() - self._ghost.height() // 2
        )
        self._ghost.raise_()
        self._drop = self._drop_target(pos)
        if self._marker is not None:
            step_x, step_y = self._vw + self._gx, self._vh + self._gy
            if self._drop and self._drop[0] == "grid":
                _kind, index, col, row = self._drop
                self._marker.setGeometry(
                    col * step_x + 3, row * step_y + 3, self._vw - 6, self._vh - 6
                )
                self._marker.show()
                self._marker.raise_()
            elif self._drop and self._drop[0] == "dock":
                _kind, index, _c, _r = self._drop
                self._marker.setParent(self.dock_area)
                pad = self._dock_pad()
                mark_h = max(20, self._dvh - 2 * pad)
                off = self._dock_offset()
                self._marker.setGeometry(
                    off + index * (self._dvw + self._dgx) + 3,
                    pad,
                    max(8, self._dvw - 6),
                    mark_h,
                )
                self._marker.show()
                self._marker.raise_()
            else:
                self._marker.hide()

    def _drag_out_armed(self, pos) -> bool:
        """鼠标整颗拖出面板窗口了没有：拖出去就当「把这一项还给资源管理器」。"""
        if getattr(self, "_drag_out", False):
            return False                       # 已经在拖，别叠第二次
        try:
            return not self.frameGeometry().contains(QPoint(pos))
        except Exception:  # noqa: BLE001
            return False

    def _begin_drag_out(self, cell, pos):
        """把面板里这一项拖到资源管理器 / 桌面上：落到哪儿就在哪儿，面板里这一格随之撤掉。

        走的是系统拖放（mime = 文件本身），所以桌面、任何文件夹都能接，
        资源管理器自己负责搬运；搬完（原件不在了）再把这一格从面板清掉。
        """
        path = str(getattr(cell, "path", "") or "")
        pix = cell.grab() if cell is not None else None
        self._drag_cell = None
        self._clear_drag_visuals()
        if cell is not None:
            cell.reset_press()
        if not path or desk_icons.is_shell_path(path) or not os.path.exists(path):
            self._flash("这一项不是本机文件，拖不出去")
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(path)])
        drag = QDrag(self)
        drag.setMimeData(mime)
        if pix is not None and not pix.isNull():
            side = max(24, min(int(self._vw), int(self._dvw)))
            ghost = pix.scaled(
                side,
                side,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            drag.setPixmap(ghost)
            drag.setHotSpot(QPoint(ghost.width() // 2, ghost.height() // 2))
        self._drag_out = True
        try:
            result = drag.exec(Qt.DropAction.MoveAction)
        finally:
            self._drag_out = False
        # 资源管理器那边是异步搬文件的：稍等一下再看原件还在不在，别当场判断
        QTimer.singleShot(
            300,
            lambda p=path, moved=(result == Qt.DropAction.MoveAction): self._after_drag_out(p, moved),
        )

    def _after_drag_out(self, path, moved):
        """拖出去的收尾：文件真被搬走了，就把这一格从面板上撤掉（来路记录一起清）。"""
        path = str(path or "")
        if not path:
            return
        if os.path.exists(path):
            if moved:
                self._flash("那边没接住，这一项还在面板上")
            return
        data = self._data()
        data["items"] = [p for p in (data.get("items") or []) if str(p) != path]
        data["dock"] = [p for p in (data.get("dock") or []) if str(p) != path]
        data["hidden"] = [p for p in (data.get("hidden") or []) if str(p) != path]
        (data.get("offsets") or {}).pop(path, None)
        pages = data.get("item_pages")
        if isinstance(pages, dict):
            pages.pop(path.lower(), None)
        try:
            back = desk_dnd.load_moved()
            if path in back:
                back.pop(path, None)       # 已经拖到别处去了，来路作废
                desk_dnd._save_moved(back)
        except Exception:  # noqa: BLE001
            pass
        self._save()
        self.reload()
        self._flash("已拖回资源管理器")

    def _dock_offset(self):
        """底排图标整体居中：槽位按「列数 × 底排格宽」预留，图标少的时候居中摆。"""
        area_w = max(
            self._cols * self._vw + max(0, self._cols - 1) * self._gx,
            self._cols * self._dvw + max(0, self._cols - 1) * self._dgx,
        )
        count = len(self._dock_cells)
        cells_w = count * self._dvw + max(0, count - 1) * self._dgx
        return max(0, (area_w - cells_w) // 2)

    def _drop_target(self, pos):
        local = self.page_area.mapFromGlobal(pos)
        step_x, step_y = self._vw + self._gx, self._vh + self._gy
        if self.page_area.isVisible() and self.page_area.rect().contains(local):
            cols = self._cols
            col = max(0, min(cols - 1, local.x() // step_x))
            row = max(0, min(self._rows - 1, local.y() // step_y))
            # 给的是「这一页上的第几格」，不是全局第几个：页是记在图标自己身上的
            slot = row * cols + col
            return ("grid", slot, col, row)
        dock_local = self.dock_area.mapFromGlobal(pos)
        # 底排空着也接；槽位按列数预留，所以能一个接一个往里放
        if self.dock_area.isVisible() and self.dock_area.rect().contains(dock_local):
            dstep = self._dvw + self._dgx
            off = self._dock_offset()
            col = int((dock_local.x() - off + dstep // 2) // dstep)
            col = max(0, min(self._cols - 1, col))
            index = max(0, min(len(self._dock_cells), col))
            return ("dock", index, 0, 0)
        return None

    def _clear_drag_visuals(self):
        for widget in (self._ghost, self._marker):
            if widget is not None:
                try:
                    widget.hide()
                    widget.setParent(None)
                    widget.deleteLater()
                except RuntimeError:
                    pass
        self._ghost = None
        self._marker = None
        self._drop = None

    def drag_drop(self, pos):
        cell = self._drag_cell
        self._drag_cell = None
        target = self._drop_target(pos)
        self._clear_drag_visuals()
        if cell is None or target is None:
            return
        data = self._data()
        items = [str(p) for p in (data.get("items") or [])]
        dock = [str(p) for p in (data.get("dock") or [])]
        path = cell.path
        from_dock = cell.kind == "dock"

        if target[0] == "grid":
            slot = target[1]
            # 只在**当前这一页**里排：以前拿全局下标算，第 2 页上挪一格会把图标换到第 1 页去
            page_paths = [p for p in items if self._page_of(p) == self._page]
            if from_dock:
                if path in dock:
                    dock.remove(path)
                self._set_page_of(path, self._page)
                slot = max(0, min(slot, len(page_paths)))
                page_paths.insert(slot, path)
            else:
                if path not in items:
                    return
                if self._auto_arrange():
                    if path in page_paths:
                        page_paths.remove(path)
                    slot = max(0, min(slot, len(page_paths)))
                    page_paths.insert(slot, path)
                else:
                    slot = max(0, min(slot, len(page_paths) - 1))
                    if path in page_paths:
                        cur = page_paths.index(path)
                        if cur != slot:
                            page_paths[cur], page_paths[slot] = page_paths[slot], page_paths[cur]
            items = self._merge_page(self._page, page_paths, items)
        else:
            index = target[1]
            if from_dock:
                if path in dock:
                    dock.remove(path)
                index = max(0, min(index, len(dock)))
                dock.insert(index, path)
            else:
                # 底排容量 = 网格列数：6 列就最多站 6 个
                if len(dock) >= self._cols and path not in dock:
                    self._flash("底排最多放 %d 个" % self._cols)
                    self.reload()
                    return
                if path in items:
                    items.remove(path)
                index = max(0, min(index, len(dock)))
                dock.insert(index, path)

        data["items"] = items
        data["dock"] = dock
        # 松手位置留着当偏移：关掉「对齐网格」就能自由摆
        offsets = data.setdefault("offsets", {})
        if not self._align_grid() and target[0] == "grid":
            local = self.page_area.mapFromGlobal(pos)
            col, row = target[2], target[3]
            step_x, step_y = self._vw + self._gx, self._vh + self._gy
            dx = int(local.x() - (col * step_x + self._vw // 2))
            dy = int(local.y() - (row * step_y + self._vh // 2))
            lim_x, lim_y = self._vw // 2 - 6, self._vh // 2 - 6
            offsets[path] = [max(-lim_x, min(lim_x, dx)), max(-lim_y, min(lim_y, dy))]
        else:
            offsets.pop(path, None)
        self._save()
        self.reload()

    # ---------- 操作
    def go_page(self, index):
        pages = self._page_count()
        index = max(0, min(int(index), pages - 1))
        if index != self._page:
            self._page = index
            self._rebuild(pages)

    def flip(self, delta):
        pages = self._page_count()
        if pages <= 1:
            return
        self.go_page((self._page + int(delta)) % pages)

    def select(self, cell, additive=False):
        """单选换选；按住 Ctrl 点就是加一个/取消一个。"""
        if additive:
            if cell in self._sel:
                self._sel.remove(cell)
                cell.set_selected(False)
            else:
                self._sel.append(cell)
                cell.set_selected(True)
            self._selected = self._sel[-1] if self._sel else None
            return
        if self._sel == [cell]:
            return
        self.clear_selection()
        self._sel = [cell]
        self._selected = cell
        cell.set_selected(True)

    def clear_selection(self):
        for cell in self._sel:
            try:
                cell.set_selected(False)
            except RuntimeError:
                pass
        self._sel = []
        self._selected = None

    def select_all_on_page(self):
        self.clear_selection()
        for cell in self._cells:
            self._sel.append(cell)
            cell.set_selected(True)
        self._selected = self._cells[-1] if self._cells else None

    # ---------- 框选
    def _band_begin(self, pos):
        if self._band is None:
            self._band = QRubberBand(QRubberBand.Shape.Rectangle, self.page_area)
            self._band.setStyleSheet(
                "background-color: rgba(110,170,250,40);"
                "border: 1px dashed rgba(110,170,250,220);"
            )
        self._band_origin = QPoint(pos)
        self._band_active = True
        self._band.setGeometry(QRect(self._band_origin, self._band_origin))
        self._band.show()

    def _band_move(self, pos):
        if not self._band_active or self._band is None:
            return
        rect = QRect(self._band_origin, QPoint(pos)).normalized()
        self._band.setGeometry(rect)

    def _band_end(self, pos, additive=False):
        if not self._band_active:
            return
        self._band_active = False
        rect = QRect(self._band_origin, QPoint(pos)).normalized()
        if self._band is not None:
            self._band.hide()
        if rect.width() < 4 and rect.height() < 4:
            # 空白处点一下 = 取消选择
            self.clear_selection()
            return
        picked = []
        for cell in self._cells:
            box = QRect(cell.pos(), cell.size())
            if box.intersects(rect):
                picked.append(cell)
        if not additive:
            self.clear_selection()
        for cell in picked:
            if cell not in self._sel:
                self._sel.append(cell)
                cell.set_selected(True)
        self._selected = self._sel[-1] if self._sel else None
        if self._sel:
            self.setFocus()

    def eventFilter(self, obj, ev):
        if obj is getattr(self, "tab_bar", None) or obj in getattr(self, "_tabs", []):
            # 标题栏右键：加一页 / 改名 / 删空页；点在某个标签上就对着那个标签办事
            idx = getattr(obj, "index", None) if obj is not getattr(self, "tab_bar", None) else None
            if ev.type() == QEvent.Type.MouseButtonPress and ev.button() == Qt.MouseButton.RightButton:
                self._tab_menu(ev.globalPosition().toPoint(), idx)
                return True
            if ev.type() == QEvent.Type.ContextMenu:
                self._tab_menu(ev.globalPos(), idx)
                return True
        if obj is getattr(self, "title_edit", None) and ev.type() == QEvent.Type.KeyPress:
            if ev.key() == Qt.Key.Key_Escape:
                self._end_title_edit(False)
                return True
            if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._end_title_edit(True)
                return True
        if obj is getattr(self, "page_area", None):
            if ev.type() == QEvent.Type.MouseButtonPress and ev.button() == Qt.MouseButton.LeftButton:
                self._band_begin(ev.position().toPoint())
                return True
            if ev.type() == QEvent.Type.MouseMove and self._band_active:
                self._band_move(ev.position().toPoint())
                return True
            if ev.type() == QEvent.Type.MouseButtonRelease and self._band_active:
                mods = ev.modifiers()
                self._band_end(
                    ev.position().toPoint(), bool(mods & Qt.KeyboardModifier.ControlModifier)
                )
                return True
        # 卡片边距 / 标题栏空白 / 底排空白：按住挪窗口（独立版新增）；
        # 按在左上 / 右上角那两条边上，则改成拉行列（抓手已去掉，改抓边）
        if obj in (getattr(self, "_card", None), getattr(self, "tab_bar", None), getattr(self, "dock_area", None)):
            etype = ev.type()
            if etype == QEvent.Type.MouseButtonPress and ev.button() == Qt.MouseButton.LeftButton:
                zone = self._corner_zone(obj.mapTo(self, ev.position().toPoint()))
                if zone:
                    self._resize_begin(ev.globalPosition().toPoint(), zone)
                else:
                    self._win_drag_begin(ev.globalPosition().toPoint())
                return True
            if etype == QEvent.Type.MouseMove:
                if self._resize is not None:
                    self._resize_move(ev.globalPosition().toPoint())
                    return True
                if self._win_drag is not None:
                    self._win_drag_move(ev.globalPosition().toPoint())
                    return True
                zone = self._corner_zone(obj.mapTo(self, ev.position().toPoint()))
                self._edge_cursor(zone)
            if etype == QEvent.Type.MouseButtonRelease:
                if self._resize is not None:
                    self._resize_end()
                    return True
                if self._win_drag is not None:
                    self._win_drag_end()
                    return True
            # 从卡片边上一头钻进图标区时不会再有 MouseMove 过来，
            # 得靠 Leave 把斜箭头收掉（override 光标比控件自己的光标优先级高，不收就一直顶着）
            if etype == QEvent.Type.Leave and self._resize is None:
                self._edge_cursor(None)
        return super().eventFilter(obj, ev)

    def delete_selected(self):
        """框选完一键清掉：只是从面板移走，右键「把移出的都放回来」还能找回来。"""
        paths = [cell.path for cell in self._sel]
        if not paths:
            return 0
        data = self._data()
        gone = {str(p) for p in paths}
        data["items"] = [p for p in (data.get("items") or []) if str(p) not in gone]
        data["dock"] = [p for p in (data.get("dock") or []) if str(p) not in gone]
        hidden = [str(p) for p in (data.get("hidden") or [])]
        offsets = data.get("offsets") or {}
        for path in paths:
            if path not in hidden:
                hidden.append(path)
            offsets.pop(path, None)
        data["hidden"] = hidden
        cleaned = sum(1 for path in paths if self._recycle_own_shortcut(path))
        self._save()
        self.clear_selection()
        self.reload()
        if cleaned:
            self._flash("移出 %d 项，其中 %d 个 shortcuts 快捷方式也丢进回收站了" % (len(paths), cleaned))
        return len(paths)

    def launch(self, cell):
        path = cell.path
        self.hide()
        self._open(path)

    def _open(self, path):
        try:
            if os.name == "nt":
                if desk_icons.is_shell_path(path):
                    self._shell_execute(path)
                else:
                    os.startfile(path)  # noqa: S606
            else:
                from PyQt6.QtGui import QDesktopServices

                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        except Exception as exc:  # noqa: BLE001
            print("面板启动失败 %s: %r" % (path, exc), flush=True)

    def _shell_execute(self, name):
        """「::{CLSID}」这种 shell 路径 os.startfile 有时不认，直接交给 ShellExecute。

        默认动词按注册表来：自定义外壳项（比如 Arke 回收站）的默认动词是 0open，
        走它才会进 Arke，而不是弹出资源管理器的空文件夹。
        """
        import ctypes

        verb = desk_icons.shell_verb_default(name, "open")
        for tryVerb in (verb, "open"):
            try:
                rc = ctypes.WinDLL("shell32").ShellExecuteW(
                    None, str(tryVerb), str(name), None, None, 1
                )
                if int(rc) > 32:
                    return
            except Exception:
                pass
        os.startfile(str(name))  # noqa: S606

    def _reveal(self, path):
        try:
            if desk_icons.is_shell_path(path):
                return
            target = path if os.path.isdir(path) else os.path.dirname(path)
            subprocess.Popen(
                ["explorer", "/select,", path] if not os.path.isdir(path) else ["explorer", target]
            )
        except Exception:
            pass

    def _exec_menu(self, menu, pos):
        menu.setStyleSheet(self._menu_qss())
        self._menu_open = True
        try:
            menu.exec(pos)
        finally:
            self._menu_open = False

    def _tab_menu(self, pos, index=None):
        menu = self._tab_menu_widget(index)
        self._exec_menu(menu, pos)

    # ---------- 右键菜单
    def cell_menu(self, cell, pos):
        menu = self._cell_menu_widget(cell)
        self._exec_menu(menu, pos)

    def _cell_menu_widget(self, cell):
        menu = QMenu(self)
        menu.addAction("打开", lambda: self.launch(cell))
        for verb, label in self._cell_verbs(cell):
            menu.addAction(
                label, lambda v=verb, p=str(cell.path or ""): self._run_cell_verb(p, v)
            )
        menu.addAction("打开所在位置", lambda: self._reveal(cell.path))
        if self._moved_origin(cell.path):
            # 当初是「移动」搬进来的：给一个一键还回原位（原件回桌面，面板里撤掉）
            menu.addAction(
                "还回原来的位置", lambda checked=False, c=cell: self._restore_cell(c)
            )
        menu.addSeparator()
        menu.addAction("改个名字", lambda: self._rename(cell))
        menu.addAction(
            "换个图标…", lambda checked=False, c=cell: self._pick_cell_icon(c)
        )
        if self._custom_icon(cell.path):
            menu.addAction(
                "用回默认图标", lambda checked=False, c=cell: self._clear_cell_icon(c)
            )
        if cell.kind == "dock":
            menu.addAction("从下方移出", lambda: self._undock(cell))
        else:
            menu.addAction("固定到下方", lambda: self._to_dock(cell))
            # 第 1 页没有「上一页」、最后一页没有「下一页」，干脆不列这两项（列出来点不了更闹心）
            # 文案跟着目标标签页的名字走：那一页改过名，这里立刻显示新名字
            here = self._page_of(cell.path)
            pages = self._page_count()
            if here > 0:
                menu.addAction(
                    "移到「%s」" % self._page_title(here - 1),
                    lambda checked=False, c=cell: self._move_to_page(c, -1),
                )
            if here + 1 < pages:
                menu.addAction(
                    "移到「%s」" % self._page_title(here + 1),
                    lambda checked=False, c=cell: self._move_to_page(c, 1),
                )
        menu.addAction("从面板移出", lambda: self._hide_item(cell))
        if len(self._sel) > 1:
            menu.addSeparator()
            menu.addAction("把选中的 %d 项一起移出" % len(self._sel), self.delete_selected)
        menu.addSeparator()
        menu.addAction("刷新列表", self.reload)
        return menu

    def _cell_verbs(self, cell):
        """这个条目自己登记的动词，比如回收站的「全部还原 / 清空回收站」。"""
        path = str(cell.path or "")
        if not path:
            return []
        if desk_icons.is_shell_path(path):
            return desk_icons.shell_verbs(path)
        return desk_icons.file_verbs(path)

    def _run_cell_verb(self, path, verb):
        if not desk_icons.run_verb(path, verb):
            print("动词没跑起来 %s: %s" % (verb, path), flush=True)
            return
        # 清空 / 还原之后条目和图标都会变，缓一下再刷
        QTimer.singleShot(1500, self.reload)

    def _move_to_page(self, cell, delta=1):
        """把这一颗挪到相邻页（后面没有页就新开一页），挪完直接跟过去看它在哪。"""
        data = self._data()
        items = [str(p) for p in (data.get("items") or [])]
        path = str(cell.path or "")
        if path not in items:
            self._flash("这一项不在本页清单里")
            return False
        cur = self._page_of(path)
        target = cur + int(delta)
        if target < 0:
            self._flash("已经是第 1 页了")
            return False
        # 后面还没这页就当场开出来，别让"移过去"变成没反应
        data["pages"] = max(int(data.get("pages") or 0), target + 1)
        self._set_page_of(path, target)
        data["offsets"] = {
            k: v for k, v in (data.get("offsets") or {}).items() if str(k) != path
        }
        # 目标页上已经排满就再往后挤，别让两颗图标叠在一格里
        self._normalize_pages()
        self._save()
        self.clear_selection()
        self.reload()
        self.go_page(self._page_of(path))
        self._flash("已移到「%s」" % self._page_title(self._page_of(path)))
        return True

    def _move_next_page(self, cell):
        return self._move_to_page(cell, 1)

    # ---------- 标签页拖动换顺序
    def _move_page(self, src, dst):
        """把第 src 页整页搬到第 dst 位：这一页的图标、页名一起走，中间那些页各让一位。"""
        total = self._page_count()
        src = max(0, min(int(src), total - 1))
        dst = max(0, min(int(dst), total - 1))
        if src == dst or total <= 1:
            return False
        for key, value in list(self._page_map.items()):
            if value == src:
                self._page_map[key] = dst
            elif src < value <= dst:
                self._page_map[key] = value - 1
            elif dst <= value < src:
                self._page_map[key] = value + 1
        data = self._data()
        titles = data.get("page_titles")
        if isinstance(titles, dict) and titles:
            moved = {}
            for key, text in list(titles.items()):
                try:
                    pos = int(key)
                except Exception:
                    continue
                if pos == src:
                    pos = dst
                elif src < pos <= dst:
                    pos -= 1
                elif dst <= pos < src:
                    pos += 1
                moved[str(pos)] = text
            titles.clear()
            titles.update(moved)
        self._save()
        self.reload()
        self.go_page(dst)
        self._sync_shell_menu()
        self._flash("「%s」挪到了第 %d 位" % (self._page_title(dst), dst + 1))
        return True

    def _tab_marker_widget(self):
        if self._tab_marker is None:
            marker = QWidget(self.tab_bar)
            marker.setObjectName("desktabmark")
            try:
                color = self.skin().get("dot_on") or "#7ea8f0"
            except Exception:
                color = "#7ea8f0"
            if not isinstance(color, str):
                color = "#7ea8f0"
            marker.setStyleSheet("background:%s;border-radius:1px;" % color)
            marker.setFixedSize(3, 20)
            marker.hide()
            self._tab_marker = marker
        return self._tab_marker

    def _tab_drop_index(self, global_x):
        """鼠标横坐标落在哪两个标签之间 → 插入位置（0..页数）。"""
        tabs = self._tabs
        if not tabs:
            return 0
        for i, tab in enumerate(tabs):
            center_x = tab.mapToGlobal(QPoint(tab.width() // 2, 0)).x()
            if global_x < center_x:
                return i
        return len(tabs)

    def _tab_drag_begin(self, tab):
        self._tab_drag_to = int(tab.index)
        self._tab_marker_widget()

    def _tab_drag_move(self, tab, global_point):
        tabs = self._tabs
        if not tabs:
            return
        to = self._tab_drop_index(global_point.x())
        self._tab_drag_to = to
        marker = self._tab_marker_widget()
        if to < len(tabs):
            x = tabs[to].mapTo(self.tab_bar, QPoint(0, 0)).x() - 2
        else:
            last = tabs[-1]
            x = last.mapTo(self.tab_bar, QPoint(0, 0)).x() + last.width() + 1
        marker.move(max(0, x), 3)
        marker.show()
        marker.raise_()

    def _tab_drag_end(self, tab, global_point):
        if self._tab_marker is not None:
            try:
                self._tab_marker.hide()
            except RuntimeError:
                self._tab_marker = None
        to = self._tab_drop_index(global_point.x())
        self._tab_drag_to = None
        src = int(tab.index)
        dst = to if to <= src else to - 1
        if dst != src:
            self._move_page(src, dst)

    def _blank_menu(self, pos):
        menu = self._blank_menu_widget()
        self._exec_menu(menu, pos)

    def _blank_menu_widget(self):
        data = self._data()
        menu = QMenu(self)

        if self._sel:
            menu.addAction("全选本页", self.select_all_on_page)
            menu.addAction("删除选中的 %d 项" % len(self._sel), self.delete_selected)
            menu.addSeparator()

        sort_menu = menu.addMenu("自动排序")
        for key, text in (
            ("name", "名称"),
            ("size", "大小"),
            ("type", "项目类型"),
            ("date", "修改日期"),
        ):
            act = sort_menu.addAction(text)
            act.triggered.connect(lambda _=False, k=key: self._sort_by(k))

        view_menu = menu.addMenu("查看方式")
        for key, text in (("large", "大图标"), ("medium", "中等图标"), ("small", "小图标")):
            act = view_menu.addAction(text)
            act.setCheckable(True)
            act.setChecked(abs(self._icon_size() - DESK_VIEWS[key][2]) <= 1)
            act.triggered.connect(lambda _=False, k=key: self._set_view(k))
        view_menu.addSeparator()
        act = view_menu.addAction("自动排列图标")
        act.setCheckable(True)
        act.setChecked(self._auto_arrange())
        act.triggered.connect(lambda checked: self._set_auto_arrange(bool(checked)))
        act = view_menu.addAction("将图标与网格对齐")
        act.setCheckable(True)
        act.setChecked(self._align_grid())
        act.triggered.connect(lambda checked: self._set_align_grid(bool(checked)))

        menu.addSeparator()
        menu.addAction("重命名本页…", self._rename_page)
        menu.addAction("刷新列表", self.reload)
        menu.addAction("从桌面挑几个…", self._pick_from_desktop)
        menu.addAction("添加程序…", self._add_files)
        menu.addAction("添加文件夹…", self._add_folder)
        menu.addAction("打开桌面文件夹", self._open_desktop)
        icons_menu = menu.addMenu("桌面图标")
        for clsid, name in DESKTOP_VIRTUALS:
            act = icons_menu.addAction("放回桌面：%s" % name)
            act.triggered.connect(lambda _=False, c=clsid: desk_icons.set_desk_icon(c, True))
        icons_menu.addSeparator()
        icons_menu.addAction(
            "把四个都放回桌面",
            lambda: [desk_icons.set_desk_icon(c, True) for c in list(self.SHELL_DESK_ICONS)],
        )
        if data.get("hidden"):
            menu.addSeparator()
            menu.addAction("把移出的都放回来", self._restore_all)
        menu.addSeparator()
        menu.addAction("清理 shortcuts 里没用的快捷方式", self._sweep_shortcut_dir)
        return menu

    # ---------- 视图与排序
    def _set_view(self, key):
        data = self._data()
        if key in DESK_VIEWS:
            data["view"] = key
            data["icon_size"] = DESK_VIEWS[key][2]
            self._save()
            self._icons = {}
            self.reload()

    def _set_auto_arrange(self, value):
        data = self._data()
        if bool(data.get("auto_arrange", True)) != bool(value):
            data["auto_arrange"] = bool(value)
            self._save()
            self.reload()

    def _set_align_grid(self, value):
        data = self._data()
        if bool(data.get("align_grid", True)) != bool(value):
            data["align_grid"] = bool(value)
            if value:
                data["offsets"] = {}
            self._save()
            self.reload()

    def _sort_by(self, key):
        data = self._data()
        items = [str(p) for p in (data.get("items") or [])]

        def _stat(path):
            try:
                st = os.stat(path)
                return float(getattr(st, "st_size", 0.0)), float(getattr(st, "st_mtime", 0.0))
            except Exception:
                return 0.0, 0.0

        def sort_key(path):
            label = self._label_for(path)
            if key == "size":
                size, _mtime = _stat(path)
                return (-size, label.lower())
            if key == "type":
                ext = os.path.splitext(path)[1].lower()
                return (ext, label.lower())
            if key == "date":
                _size, mtime = _stat(path)
                return (-mtime, label.lower())
            return (label.lower(),)

        items.sort(key=sort_key)
        data["items"] = items
        data["offsets"] = {}
        self._save()
        self._page = 0
        self.reload()

    def _with_dialog(self, worker):
        """弹系统对话框前先把「总在最上层」让出去，不然框被面板压住、看着像卡死。"""
        had_top = bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        if had_top:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
            self.show()
        self._dialog_open = True
        try:
            return worker()
        finally:
            self._dialog_open = False
            if had_top:
                self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
                self.show()
                self.raise_()

    # ---------- 增删
    def _rename(self, cell):
        data = self._data()
        base = os.path.basename(cell.path.rstrip("\\/"))
        stem = os.path.splitext(base)[0]
        text, ok = self._with_dialog(lambda: self._ask_cell_name(cell, stem))
        if not ok:
            return
        text = normalize_label(text)
        names = data["names"]
        flat = text.replace("\n", "")
        if not flat or flat in (base, stem):
            names.pop(cell.path, None)
        else:
            names[cell.path] = text
        self._save()
        self._icons = {}
        self.reload()

    def _pick_cell_icon(self, cell):
        """给这一颗挑一张图标（.ico/.png/.bmp/.jpg，或者带图标的 exe/dll）。"""
        path = str(cell.path or "")
        if not path:
            return
        current = self._custom_icon(path)
        start = os.path.dirname(current) if current else (
            os.path.dirname(path) if os.path.isdir(os.path.dirname(path)) else ""
        )
        picked = self._with_dialog(
            lambda: QFileDialog.getOpenFileName(
                self,
                "给「%s」挑个图标" % (self._label_for(path) or os.path.basename(path.rstrip("\\/"))),
                start,
                "图标文件 (*.ico *.png *.bmp *.jpg *.jpeg *.exe *.dll *.icl);;所有文件 (*.*)",
            )
        )
        if not picked:
            return
        file = str(picked[0] if isinstance(picked, (tuple, list)) else picked or "").strip()
        if not file:
            return
        if not os.path.isfile(file):
            self._flash("这个文件打不开")
            return
        icon = desk_icons.load_icon_file(file, 256)
        if icon is None or icon.isNull():
            self._flash("这个文件里没有能用的图标")
            return
        icons = self._data()["icons"]
        icons[path] = file
        self._save()
        self._icons.pop(path, None)
        self.reload()
        self._flash("图标已换")

    def _clear_cell_icon(self, cell):
        """把这一颗换回它自己的图标。"""
        path = str(cell.path or "")
        icons = self._data().get("icons")
        if not isinstance(icons, dict) or path not in icons:
            self._flash("这一颗没换过图标")
            return
        icons.pop(path, None)
        self._save()
        self._icons.pop(path, None)
        self.reload()
        self._flash("已换回默认图标")

    def _ask_cell_name(self, cell, stem):
        """改名窗口：多行输入、输入即居中，光标在末尾，Ctrl+回车或「确定」提交。

        走独立顶层对话框（先设模态再设窗口标志，反了置顶会被抹掉），
        `_with_dialog` 会先把面板的「总在最上层」让出来，免得框被面板压住。
        """
        dlg, edit = self._build_name_dialog(cell, stem)
        dlg.adjustSize()
        g = self.frameGeometry()
        dlg.move(
            g.center().x() - dlg.width() // 2,
            g.center().y() - dlg.height() // 2,
        )
        edit.setFocus()
        cur = edit.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.End)
        edit.setTextCursor(cur)
        rc = dlg.exec()
        text = "" if rc == 2 else edit.toPlainText()
        ok = rc in (1, 2)
        dlg.deleteLater()
        return text, ok

    def _build_name_dialog(self, cell, stem):
        """搭出改名窗口本体（不点开）：返回 (对话框, 输入框)，方便自检直接看控件。"""
        dlg = QDialog(self)
        dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
        dlg.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        dlg.setWindowTitle("改个名字")
        dlg.setMinimumWidth(380)
        pal = self.skin()

        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(8)

        tip = QLabel("按回车可以分成几行，面板上会多行居中显示（格子小的时候能放下两行）。", dlg)
        tip.setWordWrap(True)
        lay.addWidget(tip)

        edit = QTextEdit(dlg)
        edit.setAcceptRichText(False)
        edit.setFixedHeight(84)
        edit.setPlainText(str(cell.name or stem))
        edit.setStyleSheet(
            "QTextEdit{background:%s;color:%s;border:1px solid %s;border-radius:8px;"
            "padding:6px;font-size:14px;}" % (pal["edit_bg"], pal["text"], pal["menu_border"])
        )
        opt = edit.document().defaultTextOption()
        opt.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        edit.document().setDefaultTextOption(opt)
        edit.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        edit.selectAll()
        lay.addWidget(edit)

        row = QHBoxLayout()
        row.setSpacing(8)
        btn_default = QPushButton("用默认名字", dlg)
        btn_cancel = QPushButton("取消", dlg)
        btn_ok = QPushButton("确定", dlg)
        btn_ok.setDefault(True)
        row.addWidget(btn_default)
        row.addStretch(1)
        row.addWidget(btn_cancel)
        row.addWidget(btn_ok)
        lay.addLayout(row)

        btn_ok.clicked.connect(lambda: dlg.done(1))
        btn_cancel.clicked.connect(lambda: dlg.reject())
        btn_default.clicked.connect(lambda: dlg.done(2))

        for seq in ("Ctrl+Return", "Ctrl+Enter"):
            sc = QShortcut(QKeySequence(seq), dlg)
            sc.activated.connect(lambda: dlg.done(1))
        dlg._name_edit = edit
        return dlg, edit

    def _moved_origin(self, path) -> str:
        """这一项是不是当初「移动」搬进来的？是就返回它原来的位置，否则空串。"""
        path = str(path or "")
        if not path or desk_icons.is_shell_path(path):
            return ""
        try:
            return str(desk_dnd.load_moved().get(path) or "")
        except Exception:  # noqa: BLE001
            return ""

    def _restore_cell(self, cell):
        """把搬进来的这一项还回原来的位置（桌面上那份就回来了），面板里同时撤掉。"""
        path = str(cell.path or "")
        back = desk_dnd.restore_moved(path)
        if not back:
            self._flash("这一项不是搬进来的，还不了")
            return
        data = self._data()
        data["items"] = [p for p in (data.get("items") or []) if str(p) != path]
        data["dock"] = [p for p in (data.get("dock") or []) if str(p) != path]
        data["hidden"] = [p for p in (data.get("hidden") or []) if str(p) != path]
        (data.get("offsets") or {}).pop(path, None)
        pages = data.get("item_pages")
        if isinstance(pages, dict):
            pages.pop(path.lower(), None)
        self._save()
        self.clear_selection()
        self.reload()
        self._flash("已还回 %s" % (os.path.dirname(back) or back))

    def _recycle_own_shortcut(self, path):
        """从面板撤下来的东西：当初自动建在 shortcuts 里的快捷方式一并丢进回收站。

        留着的后果就是 shortcuts 越攒越多——用户压根不会去自己清那个目录。
        丢的是回收站（能恢复），并且还被别的格子 / 板子用着的绝不删。
        """
        path = str(path or "")
        if not path or not os.path.isfile(path):
            return False
        base = self._shortcut_home()
        try:
            here = os.path.normcase(os.path.abspath(path))
            root = os.path.normcase(os.path.abspath(base))
            if os.path.commonpath([here, root]) != root or here == root:
                return False
        except ValueError:
            return False
        if self._shortcut_still_used(path):
            return False
        return desk_dnd.recycle(path)

    def _shortcut_still_used(self, path):
        """这个文件还被面板 / 底排 / 某块板子引用着吗（hidden 不算，那是「已经撤下来」的意思）。"""
        key = os.path.normcase(str(path))
        data = self._data()
        for group in ("items", "dock"):
            for item in data.get(group) or []:
                if os.path.normcase(str(item)) == key:
                    return True
        for win in self.cfg.get("windows") or []:
            if not isinstance(win, dict):
                continue
            for entry in win.get("items") or []:
                value = entry.get("path") if isinstance(entry, dict) else entry
                if value and os.path.normcase(str(value)) == key:
                    return True
        return self._other_panel_uses(path)

    def _other_panel_uses(self, path):
        """别的面板（主面板 / 其它副本）还引用着这个文件吗。

        副本各有一块面板、各自的 shortcuts 子目录，但用户完全可能把同一个
        快捷方式放到两块面板上：清自己那摊时绝不能把人家还在用的删掉。
        """
        key = os.path.normcase(str(path))

        def _hit(data):
            if not isinstance(data, dict):
                return False
            for group in ("items", "dock"):
                for item in data.get(group) or []:
                    if os.path.normcase(str(item)) == key:
                        return True
            for win in data.get("windows") or []:
                if not isinstance(win, dict):
                    continue
                for entry in win.get("items") or []:
                    value = entry.get("path") if isinstance(entry, dict) else entry
                    if value and os.path.normcase(str(value)) == key:
                        return True
            return False

        root = getattr(self, "_root_cfg", None)
        if isinstance(root, dict) and root is not self.cfg and _hit(root):
            return True
        try:
            from desk_config import MAX_PANELS, load_panel
        except Exception:
            return False
        for index in range(1, MAX_PANELS):
            if index == getattr(self, "panel_index", 0):
                continue
            try:
                if _hit(load_panel(index)):
                    return True
            except Exception:
                continue
        return False

    def _sweep_shortcut_dir(self, quiet=False):
        """扫一遍这块面板的快捷方式目录：没人引用的全丢回收站，返回清掉几个。"""
        base = self._shortcut_home()
        if not base or not os.path.isdir(base):
            if not quiet:
                self._flash("没有 shortcuts 目录，没什么可清的")
            return 0
        removed = 0
        for name in list(os.listdir(base)):
            if not name.lower().endswith((".lnk", ".url")):
                continue
            full = os.path.join(base, name)
            if not os.path.isfile(full):
                continue
            if self._shortcut_still_used(full):
                continue
            if desk_dnd.recycle(full):
                removed += 1
        if not quiet:
            self._flash(
                "清掉 %d 个没人用的快捷方式（都在回收站）" % removed
                if removed
                else "shortcuts 里没有多余的快捷方式"
            )
        return removed

    def _hide_item(self, cell):
        data = self._data()
        path = cell.path
        data["items"] = [p for p in (data.get("items") or []) if str(p) != path]
        data["dock"] = [p for p in (data.get("dock") or []) if str(p) != path]
        if path not in data["hidden"]:
            data["hidden"].append(path)
        (data.get("offsets") or {}).pop(path, None)
        # 自动建在 shortcuts 里的那份快捷方式跟着走人（进回收站），否则那里越攒越多
        cleaned = self._recycle_own_shortcut(path)
        self._save()
        self.reload()
        if cleaned:
            self._flash("已移出，shortcuts 里那份快捷方式也丢进回收站了")

    def _to_dock(self, cell):
        data = self._data()
        path = cell.path
        dock = [str(p) for p in (data.get("dock") or [])]
        if path in dock:
            return
        data["items"] = [p for p in (data.get("items") or []) if str(p) != path]
        dock.append(path)
        data["dock"] = dock
        self._save()
        self.reload()

    def _undock(self, cell):
        data = self._data()
        path = cell.path
        data["dock"] = [p for p in (data.get("dock") or []) if str(p) != path]
        items = [str(p) for p in (data.get("items") or [])]
        page_paths = [p for p in items if self._page_of(p) == self._page]
        if path not in items:
            page_paths.insert(0, path)
            self._set_page_of(path, self._page)
        items = self._merge_page(self._page, page_paths, items)
        data["items"] = items
        self._save()
        self.reload()

    def _restore_all(self):
        data = self._data()
        hidden = [str(p) for p in (data.get("hidden") or [])]
        items = [str(p) for p in (data.get("items") or [])]
        page_paths = [p for p in items if self._page_of(p) == self._page]
        for path in hidden:
            if os.path.exists(path) and path not in items:
                items.append(path)
                page_paths.append(path)
                # 找回来的东西落在当前这一页，不塞回第 1 页
                self._set_page_of(path, self._page)
        items = self._merge_page(self._page, page_paths, items)
        data["items"] = items
        data["hidden"] = []
        self._save()
        self.reload()

    def _add_files(self):
        files, _ = self._with_dialog(
            lambda: QFileDialog.getOpenFileNames(
                self,
                "挑几个程序或快捷方式",
                "",
                "程序与快捷方式 (*.exe *.bat *.cmd *.lnk *.url);;所有文件 (*.*)",
            )
        )
        self._add_paths(files)

    def _add_folder(self):
        folder = self._with_dialog(lambda: QFileDialog.getExistingDirectory(self, "挑一个文件夹"))
        if folder:
            self._add_paths([folder])

    def _add_paths(self, paths):
        if not paths:
            return
        data = self._data()
        items = [str(p) for p in (data.get("items") or [])]
        dock = [str(p) for p in (data.get("dock") or [])]
        page_paths = [p for p in items if self._page_of(p) == self._page]
        for path in paths:
            path = str(path)
            if not path or path in items or path in dock:
                continue
            items.append(path)
            page_paths.append(path)
            # 加进当前这一页，别顺着全局顺序掉回第 1 页
            self._set_page_of(path, self._page)
        items = self._merge_page(self._page, page_paths, items)
        data["items"] = items
        if len(page_paths) > self._per:
            self._items = [{"path": str(p), "name": self._label_for(str(p))} for p in items]
            self._normalize_pages()
        data["hidden"] = [p for p in (data.get("hidden") or []) if str(p) not in items]
        self._save()
        self.reload()

    # ---------- 从资源管理器右键菜单进来（复制到 / 移动到 ▸ 某页）
    def add_from_explorer(self, op, page, paths):
        """把「复制到捷易理 ▸ 某页」「移动到捷易理 ▸ 某页」点中的东西登记到那一页。

        复制：快捷方式在 shortcuts 里复制一份；程序/文件夹建 .lnk；普通文件直接引用原路径。
        移动：快捷方式真的搬进 shortcuts（桌面那份就没了）；程序/文件夹/普通文件都只建 .lnk，
              原件留在原处（面板里只放快捷方式，也绝不搬走用户的 exe）。
              已经在面板上的那项只把页号挪过去，不再另存一份。
        添加（add）：跟复制一样，只是右键菜单里给普通文件用的那个入口。
        返回 (新加几个, 挪页几个, 没搬动几个)。
        """
        op = "move" if str(op) == "move" else "copy"
        want = []
        for raw in (paths or []):
            path = str(raw).strip()
            if not path or path.startswith("%"):
                continue                      # %* 这种没被 shell 换掉的占位符，直接丢
            if not (os.path.exists(path) or desk_icons.is_shell_path(path)):
                continue                      # 已经不在了的不登记，免得面板里留空壳
            want.append(path)
        if not want:
            return 0, 0, 0
        # 目标页照单接：页号是菜单里生成好的，就算比现在的页数大也只是把页数撑上去，
        # 绝不悄悄夹到最后一页（那样点「复制到第 3 页」会落到别的页上）
        page = max(0, min(int(page or 0), 199))
        data = self._data()
        data["pages"] = max(int(data.get("pages") or 0), page + 1)
        items = [str(p) for p in (data.get("items") or [])]
        dock = [str(p) for p in (data.get("dock") or [])]
        fresh = [p for p in want if p not in items]
        moved_page = 0
        if op == "move":
            # 已经在面板上的不搬文件，只换页
            for path in want:
                if path in items and self._page_of(path) != page:
                    self._set_page_of(path, page)
                    moved_page += 1
        # 移动模式下只有快捷方式真搬（那是"移动"的本意）；程序、文件夹、文档、图片…
        # 一律先建个快捷方式进 shortcuts，原件留在原处——面板里不该出现裸文件，
        # 更不能因为菜单把 lnk 解析成目标 exe 就真把用户的 exe 搬走。
        shortcut_ext = (".lnk", ".url")
        extra_lnks = []
        stage_now = list(fresh)
        if op == "move":
            for path in list(fresh):
                ext = os.path.splitext(path)[1].lower()
                if ext in shortcut_ext:
                    continue                      # 快捷方式交给 stage_drop 自己搬
                made = desk_dnd.make_shortcut(path, self._shortcut_home())
                if made and made not in items and made not in dock:
                    stage_now.remove(path)
                    extra_lnks.append(made)
        staged = (
            desk_dnd.stage_drop(
                stage_now, ask=op, confirm=False, home=self._shortcut_home()
            )
            if stage_now
            else []
        )
        staged.extend(extra_lnks)
        added = 0
        failed = 0
        for path in staged:
            path = str(path or "")
            if not path:
                continue
            if op == "move" and path in fresh:
                # stage_drop 原样返回原路径 = 没搬动（被占用之类），别假装登记成功
                failed += 1
                continue
            if path in items or path in dock:
                if path in items and self._page_of(path) != page:
                    self._set_page_of(path, page)
                    moved_page += 1
                continue
            items.append(path)
            self._set_page_of(path, page)
            added += 1
        if not added and not moved_page:
            return 0, moved_page, failed
        page_paths = [p for p in items if self._page_of(p) == page]
        data["items"] = self._merge_page(page, page_paths, items)
        data["hidden"] = [p for p in (data.get("hidden") or []) if str(p) not in data["items"]]
        if len(page_paths) > self._per:
            # 这一页塞不下了：超出来的按老规矩往后挤到有空位的页
            self._items = [{"path": str(p), "name": self._label_for(str(p))}
                           for p in data["items"]]
            self._normalize_pages()
            data["items"] = self._merge_page(
                page, [p for p in data["items"] if self._page_of(p) == page], data["items"]
            )
        self._save()
        self.reload()
        self.go_page(page)
        return added, moved_page, failed

    # ---------- 从资源管理器拖快捷方式进来
    def _drop_paths(self, mime):
        return desk_dnd.drop_paths(mime)

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        paths = self._drop_paths(mime)
        if desk_dnd._debug_on():
            desk_dnd.dnd_raw(b"", note="enter formats=%s paths=%s" % (list(mime.formats()), paths))
        if paths or mime.hasUrls() or mime.hasFormat(self.SHELL_CIDA):
            self._drag_in = True
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self._drag_in = True
        self.dragEnterEvent(event)

    def dragLeaveEvent(self, event):
        self._drag_in = False
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        paths = self._drop_paths(event.mimeData())
        if not paths:
            self._drag_in = False
            event.ignore()
            return
        # 不能在 dropEvent 里同步弹「复制还是移动」：拖放循环这时还没把鼠标抬起
        # 那一下消化完，QMenu.exec() 会立刻被打断返回 None，看起来就像"没问"。
        # 先收下地址，等拖放彻底结束再问。
        self._pending_drop = (paths, event.position().toPoint())
        self._drag_in = True           # 问话期间保持"正在拖入"，别被点外面收起
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        QTimer.singleShot(220, self._finish_drop_ask)

    def _finish_drop_ask(self):
        pend = self._pending_drop
        self._pending_drop = None
        if not pend:
            self._drag_in = False
            return
        paths, pos = pend
        try:
            self._drop_external(paths, pos)
        finally:
            self._drag_in = False

    def _drop_external(self, paths, pos, ask=None):
        """拖进来的东西：落在底排就进固定栏，落在网格就插到松手那一格。"""
        data = self._data()
        items = [str(p) for p in (data.get("items") or [])]
        dock = [str(p) for p in (data.get("dock") or [])]
        hidden = [str(p) for p in (data.get("hidden") or [])]
        staged = desk_dnd.stage_drop(
            paths, ask, self, self.mapToGlobal(pos), home=self._shortcut_home()
        )
        if not staged:
            return 0
        fresh = [p for p in staged if p not in items and p not in dock]
        if not fresh:
            revived = [p for p in staged if p in hidden]
            if not revived:
                return 0
            data["hidden"] = [p for p in hidden if p not in revived]
            self._save()
            self.reload()
            return len(revived)
        dock_box = QRect(self.dock_area.mapTo(self, QPoint(0, 0)), self.dock_area.size())
        if dock_box.contains(pos):
            dock.extend(fresh)
            data["dock"] = dock
        else:
            per = max(1, self._cols * self._rows)
            local = self.page_area.mapFrom(self, pos)
            step_x = self._vw + self._gx
            step_y = self._vh + self._gy
            col = max(0, min(self._cols - 1, local.x() // step_x if step_x else 0))
            row = max(0, min(self._rows - 1, local.y() // step_y if step_y else 0))
            # 松手在第几页，就落在第几页：页号写在图标身上，不再靠"第几个"推算
            page = self._page
            page_paths = [p for p in items if self._page_of(p) == page]
            slot = max(0, min(row * self._cols + col, len(page_paths)))
            page_paths[slot:slot] = list(fresh)
            for path in fresh:
                self._set_page_of(path, page)
            items = self._merge_page(page, page_paths, items)
            data["items"] = items
            overflow = len(page_paths) - per
            if overflow > 0:
                # 这一页装不下：多出来的按顺序挤到后面几页去
                self._items = [
                    {"path": str(p), "name": self._label_for(str(p))} for p in items
                ]
                self._normalize_pages()
                items = self._merge_page(
                    page,
                    [it["path"] for it in self._items if self._page_of(it["path"]) == page],
                    items,
                )
                data["items"] = items
                self._flash("这一页满了，多出的 %d 个放到后面了" % overflow)
        data["hidden"] = [p for p in hidden if p not in fresh]
        self._save()
        self.reload()
        self._flash("已放进来 %d 个" % len(fresh))
        return len(fresh)

    def _flash(self, text, msec=1100):
        """松手后给一句轻提示，过一会儿自己消失。"""
        if self._flash_lbl is None:
            self._flash_lbl = QLabel("", self)
            self._flash_lbl.setObjectName("deskflash")
            self._flash_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._flash_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._flash_lbl.setText(text)
        self._flash_lbl.adjustSize()
        w = self._flash_lbl.width() + 6
        h = self._flash_lbl.height() + 2
        self._flash_lbl.setGeometry((self.width() - w) // 2, self.height() - h - 14, w, h)
        self._flash_lbl.show()
        self._flash_lbl.raise_()
        QTimer.singleShot(msec, self._flash_lbl.hide)

    def _pick_from_desktop(self):
        """从桌面上还没上面板的东西里挑，一次可以选好几个。"""
        data = self._data()
        have = {str(p).lower() for p in (data.get("items") or [])}
        have |= {str(p).lower() for p in (data.get("dock") or [])}
        candidates = []
        # 先放桌面那几个虚拟项（此电脑/回收站/网络/控制面板），它们不是文件
        for clsid, name in DESKTOP_VIRTUALS:
            shell_path = "::%s" % clsid
            if shell_path.lower() in have:
                continue
            candidates.append(shell_path)
        candidates += [p for p in self._scan() if p.lower() not in have]
        if not candidates:
            self._with_dialog(
                lambda: QInputDialog.information(self, "从桌面挑", "桌面上的东西都已经在面板上了。")
            )
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("从桌面挑几个")
        dlg.resize(420, 460)
        lay = QVBoxLayout(dlg)
        tip = QLabel(
            "想加的打勾，勾几个就加几个，顺序按你现在看到的排。\n"
            "最上面四个是桌面上的「此电脑 / 回收站 / 网络 / 控制面板」，它们不是文件，"
            "从桌面拖不进来时在这里勾就行。"
        )
        tip.setWordWrap(True)
        lay.addWidget(tip)
        tools = QHBoxLayout()
        tools.addWidget(QLabel(""))  # 占位，让按钮靠右
        tools.addStretch(1)
        pick_all = QPushButton("全选")
        pick_none = QPushButton("全不选")
        tools.addWidget(pick_all)
        tools.addWidget(pick_none)
        lay.addLayout(tools)
        listing = QListWidget(dlg)
        listing.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        for path in candidates:
            item = QListWidgetItem(self._label_for(path))
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            # 每行一个勾选框：不按 Ctrl 也能挑好几个
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            listing.addItem(item)

        def _check_all(state):
            for row in range(listing.count()):
                listing.item(row).setCheckState(state)

        pick_all.clicked.connect(lambda: _check_all(Qt.CheckState.Checked))
        pick_none.clicked.connect(lambda: _check_all(Qt.CheckState.Unchecked))
        lay.addWidget(listing)
        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dlg
        )
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        lay.addWidget(box)
        if self._with_dialog(dlg.exec) != QDialog.DialogCode.Accepted:
            return
        picked = [
            listing.item(row).data(Qt.ItemDataRole.UserRole)
            for row in range(listing.count())
            if listing.item(row).checkState() == Qt.CheckState.Checked
        ]
        if not picked:  # 没打勾但点了行的，也算选中
            picked = [it.data(Qt.ItemDataRole.UserRole) for it in listing.selectedItems()]
        self._add_paths(picked)

    def _open_desktop(self):
        dirs = self._desktop_dirs()
        if dirs:
            self._open(dirs[0])

    # ---------- 摆放与显示
    def _place_above_pin(self) -> bool:
        """任务栏那枚小方块在哪儿，面板就弹在它正上方（用户要求：图标在哪，窗就在哪上方）。

        小方块没开 / 没露出来就返回 False，还是按记忆里的位置弹。
        """
        provider = getattr(self, "pin_rect_provider", None)
        if provider is None:
            return False
        try:
            rect = provider()
        except Exception:
            rect = None
        if rect is None or rect.isEmpty():
            return False
        x = rect.center().x() - self.width() // 2
        y = rect.top() - self.height() - 8     # 底边离任务栏留 8px，别贴死
        self._move_clamped(x, y)
        return True

    def _restore_position(self):
        """位置按上次记的恢复，越界就夹回当前屏幕可用区域。"""
        self._fit_window()
        screen = QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else QRect(0, 0, 1280, 800)
        raw = self.cfg.get("win_pos")
        if isinstance(raw, list) and len(raw) == 2:
            try:
                x, y = int(raw[0]), int(raw[1])
            except Exception:
                x = area.center().x() - self.width() // 2
                y = area.bottom() - self.height() - 40
        else:
            # 第一次打开：贴屏幕底部居中（原来贴着「面板」按钮弹出，独立版没有那颗按钮）
            x = area.center().x() - self.width() // 2
            y = area.bottom() - self.height() - 40
        self._move_clamped(x, y)

    def _move_clamped(self, x, y):
        anchor = QPoint(int(x) + self.width() // 2, int(y) + self.height() // 2)
        screen = QGuiApplication.screenAt(anchor) or QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left() + 4, min(int(x), area.right() - self.width() - 4))
            y = max(area.top() + 4, min(int(y), area.bottom() - self.height() - 4))
        self.move(int(x), int(y))

    def _save_pos_debounced(self):
        if not self._pos_timer.isActive():
            self._pos_timer.start()

    def _flush_pos(self):
        point = self.pos()
        self.cfg["win_pos"] = [int(point.x()), int(point.y())]
        self._save()

    # ---------- 拖窗口（独立版新增）
    def _win_drag_begin(self, gpos):
        self._win_drag = [QPoint(gpos), QPoint(self.pos())]

    def _win_drag_move(self, gpos):
        if not self._win_drag:
            return
        start, origin = self._win_drag
        delta = gpos - start
        self.move(origin + delta)

    def _win_drag_end(self):
        if not self._win_drag:
            return
        self._win_drag = None
        self._move_clamped(self.x(), self.y())
        self._save_pos_debounced()

    def mousePressEvent(self, event):
        # 窗口最外圈那 12px 边距：按住能挪；按在左上 / 右上角那两条边上就是拉行列
        if event.button() == Qt.MouseButton.LeftButton:
            zone = self._corner_zone(event.position().toPoint())
            if zone:
                self._edge_cursor(zone)      # 按下就立刻定成斜向双箭头，别等移动
                self._resize_begin(event.globalPosition().toPoint(), zone)
                event.accept()
                return
            self._win_drag_begin(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._resize is not None:
            self._resize_move(event.globalPosition().toPoint())
            event.accept()
            return
        if self._win_drag is not None:
            self._win_drag_move(event.globalPosition().toPoint())
            event.accept()
            return
        # 贴着上边 / 侧边走的时候给个「能拉」的斜向鼠标，摸着就有反馈
        self._edge_cursor(self._corner_zone(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._resize is not None:
            self._resize_end()
            event.accept()
            return
        if self._win_drag is not None:
            self._win_drag_end()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # ---------- 点面板外面自动收起来
    def _lbutton_down(self) -> bool:
        try:
            import ctypes

            return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        except Exception:
            return False

    def _pin_boxes(self) -> list:
        """任务栏上所有小方块（主按钮 + 副本）的矩形；主程序挂的是列表，老的单枚也认。"""
        boxes = []
        for name in ("pin_rects_provider", "pin_rect_provider"):
            provider = getattr(self, name, None)
            if provider is None:
                continue
            try:
                got = provider()
            except Exception:
                continue
            if got is None:
                continue
            if isinstance(got, (list, tuple)):
                boxes.extend([box for box in got if box is not None])
            else:
                boxes.append(got)
        return boxes

    def _own_rects(self) -> list:
        """算「自己人」的范围：面板本体 + 任务栏上那几枚小方块（点它应该走开关，不算点外面）。"""
        rects = []
        try:
            rects.append(self.frameGeometry())
        except Exception:
            pass
        rects.extend(self._pin_boxes())
        return rects

    def _point_inside_any(self, pos) -> bool:
        for box in self._own_rects():
            try:
                if box.contains(pos):
                    return True
            except Exception:
                continue
        return False

    def _can_close_on_outside(self) -> bool:
        """菜单/对话框/拖行列/拖放/框选/改名，正在干这些的时候别收。"""
        if any((self._menu_open, self._dialog_open, self._band_active,
                self._title_editing, self._drag_in)) or self._resize is not None:
            return False
        if getattr(self, "_drag_out", False):
            return False                     # 正往桌面拖图标，别在半路上把面板收起
        try:
            from PyQt6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is not None and (app.activePopupWidget() or app.activeModalWidget()):
                return False
        except Exception:
            pass
        return True

    def _outside_close(self) -> None:
        # 记一笔：刚才是「点外面」收起的。托盘那一下点击也会被判成点外面，
        # 紧跟着的托盘 toggle 要跳过，否则点了托盘反而把面板又打开
        self._out_closed_at = time.monotonic()
        self.hide()

    def closed_by_outside(self, within: float = 0.45) -> bool:
        try:
            return (time.monotonic() - float(getattr(self, "_out_closed_at", 0.0))) < within
        except Exception:
            return False

    def _poll_outside_press(self) -> None:
        self._outside_tick(self._lbutton_down(), QCursor.pos())

    def _outside_tick(self, pressed: bool, pos) -> None:
        """一次按键判定：外面「点一下」（按下+松开、中途没怎么移动）才收起。

        光是按住不放（在桌面/资源管理器上拖图标、拖窗口）不算，拖完松开也不收 ——
        否则一按下去面板就没了，正在拖的东西也没法往面板里放。
        """
        if not self.isVisible():
            self._mouse_down = bool(pressed)
            self._press_dragged = False
            self._press_close_ok = False
            return
        if pressed:
            if not self._mouse_down:
                self._mouse_down = True
                self._press_pos = QPoint(pos)
                self._press_ok = self._point_inside_any(pos)
                self._press_dragged = False
                self._press_close_ok = (not self._press_ok) and self._can_close_on_outside()
            elif self._press_close_ok and not self._press_dragged:
                # 一直按着：挪过系统拖动阈值就当成拖动，松开也不收
                try:
                    moved = (QPoint(pos) - self._press_pos).manhattanLength()
                except Exception:
                    moved = 0
                if moved >= QApplication.startDragDistance():
                    self._press_dragged = True
            return
        if not pressed and self._mouse_down:
            self._mouse_down = False
            self._press_ok = True
            if self._press_close_ok and not self._press_dragged \
                    and self._can_close_on_outside():
                self._outside_close()
            self._press_dragged = False
            self._press_close_ok = False

    def toggle(self):
        if self.isVisible():
            self.hide()
            return
        self.reload()
        self._fit_window()
        # 小方块在任务栏上时，弹在它正上方；没开小方块就按记的位置
        if not self._place_above_pin():
            self._move_clamped(self.x(), self.y())
        self._refresh_glass()          # 抓玻璃底必须在 show 之前，不然把自己也抓进去
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self._edge_timer.start()
        self._outside_timer.start()

    def show_desk(self):
        if not self.isVisible():
            self.toggle()

    def prewarm(self):
        """开机后先把「第一次开面板」要走的冷路走一遍，别等用户点那一下。

        以前第一次点任务栏小方块要卡四五秒：面板构造时每个快捷方式都起一个 PowerShell
        读目标（已改成进程内读，现在整个构造 0.2 秒）。剩下的冷开销是屏幕抓取这条系统
        路径第一次走要三百多毫秒，外加第一帧绘制把图标缩放/文字排版跑热。
        这里趁用户还在开机、面板没露脸的时候先跑一遍，之后第一次点就只剩十几毫秒的重排。
        """
        try:
            self.reload()
            self._refresh_glass()        # 屏幕抓取 + 糊化：第一次走系统路径最慢
            size = self.size()
            if size.width() > 8 and size.height() > 8:
                pix = QPixmap(size)
                pix.fill(Qt.GlobalColor.transparent)
                self.render(pix)         # 第一帧绘制（图标缩放、文字排版）也先热一遍
        except Exception:
            pass

    def hideEvent(self, event):
        super().hideEvent(event)
        # 拖行列拖到一半被收起（点托盘/按快捷键）时别把虚拟框留在屏幕上
        self._resize = None
        self._resize_target = None
        self._edge_timer.stop()
        self._outside_timer.stop()
        if self._grid_preview is not None:
            self._grid_preview.hide()
        self._edge_cursor(None)
        self._flush_pos()

    def enterEvent(self, event):
        # 刚移进来时常常只有 Enter、没紧跟 MouseMove，这里先按光标位置定一次
        self._edge_cursor(self._corner_zone(self.mapFromGlobal(QCursor.pos())))
        super().enterEvent(event)

    def leaveEvent(self, event):
        # 鼠标离开窗口就还原光标，别让 override 的斜箭头跟到桌面上去
        self._edge_cursor(None)
        super().leaveEvent(event)

    def event(self, ev):
        if ev.type() == QEvent.Type.WindowDeactivate:
            QTimer.singleShot(150, self._maybe_autohide)
        return super().event(ev)

    def _left_button_down(self):
        """问系统要真实状态：从桌面按下去拖的时候，Qt 根本没收到那次按下。"""
        try:
            import ctypes

            return bool(ctypes.WinDLL("user32").GetAsyncKeyState(0x01) & 0x8000)
        except Exception:
            return bool(QApplication.mouseButtons() & Qt.MouseButton.LeftButton)

    def _over_shell(self, pos=None):
        """鼠标底下是不是桌面 / 资源管理器窗口——那种地方点一下很可能是要去拖图标。"""
        try:
            import ctypes
            from ctypes import wintypes

            u32 = ctypes.WinDLL("user32", use_last_error=True)
            u32.WindowFromPoint.restype = wintypes.HWND
            u32.WindowFromPoint.argtypes = [wintypes.POINT]
            u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            u32.GetParent.argtypes = [wintypes.HWND]
            u32.GetParent.restype = wintypes.HWND
            spot = wintypes.POINT(0, 0)
            if u32.GetCursorPos(ctypes.byref(spot)):
                hit = u32.WindowFromPoint(spot)
            elif pos is not None:
                hit = u32.WindowFromPoint(wintypes.POINT(int(pos.x()), int(pos.y())))
            else:
                return False
            want = {
                "Progman",
                "WorkerW",
                "SHELLDLL_DefView",
                "SysListView32",
                "CabinetWClass",
                "ExploreWClass",
            }
            node = hit
            while node:
                buf = ctypes.create_unicode_buffer(256)
                u32.GetClassNameW(node, buf, 256)
                if buf.value in want:
                    return True
                node = u32.GetParent(node)
        except Exception:
            return False
        return False

    def _maybe_autohide(self):
        # 点菜单或者点面板自己身上不算离开
        if not self.isVisible() or self._menu_open or self._drag_cell is not None:
            return
        if self._title_editing or self._dialog_open or self._win_drag is not None:
            return
        if QApplication.activePopupWidget() is not None:
            return
        if QApplication.activeModalWidget() is not None:
            return
        # 左键按着多半是在拖快捷方式，先别收，拖进来再判断
        if self._drag_in or self._left_button_down():
            QTimer.singleShot(300, self._maybe_autohide)
            return
        cursor = QCursor.pos()
        if self.rect().contains(self.mapFromGlobal(cursor)):
            return
        # 鼠标还停在任务栏那几枚小方块上（刚点开就想点第二下）：别收
        try:
            if any(box.contains(cursor) for box in self._pin_boxes()):
                QTimer.singleShot(400, self._maybe_autohide)
                return
        except Exception:
            pass
        # 鼠标停在桌面 / 资源管理器上：随时可能按下去拖图标，别收
        if self._over_shell(cursor):
            QTimer.singleShot(400, self._maybe_autohide)
            return
        self.hide()

    def wheelEvent(self, event):
        self.flip(-1 if event.angleDelta().y() > 0 else 1)
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.hide()
            return
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self.flip(-1)
            return
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self.flip(1)
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._selected is not None:
            self.launch(self._selected)
            return
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._sel:
            self.delete_selected()
            return
        if key == Qt.Key.Key_A and (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.select_all_on_page()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        self._blank_menu(event.globalPos())
        event.accept()

    # ---------- 自检用
    def no_arrow_flag(self):
        return self._no_arrow()

    def _no_arrow(self):
        """面板里要不要把快捷方式的小箭头藏掉（只影响本程序，不动系统）。"""
        return bool(self._data().get("no_arrow", False))

    def _set_no_arrow(self, value):
        data = self._data()
        data["no_arrow"] = bool(value)
        self._save()
        self._icons = {}
        self.reload()

    def render_shot(self, path: str) -> bool:
        """把当前面板渲染成 PNG（不依赖屏幕截图，回归用）。"""
        try:
            pix = self.grab()
            if pix.isNull():
                return False
            return bool(pix.save(path, "PNG"))
        except Exception:
            return False


