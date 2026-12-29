"""捷易理（Jeily）—— 独立桌面启动器。

托盘 + 全局快捷键 + 单实例；开机自启走系统服务（JeilyService，LocalSystem 常驻，
每 5 秒确认当前会话里有没有 Jeily.exe，没有就拉起来）。面板窗口本体在 deskbook.py。
命令行自检开关见 selftest.py（照搬 MiStripPanel 那套，方便回归）。
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import shutil
import sys

from PyQt6.QtCore import QAbstractNativeEventFilter, QObject, QPoint, Qt, QTimer
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from desk_config import (
    APP_ID,
    APP_NAME,
    APP_VERSION,
    PANEL_LABEL,
    app_dir,
    config_path,
    data_dir,
    load_config,
    load_panel,
    panel_shortcut_dir,
    save_config,
    save_panel,
    version_build,
)
import hotkey as hk
import service as svc
import toast

HOTKEY_ID = 0xB001              # 第 i 枚小方块的热键 id = HOTKEY_ID + i（最多 6 枚）
WM_HOTKEY = 0x0312
MAX_PINS = 6                    # 与 pin_store.MAX_PINS 一致；这里留着是为了不 import 就能算 id

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
# 以前用注册表 Run 自启，现在改成服务；这两个名字启动时都要清掉，否则会双开
RUN_NAMES = (APP_ID, "JieYiLi")


# ---------------------------------------------------------------- 图标

def asset_path(*parts) -> str:
    base = getattr(sys, "_MEIPASS", None) or app_dir()
    return os.path.join(base, *parts)


def app_icon() -> QIcon:
    for name in ("app.ico", "app.png"):
        path = asset_path("assets", name)
        if os.path.exists(path):
            icon = QIcon(path)
            if not icon.isNull():
                return icon
    # 一个资源文件都没有就现画一个（托盘绝不空着）
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#2F6FEB"))
    painter.drawRoundedRect(4, 4, 56, 56, 14, 14)
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawRoundedRect(16, 18, 14, 14, 4, 4)
    painter.drawRoundedRect(34, 18, 14, 14, 4, 4)
    painter.drawRoundedRect(16, 36, 14, 10, 4, 4)
    painter.end()
    return QIcon(pix)


# ---------------------------------------------------------------- 单实例

def single_instance_guard(payload: bytes = b"show"):
    """有实例在跑就返回 already=True，并把 payload 交给那个实例。

    返回 (handle, already, delivered)：delivered 表示 payload 真的递进去了。
    右键菜单多选时 shell 是一个文件一个进程地调，前一个进程可能只是"离线改配置"的
    短命进程、没有 socket 服务，这时 delivered=False，调用方要自己把活干了。
    """
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.GetLastError.restype = ctypes.c_ulong
    handle = kernel32.CreateMutexW(None, False, "Local\\Jeily.SingleInstance")
    already = kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    delivered = _nudge_running_instance(payload) if already else False
    return handle, already, delivered


def _nudge_running_instance(payload: bytes = b"show") -> bool:
    """把已在跑的实例叫醒：默认让它把面板叫到前台，也可以递一条命令过去。

    多选时好几个进程会前后脚来递命令，忙碌的实例偶尔一次连不上，所以连两轮。
    """
    import time

    from PyQt6.QtNetwork import QLocalSocket

    for attempt in range(2):
        sock = QLocalSocket()
        for name in ("Jeily.Single", "JieYiLi.Single"):
            sock.connectToServer(name)
            if sock.waitForConnected(400):
                sock.write(payload or b"show")
                sock.flush()
                sock.waitForBytesWritten(1500)
                sock.disconnectFromServer()
                return True
        if attempt == 0:
            time.sleep(0.15)
    return False


def _parse_page_cmd(argv):
    """资源管理器右键菜单调过来的命令。

    - 只有一块面板（两级菜单）：`--jyl-add <copy|move|add> <页号> <路径…>`
    - 建了副本（三级菜单）：`--jyl-panel-add <copy|move|add> <面板号> <页号> <路径…>`

    返回 {"op":…, "panel":…, "page":…, "paths":[…]}；不是这种调用就返回 None。
    三种操作：copy=复制到、move=移动到（菜单只出这两项）；add 是老版本「添加到」的入口，
    还认（老命令行不至于失效），但菜单里已经不再生成。
    """
    args = list(argv)
    for pos, arg in enumerate(args):
        head = str(arg).lower()
        if head not in ("--jyl-add", "--jyl-panel-add"):
            continue
        rest = args[pos + 1:]
        panel = 0
        if head == "--jyl-panel-add":
            # 顺序跟菜单里生成的一致：操作 面板号 页号 路径
            if len(rest) < 4:
                return None
            try:
                panel = int(rest[1])
            except Exception:
                panel = 0
            rest = [rest[0]] + rest[2:]
        if len(rest) < 3:
            return None
        op = str(rest[0]).lower()
        if op not in ("copy", "move", "add"):
            op = "copy"
        try:
            page = int(rest[1])
        except Exception:
            page = 0
        paths = [str(p) for p in rest[2:] if str(p).strip()]
        return {"op": op, "panel": max(0, panel), "page": max(0, page), "paths": paths}
    return None


def _shell_log(text: str) -> None:
    """右键菜单这条链路留一份日志（GUI 没有控制台，出了问题只能翻文件）。"""
    import time

    try:
        path = os.path.join(data_dir(), "shellmenu.log")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except Exception:
        pass


def _cmd_payload(cmd) -> bytes:
    """命令报文：`jyl:` + JSON + 换行。换行是给接收端分句用的，读不全就等，别猜。"""
    import json

    return b"jyl:" + json.dumps(cmd, ensure_ascii=False).encode("utf-8") + b"\n"


def _decode_page_cmd(data):
    """socket 报文里如果是一条右键菜单命令（`jyl:{…}`），解出来；不是就返回 None。"""
    import json

    raw = bytes(data or b"")
    if not raw.startswith(b"jyl:"):
        return None
    try:
        cmd = json.loads(raw[4:].decode("utf-8"))
    except Exception:
        return None
    if isinstance(cmd, dict) and cmd.get("op") in ("copy", "move"):
        return cmd
    return None


def _merge_page_cmds(cmds):
    """把一批单文件的右键菜单命令并成 [(op, 面板号, 页号, [路径…]), …]。

    shell 用 Document 模型是**一个文件调一次**，所以同一个「移动到 ▸ 常用」点到 10 个文件，
    就是 10 条各带一个路径的命令；并起来登记一次、托盘只提示一次。
    面板号一起进 key：多块面板时「副本 1 的常用」和「捷易理的常用」不是同一页。
    """
    groups: dict = {}
    order = []
    for c in cmds or []:
        try:
            page = int(c.get("page") or 0)
        except Exception:
            page = 0
        try:
            panel = int(c.get("panel") or 0)
        except Exception:
            panel = 0
        op = "move" if str(c.get("op")).lower() == "move" else (
            "add" if str(c.get("op")).lower() == "add" else "copy")
        key = (op, max(0, panel), page)
        if key not in groups:
            groups[key] = []
            order.append(key)
        for p in (c.get("paths") or []):
            if p and p not in groups[key]:
                groups[key].append(p)
    return [(op, panel, page, groups[(op, panel, page)]) for op, panel, page in order]


@contextlib.contextmanager
def _config_lock(timeout: float = 20.0):
    """离线改配置时按文件锁排队：多选一口气起好几个进程，谁也别踩谁。"""
    import msvcrt
    import time

    path = os.path.join(data_dir(), "deskbook.lock")
    end = time.time() + timeout
    fh = None
    while True:
        try:
            fh = open(path, "a+b")
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            if fh is not None:
                try:
                    fh.close()
                except Exception:
                    pass
                fh = None
            if time.time() >= end:
                break            # 等太久就不等了，照常干活，别让用户以为点了没反应
            time.sleep(0.08)
    try:
        yield
    finally:
        if fh is not None:
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except Exception:
                pass
            try:
                fh.close()
            except Exception:
                pass


def _panel_of_cmd(cmd, root_cfg=None) -> int:
    """命令里的面板号：0 = 主面板；副本号超出「现在有几块面板」就按主面板算。"""
    try:
        panel = int((cmd or {}).get("panel") or 0)
    except Exception:
        panel = 0
    if panel <= 0:
        return 0
    root = root_cfg if isinstance(root_cfg, dict) else load_config()
    pins = root.get("pins")
    copies = len(pins) - 1 if isinstance(pins, list) and pins else 0
    return panel if panel <= copies else 0


def _apply_page_cmd_offline(cmd) -> int:
    """面板没在跑时，一个右键菜单不值得把整套界面拉起来：建一块隐形面板改完配置就退。"""
    from deskbook import DeskBook

    with _config_lock():
        root = load_config()
        panel = _panel_of_cmd(cmd, root)
        holder = {}
        if panel:
            book = DeskBook(
                load_panel(panel, root),
                panel_index=panel,
                save_hook=lambda: save_panel(panel, holder["book"].cfg),
                shortcut_home=panel_shortcut_dir(panel),
                root_cfg=root,
            )
        else:
            book = DeskBook(root)
        holder["book"] = book
        try:
            added, moved_page, failed = book.add_from_explorer(
                cmd.get("op"), cmd.get("page"), cmd.get("paths") or []
            )
            if panel:
                save_panel(panel, book.cfg)
            name = book._page_title(book._page)
            where = "%s（%s）" % (APP_NAME, "%s %d" % (PANEL_LABEL, panel)) if panel else APP_NAME
            line = "%s（离线）：%s「%s」新增 %d 个，挪页 %d 个，没搬动 %d 个" % (
                where, cmd.get("op"), name, added, moved_page, failed
            )
            _shell_log(line)
            print(line)
        finally:
            book.deleteLater()
    return 0


# ---------------------------------------------------------------- 开机自启（服务）

def _drop_run_entries() -> None:
    """自启已交给服务，注册表 Run 里的老项（含改名前的 JieYiLi）一并清掉。"""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            for name in RUN_NAMES:
                try:
                    winreg.DeleteValue(key, name)
                except OSError:
                    pass
    except OSError:
        pass


def autostart_enabled() -> bool:
    return svc.installed()


# ---------------------------------------------------------------- 全局快捷键

class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, event_type, message):
        from ctypes import wintypes

        try:
            if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    slot = int(msg.wParam) - HOTKEY_ID
                    if 0 <= slot < MAX_PINS:
                        self.callback(slot)      # 按的是哪一枚的键，就把面板开到那一枚上头
                        return True, 0
        except Exception:
            pass
        return False, 0


def register_hotkey(mods: int = 0, vk: int = 0, slot: int = 0) -> bool:
    """按配置里的组合键注册第 slot 枚（0 = 主按钮）；mods/vk 都为 0 就按默认 Ctrl+Alt+D。"""
    try:
        if not mods and not vk:
            mods, vk = hk.MOD_CONTROL | hk.MOD_ALT, 0x44
        return bool(ctypes.WinDLL("user32").RegisterHotKey(None, HOTKEY_ID + slot, mods, vk))
    except Exception:
        return False


def unregister_hotkey(slot: int | None = None) -> None:
    """不给 slot 就把所有小方块的快捷键一起注销。"""
    slots = range(MAX_PINS) if slot is None else (slot,)
    for i in slots:
        try:
            ctypes.WinDLL("user32").UnregisterHotKey(None, HOTKEY_ID + i)
        except Exception:
            pass


# ---------------------------------------------------------------- 主体

class App(QObject):
    def __init__(self, app: QApplication, cfg: dict):
        super().__init__()
        self.app = app
        self.cfg = cfg
        # 面板和任务栏小方块都改成「用到才建」：启动只起托盘 + 快捷键，
        # 面板那一整套模块（deskbook / desk_icons / desk_dnd）第一次开合时才加载
        self._book = None
        self._nudge_bufs = {}          # 每条连接一份字节缓冲（多选时会同时来好几条）
        self._pending_cmds = []        # 攒着的右键菜单命令，见 _queue_page_cmd
        self._cmd_timer = None
        # 任务栏上的小方块：第 0 枚是主按钮，后面是副本（各管各的位置/大小/图标，
        # 也各管各的面板：第 i 枚开的就是第 i 块面板）
        self.pins: list = []
        self._panel_books: dict = {}   # 副按钮各自那块面板（用到才建）
        self._pins_snapshot: list = [] # 上一次生效的任务栏清单（删副本时靠它认出删的是第几枚）
        self._last_pin = None          # 最近点的那一枚：面板弹在它正上方
        # 桌面窗口：摆在桌面上那几块自留地（主按钮配置里点「＋ 添加桌面窗口」加的）
        self.wins: list = []
        self.icon = app_icon()
        self.app.setWindowIcon(self.icon)

        # 第二个实例通过本地 socket 叫醒这个
        from PyQt6.QtNetwork import QLocalServer

        QLocalServer.removeServer("Jeily.Single")
        self.server = QLocalServer(self)
        self.server.newConnection.connect(self._on_second_instance)
        self.server.listen("Jeily.Single")

        self.filter = HotkeyFilter(self._on_hotkey)
        self.app.installNativeEventFilter(self.filter)
        self._hotkey_text = ""
        self._hotkey_ok = True
        self._hotkey_failed = []

        self._build_tray()
        # 提示卡片跟面板皮肤同一个来源：换肤后下一次弹出来就是新底色
        toast.set_skin_provider(lambda: str(self.cfg.get("skin") or "dark"))
        self.apply_hotkey()
        self.apply_taskbar()
        self.apply_windows()
        QTimer.singleShot(400, self._maybe_first_run_tip)
        # 面板别等第一次点击才现建：开机后趁空闲先把面板和它的图标、玻璃底热好
        QTimer.singleShot(1500, self._warm_book)
        QTimer.singleShot(3000, self._warm_glass)

    # ---------- 面板（延迟创建）
    @property
    def book(self):
        return self.book_of(0)

    def book_of(self, index: int = 0):
        """第 index 块面板：0 = 主按钮那块，1 起 = 各副本自己那块。

        副本面板是独立的一份配置（panels\\panelN.dat）、独立的快捷方式目录
        （shortcuts\\副本N），跟主面板互不干扰；第一次用到才建。
        """
        try:
            index = max(0, int(index))
        except Exception:
            index = 0
        if index == 0:
            if self._book is None:
                from deskbook import DeskBook

                self._book = DeskBook(self.cfg)
                # 面板顶排那个「程序配置」按钮，走的就是托盘「配置…」这一套（同一份面板、同一套落盘/预览）
                self._book.on_open_prefs = self._open_prefs
                # 自动隐藏时别把"鼠标正停在任务栏小方块上"当成离开
                self._book.pin_rect_provider = self._pin_rect
                self._book.pin_rects_provider = self._pin_rects
            return self._book
        book = self._panel_books.get(index)
        if book is not None:
            return book
        from desk_config import load_panel, panel_shortcut_dir, save_panel
        from deskbook import DeskBook

        cfg = load_panel(index, self.cfg)
        book = DeskBook(cfg, panel_index=index, root_cfg=self.cfg)
        self._bind_panel(book, index)
        self._panel_books[index] = book
        return book

    def _bind_panel(self, book, index: int):
        """把一块面板绑到第 index 枚按钮上（落盘文件、快捷方式目录、齿轮入口一起绑）。"""
        from desk_config import panel_shortcut_dir, save_panel

        index = max(0, int(index))
        book.panel_index = index
        book.shortcut_home = panel_shortcut_dir(index)

        def _save(i=index, book_ref=book):
            save_panel(i, book_ref.cfg)

        book._save_hook = _save
        book.on_open_prefs = self._open_prefs
        book.pin_rect_provider = self._pin_rect
        book.pin_rects_provider = self._pin_rects

    def _books_in_use(self):
        """已经建出来的面板（主 + 副本），用来「一次只留一块」。"""
        out = []
        if self._book is not None:
            out.append(self._book)
        out.extend(self._panel_books.values())
        return out

    def _drop_panel(self, index: int):
        """副本被删掉了：它那块面板、它的配置、它的 shortcuts\\副本N 一起收掉（进回收站）。"""
        try:
            index = int(index)
        except Exception:
            return
        if index <= 0:
            return
        book = self._panel_books.pop(index, None)
        if book is not None:
            try:
                book.close()
            except Exception:
                pass
            try:
                book.deleteLater()
            except Exception:
                pass
        try:
            from desk_config import drop_panel

            drop_panel(index)
        except Exception:
            pass
        try:
            from desk_config import shortcut_dir

            folder = os.path.join(shortcut_dir(), "副本%d" % index)
            if os.path.isdir(folder):
                from desk_dnd import recycle

                if not recycle(folder):
                    shutil.rmtree(folder, ignore_errors=True)
        except Exception:
            pass

    def _close_panel_book(self, book):
        """收掉一块面板窗口，但不碰它的配置文件（面板要整体前移时用）。"""
        try:
            book.close()
        except Exception:
            pass
        try:
            book.deleteLater()
        except Exception:
            pass

    def _recycle_panel_dir(self, index: int):
        """把 shortcuts\\副本N 整个丢回收站（捞得回来）。"""
        try:
            from desk_config import shortcut_dir

            folder = os.path.join(shortcut_dir(), "副本%d" % index)
            if not os.path.isdir(folder):
                return
            from desk_dnd import recycle

            if not recycle(folder):
                shutil.rmtree(folder, ignore_errors=True)
        except Exception:
            pass

    def _prune_panels(self, pins):
        """副本被删掉了：它那块面板连 shortcuts\\副本N 一起收掉，后面的整块往前挪一位。

        按钮本身没有 id，位置就是它的身份：拿「清单前后只差一项」判断删的是第几枚。
        """
        from desk_config import MAX_PANELS, drop_panel, shift_panels

        old = list(getattr(self, "_pins_snapshot", None) or [])
        new = [dict(p) for p in (pins or [])]
        deleted = None
        if old and len(new) < len(old):
            for k in range(len(old)):
                if old[:k] + old[k + 1:] == new:
                    deleted = k
                    break
            if deleted is None:
                deleted = len(new)          # 认不出来就当删的是最后那一枚
        self._pins_snapshot = new
        if deleted is None or deleted <= 0:
            return
        # 先把它自己的东西收回回收站，再把后面的挪上来
        try:
            drop_panel(deleted)
        except Exception:
            pass
        self._recycle_panel_dir(deleted)
        try:
            shift_panels(deleted)
        except Exception:
            pass
        books = dict(self._panel_books)
        self._panel_books.clear()
        for index, book in sorted(books.items()):
            if index < deleted:
                self._panel_books[index] = book
            elif index == deleted:
                self._close_panel_book(book)
            else:
                self._bind_panel(book, index - 1)
                self._panel_books[index - 1] = book
        # 挪完最后一份是重复的，收掉
        try:
            drop_panel(MAX_PANELS - 1)
        except Exception:
            pass
        self._recycle_panel_dir(MAX_PANELS - 1)

    def _pin_rects(self):
        """所有露着的小方块（主 + 副本）：点哪一个都不算「点面板外面」。"""
        out = []
        for pin in self.pins:
            try:
                if pin.isVisible():
                    out.append(pin.frameGeometry())
            except Exception:
                continue
        return out

    def _pin_rect(self):
        """最近点的那枚小方块；没点过就用第一枚露出来的（面板弹在它正上方）。"""
        try:
            if self._last_pin is not None and self._last_pin.isVisible():
                return self._last_pin.frameGeometry()
        except Exception:
            pass
        for pin in self.pins:
            try:
                if pin.isVisible():
                    return pin.frameGeometry()
            except Exception:
                continue
        return None

    def _ensure_pins(self, count: int):
        """任务栏小方块也延迟创建：按清单长度建，没开「在任务栏显示」就一枚都不建。"""
        if count <= 0:
            return
        from functools import partial

        from taskbar_pin import TaskbarPin

        while len(self.pins) < count:
            widget = TaskbarPin(self.icon, None, self._popup_tray_menu)
            widget._on_click = partial(self._on_pin_click, widget)
            widget.siblings = partial(self._siblings_of, widget)
            self.pins.append(widget)

    def _siblings_of(self, me):
        """排在我前面的那几枚这一轮在哪儿（物理像素）；叠在同一个位置上时要靠它让开。

        只躲「优先级比我高」的（清单里靠前的），不躲后面的：每枚的位置只由排在它前面的决定，
        两个 tick 谁先跑都不会来回抢同一个位置。
        """
        out = []
        mine = int(getattr(me, "priority", 0) or 0)
        for pin in self.pins:
            if pin is me or int(getattr(pin, "priority", 0) or 0) >= mine:
                continue
            try:
                if pin.isVisible() and pin._rect_px is not None:
                    out.append(pin._rect_px)
            except Exception:
                continue
        return out

    def _on_pin_click(self, widget):
        self._last_pin = widget
        try:
            index = self.pins.index(widget)
        except ValueError:
            index = 0
        self._toggle(index)

    # ---------- 托盘
    def _build_tray(self):
        self.tray = QSystemTrayIcon(self.icon, self.app)
        menu = QMenu()
        # 最上面一行写死当前版本：不点不选，就是让人一眼看出手里这份是哪一版
        act_ver = QAction("%s %s" % (APP_NAME, version_build()), self)
        act_ver.setEnabled(False)
        menu.addAction(act_ver)
        menu.addSeparator()
        # 菜单里不再放「显示面板」：左键单击/双击托盘图标就能开合，菜单只留设置类入口
        act_prefs = QAction("配置…", self)
        act_prefs.triggered.connect(self._open_prefs)
        menu.addAction(act_prefs)
        act_add = QAction("添加程序…", self)
        act_add.triggered.connect(self._add_files)
        menu.addAction(act_add)
        menu.addSeparator()
        act_open_cfg = QAction("打开配置文件夹", self)
        act_open_cfg.triggered.connect(self._open_config_dir)
        menu.addAction(act_open_cfg)
        self.act_autostart = QAction("开机自启（系统服务）", self)
        self.act_autostart.setCheckable(True)
        self.act_autostart.setChecked(autostart_enabled())
        self.act_autostart.setToolTip("由 JeilyService 以系统服务方式守护：开机即起，被杀 5 秒内自己回来")
        self.act_autostart.toggled.connect(self._set_autostart)
        menu.addAction(self.act_autostart)
        menu.addSeparator()
        act_quit = QAction("退出", self)
        act_quit.triggered.connect(self.quit)
        menu.addAction(act_quit)
        menu.aboutToShow.connect(self._style_tray_menu)
        self.tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()
        self._refresh_tooltip()

    def _style_tray_menu(self):
        """菜单样式跟着皮肤走；面板模块这时才第一次加载，启动不受影响。"""
        try:
            from deskbook import menu_qss

            self.tray_menu.setStyleSheet(menu_qss(str(self.cfg.get("skin") or "dark")))
        except Exception:
            pass

    def _refresh_tooltip(self):
        hint = self._hotkey_text or "点托盘图标"
        self.tray.setToolTip("%s %s · %s 开合" % (APP_NAME, version_build(), hint))

    def _popup_tray_menu(self, pos):
        """任务栏小方块右键：把托盘那份菜单弹出来。"""
        try:
            self.tray_menu.popup(pos)
        except Exception:
            pass

    # ---------- 快捷键（每枚小方块各一个）
    def apply_hotkey(self) -> bool:
        """按清单重新注册：第 i 枚用 pins[i]["hotkey"]，空字符串表示这枚不设。

        同一组合键被两枚同时占用时，后面的那枚跳过（先注册的算数）。
        """
        from pin_store import ensure

        unregister_hotkey()
        self._hotkey_text = ""
        self._hotkey_ok = True
        self._hotkey_failed = []
        seen = set()
        try:
            pins = ensure(self.cfg)
        except Exception:
            pins = []
        for slot, pin in enumerate(pins[:MAX_PINS]):
            text = str(pin.get("hotkey") or "").strip()
            if slot == 0:
                self._hotkey_text = text
            combo = hk.parse_hotkey(text)
            if not combo:
                continue
            if combo in seen:
                self._hotkey_failed.append((slot, text, "duplicate"))
                continue
            if register_hotkey(combo[0], combo[1], slot):
                seen.add(combo)
            else:
                self._hotkey_ok = False
                self._hotkey_failed.append((slot, text, "busy"))
        self._refresh_tooltip()
        return self._hotkey_ok

    # ---------- 任务栏按钮（主 + 副本）
    def apply_taskbar(self):
        try:
            from pin_store import ensure

            self._apply_pins(ensure(self.cfg), prune=True)
        except Exception as exc:  # noqa: BLE001
            print("任务栏小按钮没摆上：%r" % (exc,), flush=True)

    def _apply_pins(self, pins, prune: bool = False):
        """把清单摆到任务栏上：缺几枚建几枚，多出来的收起。

        prune=True 表示这次是「真的改了配置」（不是设置面板里的预览）：被删掉的
        副本，它那块面板和 shortcuts\\副本N 一起收掉。
        """
        from pin_store import from_legacy, norm_pin

        pins = [norm_pin(p) for p in (pins or [])] or [from_legacy(self.cfg)]
        if not any(pin.get("place") for pin in pins) and not self.pins:
            return                  # 全关着、也没建过半枚：别为了关掉去加载模块
        if prune:
            self._prune_panels(pins)
        self._ensure_pins(len(pins))
        for order, (widget, pin) in enumerate(zip(self.pins, pins)):
            widget.priority = order
            widget.apply(bool(pin.get("place")), pin.get("place") or "tray_left",
                         int(pin.get("size") or 0), int(pin.get("offset") or 0),
                         str(pin.get("icon") or ""))
        for widget in self.pins[len(pins):]:
            try:
                widget.enabled = False
                widget._rect_px = None
                widget.hide()
            except Exception:
                pass
        # 加了/删了副本就多一块/少一块面板：右键菜单当场跟着从两级变三级（或变回来）
        if prune:
            self._sync_shell_menu()

    def _sync_shell_menu(self):
        """按「现在有几块面板」重写资源管理器右键菜单（没装就什么都不做）。"""
        try:
            import shell_menu

            if shell_menu.installed():
                shell_menu.install(shell_menu.panels_from(self.cfg))
        except Exception as exc:  # noqa: BLE001
            print("右键菜单没跟上面板数：%r" % (exc,), flush=True)

    # ---------- 桌面窗口（桌面上那几块自留地）
    def apply_windows(self):
        try:
            from desktwin import load_windows

            self._apply_windows(load_windows(self.cfg))
        except Exception as exc:  # noqa: BLE001
            print("桌面窗口没摆上：%r" % (exc,), flush=True)

    def _new_win_widget(self, cfg):
        from desktwin import DesktopWindow

        widget = DesktopWindow(dict(cfg))
        widget.skin = str(self.cfg.get("skin") or "dark")
        widget.no_arrow = bool(self.cfg.get("no_arrow", True))
        widget.root_cfg = self.cfg          # 清 board 残留时要知道别块板子在用什么
        widget.on_save = self._save_windows
        widget.on_open_prefs = self._open_prefs_for_window
        widget.on_remove = self._remove_window
        return widget

    def _apply_windows(self, wins):
        """按清单摆到桌面上：缺几块建几块，多的收起；cfg 里的字典就是这块板的活配置。"""
        from desktwin import MAX_WINDOWS, norm_win

        wins = list(wins or [])[:MAX_WINDOWS]
        self.cfg["windows"] = wins
        # 一块板一个 board 夹子：老配置里堆在 board 根上的搬进自己那块，面板改名夹子跟着改
        try:
            from desktwin import migrate_board

            if migrate_board(self.cfg):
                save_config(self.cfg)
        except Exception as exc:  # noqa: BLE001
            print("board 夹子归位失败：%r" % (exc,), flush=True)
        while len(self.wins) < len(wins):
            self.wins.append(self._new_win_widget(norm_win({}, len(self.wins))))
        for index, (widget, cfg) in enumerate(zip(self.wins, wins)):
            widget.cfg = cfg
            widget.index = index
            widget.skin = str(self.cfg.get("skin") or "dark")
            widget.no_arrow = bool(self.cfg.get("no_arrow", True))
            widget.refresh(cfg)
            if not cfg.get("visible", True):
                widget.hide()
                continue
            if not widget.isVisible() and not widget.move_to_saved():
                widget.move(140 + 36 * index, 140 + 36 * index)
                cfg["x"], cfg["y"] = int(widget.x()), int(widget.y())
            widget.show()
        for widget in self.wins[len(wins):]:
            widget.hide()

    def _add_window_cfg(self):
        """配置面板点了「＋ 添加桌面窗口」：马上在桌面上开一块空板，返回它的配置。"""
        from desktwin import MAX_WINDOWS, new_window, norm_win

        alive = [w.cfg for w in self.wins if isinstance(w.cfg, dict)]
        if len(alive) >= MAX_WINDOWS:
            return None
        area = self.app.primaryScreen().availableGeometry()
        cfg = new_window([norm_win(w, i) for i, w in enumerate(alive)], area)
        widget = self._new_win_widget(cfg)
        widget.index = len(self.wins)
        widget.refresh(cfg)
        if not widget.move_to_saved():
            widget.move(140 + 36 * len(alive), 140 + 36 * len(alive))
            cfg["x"], cfg["y"] = int(widget.x()), int(widget.y())
        widget.show()
        self.wins.append(widget)
        return cfg

    def _remove_window(self, index: int):
        if 0 <= index < len(self.wins):
            widget = self.wins.pop(index)
            try:
                # 删板子：当初「移动」搬进程序目录的东西搬回它原来的位置，别跟着板子一起没
                n = widget.release_items() if hasattr(widget, "release_items") else 0
                if n:
                    print("删板子：把 %d 个东西搬回原位置" % n, flush=True)
            except Exception:
                pass
            try:
                widget.cfg["visible"] = False
                widget.hide()
                widget.deleteLater()
            except Exception:
                pass
            # 清单里已经没有这块板了，再清一次 board：它留下的东西这回才算真没人用
            try:
                from desktwin import sweep_board

                self.cfg["windows"] = [dict(w.cfg) for w in self.wins if isinstance(w.cfg, dict)]
                if sweep_board(self.cfg):
                    save_config(self.cfg)
            except Exception:
                pass

    def _save_windows(self, *_args):
        """板子自己拖了位置 / 右键改了标题栏：直接落盘（配置面板开着时也会同步）。"""
        try:
            self.cfg["windows"] = [dict(w.cfg) for w in self.wins if isinstance(w.cfg, dict)]
            save_config(self.cfg)
        except Exception:
            pass

    def _preview_windows(self, wins):
        try:
            self._apply_windows(wins)
        except Exception:
            pass

    def _sync_win_skin(self):
        """面板那边换了皮肤/去箭头：桌面窗口跟着换，不用重启。"""
        skin = str(self.cfg.get("skin") or "dark")
        no_arrow = bool(self.cfg.get("no_arrow", True))
        for widget in self.wins:
            cfg = getattr(widget, "cfg", None)
            if not isinstance(cfg, dict):
                continue
            if widget.skin != skin or widget.no_arrow != no_arrow:
                widget.skin = skin
                widget.no_arrow = no_arrow
                widget.refresh(cfg)

    def _open_prefs_for_window(self, widget, index: int):
        """板子标题栏那个齿轮 / 右键「设置这块…」：直接停在它自己那一页。"""
        self._open_prefs(int(index) + 1)

    # ---------- 配置面板
    def _open_prefs(self, start_tab=0):
        from desktwin import norm_win
        from pin_store import ensure, mirror, norm_pin

        from prefs import PrefsDialog

        if not isinstance(start_tab, int) or isinstance(start_tab, bool):
            start_tab = 0
        # 打开面板前的样子，取消要还原（面板里选位置/建副本/调大小都是即时预览，会先动任务栏）
        before = [dict(pin) for pin in ensure(self.cfg)]
        before_wins = [dict(w.cfg) for w in self.wins if isinstance(w.cfg, dict)]
        dlg = PrefsDialog(self.cfg, None, on_preview=self._preview_pins)
        dlg.on_add_window = self._add_window_cfg
        dlg.on_remove_window = self._remove_window
        dlg.on_preview_windows = self._preview_windows
        dlg.set_top(max(0, int(start_tab or 0)))
        self._center_dialog(dlg, start_tab)
        if dlg.exec() != dlg.DialogCode.Accepted:
            try:
                self._apply_pins(before)
            except Exception:
                pass
            try:
                self._apply_windows([norm_win(w, i) for i, w in enumerate(before_wins)])
            except Exception:
                pass
            return
        values = dlg.result_values()
        pins = [norm_pin(p) for p in (values.get("pins") or [])]
        for index, pin in enumerate(pins):
            pin["icon"] = self._adopt_pin_icon(pin.get("icon") or "", index)
        self.cfg["pins"] = pins or [norm_pin({})]
        mirror(self.cfg, self.cfg["pins"][0])
        self.cfg["hotkey"] = str(values.get("hotkey") or "")
        wins = [norm_win(w, i) for i, w in enumerate(values.get("windows") or [])]
        self.cfg["windows"] = wins
        save_config(self.cfg)
        ok = self.apply_hotkey()
        self.apply_taskbar()
        self._apply_windows(wins)

        bad = [(slot, text, why) for slot, text, why in getattr(self, "_hotkey_failed", [])
               if text]
        if bad:
            from pin_store import copy_label

            slot, text, why = bad[0]
            msg = ("快捷键 %s 已经被别的程序占用了，换一个试试。" % text if why == "busy"
                   else "「%s」的快捷键 %s 和前面那枚重复了，只给了前面那枚。"
                        % (copy_label(slot), text))
            toast.warn(APP_NAME, msg, 5000)

    def _center_dialog(self, dlg, start_tab=0):
        """设置面板摆到「看得见」的屏幕正中：优先那块板所在的屏，其次鼠标所在的屏。

        多显示器时 Qt 默认可能把它摆到两屏之间的空白区（板子在副屏尤其容易），
        所以这里自己算一次，再夹回那块屏的可用区域。
        """
        from PyQt6.QtGui import QCursor, QGuiApplication

        scr = None
        try:
            if isinstance(start_tab, int) and start_tab > 0 and len(self.wins) >= start_tab:
                scr = self.wins[start_tab - 1].screen()
        except Exception:
            scr = None
        if scr is None:
            scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if scr is None:
            return
        # 先把最小高度顶到这一页真正需要的高度，再算 size / 位置，免得显示后又被撑高、位置偏下
        try:
            dlg._sync_min_size()
        except Exception:
            pass
        dlg.adjustSize()
        g = scr.availableGeometry()
        w = min(dlg.width(), g.width())
        h = min(dlg.height(), g.height())
        dlg.move(g.left() + max(0, (g.width() - w) // 2),
                 g.top() + max(0, (g.height() - h) // 2))

    def _adopt_pin_icon(self, path: str, index: int = 0) -> str:
        """把挑好的图标拷进程序目录（pin_icon<后缀>、副本是 pin_icon_2<后缀>），
        别让用户清理下载目录后图标丢了。"""
        path = str(path or "").strip()
        if not path or not os.path.isfile(path):
            return ""
        try:
            target_dir = data_dir()
            ext = os.path.splitext(path)[1].lower() or ".png"
            if os.path.dirname(os.path.abspath(path)) == os.path.abspath(target_dir):
                return path                       # 已经在程序目录里了，原样用
            name = "pin_icon" if not index else "pin_icon_%d" % index
            dst = os.path.join(target_dir, name + ext)
            if os.path.abspath(path) != os.path.abspath(dst):
                shutil.copyfile(path, dst)
            return dst
        except Exception:
            return path

    def _preview_pins(self, pins):
        """配置面板里一选中/一拖滑块/换图标/建副本就在任务栏上摆出来看，先不落盘。"""
        try:
            self._apply_pins(pins)
        except Exception:
            pass

    def _on_tray_activated(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            # 面板是「点外面自动收起」的：点托盘那一下先被判成点外面收起了，
            # 紧跟着的这次 toggle 就别再把它打开（不然点了托盘跟没点一样）
            if self._book is not None and self._book.closed_by_outside():
                return
            self._toggle()

    def _toggle(self, index: int = 0):
        """开合第 index 块面板：点哪一枚小方块就开它自己那块，别的先收起来。"""
        self._sync_win_skin()
        try:
            index = max(0, int(index))
        except Exception:
            index = 0
        book = self.book_of(index)
        for other in self._books_in_use():
            if other is book:
                continue
            try:
                if other.isVisible():
                    other.hide()
            except Exception:
                pass
        book.toggle()

    def _warm_book(self):
        """开机空闲时先把面板建出来（含所有图标），第一次点小方块就不用现建现读。"""
        try:
            self.book
        except Exception:
            pass
        # 副本各有一块面板，也趁空闲一块块热起来（隔一会儿建一块，别在开机那一下挤在一起）
        try:
            from pin_store import ensure

            count = min(len(ensure(self.cfg)), MAX_PINS)
        except Exception:
            count = 1
        for index in range(1, count):
            QTimer.singleShot(400 * index, lambda i=index: self._warm_one(i))

    def _warm_one(self, index: int):
        try:
            self.book_of(index)
        except Exception:
            pass

    def _warm_glass(self):
        """再把开面板时最冷的那几步（屏幕抓取、第一帧绘制）先走一遍。"""
        book = self._book
        if book is None:
            return
        try:
            if not book.isVisible():
                book.prewarm()
        except Exception:
            pass

    def _on_hotkey(self, slot: int = 0):
        """按了第 slot 枚的快捷键：它自己那块面板开在那一枚正上方（再按一次收起）。"""
        try:
            if 0 <= slot < len(self.pins):
                self._last_pin = self.pins[slot]
        except Exception:
            pass
        self._toggle(slot)

    def _add_files(self):
        self.book.show_desk()
        QTimer.singleShot(120, self.book._add_files)

    def _open_config_dir(self):
        try:
            os.startfile(data_dir())  # noqa: S606
        except Exception:
            pass

    def _set_autostart(self, enabled):
        """勾上=以管理员身份装守护服务，取消=卸载服务（各弹一次 UAC）。"""
        args = ["--service-install"] if enabled else ["--service-uninstall"]
        try:
            ok = svc.elevate(args)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(None, APP_NAME, "开机自启设置失败：%s" % exc)
            ok = False
        if not ok:
            toast.warn(
                APP_NAME,
                "没有拿到管理员权限，开机自启没改成。可以右键用管理员身份运行 \n%s --service-install"
                % sys.executable,
                7000,
            )
        else:
            toast.info(
                APP_NAME,
                "已申请管理员权限，正在%s守护服务…" % ("安装" if enabled else "卸载"),
                4000,
            )
        # 结果要等提权进程干完，过一会儿再回读
        QTimer.singleShot(6000, self._refresh_autostart_state)

    def _refresh_autostart_state(self):
        try:
            now = autostart_enabled()
        except Exception:
            return
        if self.act_autostart.isChecked() != now:
            self.act_autostart.blockSignals(True)
            self.act_autostart.setChecked(now)
            self.act_autostart.blockSignals(False)

    def _maybe_first_run_tip(self):
        if self._hotkey_text and not self._hotkey_ok:
            toast.warn(
                APP_NAME,
                "快捷键 %s 被别的程序占用了，可以先用托盘图标开合，或右键托盘「配置…」换一个。"
                % self._hotkey_text,
                5000,
            )

    def _on_second_instance(self):
        # 多选时 shell 是一个文件一个进程地调，待处理的连接可能同时排着好几条，
        # 所以这里要循环取干净，只取一条会漏掉后面几条命令。
        while self.server.hasPendingConnections():
            conn = self.server.nextPendingConnection()
            if conn is None:
                break
            self._nudge_bufs[conn] = b""
            conn.readyRead.connect(lambda c=conn: self._read_nudge(c))
            conn.disconnected.connect(lambda c=conn: self._nudge_done(c))

    def _read_nudge(self, conn, final=False):
        """收第二条进程发来的话：默认是一句 "show"，也可能是一条右键菜单命令。

        不能读到一次就处理——命令是 JSON，几百字节，readyRead 常常只到一半；
        攒到看见结尾的换行（或对端已经断开）再动，免得半截报文被当成"叫醒面板"。
        缓冲挂在各自的连接上：好几条连接同时在递时不能混用一个缓冲。
        """
        buf = self._nudge_bufs.get(conn, b"")
        try:
            chunk = bytes(conn.readAll())
            if chunk:
                buf += chunk
                self._nudge_bufs[conn] = buf
        except Exception:
            pass
        if not final and b"\n" not in buf and len(buf) < 8000:
            return
        self._nudge_bufs.pop(conn, None)
        cmd = _decode_page_cmd(buf.strip())
        if cmd is None:
            _shell_log("socket 收到 %d 字节、不是命令（按叫醒面板处理）" % len(buf))
        if cmd is not None:
            QTimer.singleShot(0, lambda c=cmd: self._queue_page_cmd(c))
        else:
            QTimer.singleShot(0, self._show_from_nudge)

    def _nudge_done(self, conn):
        """对端断开：把剩下的字节收干净再处理，然后把这根连接扔掉。"""
        try:
            self._read_nudge(conn, final=True)
        finally:
            self._nudge_bufs.pop(conn, None)
            conn.deleteLater()

    def _queue_page_cmd(self, cmd):
        """先攒一下再登记：多选是 N 个进程各递一条，攒成一个批次只提示一次。"""
        self._pending_cmds.append(cmd)
        if self._cmd_timer is None:
            self._cmd_timer = QTimer(self)
            self._cmd_timer.setSingleShot(True)
            self._cmd_timer.timeout.connect(self._flush_page_cmds)
        self._cmd_timer.start(450)

    def _flush_page_cmds(self):
        """同一操作 + 同一页的都并成一条，按批登记；托盘只弹一次。"""
        cmds, self._pending_cmds = self._pending_cmds, []
        if not cmds:
            return
        for op, panel, page, paths in _merge_page_cmds(cmds):
            self._apply_page_cmd({"op": op, "panel": panel, "page": page, "paths": paths})

    def _apply_page_cmd(self, cmd):
        """右键菜单递进来的「复制到 / 移动到 ▸ 某面板 ▸ 某页」：登记进那块面板，托盘说一句。"""
        paths = [str(p) for p in (cmd.get("paths") or [])]
        panel = _panel_of_cmd(cmd, self.cfg)
        _shell_log("收到 op=%s panel=%d page=%s 共 %d 个：%s" % (
            cmd.get("op"), panel, cmd.get("page"), len(paths), " | ".join(paths)))
        try:
            book = self.book_of(panel)
            added, moved_page, failed = book.add_from_explorer(
                cmd.get("op"), cmd.get("page"), paths
            )
        except Exception as exc:  # noqa: BLE001
            _shell_log("登记失败：%r" % (exc,))
            print("右键菜单登记失败：%r" % (exc,), flush=True)
            return
        _shell_log("结果：新增 %d / 挪页 %d / 没搬动 %d" % (added, moved_page, failed))
        try:
            page = int(cmd.get("page") or 0)
        except Exception:
            page = 0
        name = book._page_title(page)
        where = "「%s」" % name if not panel else "%s %d「%s」" % (PANEL_LABEL, panel, name)
        parts = []
        if added:
            parts.append("放入 %d 个" % added)
        if moved_page:
            parts.append("挪页 %d 个" % moved_page)
        if failed:
            parts.append("%d 个没搬动（可能被占用）" % failed)
        if parts:
            verb = {"move": "移动到", "add": "添加到"}.get(cmd.get("op"), "复制到")
            text = "已%s%s：%s" % (verb, where, "，".join(parts))
        else:
            text = "%s里已经有了，没重复添加" % where
        try:
            toast.info(APP_NAME, text, 3500)
        except Exception:
            pass

    def _show_from_nudge(self):
        try:
            self.book.show_desk()
        except Exception as exc:  # noqa: BLE001
            print("叫醒面板失败：%r" % (exc,), flush=True)

    def quit(self):
        # 装了守护服务的话，主动退出要留个"别再拉起"的记号，否则 5 秒后又被拉起来
        try:
            if svc.installed():
                svc.set_pause()
        except Exception:
            pass
        try:
            if self._book is not None:
                self._book._flush_pos()
        except Exception:
            pass
        try:
            for pin in self.pins:
                pin.enabled = False
                pin.hide()
        except Exception:
            pass
        unregister_hotkey()
        self.tray.hide()
        self.app.quit()


# ---------------------------------------------------------------- 入口

def _install_crash_log() -> None:
    """原生崩溃（0xC0000005 这种）也留一份 Python 栈，方便下次回查。

    写到配置目录的 crash.log；faulthandler 的句柄要一直持有，所以挂个全局。
    """
    global _CRASH_FH
    try:
        import faulthandler

        path = os.path.join(data_dir(), "crash.log")
        fh = open(path, "a", encoding="utf-8", buffering=1)
        fh.write("\n--- %s 启动 pid=%s ---\n" % (APP_VERSION, os.getpid()))
        faulthandler.enable(file=fh, all_threads=True)
        _CRASH_FH = fh
    except Exception:
        pass


_CRASH_FH = None


def _menu_allowed() -> bool:
    """能不能改资源管理器右键菜单：只有装好的打包版、默认数据目录才算数。

    源码调试和自检都会带 JEILY_DATA 指到临时目录，它们要是去写 HKCU，
    用户装好的菜单就会被改成调试用的页名 + 沙箱里的 python（2026-12-27 真踩过）。
    """
    if not getattr(sys, "frozen", False):
        return False
    override = str(os.environ.get("JEILY_DATA") or os.environ.get("JIEYILI_DATA") or "").strip()
    return not override


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    flags = {a.lower() for a in argv[1:]}
    # 只有装好的打包版（且默认数据目录）才有资格改右键菜单；别的进程只读不写
    try:
        import shell_menu as _sm

        _sm.allow(_menu_allowed())
    except Exception:
        pass
    if "--version" in argv:
        print("%s %s" % (APP_ID, APP_VERSION))
        return 0

    if "--jyl-menu-sync" in flags:
        # 就地按当前面板/页名把右键菜单重写一遍（不启动界面，修菜单不用先关程序）
        import shell_menu

        panels = shell_menu.panels_from(load_config())
        shell_menu.install(panels, force=True)
        if len(panels) > 1:
            print("右键菜单已按当前页名重写（%d 块面板 → 三级）：%s" % (
                len(panels),
                "；".join("%s：%s" % (p["name"], "、".join(p["pages"])) for p in panels),
            ))
        else:
            print("右键菜单已按当前页名重写：%s" % "、".join(panels[0]["pages"]))
        return 0
    if "--jyl-menu-remove" in flags:
        import shell_menu

        shell_menu.remove(force=True)
        print("右键菜单已移除")
        return 0

    # ---- 服务模式（由 SCM 调用，绝不能走到下面的 GUI 路径）
    if "--service-run" in flags:
        return svc.run_service()
    if "--service-install" in flags:
        ok, msg = svc.install(svc.service_command_line())
        svc.log("安装服务 ok=%s %s" % (ok, msg))
        print(msg)
        if ok:
            _drop_run_entries()
        return 0 if ok else 1
    if "--service-uninstall" in flags:
        ok, msg = svc.uninstall()
        svc.log("卸载服务 ok=%s %s" % (ok, msg))
        print(msg)
        return 0 if ok else 1

    if "--config" in argv:
        # 只是提示：真正的路径由 JEILY_DATA / JIEYILI_DATA 决定
        print("配置文件：%s" % config_path())

    page_cmd = _parse_page_cmd(argv)
    if page_cmd is not None:
        # 记下原始命令行：万一用户点的是「复制」却说点了「移动」，翻日志一眼就知道
        _shell_log("命令行：%s" % (" ".join(str(a) for a in argv),))

    handle, already, delivered = single_instance_guard(
        _cmd_payload(page_cmd) if page_cmd else b"show"
    )
    if already and "--multi" not in argv:
        # 命令真递进去了就撒手；没递进去说明那个"实例"只是离线改配置的短命进程，
        # 于是继续往下走，由下面的 _apply_page_cmd_offline 自己干（带文件锁排队）
        if page_cmd is None or delivered:
            return 0

    # 自启已经交给服务，注册表 Run 里以前那几项清掉（否则会双开）
    _drop_run_entries()

    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    _install_crash_log()

    # 资源管理器右键菜单递过来的「复制到 / 移动到 ▸ 某页」：没实例在跑就地改配置
    if page_cmd is not None:
        return _apply_page_cmd_offline(page_cmd)

    # 自检开关才加载 selftest（平时启动不为它买单）
    if any(a.startswith("--desk") or a in ("--multi", "-m") for a in argv[1:]):
        import selftest

        if selftest.handle_cli(app, argv):
            return 0

    # GUI 起来了：把上次"主动退出"的暂停记号清掉，守护服务继续看家
    try:
        svc.clear_pause()
    except Exception:
        pass

    cfg = load_config()
    save_config(cfg)  # 首次跑就把默认配置落一份，方便用户直接改
    ui = App(app, cfg)
    # 装了资源管理器右键菜单的话，每次起来照当前面板/页名对一遍（页名可能是在别处改的）
    try:
        import shell_menu

        if shell_menu.installed():
            shell_menu.install(shell_menu.panels_from(cfg))
    except Exception:
        pass
    if "--show" in argv:
        QTimer.singleShot(300, ui.book.show_desk)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
