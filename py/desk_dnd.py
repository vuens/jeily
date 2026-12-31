"""捷易理 拖放解析与落盘。

把资源管理器拖进来的东西解析成路径（含桌面虚拟项「::{CLSID}」），
程序/文件夹自动在 shortcuts 目录里建 .lnk，快捷方式问一句复制还是移动。
"""

from __future__ import annotations

import os
import json
import ctypes
import shutil
import subprocess
import sys
import tempfile

from desk_config import shortcut_dir
from desk_icons import (
    SIGDN_DESKTOPABSOLUTEPARSING,
    SIGDN_FILESYSPATH,
    is_shell_path,
    shell_clsid,
    shell_name,
)

SHELL_CIDA = 'application/x-qt-windows-mime;value="Shell IDList Array"'


def _debug_on() -> bool:
    return bool(os.environ.get("JIEYILI_DND_DEBUG"))


def dnd_raw(raw: bytes, note: str = "cida") -> None:
    """调试用：把拖进来的原始字节留一份，拖不进来时好对症。"""
    if not _debug_on():
        return
    try:
        from desk_config import data_dir

        path = os.path.join(data_dir(), "_dnd_raw.log")
        if os.path.exists(path) and os.path.getsize(path) > 200_000:
            return
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("%s len=%d %s\n" % (note, len(raw), bytes(raw).hex()))
    except Exception:
        pass


def shell_paths(mime) -> list[str]:
    """把拖进来的 Shell IDList 解成一串 shell 路径 / 文件路径。

    资源管理器拖一个虚拟项（此电脑那种）时给的是 cidl=1 的单个 PIDL，
    老代码要求 cidl>=2 就把它整个丢掉了 —— 这里 cidl=1 也认。
    """
    import ctypes

    try:
        raw = b""
        for fmt in list(mime.formats()) + [SHELL_CIDA]:
            if "IDList" in str(fmt) or "IDLIST" in str(fmt).upper():
                raw = bytes(mime.data(fmt))
                if raw:
                    break
    except Exception:
        return []
    dnd_raw(raw)
    if len(raw) < 6:
        return []

    def _end(pos):
        # 一个 ITEMIDLIST 由若干「cb(2字节) + 数据」的条目拼成，结尾是 cb=0。
        # 不能按「扫到连续两个 0 字节」找尾 —— pidl 的数据里本来就常出现 00 00，
        # 扫早了会把整条腰斩（桌面上的文件因此被认成「桌面」文件夹）。
        end = pos
        for _ in range(512):
            if end + 2 > len(raw):
                return len(raw)
            cb = raw[end] | (raw[end + 1] << 8)
            if cb == 0:
                return end + 2
            if cb < 2 or end + cb > len(raw):
                return len(raw)
            end += cb
        return len(raw)

    def _pieces():
        """把 CIDA 拆成一条条完整 PIDL。

        结构是：cidl(4) + 偏移表(cidl+1 个) ；偏移表第 0 条是「父目录」，第 1..cidl 条
        是各项（相对父目录）。以前只读了 cidl 个偏移、而且 cidl==1 时只取了「父目录」，
        于是从桌面拖一个虚拟项（回收站）过来，解出来的就是桌面本身——格子里显示「Desktop」。
        """
        out = []
        cidl = int.from_bytes(raw[0:4], "little")
        if cidl == 0:  # 隐式单 PIDL：cidl 之后紧跟着就是
            out.append(raw[4:])
            return out
        if cidl > 64:
            return out
        offs = []
        for i in range(cidl + 1):
            start = 4 + i * 4
            if start + 4 > len(raw):
                return out
            off = int.from_bytes(raw[start:start + 4], "little")
            if off >= len(raw):
                return out
            offs.append(off)
        parent = raw[offs[0]:_end(offs[0])]
        if parent.endswith(b"\x00\x00"):
            parent = parent[:-2]          # 父 pidl 的终止符摘掉，好跟子 pidl 接起来
        for i in range(1, cidl + 1):
            child = raw[offs[i]:_end(offs[i])]
            if parent and len(child) >= 2:
                out.append(parent + child)
            out.append(child)              # 有的给的是绝对 pidl，父拼上去反而不对
        return out

    def _resolve(piece):
        if not piece or len(piece) < 4:
            return ""
        buf = ctypes.create_string_buffer(piece, len(piece))
        pidl = ctypes.cast(buf, ctypes.c_void_p)
        text = shell_name(pidl, SIGDN_FILESYSPATH)
        if not text:
            text = shell_name(pidl, SIGDN_DESKTOPABSOLUTEPARSING)
        return str(text or "").strip()

    out: list[str] = []
    for piece in _pieces():
        text = _resolve(piece)
        if text and text not in out:
            out.append(text)
    if not out:
        # 结构不认识就按 2 字节对齐挨个试，能解出名字的就算
        for off in range(4, len(raw) - 4, 2):
            text = _resolve(raw[off:])
            if text and text not in out:
                out.append(text)
                break
    return out


