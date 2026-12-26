"""捷易理 取图标（Windows 侧）。

三种来源，按优先级：
1. 普通文件/文件夹/快捷方式 → QFileIconProvider
2. 桌面虚拟项「::{CLSID}」 → SHParseDisplayName + SHGetFileInfoW(SHGFI_PIDL)
3. 隐藏快捷方式小箭头 → SHGetFileInfoW(SHGFI_SYSICONINDEX) + SHIL_JUMBO(256px)

注意（第 7 节实测坑）：
- wintypes.HICON 本身就是 c_void_p，别再套一层 HICON(hicon)。
- 同一个 SHGetFileInfoW 既按路径调、又按 PIDL 调时，argtypes 必须先改签名再调用，
  restype 也要显式设，否则 64 位返回值会被 int 截断。
- 用完 Release() 图标表、DestroyIcon() 释放 HICON。
- 不要用改注册表 Shell Icons\\29 那套隐藏箭头（会把桌面快捷方式画成黑块）。
"""

from __future__ import annotations

import os

from PyQt6.QtCore import QFileInfo
from PyQt6.QtGui import QIcon, QImage, QPixmap
from PyQt6.QtWidgets import QFileIconProvider

SIGDN_NORMALDISPLAY = 0
SIGDN_DESKTOPABSOLUTEPARSING = 0x80028000
SIGDN_FILESYSPATH = 0x80058000

SHELL_DESK_ICONS = {
    "{20D04FE0-3AEA-1069-A2D8-08002B30309D}": "此电脑",
    "{645FF040-5081-101B-9F08-00AA002F954E}": "回收站",
    "{F02C1A0D-BE21-4350-88B0-7367FC96EF3C}": "网络",
    "{26EE0668-A00A-44D7-9371-BEB064C98683}": "控制面板",
    "{5399E694-6CE5-4D6C-8FCE-1D8870FDCBA0}": "控制面板(经典)",
    "{59031A47-3F72-44A7-89C5-5595FE6B30EE}": "用户文件夹",
}

_provider = QFileIconProvider()


def is_shell_path(path) -> bool:
    text = str(path or "").strip()
    return text.startswith("::") or text.lower().startswith("shell:")


def shell_clsid(path) -> str:
    text = str(path or "").strip()
    if "::{" in text:
        text = "{" + text.split("::{", 1)[1].split("}", 1)[0] + "}"
    elif text.startswith("::"):
        text = text[2:]
    text = text.upper()
    return text if text.startswith("{") else ""


# ---------------------------------------------------------------- PIDL

def shell_parse(name):
    """「::{CLSID}」/ 普通路径 → PIDL（CoTaskMemAlloc 的内存，用完要 shell_free）。"""
    import ctypes

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.SHParseDisplayName.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    shell32.SHParseDisplayName.restype = ctypes.c_long
    pidl = ctypes.c_void_p()
    eaten = ctypes.c_ulong(0)
    rc = shell32.SHParseDisplayName(str(name), None, ctypes.byref(pidl), 0, ctypes.byref(eaten))
    if rc != 0:
        # 有的线程还没初始化 COM，SHParseDisplayName 会直接失败
        try:
            ctypes.WinDLL("ole32").CoInitializeEx(None, 0x2)
        except Exception:
            pass
        rc = shell32.SHParseDisplayName(
            str(name), None, ctypes.byref(pidl), 0, ctypes.byref(eaten)
        )
    if rc != 0 or not pidl:
        if os.environ.get("JIEYILI_DND_DEBUG"):
            print("dnd: SHParseDisplayName(%s) rc=0x%08x" % (name, rc & 0xFFFFFFFF), flush=True)
        return None
    return pidl


def shell_free(pidl) -> None:
    import ctypes

    try:
        ctypes.WinDLL("ole32").CoTaskMemFree(pidl)
    except Exception:
        pass


def shell_name(pidl, sigdn) -> str:
    import ctypes

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.SHGetNameFromIDList.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    shell32.SHGetNameFromIDList.restype = ctypes.c_long
    ptr = ctypes.c_void_p()
    rc = shell32.SHGetNameFromIDList(pidl, int(sigdn), ctypes.byref(ptr))
    if rc != 0 or not ptr:
        return ""
    try:
        return str(ctypes.wstring_at(ptr.value) or "")
    finally:
        shell_free(ptr)


# ---------------------------------------------------------------- HICON → QPixmap

