"""自绘提示卡片：背景跟面板皮肤走，不用系统那层白底通知。

Windows 那条「Jeily.exe」通知是系统主题决定的，暗色皮肤下也照样白底，
所以这里自己画一张：圆角玻璃底 + 同皮肤的文字颜色，右下角挨着任务栏弹出来，
几秒后自己淡出；点一下就收。
"""
from __future__ import annotations

from PyQt6.QtCore import (
    QEasingCurve,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt6.QtWidgets import QApplication, QWidget

CARD_W = 366
PAD = 14
ICON = 34
GAP = 11
STACK_GAP = 8
EDGE = 18

_default_skin = "dark"
_skin_fn = None


def set_skin_provider(fn) -> None:
    """让主程序告诉这里"现在是什么皮肤"（换肤后立刻生效）。"""
    global _skin_fn
    _skin_fn = fn


def skin_key() -> str:
    key = ""
    if _skin_fn is not None:
        try:
            key = str(_skin_fn() or "")
        except Exception:  # noqa: BLE001
            key = ""
    return (key or _default_skin).lower()


def colors(key: str | None = None) -> dict:
    """取皮肤配色（只依赖 deskbook 里那张表，不碰窗口）。"""
    from deskbook import DESK_SKINS

    key = str(key or skin_key()).lower()
    return DESK_SKINS.get(key, DESK_SKINS["dark"])


def _fonts():
    fam = "Microsoft YaHei UI"
    title = QFont(fam)
    title.setPixelSize(13)
    title.setBold(True)
    body = QFont(fam)
    body.setPixelSize(13)
    return title, body


def _accent(level: str, pal: dict) -> QColor:
    if str(level).lower() in ("warn", "warning", "error"):
        return QColor(240, 168, 62)
    return QColor(pal.get("menu_accent") or "#3B82F6")


class Card(QWidget):
    """一张提示卡片。"""

    def __init__(self, title: str, text: str, level: str = "info", icon: QIcon | None = None):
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
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(title or "")
        self._title = str(title or "")
        self._text = str(text or "")
        self._level = level
        self._icon = icon
        self._title_font, self._body_font = _fonts()
        self._body = self._wrap_body()
        self._pal = colors()
        self.resize(CARD_W, self._card_h())
        self._fade: QPropertyAnimation | None = None
        self._timer: QTimer | None = None

    # ---------- 版面
    def _text_w(self) -> int:
        return CARD_W - PAD * 2 - ICON - GAP

    def _body_cap(self) -> int:
        return QFontMetrics(self._body_font).height() * 5

    def _wrap_body(self) -> str:
        fm = QFontMetrics(self._body_font)
        tw = self._text_w()
        cap = self._body_cap()
        body = self._text
        if fm.boundingRect(QRect(0, 0, tw, 4000), int(Qt.TextFlag.TextWordWrap), body).height() <= cap:
            return body
        while body and fm.boundingRect(
            QRect(0, 0, tw, 4000), int(Qt.TextFlag.TextWordWrap), body + "…"
        ).height() > cap:
            body = body[:-1]
        return body + "…"

    def _card_h(self) -> int:
        fm_t = QFontMetrics(self._title_font)
        fm_b = QFontMetrics(self._body_font)
        body = fm_b.boundingRect(
            QRect(0, 0, self._text_w(), 4000), int(Qt.TextFlag.TextWordWrap), self._body
        ).height()
        body = max(fm_b.height(), body)
        return max(PAD * 2 + max(ICON, fm_t.height() + 4 + body), 74)

    # ---------- 画
    def paintEvent(self, _ev):  # noqa: N802
        pal = self._pal
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        radius = float(min(18, int(pal.get("radius") or 18)))
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        c1, c2, c3 = pal["stops"]
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, QColor(*c1))
        grad.setColorAt(0.55, QColor(*c2))
        grad.setColorAt(1.0, QColor(*c3))
        p.fillPath(path, grad)
        b = pal["border"]
        p.setPen(QPen(QColor(b[0], b[1], b[2], int(pal.get("border_alpha") or 26)), 1.0))
        p.drawPath(path)

        # 图标：有程序图标就画图标，没有就画个圆点（信息蓝 / 提醒橙）
        ix, iy = PAD, (self.height() - ICON) // 2
        if self._icon is not None and not self._icon.isNull():
            pm = self._icon.pixmap(ICON, ICON)
            if not pm.isNull():
                p.drawPixmap(ix, iy, pm.scaled(
                    ICON, ICON,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                ))
            else:
                self._draw_dot(p, ix, iy)
        else:
            self._draw_dot(p, ix, iy)

        tx = PAD + ICON + GAP
        tw = self._text_w()
        p.setFont(self._title_font)
        fm_t = QFontMetrics(self._title_font)
        p.setPen(QColor(pal["title"]))
        title = fm_t.elidedText(self._title, Qt.TextElideMode.ElideRight, tw)
        p.drawText(QRect(tx, PAD, tw, fm_t.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), title)
        p.setFont(self._body_font)
        fm_b = QFontMetrics(self._body_font)
        p.setPen(QColor(pal["text"]))
        p.drawText(
            QRect(tx, PAD + fm_t.height() + 4, tw, self.height() - PAD * 2 - fm_t.height() - 4),
            int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
            self._body,
        )

    def _draw_dot(self, p: QPainter, x: int, y: int):
        col = _accent(self._level, self._pal)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawEllipse(QRectF(x, y, ICON, ICON))
        f = QFont(self._body_font)
        f.setPixelSize(18)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#FFFFFF"))
        glyph = "!" if str(self._level).lower() in ("warn", "warning", "error") else "i"
        p.drawText(QRect(x, y, ICON, ICON), int(Qt.AlignmentFlag.AlignCenter), glyph)

    # ---------- 进出
    def fly_in(self, msec: int):
        self.setWindowOpacity(0.0)
        self.show()
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(130)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.close_soft)
        self._timer.start(max(1200, int(msec)))

    def close_soft(self):
        if self._fade is not None and self._fade.state() == QPropertyAnimation.State.Running:
            return
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(240)
        self._fade.setStartValue(float(self.windowOpacity()))
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.InQuad)
        self._fade.finished.connect(self.close)
        self._fade.start()

    def mousePressEvent(self, ev):  # noqa: N802
        self.close_soft()
        ev.accept()

    def keyPressEvent(self, ev):  # noqa: N802
        self.close_soft()