def drop_paths(mime) -> list[str]:
    """拖进来的东西 → 一串路径（虚拟项优先，其次 urls，最后兜底 CIDA）。

    虚拟项（此电脑那种）必须排在 urls 前面：资源管理器拖桌面上的外壳项时，
    urls 那个格式里给的往往是它所在的父目录（桌面），先看 urls 就会把
    「Arke 回收站」认成「桌面」。
    """
    out: list[str] = []
    shells: list[str] = []
    try:
        shells = shell_paths(mime)
    except Exception:
        shells = []
    # 外壳项清单解出来的最准：虚拟项（回收站/此电脑）只有这一条路能拿到，
    # 普通文件也顺带一起解出来了，就别再去 urls 里拿「父目录」凑数。
    for path in shells:
        if path and path not in out and (is_shell_path(path) or os.path.exists(path)):
            out.append(path)
    if out:
        return out
    try:
        if mime.hasUrls():
            for url in mime.urls():
                try:
                    if not url.isLocalFile():
                        continue
                    path = url.toLocalFile()
                except Exception:
                    continue
                if path and os.path.exists(path) and path not in out:
                    out.append(path)
    except Exception:
        pass
    return out


# ---------------------------------------------------------------- .lnk 解析
#
# 以前这里为了读「快捷方式指向谁」去起一个 PowerShell（WScript.Shell）：冷启动一次
# 1.5 秒左右，面板里三个快捷方式就是四五秒——用户点一下任务栏小方块，「卡半天」才弹。
# 现在改成进程内直接问系统的 IShellLinkW（ctypes，不引第三方库），整个目录几十毫秒；
# 真读不出来才退回老的 PowerShell 批量读，而且每个目录每会话只试一次。

_LNK_MEMO: dict = {}


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


_CLSID_SHELLLINK = _GUID(0x00021401, 0, 0, (0xC0, 0, 0, 0, 0, 0, 0, 0x46))
_IID_SHELLLINKW = _GUID(0x000214F9, 0, 0, (0xC0, 0, 0, 0, 0, 0, 0, 0x46))
_IID_PERSISTFILE = _GUID(0x0000010B, 0, 0, (0xC0, 0, 0, 0, 0, 0, 0, 0x46))
_OLE_STATE = [None]


def _com_ready() -> bool:
    if _OLE_STATE[0] is None:
        try:
            ctypes.oledll.ole32.CoInitializeEx(None, 0)
            _OLE_STATE[0] = True
        except OSError as exc:
            # RPC_E_CHANGED_MODE：线程已经用别的模型初始化过了（Qt 拖放会初始化），照样能用
            _OLE_STATE[0] = getattr(exc, "winerror", 0) in (-2147417850, -2147417851)
    return bool(_OLE_STATE[0])


def recycle(path: str) -> bool:
    """把文件 / 文件夹丢进回收站（还能恢复），不是直接抹掉。

    面板里「从面板移出」的东西，当初是自动建在 shortcuts 里的快捷方式，
    撤下来之后原样留着只会越攒越多，所以走这条。
    """
    if os.name != "nt":
        return False
    path = str(path or "")
    if not path or not os.path.exists(path):
        return False

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("wFunc", ctypes.c_uint),
            ("pFrom", ctypes.c_void_p),
            ("pTo", ctypes.c_void_p),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", ctypes.c_int),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", ctypes.c_void_p),
        ]

    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400
    buf = ctypes.create_unicode_buffer(os.path.abspath(path) + "\0", 4096)
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(buf, ctypes.c_void_p)
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]
        shell32.SHFileOperationW.restype = ctypes.c_int
        rc = shell32.SHFileOperationW(ctypes.byref(op))
    except Exception:  # noqa: BLE001
        return False
    if rc != 0 or op.fAnyOperationsAborted:
        return False
    return not os.path.exists(path)