def _hicon_to_pixmap(hicon, size: int):
    """把 HICON 画进 32bpp DIB，再转成 QPixmap（带透明）。"""
    import ctypes
    from ctypes import wintypes

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", ctypes.c_long),
            ("biHeight", ctypes.c_long),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", ctypes.c_long),
            ("biYPelsPerMeter", ctypes.c_long),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    size = int(size)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32.DrawIconEx.argtypes = [
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HICON,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
        wintypes.HBRUSH,
        wintypes.UINT,
    ]
    hdc = gdi32.CreateCompatibleDC(None)
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = size
    bmi.bmiHeader.biHeight = -size
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0
    bits = ctypes.c_void_p()
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.POINTER(BITMAPINFO),
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    hbmp = gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    if not hbmp:
        gdi32.DeleteDC(hdc)
        return None
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    old = gdi32.SelectObject(hdc, hbmp)
    try:
        ctypes.memset(bits.value, 0, size * size * 4)
    except Exception:
        pass
    # 3 = DI_NORMAL，图标自带的白底不会被画上来
    user32.DrawIconEx(hdc, 0, 0, hicon, size, size, 0, None, 3)
    gdi32.SelectObject(hdc, old)
    gdi32.DeleteDC(hdc)
    data = ctypes.string_at(bits.value, size * size * 4)
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject(hbmp)
    img = QImage(
        data,
        size,
        size,
        size * 4,
        QImage.Format.Format_ARGB32_Premultiplied,
    ).copy()
    return QPixmap.fromImage(img)


def _destroy_icon(hicon) -> None:
    import ctypes
    from ctypes import wintypes

    if not hicon:
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.DestroyIcon.argtypes = [ctypes.c_void_p]
        user32.DestroyIcon.restype = wintypes.BOOL
        user32.DestroyIcon(hicon)
    except Exception:
        pass


# ---------------------------------------------------------------- 三种取图标

def shell_icon(name, size: int = 64):
    """按 shell 路径取真图标（此电脑那种只能走系统图标表）。"""
    import ctypes
    from ctypes import wintypes

    class SHFILEINFO(ctypes.Structure):
        _fields_ = [
            ("hIcon", wintypes.HICON),
            ("iIcon", ctypes.c_int),
            ("dwAttributes", wintypes.DWORD),
            ("szDisplayName", wintypes.WCHAR * 260),
            ("szTypeName", wintypes.WCHAR * 80),
        ]

    pidl = shell_parse(name)
    if not pidl:
        return None
    hicon = None
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.SHGetFileInfoW.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(SHFILEINFO),
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        shell32.SHGetFileInfoW.restype = ctypes.c_size_t
        info = SHFILEINFO()
        # SHGFI_ICON | SHGFI_PIDL | SHGFI_LARGEICON
        got = shell32.SHGetFileInfoW(
            ctypes.cast(pidl, ctypes.c_void_p),
            0,
            ctypes.byref(info),
            ctypes.sizeof(info),
            0x100 | 0x8,
        )
        if not got or not info.hIcon:
            return None
        hicon = info.hIcon
        return _hicon_to_pixmap(hicon, size)
    except Exception:
        return None
    finally:
        _destroy_icon(hicon)
        shell_free(pidl)