class _Manager(QObject):
    def __init__(self):
        super().__init__()
        self._cards: list[Card] = []

    def notify(self, title: str, text: str, msec: int = 4000, level: str = "info", icon: QIcon | None = None):
        card = Card(title, text, level, icon)
        card.destroyed.connect(lambda _=None, c=card: self._drop(c))
        self._cards.append(card)
        card.fly_in(msec)          # 先显示（拿到真实尺寸），再摆位
        self._place()
        return card

    def _drop(self, card: Card):
        try:
            self._cards.remove(card)
        except ValueError:
            pass
        self._place()

    def _place(self):
        cards = list(self._cards)
        if not cards:
            return
        scr = QApplication.primaryScreen()
        if scr is None:
            return
        g = scr.availableGeometry()
        y = g.bottom() - EDGE
        for card in reversed(cards):        # 最新的贴底，旧的往上摞
            y -= card.height()
            card.move(QPoint(g.right() - EDGE - card.width() + 1, y))
            y -= STACK_GAP


_manager: _Manager | None = None


def _mgr() -> _Manager:
    global _manager
    if _manager is None:
        _manager = _Manager()
    return _manager


def _icon(icon: QIcon | None = None) -> QIcon | None:
    if icon is not None:
        return icon
    try:
        return QApplication.windowIcon()
    except Exception:  # noqa: BLE001
        return None


def info(title: str, text: str, msec: int = 4000, icon: QIcon | None = None):
    return _mgr().notify(title, text, msec, "info", _icon(icon))


def warn(title: str, text: str, msec: int = 6000, icon: QIcon | None = None):
    return _mgr().notify(title, text, msec, "warn", _icon(icon))