def _lnk_target_fast(path: str) -> str:
    """进程内读一个 .lnk 的目标路径，失败返回空串。"""
    if os.name != "nt" or not _com_ready():
        return ""
    ole32 = ctypes.oledll.ole32
    iface = ctypes.c_void_p()
    persist = ctypes.c_void_p()
    try:
        ole32.CoCreateInstance(ctypes.byref(_CLSID_SHELLLINK), None, 1,
                               ctypes.byref(_IID_SHELLLINKW), ctypes.byref(iface))
        if not iface:
            return ""
        vt = ctypes.cast(iface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        query = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_GUID),
                                   ctypes.POINTER(ctypes.c_void_p))(vt[0])
        if query(iface, ctypes.byref(_IID_PERSISTFILE), ctypes.byref(persist)) != 0 or not persist:
            return ""
        pvt = ctypes.cast(persist, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        load = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p,
                                  ctypes.c_ulong)(pvt[5])
        if load(persist, str(path), 0) != 0:
            return ""
        buf = ctypes.create_unicode_buffer(1024)
        get_path = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p,
                                      ctypes.c_int, ctypes.c_ulong)(vt[3])
        if get_path(iface, buf, 1024, 0) != 0:
            return ""
        return buf.value.strip()
    except Exception:
        return ""
    finally:
        try:
            if persist:
                pvt = ctypes.cast(persist, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(pvt[2])(persist)
        except Exception:
            pass
        try:
            if iface:
                vt = ctypes.cast(iface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])(iface)
        except Exception:
            pass


def lnk_icon_location(path: str) -> tuple:
    """读 .lnk 自己写死的图标：返回 (文件, 序号)，没写就是 ("", 0)。

    网页应用（Chrome / Edge 的「创建快捷方式」那种，目标是 `chrome_proxy.exe --app-id=…`）
    的图标就写在这里，指向目标 exe 只会拿到浏览器的图标，所以必须先看这一条。
    注意：`CreateShortcut` 建出来的 .lnk 常把 IconLocation 指回目标自己，等于没设，
    调用方要自己判掉（文件不存在 / 就是目标自己）。
    """
    if os.name != "nt" or not _com_ready():
        return ("", 0)
    ole32 = ctypes.oledll.ole32
    iface = ctypes.c_void_p()
    persist = ctypes.c_void_p()
    try:
        ole32.CoCreateInstance(ctypes.byref(_CLSID_SHELLLINK), None, 1,
                               ctypes.byref(_IID_SHELLLINKW), ctypes.byref(iface))
        if not iface:
            return ("", 0)
        vt = ctypes.cast(iface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        query = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_GUID),
                                   ctypes.POINTER(ctypes.c_void_p))(vt[0])
        if query(iface, ctypes.byref(_IID_PERSISTFILE), ctypes.byref(persist)) != 0 or not persist:
            return ("", 0)
        pvt = ctypes.cast(persist, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        load = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p,
                                  ctypes.c_ulong)(pvt[5])
        if load(persist, str(path), 0) != 0:
            return ("", 0)
        buf = ctypes.create_unicode_buffer(1024)
        index = ctypes.c_int(0)
        # IShellLinkW 虚表第 16 位是 GetIconLocation（探针实测出来的位次）
        get_icon = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p,
                                      ctypes.c_int, ctypes.POINTER(ctypes.c_int))(vt[16])
        if get_icon(iface, buf, 1024, ctypes.byref(index)) != 0:
            return ("", 0)
        file = os.path.expandvars(buf.value.strip().strip('"'))
        return (file, int(index.value))
    except Exception:
        return ("", 0)
    finally:
        try:
            if persist:
                pvt = ctypes.cast(persist, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(pvt[2])(persist)
        except Exception:
            pass
        try:
            if iface:
                vt = ctypes.cast(iface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])(iface)
        except Exception:
            pass


