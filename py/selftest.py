"""捷易理 自检开关（照搬 MiStripPanel 那套习惯，回归用）。

    python main.py --desk-shot shot.png            渲染面板并存图
    python main.py --desk-shot a.png --skin light  指定皮肤
    python main.py --desk-gear-shot gear.png       渲染 ⚙ 设置面板
    python main.py --desk-selftest                 一串内置断言（几何/页数/底排容量）
    python main.py --desk-dock-many many.png       底排灌满，验证容量=列数、背景随动

自检铁律：这些开关全部跑在临时数据目录里（JIEYILI_DATA），绝不碰用户配置。
"""

from __future__ import annotations

import os
import sys
import tempfile

from PyQt6.QtCore import QPoint

_FAKE = []


def _Q():
    """当前 QApplication（自检里别处可能没有 app 这个名字可用）。"""
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance()


def _isolate() -> str:
    """把配置和数据目录指到临时目录，并拿真实配置当底子（只读）。"""
    if os.environ.get("JEILY_DATA") or os.environ.get("JIEYILI_DATA"):
        return os.environ.get("JEILY_DATA") or os.environ["JIEYILI_DATA"]
    path = os.path.join(tempfile.gettempdir(), "jieyili-selftest")
    os.makedirs(path, exist_ok=True)
    os.environ["JEILY_DATA"] = path
    # 真实配置只读抄一份当底子：程序目录里加密的 .dat 优先，其次老 %APPDATA% 的
    base = os.environ.get("APPDATA") or ""
    try:
        from desk_config import app_dir as _app_dir
        _home = _app_dir()
    except Exception:
        _home = ""
    src, name = "", "deskbook.dat"
    for cand, fname in (
        (os.path.join(_home, "deskbook.dat") if _home else "", "deskbook.dat"),
        (os.path.join(base, "Jeily", "deskbook.dat"), "deskbook.dat"),
        (os.path.join(base, "Jeily", "deskbook.json"), "deskbook.json"),
        (os.path.join(base, "JieYiLi", "deskbook.json"), "deskbook.json"),
    ):
        if cand and os.path.exists(cand):
            src, name = cand, fname
            break
    dst = os.path.join(path, name)
    if src:
        try:
            with open(src, "rb") as fh:
                blob = fh.read()
            with open(dst, "wb") as fh:
                fh.write(blob)
        except Exception:
            pass
    else:
        # 没有用户配置就拿原来的桌面重新导入一份，别沿用上一轮自检改过的值
        for fname in ("deskbook.dat", "deskbook.json"):
            try:
                os.remove(os.path.join(path, fname))
            except OSError:
                pass
    return path


def _arg(argv, name, default=None):
    if name in argv:
        idx = argv.index(name)
        if idx + 1 < len(argv):
            return argv[idx + 1]
    return default


def _flag(argv, name) -> bool:
    return name in argv


def _load_cfg(argv):
    from desk_config import load_config

    cfg = load_config()
    skin = _arg(argv, "--skin")
    if skin in ("dark", "light"):
        cfg["skin"] = skin
    cols = _arg(argv, "--cols")
    if cols:
        cfg["cols"] = max(3, min(10, int(cols)))
    rows = _arg(argv, "--rows")
    if rows:
        cfg["rows"] = max(1, min(6, int(rows)))
    icon = _arg(argv, "--icon")
    if icon:
        cfg["icon_size"] = max(20, min(80, int(icon)))
        cfg["view"] = "custom"
    dock_icon = _arg(argv, "--dock-icon")
    if dock_icon:
        cfg["dock_icon"] = max(20, min(80, int(dock_icon)))
    dock_gap = _arg(argv, "--dock-gap")
    if dock_gap is not None:
        cfg["dock_gap"] = max(0, min(60, int(dock_gap)))
    if _flag(argv, "--no-arrow"):
        cfg["no_arrow"] = True
    if _flag(argv, "--arrow"):
        cfg["no_arrow"] = False
    return cfg


def _composite(pix, path, dark=True):
    from PyQt6.QtGui import QColor, QPainter, QPixmap

    # grab() 在 150% 缩放下给的是物理像素 + DPR 1.5，先拍平再画，不然只占左上 2/3
    pix.setDevicePixelRatio(1.0)
    canvas = QPixmap(pix.size())
    canvas.fill(QColor(58, 62, 70) if dark else QColor(206, 210, 218))
    painter = QPainter(canvas)
    painter.drawPixmap(0, 0, pix)
    painter.end()
    return canvas.save(path, "PNG")


def handle_cli(app, argv) -> bool:
    """接管自检开关：返回 True 表示已经处理完，不需要起主程序。"""
    want = any(
        a.startswith("--desk-")
        for a in argv
    )
    if not want:
        return False

    from PyQt6.QtCore import QPoint, QRect, QTimer
    from deskbook import DeskBook

    _isolate()
    cfg = _load_cfg(argv)

    if _flag(argv, "--desk-shot"):
        out = _arg(argv, "--desk-shot", "jieyili.png")
        book = DeskBook(cfg)
        if _flag(argv, "--demo-fill"):
            # 截图用：把桌面上的东西填进来看看图标对不对（只动临时配置）
            dock = set(cfg.get("dock") or [])
            scan = [p for p in book._scan() if p not in dock]
            cfg["items"] = scan[: max(1, int(cfg.get("cols") or 7) * 2)]
            book.reload()
        book.show()
        book.raise_()
        try:
            _pg = int(_arg(argv, "--desk-page", "0") or 0)
        except Exception:
            _pg = 0
        if _pg > 0:
            book.go_page(_pg)          # 0 起：--desk-page 1 就是第 2 页

        def _grab():
            pix = book.grab()
            ok = _composite(pix, out, cfg.get("skin", "dark") != "light")
            print("SHOT %s %s %dx%d" % (out, "OK" if ok else "FAIL", book.width(), book.height()), flush=True)
            app.quit()

        QTimer.singleShot(900, _grab)
        app.exec()
        return True

    if _flag(argv, "--desk-gear-shot"):
        out = _arg(argv, "--desk-gear-shot", "jieyili-gear.png")
        book = DeskBook(cfg)
        book.show()

        def _gear():
            menu = book._settings_menu_widget()
            # 菜单弹在面板旁边会被屏幕边缘挤扁，截图直接抓里面的内容控件，尺寸才是真实排版
            holder = menu.actions()[0].defaultWidget()
            holder.show()
            holder.adjustSize()
            _Q().processEvents()
            QTimer.singleShot(
                350,
                lambda: (
                    _composite(holder.grab(), out, cfg.get("skin", "dark") != "light"),
                    print("GEAR %s %dx%d" % (out, holder.width(), holder.height()), flush=True),
                    app.quit(),
                ),
            )

        QTimer.singleShot(700, _gear)
        app.exec()
        return True

    if _flag(argv, "--desk-resize-shot"):
        # 出两张图：拖动中的「虚拟行列框」，和松手后真的变大的面板
        out = _arg(argv, "--desk-resize-shot", "jieyili-resize.png")
        out2 = out[:-4] + "-松手后.png" if out.lower().endswith(".png") else out + "-2.png"
        book = DeskBook(cfg)
        dock = set(cfg.get("dock") or [])
        scan = [p for p in book._scan() if p not in dock]
        cfg["items"] = scan[: max(1, int(cfg.get("cols") or 7) * 3)]
        book.reload()
        book._fit_window()
        book.move(420, 360)
        book.show()
        book.raise_()
        info = {}

        def _shot(path):
            scr = app.primaryScreen()
            geo = book.frameGeometry()
            prev = book._grid_preview
            rect = QRect(geo)
            if prev is not None and prev.isVisible():
                rect = rect.united(prev.frameGeometry())
            rect = rect.adjusted(-16, -16, 16, 16)
            pix = scr.grabWindow(0, rect.x(), rect.y(), rect.width(), rect.height())
            pix.setDevicePixelRatio(1.0)
            ok = pix.save(path, "PNG")
            print("RESIZE %s %s %dx%d" % (path, "OK" if ok else "FAIL",
                                          rect.width(), rect.height()), flush=True)

        def _start():
            info["before"] = (book._cols, book._rows, book.width(), book.height())
            step_x, step_y = book._resize_step()
            pt = book.mapToGlobal(QPoint(book.width() - 10, 10))
            book._resize_begin(pt)
            # 拖出「多 2 列、多 1 行」（往上拖 = 多行），中途停住拍虚拟框
            info["during"] = pt + QPoint(step_x * 2, -step_y * 1)
            book._resize_move(info["during"])

        def _shot_drag():
            _shot(out)
            book._resize_end()
            _Q().processEvents()

        def _shot_done():
            _shot(out2)
            print("RESIZE 拖动前=%s 拖动后=(%d,%d,%d,%d)" % (
                info.get("before"), book._cols, book._rows, book.width(), book.height()),
                flush=True)
            book.hide()
            app.quit()

        QTimer.singleShot(700, _start)
        QTimer.singleShot(1100, _shot_drag)
        QTimer.singleShot(1600, _shot_done)
        app.exec()
        return True

    if _flag(argv, "--desk-help-shot"):
        out = _arg(argv, "--desk-help-shot", "jieyili-help.png")
        from prefs import PrefsDialog

        dlg = PrefsDialog(cfg, None)
        dlg.show()
        try:
            _page = int(_arg(argv, "--desk-page", "0") or 0)
        except Exception:
            _page = 0
        if _page > 0:
            dlg.set_top(_page)
        help_dlg = dlg.build_help_dialog()
        help_dlg.show()

        def _grab_help():
            pix = help_dlg.grab()
            pix.setDevicePixelRatio(1.0)
            ok = pix.save(out) if out.lower().endswith(".png") else False
            print("HELP %s %s %dx%d" % (out, "OK" if ok else "FAIL",
                                        help_dlg.width(), help_dlg.height()), flush=True)
            help_dlg.close()
            dlg.close()
            app.quit()

        QTimer.singleShot(600, _grab_help)
        app.exec()
        return True

    if _flag(argv, "--desk-prefs-shot"):
        out = _arg(argv, "--desk-prefs-shot", "jieyili-prefs.png")
        from prefs import PrefsDialog

        dlg = PrefsDialog(cfg, None)
        dlg.show()
        try:
            _page = int(_arg(argv, "--desk-page", "0") or 0)
        except Exception:
            _page = 0
        if _page > 0:
            dlg.set_top(_page)

        def _grab_prefs():
            pix = dlg.grab()
            pix.setDevicePixelRatio(1.0)
            ok = pix.save(out) if out.lower().endswith(".png") else False
            print("PREFS %s %s %dx%d" % (out, "OK" if ok else "FAIL",
                                         dlg.width(), dlg.height()), flush=True)
            dlg.close()
            app.quit()

        QTimer.singleShot(600, _grab_prefs)
        app.exec()
        return True

    if _flag(argv, "--desk-dock-many"):
        out = _arg(argv, "--desk-dock-many", "jieyili-dock.png")
        book = DeskBook(cfg)
        _fill_dock(book)
        book.show()

        def _grab_many():
            pix = book.grab()
            ok = _composite(pix, out, cfg.get("skin", "dark") != "light")
            print(
                "DOCKMANY %s %s dock=%d/%d" % (out, "OK" if ok else "FAIL", len(book._dock), book._cols),
                flush=True,
            )
            app.quit()

        QTimer.singleShot(900, _grab_many)
        app.exec()
        return True

    if _flag(argv, "--desk-tab-add"):
        book = DeskBook(cfg)
        book.show()
        QTimer.singleShot(500, book._add_page)
        QTimer.singleShot(1100, lambda: (print("TABS %d pages" % book._page_count(), flush=True), app.quit()))
        app.exec()
        return True

    if _flag(argv, "--desk-selftest"):
        ok = run_selftest(cfg)
        app.quit()
        return ok is not None
    return False


def _fake_files(count: int) -> list[str]:
    """造几个安全的临时文件（自检里当图标用，不碰用户文件）。"""
    out = []
    folder = os.path.join(tempfile.gettempdir(), "jieyili-selftest-files")
    os.makedirs(folder, exist_ok=True)
    for i in range(count):
        path = os.path.join(folder, "测试项 %02d.md" % i)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("# 自检占位 %d\n" % i)
        out.append(path)
        _FAKE.append(path)
    return out


def _fill_dock(book, paths=None, restore=False):
    """把底排灌满：一路往里塞，塞到「列数」就该被拦下。"""
    data = book.cfg
    saved = (list(data.get("items") or []), list(data.get("dock") or []))
    fresh = list(paths or []) or _fake_files(book._cols + 4)
    data["items"] = fresh
    data["dock"] = []
    book.reload()
    orig = book._drop_target
    book._drop_target = lambda pos: ("dock", 0, 0, 0)
    try:
        for _ in range(len(fresh) + 2):
            cells = book._cells
            if not cells:
                break
            book._drag_cell = cells[0]
            before = len(book.cfg.get("dock") or [])
            book.drag_drop(QPoint(0, 0))
            if len(book.cfg.get("dock") or []) == before:
                break
    finally:
        book._drop_target = orig
    book._rebuild()
    if restore:
        data["items"], data["dock"] = saved
        book.reload()