def jumbo_icon(path, size: int = 256):
    """按文件路径取系统图标，但不要 LINKOVERLAY —— 快捷方式不会被盖小箭头。

    走 SHGetFileInfo 拿图标索引，再用 SHIL_JUMBO 取 256px 大图（比 32px 清楚）。
    """
    import ctypes
    from ctypes import wintypes

    # SHGetFileInfoW 不吃正斜杠（Qt 给的桌面路径常常是正斜杠），先规整
    path = os.path.normpath(str(path))

    class SHFILEINFO(ctypes.Structure):
        _fields_ = [
            ("hIcon", wintypes.HICON),
            ("iIcon", ctypes.c_int),
            ("dwAttributes", wintypes.DWORD),
            ("szDisplayName", wintypes.WCHAR * 260),
            ("szTypeName", wintypes.WCHAR * 80),
        ]

    class GUID(ctypes.Structure):
        _fields_ = [
            ("data1", wintypes.DWORD),
            ("data2", wintypes.WORD),
            ("data3", wintypes.WORD),
            ("data4", ctypes.c_ubyte * 8),
        ]

    hicon = ctypes.c_void_p()
    piml = ctypes.c_void_p()
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        # 先按「路径」签名问图标索引
        shell32.SHGetFileInfoW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(SHFILEINFO),
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        shell32.SHGetFileInfoW.restype = ctypes.c_size_t
        info = SHFILEINFO()
        # SHGFI_SYSICONINDEX = 0x4000
        got = shell32.SHGetFileInfoW(
            str(path), 0, ctypes.byref(info), ctypes.sizeof(info), 0x000004000
        )
        index = int(info.iIcon) if got else 0

        # IImageList {46EB5926-582E-4017-9FDF-E8998DAA0950}，SHIL_JUMBO = 4
        iid = GUID(
            0x46EB5926,
            0x582E,
            0x4017,
            (ctypes.c_ubyte * 8)(0x9F, 0xDF, 0xE8, 0x99, 0x8D, 0xAA, 0x09, 0x50),
        )
        shell32.SHGetImageList.argtypes = [
            ctypes.c_int,
            ctypes.POINTER(GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        shell32.SHGetImageList.restype = ctypes.c_long
        if shell32.SHGetImageList(4, ctypes.byref(iid), ctypes.byref(piml)) == 0 and piml:
            table = ctypes.cast(piml, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])
            get_icon = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_uint,
                ctypes.POINTER(ctypes.c_void_p),
            )(table[10])
            get_icon(piml, index, 1, ctypes.byref(hicon))  # ILD_TRANSPARENT
            release(piml)
            piml = ctypes.c_void_p()

        if not hicon:
            # 系统图标表这条路不通就退回 32px 的单图标，仍然不带箭头
            shell32.SHGetFileInfoW.argtypes = [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                ctypes.POINTER(SHFILEINFO),
                ctypes.c_uint,
                ctypes.c_uint,
            ]
            shell32.SHGetFileInfoW.restype = ctypes.c_size_t
            fallback = SHFILEINFO()
            ok = shell32.SHGetFileInfoW(
                str(path), 0, ctypes.byref(fallback), ctypes.sizeof(fallback), 0x100
            )
            if not ok or not fallback.hIcon:
                return None
            # fallback.hIcon 已经是 c_void_p，不要再包一层 HICON()
            hicon = ctypes.c_void_p(int(fallback.hIcon))
            pix = _hicon_to_pixmap(hicon, size)
            _destroy_icon(hicon)
            hicon = ctypes.c_void_p()
            return pix

        return _hicon_to_pixmap(hicon, size)
    except Exception:
        return None
    finally:
        if piml:
            try:
                table = ctypes.cast(piml, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(piml)
            except Exception:
                pass
        _destroy_icon(hicon)


def shell_default_icon(path) -> str:
    """「::{CLSID}」这项自己登记的 DefaultIcon 文件（没有就返回空串）。

    为什么不用 SHGetFileInfoW：那条路取的是系统图标表里的缓存位图，
    壳项换了 DefaultIcon 之后系统图标表还可能给旧图（回收站清空后面板
    一直显示满桶就是这个原因）。直接照注册表读 .ico 文件，每次都是新读的。
    """
    clsid = shell_clsid(path)
    if not clsid:
        return ""
    import winreg

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(
                root, r"Software\Classes\CLSID\%s\DefaultIcon" % clsid
            ) as handle:
                raw = str(winreg.QueryValueEx(handle, "")[0] or "")
        except OSError:
            continue
        if not raw:
            continue
        fname = raw.strip()
        if fname.startswith('"'):
            end = fname.find('"', 1)
            if end > 0:
                fname = fname[1:end]
        elif "," in fname:
            # "C:\x\a.ico,0" 这种把索引摘掉
            fname = fname.rpartition(",")[0].strip()
        fname = os.path.expandvars(fname)
        if fname and fname.lower().endswith((".ico", ".png")) and os.path.isfile(fname):
            return fname
    return ""


def _url_fields(path) -> dict:
    """读 .url（`[InternetShortcut]` 那套 ini）里的字段，键一律小写。

    Steam / WeGame / 网页存出来的快捷方式都是这格式，图标写在
    `IconFile=` + `IconIndex=` 两行里，Qt 的 QFileIconProvider 不认，会画成白纸。
    """
    out = {}
    try:
        with open(path, "r", encoding="utf-8-sig", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith(("[", ";")) or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                out[key.strip().lower()] = value.strip()
    except Exception:  # noqa: BLE001
        return {}
    return out


def icon_from_file(ico, index: int = 0, size: int = 128):
    """从 .ico / 带图标的 exe / dll 里按索引取一张指定尺寸的位图。"""
    import ctypes
    from ctypes import wintypes

    if not ico or not os.path.isfile(str(ico)):
        return None
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.PrivateExtractIconsW.argtypes = [
            wintypes.LPCWSTR,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(wintypes.HICON),
            ctypes.POINTER(wintypes.UINT),
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.PrivateExtractIconsW.restype = wintypes.UINT
        hicon = wintypes.HICON()
        got = user32.PrivateExtractIconsW(
            str(ico), int(index), int(size), int(size), ctypes.byref(hicon), None, 1, 0
        )
        if not got or not hicon:
            return None
        try:
            return _hicon_to_pixmap(hicon, int(size))
        finally:
            _destroy_icon(hicon)
    except Exception:  # noqa: BLE001
        return None


def url_icon(path, size: int = 128):
    """.url 的图标：按它自己写的 IconFile / IconIndex 抠，抠不到退回系统图标。"""
    fields = _url_fields(path)
    ico = os.path.expandvars(str(fields.get("iconfile") or "").strip())
    if ico and not os.path.isfile(ico):
        # 有些游戏把图标写在安装目录里，程序卸了/盘挪了就剩个失效路径
        ico = ""
    try:
        index = int(str(fields.get("iconindex") or "0").strip() or 0)
    except Exception:  # noqa: BLE001
        index = 0
    pix = icon_from_file(ico, index, max(64, int(size)))
    if pix is not None and not pix.isNull():
        return pix
    # 没写图标 / 图标文件没了：问系统要这个 .url 的图标（一般是浏览器那张）
    return jumbo_icon(path, max(64, int(size)))


def _split_icon_resource(text):
    """`C:\\Windows\\system32\\imageres.dll,-112` → (文件, -112)。"""
    text = os.path.expandvars(str(text or "").strip().strip('"'))
    if not text:
        return "", 0
    head, sep, tail = text.rpartition(",")
    if not sep:
        return text, 0
    try:
        index = int(tail.strip())
    except Exception:  # noqa: BLE001
        return text, 0
    return head.strip().strip('"'), index


def desktop_ini_icon(folder, size: int = 256):
    """文件夹自己在 desktop.ini 里登记的图标（Explorer 就按这个画）。

    像「我的文档」这种被挪到 D:\\My\\Documents 的文件夹，靠
    `IconResource=%SystemRoot%\\system32\\imageres.dll,-112` 才有那张文档图标；
    图标号写成负数表示「按资源号取」，不是序号。Qt 的 provider 认不出这条，
    直接画成通用文件夹，所以这里自己读自己抠。
    """
    folder = str(folder or "")
    if not folder or not os.path.isdir(folder):
        return None
    ini = os.path.join(folder, "desktop.ini")
    if not os.path.isfile(ini):
        return None
    info = {}
    section = ""
    try:
        with open(ini, "rb") as handle:
            raw = handle.read()
    except OSError:
        return None
    # desktop.ini 多数是 UTF-16LE（系统自己写的那种），也有 ANSI/UTF-8 的
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16", errors="ignore")
    else:
        text = raw.decode("utf-8-sig", errors="ignore")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            continue
        if section != ".shellclassinfo" or "=" not in line:
            continue
        key, _, value = line.partition("=")
        info[key.strip().lower()] = value.strip()

    file_path = ""
    index = 0
    if info.get("iconresource"):
        file_path, index = _split_icon_resource(info["iconresource"])
    if not file_path and info.get("iconfile"):
        file_path, index = _split_icon_resource(
            "%s,%s" % (info["iconfile"], info.get("iconindex") or "0")
        )
    if not file_path or not os.path.isfile(file_path):
        return None
    return icon_from_file(file_path, index, max(64, int(size)))


def load_icon_file(file, size: int = 256):
    """用户自己挑的图标：图片直接读，exe / dll / icl 按图标号 0 抠。"""
    file = str(file or "")
    if not file or not os.path.isfile(file):
        return None
    if file.lower().endswith((".exe", ".dll", ".icl", ".ocx", ".cpl", ".scr")):
        pix = icon_from_file(file, 0, max(64, int(size)))
        return QIcon(pix) if pix is not None and not pix.isNull() else None
    icon = QIcon(file)
    if icon is not None and not icon.isNull():
        return icon
    pix = icon_from_file(file, 0, max(64, int(size)))
    return QIcon(pix) if pix is not None and not pix.isNull() else None


def icon_for(path, no_arrow: bool = False):
    """按路径取 QIcon：开了「隐藏小箭头」就走 JUMBO，否则用 Qt 那套。"""
    if is_shell_path(path):
        fresh = shell_default_icon(path)
        if fresh:
            icon = QIcon(fresh)
            if not icon.isNull():
                return icon
            pix = QPixmap(fresh)
            if not pix.isNull():
                return QIcon(pix)
        pix = shell_icon(path, 64)
        return QIcon(pix) if pix is not None and not pix.isNull() else None
    icon = None
    low = str(path).lower()
    is_link = low.endswith((".lnk", ".url"))
    if low.endswith(".url"):
        # .url 必须先按 IconFile 抠：QFileIconProvider 对 InternetShortcut 只会给白纸，
        # 而且它返回的不是 null，老代码会当场 return 掉，图标就永远补不回来
        try:
            pix = url_icon(path, 128)
            if pix is not None and not pix.isNull():
                return QIcon(pix)
        except Exception:  # noqa: BLE001
            pass
    if is_link:
        # 快捷方式（.lnk / .url）：先按它指向的东西取图标。
        # 为什么不走 jumbo：SHGetFileInfo 给 .lnk 的系统图标索引常常是"白纸 + 小箭头"
        # 那套（箭头还画不出来），缩成 44px 就是一张白页——用户看到的就是"图标丢了"。
        try:
            target = None
            if low.endswith(".lnk"):
                from desk_dnd import lnk_icon_location, lnk_targets

                # 先看快捷方式自己有没有写死图标：网页应用（Chrome / Edge 的「创建快捷方式」）
                # 的图标就在这儿，光看目标 exe 只能拿到浏览器那张。指回目标自己等于没设，跳过。
                ico, ico_index = lnk_icon_location(str(path))
                if ico and os.path.isfile(ico) and os.path.normcase(ico) != os.path.normcase(str(path)):
                    pix = icon_from_file(ico, ico_index, 256)
                    if pix is not None and not pix.isNull():
                        return QIcon(pix)

                folder = os.path.dirname(str(path))
                for old, tgt in lnk_targets(folder):
                    if os.path.normcase(old) == os.path.normcase(str(path)):
                        target = tgt
                        break
            probe = target if target and os.path.exists(target) else str(path)
            if target and os.path.isdir(target):
                # 快捷方式指向的是文件夹（我的文档、网盘目录、脚本目录…）：
                # 那张图标写在文件夹自己的 desktop.ini 里，Qt 的 provider 不认，会给通用文件夹
                pix = desktop_ini_icon(target, 256)
                if pix is not None and not pix.isNull():
                    return QIcon(pix)
            linked = _provider.icon(QFileInfo(probe))
            if linked is not None and not linked.isNull():
                return linked
        except Exception:
            pass
    try:
        if no_arrow and not is_link:
            pix = jumbo_icon(path, 256)
            if pix is not None and not pix.isNull():
                return QIcon(pix)
        icon = _provider.icon(QFileInfo(str(path)))
        if (icon is None or icon.isNull()) and is_link:
            # 快捷方式自己没图标，退回它指向的东西
            from desk_dnd import lnk_targets

            folder = os.path.dirname(str(path))
            for old, target in lnk_targets(folder):
                if os.path.normcase(old) == os.path.normcase(str(path)):
                    if target and os.path.exists(target):
                        icon = _provider.icon(QFileInfo(target))
                    break
        if (icon is None or icon.isNull()) and os.path.isdir(str(path)):
            icon = _provider.icon(QFileIconProvider.IconType.Folder)
    except Exception:
        icon = None
    return icon


# ---------------------------------------------------------------- 文件类型自带的动词

def _reg_default(root, key_path):
    import winreg

    try:
        with winreg.OpenKey(root, key_path) as handle:
            return str(winreg.QueryValueEx(handle, "")[0] or "")
    except OSError:
        return ""


def _reg_has_value(root, key_path, name):
    import winreg

    try:
        with winreg.OpenKey(root, key_path) as handle:
            winreg.QueryValueEx(handle, name)
        return True
    except OSError:
        return False


def file_verbs(path):
    """读出这个文件类型在注册表里额外登记的右键动词，返回 [(动词, 名称), ...]。"""
    import winreg

    try:
        ext = os.path.splitext(str(path))[1].lower()
        if not ext:
            return []
        prog = _reg_default(winreg.HKEY_CURRENT_USER, r"Software\Classes\%s" % ext)
        if not prog:
            prog = _reg_default(winreg.HKEY_LOCAL_MACHINE, r"Software\Classes\%s" % ext)
        if not prog:
            return []
        return _verbs_under(r"Software\Classes\%s\shell" % prog)
    except Exception:  # noqa: BLE001
        return []


def shell_display_name(path) -> str:
    """壳项的显示名：先看 CLSID 键的默认值（自定义项一般就写在那儿），再退回内置表。"""
    clsid = shell_clsid(path)
    if not clsid:
        return ""
    known = SHELL_DESK_ICONS.get(clsid, "")
    if known:
        return known
    import winreg

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        name = _reg_default(root, r"Software\Classes\CLSID\%s" % clsid)
        if name:
            return name
    return ""


def shell_verbs(path):
    """「::{CLSID}」这种壳项自己登记的动词（读 CLSID\\shell 下的子键）。"""
    clsid = shell_clsid(path)
    if not clsid:
        return []
    return _verbs_under(r"Software\Classes\CLSID\%s\shell" % clsid)


def shell_verb_default(path, fallback: str = "open") -> str:
    """壳项的默认动词（桌面虚拟项常用 0open 这种编号键当默认）。"""
    import winreg

    clsid = shell_clsid(path)
    if not clsid:
        return fallback
    key = r"Software\Classes\CLSID\%s\shell" % clsid
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        name = _reg_default(root, key)
        if name:
            return name
    return fallback


def _verbs_under(shell_key):
    """枚举某个 shell 键下的动词：跳过默认动词、open，以及标了隐藏的项。"""
    import winreg

    roots = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    default_verb = ""
    for root in roots:
        name = _reg_default(root, shell_key)
        if name:
            default_verb = name
            break

    verbs = []
    seen = set()
    for root in roots:
        try:
            with winreg.OpenKey(root, shell_key) as shell:
                total = winreg.QueryInfoKey(shell)[0]
                names = [winreg.EnumKey(shell, i) for i in range(total)]
        except OSError:
            continue
        for name in names:
            if name in seen or name == default_verb or name.lower() == "open":
                continue
            item_key = r"%s\%s" % (shell_key, name)
            label = _reg_default(root, item_key).replace("&", "").strip()
            if not label or label.startswith("@"):
                continue
            if _reg_has_value(root, item_key, "ProgrammaticAccessOnly"):
                continue
            if _reg_has_value(root, item_key, "LegacyDisable"):
                continue
            if not _reg_has_value(root, item_key + r"\command", ""):
                continue
            seen.add(name)
            verbs.append((name, label))
    return verbs


def run_verb(path, verb):
    """对某个文件 / 壳项执行它自己登记的动词（比如回收站的「清空回收站」）。"""
    try:
        import ctypes

        rc = ctypes.WinDLL("shell32").ShellExecuteW(
            None, str(verb), str(path), None, None, 1
        )
        return int(rc) > 32
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- 桌面虚拟图标显隐

def desk_icon_visible(clsid: str) -> bool:
    import winreg

    for sub in ("NewStartPanel", "ClassicStartMenu"):
        key = (
            r"Software\Microsoft\Windows\CurrentVersion\Explorer"
            r"\HideDesktopIcons\%s" % sub
        )
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                value, _ = winreg.QueryValueEx(handle, clsid)
            if int(value) != 0:
                return False
        except OSError:
            continue
    return True


def set_desk_icon(clsid: str, visible: bool) -> bool:
    """把桌面那个虚拟图标显示 / 隐藏掉（复制就该留着，移动才收起来）。"""
    import winreg

    clsid = str(clsid or "").upper()
    if clsid not in SHELL_DESK_ICONS:
        return False
    try:
        for sub in ("NewStartPanel", "ClassicStartMenu"):
            key = (
                r"Software\Microsoft\Windows\CurrentVersion\Explorer"
                r"\HideDesktopIcons\%s" % sub
            )
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE
            ) as handle:
                winreg.SetValueEx(handle, clsid, 0, winreg.REG_DWORD, 0 if visible else 1)
    except Exception as exc:  # noqa: BLE001
        print("改桌面图标开关失败 %r" % (exc,), flush=True)
        return False
    try:
        import ctypes

        ctypes.WinDLL("shell32").SHChangeNotify(0x08000000, 0, None, None)
    except Exception:
        pass
    return True