def _lnk_targets_ps(paths: list) -> list:
    """退路：老办法，起一个 PowerShell 把这几条一次读完（只在壳接口读不出来时用）。"""
    out: list = []
    if not paths:
        return out
    quote = lambda s: str(s).replace("'", "''")  # noqa: E731
    lines = ["$s=New-Object -ComObject WScript.Shell\n"]
    lines.append("[Console]::OutputEncoding=[Text.Encoding]::UTF8\n")
    for path in paths:
        lines.append(
            "try{$t=$s.CreateShortcut('%s').TargetPath}catch{$t=''}\n"
            "Write-Output ('%s' + [char]9 + $t)\n" % (quote(path), quote(path))
        )
    tmp = os.path.join(tempfile.gettempdir(), "jieyili_lnkread_%d.ps1" % os.getpid())
    text = ""
    try:
        with open(tmp, "w", encoding="utf-8-sig") as fh:
            fh.write("".join(lines))
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tmp],
            capture_output=True,
            timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw = proc.stdout or b""
        for enc in ("utf-8", "mbcs"):
            try:
                text = raw.decode(enc)
                break
            except Exception:
                continue
    except Exception:
        text = ""
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    for line in text.splitlines():
        if "\t" not in line:
            continue
        path, _, target = line.partition("\t")
        path, target = path.strip(), target.strip()
        if not path:
            continue
        out.append((path, target))
        if _debug_on() and not target:
            print("dnd: %s 读不出目标" % path, flush=True)
    return out


def lnk_targets(folder: str) -> list[tuple[str, str]]:
    """读一遍目录里每个 .lnk 指向谁：[(路径, 目标)]，用来去重、补图标。

    同一目录按「文件名 + 修改时间」记一份结果，面板每次开合都来问也不重复读。
    """
    out: list[tuple[str, str]] = []
    if not folder or os.name != "nt" or not os.path.isdir(folder):
        return out
    try:
        names = sorted(f for f in os.listdir(folder) if f.lower().endswith(".lnk"))
    except Exception:
        return out
    if not names:
        return out
    sig = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            sig.append("%s:%s" % (name, int(os.path.getmtime(path))))
        except OSError:
            sig.append("%s:0" % name)
    sig_text = "|".join(sig)
    memo = _LNK_MEMO.get(folder)
    if memo is not None and memo[0] == sig_text:
        return list(memo[1])

    done: dict[str, str] = {}
    missing: list[str] = []
    for name in names:
        path = os.path.join(folder, name)
        target = _lnk_target_fast(path)
        if target:
            done[path] = target
        else:
            missing.append(path)
    for path, target in _lnk_targets_ps(missing):
        done[path] = target
    for name in names:
        path = os.path.join(folder, name)
        out.append((path, done.get(path, "")))
    _LNK_MEMO[folder] = (sig_text, list(out))
    return out


def same_file(one: str, two: str) -> bool:
    try:
        if os.path.getsize(one) != os.path.getsize(two):
            return False
        with open(one, "rb") as fh1, open(two, "rb") as fh2:
            return fh1.read() == fh2.read()
    except Exception:
        return False


def link_same(folder: str, src: str, ext: str):
    """目录里已经有一模一样的快捷方式就直接用，别再复制出个「(2)」。"""
    stem = os.path.splitext(os.path.basename(src))[0].lower()
    try:
        names = sorted(os.listdir(folder))
    except Exception:
        return None
    for name in names:
        low = name.lower()
        if not low.endswith(ext) or not low.startswith(stem):
            continue
        cand = os.path.join(folder, name)
        if os.path.normcase(cand) == os.path.normcase(src):
            return cand
        if same_file(cand, src):
            return cand
    return None


def free_name(folder: str, stem: str, ext: str = ".lnk") -> str:
    path = os.path.join(folder, "%s%s" % (stem, ext))
    n = 2
    while os.path.exists(path):
        path = os.path.join(folder, "%s (%d)%s" % (stem, n, ext))
        n += 1
    return path


# ---------------------------------------------------------------- 搬进来的东西记着来路
# 拖入时选了「移动」，原件就被搬进程序目录（shortcuts / board）。删掉这块板、
# 或者把某个图标「移出」时，要能把它搬回原来那个地方，不然桌面上就少了个东西。
# 来路存在配置目录的 moved.json（{搬进来后的路径: 原来路径}），跟配置一起走。
def _moved_map_path() -> str:
    from desk_config import data_dir

    return os.path.join(data_dir(), "moved.json")


def load_moved() -> dict:
    path = _moved_map_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if k and v}


def _save_moved(data: dict):
    path = _moved_map_path()
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    except Exception as exc:  # noqa: BLE001
        print("记不了来路 %r" % (exc,), flush=True)


