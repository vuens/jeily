"""读「资源管理器（或桌面）里现在选中了哪些东西」——给右键菜单用。

为什么要自己读：注册表静态动词的多选不靠谱。级联子菜单
（`ExtendedSubCommandsKey`）只把**第一个**选中项填进 `%1`，`%*` 在这种子项里
根本不会被替换（实测：命令到了程序，路径却是空的）。所以菜单命令只负责
「点的是复制/移动、目标第几页」，**具体选了哪些项由这里现读**：
用户右键时那批选中项还在，读到的就是全部，多选多少都算数。

纯 ctypes 走 `Shell.Application`（IDispatch），不引第三方库：
Windows() → 挑前台那个窗口 → Document.SelectedItems() → 每项的 Path。
拿不到就返回空列表，调用方自己退回到命令行里的那个路径。
"""

import ctypes
from ctypes import POINTER, Structure, Union, byref, c_long, c_uint, c_ulong, c_ushort, c_void_p, c_wchar_p

_ole32 = ctypes.WinDLL("ole32", use_last_error=True)
_oleaut32 = ctypes.WinDLL("oleaut32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)

CLSCTX_ALL = 0x17
DISPATCH_METHOD = 1
DISPATCH_PROPERTYGET = 2
VT_EMPTY = 0
VT_I4 = 3
VT_BSTR = 8
VT_DISPATCH = 9

CLSID_SHELL_APPLICATION = "{13709620-C279-11CE-A49E-444553540000}"


class GUID(Structure):
    _fields_ = [
        ("Data1", c_ulong),
        ("Data2", c_ushort),
        ("Data3", c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _Val(Union):
    _fields_ = [("ll", ctypes.c_longlong), ("l", c_long), ("ptr", c_void_p)]


class VARIANT(Structure):
    _fields_ = [
        ("vt", c_ushort),
        ("r1", c_ushort),
        ("r2", c_ushort),
        ("r3", c_ushort),
        ("val", _Val),
    ]


class DISPPARAMS(Structure):
    _fields_ = [
        ("rgvarg", POINTER(VARIANT)),
        ("rgdispidNamedArgs", POINTER(c_long)),
        ("cArgs", c_uint),
        ("cNamedArgs", c_uint),
    ]


def _guid(text):
    g = GUID()
    _ole32.CLSIDFromString(ctypes.c_wchar_p(text), byref(g))
    return g


_IID_NULL = GUID()


def _fn(ptr, index, *argtypes):
    """取 IDispatch 虚表里第 index 个函数，绑好 this 指针。"""
    vtable = ctypes.cast(ptr, POINTER(c_void_p))[0]
    addr = ctypes.cast(vtable, POINTER(c_void_p))[index]
    proto = ctypes.WINFUNCTYPE(c_long, c_void_p, *argtypes)
    return proto(addr)


def _get_ids_of_names(ptr, name):
    names = (c_wchar_p * 1)(name)
    dispid = c_long()
    hr = _fn(ptr, 5, POINTER(GUID), POINTER(c_wchar_p), c_uint, c_ulong, POINTER(c_long))(
        ptr, byref(_IID_NULL), ctypes.cast(names, POINTER(c_wchar_p)), 1, 0, byref(dispid)
    )
    if hr != 0:
        return None
    return dispid.value


def _invoke(ptr, name, flags, args=None):
    """调一个属性/方法，返回结果 VARIANT（调用方自己清理；失败返回 None）。"""
    dispid = _get_ids_of_names(ptr, name)
    if dispid is None:
        return None
    args = list(args or [])
    dp = DISPPARAMS()
    buf = None
    if args:
        buf = (VARIANT * len(args))()
        for pos, value in enumerate(reversed(args)):
            buf[pos].vt = VT_I4
            buf[pos].val.l = int(value)
        dp.rgvarg = buf
        dp.cArgs = len(args)
    dp.rgdispidNamedArgs = None
    dp.cNamedArgs = 0
    res = VARIANT()
    hr = _fn(
        ptr, 6, c_long, POINTER(GUID), c_ulong, c_ushort,
        POINTER(DISPPARAMS), POINTER(VARIANT), c_void_p, POINTER(c_uint),
    )(ptr, dispid, byref(_IID_NULL), 0, flags, byref(dp), byref(res), None, None)
    if hr != 0:
        return None
    return res


def _release(ptr):
    if not ptr:
        return
    try:
        _fn(ptr, 2)(ptr)
    except Exception:
        pass


def _clear(var):
    try:
        _oleaut32.VariantClear(byref(var))
    except Exception:
        pass


def _prop_dispatch(ptr, name):
    var = _invoke(ptr, name, DISPATCH_PROPERTYGET)
    if var is None:
        return None
    if var.vt == VT_DISPATCH and var.val.ptr:
        return var.val.ptr
    _clear(var)
    return None


def _prop_int(ptr, name):
    var = _invoke(ptr, name, DISPATCH_PROPERTYGET)
    if var is None:
        return 0
    value = var.val.l if var.vt == VT_I4 else 0
    _clear(var)
    return int(value)


def _prop_str(ptr, name):
    var = _invoke(ptr, name, DISPATCH_PROPERTYGET)
    if var is None:
        return ""
    text = ""
    if var.vt == VT_BSTR and var.val.ptr:
        text = ctypes.cast(var.val.ptr, c_wchar_p).value or ""
    _clear(var)
    return text


def _item(ptr, index):
    var = _invoke(ptr, "Item", DISPATCH_METHOD | DISPATCH_PROPERTYGET, [index])
    if var is None:
        return None
    if var.vt == VT_DISPATCH and var.val.ptr:
        return var.val.ptr
    _clear(var)
    return None


def selection():
    """资源管理器 / 桌面里当前选中的文件路径；拿不到就返回 []。"""
    paths = []
    inited = False
    app = None
    try:
        inited = _ole32.CoInitializeEx(None, 0x2) in (0, 1)  # APARTMENTTHREADED，已初始化也当成功
    except Exception:
        inited = False
    try:
        clsid = _guid(CLSID_SHELL_APPLICATION)
        iid = _guid("{00020400-0000-0000-C000-000000000046}")  # IID_IDispatch
        ptr = c_void_p()
        hr = _ole32.CoCreateInstance(
            byref(clsid), None, CLSCTX_ALL, byref(iid), byref(ptr)
        )
        if hr != 0 or not ptr:
            return []
        app = ptr
        windows = _prop_dispatch(app, "Windows")
        if not windows:
            return []
        total = _prop_int(windows, "Count")
        fg = _user32.GetForegroundWindow()
        picked = None
        fallback = None
        for idx in range(total):
            win = _item(windows, idx)
            if not win:
                continue
            hwnd = _prop_int(win, "HWND")
            doc = _prop_dispatch(win, "Document")
            if doc:
                sel = _invoke(doc, "SelectedItems", DISPATCH_METHOD | DISPATCH_PROPERTYGET)
                if sel is not None and sel.vt == VT_DISPATCH and sel.val.ptr:
                    items = sel.val.ptr
                    count = _prop_int(items, "Count")
                    got = []
                    for k in range(count):
                        item = _item(items, k)
                        if not item:
                            continue
                        path = _prop_str(item, "Path")
                        _release(item)
                        if path:
                            got.append(path)
                    _release(items)
                    if got:
                        if fg and hwnd == fg:
                            picked = got
                            break
                        if fallback is None:
                            fallback = got
                _release(doc)
            _release(win)
        paths = picked or fallback or []
        _release(windows)
        return paths
    except Exception:
        return paths
    finally:
        if app:
            _release(app)
        if inited:
            try:
                _ole32.CoUninitialize()
            except Exception:
                pass
