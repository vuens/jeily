"""资源管理器右键菜单：文件 / 文件夹上多出「复制到捷易理 ▸ 页名」「移动到捷易理 ▸ 页名」。

做法是**纯注册表**的级联菜单（Vista 以后的 ExtendedSubCommandsKey），不写 shell 扩展 DLL。

**挂在哪、为什么这么挂**（2026-12-26 用探针动词实测出来的，改之前先看这段）：
- 静态动词的命令行只认 `%1`；`%*` 在注册表里根本不展开（一级项、级联子项都一样）。
- 多选靠 `MultiSelectModel=Document`：shell 对每个选中项各调一次，每次 `%1` 一个文件。
- **`.lnk` 必须挂在 `lnkfile` 下**。挂在 `*` 下时 shell 会把快捷方式解析成它指向的 exe，
  而且多选只给第一个（实测：选 3 个 lnk 只来一次 `…\douyin.exe`）——这正是「多选只动一个」
  的老毛病。挂到 `lnkfile` 下就一次一个 `.lnk` 路径，三个都来。
- 普通文件还是挂 `*`（lnk 上也会看到那一项，但它的名字是「添加到捷易理」，跟复制/移动分得开，
  而且移动时对程序只建快捷方式，不会真把 exe 搬走）。

页名、页数一变就重写一遍（`sync`），所以子菜单里的名字跟面板标签页一致；
删掉页就少一项，改了名立刻换新名。要撤销就 `remove()`，把自己写的键清干净。
"""

import os
import sys

COPY_KEY = "JeilyCopyToJeily"
MOVE_KEY = "JeilyMoveToJeily"
ADD_KEY = "JeilyAddToJeily"
COPY_LABEL = "复制到捷易理"
MOVE_LABEL = "移动到捷易理"
ADD_LABEL = "添加到捷易理"
SUB_ROOT = r"Software\Classes\JeilyPages"
MENU_ROOT = r"Software\Classes"
# 复制/移动：文件夹 + 快捷方式（lnkfile 单独挂，见文件头说明）
TARGETS = ("Directory", "lnkfile")
# 普通文件：只挂一个「添加到」，反正不是快捷方式的都要先建快捷方式再进面板
ADD_TARGETS = ("*",)
# 老版本这两行挂在 * 下，卸载/重装时要顺手清掉
LEGACY_TARGETS = ("*",)
# 每个选中项各调一次命令（每次 %1 带一个文件）；用 %* 一次全传是行不通的
MULTI_MODEL = "Document"


def _exe_parts():
    """调用自己的命令行前缀：装好的是 exe，源码跑的是 python + main.py。"""
    if getattr(sys, "frozen", False):
        return ['"%s"' % sys.executable]
    main_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        guess = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(guess):
            exe = guess
    return ['"%s"' % exe, '"%s"' % main_py]


def page_names(cfg) -> list[str]:
    """从配置里算出面板各页现在叫什么（跟 DeskBook 的默认命名一致）。"""
    try:
        pages = int((cfg or {}).get("pages") or 0)
    except Exception:
        pages = 0
    pages = max(1, pages)
    titles = (cfg or {}).get("page_titles")
    if not isinstance(titles, dict):
        titles = {}
    out = []
    for idx in range(pages):
        name = str(titles.get(str(idx)) or "").strip()
        if not name:
            name = "捷易理" if idx == 0 else "第 %d 页" % (idx + 1)
        out.append(name)
    return out


def _delete_tree(root, path):
    import winreg

    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS) as key:
            while True:
                try:
                    name = winreg.EnumKey(key, 0)
                except OSError:
                    break
                _delete_tree(root, path + "\\" + name)
    except OSError:
        return
    try:
        winreg.DeleteKey(root, path)
    except OSError:
        pass


def _set(root, path, name, value):
    import winreg

    with winreg.CreateKeyEx(root, path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _verbs():
    """(操作, 一级项 key, 文案, 挂在哪些位置)。"""
    return (
        ("copy", COPY_KEY, COPY_LABEL, TARGETS),
        ("move", MOVE_KEY, MOVE_LABEL, TARGETS),
        ("add", ADD_KEY, ADD_LABEL, ADD_TARGETS),
    )


def remove() -> None:
    import winreg

    for _op, key_name, _label, targets in _verbs():
        for target in tuple(targets) + LEGACY_TARGETS:
            _delete_tree(winreg.HKEY_CURRENT_USER, "%s\\%s\\shell\\%s" % (MENU_ROOT, target, key_name))
    for op in ("copy", "move", "add"):
        _delete_tree(winreg.HKEY_CURRENT_USER, "%s\\%s" % (SUB_ROOT, op))


def installed() -> bool:
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, "%s\\%s\\shell\\%s" % (MENU_ROOT, "Directory", COPY_KEY)
        ):
            return True
    except OSError:
        return False


def install(pages) -> None:
    """按当前页名重写一遍菜单（已经装了才需要调 sync）。"""
    import winreg

    names = [str(n) for n in (pages or []) if str(n).strip()] or ["捷易理"]
    prefix = _exe_parts()
    exe_for_icon = sys.executable if getattr(sys, "frozen", False) else ""
    for op, key_name, label, targets in _verbs():
        for target in targets:
            base = "%s\\%s\\shell\\%s" % (MENU_ROOT, target, key_name)
            _set(winreg.HKEY_CURRENT_USER, base, "", label)
            _set(winreg.HKEY_CURRENT_USER, base, "MUIVerb", label)
            _set(winreg.HKEY_CURRENT_USER, base, "SubCommands", "")
            _set(winreg.HKEY_CURRENT_USER, base, "ExtendedSubCommandsKey", "JeilyPages\\" + op)
            _set(winreg.HKEY_CURRENT_USER, base, "MultiSelectModel", MULTI_MODEL)
            if exe_for_icon:
                _set(winreg.HKEY_CURRENT_USER, base, "Icon", exe_for_icon)
        sub_root = "%s\\%s\\shell" % (SUB_ROOT, op)
        _delete_tree(winreg.HKEY_CURRENT_USER, sub_root)
        for idx, name in enumerate(names):
            item = "%s\\%02d" % (sub_root, idx + 1)
            _set(winreg.HKEY_CURRENT_USER, item, "MUIVerb", name)
            _set(winreg.HKEY_CURRENT_USER, item, "MultiSelectModel", MULTI_MODEL)
            cmd = " ".join(prefix + ["--jyl-add", op, str(idx), '"%1"'])
            _set(winreg.HKEY_CURRENT_USER, item + "\\command", "", cmd)
            if exe_for_icon:
                _set(winreg.HKEY_CURRENT_USER, item, "Icon", exe_for_icon)


def sync(pages) -> bool:
    """装了菜单才跟着页名更新；没装就什么都不做。"""
    if not installed():
        return False
    try:
        install(pages)
        return True
    except Exception as exc:  # noqa: BLE001
        print("右键菜单没跟上页名：%r" % (exc,), flush=True)
        return False