def note_moved(dest: str, origin: str):
    """记一笔：dest 是从 origin 搬过来的。"""
    dest, origin = str(dest or ""), str(origin or "")
    if not dest or not origin or os.path.normcase(dest) == os.path.normcase(origin):
        return
    data = load_moved()
    data[dest] = origin
    _save_moved(data)


def restore_moved(path: str):
    """把当初「移动」搬进来的东西搬回原位置。返回搬回去的路径；不是搬进来的返回 None。"""
    path = str(path or "")
    if not path:
        return None
    data = load_moved()
    origin = data.get(path)
    if not origin:
        return None
    if not os.path.exists(path):
        data.pop(path, None)             # 原件早没了，来路记录作废
        _save_moved(data)
        return None
    target = origin
    if os.path.exists(target):
        # 原来那位置又有个同名东西了：往同一个文件夹里换个名，别顶掉
        folder = os.path.dirname(target) or "."
        stem, ext = os.path.splitext(os.path.basename(target))
        target = free_name(folder, stem, ext)
    try:
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        shutil.move(path, target)
    except Exception as exc:  # noqa: BLE001
        print("搬回原位失败 %r" % (exc,), flush=True)
        return None
    data.pop(path, None)
    _save_moved(data)
    return target


def restore_many(paths) -> list[str]:
    """一批一起搬回去，返回真搬回去的那些。"""
    out = []
    for path in paths or []:
        back = restore_moved(path)
        if back:
            out.append(back)
    return out


def make_shortcuts(targets, home: str = "") -> list:
    """一次 PowerShell 建一批 .lnk，返回每个目标对应的快捷方式路径（建不出来的给 None）。

    指向同一个东西的老快捷方式直接复用；同名但指向别处的老文件顶掉，别越堆越多 (2)(3)。
    """
    targets = [str(t or "") for t in (targets or [])]
    out: list = [None] * len(targets)
    if os.name != "nt" or not targets:
        return out
    folder = str(home or "").strip() or shortcut_dir()
    if not folder:
        return out
    try:
        os.makedirs(folder, exist_ok=True)
    except Exception:
        pass
    have: dict = {}
    try:
        for old, tgt in lnk_targets(folder):
            if tgt:
                have.setdefault(os.path.normcase(os.path.normpath(tgt)), old)
    except Exception:
        pass
    quote = lambda s: str(s).replace("'", "''")  # noqa: E731
    lines = ["$ErrorActionPreference='Stop'", "$w=New-Object -ComObject WScript.Shell"]
    made = 0
    for index, target in enumerate(targets):
        if not target:
            continue
        want = os.path.normcase(os.path.normpath(target))
        if want in have:
            out[index] = have[want]
            continue
        stem = os.path.splitext(os.path.basename(target.rstrip("\\/")))[0] or "快捷方式"
        lnk = os.path.join(folder, "%s.lnk" % stem)
        if os.path.exists(lnk):
            try:
                os.remove(lnk)
            except Exception:
                lnk = free_name(folder, stem)
        workdir = target if os.path.isdir(target) else os.path.dirname(target)
        lines.append(
            "$s=$w.CreateShortcut('%s'); $s.TargetPath='%s'; "
            "$s.WorkingDirectory='%s'; $s.IconLocation='%s,0'; $s.Save()"
            % (quote(lnk), quote(target), quote(workdir), quote(target))
        )
        have[want] = lnk
        out[index] = lnk
        made += 1
    if not made:
        return out
    tmp = os.path.join(tempfile.gettempdir(), "jieyili_lnks_%d.ps1" % os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8-sig") as fh:
            fh.write("\n".join(lines) + "\n")
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tmp],
            capture_output=True,
            timeout=40,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:  # noqa: BLE001
        print("建快捷方式失败 %r" % (exc,), flush=True)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return [path if path and os.path.exists(path) else None for path in out]


def make_shortcut(target: str, home: str = ""):
    """给程序或文件夹建一个 .lnk（WScript.Shell，不引第三方库）。

    home: 快捷方式放哪个目录。不传就用主面板那个 shortcuts；副本面板传自己的
    shortcuts\\副本N，各面板的快捷方式就不搅在一起了。
    """
    if os.name != "nt":
        return None
    got = make_shortcuts([target], home)
    return got[0] if got else None


# ---------------------------------------------------------------- 拖入处理

