"""资源管理器右键菜单：文件 / 文件夹上多出「复制到捷易理 ▸ 页名」「移动到捷易理 ▸ 页名」两项。

做法是**纯注册表**的级联菜单（Vista 以后的 ExtendedSubCommandsKey），不写 shell 扩展 DLL。

**挂在哪、为什么这么挂**（2026-12-26 两轮探针动词实测，改之前先看这段）：
- 静态动词的命令行只认 `%1`；`%*` 在注册表里根本不展开（一级项、级联子项都一样）。
- 多选靠 `MultiSelectModel=Document`：shell 对每个选中项各调一次，每次 `%1` 一个文件。
- `*` **不作用于文件夹**，文件夹只认 `Directory`。
- 只挂 `*` + `Directory` 两项，菜单里就永远是两行：普通文件、文件夹、快捷方式各一套。
- 快捷方式（.lnk）挂在 `*` 下时，shell 交给命令的是**它指向的程序**（实测：桌面上一个
  WeChat 快捷方式 → `D:\Program Files\Tencent\WeChat\Weixin.exe`）。所以快捷方式上的
  「复制/移动到」按程序处理：面板里图标直指程序本体，原快捷方式不动——功能一样，还少一层跳转。
- 曾经为了让 .lnk 拿到快捷方式自身路径，把它另挂在 `lnkfile` 下；一旦同一 key 同时挂在
  `*` 和 `lnkfile`，菜单里虽然只出现一项（Verbs 计数 = 1），但点下去命令不执行——死项。
  所以**不要再双挂**，也不要再加 `lnkfile`。
- `AppliesTo`（`NOT System.FileExtension:=".lnk"`）实测排除不掉快捷方式，别指望它。
- 老版本还多一项「添加到捷易理」（挂 `*`）和 `lnkfile` 上的复制/移动，`install()` 会顺手清掉。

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
# 就两项，挂这两处：普通文件 + 文件夹（快捷方式在 * 下交给它指向的程序）
TARGETS = ("*", "Directory")
# 老版本留下的：lnkfile 上的复制/移动、* 上的「添加到」
STALE_TARGETS = ("lnkfile",)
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
    """(操作, 一级项 key, 文案, 挂在哪些位置)。只有复制、移动两项。"""
    return (
        ("copy", COPY_KEY, COPY_LABEL, TARGETS),
        ("move", MOVE_KEY, MOVE_LABEL, TARGETS),
    )


def _cleanup_stale() -> None:
    """清掉老版本的登记：lnkfile 上的复制/移动、* 上的「添加到」。"""
    import winreg

    for key_name in (COPY_KEY, MOVE_KEY):
        for target in STALE_TARGETS:
            _delete_tree(winreg.HKEY_CURRENT_USER, "%s\\%s\\shell\\%s" % (MENU_ROOT, target, key_name))
    for target in TARGETS + STALE_TARGETS:
        _delete_tree(winreg.HKEY_CURRENT_USER, "%s\\%s\\shell\\%s" % (MENU_ROOT, target, ADD_KEY))
    _delete_tree(winreg.HKEY_CURRENT_USER, "%s\\add" % SUB_ROOT)


def remove() -> None:
    import winreg

    for _op, key_name, _label, targets in _verbs():
        for target in tuple(targets) + STALE_TARGETS:
            _delete_tree(winreg.HKEY_CURRENT_USER, "%s\\%s\\shell\\%s" % (MENU_ROOT, target, key_name))
    _cleanup_stale()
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
    _cleanup_stale()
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
