"""滑动条两侧的 −/+ 微调按钮。

外观菜单（deskbook.py）和程序配置（prefs.py）共用这一套：
- 点一下走一步（步长默认取 slider.singleStep()，没设就是 1）；
- 按住不放先立刻走一步，然后每 55ms 再走一步，松手就停；
- 到底了不再动，也不会越界；
- 样式跟各自调色板走（menu_border / menu_fg / menu_accent）。
"""

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QPushButton, QSizePolicy

HOLD_INTERVAL_MS = 55


SIZE = 22          # 正方形边长
RADIUS = 6         # 圆角半径


def make_step_button(text, pal, tooltip=""):
    """做一个 22×22 的正方形按钮（四角 6px 圆角），text 传 "-" 或 "+"。"""
    btn = QPushButton(text)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    # 别抢滑块的键盘焦点，不然按方向键会跳到这里
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if tooltip:
        btn.setToolTip(tooltip)
    # 先上样式，再定死尺寸 —— 反过来的话 QSS 的 padding/min-width 会参与
    # sizeHint 计算，行宽一紧按钮就被压成 17×22 的长方形（用户看到的就是这个）
    btn.setStyleSheet(
        "QPushButton{background:transparent;border:1px solid %s;border-radius:%dpx;"
        "color:%s;font-size:15px;font-weight:700;padding:0;}"
        "QPushButton:hover{background:%s;color:#FFFFFF;border-color:%s;}"
        "QPushButton:pressed{background:%s;}"
        "QPushButton:disabled{color:%s;border-color:%s;background:transparent;}"
        % (
            pal["menu_border"],
            RADIUS,
            pal["menu_fg"],
            pal["menu_accent"],
            pal["menu_accent"],
            pal["menu_accent"],
            pal["menu_border"],
            pal["menu_border"],
        )
    )
    btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    btn.setMinimumSize(SIZE, SIZE)
    btn.setMaximumSize(SIZE, SIZE)
    btn.setFixedSize(SIZE, SIZE)
    return btn


def wire_stepper(slider, minus, plus, step=None):
    """把 −/+ 接到滑块上。返回 (minus, plus) 方便调用方再按需禁用。"""
    try:
        step = int(step or slider.singleStep() or 1)
    except Exception:
        step = 1
    step = max(1, step)

    def _bump(delta):
        if not slider.isEnabled():
            return
        value = slider.value() + delta * step
        value = max(slider.minimum(), min(slider.maximum(), value))
        if value != slider.value():
            slider.setValue(value)

    for btn, delta in ((minus, -1), (plus, 1)):
        timer = QTimer(btn)
        timer.setInterval(HOLD_INTERVAL_MS)
        timer.timeout.connect(lambda d=delta: _bump(d))

        def _start(d=delta, tm=timer):
            tm.stop()
            _bump(d)
            tm.start()

        def _stop(tm=timer):
            tm.stop()

        btn.pressed.connect(_start)
        btn.released.connect(_stop)
        # 按钮销毁时定时器跟着销毁（timer 的父对象就是 btn），这里不要再接
        # destroyed —— destroyed(QObject*) 会把那个正在销毁的对象当 tm 传进来，
        # tm.stop() 直接踩到已释放内存，进程 0xC0000409 崩在 Qt6Core 里。
    return minus, plus


def add_step_pair(slider, pal, step=None, minus_tip="减 1", plus_tip="加 1"):
    """只造按钮不接线（调用方自己决定摆哪），返回 (minus, plus)。"""
    minus = make_step_button("-", pal, minus_tip)
    plus = make_step_button("+", pal, plus_tip)
    wire_stepper(slider, minus, plus, step=step)
    return minus, plus
