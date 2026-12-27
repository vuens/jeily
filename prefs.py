"""捷易理 配置面板：任务栏按钮（主按钮 + 最多 5 个副本）。

托盘右键「配置…」打开。任务栏那部分是**即时预览**：下拉里一选中、滑块一拖、副本一建，
任务栏上对应的那枚小方块立刻就摆过去给你看（先不落盘）；点确定才写进配置，
点取消全部摆回打开面板前的样子。

左侧那列竖着的是「任务栏按钮」清单：主按钮 + 副本 1/2/3…，点一下就切到那一枚的配置，
**快捷键、位置、大小、左右微调、图标都是各管各的**；「＋ 创建副本」最多加到 5 个副本
（一共 6 枚），每枚可以有自己的显示/隐藏快捷键。

样式跟随面板当前皮肤（暗/亮），所以换皮肤后这个面板也跟着变。
"""

from __future__ import annotations

import os

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import (QFont, QFontMetrics, QGuiApplication, QKeySequence, QPixmap,
                         QShortcut)
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSlider,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

import hotkey as hk
import pin_store
from desk_config import version_build
from deskbook import DESK_SKINS
from desktwin import (COLS_MAX, COLS_MIN, GAP_MAX, GAP_MIN, ICON_MAX, ICON_MIN,
                      MAX_WINDOWS, ROWS_MAX, ROWS_MIN, load_windows, window_label)
from taskbar_pin import PLACE_ALIAS, PLACE_LABELS, PLACE_ORDER, logo_pixmap
from ui_bits import add_step_pair

# 「里面的东西」这一块的三段固定高度：列表 / 列表与按钮之间 / 按钮行
LIST_H = 112
PICK_H = 28
PICK_GAP = 10

PLACE_HINTS = {
    "": "不占任务栏位置，只能用托盘图标或快捷键开合。",
    "tray_left": "贴在那排已固定应用图标（星标、浏览器、微信那一排）的左边。",
    "start_right": "紧贴 Windows 默认开始按钮右边。",
    "start11_right": "紧贴 Start11 开始按钮右边；没装 Start11 时按默认开始按钮算。",
    "right": "贴右端、落在时钟左边的空白处，不会挡住时间。",
}


class HotkeyButton(QPushButton):
    """点一下进入"按键"状态，按到的组合键就是新快捷键。"""

    def __init__(self, value: str, parent=None):
        super().__init__(parent)
        self._value = str(value or "")
        self._capturing = False
        self.setFixedWidth(260)          # 只是一个键位，别铺满一整行
        self.setFixedHeight(28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self._start_capture)
        self._refresh()

    # ---- 对外
    def value(self) -> str:
        return self._value

    def set_value(self, text: str):
        self._value = str(text or "")
        self._refresh()

    # ---- 内部
    def _refresh(self):
        if self._capturing:
            self.setText("请按下组合键…（Esc 取消）")
        else:
            self.setText(self._value or "未设置（点这里设置）")

    def _start_capture(self):
        self._capturing = True
        self._refresh()
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def _stop_capture(self):
        self._capturing = False
        self._refresh()

    def keyPressEvent(self, event):
        if not self._capturing:
            super().keyPressEvent(event)
            return
        key = event.key()
        if key == Qt.Key.Key_Escape:          # 只有 Esc 才是「算了不设」
            self._stop_capture()
            event.accept()
            return
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Alt,
                   Qt.Key.Key_Shift, Qt.Key.Key_Meta):
            # 只单独按了个修饰键：还等着，最后一下才是真正的键（以前这里会直接中断录入）
            event.accept()
            return
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self._value = ""
            self._stop_capture()
            event.accept()
            return
        combo = hk.hotkey_from_qt(key, event.modifiers())
        if combo is None:
            event.accept()
            return
        mods, vk = combo
        # 单个字母/数字不带修饰键会抢走正常打字，必须带一个修饰键；F 键单独用没问题
        is_fkey = 0x70 <= vk <= 0x87
        if not mods and not is_fkey:
            self.setText("至少带一个 Ctrl / Alt / Shift / Win")
            event.accept()
            return
        self._value = hk.format_hotkey(mods, vk)
        self._stop_capture()
        event.accept()


