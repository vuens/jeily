r"""资源管理器右键菜单：文件 / 文件夹 / 快捷方式 / 网址快捷方式上多出「复制到 Jeily ▸ 页名」「移动到 Jeily ▸ 页名」两项。

做法是**纯注册表**的级联菜单（Vista 以后的 ExtendedSubCommandsKey），不写 shell 扩展 DLL。

**挂在哪、为什么这么挂**（2026-12-26 三轮探针动词实测，改之前先看这段）：
- 静态动词的命令行只认 `%1`；`%*` 在注册表里根本不展开（一级项、级联子项都一样）。
- 多选靠 `MultiSelectModel=Document`：shell 对每个选中项各调一次，每次 `%1` 一个文件。
- `*` **不作用于文件夹**，文件夹只认 `Directory`。
- 快捷方式（.lnk）**必须挂在 `lnkfile` 下**。挂在 `*` 下时 shell 会把快捷方式解析成它指向的程序
  （探针实测：桌面上一个微信快捷方式 → `…\Weixin.exe`），于是「移动到」只能算是个复制：
  面板里多了图标，原快捷方式还在。挂 `lnkfile` 下拿到的是 `.lnk` 自己的路径，移动就真把快捷方式搬走。
- 但 `*` 和 `lnkfile` 会同时命中快捷方式，菜单里就冒出两遍同名项（实测 Verbs 计数 = 2；
  同 key 双挂虽只算一项，却是点不动的死项）。所以 `*` 上那条用
  `AppliesTo = System.FileExtension:~<>".lnk"` 把快捷方式排掉（实测：lnk 上不出现、txt 上照旧），
  快捷方式交给 `lnkfile` 那套接管。`<>`/`NOT` 的别的写法实测无效，别乱改这一行。
- 网址快捷方式（`.url`）**不吃 `*` 这一套**：`.url` 的类名是 `InternetShortcut`，
  它自己带 `shell\CLSID`，`*` 上登记的动词在它上面一项都不显示（2026-12-27 实测：
  同一个 `.url` 上 `*`/`AppliesTo` 全不出现，挂到 `InternetShortcut` 下才有）。
  所以第四个挂点就是 `InternetShortcut`，`.url`（Steam 游戏、网页那种）也能复制/移动。
- 老版本还多一项「添加到捷易理」（挂 `*`），`install()` 会顺手清掉。

页名、页数一变就重写一遍（`sync`），所以子菜单里的名字跟面板标签页一致；
删掉页就少一项，改了名立刻换新名。要撤销就 `remove()`，把自己写的键清干净。
"""

import os
import sys

COPY_KEY = "JeilyCopyToJeily"
MOVE_KEY = "JeilyMoveToJeily"
ADD_KEY = "JeilyAddToJeily"
COPY_LABEL = "复制到 Jeily"
MOVE_LABEL = "移动到 Jeily"
ADD_LABEL = "添加到 Jeily"
SUB_ROOT = r"Software\Classes\JeilyPages"
MENU_ROOT = r"Software\Classes"
# 文件挂 *、文件夹挂 Directory、快捷方式挂 lnkfile、网址快捷方式挂 InternetShortcut
# （四类各自只命中一次，菜单里永远是两行；.url 不吃 * 这套，见文件头实测）
TARGETS = ("*", "Directory", "lnkfile", "InternetShortcut")
# * 上那条要把快捷方式排掉，不然跟 lnkfile 撞成两遍（实测只有这个写法有效）
FILES_ONLY = 'System.FileExtension:~<>".lnk"'
# 老版本留下的「添加到」
STALE_TARGETS = ("*", "Directory", "lnkfile", "InternetShortcut")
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
            name = "Jeily" if idx == 0 else "第 %d 页" % (idx + 1)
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
    """清掉老版本的「添加到捷易理」登记。"""
    import winreg

    for target in STALE_TARGETS:
        _delete_tree(winreg.HKEY_CURRENT_USER, "%s\\%s\\shell\\%s" % (MENU_ROOT, target, ADD_KEY))
    _delete_tree(winreg.HKEY_CURRENT_USER, "%s\\add" % SUB_ROOT)


def remove() -> None:
    import winreg

    for _op, key_name, _label, targets in _verbs():
        for target in targets:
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

    names = [str(n) for n in (pages or []) if str(n).strip()] or ["Jeily"]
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
            if target == "*":
                _set(winreg.HKEY_CURRENT_USER, base, "AppliesTo", FILES_ONLY)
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