def stage_drop(
    paths: list[str], ask=None, parent=None, anchor=None, confirm=True, home: str = ""
) -> list[str]:
    """快捷方式和桌面虚拟项都问一句复制还是移动；程序/文件夹自动建快捷方式。

    ask: "copy" / "move" / "skip"，传了就不弹菜单（自检用）。
    anchor: 松手那一点的屏幕坐标，用来把「确定移动吗」摆到面板旁边（认屏用）。
    confirm: 移动时要不要再问一句「确定移动吗」。资源管理器右键菜单里点「移动到
             捷易理」时用户已经明说了要移动，那边传 False，不再二次确认。
    home: 快捷方式落哪个目录（副本面板传自己的，空 = 主面板的 shortcuts）。
    """
    from PyQt6.QtCore import QTimer

    home = str(home or "").strip()
    shortcut_ext = (".lnk", ".url")
    app_ext = (".exe", ".bat", ".cmd", ".com", ".msi", ".appref-ms")
    virtuals = [p for p in paths if is_shell_path(p)]
    links = [
        p for p in paths if p not in virtuals and os.path.splitext(p)[1].lower() in shortcut_ext
    ]
    others = [p for p in paths if p not in links and p not in virtuals]
    staged: list[str] = []
    for path in others:
        is_app = os.path.isdir(path) or os.path.splitext(path)[1].lower() in app_ext
        # 程序 / 文件夹 → 给它建个快捷方式；普通文件（图片、文档…）直接放原文件
        staged.append((make_shortcut(path, home) or path) if is_app else path)
    if not links and not virtuals:
        return staged

    mode = ask if ask in ("copy", "move", "skip") else None
    if mode is None:
        mode = _ask_drop_mode(parent)
    if mode == "move" and confirm:
        # 移动是把桌面那份真的搬走，独立版多问一次
        if not ask_move_confirm(parent, anchor):
            mode = "copy"
    if virtuals and mode in ("copy", "move"):
        # 桌面虚拟项：复制就保证桌面那个还在，移动才把它从桌面收起来
        for path in virtuals:
            if path not in staged:
                staged.append(path)
            clsid = shell_clsid(path)
            if clsid:
                from desk_icons import set_desk_icon

                QTimer.singleShot(
                    700,
                    lambda c=clsid, want=(mode == "copy"): set_desk_icon(c, want),
                )
    folder = home or shortcut_dir()
    if mode in ("copy", "move") and folder:
        for path in links:
            ext = os.path.splitext(path)[1].lower()
            stem = os.path.splitext(os.path.basename(path))[0]
            if mode == "copy":
                # 同一个快捷方式已经复制过了就复用，别叠「(2)」
                same = link_same(folder, path, ext)
                if same:
                    staged.append(same)
                    continue
            dest = free_name(folder, stem, ext)
            try:
                if mode == "move":
                    shutil.move(path, dest)
                    note_moved(dest, path)      # 记着来路：以后能搬回原位置
                else:
                    shutil.copy2(path, dest)
                staged.append(dest)
            except Exception as exc:  # noqa: BLE001
                print("搬快捷方式失败 %r" % (exc,), flush=True)
                staged.append(path)
    return staged