class PrefsDialog(QDialog):
    def __init__(self, cfg: dict, parent=None, on_preview=None):
        super().__init__(parent)
        self.cfg = cfg
        self.on_preview = on_preview
        self._preview_ready = False
        self._loading = False
        # 任务栏按钮清单：第 0 项是主按钮，后面是副本；面板里改的都先存在这儿，点确定才交出去
        self._pins = pin_store.load(cfg)
        self._index = 0
        self._tabs: list[QPushButton] = []
        # 桌面窗口：主按钮那一页点「＋ 添加桌面窗口」加出来的空白板，各自一份配置
        self._windows = load_windows(cfg)
        self._win_index = -1                 # -1 = 停在「任务栏按钮」这一页
        self._top_tabs: list[QPushButton] = []
        self.on_add_window = None            # 主程序：真在桌面上开一块空白板，返回它的配置
        self.on_remove_window = None         # 主程序：删掉一块板
        self.on_preview_windows = None       # 主程序：把这些窗口配置立刻摆到桌面上看

        self.setWindowTitle("捷易理 · 配置")
        self.setModal(True)
        self.setMinimumWidth(900)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

        pal = DESK_SKINS.get(str(cfg.get("skin") or "dark"), DESK_SKINS["dark"])
        self.setStyleSheet(self._qss(pal))
        self._pal = pal

        LABEL_W = 132          # 左列标签统一宽度，右侧控件起点才对得齐

        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 20)
        lay.setSpacing(16)

        title = QLabel("捷易理 · 配置")
        title.setObjectName("title")
        # 标题旁边直接写版本：改一次版本号这里跟着变，不用翻文件、不用问
        self.ver_label = QLabel(version_build())
        self.ver_label.setObjectName("ver")
        self.ver_label.setToolTip("当前版本（版本号 + 出包日期）")
        # 标题这一行最右挂一个「?」：功能介绍与使用说明都塞在里面
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(10)
        title_row.addWidget(title)
        title_row.addWidget(self.ver_label)
        title_row.addStretch(1)
        self.help_btn = QPushButton("?")
        self.help_btn.setObjectName("helpbtn")
        self.help_btn.setFixedSize(26, 26)
        self.help_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.help_btn.setToolTip("功能介绍与使用说明（F1）")
        self.help_btn.clicked.connect(self.show_help)
        title_row.addWidget(self.help_btn)
        lay.addLayout(title_row)
        self._help_sc = QShortcut(QKeySequence("F1"), self)
        self._help_sc.activated.connect(self.show_help)

        # ---- 上方一排 tab：「任务栏按钮」+ 每块桌面窗口一格，最右边是「＋ 添加桌面窗口」
        self._top_bar = QHBoxLayout()
        self._top_bar.setSpacing(6)
        self._top_bar.addStretch(1)
        self.add_win_btn = QPushButton("＋ 添加桌面窗口")
        self.add_win_btn.setObjectName("topadd")
        self.add_win_btn.setFixedHeight(30)
        self.add_win_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_win_btn.setToolTip("在桌面上放一块空白面板，把快捷方式、文件夹拖进去")
        self.add_win_btn.clicked.connect(self.add_desktop_window)
        self._top_bar.addWidget(self.add_win_btn)      # 放在弹簧和 tab 之后 = 这一行最右
        lay.addLayout(self._top_bar)

        self._stack = QStackedWidget()
        pins_body = QWidget()
        body = QHBoxLayout(pins_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(18)

        rail_holder = QFrame()
        rail_holder.setObjectName("rail")
        rail_holder.setFixedWidth(206)
        rail = QVBoxLayout(rail_holder)
        rail.setContentsMargins(12, 12, 12, 12)
        rail.setSpacing(6)
        head = QLabel("任务栏按钮")
        head.setObjectName("railhead")
        rail.addWidget(head)
        self.tab_box = QVBoxLayout()
        self.tab_box.setSpacing(4)
        self.tab_box.setContentsMargins(0, 4, 0, 0)
        rail.addLayout(self.tab_box)
        tip = QLabel(
            "每一枚都能单独设快捷键、位置、大小、图标，最多 6 枚。\n"
            "副本还各有自己的一块面板：图标、分页、底排、外观都独立，"
            "快捷方式存在 shortcuts\\副本N 里，跟主面板互不干扰。"
        )
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        tip.setContentsMargins(2, 6, 2, 0)
        rail.addWidget(tip)
        rail.addStretch(1)
        self.add_copy_btn = QPushButton("＋ 创建副本")
        self.add_copy_btn.setFixedHeight(30)
        self.add_copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_copy_btn.clicked.connect(self.create_copy)
        rail.addWidget(self.add_copy_btn)
        self.del_copy_btn = QPushButton("删除副本")
        self.del_copy_btn.setFixedHeight(30)
        self.del_copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.del_copy_btn.clicked.connect(self.delete_copy)
        rail.addWidget(self.del_copy_btn)
        self.rail_hint = QLabel("")
        self.rail_hint.setObjectName("hint")
        self.rail_hint.setWordWrap(True)
        self.rail_hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        rail.addWidget(self.rail_hint)
        body.addWidget(rail_holder)

        # ---- 右边：两列网格（标签 / 控件），每行控件再放进一条统一的横排：
        #      [前置(56)][−][滑块 拉伸][+][数值(72)][尾巴(68)]
        #      两条滑块行都按这个结构排，所以 − / 滑块 / + / 数值 上下对齐
        page = QWidget()
        pg = QGridLayout(page)
        pg.setContentsMargins(0, 0, 0, 0)
        pg.setHorizontalSpacing(14)
        pg.setVerticalSpacing(10)
        pg.setColumnMinimumWidth(0, LABEL_W)
        pg.setColumnStretch(1, 1)

        PRE_W = 56
        VAL_W = 72
        TAIL_W = 72

        def _field(text: str) -> QLabel:
            lb = QLabel(text)
            lb.setObjectName("field")
            lb.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            return lb

        def _hint(text: str) -> QLabel:
            lb = QLabel(text)
            lb.setObjectName("hint")
            lb.setWordWrap(True)
            lb.setContentsMargins(0, 0, 0, 8)
            return lb

        def _value(text: str = "") -> QLabel:
            lb = QLabel(text)
            lb.setObjectName("value")
            lb.setFixedWidth(VAL_W)
            lb.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return lb

        def _row(pre: QWidget | None, minus, slider, plus, value, tail=None) -> QWidget:
            holder = QWidget()
            h = QHBoxLayout(holder)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(8)
            if pre is None:
                h.addSpacing(PRE_W + 8)
            else:
                pre.setFixedWidth(PRE_W)
                h.addWidget(pre)
            h.addWidget(minus, 0, Qt.AlignmentFlag.AlignVCenter)
            h.addWidget(slider, 1)
            h.addWidget(plus, 0, Qt.AlignmentFlag.AlignVCenter)
            h.addWidget(value)
            if tail is None:
                h.addSpacing(TAIL_W + 8)
            else:
                tail.setFixedWidth(TAIL_W)
                h.addWidget(tail)
            return holder

        _rows = [0]

        def _setting(title: str, control: QWidget, hint: str = ""):
            """一行设置：左边标签、右边控件，控件下面跟一行小字说明（给了才加）。行号自动往下走。"""
            r = _rows[0]
            lb = _field(title)
            lb.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            lb.setContentsMargins(0, 7, 0, 0)
            pg.addWidget(lb, r, 0)
            pg.addWidget(control, r, 1)
            _rows[0] = r + 1
            box = None
            if hint:
                box = _hint(hint)
                pg.addWidget(box, _rows[0], 1)
                _rows[0] += 1
            return box

        # ---- 显示/隐藏快捷键（每一枚各一枚键）
        hot_row = QWidget()
        hh = QHBoxLayout(hot_row)
        hh.setContentsMargins(0, 0, 0, 0)
        hh.setSpacing(8)
        self.hot_btn = HotkeyButton("", self)
        hh.addWidget(self.hot_btn)
        clear = QPushButton("清除")
        clear.setFixedSize(72, 30)
        clear.setCursor(Qt.CursorShape.PointingHandCursor)
        clear.clicked.connect(lambda: self.hot_btn.set_value(""))
        hh.addWidget(clear)
        hh.addStretch(1)
        self.hint1 = _setting(
            "显示/隐藏快捷键", hot_row,
            "点按钮后直接按组合键，Delete 清空表示这枚不用快捷键；每一枚的键各管各的，点「确定」后生效。")

        # ---- 摆在任务栏哪儿
        self.place_box = QComboBox()
        self.place_box.setFixedHeight(30)
        self.place_box.addItem("不在任务栏显示", "")
        for key in PLACE_ORDER:
            self.place_box.addItem(PLACE_LABELS[key], key)
        self.hint2 = _setting(
            "在任务栏上显示", self.place_box,
            "摆在任务栏上的小方块，点一下开合面板；任务栏换位置、改高度会自动跟着走。")

        # ---- 图标大小
        # 上限跟着真实任务栏走：任务栏只有 72 物理像素高时，再大也塞不进去
        from taskbar_pin import probe_taskbar, side_px_for

        _info = probe_taskbar()
        _dpr = (QGuiApplication.primaryScreen().devicePixelRatio()
                if QGuiApplication.primaryScreen() else 1.0) or 1.0
        _auto = int(round(side_px_for(_info, _dpr, 0) / _dpr)) if _info else 40
        _max = max(24, min(72, int(round(_auto * 1.3))))
        self._auto_size = _auto
        self._max_size = max(28, _max)
        self.auto_size = QCheckBox("自动")
        self.auto_size.setCursor(Qt.CursorShape.PointingHandCursor)
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(20, self._max_size)
        self.size_slider.setSingleStep(1)
        self.size_slider.setPageStep(4)
        self.size_slider.setMinimumWidth(160)
        size_minus, size_plus = add_step_pair(
            self.size_slider, pal, 1, "小 1px", "大 1px"
        )
        self._size_minus, self._size_plus = size_minus, size_plus
        self.size_lbl = _value()
        self._size_row = _row(self.auto_size, size_minus, self.size_slider,
                              size_plus, self.size_lbl)
        _setting("任务栏图标大小", self._size_row,
                 "「自动」跟着任务栏高矮走；取消勾选就能自己拖，最大 %d px。" % self._max_size)

        # ---- 左右微调
        self.off_slider = QSlider(Qt.Orientation.Horizontal)
        self.off_slider.setRange(-200, 200)     # 左右各能滑 200px，默认停在正中间（0）
        self.off_slider.setSingleStep(1)
        self.off_slider.setPageStep(20)
        self.off_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.off_slider.setTickInterval(200)    # 只标 -200 / 0 / +200，正中间那条就是默认位置
        self.off_slider.setValue(0)
        self.off_slider.setMinimumWidth(160)
        off_minus, off_plus = add_step_pair(
            self.off_slider, pal, 1, "左移 1px", "右移 1px"
        )
        zero = QPushButton("归零")
        zero.setFixedHeight(28)
        zero.setCursor(Qt.CursorShape.PointingHandCursor)
        zero.clicked.connect(lambda: self.off_slider.setValue(0))
        self.off_lbl = _value()
        self._off_row = _row(None, off_minus, self.off_slider, off_plus,
                             self.off_lbl, zero)
        _setting("左右微调", self._off_row,
                 "默认居中，左右各能拖 200px；负数往左、正数往右，只挪这一枚。")

        # ---- 任务栏图标（自定义）
        self.icon_path = ""
        self._icon_dir = str(cfg.get("pin_icon_dir") or "")
        self.icon_preview = QLabel()
        self.icon_preview.setObjectName("swatch")
        self.icon_preview.setFixedSize(38, 38)
        self.icon_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_btn = QPushButton("选图标…")
        self.icon_btn.setFixedHeight(30)
        self.icon_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.icon_btn.setToolTip("支持 .ico / .png / .jpg 等，透明底的 png 效果最好")
        self.icon_btn.clicked.connect(self._pick_icon)
        self.icon_reset = QPushButton("用默认")
        self.icon_reset.setFixedHeight(30)
        self.icon_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.icon_reset.clicked.connect(self._reset_icon)
        self.icon_lbl = QLabel("")
        self.icon_lbl.setObjectName("hint")
        icon_row = QWidget()
        ih = QHBoxLayout(icon_row)
        ih.setContentsMargins(0, 0, 0, 0)
        ih.setSpacing(10)
        ih.addWidget(self.icon_preview)
        ih.addWidget(self.icon_btn)
        ih.addWidget(self.icon_reset)
        ih.addSpacing(4)
        ih.addWidget(self.icon_lbl, 1)
        _setting("任务栏图标", icon_row,
                 "默认是内置的「方块 + 闪电」标；也能挑自己的 .ico / .png，等比缩放居中，不会拉伸变形。")

        # ---- 资源管理器右键菜单
        self.shell_btn = QPushButton("创建右键菜单")
        self.shell_btn.setFixedHeight(30)
        self.shell_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shell_btn.clicked.connect(self._toggle_shell_menu)
        self.shell_lbl = QLabel("")
        self.shell_lbl.setObjectName("hint")
        shell_row = QWidget()
        sh = QHBoxLayout(shell_row)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.setSpacing(10)
        sh.addWidget(self.shell_btn)
        sh.addWidget(self.shell_lbl, 1)
        self.shell_hint = _setting(
            "资源管理器右键菜单", shell_row,
            "点一下就装好：在文件 / 文件夹上右键会多出「复制到捷易理 ▸ 页名」「移动到捷易理 ▸ 页名」"
            "两行，可以一次选多个一起送进去；子菜单里的页名跟面板标签页同步，不想用了再点一次就撤掉。")
        self._refresh_shell_row()

        pg.setRowStretch(_rows[0], 1)

        body.addWidget(page, 1)
        self._stack.addWidget(pins_body)
        self._stack.addWidget(self._build_win_page())
        lay.addWidget(self._stack, 1)

        # ---- 底部按钮
        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setFixedSize(88, 32)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        ok = QPushButton("确定")
        ok.setObjectName("primary")
        ok.setFixedSize(88, 32)
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        btns.addWidget(ok)
        lay.addLayout(btns)

        # ---- 联动
        def _on_change(*_args):
            self._emit_preview()

        self.place_box.currentIndexChanged.connect(self._on_place_changed)
        self.place_box.currentIndexChanged.connect(_on_change)
        self.auto_size.toggled.connect(self._on_auto_size)
        self.size_slider.valueChanged.connect(_on_change)
        self.off_slider.valueChanged.connect(_on_change)

        self._rebuild_tabs()
        self._refresh_top_tabs()
        self._load_page()
        self._preview_ready = True
        self._emit_preview()

    # ---------------------------------------------------------- 左侧 tab
    def _rebuild_tabs(self):
        """左侧竖排 tab：一次备齐 6 个按钮，按清单长度显示/隐藏（不反复删了重加，位置才稳）。"""
        while len(self._tabs) < pin_store.MAX_PINS:
            index = len(self._tabs)
            btn = QPushButton("")
            btn.setObjectName("tab")
            btn.setCheckable(True)
            btn.setFixedHeight(32)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, i=index: self.select_tab(i))
            self.tab_box.addWidget(btn)
            self._tabs.append(btn)
        for index, btn in enumerate(self._tabs):
            alive = index < len(self._pins)
            btn.setVisible(alive)
            btn.setText(pin_store.copy_label(index) if alive else "")
            btn.blockSignals(True)
            btn.setChecked(alive and index == self._index)
            btn.blockSignals(False)
        self._refresh_rail()

    def _refresh_rail(self):
        for index, btn in enumerate(self._tabs):
            btn.blockSignals(True)
            btn.setChecked(index == self._index)
            btn.blockSignals(False)
        copies = len(self._pins) - 1
        full = copies >= pin_store.MAX_COPIES
        self.add_copy_btn.setEnabled(not full)
        self.add_copy_btn.setToolTip(
            "最多 %d 个副本（一共 %d 枚）" % (pin_store.MAX_COPIES, pin_store.MAX_PINS)
            if full else "再加一枚独立的小方块（点它开的是它自己的那块面板）")
        self.del_copy_btn.setEnabled(self._index > 0)
        self.del_copy_btn.setToolTip(
            "删掉这一枚副本：它那块面板和 shortcuts\\副本N 一起丢回收站"
            if self._index > 0 else "主按钮删不掉")
        self.rail_hint.setText("主按钮 1 枚 + 副本 %d/%d" % (copies, pin_store.MAX_COPIES))
    def select_tab(self, index: int):
        if index < 0 or index >= len(self._pins) or index == self._index:
            self._refresh_rail()
            return
        self._store_page()
        self._index = index
        self._load_page()
        self._emit_preview()
        self._refresh_rail()

    def create_copy(self):
        """创建副本：左侧多一个 tab，任务栏上多一枚独立的小方块（最多 5 个副本）。"""
        if len(self._pins) >= pin_store.MAX_PINS:
            self._refresh_rail()
            return
        self._store_page()
        self._pins.append(pin_store.new_copy(self._pins))
        self._index = len(self._pins) - 1
        self._rebuild_tabs()
        self._load_page()
        self._emit_preview()

    def delete_copy(self):
        """删掉当前这个副本（主按钮不能删）；点取消还能还原。"""
        if self._index <= 0 or len(self._pins) <= 1:
            return
        del self._pins[self._index]
        self._index = min(self._index - 1, len(self._pins) - 1)
        self._rebuild_tabs()
        self._load_page()
        self._emit_preview()

    # ---------------------------------------------------------- 页面读写
    def _load_page(self):
        """把当前这一枚的配置摊到控件上（别触发预览回调）。"""
        pin = self._pins[self._index]
        self._loading = True
        try:
            self.hot_btn.set_value(str(pin.get("hotkey") or ""))
            want = PLACE_ALIAS.get(str(pin.get("place") or ""), str(pin.get("place") or ""))
            index = self.place_box.findData(want) if want else 0
            self.place_box.setCurrentIndex(max(0, index))
            size = int(pin.get("size") or 0)
            self.auto_size.setChecked(size <= 0)
            self.size_slider.setEnabled(size > 0)
            self._size_minus.setEnabled(size > 0)
            self._size_plus.setEnabled(size > 0)
            self.size_slider.setValue(max(20, min(size or self._auto_size, self._max_size)))
            self.off_slider.setValue(max(-200, min(200, int(pin.get("offset") or 0))))
            self.icon_path = str(pin.get("icon") or "")
            if pin.get("icon_dir"):
                self._icon_dir = str(pin.get("icon_dir") or "")
            self._refresh_icon_row()
            self._update_place_hint()
            self._update_labels()
        finally:
            self._loading = False

    def _store_page(self):
        """把控件上的值写回当前这一枚。"""
        if not (0 <= self._index < len(self._pins)):
            return
        pin = self._pins[self._index]
        pin["hotkey"] = str(self.hot_btn.value() or "").strip()
        pin["place"] = str(self.place_box.currentData() or "")
        pin["size"] = 0 if self.auto_size.isChecked() else int(self.size_slider.value())
        pin["offset"] = int(self.off_slider.value())
        pin["icon"] = str(self.icon_path or "")
        pin["icon_dir"] = str(self._icon_dir or "")

    def _toggle_shell_menu(self):
        """装上 / 撤掉资源管理器右键菜单（文件、文件夹各一份，纯注册表，不装 DLL）。"""
        import shell_menu

        if not shell_menu.enabled():
            self.shell_lbl.setText("这个进程改不了真菜单：源码调试 / 临时数据目录一律不写注册表")
            return
        try:
            if shell_menu.installed():
                shell_menu.remove()
            else:
                shell_menu.install(shell_menu.panels_from(self.cfg))
        except Exception as exc:  # noqa: BLE001
            self.shell_lbl.setText("没弄成：%s" % (exc,))
            return
        self._refresh_shell_row()

    def _refresh_shell_row(self):
        import shell_menu

        try:
            on = shell_menu.installed()
        except Exception:
            on = False
        self.shell_btn.setText("移除右键菜单" if on else "创建右键菜单")
        self.shell_lbl.setText(
            "已装好：右键文件或文件夹就能看到那两行" if on
            else "没装：现在右键菜单里没有捷易理"
        )

    def _update_labels(self):
        if self.auto_size.isChecked():
            self.size_lbl.setText("自动")
        else:
            self.size_lbl.setText("%d px" % self.size_slider.value())
        value = self.off_slider.value()
        if not value:
            self.off_lbl.setText("居中")
        else:
            self.off_lbl.setText("+%d px" % value if value > 0 else "%d px" % value)

    def _update_place_hint(self):
        place = self.pin_place()
        text = "点一下开合面板。位置：" + PLACE_HINTS.get(place, "")
        if place:
            text += "选完立刻在任务栏上预览，点「确定」才保存。"
        self.hint2.setText(text)

    def _on_place_changed(self, _index=0):
        self._update_place_hint()

    def _on_auto_size(self, off: bool):
        self.size_slider.setDisabled(off)
        # 勾了「自动」就把两侧的 −/+ 一起灰掉，不然点了没反应像坏了
        self._size_minus.setEnabled(not off)
        self._size_plus.setEnabled(not off)
        self._emit_preview()

    def _emit_preview(self, *_args):
        """控件一变就把整份清单交给主程序去摆（即时预览）；确定前不落盘。"""
        self._update_labels()
        if self._loading:
            return
        self._store_page()
        if not self._preview_ready or not self.on_preview:
            return
        try:
            self.on_preview(self.pin_list())
        except Exception:
            pass

    # ---------------------------------------------------------- 任务栏图标
    def _refresh_icon_row(self):
        """预览小方图 + 文件名；选的图标被删了就落回内置默认。"""
        dpr = float(self.devicePixelRatioF() or 1.0)
        px = max(16, int(round(26 * dpr)))
        pm = QPixmap()
        if self.icon_path and os.path.isfile(self.icon_path):
            src = QPixmap(self.icon_path)
            if not src.isNull():
                pm = src.scaled(QSize(px, px), Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
        if pm.isNull():
            pm = logo_pixmap(px)
        if pm.devicePixelRatio() != 1.0:
            pm.setDevicePixelRatio(1.0)
        self.icon_preview.setPixmap(pm)
        self.icon_reset.setEnabled(bool(self.icon_path))
        if self.icon_path and not os.path.isfile(self.icon_path):
            self.icon_lbl.setText("文件找不到了，先用默认标")
        elif self.icon_path:
            name = os.path.basename(self.icon_path)
            self.icon_lbl.setText(name if len(name) <= 20 else name[:18] + "…")
        else:
            self.icon_lbl.setText("内置默认")

    def _pick_icon(self):
        start = self._icon_dir or (os.path.dirname(self.icon_path) if self.icon_path else "")
        if not start or not os.path.isdir(start):
            start = os.path.expanduser("~") or "C:\\"
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选一个任务栏图标",
            start,
            "图标文件 (*.ico *.png *.jpg *.jpeg *.bmp *.webp);;所有文件 (*.*)",
        )
        if not path:
            return
        self.icon_path = path
        self._icon_dir = os.path.dirname(path)
        self._refresh_icon_row()
        self._emit_preview()

    def _reset_icon(self):
        self.icon_path = ""
        self._refresh_icon_row()
        self._emit_preview()

    # ---------------------------------------------------------- 结果
    def pin_list(self) -> list:
        """当前清单（先把这一页收进来，再深拷贝给主程序做预览/落盘）。"""
        self._store_page()
        return [dict(pin) for pin in self._pins]

    def current_pin(self) -> dict:
        return self._pins[self._index]

    def pin_place(self) -> str:
        return str(self.place_box.currentData() or "tray_left")

    def pin_enabled(self) -> bool:
        return bool(self.place_box.currentData())

    def pin_size(self) -> int:
        return 0 if self.auto_size.isChecked() else int(self.size_slider.value())

    def pin_offset(self) -> int:
        return int(self.off_slider.value())

    def pin_icon(self) -> str:
        return str(self.icon_path or "")

    def result_values(self) -> dict:
        self._store_page()
        self._store_win()
        return {
            # 老键 hotkey 留作主按钮那一枚的快捷键（老版本 / 老自检还认）
            "hotkey": str(self._pins[0].get("hotkey") or ""),
            "pins": self.pin_list(),
            "windows": [dict(w) for w in self._windows],
        }

    # ---------------------------------------------------------- 桌面窗口
    def _build_win_page(self) -> QWidget:
        """一块桌面窗口的设置页（选到哪块就填哪块，跟任务栏那一页一样的写法）。"""
        page = QWidget()
        pg = QGridLayout(page)
        pg.setContentsMargins(0, 0, 0, 0)
        pg.setHorizontalSpacing(14)
        pg.setVerticalSpacing(10)
        pg.setColumnMinimumWidth(0, 132)
        pg.setColumnStretch(1, 1)
        rows = [0]

        def _field(text: str) -> QLabel:
            lb = QLabel(text)
            lb.setObjectName("field")
            lb.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            lb.setContentsMargins(0, 7, 0, 0)
            return lb

        def _hint(text: str) -> QLabel:
            lb = QLabel(text)
            lb.setObjectName("hint")
            lb.setWordWrap(True)
            lb.setContentsMargins(0, 0, 0, 8)
            return lb

        def _setting(title: str, control: QWidget, hint: str = ""):
            r = rows[0]
            pg.addWidget(_field(title), r, 0)
            pg.addWidget(control, r, 1)
            rows[0] = r + 1
            box = None
            if hint:
                box = _hint(hint)
                pg.addWidget(box, rows[0], 1)
                rows[0] += 1
            return box

        # ---- 名字
        self.win_name = QLineEdit()
        self.win_name.setFixedHeight(30)
        self.win_name.setMaximumWidth(320)
        self.win_name.setMaxLength(24)
        self.win_name.setPlaceholderText("这块板叫什么（比如：工作）")
        self.win_name.textChanged.connect(lambda *_: self._emit_win_preview())
        _setting("窗口名字", self.win_name,
                 "这一个名字只用在这块板的标题栏上，跟面板、别的桌面窗口都不串。")

        # ---- 显示标题栏 / 固定位置
        self.win_show_title = QCheckBox("显示标题栏")
        self.win_show_title.toggled.connect(lambda *_: self._emit_win_preview())
        self.win_lock = QCheckBox("固定位置（拖不动）")
        self.win_lock.toggled.connect(lambda *_: self._emit_win_preview())
        head_row = QWidget()
        hh = QHBoxLayout(head_row)
        hh.setContentsMargins(0, 0, 0, 0)
        hh.setSpacing(18)
        hh.addWidget(self.win_show_title)
        hh.addWidget(self.win_lock)
        hh.addStretch(1)
        _setting("标题栏与位置", head_row,
                 "藏起标题栏就只剩一块板（右键板子空白处能再叫出来）；勾了「固定位置」就拖不走，"
                 "省得碰一下就跑。")

        # ---- 图标大小
        self.win_icon = QSlider(Qt.Orientation.Horizontal)
        self.win_icon.setRange(ICON_MIN, ICON_MAX)
        self.win_icon.setFixedWidth(300)
        self.win_icon.valueChanged.connect(lambda *_: self._emit_win_preview())
        self.win_icon_lbl = QLabel("")
        self.win_icon_lbl.setObjectName("value")
        self.win_icon_lbl.setFixedWidth(72)
        self.win_icon_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        icon_row = QWidget()
        ir = QHBoxLayout(icon_row)
        ir.setContentsMargins(0, 0, 0, 0)
        ir.setSpacing(10)
        ir.addWidget(self.win_icon)
        ir.addWidget(self.win_icon_lbl)
        ir.addStretch(1)
        _setting("图标大小", icon_row, "拖一下板子里的图标就跟着变大变小。")

        # ---- 列 / 行
        self.win_cols = QSlider(Qt.Orientation.Horizontal)
        self.win_cols.setRange(COLS_MIN, COLS_MAX)
        self.win_cols.setFixedWidth(300)
        self.win_cols.valueChanged.connect(lambda *_: self._emit_win_preview())
        self.win_cols_lbl = QLabel("")
        self.win_cols_lbl.setObjectName("value")
        self.win_cols_lbl.setFixedWidth(72)
        self.win_cols_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        cols_row = QWidget()
        cr = QHBoxLayout(cols_row)
        cr.setContentsMargins(0, 0, 0, 0)
        cr.setSpacing(10)
        cr.addWidget(self.win_cols)
        cr.addWidget(self.win_cols_lbl)
        cr.addStretch(1)
        _setting("每行几格", cols_row, "格子多，板子就宽；一般 3～5 格正好，最多 30 格。")

        self.win_rows = QSlider(Qt.Orientation.Horizontal)
        self.win_rows.setRange(ROWS_MIN, ROWS_MAX)
        self.win_rows.setFixedWidth(300)
        self.win_rows.valueChanged.connect(lambda *_: self._emit_win_preview())
        self.win_rows_lbl = QLabel("")
        self.win_rows_lbl.setObjectName("value")
        self.win_rows_lbl.setFixedWidth(72)
        self.win_rows_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        rows_row = QWidget()
        rr = QHBoxLayout(rows_row)
        rr.setContentsMargins(0, 0, 0, 0)
        rr.setSpacing(10)
        rr.addWidget(self.win_rows)
        rr.addWidget(self.win_rows_lbl)
        rr.addStretch(1)
        _setting("能放几行", rows_row, "行数只影响板子高度；最多 20 行，放满了再往里拖会自动挤进后面的格子。")

        # ---- 列距 / 行距
        self.win_gap_x = QSlider(Qt.Orientation.Horizontal)
        self.win_gap_x.setRange(GAP_MIN, GAP_MAX)
        self.win_gap_x.setFixedWidth(300)
        self.win_gap_x.valueChanged.connect(lambda *_: self._emit_win_preview())
        self.win_gap_x_lbl = QLabel("")
        self.win_gap_x_lbl.setObjectName("value")
        self.win_gap_x_lbl.setFixedWidth(72)
        self.win_gap_x_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        gapx_row = QWidget()
        gx = QHBoxLayout(gapx_row)
        gx.setContentsMargins(0, 0, 0, 0)
        gx.setSpacing(10)
        gx.addWidget(self.win_gap_x)
        gx.addWidget(self.win_gap_x_lbl)
        gx.addStretch(1)
        _setting("列距", gapx_row, "左右两格之间空多少；拉小点格子挨得紧，板子也跟着变窄。")

        self.win_gap_y = QSlider(Qt.Orientation.Horizontal)
        self.win_gap_y.setRange(GAP_MIN, GAP_MAX)
        self.win_gap_y.setFixedWidth(300)
        self.win_gap_y.valueChanged.connect(lambda *_: self._emit_win_preview())
        self.win_gap_y_lbl = QLabel("")
        self.win_gap_y_lbl.setObjectName("value")
        self.win_gap_y_lbl.setFixedWidth(72)
        self.win_gap_y_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        gapy_row = QWidget()
        gy = QHBoxLayout(gapy_row)
        gy.setContentsMargins(0, 0, 0, 0)
        gy.setSpacing(10)
        gy.addWidget(self.win_gap_y)
        gy.addWidget(self.win_gap_y_lbl)
        gy.addStretch(1)
        _setting("行距", gapy_row, "上下两行之间空多少；跟列距一样，改了板子尺寸立刻跟着变。")

        # ---- 透明度
        self.win_opacity = QSlider(Qt.Orientation.Horizontal)
        self.win_opacity.setRange(0, 100)
        self.win_opacity.setFixedWidth(300)
        self.win_opacity.valueChanged.connect(lambda *_: self._emit_win_preview())
        self.win_opacity_lbl = QLabel("")
        self.win_opacity_lbl.setObjectName("value")
        self.win_opacity_lbl.setFixedWidth(72)
        self.win_opacity_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        op_row = QWidget()
        op = QHBoxLayout(op_row)
        op.setContentsMargins(0, 0, 0, 0)
        op.setSpacing(10)
        op.addWidget(self.win_opacity)
        op.addWidget(self.win_opacity_lbl)
        op.addStretch(1)
        _setting("透明度", op_row,
                 "只让这块板的底子变透，图标和名字始终是实的；能一路拉到 0%（底子全透，只剩图标和名字），"
                 "板子本身还照常能点、能拖东西进去。")

        # ---- 里面装了什么
        self.win_list = QListWidget()
        self.win_list.setObjectName("winlist")
        self.win_list.setFixedHeight(LIST_H)
        self.win_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.win_list.itemDoubleClicked.connect(lambda *_: self._reveal_win_item())
        list_holder = QWidget()
        lh = QVBoxLayout(list_holder)
        lh.setContentsMargins(0, 0, 0, 0)
        lh.setSpacing(PICK_GAP)
        lh.addWidget(self.win_list)
        picks_w = QWidget()
        picks_w.setObjectName("winpicks")
        picks = QHBoxLayout(picks_w)
        picks.setContentsMargins(0, 0, 0, 0)
        picks.setSpacing(8)
        pick_file = QPushButton("添加文件…")
        pick_file.setFixedHeight(PICK_H)
        pick_file.setCursor(Qt.CursorShape.PointingHandCursor)
        pick_file.clicked.connect(lambda: self._pick_win_files(False))
        pick_dir = QPushButton("添加文件夹…")
        pick_dir.setFixedHeight(PICK_H)
        pick_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        pick_dir.clicked.connect(lambda: self._pick_win_files(True))
        reveal = QPushButton("打开所在位置")
        reveal.setFixedHeight(PICK_H)
        reveal.setCursor(Qt.CursorShape.PointingHandCursor)
        reveal.clicked.connect(self._reveal_win_item)
        drop = QPushButton("移出选中")
        drop.setFixedHeight(PICK_H)
        drop.setCursor(Qt.CursorShape.PointingHandCursor)
        drop.clicked.connect(self._remove_win_items)
        picks.addWidget(pick_file)
        picks.addWidget(pick_dir)
        picks.addWidget(reveal)
        picks.addWidget(drop)
        picks.addStretch(1)
        picks_w.setFixedHeight(PICK_H)
        picks_w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lh.addWidget(picks_w)
        # 这块高度写死：以前整窗被拉小的时候 QVBoxLayout 会把 146 压成 130，
        # 四个按钮就被顶到列表底边上（用户看到「按钮向上错位」就是这一下）
        list_holder.setFixedHeight(LIST_H + PICK_GAP + PICK_H)
        list_holder.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        _setting("里面的东西", list_holder,
                 "也可以直接在桌面那块板上把快捷方式、文件夹拖进去；图标一律不带小箭头。")

        # ---- 删掉这块
        del_row = QWidget()
        dr = QHBoxLayout(del_row)
        dr.setContentsMargins(0, 0, 0, 0)
        dr.setSpacing(12)
        self.win_del_btn = QPushButton("删除这个桌面窗口")
        self.win_del_btn.setObjectName("danger")
        self.win_del_btn.setFixedHeight(30)
        self.win_del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.win_del_btn.clicked.connect(self.delete_desktop_window)
        dr.addWidget(self.win_del_btn)
        dr.addStretch(1)
        _setting("不要了", del_row, "删掉只影响这块板，它里面的东西还在原来的位置，没动过。")

        pg.setRowStretch(rows[0], 1)
        return page

    def _load_win(self):
        """把当前选中那块板的配置摊到控件上。"""
        if not (0 <= self._win_index < len(self._windows)):
            return
        win = self._windows[self._win_index]
        self._loading = True
        try:
            self.win_name.setText(str(win.get("title") or ""))
            self.win_show_title.setChecked(bool(win.get("title_bar", True)))
            self.win_lock.setChecked(bool(win.get("locked", False)))
            self.win_icon.setValue(int(win.get("icon") or 44))
            self.win_cols.setValue(int(win.get("cols") or 4))
            self.win_rows.setValue(int(win.get("rows") or 2))
            self.win_gap_x.setValue(int(win.get("gap_x", 8)))
            self.win_gap_y.setValue(int(win.get("gap_y", 8)))
            self.win_opacity.setValue(int(round(float(win.get("opacity", 1.0)) * 100)))
            self._refresh_win_list()
        finally:
            self._loading = False
            self._update_win_labels()

    def _store_win(self):
        """把控件上的值写回当前这块板。"""
        if not (0 <= self._win_index < len(self._windows)):
            return
        win = self._windows[self._win_index]
        win["title"] = str(self.win_name.text() or "").strip()[:24] or window_label(self._win_index)
        win["title_bar"] = bool(self.win_show_title.isChecked())
        win["locked"] = bool(self.win_lock.isChecked())
        win["icon"] = int(self.win_icon.value())
        win["cols"] = int(self.win_cols.value())
        win["rows"] = int(self.win_rows.value())
        win["gap_x"] = int(self.win_gap_x.value())
        win["gap_y"] = int(self.win_gap_y.value())
        win["opacity"] = round(max(0, min(100, int(self.win_opacity.value()))) / 100.0, 2)

    def _update_win_labels(self):
        self.win_icon_lbl.setText("%d px" % self.win_icon.value())
        self.win_cols_lbl.setText("%d 格" % self.win_cols.value())
        self.win_rows_lbl.setText("%d 行" % self.win_rows.value())
        self.win_gap_x_lbl.setText("%d px" % self.win_gap_x.value())
        self.win_gap_y_lbl.setText("%d px" % self.win_gap_y.value())
        self.win_opacity_lbl.setText("%d%%" % self.win_opacity.value())

    def _refresh_win_list(self):
        self.win_list.clear()
        if not (0 <= self._win_index < len(self._windows)):
            return
        from desktwin import win_display_name

        for item in self._windows[self._win_index].get("items") or []:
            path = str(item.get("path") or "")
            name = str(item.get("label") or "").strip() or win_display_name(path)
            row = "%s    %s" % (name, path)
            self.win_list.addItem(row if len(row) <= 120 else row[:118] + "…")

    def _emit_win_preview(self, *_args):
        if self._loading:
            return
        self._update_win_labels()
        self._store_win()
        if not self._preview_ready or self.on_preview_windows is None:
            return
        try:
            # 传的是同一份字典（不是拷贝）：桌面上那块板拖了位置也还写回这里
            self.on_preview_windows(list(self._windows))
        except Exception:
            pass

    def _pick_win_files(self, folder: bool):
        if not (0 <= self._win_index < len(self._windows)):
            return
        win = self._windows[self._win_index]
        if folder:
            path = QFileDialog.getExistingDirectory(self, "挑一个文件夹放进这块板")
            paths = [path] if path else []
        else:
            paths, _ = QFileDialog.getOpenFileNames(self, "挑要放进这块板的文件")
        if not paths:
            return
        items = list(win.get("items") or [])
        have = {os.path.normcase(str(it.get("path") or "")) for it in items}
        for path in paths:
            key = os.path.normcase(str(path))
            if key in have or not os.path.exists(path):
                continue
            have.add(key)
            items.append({"path": path, "label": ""})
        win["items"] = items
        self._refresh_win_list()
        self._emit_win_preview()

    def _remove_win_items(self):
        if not (0 <= self._win_index < len(self._windows)):
            return
        rows = sorted({self.win_list.row(it) for it in self.win_list.selectedItems()},
                      reverse=True)
        if not rows:
            return
        win = self._windows[self._win_index]
        items = list(win.get("items") or [])
        for row in rows:
            if 0 <= row < len(items):
                items.pop(row)
        win["items"] = items
        self._refresh_win_list()
        self._emit_win_preview()

    def _reveal_win_item(self):
        rows = self.win_list.selectedItems()
        if not rows or not (0 <= self._win_index < len(self._windows)):
            return
        options = self._windows[self._win_index].get("items") or []
        row = self.win_list.row(rows[0])
        if not (0 <= row < len(options)):
            return
        path = str(options[row].get("path") or "")
        try:
            if os.path.isdir(path):
                os.startfile(path)  # noqa: S606
            else:
                import subprocess

                subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)])
        except Exception:
            pass

    # ---------------------------------------------------------- 上方 tab / 增删窗口
    def _refresh_top_tabs(self):
        """上方那排 tab：「任务栏按钮」+ 每块桌面窗口一格。"""
        need = 1 + len(self._windows)
        while len(self._top_tabs) < need:
            index = len(self._top_tabs)
            btn = QPushButton("")
            btn.setObjectName("toptab")
            btn.setCheckable(True)
            btn.setFixedHeight(30)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, i=index: self.select_top(i))
            # chip 从最左边一个个排；弹簧在 chip 后面，所以 chip 靠左、「＋」被顶到最右
            self._top_bar.insertWidget(index, btn)
            self._top_tabs.append(btn)
        for index, btn in enumerate(self._top_tabs):
            alive = index < need
            btn.setVisible(alive)
            if not alive:
                continue
            text = "任务栏按钮" if index == 0 else window_label(index - 1)
            if index > 0:
                text = str(self._windows[index - 1].get("title") or text)
            btn.setText(text)
            # 按文字实际宽度定宽（不摊满整行，也不能把字切掉）：QSS 里 chip 左右各 16px 内边距，
            # 选中的那个还是 600 字重，所以按 13px 加粗量一遍再留 40px 余量
            font = QFont(btn.font())
            font.setPixelSize(13)
            font.setBold(True)
            need_px = QFontMetrics(font).horizontalAdvance(text) + 40
            btn.setFixedWidth(int(max(92, min(180, need_px))))
            btn.blockSignals(True)
            btn.setChecked(index == self._win_index + 1)
            btn.blockSignals(False)
        self.add_win_btn.setEnabled(len(self._windows) < MAX_WINDOWS)
        self.add_win_btn.setToolTip(
            "最多 %d 块桌面窗口" % MAX_WINDOWS if len(self._windows) >= MAX_WINDOWS
            else "在桌面上放一块空白面板，把快捷方式、文件夹拖进去")

    def select_top(self, index: int):
        """0 = 任务栏按钮那一页；1.. = 第 index-1 块桌面窗口。"""
        if index <= 0:
            self._store_win()
            self._win_index = -1
            self._stack.setCurrentIndex(0)
        else:
            win = index - 1
            if not (0 <= win < len(self._windows)):
                return
            self._store_page()
            self._win_index = win
            self._stack.setCurrentIndex(1)
            self._load_win()
        self._refresh_top_tabs()
        self._sync_min_size()

    def add_desktop_window(self):
        """「＋ 添加桌面窗口」：叫主程序在桌面上开一块空白板，然后切到它的设置页。"""
        if len(self._windows) >= MAX_WINDOWS:
            return
        cfg = None
        if self.on_add_window is not None:
            try:
                cfg = self.on_add_window()
            except Exception:
                cfg = None
        if not isinstance(cfg, dict):
            return
        self._store_page()
        self._windows.append(cfg)
        self._win_index = len(self._windows) - 1
        self._stack.setCurrentIndex(1)
        self._refresh_top_tabs()
        self._load_win()
        self._sync_min_size()
        self._preview_ready = True
        self._emit_win_preview()

    def delete_desktop_window(self):
        """删掉当前这块（桌面上的板子立刻收走）。"""
        if not (0 <= self._win_index < len(self._windows)):
            return
        index = self._win_index
        self._windows.pop(index)
        if self.on_remove_window is not None:
            try:
                self.on_remove_window(index)
            except Exception:
                pass
        self._win_index = -1
        self._stack.setCurrentIndex(0)
        self._refresh_top_tabs()
        self._sync_min_size()
        if self.on_preview_windows is not None:
            try:
                self.on_preview_windows(list(self._windows))
            except Exception:
                pass

    def set_top(self, index: int):
        """外部（主程序）打开面板时指定停在哪一页：0=任务栏按钮，1..=桌面窗口。"""
        if index > 0:
            self._refresh_top_tabs()
            self.select_top(index)

    # ---- 「?」使用说明（标题行最右那个圆钮，F1 也能开）
    def build_help_dialog(self):
        """做成一个能单独拿出来的对话框：自检要量它，别直接 exec。"""
        from helpdoc import help_html

        dlg = QDialog(self)
        dlg.setObjectName("helpdlg")
        dlg.setWindowTitle("捷易理 · 使用说明")
        dlg.setModal(True)
        dlg.setStyleSheet(self.styleSheet())
        dlg.setMinimumSize(680, 560)
        dlg.resize(780, 680)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(12)
        head = QLabel("功能介绍与使用说明")
        head.setObjectName("title")
        lay.addWidget(head)
        view = QTextBrowser(dlg)
        view.setObjectName("helpview")
        view.setOpenExternalLinks(False)
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setStyleSheet(
            "QTextBrowser#helpview{background:%s;border:1px solid %s;border-radius:10px;"
            "color:%s;padding:4px 10px;}"
            % (self._pal["menu_bg"], self._pal["menu_border"], self._pal["menu_fg"]))
        view.setHtml(help_html(self._pal))
        view.document().setDocumentMargin(14)
        view.verticalScrollBar().setValue(0)
        lay.addWidget(view, 1)
        row = QHBoxLayout()
        row.setSpacing(10)
        tip = QLabel("按 Esc 也能关")
        tip.setObjectName("hint")
        row.addWidget(tip)
        row.addStretch(1)
        ok = QPushButton("知道了")
        ok.setObjectName("primary")
        ok.setFixedSize(110, 32)
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.clicked.connect(dlg.accept)
        row.addWidget(ok)
        lay.addLayout(row)
        dlg.help_view = view
        return dlg

    def show_help(self):
        self.build_help_dialog().exec()

    def _sync_min_size(self):
        """把面板的最小高度顶到「当前这一页真需要的高度」。

        QStackedWidget 的最小尺寸只按当前页报，而且页里会自动折行的提示小字报得偏小
        （实测比真实需要少 16px 左右）。窗口一旦被拉矮，中间那块列表就被压下去，
        底下四个按钮顶到列表底边上——用户看到的「按钮向上错位」就是这么来的。
        这里按页的 sizeHint 兜一次底，窗口再矮也矮不过它。
        """
        page = self._stack.currentWidget()
        if page is None:
            return
        # 还没 show 的时候 self.height() 是默认值，量不出外框那段，改用 sizeHint 的差值估
        if self.isVisible() and self._stack.height() > 0:
            chrome = self.height() - self._stack.height()
        else:
            chrome = self.sizeHint().height() - self._stack.sizeHint().height()
        if chrome <= 0:
            return
        need = max(page.sizeHint().height(), page.minimumSizeHint().height()) + chrome
        scr = self.screen()
        if scr is not None:
            need = min(need, scr.availableGeometry().height() - 60)
        if need < 480:
            return
        if self.minimumHeight() != need:
            self.setMinimumHeight(need)
        if self.height() < need:
            self.resize(max(self.width(), 900), need)

    def showEvent(self, ev):
        super().showEvent(ev)
        self._sync_min_size()
        QTimer.singleShot(0, self._sync_min_size)

    def _qss(self, pal: dict) -> str:
        # 卡片 / rail 的底色按皮肤深浅算一个很淡的叠加色，免得两种皮肤共用一套硬编码
        bg = str(pal["menu_bg"]).lstrip("#")
        try:
            r, g, b = int(bg[0:2], 16), int(bg[2:4], 16), int(bg[4:6], 16)
            dark = (r * 299 + g * 587 + b * 114) / 1000 < 128
        except Exception:
            dark = True
        card = "rgba(255,255,255,0.045)" if dark else "rgba(16,24,40,0.035)"
        rail = "rgba(255,255,255,0.06)" if dark else "rgba(16,24,40,0.05)"
        return (
            "QDialog{background:%(menu_bg)s;}"
            "QLabel{color:%(menu_fg)s;font-size:13px;}"
            "QLabel#title{color:%(title)s;font-size:17px;font-weight:600;}"
        "QLabel#ver{color:%(hint)s;font-size:12px;padding-top:4px;}"
            "QLabel#hint{color:%(hint)s;font-size:12px;}"
            "QLabel#field{color:%(menu_fg)s;font-size:13px;}"
            "QLabel#value{color:%(hint)s;font-size:12px;}"
            "QLabel#railhead{color:%(hint)s;font-size:11px;font-weight:600;"
            "letter-spacing:1px;padding:2px 2px 0 2px;}"
            "QLabel#swatch{border:1px solid %(menu_border)s;border-radius:10px;"
            "background:transparent;}"
            "QFrame#card{background:%(card)s;border:1px solid %(menu_border)s;"
            "border-radius:12px;}"
            "QFrame#rail{background:%(rail)s;border:1px solid %(menu_border)s;"
            "border-radius:12px;}"
            "QPushButton{background:transparent;border:1px solid %(menu_border)s;"
            "border-radius:8px;color:%(menu_fg)s;font-size:13px;padding:0 14px;}"
            "QPushButton:hover{background:%(menu_border)s;}"
            "QPushButton:disabled{color:%(hint)s;}"
            "QPushButton#primary{background:%(menu_accent)s;border-color:%(menu_accent)s;color:#FFFFFF;}"
            "QPushButton#primary:hover{background:%(menu_accent)s;}"
            "QPushButton#tab{padding:0 12px;font-size:13px;text-align:left;"
            "border-color:transparent;background:transparent;}"
            "QPushButton#tab:hover{background:%(card)s;}"
            "QPushButton#tab:checked{background:%(menu_accent)s;border-color:%(menu_accent)s;"
            "color:#FFFFFF;}"
            "QPushButton#tab:disabled{color:%(hint)s;}"
            "QPushButton#toptab{padding:0 16px;font-size:13px;border-radius:15px;"
            "background:transparent;border-color:transparent;color:%(hint)s;}"
            "QPushButton#toptab:hover{background:%(card)s;color:%(menu_fg)s;}"
            "QPushButton#toptab:checked{background:%(card)s;border-color:%(menu_border)s;"
            "color:%(menu_fg)s;font-weight:600;}"
            "QPushButton#topadd{padding:0 14px;font-size:13px;border-radius:15px;"
            "background:transparent;border:1px solid %(menu_border)s;color:%(hint)s;}"
            "QPushButton#topadd:hover{background:%(card)s;color:%(menu_fg)s;}"
            "QPushButton#topadd:disabled{color:%(hint)s;border-color:transparent;}"
            "QPushButton#danger{color:#E86A6A;border-color:rgba(232,106,106,120);}"
            "QPushButton#danger:hover{background:rgba(232,106,106,40);}"
            "QPushButton#helpbtn{padding:0;border-radius:13px;font-size:13px;"
            "font-weight:600;color:%(hint)s;background:transparent;"
            "border:1px solid %(menu_border)s;}"
            "QPushButton#helpbtn:hover{background:%(menu_accent)s;color:#FFFFFF;"
            "border-color:%(menu_accent)s;}"
            "QLineEdit{background:transparent;border:1px solid %(menu_border)s;"
            "border-radius:8px;color:%(menu_fg)s;font-size:13px;padding:0 10px;}"
            "QListWidget#winlist{background:%(card)s;border:1px solid %(menu_border)s;"
            "border-radius:8px;color:%(menu_fg)s;font-size:12px;outline:none;}"
            "QListWidget#winlist::item{padding:3px 8px;border-radius:6px;}"
            "QListWidget#winlist::item:selected{background:%(menu_accent)s;color:#FFFFFF;}"
            "QComboBox{background:transparent;border:1px solid %(menu_border)s;border-radius:8px;"
            "color:%(menu_fg)s;font-size:13px;padding:0 10px;}"
            "QComboBox::drop-down{border:none;width:20px;}"
            "QComboBox QAbstractItemView{background:%(menu_bg)s;color:%(menu_fg)s;"
            "border:1px solid %(menu_border)s;selection-background-color:%(menu_accent)s;"
            "selection-color:#FFFFFF;outline:none;}"
            "QCheckBox{color:%(menu_fg)s;font-size:13px;spacing:6px;}"
            "QCheckBox::indicator{width:14px;height:14px;border:1px solid %(menu_border)s;"
            "border-radius:4px;background:transparent;}"
            "QCheckBox::indicator:checked{background:%(menu_accent)s;border-color:%(menu_accent)s;}"
            "QSlider::groove:horizontal{height:4px;border-radius:2px;background:%(menu_border)s;}"
            "QSlider::sub-page:horizontal{height:4px;border-radius:2px;background:%(menu_accent)s;}"
            "QSlider::handle:horizontal{width:14px;height:14px;margin:-6px 0;border-radius:7px;"
            "background:%(menu_accent)s;}"
            "QSlider:disabled::groove:horizontal{background:%(menu_border)s;}"
            "QSlider:disabled::handle:horizontal{background:%(menu_border)s;}"
        ) % dict(pal, card=card, rail=rail)