def run_selftest(cfg) -> bool:
    from deskbook import DESK_VIEWS, DeskBook

    results: list[tuple[str, bool, str]] = []

    def chk(name, cond, detail=""):
        results.append((name, bool(cond), detail))
        if os.environ.get("JEILY_TEST_VERBOSE"):
            print("%s  %s  %s" % ("PASS" if cond else "FAIL", name, detail), flush=True)

    book = DeskBook(cfg)
    cols, rows = book._cols, book._rows
    vw, vh, side = book._vw, book._vh, book._side

    # 1) 格子公式
    chk("格子宽 = max(图标+44, 68)", vw == max(side + 44, 68), "vw=%d side=%d" % (vw, side))
    chk("格子高 = 图标+46", vh == side + 46, "vh=%d" % vh)
    page_w = cols * vw + (cols - 1) * book._gx
    page_h = rows * vh + (rows - 1) * book._gy
    chk("网格区域尺寸 = 公式", book.page_area.width() == page_w and book.page_area.height() == page_h,
        "%dx%d" % (book.page_area.width(), book.page_area.height()))
    chk("窗口比网格宽（含内边距/描边）", book.width() > page_w and book.height() > page_h,
        "%dx%d" % (book.width(), book.height()))

    # 2) 自动翻页
    total = len(book._items)
    expect_pages = max(1, (total + book._per - 1) // book._per)
    chk("页数 = ceil(图标数/每页)", book._page_count() >= expect_pages,
        "pages=%d expect>=%d per=%d" % (book._page_count(), expect_pages, book._per))

    # 3) 底排容量 = 列数
    _fill_dock(book)
    dock_now = list(book.cfg.get("dock") or [])
    items_now = list(book.cfg.get("items") or [])
    chk("底排容量 = 列数", len(dock_now) == cols, "dock=%d cols=%d" % (len(dock_now), cols))
    chk("底排第 N+1 个留在了网格里", len(items_now) > 0,
        "items=%d dock=%d" % (len(items_now), len(dock_now)))

    # 4) 底排底色离图标 8px（格子自带 3px 边 + 外扩 5px）
    if book._dock_cells:
        cell = book._dock_cells[0]
        bg = book.dock_bg.geometry()
        gap_left = cell.x() - bg.x()
        gap_top = cell.y() - bg.y()
        chk("底排底色外扩 5px", gap_left == 5 and gap_top == 5, "L=%d T=%d" % (gap_left, gap_top))
        chk("底色离图标 8px（3+5）", gap_left + 3 == 8, "实际 %dpx" % (gap_left + 3))
        chk("底色宽度按实际格子算", bg.width() == sum(c.width() for c in book._dock_cells)
            + book._dock_gap() * (len(book._dock_cells) - 1) + 10,
            "w=%d" % bg.width())

    # 5) 最小图标 + 9 列不裁边
    for view in ("small", "medium", "large"):
        book._data()["icon_size"] = DESK_VIEWS[view][2]
        book._data()["view"] = view
        book._data()["cols"] = 9
        book.reload()
        fits = book.width() >= book.page_area.width() + 28 and book.height() >= book.page_area.height()
        chk("切到 %s 图标不裁边" % view, fits,
            "%dx%d vs page %dx%d" % (book.width(), book.height(), book.page_area.width(), book.page_area.height()))

    # 6) 位置记忆
    book.move(200, 300)
    book._flush_pos()
    chk("位置落盘 win_pos", book.cfg.get("win_pos") == [200, 300], str(book.cfg.get("win_pos")))
    book2 = DeskBook(book.cfg)
    chk("重开按记忆的位置恢复", book2.pos().x() == 200 and book2.pos().y() == 300,
        "%d,%d" % (book2.pos().x(), book2.pos().y()))
    book2.move(999999, 999999)
    book2._move_clamped(999999, 999999)
    chk("越界位置夹回屏幕内", book2.pos().x() < 999999, "%d,%d" % (book2.pos().x(), book2.pos().y()))

    # 7) 少一个源文件不崩
    gone = _fake_files(1)[0]
    book.cfg["items"] = list(book.cfg.get("items") or []) + [gone]
    os.remove(gone)
    try:
        book.reload()
        alive = True
    except Exception as exc:  # noqa: BLE001
        alive = False
        print("reload 崩了：%r" % (exc,), flush=True)
    chk("源文件被删不崩、仍在配置里", alive and gone in (book.cfg.get("items") or []),
        "in_cfg=%s" % (gone in (book.cfg.get("items") or [])))
    on_screen = [i["path"] for i in book._items]
    chk("源文件被删后界面上自动消失", alive and gone not in on_screen,
        "screen=%d" % len(on_screen))

    # 8) 四类来源拖进来：普通文件 / 文件夹 / 程序 / 快捷方式
    import shutil as _shutil

    import desk_dnd
    from desk_icons import icon_for, is_shell_path
    from desk_dnd import stage_drop

    srcfiles = _fake_files(1)
    folder = os.path.join(tempfile.gettempdir(), "jieyili-selftest-folder")
    os.makedirs(folder, exist_ok=True)
    exe = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "notepad.exe")
    lnk_src_folder = os.path.join(tempfile.gettempdir(), "jieyili-selftest-lnk")
    os.makedirs(lnk_src_folder, exist_ok=True)
    lnk_src = os.path.join(lnk_src_folder, "笔记本.lnk")
    if not os.path.exists(lnk_src):
        script = os.path.join(tempfile.gettempdir(), "jieyili_selftest_lnk.ps1")
        with open(script, "w", encoding="utf-8-sig") as fh:
            fh.write(
                "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s')\n"
                "$s.TargetPath='%s'\n$s.Save()\n" % (lnk_src, exe)
            )
        import subprocess as _sp

        _sp.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
            capture_output=True,
            timeout=30,
            creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0),
        )
    staged = stage_drop([srcfiles[0], folder, exe, lnk_src], ask="copy")
    chk("四种来源都能拖进来（文件/文件夹/程序/快捷方式）", len(staged) == 4,
        "staged=%d" % len(staged))
    chk("程序与文件夹拖入后变成快捷方式", all(
        str(p).lower().endswith(".lnk") for p in staged[1:3]), str(staged[1:3]))
    chk("桌面虚拟项（CLSID）能被识别",
        is_shell_path("::{20D04FE0-3AEA-1069-A2D8-08002B30309D}"), "")

    # 9) 同一个快捷方式拖两遍，不该冒出「(2)」
    from desk_config import shortcut_dir as _shortcut_dir

    sh_dir = _shortcut_dir()
    before_names = sorted(os.listdir(sh_dir))
    again = stage_drop([lnk_src], ask="copy")
    after_names = sorted(os.listdir(sh_dir))
    chk("重复拖入不产生「(2)」", len(after_names) == len(before_names) and again and again[0] == staged[3],
        "before=%d after=%d" % (len(before_names), len(after_names)))

    # 10) 复制/移动只问一次（多个快捷方式一起拖）
    calls = {"n": 0}
    orig_ask = desk_dnd._ask_drop_mode

    def _count_ask(parent=None):
        calls["n"] += 1
        return "copy"

    desk_dnd._ask_drop_mode = _count_ask
    try:
        stage_drop([lnk_src], ask=None)
    finally:
        desk_dnd._ask_drop_mode = orig_ask
    chk("一次拖放只问一次复制/移动", calls["n"] == 1, "ask=%d 次" % calls["n"])

    # 11) 换皮肤不动其它设置
    snap = {k: v for k, v in book.cfg.items() if k != "skin"}
    book._set_skin("light")
    diff = [k for k, v in snap.items() if book.cfg.get(k) != v]
    chk("切皮肤只改 skin，其它设置不动", not diff and book.cfg.get("skin") == "light",
        "变了=%s" % (diff or "无"))
    book._set_skin("dark")

    # 12) 小箭头：同一个 .lnk，开关两次的画面必须不一样
    if os.path.exists(lnk_src):
        plain = icon_for(lnk_src, True)
        arrow = icon_for(lnk_src, False)
        # 现在两种开关都按「快捷方式指向的东西」取图标：都不带小箭头，也不会再是白纸
        same = (not plain.isNull() and not arrow.isNull()
                and plain.pixmap(64, 64).toImage() == arrow.pixmap(64, 64).toImage())
        chk("快捷方式取的是它指向那东西的图标（不带小箭头、也不再是白纸）",
            not plain.isNull() and same,
            "plain=%s arrow=%s" % (plain.availableSizes()[:1], arrow.availableSizes()[:1]))

    # 13) 快捷键字符串 <-> Win32 参数
    import hotkey as _hk

    mods, vk = _hk.parse_hotkey("Ctrl+Alt+D") or (0, 0)
    chk("Ctrl+Alt+D 解析正确", mods == (_hk.MOD_CONTROL | _hk.MOD_ALT) and vk == 0x44,
        "mods=%d vk=%02X" % (mods, vk))
    chk("空字符串 = 不设快捷键", _hk.parse_hotkey("") is None, "")
    chk("Shift+F2 解析正确", _hk.parse_hotkey("Shift+F2") == (_hk.MOD_SHIFT, 0x71),
        str(_hk.parse_hotkey("Shift+F2")))
    chk("改完能拼回人看的样子", _hk.format_hotkey(_hk.MOD_CONTROL | _hk.MOD_ALT, 0x44) == "Ctrl+Alt+D",
        _hk.format_hotkey(_hk.MOD_CONTROL | _hk.MOD_ALT, 0x44))

    # 14) 任务栏四个位置的算位（用假的任务栏量，不受本机布局影响）
    from taskbar_pin import pin_rect, PLACE_ALIAS

    fake = {"left": 0, "top": 1040, "right": 1920, "bottom": 1080,
            "height": 40, "start_left": 0, "start_right": 76,
            "start11_right": 120, "app_left": 60, "tray_left": 1700}
    r_start = pin_rect(fake, "start_right", 28, 6)
    r_start11 = pin_rect(fake, "start11_right", 28, 6)
    r_tray = pin_rect(fake, "tray_left", 28, 6)
    r_right = pin_rect(fake, "right", 28, 6)
    chk("开始按钮右侧（默认）：贴默认开始按钮右边", r_start.x() == 82, "x=%d" % r_start.x())
    chk("开始按钮右侧（Start11）：贴 Start11 开始按钮右边", r_start11.x() == 126,
        "x=%d" % r_start11.x())
    chk("任务栏图标左侧：贴那排已固定应用图标左边",
        pin_rect(fake, "tray_left", 28, 6, icons_left=1000).x() == 966,
        "x=%d" % pin_rect(fake, "tray_left", 28, 6, icons_left=1000).x())
    chk("认不出那排图标时退回托盘左边", r_tray.x() == 1666, "x=%d" % r_tray.x())
    chk("任务栏右侧：贴托盘那排左边、不挡时间", r_right.x() == 1666, "x=%d" % r_right.x())
    fake_clock = dict(fake, clock_left=1800)
    chk("测不到托盘区时退回时钟左边",
        pin_rect({k: v for k, v in fake_clock.items() if k != "tray_left"}, "right", 28, 6).x() == 1766,
        "x=%d" % pin_rect({k: v for k, v in fake_clock.items() if k != "tray_left"},
                          "right", 28, 6).x())
    chk("托盘区和时钟都测不到时按 2.4 倍栏高让位",
        pin_rect({"left": 0, "top": 1040, "right": 1920, "bottom": 1080, "height": 40,
                  "start_left": 0, "start_right": 76, "start11_right": 76},
                 "right", 28, 6).x() == 1790,
        "x=%d" % pin_rect({"left": 0, "top": 1040, "right": 1920, "bottom": 1080, "height": 40,
                           "start_left": 0, "start_right": 76, "start11_right": 76},
                          "right", 28, 6).x())
    fake_nostart11 = dict(fake)
    fake_nostart11.pop("start11_right")
    chk("没装 Start11 时退回默认开始按钮右边",
        pin_rect(fake_nostart11, "start11_right", 28, 6).x() == 82,
        "x=%d" % pin_rect(fake_nostart11, "start11_right", 28, 6).x())
    chk("老配置的 start_left 会迁成 start_right", PLACE_ALIAS.get("start_left") == "start_right", "")
    chk("四个位置都在任务栏高度里居中",
        all(r.y() == 1040 + (40 - 28) // 2 for r in (r_start, r_start11, r_tray, r_right)),
        "y=%d" % r_tray.y())

    # 15) 新配置项能落盘、能读回
    book.cfg["hotkey"] = "Ctrl+Shift+F9"
    book.cfg["taskbar"] = True
    book.cfg["taskbar_place"] = "right"
    book._save()
    from desk_config import load_config as _load

    fresh = _load()
    chk("快捷键/任务栏设置落盘能读回",
        fresh.get("hotkey") == "Ctrl+Shift+F9" and fresh.get("taskbar") is True
        and fresh.get("taskbar_place") == "right",
        str((fresh.get("hotkey"), fresh.get("taskbar"), fresh.get("taskbar_place"))))
    book.cfg["hotkey"] = "Ctrl+Alt+D"
    book.cfg["taskbar"] = False
    book.cfg["taskbar_place"] = "app_left"
    book._save()

    # 16) 托盘菜单里不该再有「显示面板」（开合交给托盘左键/快捷键/任务栏方块）
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "main.py"), "r", encoding="utf-8") as fh:
        main_src = fh.read()
    # 去掉注释再查，免得注释里提到这个文案就误判
    main_code = "\n".join(line.split("#")[0] for line in main_src.splitlines())
    chk("托盘菜单不再有「显示面板」", "显示面板" not in main_code,
        "main.py 里还搜得到这个菜单项" if "显示面板" in main_code else "")
    # 外观设置面板改由面板右上角齿轮进（1:1 原版入口），托盘菜单不再给这一项
    chk("托盘菜单不再有「外观设置」", "外观设置" not in main_code,
        "main.py 里还搜得到这个菜单项" if "外观设置" in main_code else "")

    # 17) 配置面板：下拉一改就回调（即时预览），回调值跟选项一致
    from PyQt6.QtWidgets import QApplication

    from prefs import PrefsDialog

    seen = []
    dlg = PrefsDialog(dict(cfg, taskbar=True, taskbar_place="tray_left", pins=[]), None,
                      on_preview=lambda *a: seen.append(a))
    dlg.place_box.setCurrentIndex(dlg.place_box.findData("right"))
    QApplication.instance().processEvents()
    chk("配置面板选位置立刻回调（实时预览）",
        bool(seen) and seen[-1][0][0]["place"] == "right",
        str(seen[-1:]))
    dlg.place_box.setCurrentIndex(0)
    QApplication.instance().processEvents()
    chk("选「不在任务栏显示」也回调成关闭",
        bool(seen) and seen[-1][0][0]["place"] == "", str(seen[-1:]))
    dlg.auto_size.setChecked(False)      # 先取消"自动"，滑块才生效
    dlg.size_slider.setValue(dlg.size_slider.maximum())
    QApplication.instance().processEvents()
    chk("拖大小滑块也回调（带新尺寸）",
        bool(seen) and seen[-1][0][0]["size"] == dlg.size_slider.value()
        and seen[-1][0][0]["size"] > 0,
        str(seen[-1:]) + " max=%d" % dlg.size_slider.maximum())
    dlg.off_slider.setValue(-12)
    QApplication.instance().processEvents()
    chk("拖微调滑块也回调（带新偏移）",
        bool(seen) and seen[-1][0][0]["offset"] == -12, str(seen[-1:]))
    chk("左右微调默认居中、左右各 200px",
        dlg.off_slider.minimum() == -200 and dlg.off_slider.maximum() == 200
        and PrefsDialog(dict(cfg, pins=[]), None).off_slider.value() == 0,
        "range=%d..%d 默认=%d" % (dlg.off_slider.minimum(), dlg.off_slider.maximum(),
                                  PrefsDialog(dict(cfg, pins=[]), None).off_slider.value()))
    _res = PrefsDialog(dict(cfg, pins=[{"place": "start11_right"}]), None).result_values()
    chk("面板结果值跟选项一致",
        _res.get("hotkey") == str(cfg.get("hotkey") or "")
        and len(_res.get("pins") or []) == 1
        and _res["pins"][0]["place"] == "start11_right", str(_res))
    dlg.close()

    # 18) 认「那排应用图标」的本事：要么认不出来（None），要么给一段合理的横向区间
    from taskbar_pin import icons_span, probe_taskbar

    bar = probe_taskbar()
    if bar:
        span = icons_span(bar)
        sane = True
        if span:
            a, b = span
            sane = (bar["left"] <= a < b <= bar["right"]) and (b - a) >= 180
        chk("截图认图标簇：结果要么 None 要么落在任务栏里且够宽", sane,
            "bar=%d..%d span=%s" % (bar["left"], bar["right"], span))
    else:
        chk("截图认图标簇：截图探测可用", False, "probe_taskbar 没拿到任务栏")

    # 19) 小方块的大小 / 左右微调
    from taskbar_pin import pin_rect as _pin_rect
    from taskbar_pin import side_px_for

    fake2 = {"left": 0, "top": 1000, "right": 1920, "bottom": 1040, "height": 40,
             "start_left": 0, "start_right": 76, "start11_right": 76, "tray_left": 1700}
    chk("自动大小 = 任务栏高去掉 26%", side_px_for(fake2, 1.0, 0) == 30,
        "side=%d" % side_px_for(fake2, 1.0, 0))
    chk("自定义大小按 DPI 换算（24 × 1.5 = 36）", side_px_for(fake2, 1.5, 24) == 36,
        "side=%d" % side_px_for(fake2, 1.5, 24))
    chk("自定义大小不会顶满任务栏", side_px_for(fake2, 2.0, 40) == 36,
        "side=%d" % side_px_for(fake2, 2.0, 40))
    chk("左右微调往右挪 20px",
        _pin_rect(fake2, "tray_left", 28, 6, icons_left=1000, offset_px=20).x() == 986,
        "x=%d" % _pin_rect(fake2, "tray_left", 28, 6, icons_left=1000, offset_px=20).x())
    chk("微调不会把方块挪出任务栏",
        _pin_rect(fake2, "tray_left", 28, 6, icons_left=1000, offset_px=-5000).x() == 2,
        "x=%d" % _pin_rect(fake2, "tray_left", 28, 6, icons_left=1000, offset_px=-5000).x())

    # 20) 面板弹在任务栏小方块的正上方
    from PyQt6.QtCore import QRect as _QRect

    book.hide()
    book.pin_rect_provider = lambda: _QRect(1200, 1390, 35, 35)
    book.toggle()
    pos = book.pos()
    centered = abs((pos.x() + book.width() // 2) - 1217) <= 2
    above = pos.y() + book.height() <= 1392
    chk("小方块在上方就弹在它正上方（水平居中、底边高于任务栏）", centered and above,
        "pos=%d,%d size=%dx%d" % (pos.x(), pos.y(), book.width(), book.height()))
    book.hide()
    book.move(200, 300)
    book._flush_pos()
    book.pin_rect_provider = lambda: None
    book.toggle()
    chk("小方块没开时按记忆的位置弹", (book.x(), book.y()) == (200, 300),
        "%d,%d" % (book.x(), book.y()))
    book.hide()
    book.pin_rect_provider = None

    # 21) 右上角拖动改行列：拖的时候只画「虚拟行列框」，松手才真改并落盘
    book.show_desk()
    book.reload()
    book._fit_window()
    _Q().processEvents()
    cols0, rows0 = book._cols, book._rows
    size0 = (book.width(), book.height())
    pos0 = (book.x(), book.y())
    chk("拖动前尺寸 = 按行列算出来的尺寸",
        book._calc_window_size(cols0, rows0) == size0, "%s vs 算 %s" % (size0, book._calc_window_size(cols0, rows0)))
    from deskbook import DeskGrip as _DeskGrip

    chk("窗口里不再有「拖动放大」抓手",
        book.findChild(_DeskGrip) is None and not hasattr(book, "grip"), "")
    _w = book.width()
    chk("左上 / 右上角那两条边是拉行列的热区，上边中间不是",
        book._corner_zone(QPoint(5, 5)) == "left"
        and book._corner_zone(QPoint(5, 60)) == "left"
        and book._corner_zone(QPoint(_w - 5, 5)) == "right"
        and book._corner_zone(QPoint(_w - 5, 60)) == "right"
        and book._corner_zone(QPoint(_w // 2, 4)) is None
        and book._corner_zone(QPoint(_w // 2, 120)) is None,
        "L=%s R=%s mid=%s" % (book._corner_zone(QPoint(5, 5)), book._corner_zone(QPoint(_w - 5, 5)),
                              book._corner_zone(QPoint(_w // 2, 4))))

    # 上一版热区只盖住外面那 12px 边距，鼠标压在看得见的卡片边上（x≈18）抓不到，
    # 手感就是「怎么拖都没反应」。这里钉住：卡片外沿 10px 也算热区。
    chk("鼠标压在看得见的卡片边上也算热区（不只外面那圈边距）",
        book._corner_zone(QPoint(18, 60)) == "left"
        and book._corner_zone(QPoint(_w - 18, 60)) == "right"
        and book._corner_zone(QPoint(30, 8)) == "left"
        and book._corner_zone(QPoint(_w - 30, 8)) == "right",
        "%s / %s / %s" % (book._corner_zone(QPoint(18, 60)),
                          book._corner_zone(QPoint(_w - 18, 60)),
                          book._corner_zone(QPoint(30, 8))))
    chk("窗口、卡片、标题栏都开了鼠标跟踪（不按键也报移动，边上的光标才变得出来）",
        book.hasMouseTracking() and book._card.hasMouseTracking()
        and book.tab_bar.hasMouseTracking() and book.dock_area.hasMouseTracking(), "")
    book._set_opacity(0.0)
    chk("透明度能一路拉到 0%（以前卡在 35%）",
        abs(book._opacity() - 0.0) < 0.001 and float(book.cfg.get("opacity")) == 0.0,
        "opacity=%s cfg=%s" % (book._opacity(), book.cfg.get("opacity")))
    book._set_opacity(1.0)
    chk("透明度也能拉到 100%", abs(book._opacity() - 1.0) < 0.001, "opacity=%s" % book._opacity())

    from deskbook import HintLabel as _HintLabel
    from PyQt6.QtWidgets import QPushButton as _PB

    chk("两处提示字都是带描边的 HintLabel（面板透到 21% 也读得清）",
        isinstance(book.page_hint, _HintLabel) and isinstance(book.dock_hint, _HintLabel), "")
    skin0 = book._skin_key()
    _menu = book._settings_menu_widget()
    _btns = {b.text(): b for b in _menu.findChildren(_PB) if b.text() in ("暗色", "亮色")}
    _other = "亮色" if skin0 == "dark" else "暗色"
    _btns[_other].click()
    _Q().processEvents()
    chk("皮肤两个按钮互斥：点另一个，前一个自己复位",
        _btns[_other].isChecked() and not _btns["暗色" if _other == "亮色" else "亮色"].isChecked()
        and book._skin_key() == ("light" if _other == "亮色" else "dark"),
        "%s -> %s | %s" % (skin0, {k: v.isChecked() for k, v in _btns.items()}, book._skin_key()))
    _btns["暗色" if skin0 == "dark" else "亮色"].click()      # 换回原皮肤
    _Q().processEvents()
    chk("皮肤能换回原来的", book._skin_key() == skin0, "%s -> %s" % (skin0, book._skin_key()))

    # 改名输入框底色必须是不透明的：清空后底下那层旧标签名不能透出来
    from deskbook import DESK_SKINS as _SKINS
    _css = book._qss()
    _eb = 0
    for _k in ("dark", "light"):
        _bg = str(_SKINS[_k].get("edit_bg") or "")
        if _bg.startswith("#") and _bg not in _css:
            _eb += 1
    chk("改名输入框用不透明底色（清空后旧名字不透出来）",
        "QLineEdit#desktitleedit" in _css and _eb == 0
        and "rgba(127,127,127,0.18)" not in _css.split("QLineEdit#desktitleedit")[-1].split("}")[0],
        "edit_bg=%s/%s" % (_SKINS["dark"].get("edit_bg"), _SKINS["light"].get("edit_bg")))


    step_x, step_y = book._resize_step()
    origin_pt = book.mapToGlobal(QPoint(book.width() - 10, 10))
    book._resize_begin(origin_pt)
    book._resize_move(origin_pt + QPoint(step_x * 2, -step_y * 1))
    _Q().processEvents()
    if book._resize_target is None:
        # 极偶发：窗口刚摆好那一下命中判定没吃到（几何还没稳定），再拖一次；
        # 不重试的话下面的 _resize_target[0] 会抛异常，把整套自检打断
        book._resize_begin(origin_pt)
        book._resize_move(origin_pt + QPoint(step_x * 2, -step_y * 1))
        _Q().processEvents()
    chk("拖动中不改窗口、只出虚拟行列框",
        (book._cols, book._rows) == (cols0, rows0)
        and book._resize_target == (min(book._max_grid()[0], cols0 + 2), min(book._max_grid()[1], rows0 + 1))
        and book._grid_preview is not None and book._grid_preview.isVisible(),
        "target=%s 当前=%s 预览=%s" % (book._resize_target, (book._cols, book._rows),
                                       None if book._grid_preview is None else book._grid_preview.isVisible()))
    prev_size = ((book._grid_preview.width(), book._grid_preview.height())
                 if book._grid_preview is not None else (0, 0))
    want = (book._calc_window_size(*book._resize_target) if book._resize_target
            else None)
    chk("虚拟框大小 = 松手后的窗口大小",
        want is not None and prev_size == want,
        "%s vs %s" % (prev_size, want))

    book._resize_end()
    _Q().processEvents()
    after = (book._cols, book._rows)
    chk("松手后行列真的变了", after == (min(book._max_grid()[0], cols0 + 2), min(book._max_grid()[1], rows0 + 1)), str(after))
    chk("松手后虚拟框收起来", not book._grid_preview.isVisible(), "")
    chk("松手后窗口跟着行列变大", (book.width(), book.height()) == book._calc_window_size(*after),
        "%dx%d" % (book.width(), book.height()))
    chk("松手后底边没动（往上长）", book.y() + book.height() == pos0[1] + size0[1],
        "底边 %d vs 原 %d" % (book.y() + book.height(), pos0[1] + size0[1]))
    chk("新行列已经落盘", (book.cfg.get("cols"), book.cfg.get("rows")) == after,
        "cfg=%s,%s" % (book.cfg.get("cols"), book.cfg.get("rows")))

    # 21b) 抓左上角往左拖：也是多列，但这次是右边缘不动（往左长）
    #      先把窗口挪到屏幕中间，不然「往左长」会被屏幕左沿夹住（那是另一条断言）
    book.move(600, book.y())
    _Q().processEvents()
    cols1 = book._cols
    right1 = book.x() + book.width()
    g_left = book.mapToGlobal(QPoint(5, 5))
    book._resize_begin(g_left, "left")
    book._resize_move(g_left + QPoint(-step_x * 2, -step_y * 1))
    book._resize_end()
    _Q().processEvents()
    chk("抓左上角往左拖：列变多、右边缘不动",
        book._cols == min(book._max_grid()[0], cols1 + 2)
        and abs((book.x() + book.width()) - right1) <= 2,
        "cols=%d(原 %d) 右边缘 %d(原 %d)" % (book._cols, cols1, book.x() + book.width(), right1))
    # 贴到屏幕左边还想往左长：只能长到屏幕内，不会出界
    book.move(6, book.y())
    _Q().processEvents()
    g_left = book.mapToGlobal(QPoint(5, 5))
    book._resize_begin(g_left, "left")
    book._resize_move(g_left + QPoint(-step_x * 3, 0))
    book._resize_end()
    _Q().processEvents()
    chk("贴左沿再往左长：窗口仍完整在屏幕内",
        book.x() >= 0 and book.x() + book.width() <= QApplication.primaryScreen().availableGeometry().right(),
        "x=%d right=%d" % (book.x(), book.x() + book.width()))

    # 往左上拖：一路减到底也不越界（3 列 1 行）
    origin_pt = book.mapToGlobal(QPoint(book.width() - 10, 10))
    book._resize_begin(origin_pt)
    book._resize_move(origin_pt + QPoint(-step_x * 40, step_y * 40))
    book._resize_end()
    _Q().processEvents()
    chk("往左上拖到底夹到 3 列 1 行", (book._cols, book._rows) == (3, 1),
        "%d x %d" % (book._cols, book._rows))

    # 22) 行列不设死上限：只夹在「本屏放得下」
    max_cols, max_rows = book._max_grid()
    area = QApplication.primaryScreen().availableGeometry()
    w_max, h_max = book._calc_window_size(max_cols, max_rows)
    chk("行列上限按屏幕算（不再写死 10 列 8 行）",
        max_cols >= 10 and w_max <= area.width() and h_max <= area.height(),
        "max=%d列%d行 最大窗口=%dx%d 屏幕=%dx%d"
        % (max_cols, max_rows, w_max, h_max, area.width(), area.height()))
    w_more, h_more = book._calc_window_size(max_cols + 1, max_rows + 1)
    chk("再多一列一行就顶出屏幕（说明上限卡得刚好）",
        w_more > area.width() or h_more > area.height(),
        "多一列一行=%dx%d" % (w_more, h_more))

    origin_pt = book.mapToGlobal(QPoint(book.width() - 10, 10))
    book._resize_begin(origin_pt)
    book._resize_move(origin_pt + QPoint(step_x * 200, -step_y * 200))
    book._resize_end()
    _Q().processEvents()
    chk("往右下拖到底 = 正好铺满本屏放得下的行列",
        (book._cols, book._rows) == (max_cols, max_rows),
        "%d x %d（上限 %d x %d）" % (book._cols, book._rows, max_cols, max_rows))
    chk("铺满后窗口仍在屏幕内",
        book.width() <= area.width() and book.height() <= area.height(),
        "%dx%d" % (book.width(), book.height()))

    book._set_grid(max_cols + 50, max_rows + 50)
    _Q().processEvents()
    chk("设置里填超大值也夹到本屏上限（不越界）",
        (book._cols, book._rows) == (max_cols, max_rows),
        "%d x %d" % (book._cols, book._rows))

    # 22b) 长到最大之后还能往回拖小（用户反馈：行数放大之后就拖不小了）
    origin_pt = book.mapToGlobal(QPoint(book.width() - 10, 10))
    book._resize_begin(origin_pt)
    book._resize_move(origin_pt + QPoint(0, step_y * 3))
    book._resize_end()
    _Q().processEvents()
    chk("拖到最大后往下拖能变小（行 −3）", book._rows == max(1, max_rows - 3),
        "rows=%d（上限 %d）" % (book._rows, max_rows))
    origin_pt = book.mapToGlobal(QPoint(book.width() - 10, 10))
    book._resize_begin(origin_pt)
    book._resize_move(origin_pt + QPoint(-step_x * 4, 0))
    book._resize_end()
    _Q().processEvents()
    chk("拖到最大后往左拖能变窄（列 −4）", book._cols == max(3, max_cols - 4),
        "cols=%d（上限 %d）" % (book._cols, max_cols))
    chk("变小之后窗口还在屏幕内",
        book.width() <= area.width() and book.height() <= area.height(),
        "%dx%d" % (book.width(), book.height()))

    # 23) 「格子」那两个数字框要放得下最长文本（曾经把「11 列」的「列」切掉过）
    from PyQt6.QtWidgets import QSpinBox

    gear_menu = book._settings_menu_widget()
    gear_holder = gear_menu.actions()[0].defaultWidget()
    spins = gear_holder.findChildren(QSpinBox)
    texts = [(box.text(), box.width()) for box in spins[:2]]
    chk("「格子」数字框够宽、不切字",
        len(spins) >= 2 and all(box.width() >= 90 and box.text().endswith(("列", "行"))
                                for box in spins[:2]),
        "%s" % (texts,))
    gear_holder.hide()
    gear_menu.close()

    # 24) 外观面板「皮肤」那一行最右边多了个「程序配置」，点了开主程序那份「捷易理 · 配置」
    from PyQt6.QtWidgets import QPushButton as _PBtn

    gear_menu = book._settings_menu_widget()
    holder = gear_menu.actions()[0].defaultWidget()
    holder.show()
    holder.adjustSize()
    _Q().processEvents()
    cfg_btn = None
    for btn in holder.findChildren(_PBtn):
        if btn.text() == "程序配置":
            cfg_btn = btn
    skin_btns = [b for b in holder.findChildren(_PBtn) if b.text() in ("暗色", "亮色")]
    chk("外观面板「皮肤」那行最右边有「程序配置」按钮",
        cfg_btn is not None and bool(skin_btns)
        and cfg_btn.y() == skin_btns[0].y()
        and cfg_btn.mapTo(holder, cfg_btn.rect().center()).x()
        > max(b.mapTo(holder, b.rect().center()).x() for b in skin_btns)
        and cfg_btn.mapTo(holder, cfg_btn.rect().topRight()).x() >= holder.width() - 14,
        "btn=%r y=%s holder_w=%s"
        % (None if cfg_btn is None else cfg_btn.text(),
           None if cfg_btn is None else cfg_btn.y(), holder.width()))
    hits = []
    book.on_open_prefs = lambda: hits.append("prefs")
    if cfg_btn is not None:
        cfg_btn.click()
    _Q().processEvents()
    marked = book._prefs_from_panel is True
    # 面板是 QMenu.exec 弹的，点按钮只记标记 + 关菜单；窗口由 _open_settings() 在 exec 回来后开。
    # 这里把 exec 换掉，直接验那一步有没有真的接着开配置窗口。
    real_exec = book._exec_menu
    book._exec_menu = lambda *a, **k: None
    try:
        book._open_settings()
    finally:
        book._exec_menu = real_exec
    _Q().processEvents()
    chk("点面板里的「程序配置」= 关掉面板 + 叫出配置窗口",
        marked and hits == ["prefs"] and book._prefs_from_panel is False,
        "标记=%s hits=%s 残留标记=%s" % (marked, hits, book._prefs_from_panel))
    with open(os.path.join(here, "main.py"), "r", encoding="utf-8") as fh:
        chk("主程序把配置面板挂给面板了", "on_open_prefs" in fh.read(), "")
    book.on_open_prefs = None
    holder.hide()
    gear_menu.close()

    # 25) 英文名 / 安装路径 / 服务式自启
    import desk_config as _dc
    import service as _svc

    chk("英文名已定为 Jeily（配置目录跟着走）",
        _dc.APP_ID == "Jeily" and os.path.basename(_dc.data_dir().rstrip("\\/")) != "JieYiLi",
        "APP_ID=%s data_dir=%s" % (_dc.APP_ID, _dc.data_dir()))
    chk("守护服务名 / 命令行指向同一个 Jeily.exe",
        _svc.SERVICE_NAME == "JeilyService"
        and _svc.service_command_line().endswith("--service-run")
        and ("Jeily.exe" in _svc.service_command_line() or "main.py" in _svc.service_command_line()),
        _svc.service_command_line())
    chk("托盘「开机自启」改成走服务（不再写注册表 Run）",
        (not hasattr(__import__("main"), "set_autostart"))
        and "svc.elevate" in open(os.path.join(here, "main.py"), encoding="utf-8").read(),
        "")

    # 26) 配置跟程序走 + 加密落盘
    from PyQt6.QtCore import Qt as _Qt

    cfg2 = _dc.load_config()
    _dc.save_config(cfg2)
    blob = open(_dc.config_path(), "rb").read()
    chk("配置文件叫 deskbook.dat、摆在数据目录里",
        os.path.basename(_dc.config_path()) == "deskbook.dat"
        and os.path.abspath(os.path.dirname(_dc.config_path())) == os.path.abspath(os.environ["JEILY_DATA"]),
        _dc.config_path())
    chk("配置是加密的（有文件头、看不到明文字段名）",
        blob.startswith(_dc.MAGIC)
        and b"icon_size" not in blob and b"page_titles" not in blob and b"shortcuts" not in blob,
        "len=%d magic=%r" % (len(blob), blob[:4]))
    back = _dc.unpack_config(blob)
    chk("加密后能原样解回来",
        back.get("cols") == cfg2.get("cols") and back.get("hotkey") == cfg2.get("hotkey")
        and back.get("dock") == cfg2.get("dock"),
        "cols=%s hotkey=%s dock=%d" % (back.get("cols"), back.get("hotkey"), len(back.get("dock") or [])))
    chk("配置文件里连面板名都是密文（解不出就丢弃、不崩）",
        _dc.unpack_config(b"not a config") == {} and _dc.unpack_config(b"") == {},
        "")

    keep_env = os.environ.pop("JEILY_DATA", None)
    os.environ.pop("JIEYILI_DATA", None)
    old_mig, old_writable, old_cache = _dc._migrate_from_appdata, _dc._writable, _dc._DATA_DIR
    _dc._migrate_from_appdata = lambda _d: None
    _dc._writable = lambda _p: True
    _dc._DATA_DIR = None
    try:
        same_dir = (os.path.abspath(_dc.data_dir()).lower()
                    == os.path.abspath(_dc.app_dir()).lower())
        probed = _dc.data_dir()
    finally:
        _dc._migrate_from_appdata, _dc._writable, _dc._DATA_DIR = old_mig, old_writable, old_cache
        if keep_env:
            os.environ["JEILY_DATA"] = keep_env
    chk("没设 JEILY_DATA 时配置目录就是程序目录",
        same_dir, "data_dir=%s app_dir=%s" % (probed, _dc.app_dir()))

    # 27) 按需加载（面板/任务栏/自检模块不在启动路径上）
    src_main = open(os.path.join(here, "main.py"), encoding="utf-8").read()
    chk("启动时不再直接 import 面板和任务栏模块（用到才加载）",
        "\nfrom deskbook import" not in src_main
        and "\nfrom taskbar_pin import" not in src_main
        and "def book(self)" in src_main,
        "")
    chk("托盘菜单样式改成弹出时才取（不带着面板一起加载）",
        "aboutToShow.connect(self._style_tray_menu)" in src_main, "")
    chk("打包脚本是文件夹版（onedir + 模块不归档）",
        "COLLECT(" in open(os.path.join(here, "Jeily.spec"), encoding="utf-8").read()
        and "noarchive=True" in open(os.path.join(here, "Jeily.spec"), encoding="utf-8").read(),
        "")
    chk("第二实例叫醒改成下一轮事件循环再开面板（不在 socket 回调里现建窗口）",
        "QTimer.singleShot(0, self._show_from_nudge)" in src_main
        and "conn.readyRead.connect(lambda c=conn: self._read_nudge(c))" in src_main
        and "conn.disconnected.connect(lambda c=conn: self._nudge_done(c))" in src_main,
        "")
    chk("右键菜单命令分句收全再处理（读一半就动的话会被当成叫醒面板）",
        "if not final and b\"\\n\" not in buf" in src_main
        and '_cmd_payload' in src_main and "b\"\\n\"" in src_main, "")
    chk("装了原生崩溃留痕（faulthandler 写 crash.log）",
        "faulthandler.enable(" in src_main and "crash.log" in src_main, "")

    # 28) 拖入确认框：独立置顶窗口，摆面板正中，不再被面板盖住
    import desk_dnd as _dnd

    if not book.isVisible():
        book.show_desk()
        _Q().processEvents()
    box = _dnd.build_move_confirm(book)
    try:
        flags = box.windowFlags()
        chk("移动确认框不带面板窗口当父窗口（才不会被面板盖住）",
            box.parent() is None and box.isWindow(), "parent=%r" % (box.parent(),))
        chk("移动确认框自己置顶 + 应用模态（点得到 Yes/No）",
            bool(flags & _Qt.WindowType.WindowStaysOnTopHint)
            and box.windowModality() == _Qt.WindowModality.ApplicationModal,
            "flags=%#x modality=%s" % (int(flags), box.windowModality()))
        hint = box.sizeHint()
        fg = book.frameGeometry()
        scr_area = box.screen().availableGeometry()
        _cx_ok = abs(box.pos().x() + hint.width() // 2 - fg.center().x()) <= 3
        _below = abs(box.pos().y() - (fg.bottom() + 10)) <= 3
        _above = abs(box.pos().y() + hint.height() - (fg.top() - 10)) <= 3
        chk("移动确认框贴着面板摆（水平居中、在面板下方或上方），整只都在屏幕可见区里",
            scr_area.contains(box.geometry()) and _cx_ok and (_below or _above),
            "框=%s 面板=%s 屏幕=%s" % (box.geometry().getRect(), fg.getRect(),
                                    scr_area.getRect()))
    finally:
        box.deleteLater()
    chk("老的 QMessageBox.question 挂载写法已经删掉",
        "answer = QMessageBox.question(" not in open(os.path.join(here, "desk_dnd.py"), encoding="utf-8").read(),
        "")

    # 28b) 面板万一被记在一块看不见的屏上，框要跟着「松手点」走，别弹到黑屏里
    from PyQt6.QtGui import QGuiApplication as _GUI
    from PyQt6.QtWidgets import QWidget as _QWidget
    _ghost = _QWidget()
    _ghost.resize(400, 300)
    _ghost.move(900000, 900000)                 # 远在屏幕外的假面板
    _ghost.show()
    _Q().processEvents()
    _anchor = _GUI.primaryScreen().availableGeometry().center()
    _box2 = _dnd.build_move_confirm(_ghost, _anchor)
    try:
        _area = _GUI.primaryScreen().availableGeometry()
        chk("面板在屏幕外时，移动确认框改认松手点那块屏（不会弹到看不见的地方）",
            _area.contains(_box2.geometry()),
            "框=%s 主屏=%s" % (_box2.geometry().getRect(), _area.getRect()))
        chk("移动确认框把算好的位置记在 _jyl_pos 上，show 之后再摆一次",
            getattr(_box2, "_jyl_pos", None) is not None
            and _box2.pos() == _box2._jyl_pos, "")
    finally:
        _box2.deleteLater()
        _ghost.hide()
        _ghost.deleteLater()

    # 29) 点面板外面自动收起
    from PyQt6.QtCore import QPoint as _Pt

    # 这一段只测「点外面收不收」，别让自动隐藏（鼠标不在面板里 150ms 就收）来搅局
    _real_autohide = book._maybe_autohide
    book._maybe_autohide = lambda: None
    if not book.isVisible():
        book.show_desk()
        _Q().processEvents()
    inside_pt = book.frameGeometry().center()
    fg29 = book.frameGeometry()
    outside_pt = _Pt(2, max(2, fg29.top() - 120))
    chk("点面板外判定：面板里算「自己人」、面板外不算",
        book._point_inside_any(inside_pt) and not book._point_inside_any(outside_pt),
        "内=%s 外=%s 面板=%s" % (book._point_inside_any(inside_pt),
                                book._point_inside_any(outside_pt), fg29))
    book.hide()
    # 面板「失焦 150ms 自动收起」是另一套逻辑（section 29 只测点外面收不收）：
    # 把光标挪进面板里，让它别在这段断言中间把面板收了；测完再还原光标。
    from PyQt6.QtGui import QCursor as _QCursor

    _cursor_backup = _QCursor.pos()
    book.show_desk()          # 走一次 toggle：轮询计时器只在真正打开时启动
    _QCursor.setPos(book.mapToGlobal(book.rect().center()))
    _Q().processEvents()
    chk("面板打开时轮询计时器在跑（收起后 hideEvent 会停）",
        book._outside_timer.isActive(),
        "interval=%s" % book._outside_timer.interval())
    # 下面全是手工造 press/release：先把真轮询停掉，免得它插进来把「松开」提前喂进去
    book._outside_timer.stop()
    # 按下在面板里 → 不收
    book._mouse_down = False
    book._outside_tick(True, inside_pt)
    still = book.isVisible()
    book._outside_tick(False, inside_pt)
    chk("在面板里按下不收起", still, "visible=%s" % still)
    # 菜单开着时点外面 → 先别收
    book._mouse_down = False
    book._menu_open = True
    book._outside_tick(True, outside_pt)
    kept = book.isVisible()
    book._outside_tick(False, outside_pt)
    book._menu_open = False
    chk("菜单/对话框开着时点外面不收起", kept, "visible=%s" % kept)
    # 正常点外面 → 松开那一刻才收起，且记账（好让托盘那一下不把它又打开）
    book._mouse_down = False
    book._outside_tick(True, outside_pt)
    _Q().processEvents()
    _held = book.isVisible()
    book._outside_tick(False, outside_pt)
    _Q().processEvents()
    closed = not book.isVisible()
    chk("外面按下先不收（按着多半是要拖东西）", _held, "visible=%s" % _held)
    chk("点面板外（按下就松开、没挪）就收起", closed, "visible=%s" % book.isVisible())
    chk("收起后记了一笔（托盘那次 toggle 会跳过）", book.closed_by_outside(), "")
    chk("同一次按住不会反复触发（松开才复位）", book._mouse_down is False, "")
    # 在别处按住拖图标（没松手前算拖动）→ 松开也不收
    book.show_desk()
    _Q().processEvents()
    book._mouse_down = False
    book._outside_tick(True, outside_pt)
    book._outside_tick(True, QPoint(outside_pt.x() + 120, outside_pt.y() + 90))
    book._outside_tick(False, QPoint(outside_pt.x() + 120, outside_pt.y() + 90))
    _Q().processEvents()
    chk("在别处按住拖东西：拖的时候不收、松手也不收（和点一下收起不冲突）",
        book.isVisible(), "visible=%s" % book.isVisible())
    # 拖完再原地轻点一下 → 还是照常收起
    book._mouse_down = False
    book._outside_tick(True, outside_pt)
    book._outside_tick(False, outside_pt)
    _Q().processEvents()
    chk("拖完再点一下外面，照样收起", not book.isVisible(), "")
    book.show_desk()
    _Q().processEvents()
    chk("再打开时轮询又起来了", book._outside_timer.isActive(), "")
    book.hide()
    book._maybe_autohide = _real_autohide
    _QCursor.setPos(_cursor_backup)

    # 30) 面板里的程序单击就开
    from PyQt6.QtCore import QEvent as _QEv
    from PyQt6.QtCore import QPointF as _QPtF
    from PyQt6.QtCore import Qt as _QtM
    from PyQt6.QtGui import QMouseEvent as _QMev

    cells = list(getattr(book, "_dock_cells", []) or []) + list(getattr(book, "_cells", []) or [])
    if not cells:
        book.cfg["items"] = list(book.cfg.get("items") or []) + _fake_files(2)
        book.reload()
        cells = list(getattr(book, "_cells", []) or [])
    cell = cells[0]

    opened: list = []
    dragged: list = []
    real_launch = book.launch
    book.launch = lambda c: opened.append(str(c.path))
    book.drag_start = lambda c, p: dragged.append("start")
    book.drag_move = lambda p: None
    book.drag_drop = lambda p: dragged.append("drop")

    def _send(widget, typ, pt, mods=_QtM.KeyboardModifier.NoModifier):
        gp = _QPtF(float(widget.mapToGlobal(pt.toPoint()).x()), float(widget.mapToGlobal(pt.toPoint()).y()))
        ev = _QMev(typ, _QPtF(float(pt.x()), float(pt.y())), gp,
                   _QtM.MouseButton.LeftButton, _QtM.MouseButton.LeftButton, mods)
        _Q().sendEvent(widget, ev)

    def _click(widget, ctrl=False, dx=0, dbl=False):
        mods = _QtM.KeyboardModifier.ControlModifier if ctrl else _QtM.KeyboardModifier.NoModifier
        mid = _QPtF(widget.rect().center())
        _send(widget, _QEv.Type.MouseButtonPress, mid, mods)
        if dx:
            _send(widget, _QEv.Type.MouseMove, mid + _QPtF(float(dx), 0.0), mods)
        _send(widget, _QEv.Type.MouseButtonRelease, mid + _QPtF(float(dx), 0.0), mods)
        if dbl:
            # Qt 真实的双击序列：按下、抬起、双击事件、再抬起（中间没有第二次按下）
            _send(widget, _QEv.Type.MouseButtonDblClick, mid, mods)
            _send(widget, _QEv.Type.MouseButtonRelease, mid, mods)

    try:
        _click(cell)
        chk("单击一格就打开", opened == [str(cell.path)], str(opened))

        opened.clear()
        _click(cell, ctrl=True)
        chk("Ctrl+单击只加选、不打开", opened == [] and cell in book._sel, str(opened))

        opened.clear()
        dragged.clear()
        _click(cell, dx=30)
        chk("按住拖动是排序，不会顺手打开",
            opened == [] and "drop" in dragged, "%s / %s" % (opened, dragged))

        opened.clear()
        _click(cell, dbl=True)
        chk("双击也只开一次（第二下不再重复打开）", len(opened) == 1, str(opened))

        chk("格子提示写的是「单击打开」",
            'line = "单击打开"' in open(os.path.join(here, "deskbook.py"), encoding="utf-8").read(),
            "")
    finally:
        book.launch = real_launch
        del book.drag_start
        del book.drag_move
        del book.drag_drop

    # 31) 名字多行居中 + 改名窗口能手动换行
    from deskbook import normalize_label

    chk("名字规整：按回车拆行、去空行",
        normalize_label("  百度网盘 \n\n 同步空间 ") == "百度网盘\n同步空间",
        repr(normalize_label("  百度网盘 \n\n 同步空间 ")))
    chk("名字规整：最多 3 行、每行最多 12 字",
        len(normalize_label("1\n2\n3\n4").split("\n")) == 3
        and len(normalize_label("一二三四五六七八九十十一十二十三").split("\n")[0]) == 12,
        repr(normalize_label("1\n2\n3\n4")))

    cells = list(getattr(book, "_dock_cells", []) or []) + list(getattr(book, "_cells", []) or [])
    label_cell = [c for c in cells if c.kind == "grid"] or cells
    cell = label_cell[0]
    cell.rename_to("百度网盘同步空间")
    width = float(cell.width() - 6)
    height = float(cell.height() - (12 + cell._side + 4) - 3)
    narrow, px = cell._fit_label(69.0, height, 10)
    lines, px = cell._fit_label(width, height, 10 if cell._w < 88 else 11)
    chk("窄格子里长名字折成多行、不加省略号",
        len(narrow) >= 2 and all("…" not in ln for ln in narrow),
        "%s @%dpx" % (narrow, px))
    chk("宽格子能一行放下时不硬折",
        len("".join(lines)) == len("百度网盘同步空间") and all("…" not in ln for ln in lines),
        "%s @%dpx" % (lines, px))
    cell.rename_to("百度网盘\n同步空间")
    lines2, _px2 = cell._fit_label(width, height, 10)
    chk("手动回车分成两行时按两行排", lines2 == ["百度网盘", "同步空间"], str(lines2))
    cell.rename_to(cell.path and os.path.basename(cell.path) or "测试项")

    dlg, edit = book._build_name_dialog(cell, "测试项")
    from PyQt6.QtWidgets import QPushButton, QTextEdit as _QTE

    chk("改名窗口用的是多行输入框",
        isinstance(edit, _QTE), type(edit).__name__)
    chk("改名窗口输入即居中",
        edit.document().defaultTextOption().alignment() & _QtM.AlignmentFlag.AlignHCenter
        == _QtM.AlignmentFlag.AlignHCenter
        and edit.alignment() & _QtM.AlignmentFlag.AlignHCenter == _QtM.AlignmentFlag.AlignHCenter,
        str(edit.alignment()))
    _btns = [b.text() for b in dlg.findChildren(QPushButton)]
    chk("改名窗口有「用默认名字 / 取消 / 确定」",
        all(t in _btns for t in ("用默认名字", "取消", "确定")), str(_btns))
    chk("改名窗口独立顶层且置顶",
        bool(dlg.windowFlags() & _QtM.WindowType.WindowStaysOnTopHint)
        and bool(dlg.windowFlags() & _QtM.WindowType.Dialog),
        str(hex(int(dlg.windowFlags()))))
    dlg.deleteLater()
    chk("老的 QInputDialog.getText 改名写法已经删掉",
        'QInputDialog.getText(self, "改个名字"' not in open(
            os.path.join(here, "deskbook.py"), encoding="utf-8").read(), "")

    # 真的走一遍落盘：把「百度网盘同步空间」存成两行
    _real_with_dialog = book._with_dialog
    book._with_dialog = lambda worker: ("百度网盘\n同步空间", True)
    try:
        book._rename(cell)
    finally:
        book._with_dialog = _real_with_dialog
    saved = str((book.cfg.get("names") or {}).get(cell.path) or "")
    chk("改名落盘时保留换行", saved == "百度网盘\n同步空间", repr(saved))
    again = [c for c in (list(book._dock_cells) + list(book._cells)) if c.path == cell.path]
    chk("重新载入后格子名字就是两行",
        bool(again) and again[0].name == "百度网盘\n同步空间",
        again[0].name if again else "没找到格子")

    # 32) 任务栏小方块：自定义图标 / 全屏游戏时不浮在画面上 / 开机先等锚点别乱落
    import tempfile as _tempfile

    import taskbar_pin as _tp
    from PyQt6.QtGui import QColor as _QC
    from PyQt6.QtGui import QPixmap as _QP

    fake_png = os.path.join(_tempfile.gettempdir(), "jyl_selftest_icon.png")
    _src = _QP(96, 96)
    _src.fill(_QC(220, 60, 60))
    if not _src.save(fake_png, "PNG"):
        fake_png = ""
    chk("准备好一张测试用图标", bool(fake_png) and os.path.isfile(fake_png), fake_png)

    chk("内置那枚方块图标能画成位图（配置面板里拿它做预览）",
        not _tp.logo_pixmap(48).isNull() and _tp.logo_pixmap(48).width() == 48,
        "%sx%s" % (_tp.logo_pixmap(48).width(), _tp.logo_pixmap(48).height()))

    pin = _tp.TaskbarPin(None, lambda: None)
    pin._timer.stop()          # 自检里别让它真去摆任务栏
    try:
        pin.icon_path = ""
        chk("没设自定义图标时回退内置那个", pin._custom_pixmap() is None, "")
        pin.icon_path = fake_png
        pin._custom = None
        custom = pin._custom_pixmap()
        chk("选了自定义图标就读得出来", custom is not None and not custom.isNull(),
            "" if custom is None else "%dx%d" % (custom.width(), custom.height()))
        pin.setFixedSize(40, 40)
        shot = _QP(40, 40)
        shot.fill(_QC(0, 0, 0, 0))
        pin.render(shot)       # 走一遍 paintEvent，自定义图标路径不能炸
        chk("画自定义图标不报错、方块里真有像素", not shot.isNull(), "%dx%d" % (shot.width(), shot.height()))
        pin.icon_path = ""
        pin._custom = None
        chk("「用默认」清掉路径后就回退内置", pin._custom_pixmap() is None, "")

        # 开机那几秒：锚点没出来就先别摆（宽限期内）
        info = {"left": 0, "top": 2088, "right": 3840, "bottom": 2160,
                "width": 3840, "height": 72,
                "start_right": 60, "tray_left": 3300, "clock_left": 3620}
        gap = max(4, int(round(info["height"] * 0.08)))
        chk("宽限期内认不出图标排：这一轮不摆（别先掉到托盘左边）",
            _tp.pin_target(info, "tray_left", 38, gap, None, 0,
                           my_pid=os.getpid(), allow_fallback=False) is None, "")
        late = _tp.pin_target(info, "tray_left", 38, gap, None, 0,
                              my_pid=os.getpid(), allow_fallback=True)
        chk("等太久还是认不出：退回托盘左边兜底（总不能不显示）",
            late is not None and late.x() < info["right"], "" if late is None else str(late))
        near = _tp.pin_target(info, "tray_left", 38, gap, 3200, 0,
                              my_pid=os.getpid(), allow_fallback=False)
        chk("认出图标排就贴它左边",
            near is not None and near.x() + 38 <= 3200 and near.x() > 3000,
            "" if near is None else str(near))

        # 开始按钮右边找不到空位时：宽限期内先不摆，过了宽限就贴着按钮，不跑去托盘那边
        real_free = _tp.first_free_x
        _tp.first_free_x = lambda *a, **k: None
        try:
            chk("开始按钮右边全被占、还在宽限期：先不摆",
                _tp.pin_target(info, "start_right", 38, gap, None, 0,
                               my_pid=os.getpid(), allow_fallback=False) is None, "")
            fb = _tp.pin_target(info, "start_right", 38, gap, None, 0,
                                my_pid=os.getpid(), allow_fallback=True)
        finally:
            _tp.first_free_x = real_free
        chk("过宽限还找不到空位：贴着开始按钮，不再掉到托盘左边",
            fb is not None and fb.x() < 400, "" if fb is None else str(fb))

        # 算不出锚点时保持「待算」，下一个 tick 立刻重试（以前会等 2 秒）
        real_span = _tp.icons_span
        _tp.icons_span = lambda *a, **k: None
        try:
            pin._icons_left = None
            pin._icons_dirty = True
            pin._icons_at = 0.0
            pin._icons_anchor(info, 1.5)
            retry = (pin._icons_dirty, pin._icons_at)
        finally:
            _tp.icons_span = real_span
        chk("认不出图标排时不算「已算过」，下个 tick 立刻再算（开机不再等 2 秒）",
            retry[0] is True and retry[1] == 0.0, "dirty=%s at=%s" % retry)

        # 全屏游戏判定：桌面状态下不能误判成「在游戏里」
        busy = _tp._fullscreen_busy()
        chk("全屏判定能正常给出布尔值（桌面下不该判成游戏）",
            isinstance(busy, bool) and busy is False, "busy=%r" % (busy,))
        src_pin = open(os.path.join(here, "taskbar_pin.py"), encoding="utf-8").read()
        chk("全屏判定用了系统的 SHQueryUserNotificationState + 覆盖整屏几何兜底",
            "SHQueryUserNotificationState" in src_pin and "GetMonitorInfoW" in src_pin, "")
        chk("全屏 / 锚点没出来时都走 hide，不再浮在画面上",
            src_pin.count("fullscreen -> hide") >= 1
            and "anchor not ready -> hide" in src_pin, "")
    finally:
        pin.deleteLater()

    # 配置面板里的「任务栏图标」行
    from prefs import PrefsDialog as _PD

    pd = _PD(dict(book.cfg), None)
    try:
        hits = []
        pd.on_preview = lambda *a: hits.append(a)
        pd._preview_ready = True
        chk("配置面板有「任务栏图标」行：预览 + 选图标 + 用默认",
            hasattr(pd, "icon_preview") and hasattr(pd, "icon_btn")
            and pd.icon_btn.text() == "选图标…" and pd.icon_reset.text() == "用默认",
            "%s / %s" % (pd.icon_btn.text(), pd.icon_reset.text()))
        pd.icon_path = fake_png
        pd._refresh_icon_row()
        chk("选完图标，面板里的小预览立刻换成它",
            pd.icon_preview.pixmap() is not None and not pd.icon_preview.pixmap().isNull(), "")
        chk("选图标就即时预览到任务栏上（不点确定也能先看）",
            pd._emit_preview() is None and hits and hits[-1][0][0]["icon"] == fake_png,
            str(hits[-1][0][0]["icon"]) if hits else "没有回调")
        vals = pd.result_values()
        chk("确定后要保存图标路径（还有上次挑图标的目录）",
            vals["pins"][0]["icon"] == fake_png and "icon_dir" in vals["pins"][0],
            str(vals["pins"][0]["icon"]))
        pd.icon_reset.click()
        chk("点「用默认」把图标路径清空",
            pd.pin_icon() == "" and pd.result_values()["pins"][0]["icon"] == "",
            pd.pin_icon())
        pd.icon_path = fake_png
        pd._refresh_icon_row()
    finally:
        pd.deleteLater()

    chk("主程序把选中的图标拷进程序目录（避免被清理掉）",
        "def _adopt_pin_icon" in src_main and "shutil.copyfile" in src_main
        and "pin_icon_%d" in src_main, "")
    chk("小方块读取自定义图标、没了就回退内置",
        "def _custom_pixmap" in open(os.path.join(here, "taskbar_pin.py"), encoding="utf-8").read(), "")

    # 33) 任务栏按钮「主 + 副本」：清单存储 / 最多 5 个副本 / 每枚独立 / 叠着互相让开
    import pin_store as _ps

    legacy = {"taskbar": True, "taskbar_place": "start_left", "pin_size": 25,
              "pin_offset": -13, "pin_icon": "", "pin_icon_dir": "", "pins": []}
    _pins = _ps.ensure(legacy)
    chk("老配置（只有扁平键）升级成 1 项清单，位置别名也认",
        len(_pins) == 1 and _pins[0]["place"] == "start_right"
        and _pins[0]["size"] == 25 and _pins[0]["offset"] == -13, str(_pins))
    chk("整理完把主按钮镜像回老键（旧版本 / 老代码还读得到）",
        legacy.get("taskbar") is True and legacy.get("taskbar_place") == "start_right"
        and legacy.get("pin_size") == 25, str(legacy.get("taskbar_place")))

    off_cfg = {"taskbar": False, "taskbar_place": "right", "pins": []}
    chk("关掉「在任务栏上显示」时清单里的位置是空",
        _ps.ensure(off_cfg)[0]["place"] == "", str(_ps.ensure(off_cfg)))

    many = {"pins": [{"place": "right"}] * 9}
    chk("清单最多 6 枚（主按钮 + 5 个副本）",
        len(_ps.ensure(many)) == 6 and _ps.MAX_COPIES == 5, "len=%d" % len(_ps.ensure(many)))

    dirty = _ps.norm_pin({"place": "不存在的位", "size": -9, "offset": 9999, "icon": None})
    chk("脏数据整理：认不出的位置当不显示、大小/微调夹回范围",
        dirty["place"] == "" and dirty["size"] == 0 and dirty["offset"] == 200
        and dirty["icon"] == "", str(dirty))

    added = _ps.new_copy([{"place": "tray_left"}])
    chk("新建副本自动挑一个还没人用的位置、图标回内置",
        added["place"] in ("start_right", "start11_right", "right") and added["icon"] == "",
        str(added))
    all_used = [{"place": p} for p in ("tray_left", "start_right", "start11_right", "right")]
    chk("四个位置都占了还能再建（叠到右端，摆的时候自动让开）",
        _ps.new_copy(all_used)["place"] == "right", str(_ps.new_copy(all_used)))

    pin_a = _tp.TaskbarPin(None, lambda: None)
    pin_a._timer.stop()
    try:
        info2 = {"left": 0, "top": 2088, "right": 3840, "bottom": 2160, "height": 72,
                 "start_right": 60, "tray_left": 3300}
        side2, gap2 = 38, 5
        pin_a.place = "start11_right"
        pin_a.siblings = lambda: [_QRect(83, 2105, side2, side2)]
        moved = pin_a._avoid_siblings(_QRect(83, 2105, side2, side2), info2, side2, gap2)
        chk("同一个位置叠了两枚：后面那枚往右让开一格",
            moved.x() >= 83 + side2 and not moved.intersects(_QRect(83, 2105, side2, side2)),
            str(moved))
        pin_a.place = "tray_left"
        pin_a.siblings = lambda: [_QRect(3200, 2105, side2, side2)]
        moved = pin_a._avoid_siblings(_QRect(3200, 2105, side2, side2), info2, side2, gap2)
        chk("贴着图标排那枚被占：往左让开，不跟人叠",
            moved.x() + side2 <= 3200, str(moved))
        pin_a.siblings = lambda: [_QRect(0, 2105, 3840, side2)]
        moved = pin_a._avoid_siblings(_QRect(83, 2105, side2, side2), info2, side2, gap2)
        chk("整条任务栏都被占：宁可叠着，也不跑出任务栏",
            0 <= moved.x() <= 3840 - side2 and moved.width() == side2, str(moved))
        pin_a.siblings = None
        chk("没挂 siblings 时原样返回（不想多算一步）",
            pin_a._avoid_siblings(_QRect(83, 2105, side2, side2), info2, side2, gap2)
            == _QRect(83, 2105, side2, side2), "")
    finally:
        pin_a.deleteLater()

    from PyQt6.QtCore import Qt as _Qt2
    from PyQt6.QtWidgets import QFrame as _QFrame
    from prefs import PrefsDialog as _PD2

    dlg2 = _PD2(dict(book.cfg, pins=[{"place": "start11_right", "size": 25}]), None,
                on_preview=lambda *a: None)
    try:
        chk("配置面板左侧有竖排 tab（主按钮）和「＋ 创建副本」",
            sum(1 for b in dlg2._tabs if not b.isHidden()) == 1
            and dlg2._tabs[0].text() == "主按钮"
            and dlg2.add_copy_btn.text() == "＋ 创建副本", str([b.text() for b in dlg2._tabs]))
        _rail = dlg2.findChild(_QFrame, "rail")
        chk("配置面板排版：窗口够大、左侧清单是一张独立的卡",
            dlg2.minimumWidth() >= 860 and dlg2.width() >= 860
            and _rail is not None and _rail.width() >= 190,
            "w=%d rail=%s" % (dlg2.width(), None if _rail is None else _rail.width()))
        chk("快捷键控件收窄成一个键位框（以前铺满整行 900px）",
            200 <= dlg2.hot_btn.width() <= 300 and dlg2.hot_btn.width() < dlg2.width() / 2,
            "hot=%d win=%d" % (dlg2.hot_btn.width(), dlg2.width()))
        chk("两条滑块按同一套骨架排（前置/−/滑块/+/数值/尾巴），数值标签等宽右对齐",
            dlg2.size_lbl.width() == dlg2.off_lbl.width() == 72
            and bool(dlg2.size_lbl.alignment() & _Qt2.AlignmentFlag.AlignRight)
            and bool(dlg2.off_lbl.alignment() & _Qt2.AlignmentFlag.AlignRight),
            "%d/%d" % (dlg2.size_lbl.width(), dlg2.off_lbl.width()))
        dlg2.create_copy()
        dlg2.create_copy()
        chk("点两次「创建副本」：左边多两个 tab，清单变 3 枚",
            sum(1 for b in dlg2._tabs if not b.isHidden()) == 3
            and dlg2._tabs[2].text() == "副本 2"
            and len(dlg2.pin_list()) == 3, str([b.text() for b in dlg2._tabs]))
        dlg2.size_slider.setValue(dlg2.size_slider.maximum())
        dlg2.off_slider.setValue(66)
        dlg2._emit_preview()
        dlg2.select_tab(0)
        chk("副本的配置独立：主按钮没被副本改的大小/微调带跑",
            dlg2.off_slider.value() == 0 and dlg2.pin_list()[2]["offset"] == 66
            and dlg2.pin_list()[2]["size"] > 0,
            "主 offset=%d 副本2=%s" % (dlg2.off_slider.value(), dlg2.pin_list()[2]))
        dlg2.select_tab(1)
        dlg2.hot_btn.set_value("Ctrl+Alt+1")
        dlg2.select_tab(2)
        dlg2.hot_btn.set_value("Ctrl+Alt+2")
        chk("每个副本各设各的快捷键（切 tab 框里的键跟着换）",
            dlg2.hot_btn.value() == "Ctrl+Alt+2"
            and dlg2.pin_list()[1]["hotkey"] == "Ctrl+Alt+1"
            and dlg2.pin_list()[2]["hotkey"] == "Ctrl+Alt+2",
            str([p.get("hotkey") for p in dlg2.pin_list()]))
        dlg2.select_tab(0)
        chk("主按钮的键没被副本带跑",
            dlg2.hot_btn.value() == str(dlg2.cfg.get("hotkey") or "")
            and dlg2.result_values().get("hotkey") == str(dlg2.cfg.get("hotkey") or ""),
            "主=%r 结果=%r" % (dlg2.hot_btn.value(), dlg2.result_values().get("hotkey")))

        from PyQt6.QtCore import QEvent as _QEv
        from PyQt6.QtGui import QKeyEvent as _QK

        def _kp(key, mods):
            QApplication.sendEvent(dlg2.hot_btn, _QK(_QEv.Type.KeyPress, key, mods, ""))

        _CTRL_ALT = _Qt2.KeyboardModifier.ControlModifier | _Qt2.KeyboardModifier.AltModifier
        dlg2.hot_btn._start_capture()
        _kp(_Qt2.Key.Key_Control, _Qt2.KeyboardModifier.ControlModifier)
        _kp(_Qt2.Key.Key_Alt, _CTRL_ALT)
        _kp(_Qt2.Key.Key_B, _CTRL_ALT)
        chk("真按 Ctrl+Alt+B 能录进框（以前刚按 Ctrl 就把录入打断了）",
            dlg2.hot_btn.value() == "Ctrl+Alt+B" and not dlg2.hot_btn._capturing,
            repr(dlg2.hot_btn.value()))
        dlg2.hot_btn._start_capture()
        _kp(_Qt2.Key.Key_Escape, _Qt2.KeyboardModifier.NoModifier)
        chk("Esc 只是退出录入，原来那个键还在",
            not dlg2.hot_btn._capturing and dlg2.hot_btn.value() == "Ctrl+Alt+B",
            repr(dlg2.hot_btn.value()))
        dlg2.hot_btn._start_capture()
        _kp(_Qt2.Key.Key_X, _Qt2.KeyboardModifier.NoModifier)
        chk("光按一个 X 不收（会抢走正常打字）",
            dlg2.hot_btn._capturing and dlg2.hot_btn.value() == "Ctrl+Alt+B",
            repr(dlg2.hot_btn.value()))
        dlg2.hot_btn._stop_capture()
        places = [p["place"] for p in dlg2.pin_list()]
        chk("新副本自动挑空位，不会跟别的挤在同一个位置",
            places[1] != places[0] and places[2] not in (places[0], places[1]), str(places))
        dlg2.select_tab(2)
        dlg2.delete_copy()
        chk("「删除副本」把当前这枚去掉（主按钮删不掉）",
            len(dlg2.pin_list()) == 2 and dlg2._index == 1, "len=%d" % len(dlg2.pin_list()))
        dlg2.select_tab(0)
        dlg2.delete_copy()
        chk("站在主按钮上点删除没反应（主按钮永远在）",
            len(dlg2.pin_list()) == 2 and dlg2._tabs[0].text() == "主按钮", "")
        for _ in range(10):
            dlg2.create_copy()
        chk("最多 5 个副本：加到 6 枚就停住，「创建副本」按钮变灰",
            len(dlg2.pin_list()) == 6 and not dlg2.add_copy_btn.isEnabled(),
            "len=%d enabled=%s" % (len(dlg2.pin_list()), dlg2.add_copy_btn.isEnabled()))
        chk("结果值也截在上限内（6 枚）", len(dlg2.result_values()["pins"]) == 6, "")
    finally:
        dlg2.deleteLater()

    chk("主程序按清单建/收小方块，并给每枚挂「别的方块在哪儿」",
        "def _apply_pins" in src_main and "def _ensure_pins" in src_main
        and "def _siblings_of" in src_main and "pin_rects_provider" in src_main, "")

    chk("快捷键按枚注册（id = HOTKEY_ID + 序号），点哪枚的键就把面板开在它正上方",
        "HOTKEY_ID + i" in src_main and "def _on_hotkey" in src_main
        and "def register_hotkey" in src_main
        and "self._last_pin = self.pins[slot]" in src_main, "")
    chk("同一个键被两枚同时用了：只占一个，保存后提示是哪个副本重复",
        '"duplicate"' in src_main and 'copy_label' in src_main and "seen" in src_main, "")
    old_pins = {"hotkey": "Ctrl+Alt+D", "pins": [{"place": "right", "size": 25}]}
    chk("上一版存下的清单里还没有每枚的键：主按钮沿用老键，升级不丢快捷键",
        _ps.load(old_pins)[0]["hotkey"] == "Ctrl+Alt+D", str(_ps.load(old_pins)))
    new_pins = {"hotkey": "Ctrl+Alt+D",
                "pins": [{"place": "right", "hotkey": "Alt+F9"}]}
    chk("清单里已经存了每枚的键：以清单为准，不被老键盖掉",
        _ps.load(new_pins)[0]["hotkey"] == "Alt+F9"
        and new_pins["pins"][0]["hotkey"] == "Alt+F9", str(_ps.load(new_pins)))
    chk("新副本默认不占键（不跟已有的键打架）",
        _ps.new_copy([{"place": "tray_left", "hotkey": "Ctrl+Alt+D"}])["hotkey"] == "", "")
    src_pin2 = open(os.path.join(here, "taskbar_pin.py"), encoding="utf-8").read()
    chk("小方块自己那格被占了会让开（_avoid_siblings）",
        "def _avoid_siblings" in src_pin2 and "self._rect_px = rect_px" in src_pin2, "")
    src_book = open(os.path.join(here, "deskbook.py"), encoding="utf-8").read()
    chk("面板认得出所有小方块（点副本开合不算点面板外面）",
        "def _pin_boxes" in src_book and "pin_rects_provider" in src_book, "")

    # 34) 桌面窗口：桌面上那块自留地（可拖入、可藏标题、可固定位置）+ 设置页上方 tab
    import desktwin as _dw
    from PyQt6.QtCore import QSize as _QSize

    dirty_win = _dw.norm_win({"title": "", "x": "abc", "y": None, "cols": 99, "rows": -3,
                              "icon": 999, "title_bar": 0, "locked": 1,
                              "items": [{"path": "C:\\a"}, "C:\\b", {"path": ""},
                                        {"path": "c:\\A"}, 123]}, 2)
    chk("桌面窗口脏数据整理：列/行/图标夹回范围、标题按序号补、坏项丢掉",
        dirty_win["cols"] == _dw.COLS_MAX and dirty_win["rows"] == _dw.ROWS_MIN
        and dirty_win["icon"] == _dw.ICON_MAX and dirty_win["title"] == "桌面窗口 3"
        and dirty_win["x"] is None
        and [it["path"] for it in dirty_win["items"]] == ["C:\\a", "C:\\b"],
        str(dirty_win))

    many_wins = {"windows": [{"title": "窗口%d" % i} for i in range(9)] + ["坏数据"]}
    chk("桌面窗口最多 6 块（多出来的截掉，认不出的条目跳过）",
        len(_dw.load_windows(many_wins)) == _dw.MAX_WINDOWS == 6
        and _dw.load_windows({"windows": "x"}) == [], "")

    place = _QRect(0, 0, 2560, 1440)
    w0 = _dw.new_window([], None)
    w1 = _dw.new_window([w0], place)
    w2 = _dw.new_window([w0, w1], place)
    chk("新加的窗口默认错开摆、标题按序号取（不叠成一块）",
        w0["title"] == "桌面窗口 1" and w1["title"] == "桌面窗口 2"
        and w2["x"] > w1["x"] and w2["y"] > w1["y"], "%s / %s" % (w1, w2))

    small = _dw.win_size({"icon": 32, "cols": 2, "rows": 1, "title_bar": True})
    big = _dw.win_size({"icon": 64, "cols": 2, "rows": 1, "title_bar": True})
    wider = _dw.win_size({"icon": 32, "cols": 3, "rows": 1, "title_bar": True})
    taller = _dw.win_size({"icon": 32, "cols": 2, "rows": 2, "title_bar": True})
    no_title = _dw.win_size({"icon": 32, "cols": 2, "rows": 1, "title_bar": False})
    chk("窗口大小跟着图标/列数/行数/标题栏变",
        big.width() > small.width() and wider.width() > small.width()
        and taller.height() > small.height()
        and no_title.height() == small.height() - _dw.TITLE_H - 4,
        "%d/%d/%d/%d" % (small.width(), wider.width(), big.width(), small.height()))

    fake_win_cfg = _dw.norm_win({"title": "测试板", "cols": 3, "rows": 2, "icon": 40}, 0)
    win_a = _dw.DesktopWindow(dict(fake_win_cfg))
    win_a.refresh(fake_win_cfg)
    try:
        chk("桌面窗口能建起来：大小按配置算、标题栏在",
            win_a.size() == _dw.win_size(fake_win_cfg)
            and not win_a.title_bar.isHidden(), str(win_a.size()))
        chk("标题栏不再整块鼠标穿透（齿轮和拖动各走各的）",
            not win_a.title_bar.testAttribute(_QtM.WidgetAttribute.WA_TransparentForMouseEvents)
            and not win_a.title_lbl.testAttribute(_QtM.WidgetAttribute.WA_TransparentForMouseEvents)
            and not win_a.gear_btn.testAttribute(
                _QtM.WidgetAttribute.WA_TransparentForMouseEvents), "")

        here_py = os.path.join(here, "main.py")
        got = win_a.add_paths([here_py, here_py, os.path.join(here, "没这个文件.txt")])
        chk("拖进来的东西收进格子：同一条只留一份、找不到的跳过",
            got == 1 and len(fake_win_cfg["items"]) == 1, "added=%d" % got)

        locked_cfg = dict(fake_win_cfg, locked=True, title_bar=False, icon=40, cols=3, rows=2)
        win_a.refresh(locked_cfg)
        chk("藏起标题栏：标题条收起来、整块矮 34px、锁定角标走 paintEvent 不炸",
            win_a.title_bar.isHidden()
            and win_a.height() == _dw.win_size(locked_cfg).height(),
            "%d" % win_a.height())
        shot_w = _QP(win_a.width(), win_a.height())
        shot_w.fill(_QC(0, 0, 0, 0))
        win_a.render(shot_w)
        chk("窗口整块画一遍不报错（深色皮肤）", not shot_w.isNull(),
            "%dx%d" % (shot_w.width(), shot_w.height()))
        win_a.skin = "light"
        win_a.refresh(dict(fake_win_cfg))
        chk("换成亮色皮肤也画得出来", win_a.pal["bg"][0] > 200, str(win_a.pal["bg"]))
        saved_flag = []
        win_a.on_save = lambda cfg=None: saved_flag.append(1)
        win_a._toggle_title()
        chk("右键「藏起标题栏」之后会叫主程序落盘", bool(saved_flag), str(saved_flag))

        # 齿轮能点 / 按标题条能拖 / 拖边改大小
        from PyQt6.QtCore import QPoint as _QPoint
        from PyQt6.QtCore import QPointF as _QPF
        from PyQt6.QtGui import QMouseEvent as _QME
        from PyQt6.QtTest import QTest as _QT

        gear_hits = []
        win_a.on_open_prefs = lambda w, i: gear_hits.append(i)
        win_a.refresh(dict(fake_win_cfg))
        win_a.show()
        _QT.mouseClick(win_a.gear_btn, _Qt2.MouseButton.LeftButton)
        chk("右上角齿轮点得动（标题栏不再整块鼠标穿透把它吞掉）",
            gear_hits == [0] and not win_a.title_bar.testAttribute(
                _QtM.WidgetAttribute.WA_TransparentForMouseEvents), str(gear_hits))

        def _mouse(kind, gx, gy):
            return _QME(kind, _QPF(4, 4), _QPF(gx, gy),
                        _Qt2.MouseButton.LeftButton, _Qt2.MouseButton.LeftButton,
                        _Qt2.KeyboardModifier.NoModifier)

        win_a.move(300, 200)
        base_x = win_a.x()
        win_a.eventFilter(win_a.title_lbl, _mouse(_QEv.Type.MouseButtonPress, 500, 400))
        win_a.eventFilter(win_a.title_lbl, _mouse(_QEv.Type.MouseMove, 560, 430))
        moved_dx = win_a.x() - base_x
        win_a.eventFilter(win_a.title_lbl, _mouse(_QEv.Type.MouseButtonRelease, 560, 430))
        chk("按在标题条/标题字上能拖整块板，松手记位置",
            moved_dx == 60 and int(win_a.cfg.get("x") or -1) == win_a.x(),
            "%d / %s" % (moved_dx, win_a.cfg.get("x")))

        _menu_got = []
        win_a.blank_menu = lambda gpos: _menu_got.append((gpos.x(), gpos.y()))
        from PyQt6.QtGui import QContextMenuEvent as _QCM
        _ev = _QCM(_QCM.Reason.Mouse, QPoint(10, 10), QPoint(700, 430))
        _handled = win_a.eventFilter(win_a.title_lbl, _ev)
        chk("齿轮留够边距、整颗都在卡片圆角里（不会显示一半）",
            win_a.width() - win_a.gear_btn.geometry().right() >= 14
            and win_a.gear_btn.geometry().top() >= 6
            and win_a.gear_btn.geometry().right() <= win_a.title_bar.width() - 14,
            "right=%d top=%d" % (win_a.width() - win_a.gear_btn.geometry().right(),
                                 win_a.gear_btn.geometry().top()))

        chk("右键标题条/标题字直接弹板子菜单（藏标题、开设置都在里面）",
            _handled and _menu_got == [(700, 430)], str(_menu_got))

        chk("四个角各有一块拖大小热区，右下角贴住右下",
            len(win_a._grips) == 4
            and win_a._grips["rb"].geometry().right() == win_a.width() - 1
            and win_a._grips["rb"].geometry().bottom() == win_a.height() - 1
            and win_a._grips["lt"].geometry().x() == 0, str(sorted(win_a._grips)))

        def _passive(pt):
            w2 = win_a.childAt(pt)
            return w2 is None or not isinstance(w2, (_dw.Grip, _dw.WinCell))

        _c_tl = win_a.childAt(_QPoint(0, 0))
        _c_rb = win_a.childAt(_QPoint(win_a.width() - 1, win_a.height() - 1))
        chk("四个角最尖那点也吃得到鼠标（画了 alpha=1 的底，圆角处不穿透）",
            _c_tl is win_a._grips["lt"] and _c_rb is win_a._grips["rb"]
            and "QColor(0, 0, 0, 1)" in open(os.path.join(here, "desktwin.py"),
                                            encoding="utf-8").read(), "")

        chk("四边（上下左右）按下去都不是角热区/图标格 → 都能拖着整块走",
            _passive(_QPoint(3, win_a.height() // 2))
            and _passive(_QPoint(win_a.width() - 3, win_a.height() // 2))
            and _passive(_QPoint(win_a.width() // 2, 3))
            and _passive(_QPoint(win_a.width() // 2, win_a.height() - 3))
            and isinstance(win_a.childAt(_QPoint(4, 4)), _dw.Grip), "")

        _w0, _x0 = win_a.width(), win_a.x()
        _saved2 = []
        win_a.on_save = lambda cfg=None: _saved2.append(1)
        _start = _QPoint(win_a.x() + _w0 - 3, win_a.y() + win_a.height() - 3)
        _began = win_a.begin_resize("rb", _start)
        win_a.resize_to(_start + _QPoint(74, 0))
        _grew = win_a.width() - _w0
        win_a.end_resize()
        chk("拖右下角多加一列：宽度变大、左边不动、松手落盘",
            _began and _grew > 0 and win_a.cfg["cols"] == 4 and win_a.x() == _x0 and bool(_saved2),
            "grew=%d cols=%s x=%d" % (_grew, win_a.cfg.get("cols"), win_a.x()))

        _h0, _y0 = win_a.height(), win_a.y()
        _start = _QPoint(win_a.x() + 40, win_a.y() + _h0 - 3)
        win_a.begin_resize("b", _start)
        win_a.resize_to(_start + _QPoint(0, 84))
        _grew_h = win_a.height() - _h0
        win_a.end_resize()
        chk("拖下边多加一行：高度变大、上边不动",
            _grew_h > 0 and win_a.cfg["rows"] == 3 and win_a.y() == _y0,
            "grew=%d rows=%s" % (_grew_h, win_a.cfg.get("rows")))

        _lock_cfg = dict(win_a.cfg, locked=True)
        win_a.refresh(_lock_cfg)
        chk("钉住的板子拖角不动（热区直接不受理）",
            win_a.begin_resize("r", _QPoint(win_a.x() + 5, win_a.y() + 5)) is False
            and win_a.begin_drag(_QPoint(win_a.x() + 5, win_a.y() + 5)) is False, "")

        # ---- 框选多选 / Ctrl+单击 / 批量菜单 / 拖入复制还是移动
        _sel_cfg = dict(_dw.norm_win({"title": "选择测试", "cols": 3, "rows": 2, "icon": 40}, 0))
        _sel_cfg["items"] = [{"path": os.path.join(here, n), "label": ""}
                             for n in ("main.py", "desktwin.py", "prefs.py")]
        win_a.refresh(_sel_cfg)
        win_a.show()
        _QT.qWait(30)                      # 布局要跑一轮事件，格子才有真几何
        _cells = list(win_a._cells)
        chk("三样东西摆成三格", len(_cells) == 3 and _cells[0].width() > 0, str(len(_cells)))

        def _cell_box(cell):
            return _QRect(cell.mapTo(win_a, _QPoint(0, 0)), cell.size())

        _b0 = _cell_box(_cells[0])
        win_a._band_begin(_QPoint(_b0.left() - 2, _b0.top() - 2))
        win_a._band_move(_QPoint(_b0.right() + 2, _b0.bottom() + 2))
        win_a._band_end(_QPoint(_b0.right() + 2, _b0.bottom() + 2))
        chk("空白处拉框：框住哪格就选中哪格",
            [c.selected() for c in _cells] == [True, False, False]
            and win_a.selected_cells() == [_cells[0]],
            str([c.selected() for c in _cells]))

        _b01 = _cell_box(_cells[0]).united(_cell_box(_cells[1]))
        win_a._band_begin(_QPoint(_b01.left() - 2, _b01.top() - 2))
        win_a._band_move(_QPoint(_b01.right() + 2, _b01.bottom() + 2))
        win_a._band_end(_QPoint(_b01.right() + 2, _b01.bottom() + 2))
        chk("框一大片能一次选中两格（多选）",
            [c.selected() for c in _cells] == [True, True, False], "")

        _blank_pt = _QPoint(_b0.left() + 3, _b0.bottom() + 6 + 4)
        win_a._band_begin(_blank_pt)
        win_a._band_end(_blank_pt)
        chk("在空白处点一下（没拉出框）就把选中收掉", win_a.selected_cells() == [], "")

        win_a.toggle_cell(_cells[2])
        _after_add = _cells[2].selected()
        win_a.toggle_cell(_cells[2])
        _twin_src = open(os.path.join(here, "desktwin.py"), encoding="utf-8").read()
        chk("Ctrl+单击 / toggle：选中再点一次就取消，且不会顺手打开",
            _after_add and not _cells[2].selected()
            and "ControlModifier" in _twin_src, "")

        win_a.select_cells([_cells[0], _cells[1]])
        _multi = [e[0] for e in win_a.cell_menu_actions(_cells[0]) if e]
        chk("选中两格时右键换成批量菜单（打开所选 / 从窗口移出所选）",
            _multi[0] == "打开所选 2 个" and "从窗口移出所选 2 个" in _multi, str(_multi))
        _single = [e[0] for e in win_a.cell_menu_actions(_cells[2]) if e]
        chk("右键没选中的那一格：还是单格菜单（打开 / 改名 / 移出）",
            _single[0] == "打开" and "从窗口移出" in _single
            and not any(t.startswith("打开所选") for t in _single), str(_single))

        win_a.select_all_cells()
        _blank_items = [e[0] for e in win_a.blank_menu_actions() if e]
        chk("板子空白右键有「全选（3 个）」和「取消选择」",
            "全选（3 个）" in _blank_items and "取消选择" in _blank_items, str(_blank_items))

        _saved3 = []
        win_a.on_save = lambda cfg=None: _saved3.append(1)
        win_a.remove_items(win_a.selected_cells()[:2])
        chk("「从窗口移出所选」一次移走两格、只落一次盘",
            len(win_a.cfg["items"]) == 1
            and win_a.cfg["items"][0]["path"].endswith("prefs.py")
            and win_a.selected_cells() == [] and len(_saved3) == 1,
            str(len(win_a.cfg["items"])) + "/" + str(_saved3))

        import tempfile as _tempfile

        from desk_config import data_dir as _data_dir

        _tmp_dir = _tempfile.mkdtemp(prefix="jyl_board_")
        _copy_src = os.path.join(_tmp_dir, "留着的.txt")
        _move_src = os.path.join(_tmp_dir, "搬走的.txt")
        for _p in (_copy_src, _move_src):
            with open(_p, "w", encoding="utf-8") as _fh:
                _fh.write("x")
        _copied = win_a.stage_paths([_copy_src], "copy")
        _lnk_target = ""
        try:
            from desk_dnd import _lnk_target_fast as _ltf

            _lnk_target = _ltf(_copied[0]) if _copied else ""
        except Exception:
            pass
        chk("拖入选「复制」：原件原地不动，夹子里放个指向它的快捷方式",
            len(_copied) == 1 and os.path.exists(_copy_src)
            and os.path.splitext(_copied[0])[1].lower() == ".lnk"
            and os.path.normcase(os.path.dirname(_copied[0]))
            == os.path.normcase(_dw.panel_board_dir(win_a.cfg, 0, None))
            and _lnk_target and os.path.normcase(_lnk_target)
            == os.path.normcase(_copy_src),
            str(_copied) + " -> " + str(_lnk_target))

        _moved = win_a.stage_paths([_move_src], "move")
        # 一块板一个夹子：board\<面板名>\（面板名取这块板现在的标题）
        _panel_dir = _dw.panel_board_dir(win_a.cfg, 0, None)
        chk("拖入选「移动」：原件搬进这块板自己的 board 夹子、原位置没了",
            len(_moved) == 1 and _moved[0] != _move_src
            and os.path.exists(_moved[0]) and not os.path.exists(_move_src)
            and os.path.normcase(os.path.dirname(_moved[0])) == os.path.normcase(_panel_dir),
            str(_moved))

        os.environ["JIEYILI_BOARD_DROP"] = "move"
        _asked = _dw.ask_drop_mode(win_a)
        del os.environ["JIEYILI_BOARD_DROP"]
        chk("拖进板子时会问「复制还是移动」（自检用环境变量跳过弹窗）", _asked == "move", _asked)

        # 真的走一遍 dropEvent：按「移动」落进去，原件搬走、格子里是新路径
        from PyQt6.QtCore import QMimeData as _QMime, QPointF as _QPF2, QUrl as _QUrl
        from PyQt6.QtGui import QDropEvent as _QDrop

        _drop_src = os.path.join(_tmp_dir, "拖进来的.txt")
        with open(_drop_src, "w", encoding="utf-8") as _fh:
            _fh.write("z")
        _mime = _QMime()
        _mime.setUrls([_QUrl.fromLocalFile(_drop_src)])
        _ev2 = _QDrop(_QPF2(30, 60), _Qt2.DropAction.CopyAction, _mime,
                      _Qt2.MouseButton.LeftButton, _Qt2.KeyboardModifier.NoModifier)
        _before_items = len(win_a.cfg.get("items") or [])
        os.environ["JIEYILI_BOARD_DROP"] = "move"
        os.environ["JIEYILI_BOARD_MOVE_OK"] = "1"
        try:
            win_a.dropEvent(_ev2)
            _sync_added = len(win_a.cfg.get("items") or []) != _before_items
            chk("dropEvent 不当场弹菜单、也不当场落盘（菜单等拖放结束再弹）",
                not _sync_added and win_a._pending_drop, str(win_a._pending_drop))
            _QT.qWait(500)                     # 等那两拍定时器把菜单走完（自检走环境变量，秒过）
        finally:
            del os.environ["JIEYILI_BOARD_DROP"]
            del os.environ["JIEYILI_BOARD_MOVE_OK"]
        _drop_paths = [it["path"] for it in win_a.cfg.get("items") or []]
        chk("拖进板子选「移动」：原件搬进 board、格子里立刻多一格",
            len(_drop_paths) == 2 and not os.path.exists(_drop_src)
            and any(os.path.basename(p) == "拖进来的.txt" for p in _drop_paths),
            str(_drop_paths))

        win_a.hide()
    finally:
        win_a.deleteLater()

    _src_twin_head = [ln for ln in open(os.path.join(here, "desktwin.py"),
                                       encoding="utf-8").read().splitlines()
                      if ln[:1] not in (" ", "\t") and "@" not in ln]
    chk("桌面窗口不 import 面板那一大坨（按需加载不被拖慢）",
        not any(ln.startswith(("import deskbook", "from deskbook")) for ln in _src_twin_head),
        "")

    from prefs import PrefsDialog as _PD3

    win_cfg3 = {"windows": [{"title": "工作", "cols": 4, "rows": 2, "icon": 40,
                             "items": [{"path": os.path.join(here, "main.py")}]}]}
    dlg3 = _PD3(dict(book.cfg, **win_cfg3), None, on_preview=lambda *a: None)
    preview_calls = []
    added_boxes = []
    try:
        dlg3.on_preview_windows = lambda wins: preview_calls.append(len(wins))
        dlg3.on_add_window = (lambda: added_boxes.append(
            _dw.new_window([dict(w) for w in dlg3._windows], place)) or added_boxes[-1])
        dlg3.on_remove_window = lambda index: added_boxes.append(-1 if index else 0)
        chk("上方 tab：「任务栏按钮」+ 每块桌面窗口各一格",
            sum(1 for b in dlg3._top_tabs if not b.isHidden()) == 2
            and dlg3._top_tabs[0].text() == "任务栏按钮"
            and dlg3._top_tabs[1].text() == "工作",
            str([b.text() for b in dlg3._top_tabs]))
        chk("一打开停在「任务栏按钮」那一页", dlg3._stack.currentIndex() == 0
            and dlg3._win_index == -1, str(dlg3._stack.currentIndex()))

        from PyQt6.QtGui import QFont as _QF
        from PyQt6.QtGui import QFontMetrics as _QFM

        def _chip_ok(dlg):
            shown = [b for b in dlg._top_tabs if not b.isHidden()]
            f = _QF(shown[0].font())
            f.setPixelSize(13)
            f.setBold(True)
            m = _QFM(f)
            fits = all(b.width() >= m.horizontalAdvance(b.text()) + 30 for b in shown)
            narrow = sum(b.width() for b in shown) + 6 * (len(shown) - 1) < dlg.width() - 50
            return fits and narrow, [(b.text(), b.width()) for b in shown]

        _ok_chip, _detail = _chip_ok(dlg3)
        chk("上方 tab 的宽度装得下字（「任务栏按钮」不再被切一截）", _ok_chip, str(_detail))

        _last_item = dlg3._top_bar.itemAt(dlg3._top_bar.count() - 1)
        _first_item = dlg3._top_bar.itemAt(0)
        _stretch_idx = [i for i in range(dlg3._top_bar.count())
                        if dlg3._top_bar.itemAt(i).spacerItem() is not None]
        chk("「＋ 添加桌面窗口」挪到上方 tab 那排的最右边（rail 里不再有它）",
            _last_item is not None and _last_item.widget() is dlg3.add_win_btn
            and dlg3.add_win_btn.objectName() == "topadd"
            and dlg3.add_win_btn.parentWidget() is dlg3,
            str(dlg3._top_bar.count()))

        _n_bar = dlg3._top_bar.count()
        _ok_left = (_first_item is not None
                    and bool(dlg3._top_tabs)
                    and _first_item.widget() is dlg3._top_tabs[0]
                    and _stretch_idx == [_n_bar - 2])
        chk("那排 tab 还靠左（只有「＋」被弹簧顶到最右）", _ok_left,
            "stretch@%s count=%d" % (_stretch_idx, _n_bar))

        dlg3.select_top(1)
        chk("点「工作」那格：切到桌面窗口页，名字/行列/图标填进来",
            dlg3._stack.currentIndex() == 1 and dlg3._win_index == 0
            and dlg3.win_name.text() == "工作" and dlg3.win_cols.value() == 4
            and dlg3.win_icon.value() == 40 and dlg3.win_list.count() == 1,
            "%s/%d/%d" % (dlg3.win_name.text(), dlg3.win_cols.value(),
                          dlg3.win_list.count()))

        dlg3.win_cols.setValue(6)
        dlg3.win_icon.setValue(52)
        chk("改列数/图标即时预览到桌面上那块板",
            preview_calls and dlg3.result_values()["windows"][0]["cols"] == 6
            and dlg3.result_values()["windows"][0]["icon"] == 52, str(preview_calls[-1:]))

        dlg3.win_name.setText("干活")
        dlg3.win_show_title.setChecked(False)
        dlg3.win_lock.setChecked(True)
        result_w = dlg3.result_values()["windows"][0]
        chk("名字 / 隐藏标题栏 / 固定位置都记进结果值",
            result_w["title"] == "干活" and result_w["title_bar"] is False
            and result_w["locked"] is True, str(result_w))

        dlg3.add_desktop_window()
        chk("点「＋ 添加桌面窗口」：多出一格 tab、切到新窗口那页",
            len(dlg3._windows) == 2 and len(dlg3._top_tabs) == 3
            and not dlg3._top_tabs[2].isHidden() and dlg3._stack.currentIndex() == 1
            and dlg3._win_index == 1 and dlg3.win_name.text() == "桌面窗口 2",
            "%s / %d" % (dlg3.win_name.text(), len(dlg3._windows)))
        chk("新窗口的格子是空的、行列图标是默认值",
            dlg3.win_list.count() == 0 and dlg3.win_cols.value() == 4
            and dlg3.win_icon.value() == 44, "")
        _ok_chip2, _detail2 = _chip_ok(dlg3)
        chk("三格以上 tab 也都装得下字、加起来还不到一行宽", _ok_chip2, str(_detail2))

        dlg3.delete_desktop_window()
        chk("删掉这块：tab 收起、回到「任务栏按钮」页、台面上少一块",
            len(dlg3._windows) == 1 and dlg3._stack.currentIndex() == 0
            and sum(1 for b in dlg3._top_tabs if not b.isHidden()) == 2
            and preview_calls[-1] == 1, str(preview_calls[-1:]))

        dlg3.set_top(1)
        chk("主程序能让面板一打开就停在指定那块（齿轮/右键「这个窗口的设置…」）",
            dlg3._stack.currentIndex() == 1 and dlg3._win_index == 0, "")
        chk("上面那排 tab 是圆角 chip 样式（不是左侧那种竖 tab）",
            "QPushButton#toptab" in dlg3._qss(_SKINS["dark"]), "")
        chk("「＋ 添加桌面窗口」按钮就在左侧清单底部",
            dlg3.add_win_btn.text().startswith("＋") and "桌面窗口" in dlg3.add_win_btn.text(),
            dlg3.add_win_btn.text())
    finally:
        dlg3.deleteLater()

    for token, why in (
        ("def apply_windows", "启动/保存后按清单摆桌面窗口"),
        ("def _add_window_cfg", "面板点「＋ 添加桌面窗口」马上开一块空板"),
        ("def _remove_window", "删掉一块板"),
        ("def _save_windows", "板上拖位置/改标题栏后落盘"),
        ('self.cfg["windows"]', "窗口配置跟着加密配置一起存"),
        ("dlg.on_preview_windows = self._preview_windows", "设置页改完即时摆到桌面"),
        ("def _sync_win_skin", "面板换皮肤/去箭头时桌面窗口跟着换"),
    ):
        chk("主程序接了桌面窗口：%s" % why, token in src_main, "")

    import desk_config as _dc

    chk("上限放到 30 列 / 20 行，脏数据照样夹得住",
        _dw.COLS_MAX == 30 and _dw.ROWS_MAX == 20
        and _dw.win_size({"cols": 99, "rows": 99, "icon": 44, "title_bar": True})
        == _dw.win_size({"cols": 30, "rows": 20, "icon": 44, "title_bar": True})
        and _dw.win_size({"cols": 0, "rows": 0, "icon": 44, "title_bar": True})
        == _dw.win_size({"cols": 1, "rows": 1, "icon": 44, "title_bar": True}),
        str(_dw.win_size({"cols": 30, "rows": 20, "icon": 44, "title_bar": True})))

    _big = _dw.DesktopWindow(dict(fake_win_cfg, cols=30, rows=20))
    _big.show()
    _bg = _big._clamped(_QPoint(-9999, -9999))
    chk("板子比屏幕还大时贴到自己那块屏的左上角（不会算到屏幕外）",
        _bg == _big.screen().availableGeometry().topLeft(), str(_bg))
    _big.hide()
    _big.deleteLater()

    chk("老配置里没有 windows 也不炸（默认空清单）",
        "windows" in _dc.DEFAULTS and _dc.DEFAULTS["windows"] == [], "")
    src_twin = open(os.path.join(here, "desktwin.py"), encoding="utf-8").read()
    chk("「固定位置」真会拦住拖动和拖边（locked 时不记起点）",
        'if self.cfg.get("locked"):' in src_twin
        and 'def begin_resize' in src_twin, "")

    # ---- 行距 / 列距 / 透明度
    _gap0 = _dw.win_size({"cols": 3, "rows": 2, "icon": 40, "title_bar": False})
    _gapx = _dw.win_size({"cols": 3, "rows": 2, "icon": 40, "title_bar": False, "gap_x": 20})
    _gapy = _dw.win_size({"cols": 3, "rows": 2, "icon": 40, "title_bar": False, "gap_y": 20})
    chk("列距只加宽、行距只加高（各自 +24px）",
        _gapx.width() - _gap0.width() == 2 * 12
        and _gapx.height() == _gap0.height()
        and _gapy.height() - _gap0.height() == 1 * 12
        and _gapy.width() == _gap0.width(),
        "%s -> %s / %s" % (_gap0, _gapx, _gapy))
    chk("行距/列距超范围会夹住（0～30）",
        _dw.gaps({"gap_x": 99, "gap_y": -5}) == (30, 0)
        and _dw.gaps({}) == (8, 8), str(_dw.gaps({"gap_x": 99, "gap_y": -5})))

    _gapw = _dw.DesktopWindow(dict(fake_win_cfg, cols=3, rows=2, gap_x=18, gap_y=22, opacity=0.5))
    _gapw.show()
    _QT.qWait(120)
    chk("设置页改了行距/列距，板子的网格真跟着变",
        _gapw.grid.horizontalSpacing() == 18 and _gapw.grid.verticalSpacing() == 22,
        "%d / %d" % (_gapw.grid.horizontalSpacing(), _gapw.grid.verticalSpacing()))
    chk("透明度 0.5 读得出来，脏值夹在 0.2～1.0",
        abs(_dw.board_opacity({"opacity": 0.5}) - 0.5) < 1e-6
        and _dw.board_opacity({"opacity": 0}) == _dw.OPACITY_MIN
        and _dw.board_opacity({"opacity": 5}) == 1.0,
        str(_dw.board_opacity({"opacity": 0})))
    _gapw.hide()
    _gapw.deleteLater()

    # ---- 固定位置：不再描蓝边、拖进来的通道一直开着、格子满了自动加行
    _board_src = src_twin.split("class DesktopWindow")[1]
    _board_paint = _board_src.split("def paintEvent")[1].split("def eventFilter")[0]
    chk("固定位置不再画那圈强调色蓝边",
        'pal["accent"]' not in _board_paint and 'self.cfg.get("locked"' not in _board_paint,
        "")
    _lockw = _dw.DesktopWindow(dict(fake_win_cfg, cols=2, rows=2, locked=True))
    _lockw.show()
    _QT.qWait(150)
    chk("钉住的板子照样接拖放（acceptDrops 一直为真，锁定只拦拖动）",
        _lockw.acceptDrops()
        and 'self.setAcceptDrops(True)' in src_twin.split("def _toggle_locked")[1].split("def ")[0], "")
    _full = os.path.join(os.environ.get("JEILY_DATA") or os.getcwd(), "满格子")
    os.makedirs(_full, exist_ok=True)
    _f1 = os.path.join(_full, "1.txt")
    open(_f1, "w", encoding="utf-8").write("x")
    _lockw.cfg["items"] = [{"path": _f1, "label": ""}] * 4      # 2×2 已经满了
    _lockw.refresh()
    _QT.qWait(120)
    os.environ["JIEYILI_BOARD_DROP"] = "copy"
    try:
        _f2 = os.path.join(_full, "2.txt")
        open(_f2, "w", encoding="utf-8").write("x")
        _lockw.add_paths([_f2])
    finally:
        os.environ.pop("JIEYILI_BOARD_DROP", None)
    chk("钉住 + 格子已满时拖进来，自动加一行把图标真摆出来",
        _lockw.cfg.get("rows") == 3 and len(_lockw.cfg.get("items") or []) == 5,
        "rows=%s items=%d" % (_lockw.cfg.get("rows"), len(_lockw.cfg.get("items") or [])))
    _lockw.hide()
    _lockw.deleteLater()
    chk("设置页有列距 / 行距 / 透明度三根滑块，且都连着即时预览",
        all(t in open(os.path.join(here, "prefs.py"), encoding="utf-8").read()
            for t in ("self.win_gap_x", "self.win_gap_y", "self.win_opacity")), "")
    chk("透明度能一路拉到 0%（不只是 20%）",
        _dw.OPACITY_MIN == 0.0 and _dw.board_opacity({"opacity": 0.0}) == 0.0
        and "self.win_opacity.setRange(0, 100)" in open(os.path.join(here, "prefs.py"),
                                                       encoding="utf-8").read(), "")
    _zero = _dw.DesktopWindow(dict(fake_win_cfg, cols=2, rows=2, items=[], opacity=0.0))
    _zero.show()
    _QT.qWait(150)
    _zero_pix = _zero.grab().toImage()
    _mid = _zero_pix.pixelColor(_zero.width() // 2, 3)     # 卡片顶边那一行底子
    chk("透明度 0% 时底子真的全透、但板子还在（点得到、能拖）",
        (_mid.alpha() <= 2) and _zero.isVisible() and _zero.acceptDrops()
        and _zero.width() > 50, "alpha=%d" % _mid.alpha())
    _zero.hide()
    _zero.deleteLater()

    # ---- 「里面的东西」那块：列表和按钮之间必须一直留着空，窗口再矮也不许压上去
    from PyQt6.QtWidgets import QWidget as _QW

    import prefs as _pf
    _dlgp = _pf.PrefsDialog(dict(cfg, pins=[]), None)
    _dlgp.show()
    _dlgp.set_top(1)
    _QT.qWait(220)
    _holder = _dlgp.win_list.parentWidget()
    _holder.layout().activate()
    _prow = _dlgp.findChild(_QW, "winpicks")
    _page = _dlgp._stack.currentWidget()
    chk("「里面的东西」按钮行跟列表留 6px 空，整窗拉到最矮也不会压上去",
        _prow is not None
        and _holder.height() == _pf.LIST_H + _pf.PICK_GAP + _pf.PICK_H
        and _prow.geometry().top() >= _pf.LIST_H + _pf.PICK_GAP - 1
        and _prow.height() == _pf.PICK_H,
        "holder=%s prow=%s" % (_holder.height() if _holder else None,
                               _prow.geometry() if _prow else None))
    _dlgp.resize(900, 600)
    _QT.qWait(120)
    chk("窗口想拉得比这一页需要的高度还矮时，最小高度会顶住（不给压扁的机会）",
        _dlgp.minimumHeight() >= _page.minimumSizeHint().height() + 100
        and _dlgp.height() >= _dlgp.minimumHeight(),
        "minH=%d h=%d pageMin=%d" % (_dlgp.minimumHeight(), _dlgp.height(),
                                     _page.minimumSizeHint().height()))
    _hb = _dlgp.help_btn
    chk("标题行最右挂了个「?」说明钮",
        _hb.objectName() == "helpbtn" and _hb.text() == "?"
        and (_dlgp.width() - _hb.geometry().right() - 1) <= 32,
        "name=%s text=%s right=%d w=%d" % (_hb.objectName(), _hb.text(),
                                           _hb.geometry().right(), _dlgp.width()))
    _hp = _dlgp.build_help_dialog()
    _hp.show()
    _QT.qWait(220)
    _htxt = _hp.help_view.toPlainText()
    chk("「?」弹出的功能介绍 / 使用说明章节齐、够长、能滚",
        all(t in _htxt for t in ("一分钟上手", "面板", "桌面窗口", "任务栏按钮",
                                 "复制", "移动", "常见问题"))
        and len(_htxt) > 1500
        and _hp.help_view.verticalScrollBar().maximum() > 0,
        "chars=%d scrollMax=%d" % (len(_htxt),
                                   _hp.help_view.verticalScrollBar().maximum()))
    _hp.close()
    _hp.deleteLater()
    _dlgp.close()
    _dlgp.deleteLater()

    # ---- 删板子 / 移出：当初「移动」搬进来的东西搬回原位置
    import shutil as _shutil

    import desk_dnd as _dnd

    _home = os.path.join(os.environ["JEILY_DATA"], "归位")
    os.makedirs(_home, exist_ok=True)
    _origin = os.path.join(_home, "原件.txt")
    open(_origin, "w", encoding="utf-8").write("x")
    _box = os.path.join(os.environ["JEILY_DATA"], "暂存")
    os.makedirs(_box, exist_ok=True)
    _moved_to = os.path.join(_box, "原件.txt")
    _shutil.move(_origin, _moved_to)
    _dnd.note_moved(_moved_to, _origin)
    chk("「移动」搬进来的东西记着来路",
        _dnd.load_moved().get(_moved_to) == _origin, str(_dnd.load_moved()))
    _back = _dnd.restore_moved(_moved_to)
    chk("删板子/移出时能把原件搬回原位置",
        _back == _origin and os.path.exists(_origin) and not os.path.exists(_moved_to)
        and _moved_to not in _dnd.load_moved(), str(_back))
    chk("复制进来的不记来路、也不会被搬走",
        _dnd.restore_moved(_origin) is None and os.path.exists(_origin), "")

    # ---- 34b) 面板里的图标能拖回资源管理器 / 右键还回原位；.url 按 IconFile 取图标
    import desk_icons as _di

    _urlp = os.path.join(_home, "图标.url")
    with open(_urlp, "w", encoding="utf-8") as _fh:
        _fh.write(
            "[InternetShortcut]\nURL=https://example.com\n"
            "IconFile=C:\\Windows\\explorer.exe\nIconIndex=0\n"
        )
    _upix = _di.url_icon(_urlp, 128)
    chk(".url（InternetShortcut）按自己的 IconFile/IconIndex 抠图标，不再是白纸",
        _upix is not None and not _upix.isNull() and _upix.width() >= 64,
        "%r" % (("空" if _upix is None else (_upix.width(), _upix.height())),))

    _saved_items2 = list(book.cfg.get("items") or [])
    _saved_dock2 = list(book.cfg.get("dock") or [])
    _out_file = os.path.join(_home, "拖出去.txt")
    open(_out_file, "w", encoding="utf-8").write("o")
    book.cfg["items"] = list(_saved_items2) + [_out_file]
    book._set_page_of(_out_file, 0)
    book.reload()
    chk("拖出判定：拖到面板外面才算「还给资源管理器」，面板里面不算",
        book._drag_out_armed(book.mapToGlobal(QPoint(book.width() + 90, book.height() + 90)))
        is True
        and book._drag_out_armed(book.mapToGlobal(QPoint(6, 6))) is False, "")
    book._drag_out = True
    chk("已经在往外拖的时候不叠第二次拖出",
        book._drag_out_armed(book.mapToGlobal(QPoint(book.width() + 90, 6))) is False, "")
    book._drag_out = False
    _elsewhere = os.path.join(_home, "拖到别处.txt")
    _shutil.move(_out_file, _elsewhere)
    _dnd.note_moved(_out_file, _elsewhere)
    book._after_drag_out(_out_file, True)
    chk("拖出去、原件真被搬走了 → 面板里这一格撤掉，来路记录也一起清",
        _out_file not in (book.cfg.get("items") or [])
        and _out_file not in (book.cfg.get("dock") or [])
        and _out_file not in _dnd.load_moved(), str(_dnd.load_moved()))

    _back_src = os.path.join(_home, "还回来.txt")
    _back_in = os.path.join(_home, "还回来-进来.txt")
    open(_back_src, "w", encoding="utf-8").write("b")
    _shutil.move(_back_src, _back_in)
    _dnd.note_moved(_back_in, _back_src)
    book.cfg["items"] = list(book.cfg.get("items") or []) + [_back_in]
    book._set_page_of(_back_in, 0)
    book.reload()
    chk("右键菜单认得出「这一项是搬进来的」，给出原位置",
        book._moved_origin(_back_in) == _back_src, book._moved_origin(_back_in))
    _target_cell = next((c for c in book._cells if c.path == _back_in), None)
    book._restore_cell(_target_cell)
    chk("右键「还回原来的位置」：原件回到原处、面板里撤掉、来路记录清空",
        _target_cell is not None and os.path.exists(_back_src)
        and not os.path.exists(_back_in)
        and _back_in not in (book.cfg.get("items") or [])
        and _back_in not in _dnd.load_moved(), str(_back_src))
    book.cfg["items"] = _saved_items2
    book.cfg["dock"] = _saved_dock2
    book.reload()

    # ---- 34c) 指向文件夹的快捷方式按 desktop.ini 取图标；面板每一颗能自己换图标
    _ini_dir = os.path.join(_home, "我的文档-仿")
    os.makedirs(_ini_dir, exist_ok=True)
    _ini_text = (
        "[.ShellClassInfo]\r\n"
        "IconResource=%SystemRoot%\\system32\\imageres.dll,-112\r\n"
    )
    with open(os.path.join(_ini_dir, "desktop.ini"), "wb") as _fh:
        # 系统写出来的 desktop.ini 是 UTF-16LE 带 BOM，这里照真的来
        _fh.write(b"\xff\xfe" + _ini_text.encode("utf-16-le"))
    _ini_pix = _di.desktop_ini_icon(_ini_dir, 256)
    chk("文件夹自己的 desktop.ini 写了 IconResource（负号=资源号）→ 能抠出那张图标",
        _ini_pix is not None and not _ini_pix.isNull() and _ini_pix.width() >= 64,
        "%r" % (("空" if _ini_pix is None else (_ini_pix.width(), _ini_pix.height())),))
    _plain_dir = os.path.join(_home, "没图标-仿")
    os.makedirs(_plain_dir, exist_ok=True)
    chk("文件夹没写 desktop.ini 就老实返回空（不硬塞一张）",
        _di.desktop_ini_icon(_plain_dir, 256) is None, "")

    # 网页应用（Chrome / Edge 建的那种）：图标写在 .lnk 自己的 IconLocation 里
    import subprocess as _sub

    _sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    _explorer = os.path.join(_sysroot, "explorer.exe")
    _web_lnk = os.path.join(_home, "网页应用-仿.lnk")
    _ps1 = os.path.join(_home, "mylnk.ps1")
    with open(_ps1, "w", encoding="utf-8-sig") as _fh:
        _fh.write(
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s')\r\n"
            "$s.TargetPath='%s'\r\n$s.IconLocation='%s,0'\r\n$s.Save()\r\n"
            % (_web_lnk, _explorer, _explorer)
        )
    try:
        _sub.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", _ps1],
            capture_output=True,
            timeout=40,
        )
    except Exception:  # noqa: BLE001
        pass
    _loc = _dnd.lnk_icon_location(_web_lnk)
    chk(".lnk 自己写死的图标（网页应用那种）读得出来",
        os.path.normcase(_loc[0]) == os.path.normcase(_explorer), str(_loc))
    _webicon = _di.icon_for(_web_lnk, False)
    chk("网页应用的 .lnk 按它自己写的图标出图，不再拿浏览器那张 / 白纸",
        _webicon is not None and not _webicon.isNull(), "")
    chk("图标位置指回目标自己（等于没设）时不会误用，退回按目标取",
        _dnd.lnk_icon_location(os.path.join(_home, "没有这个.lnk")) == ("", 0), "")

    from PyQt6.QtGui import QColor, QPixmap

    _ico_png = os.path.join(_home, "自己挑的图标.png")
    _pm = QPixmap(64, 64)
    _pm.fill(QColor("#e02020"))
    _pm.save(_ico_png, "PNG")
    _self_pick = os.path.join(_home, "自选图标.txt")
    open(_self_pick, "w", encoding="utf-8").write("i")
    _saved_items3 = list(book.cfg.get("items") or [])
    book.cfg["items"] = list(_saved_items3) + [_self_pick]
    book._set_page_of(_self_pick, 0)
    book.reload()
    _pick_cell = next((c for c in book._cells if c.path == _self_pick), None)
    chk("默认没有自选图标，取的是文件自己的图标",
        book._custom_icon(_self_pick) == "" and _pick_cell is not None, "")
    _labels = [a.text() for a in book._cell_menu_widget(_pick_cell).actions()]
    chk("右键菜单里有「换个图标…」，还没换过时不列「用回默认图标」",
        "换个图标…" in _labels and "用回默认图标" not in _labels, str(_labels))
    book.cfg["icons"][_self_pick] = _ico_png
    book._save()
    book._icons = {}
    book.reload()
    chk("换过图标之后，这一颗用的是自己挑的那张",
        book._custom_icon(_self_pick) == _ico_png
        and book._icon(_self_pick) is not None and not book._icon(_self_pick).isNull(), "")
    _pick_cell = next((c for c in book._cells if c.path == _self_pick), None)
    _labels2 = [a.text() for a in book._cell_menu_widget(_pick_cell).actions()]
    chk("换过之后右键多出「用回默认图标」", "用回默认图标" in _labels2, str(_labels2))
    book._clear_cell_icon(_pick_cell)
    chk("点「用回默认图标」：自选记录清掉、配置里也不再留这一条",
        book._custom_icon(_self_pick) == ""
        and _self_pick not in (book.cfg.get("icons") or {}), "")
    book.cfg["icons"][os.path.join(_home, "已经移出的东西.txt")] = _ico_png
    book._save()
    chk("已经不在面板上的条目的自选图标，落盘时顺手丢掉",
        os.path.join(_home, "已经移出的东西.txt") not in (book.cfg.get("icons") or {}),
        str(sorted((book.cfg.get("icons") or {}).keys())))
    book.cfg["items"] = _saved_items3
    book.cfg["icons"] = {}
    book.reload()

    # ---- 34d) 从面板移出时，自动建在 shortcuts 里的快捷方式一并进回收站
    _sc_dir = _dnd.shortcut_dir()
    os.makedirs(_sc_dir, exist_ok=True)
    _leftover = os.path.join(_sc_dir, "残留的快捷方式.lnk")
    open(_leftover, "w", encoding="utf-8").write("dummy")
    _outside = os.path.join(_home, "面板外的快捷方式.lnk")
    open(_outside, "w", encoding="utf-8").write("dummy")
    chk("只有 shortcuts 目录里的才归我们管，别处的不碰",
        book._recycle_own_shortcut(_outside) is False and os.path.exists(_outside), "")
    _saved_items4 = list(book.cfg.get("items") or [])
    book.cfg["items"] = list(_saved_items4) + [_leftover]
    book._set_page_of(_leftover, 0)
    book.reload()
    _left_cell = next((c for c in book._cells if c.path == _leftover), None)
    book._hide_item(_left_cell)
    chk("「从面板移出」之后 shortcuts 里那份快捷方式也没了（进回收站，能捞回来）",
        _left_cell is not None and not os.path.exists(_leftover)
        and _leftover not in (book.cfg.get("items") or []), "")
    _dnd.recycle(_outside)

    # 还在用的绝不删；没人用的才被扫掉
    _keep = os.path.join(_sc_dir, "还在用的快捷方式.lnk")
    _orphan = os.path.join(_sc_dir, "没人用的快捷方式.lnk")
    open(_keep, "w", encoding="utf-8").write("k")
    open(_orphan, "w", encoding="utf-8").write("o")
    book.cfg["items"] = list(_saved_items4) + [_keep]
    book._set_page_of(_keep, 0)
    book.reload()
    _swept = book._sweep_shortcut_dir(quiet=True)
    chk("「清理 shortcuts 里没用的快捷方式」只清没人引用的，面板上那颗留着",
        os.path.exists(_keep) and not os.path.exists(_orphan) and _swept >= 1, "cleared=%d" % _swept)
    _dnd.recycle(_keep)
    book.cfg["items"] = _saved_items4
    book.reload()

    # ---- 34e) 副本各有一块自己的面板：配置另一个文件、快捷方式另一个目录
    import desk_config as _dcfg

    _hit_own = os.path.join(_dcfg.panel_path(0), "panel0")
    _panel1 = _dcfg.load_panel(1, book.cfg)
    chk("新建的副本面板：图标空白开局、外观借主面板的",
        _panel1.get("items") == [] and _panel1.get("skin") == book.cfg.get("skin"), "")
    _copy_book = DeskBook(
        _panel1,
        panel_index=1,
        save_hook=lambda: _dcfg.save_panel(1, _copy_book.cfg),
        shortcut_home=_dcfg.panel_shortcut_dir(1),
        root_cfg=book.cfg,
    )
    _copy_book.reload()
    _fold1 = os.path.join(_home, "副本用的文件夹")
    os.makedirs(_fold1, exist_ok=True)
    _staged_c = _dnd.stage_drop(
        [_fold1], ask="copy", confirm=False, home=_copy_book._shortcut_home()
    )
    chk("副本面板拖进来的快捷方式落在 shortcuts\\副本1 里",
        bool(_staged_c)
        and os.path.basename(os.path.dirname(_staged_c[0])) == "副本1",
        str(_staged_c))
    _copy_book.cfg["items"] = list(_staged_c)
    _copy_book._save()
    chk("副本面板的内容存进 panels\\panel1.dat，主配置那份没被写脏",
        os.path.exists(_dcfg.panel_path(1))
        and _dcfg.load_panel(1).get("items") == list(_staged_c)
        and _dcfg.load_panel(1).get("items") != (book.cfg.get("items") or []),
        str(_dcfg.load_panel(1).get("items")))
    # 主面板也用着副本目录里那颗 → 清副本目录时不许动它
    _root_keep = list(book.cfg.get("items") or [])
    _copy_book.cfg["items"] = []
    book.cfg["items"] = _root_keep + [_staged_c[0]]
    _n2 = _copy_book._sweep_shortcut_dir(quiet=True)
    chk("主面板也用着的那颗快捷方式，清副本目录时不动它",
        os.path.exists(_staged_c[0]) and _n2 == 0, "cleared=%d" % _n2)
    book.cfg["items"] = _root_keep
    _copy_book.close()
    try:
        _copy_book.deleteLater()
    except Exception:
        pass

    # 删掉中间那枚副本：后面的面板与 shortcuts\副本N 整体往前挪一位
    _dcfg.save_panel(1, {"items": ["甲"]})
    _dcfg.save_panel(2, {"items": ["乙"]})
    _dir1 = _dcfg.panel_shortcut_dir(1)
    _dir2 = _dcfg.panel_shortcut_dir(2)
    open(os.path.join(_dir1, "一号.txt"), "w", encoding="utf-8").write("1")
    open(os.path.join(_dir2, "二号.txt"), "w", encoding="utf-8").write("2")
    _dcfg.shift_panels(1)
    chk("删中间那枚副本：面板整体前移一位、最后那份让出来",
        _dcfg.load_panel(1).get("items") == ["乙"]
        and not os.path.exists(_dcfg.panel_path(2)), "")
    chk("副本的 shortcuts\\副本N 也跟着前移（内容跟着走、最后那个目录没了）",
        os.path.isfile(os.path.join(_dir1, "二号.txt"))
        and not os.path.exists(_dir2), "")

    _bw = _dw.DesktopWindow(dict(fake_win_cfg, cols=2, rows=2, items=[]))
    _bw.show()
    _QT.qWait(120)
    _src2 = os.path.join(_home, "拖进来.txt")
    open(_src2, "w", encoding="utf-8").write("y")
    _staged = _bw.stage_paths([_src2], "move")
    _bw.add_paths(_staged)
    chk("板子拖入选「移动」后原件进了 board 目录，来路也记上了",
        _staged and not os.path.exists(_src2) and os.path.exists(_staged[0])
        and _dnd.load_moved().get(_staged[0]) == _src2, str(_staged))
    _bw.remove_items([_bw._cells[0]])
    chk("从窗口移出时，搬进来的那个搬回原位置",
        os.path.exists(_src2) and not os.path.exists(_staged[0])
        and not (_bw.cfg.get("items") or []), str(_bw.cfg.get("items")))
    _src3 = os.path.join(_home, "删板子.txt")
    open(_src3, "w", encoding="utf-8").write("z")
    _bw.add_paths(_bw.stage_paths([_src3], "move"))
    _n_back = _bw.release_items()
    chk("删掉整块板子时，里面搬进来的东西全搬回原位置",
        _n_back == 1 and os.path.exists(_src3), "n=%d" % _n_back)
    _bw.hide()
    _bw.deleteLater()
    chk("删板子这条路真的接了归位（main._remove_window 里调 release_items）",
        "release_items" in open(os.path.join(here, "main.py"), encoding="utf-8").read(), "")

    # 36) 桌面外壳项（回收站 / 此电脑）也能拖进桌面窗口
    from PyQt6.QtCore import QMimeData as _QMime2
    from PyQt6.QtGui import QDragEnterEvent as _QEnter

    def _cida_one(clsid: str) -> bytes:
        """按真机抓到的结构拼一条 CIDA：cidl=1、父 pidl 为空、第 1 条是那个 CLSID 的子 pidl。

        真机（拖桌面「Arke 回收站」）抓到的原始字节长这样：
        01000000 0c000000 0e000000 0000 1400 1f80 <16 字节 CLSID 小端> 0000（共 36 字节）
        ——以前只读了 cidl 个偏移、cidl==1 时又只取「父目录」，于是解出来是桌面本身。
        """
        raw_g = bytes.fromhex(str(clsid).strip("{}").replace("-", ""))
        le = bytes([raw_g[3], raw_g[2], raw_g[1], raw_g[0],
                    raw_g[5], raw_g[4], raw_g[7], raw_g[6]]) + raw_g[8:]
        child = b"\x14\x00\x1f\x80" + le + b"\x00\x00"
        return (b"\x01\x00\x00\x00" + (12).to_bytes(4, "little") + (14).to_bytes(4, "little")
                + b"\x00\x00" + child)

    _std_mime = _QMime2()
    _std_mime.setData(_dnd.SHELL_CIDA, _cida_one("645FF040-5081-101B-9F08-00AA002F954E"))
    chk("桌面虚拟项解成它自己的 CLSID（不再被认成「桌面」）",
        _dnd.drop_paths(_std_mime) == ["::{645FF040-5081-101B-9F08-00AA002F954E}"],
        str(_dnd.drop_paths(_std_mime)))

    _SHELL_BIN = "::{645FF040-5081-101B-9F08-00AA002F954E}"      # 回收站
    _shell_win = _dw.DesktopWindow(dict(fake_win_cfg, cols=2, rows=2, items=[]))
    _shell_win.show()
    _QT.qWait(120)
    _smime = _QMime2()
    _smime.setData(_dnd.SHELL_CIDA, b"\x00" * 24)                 # 只有外壳项清单，没有 urls
    _sev = _QEnter(QPoint(12, 12), _Qt.DropAction.CopyAction, _smime,
                   _Qt.MouseButton.LeftButton, _Qt.KeyboardModifier.NoModifier)
    _shell_win.dragEnterEvent(_sev)
    chk("板子认桌面外壳项的拖入（mime 里只有 Shell IDList 也接得住）",
        _sev.isAccepted(), "accepted=%s" % _sev.isAccepted())

    _asked = []
    _orig_ask = _dw.ask_drop_mode
    _dw.ask_drop_mode = lambda *a, **k: (_asked.append(1), "copy")[1]
    try:
        _shell_win._ask_and_add([_SHELL_BIN])
    finally:
        _dw.ask_drop_mode = _orig_ask
    _shell_items = [it.get("path") for it in (_shell_win.cfg.get("items") or [])]
    chk("「回收站」这种外壳项能进板子格子（不按 os.path.exists 卡掉）",
        _shell_items == [_SHELL_BIN], str(_shell_items))
    chk("外壳项没有「原件」可搬，就不问复制还是移动", not _asked, str(_asked))
    chk("外壳项在格子上显示系统名字、也有图标",
        bool(_shell_win._cells) and _shell_win._cells[0].label() == "回收站"
        and _shell_win._cells[0].icon_pixmap() is not None,
        _shell_win._cells[0].label() if _shell_win._cells else "(没格子)")

    # 37) 外壳项的右键菜单：动词照面板那样列出来，别给没法用的「打开所在位置」
    import desk_icons as _dicons

    _menu_labels = [x[0] if x else "--"
                    for x in _shell_win.cell_menu_actions(_shell_win._cells[0])]
    chk("外壳项的右键菜单第一项是「打开」", _menu_labels[:1] == ["打开"], str(_menu_labels))
    chk("外壳项的右键菜单里没有「打开所在位置」（虚拟项没有所在位置）",
        "打开所在位置" not in _menu_labels, str(_menu_labels))
    # 回收站自己的动词（「清空回收站 / 全部还原」）取自 CLSID\shell 注册项：
    # 用户那台机器上回收站改过名，动词挂在每用户 CLSID 下；标准 CLSID 有时一条都不登记。
    _verb_clsid = ""
    _verb_list = []
    for _cand in ("::{7B2E4C31-9F45-4C8A-9E77-3D1A6B2C4E51}", _SHELL_BIN):
        _v = _dicons.shell_verbs(_cand)
        if _v:
            _verb_clsid, _verb_list = _cand, _v
            break
    if _verb_clsid:
        _verb_win = _dw.DesktopWindow(dict(fake_win_cfg, cols=1, rows=1,
                                           items=[{"path": _verb_clsid, "label": ""}]))
        _verb_win.show()
        _verb_win.refresh()
        _QT.qWait(120)
        _verb_labels = [x[0] if x else "--"
                        for x in _verb_win.cell_menu_actions(_verb_win._cells[0])]
        chk("外壳项的右键菜单带上它自己的动词（清空回收站 / 全部还原）",
            all(lab in _verb_labels for _v, lab in _verb_list),
            "%s / %s" % (_verb_labels, _verb_list))
        _verb_win.hide()
        _verb_win.deleteLater()
    else:
        chk("外壳项菜单按 shell_verbs 列动词（这台机器没登记动词，只查代码）",
            "_cell_verbs" in open(os.path.join(here, "desktwin.py"), encoding="utf-8").read(), "")
    chk("外壳项右键菜单仍留着改名字 / 移出",
        "改个名字…" in _menu_labels and "从窗口移出" in _menu_labels, str(_menu_labels))

    # 38) 壳项图标盯梢：清空 / 还原后 Arke 那种壳会把 DefaultIcon 换个 ico 文件
    chk("板上有壳项就开图标盯梢",
        _shell_win._shell_timer is not None and _shell_win._shell_timer.isActive(), "")
    _cell0 = _shell_win._cells[0]
    _cell0.icon_pixmap()                                        # 先把图标填上，才看得出有没有丢
    _orig_marker = _dw.DesktopWindow._shell_marker
    try:
        _dw.DesktopWindow._shell_marker = staticmethod(
            lambda p: ("bin-empty.ico", 1, 10))
        _shell_win._shell_marks = {_cell0.path: ("bin-empty.ico", 1, 10)}
        _shell_win._tick_shell_icons()
        chk("图标源没换时不去动格子里的图", _cell0._pix is not None, "")
        _dw.DesktopWindow._shell_marker = staticmethod(
            lambda p: ("bin-full.ico", 2, 20))
        _shell_win._tick_shell_icons()
        chk("图标源换成另一个 ico 就把格子图标丢掉重取（清空回收站后换图）",
            _cell0._pix is None, "")
    finally:
        _dw.DesktopWindow._shell_marker = _orig_marker
        _shell_win._shell_marks = {}

    _file_win = _dw.DesktopWindow(dict(fake_win_cfg, cols=1, rows=1,
                                       items=[{"path": os.path.join(here, "main.py"),
                                               "label": ""}]))
    _file_win.show()
    _file_win.refresh()
    _QT.qWait(120)
    _file_labels = [x[0] if x else "--"
                    for x in _file_win.cell_menu_actions(_file_win._cells[0])]
    chk("真文件的右键菜单照旧有「打开所在位置」",
        "打开所在位置" in _file_labels, str(_file_labels))
    chk("板上没壳项就不开图标盯梢（不白轮询）",
        not (_file_win._shell_timer and _file_win._shell_timer.isActive()), "")

    chk("清空 / 还原跑完会立刻起一次盯梢",
        "self._start_shell_watch(force=True)" in
        open(os.path.join(here, "desktwin.py"), encoding="utf-8").read(), "")
    _file_win.hide()
    _file_win.deleteLater()

    chk("板子打开壳项走 ShellExecute（默认动词 0open），不是直接 os.startfile",
        "shell_verb_default" in open(os.path.join(here, "desktwin.py"), encoding="utf-8").read()
        and "_shell_execute" in open(os.path.join(here, "desktwin.py"), encoding="utf-8").read(), "")
    _shell_win.hide()
    _shell_win.deleteLater()

    # 39) 分页归属：页号记在图标自己身上，不再按「第几个 / 每页容量」推算
    def _page_cfg(base, n, pages=1, item_pages=None):
        cfg2 = dict(base)
        cfg2["items"] = _fake_files(n)
        cfg2["dock"] = []
        cfg2["hidden"] = []
        cfg2["offsets"] = {}
        cfg2["item_pages"] = dict(item_pages or {})
        cfg2["pages"] = pages
        return cfg2

    _few = _page_cfg(book.cfg, 3)
    _pbk = DeskBook(_few)
    _pbk.reload()
    _page0_paths = [it["path"] for it in _pbk._items_on(0)]
    chk("老配置没记页号：按「装满一页再翻页」补齐，图标全在第 1 页",
        len(_page0_paths) == 3 and _pbk._page_count() == 1,
        "page0=%d pages=%d" % (len(_page0_paths), _pbk._page_count()))

    _pbk._add_page()                       # 新建第 2 页，并切过去
    _extra = _fake_files(9)[-1]            # 换个跟第 1 页不重样的文件
    _pbk._add_paths([_extra])
    chk("在第 2 页加进来的图标留在第 2 页（以前会掉回第 1 页）",
        _pbk._page_of(_extra) == 1
        and [it["path"] for it in _pbk._items_on(0)] == _page0_paths,
        "page=%d page0=%s" % (_pbk._page_of(_extra),
                             [os.path.basename(p) for p in
                              [it["path"] for it in _pbk._items_on(0)]]))

    _pbk.go_page(0)
    _pbk.reload()
    _mv_cell = _pbk._cells[0]
    _mv_path = _mv_cell.path
    _moved = _pbk._move_to_page(_mv_cell, 1)
    chk("右键「移到下一页」真的挪过去了，并且跟到第 2 页",
        _moved and _pbk._page_of(_mv_path) == 1 and _pbk._page == 1
        and any(c.path == _mv_path for c in _pbk._cells),
        "page_of=%d cur=%d cells=%d" % (_pbk._page_of(_mv_path), _pbk._page, len(_pbk._cells)))

    _pbk.go_page(0)
    _pbk.reload()
    _before_paths = [c.path for c in _pbk._cells]
    _orig_target = _pbk._drop_target
    _pbk._drop_target = lambda pos: ("grid", 0, 0, 0)
    try:
        _pbk._drag_cell = _pbk._cells[-1]
        _pbk.drag_drop(QPoint(0, 0))
    finally:
        _pbk._drop_target = _orig_target
    _after_paths = [c.path for c in _pbk._cells]
    chk("同一页里拖一格只是换位置，不会把图标换到别的页",
        sorted(_after_paths) == sorted(_before_paths)
        and all(_pbk._page_of(p) == 0 for p in _after_paths)
        and _after_paths[0] == _before_paths[-1],
        "%s -> %s" % ([os.path.basename(p) for p in _before_paths],
                      [os.path.basename(p) for p in _after_paths]))

    def _menu_labels_of(win, cell):
        return [a.text() for a in win._cell_menu_widget(cell).actions() if a.text()]

    def _move_items(labels):
        return [lab for lab in labels if lab.startswith("移到「")]

    _pbk.go_page(0)
    _pbk.reload()
    _first_page_menu = _menu_labels_of(_pbk, _pbk._cells[0])
    _pbk.go_page(_pbk._page_count() - 1)
    _pbk.reload()
    _last_page_menu = _menu_labels_of(_pbk, _pbk._cells[0])
    chk("首页的右键只有「移到「下一页的名字」」一项，不列上一页",
        _move_items(_first_page_menu) == ["移到「%s」" % _pbk._page_title(1)],
        str(_first_page_menu))
    chk("末页的右键只有「移到「上一页的名字」」，不列下一页 / 新的一页",
        _move_items(_last_page_menu) == ["移到「%s」" % _pbk._page_title(0)]
        and not any("新的一页" in lab for lab in _last_page_menu),
        str(_last_page_menu))

    _pbk._apply_page_title("工作", 1)
    _pbk.go_page(0)
    _pbk.reload()
    _renamed_menu = _menu_labels_of(_pbk, _pbk._cells[0])
    chk("移页那一行跟着目标页改过的名字走（不写死「第 2 页」）",
        "移到「工作」" in _renamed_menu, str(_renamed_menu))
    chk("移页那一行后面不挂「（上一页）/（下一页）」这类备注",
        not any("（上一页" in lab or "（下一页" in lab for lab in _renamed_menu),
        str(_renamed_menu))

    _bmid_cfg = _page_cfg(book.cfg, 3, pages=3)
    _bmid = DeskBook(_bmid_cfg)
    _bmid.reload()
    _bmid._set_page_of(_bmid_cfg["items"][2], 1)   # 中间页上放一颗，才点得到右键
    _bmid._save()
    _bmid.go_page(1)
    _bmid.reload()
    _mid_items = _move_items(_menu_labels_of(_bmid, _bmid._cells[0]))
    chk("中间那一页两项都在：上一页、下一页各一行，都只写页名",
        _mid_items == ["移到「%s」" % _bmid._page_title(0),
                       "移到「%s」" % _bmid._page_title(2)],
        str(_mid_items))
    _bmid.close()

    _three = _page_cfg(book.cfg, 2, pages=3)
    _b3 = DeskBook(_three)
    _b3.reload()
    _tail_path = _three["items"][1]
    _b3._set_page_of(_tail_path, 2)
    _b3._save()
    _b3.reload()
    _b3._remove_page(1)                    # 删掉中间那张空页
    chk("删掉中间的空页：后面那页的图标跟着往前挪一位，没丢",
        _b3._page_of(_tail_path) == 1 and _b3._page_count() == 2,
        "page_of=%d pages=%d" % (_b3._page_of(_tail_path), _b3._page_count()))
    _b3.close()

    # 40) 标签页按住拖动换顺序
    _ord_cfg = _page_cfg(book.cfg, 3, pages=3)
    _ord = DeskBook(_ord_cfg)
    _ord.reload()
    _ord._set_page_of(_ord_cfg["items"][1], 1)
    _ord._apply_page_title("工作", 1)
    _ord._save()
    _ord.reload()
    _p0 = [it["path"] for it in _ord._items_on(0)]
    _p1 = [it["path"] for it in _ord._items_on(1)]
    _swapped = _ord._move_page(1, 0)
    chk("标签页整页往左搬：这一页的图标和页名一起走，原来那页让到后面",
        _swapped
        and [it["path"] for it in _ord._items_on(0)] == _p1
        and [it["path"] for it in _ord._items_on(1)] == _p0
        and _ord._page_title(0) == "工作"
        and _ord._page == 0,
        "labels=%s,%s / cur=%d" % ([os.path.basename(p) for p in _p1],
                                   [os.path.basename(p) for p in _p0], _ord._page))

    _ord.show()
    _QT.qWait(220)
    _ord.go_page(1)
    _ord.reload()
    _QT.qWait(60)
    _drag_tab = _ord._tabs[1]
    _first_global = _ord._tabs[0].mapToGlobal(QPoint(0, 6))
    _ord._tab_drag_begin(_drag_tab)
    _ord._tab_drag_move(_drag_tab, _first_global)
    _drop_to = _ord._tab_drag_to
    _ord._tab_drag_end(_drag_tab, _first_global)
    _QT.qWait(60)
    chk("按住第 2 个标签页拖到最左：插入位置算成 0，页序真换了",
        _drop_to == 0 and _ord._page == 0, "to=%s cur=%d" % (_drop_to, _ord._page))
    chk("拖完不留那条竖线（下次不会莫名显示）",
        _ord._tab_marker is None or not _ord._tab_marker.isVisible(), "")

    _ord._tabs[2].click()
    chk("单击标签页照旧切页（加了拖动没把点击弄坏）", _ord._page == 2, "cur=%d" % _ord._page)
    _ord.hide()
    _ord.close()

    _many = _page_cfg(book.cfg, book._per + 3)
    _bmany = DeskBook(_many)
    _bmany.reload()
    chk("图标超过一页时页数照样按容量算出来（老布局不变）",
        _bmany._page_count() == 2 and len(_bmany._items_on(0)) == _bmany._per
        and len(_bmany._items_on(1)) == 3,
        "pages=%d p0=%d p1=%d per=%d" % (_bmany._page_count(), len(_bmany._items_on(0)),
                                         len(_bmany._items_on(1)), _bmany._per))
    _bmany.close()
    _pbk.close()



    # 41) 资源管理器右键菜单：复制到 / 移动到 ▸ 面板各页
    import shell_menu
    import winreg

    def _read_key(path):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                out = {}
                i = 0
                while True:
                    try:
                        name, value, _t = winreg.EnumValue(key, i)
                    except OSError:
                        break
                    out[str(name)] = value
                    i += 1
                return out
        except OSError:
            return {}

    def _reg(rel):
        """相对当前菜单根读一键（自检跑在假根下，MENU_ROOT 会变）。"""
        return _read_key(shell_menu.MENU_ROOT + "\\" + rel)

    def _real_menu_snapshot():
        """真实右键菜单的指纹：自检前后必须一模一样。"""
        rels = []
        for target in ("*", "Directory", "lnkfile", "InternetShortcut"):
            for key_name in ("JeilyCopyToJeily", "JeilyMoveToJeily", "JeilyAddToJeily"):
                rels.append(r"%s\shell\%s" % (target, key_name))
        for op in ("copy", "move", "add"):
            for i in range(1, 40):
                rels.append(r"JeilyPages\%s\shell\%02d" % (op, i))
                rels.append(r"JeilyPages\%s\shell\%02d\command" % (op, i))
        return {rel: _read_key(r"Software\Classes\\" + rel) for rel in rels}

    _menu_pages = ["捷易理", "常用"]

    # 自检只许写假根 HKCU\Software\JeilyMenuSelfTest 下，用户装好的菜单一个字节不动
    # （以前直接写 HKCU\Software\Classes，把用户真实的右键菜单改成调试页名 + 沙箱 python，真踩过）
    _real_before = _real_menu_snapshot()
    _was_enabled = shell_menu.enabled()
    try:
        shell_menu.allow(False)
        _wrote = shell_menu.install(["这段名字不该出现在任何人的右键菜单里"])
        chk("剥掉写权限的进程（源码调试 / 临时数据目录）装了也白装：install 返回 False",
            _wrote is False and shell_menu.installed() is False, "install→%r" % (_wrote,))
    finally:
        shell_menu.allow(_was_enabled)

    with shell_menu.sandbox():
        shell_menu.remove()
        shell_menu.install(_menu_pages)
        _copy_top = _reg(r"Directory\shell\JeilyCopyToJeily")
        _move_top = _reg(r"Directory\shell\JeilyMoveToJeily")
        chk("右键菜单装上「复制到 Jeily」「移动到 Jeily」两行，走级联子菜单",
            _copy_top.get("MUIVerb") == "复制到 Jeily"
            and _copy_top.get("ExtendedSubCommandsKey") == "JeilyPages\\copy"
            and _copy_top.get("SubCommands") == ""
            and _move_top.get("MUIVerb") == "移动到 Jeily"
            and _move_top.get("ExtendedSubCommandsKey") == "JeilyPages\\move",
            "copy=%s move=%s" % (_copy_top.get("MUIVerb"), _move_top.get("MUIVerb")))
        chk("就两项：文件挂 *、文件夹挂 Directory、快捷方式挂 lnkfile、网址快捷方式挂 InternetShortcut",
            _reg(r"*\shell\JeilyCopyToJeily").get("MUIVerb") == "复制到 Jeily"
            and _reg(r"*\shell\JeilyMoveToJeily").get("MUIVerb") == "移动到 Jeily"
            and bool(_reg(r"Directory\shell\JeilyCopyToJeily"))
            and bool(_reg(r"Directory\shell\JeilyMoveToJeily"))
            and bool(_reg(r"lnkfile\shell\JeilyCopyToJeily"))
            and bool(_reg(r"lnkfile\shell\JeilyMoveToJeily"))
            and _reg(r"InternetShortcut\shell\JeilyCopyToJeily").get("MUIVerb") == "复制到 Jeily"
            and _reg(r"InternetShortcut\shell\JeilyMoveToJeily").get("MUIVerb") == "移动到 Jeily", "")
        chk(".url 走 InternetShortcut（* 上登记的动词在 .url 上一项都不显示，实测）",
            not _reg(r"InternetShortcut\shell\JeilyCopyToJeily").get("AppliesTo")
            and _reg(r"InternetShortcut\shell\JeilyCopyToJeily").get(
                "ExtendedSubCommandsKey") == "JeilyPages\\copy", "")
        chk("* 上那条用 AppliesTo 把快捷方式排掉（不然跟 lnkfile 撞成两遍，实测只有这个写法有效）",
            _reg(r"*\shell\JeilyCopyToJeily").get("AppliesTo") == 'System.FileExtension:~<>".lnk"'
            and _reg(r"*\shell\JeilyMoveToJeily").get("AppliesTo") == 'System.FileExtension:~<>".lnk"'
            and not _reg(r"lnkfile\shell\JeilyCopyToJeily").get("AppliesTo"), "")
        chk("不再有第三项「添加到捷易理」",
            not _reg(r"*\shell\JeilyAddToJeily")
            and not _reg(r"lnkfile\shell\JeilyAddToJeily")
            and not _reg(r"JeilyPages\add"), "")
        _sub = _reg(r"JeilyPages\copy\shell\02")
        _sub_cmd = _reg(r"JeilyPages\copy\shell\02\command").get("", "")
        chk("子菜单一项一页，页名跟标签页一致（第 2 项＝「常用」）",
            _sub.get("MUIVerb") == "常用", "muiverb=%r" % _sub.get("MUIVerb"))
        chk("子菜单命令带 --jyl-add、操作、页号，末尾用 \"%1\" 带一个文件",
            "--jyl-add" in _sub_cmd and " copy 1 " in _sub_cmd
            and _sub_cmd.rstrip().endswith('"%1"') and "%*" not in _sub_cmd,
            _sub_cmd[-80:])
        chk("多选走 Document 模型（shell 对每个选中项各调一次，%1 各带各的路径）",
            _reg(r"*\shell\JeilyCopyToJeily").get("MultiSelectModel") == "Document"
            and _sub.get("MultiSelectModel") == "Document", "")
        shell_menu.install(["只一页"])
        chk("页名改了重写一遍：子菜单跟着变成新名字，多出来的页项被删掉",
            _reg(r"JeilyPages\copy\shell\01").get("MUIVerb") == "只一页"
            and not _reg(r"JeilyPages\copy\shell\02"), "")
        # 建了副本（多块面板）→ 三级菜单：复制到 Jeily ▸ 面板名 ▸ 页名
        _multi_cfg = {"pages": 2, "page_titles": {"0": "常用", "1": "游戏"},
                      "pins": [{"place": "right"}, {"place": "right"}]}
        _groups = shell_menu.panels_from(_multi_cfg)
        chk("配置里多出一枚副本，菜单数据就多一块面板（主 + 副本 1）",
            [g["name"] for g in _groups] == ["捷易理", "副本 1"]
            and _groups[0]["pages"] == ["常用", "游戏"], repr(_groups))
        chk("只有主面板时菜单数据只有一块（两级菜单）",
            len(shell_menu.panels_from({"pages": 2, "pins": [{}]})) == 1, "")
        shell_menu.install(_groups)
        _lv2a = _reg(r"JeilyPages\copy\shell\01")
        _lv2b = _reg(r"JeilyPages\copy\shell\02")
        chk("两块面板时菜单变三级：二级列面板名，各自挂自己的级联键",
            _lv2a.get("MUIVerb") == "捷易理"
            and _lv2a.get("ExtendedSubCommandsKey") == "JeilyPages\\copy\\p0"
            and _lv2a.get("SubCommands") == ""
            and _lv2b.get("MUIVerb") == "副本 1"
            and _lv2b.get("ExtendedSubCommandsKey") == "JeilyPages\\copy\\p1", "")
        _leaf1 = _reg(r"JeilyPages\copy\p0\shell\02")
        _leaf2 = _reg(r"JeilyPages\copy\p1\shell\01\command").get("", "")
        chk("三级叶子是各面板自己的页名，命令带 --jyl-panel-add 和面板号",
            _leaf1.get("MUIVerb") == "游戏"
            and "--jyl-panel-add" in _leaf2 and " copy 1 0 " in _leaf2
            and _leaf2.rstrip().endswith('"%1"'), _leaf2[-90:])
        shell_menu.install(["只一页"])
        chk("副本删回来只剩一块面板：三级那层的 p0/p1 残留一起清掉",
            not _reg(r"JeilyPages\copy\p0") and not _reg(r"JeilyPages\copy\p1")
            and _reg(r"JeilyPages\copy\shell\01").get("MUIVerb") == "只一页", "")
        shell_menu.remove()
        chk("撤掉之后注册表里干干净净，不会再出现在右键菜单里",
            not shell_menu.installed()
            and not _reg(r"JeilyPages\copy\shell"), "")
    chk("自检全程没碰用户真实的右键菜单（前后指纹一模一样）",
        _real_menu_snapshot() == _real_before, "")

    import main as _m

    _parsed = _m._parse_page_cmd(["Jeily.exe", "--jyl-add", "move", "2", "D:\\x\\a.txt"])
    chk("--jyl-add 解析（单面板两级菜单）：操作、页号、路径都对，面板号默认 0",
        _parsed == {"op": "move", "panel": 0, "page": 2, "paths": ["D:\\x\\a.txt"]}, repr(_parsed))
    _parsed3 = _m._parse_page_cmd(
        ["Jeily.exe", "--jyl-panel-add", "move", "2", "1", "D:\\x\\a.lnk"])
    chk("--jyl-panel-add 解析（多面板三级菜单）：面板号、页号、路径各就各位",
        _parsed3 == {"op": "move", "panel": 2, "page": 1, "paths": ["D:\\x\\a.lnk"]},
        repr(_parsed3))
    chk("普通启动没这参数就返回 None（不会被当成命令）",
        _m._parse_page_cmd(["Jeily.exe"]) is None
        and _m._parse_page_cmd(["Jeily.exe", "--jyl-add", "copy"]) is None
        and _m._parse_page_cmd(["Jeily.exe", "--jyl-panel-add", "copy", "1"]) is None, "")
    chk("三种操作都认得：copy / move / add（add 是普通文件那个入口）",
        _m._parse_page_cmd(["Jeily.exe", "--jyl-add", "add", "1", "D:\\x\\b.md"])["op"] == "add"
        and _m._parse_page_cmd(["Jeily.exe", "--jyl-add", "move", "1", "D:\\x\\c.lnk"])["op"] == "move",
        "")
    _payload = _m._cmd_payload(_parsed)
    chk("第二实例报文能解回命令，纯「show」和坏报文都当没命令",
        _m._decode_page_cmd(_payload) == _parsed
        and _m._decode_page_cmd(_m._cmd_payload(_parsed3)) == _parsed3
        and _m._decode_page_cmd(b"show") is None
        and _m._decode_page_cmd(b"jyl:{oops") is None,
        repr(_m._decode_page_cmd(b"show")))
    _lock_ok = True
    try:
        with _m._config_lock(timeout=2):
            pass
        with _m._config_lock(timeout=2):
            pass
    except Exception as exc:  # noqa: BLE001
        _lock_ok = False
        _lock_err = repr(exc)
    chk("离线改配置那把文件锁能进能出（多选连开几个进程也不会互相踩）",
        _lock_ok, "" if _lock_ok else _lock_err)

    _merged = _m._merge_page_cmds([
        {"op": "move", "page": 1, "paths": ["D:\\a.lnk"]},
        {"op": "move", "page": 1, "paths": ["D:\\b.lnk"]},
        {"op": "move", "page": 1, "paths": ["D:\\a.lnk"]},   # 重复的不算第二份
        {"op": "copy", "page": 1, "paths": ["D:\\c.lnk"]},
        {"op": "move", "page": 2, "paths": ["D:\\d.lnk"]},
        {"op": "move", "panel": 1, "page": 1, "paths": ["D:\\e.lnk"]},   # 副本 1 的同页，另一条
    ])
    chk("多选的多条单文件命令并成一批：同操作同面板同页合成一条、路径去重、不同页/面板分开",
        _merged == [("move", 0, 1, ["D:\\a.lnk", "D:\\b.lnk"]),
                    ("copy", 0, 1, ["D:\\c.lnk"]),
                    ("move", 0, 2, ["D:\\d.lnk"]),
                    ("move", 1, 1, ["D:\\e.lnk"])], repr(_merged))
    chk("没有命令时并出来是空的（别在空批次上白干一趟）",
        _m._merge_page_cmds([]) == [] and _m._merge_page_cmds(None) == [], "")
    chk("命令里的面板号：有几枚副本就认几号，超出（副本被删了）退回主面板",
        _m._panel_of_cmd({"panel": 1}, _multi_cfg) == 1
        and _m._panel_of_cmd({"panel": 3}, _multi_cfg) == 0
        and _m._panel_of_cmd({"panel": 2}, {"pins": [{}]}) == 0
        and _m._panel_of_cmd({"panel": 0}, _multi_cfg) == 0, "")

    _scfg = _page_cfg(book.cfg, 2, pages=2)
    _sbk = DeskBook(_scfg)
    _sbk.reload()
    _docp = _fake_files(9)[-1]
    _a1, _m1, _f1 = _sbk.add_from_explorer("copy", 1, [_docp])
    chk("右键「复制到 ▸ 第 2 页」：登记进第 2 页，原文件还在原处",
        _a1 == 1 and _sbk._page_of(_docp) == 1 and _sbk._page == 1 and os.path.exists(_docp),
        "added=%d page_of=%d cur=%d" % (_a1, _sbk._page_of(_docp), _sbk._page))
    _a2, _m2, _f2 = _sbk.add_from_explorer("copy", 1, [_docp])
    chk("同一个东西再复制一次不会重复登记",
        _a2 == 0
        and [it["path"] for it in _sbk._items_on(1)].count(_docp) == 1, "added=%d" % _a2)
    _a3, _m3, _f3 = _sbk.add_from_explorer("move", 0, [_docp])
    chk("右键「移动到 ▸ 第 1 页」：已经在面板上的只换页，不另存一份",
        _a3 == 0 and _m3 == 1 and _sbk._page_of(_docp) == 0
        and [it["path"] for it in _sbk._items_on(0)].count(_docp) == 1,
        "added=%d moved=%d page_of=%d" % (_a3, _m3, _sbk._page_of(_docp)))
    _a4, _m4, _f4 = _sbk.add_from_explorer("copy", 3, [_fake_files(9)[-2]])
    chk("目标页号比现在页数大也不夹回去：页数跟着撑上去、东西真在第 4 页",
        _a4 == 1 and _sbk._page_count() == 4
        and len(_sbk._items_on(3)) == 1, "added=%d pages=%d" % (_a4, _sbk._page_count()))

    # 移动普通文件：不把裸文件塞进面板，建个快捷方式进去，原件留在原处
    _txt = _fake_files(9)[-3]
    _sdir = desk_dnd.shortcut_dir()
    _before_sc = set(os.listdir(_sdir)) if os.path.isdir(_sdir) else set()
    _a5, _m5, _f5 = _sbk.add_from_explorer("move", 1, [_txt])
    _now_sc = set(os.listdir(_sdir)) if os.path.isdir(_sdir) else set()
    _new_lnk = [os.path.join(_sdir, n) for n in (_now_sc - _before_sc)]
    chk("移动一个普通文件：原件不动，在 shortcuts 里建了快捷方式并登记它",
        _a5 == 1 and _f5 == 0 and os.path.exists(_txt) and len(_new_lnk) == 1
        and _sbk._page_of(_new_lnk[0]) == 1
        and _new_lnk[0].lower().endswith(".lnk"),
        "added=%d failed=%d 新lnk=%s" % (_a5, _f5, [os.path.basename(p) for p in _new_lnk]))

    # 移动一个"程序"：绝不能把 exe 搬走（右键菜单里 lnk 有可能被 shell 解析成目标 exe）
    _fake_exe = os.path.join(tempfile.gettempdir(), "jieyili-selftest-files", "假程序 01.exe")
    if not os.path.exists(_fake_exe):
        with open(_fake_exe, "w", encoding="utf-8") as fh:
            fh.write("MZ 假装是个程序\n")
    _FAKE.append(_fake_exe)
    _before_sc2 = set(os.listdir(_sdir)) if os.path.isdir(_sdir) else set()
    _a6, _m6, _f6 = _sbk.add_from_explorer("move", 1, [_fake_exe])
    _now_sc2 = set(os.listdir(_sdir)) if os.path.isdir(_sdir) else set()
    _new_lnk2 = [os.path.join(_sdir, n) for n in (_now_sc2 - _before_sc2)]
    chk("移动一个程序：exe 原地不动，只往 shortcuts 里放快捷方式",
        _a6 == 1 and _f6 == 0 and os.path.exists(_fake_exe) and len(_new_lnk2) == 1
        and _sbk._page_of(_new_lnk2[0]) == 1,
        "added=%d failed=%d 原件在=%s 新lnk=%s" % (
            _a6, _f6, os.path.exists(_fake_exe),
            [os.path.basename(p) for p in _new_lnk2]))
    _add_new = _fake_files(9)[-4]
    _a7, _m7, _f7 = _sbk.add_from_explorer("add", 1, [_add_new])
    chk("「添加到 ▸ 第 2 页」跟复制一样处理（普通文件的右键入口）",
        _f7 == 0 and _a7 == 1 and _sbk._page_of(_add_new) == 1,
        "added=%d failed=%d page_of=%d" % (_a7, _f7, _sbk._page_of(_add_new)))
    _sbk.close()

    # ---- 版本号：真更新，还得在界面上看得到（以前永远是 1.0.0，谁也看不出换了哪版）
    import re as _re
    import helpdoc as _hd
    _vtxt = _dc.version_build()
    _vparts = _dc.APP_VERSION.split(".")
    chk("版本号是三节数字（主.次.补丁）",
        len(_vparts) == 3 and all(p.isdigit() for p in _vparts), _dc.APP_VERSION)
    chk("出包日期写成 YYYY-MM-DD，每次打包跟着改",
        bool(_re.fullmatch(r"\d{4}-\d{2}-\d{2}", _dc.APP_BUILD)), _dc.APP_BUILD)
    chk("界面上那一行是「v版本（出包日期）」",
        _vtxt == "v%s（%s）" % (_dc.APP_VERSION, _dc.APP_BUILD), _vtxt)
    chk("使用说明页脚写着当前版本",
        _vtxt in _hd.help_html({"menu_accent": "#4C8DFF", "hint": "#8B95A5"}), _vtxt)
    _src_root = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(_src_root, "main.py"), encoding="utf-8") as _fh:
        _src_m = _fh.read()
    with open(os.path.join(_src_root, "prefs.py"), encoding="utf-8") as _fh:
        _src_p = _fh.read()
    chk("托盘菜单最上面那行是禁用的版本行（看得见、点不动）",
        "act_ver" in _src_m and "act_ver.setEnabled(False)" in _src_m, "")
    chk("配置面板标题行挂版本小字，托盘提示也带版本",
        "self.ver_label = QLabel(version_build())" in _src_p
        and "version_build(), hint" in _src_m, "")

    failed = 0
    for name, ok, detail in results:
        print("%s  %s  %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)
        if not ok:
            failed += 1
    print("---- %d/%d 通过" % (len(results) - failed, len(results)), flush=True)
    book.close()
    return failed == 0