def build_move_confirm(parent=None, anchor=None):
    """「确定移动吗」那个确认框——独立窗口、置顶、摆在面板旁边。

    以前是 QMessageBox.question(parent, …)，parent 是面板窗口：面板本身
    Tool + WindowStaysOnTopHint + WindowDoesNotAcceptFocus，弹出来的框会被
    面板盖在下面，点也点不动（截图里就是这情况）。这里改成不带父窗口的
    顶层窗口，自己置顶 + activateWindow，位置摆在面板旁边。
    anchor：这次操作发生的那一点（屏幕坐标，一般是松手的位置）——
    它一定在某块看得见的屏上，用它来认屏，比认鼠标、认面板都靠谱。
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QMessageBox

    box = QMessageBox()
    box.setWindowTitle("移动")
    box.setIcon(QMessageBox.Icon.Question)
    box.setText(
        "「移动」会把桌面上的快捷方式搬进程序的 shortcuts 目录，\n"
        "桌面上那份就没有了。确定移动吗？\n\n"
        "（只想加一份就选「否」，改走复制：桌面那份留着）"
    )
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    box.setDefaultButton(QMessageBox.StandardButton.No)
    # 注意顺序：setWindowModality 之后再设 flags。反过来 Qt 会把
    # WindowStaysOnTopHint 抹掉（ApplicationModal 会重算窗口标志），
    # 结果就是框又钻到面板底下去了。
    box.setWindowModality(Qt.WindowModality.ApplicationModal)
    box.setWindowFlags(
        Qt.WindowType.Dialog
        | Qt.WindowType.WindowTitleHint
        | Qt.WindowType.WindowCloseButtonHint
        | Qt.WindowType.WindowStaysOnTopHint
    )
    _center_over_panel(box, parent, anchor)
    return box


def _center_over_panel(box, parent=None, anchor=None) -> None:
    """把框摆在面板旁边（下方优先，放不下摆上方，再不行居中），且一定落在看得见那块屏里。

    以前是「对准面板正中，再夹进 parent.screen() 的可用区」：面板 / 鼠标万一被记在
    一块没开的显示器上（这台机器第三块屏在 974,-1080，常年关着），框就弹到黑屏里去了，
    用户看不见，只觉得「点了没反应」。现在三件事一起兜：
    ① 认屏优先用 anchor（这次拖放的松手点），其次面板自己那块屏，再其次鼠标，最后主屏；
    ② 面板位置只当「想摆在哪儿」的参考，不在同一块屏就不认它；
    ③ 位置算好后 show 时再摆一次（_reapply_pos），防系统把新窗口挪回默认处。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QCursor, QGuiApplication

    cursor = QCursor.pos()
    screen = QGuiApplication.screenAt(anchor) if anchor is not None else None
    frame = None
    try:
        if parent is not None and hasattr(parent, "frameGeometry") and parent.isVisible():
            frame = parent.frameGeometry()
            if screen is None:
                screen = parent.screen()
    except Exception:
        frame = None
    if screen is None:
        screen = QGuiApplication.screenAt(cursor)
    if screen is None:
        screen = QGuiApplication.primaryScreen()
    if screen is None:
        return
    area = screen.availableGeometry()
    if frame is not None and not area.intersects(frame):
        # 面板压根不在这一块屏上（比如被记在一块没开的显示器里）就别拿它当参照
        frame = None
    size = box.sizeHint()
    w = min(size.width(), max(120, area.width() - 16))
    h = min(size.height(), max(80, area.height() - 16))
    if frame is not None and frame.isValid() and not frame.isEmpty():
        x = frame.center().x() - w // 2
        below = frame.bottom() + 10
        above = frame.top() - h - 10
        if below + h <= area.bottom() - 8:
            y = below
        elif above >= area.top() + 8:
            y = above
        else:
            y = area.center().y() - h // 2
    else:
        # 没有面板可参照：就摆在松手点 / 鼠标的右下一点，别盖住刚点的东西
        ref = anchor if anchor is not None else cursor
        x = ref.x() - w // 2
        y = ref.y() + 18
    x = max(area.left() + 8, min(x, area.right() - w - 8))
    y = max(area.top() + 8, min(y, area.bottom() - h - 8))
    box._jyl_pos = QPoint(x, y)        # show 之后再摆一次，防系统把框挪回默认处
    box.move(box._jyl_pos)


def ask_move_confirm(parent=None, anchor=None) -> bool:
    """问一句「确定移动吗」，回 True 才真的搬走。"""
    box = build_move_confirm(parent, anchor)
    try:
        box.show()
        _reapply_pos(box)
        box.raise_()
        box.activateWindow()
        return box.exec() == box.StandardButton.Yes
    finally:
        box.deleteLater()


def _reapply_pos(box) -> None:
    """show 之后再摆一次：系统偶尔会把新窗口挪回它自己的默认位置。"""
    pos = getattr(box, "_jyl_pos", None)
    if pos is not None:
        box.move(pos)


def _ask_drop_mode(parent=None) -> str:
    """拖动时问一句：复制还是移动（移动就把桌面这份收掉）。"""
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QCursor
    from PyQt6.QtWidgets import QMenu

    mode = str(os.environ.get("JIEYILI_DROP_ASK") or "").strip().lower()
    if mode in ("copy", "move", "skip"):
        return mode
    # 同样不挂在面板窗口下面，自己置顶，免得被面板盖住
    menu = QMenu()
    menu.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    copy_act = menu.addAction("复制")
    move_act = menu.addAction("移动")
    menu.setToolTipsVisible(False)
    chosen = menu.exec(QCursor.pos())
    menu.deleteLater()
    if chosen is None:
        return "skip"
    return "move" if chosen is move_act else "copy"
