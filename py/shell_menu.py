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

import contextlib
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

# 写不写注册表的总开关，外加「写到哪个根下」（自检用假根，绝不碰用户的真菜单）
_ENABLED = True
_SCOPE = ""


def allow(flag) -> None:
    """只有装好的打包版、且用的是默认数据目录，才允许改真实右键菜单。

    2026-12-27 教训：自检和源码调试都在往 HKCU 真注册表里写，把用户装好的菜单
    改成了「3 页、页名瞎、命令指向沙箱里的 python」——菜单全乱。现在这些进程
    一律 allow(False)，自检再叠一层 set_scope 写到假根下。
    """
    global _ENABLED
    _ENABLED = bool(flag)


def enabled() -> bool:
    return _ENABLED


def scope() -> str:
    return _SCOPE


def set_scope(prefix: str = "") -> None:
    """把所有注册表路径挪到 prefix 下（空＝真实 HKCU\\Software\\Classes）。"""
    global MENU_ROOT, SUB_ROOT, _SCOPE
    _SCOPE = str(prefix or "").strip("\\")
    base = (_SCOPE + "\\") if _SCOPE else ""
    MENU_ROOT = base + r"Software\Classes"
    SUB_ROOT = base + r"Software\Classes\JeilyPages"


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


def panels_from(cfg, live=None) -> list[dict]:
    """菜单该列几块面板：[{"name": 面板名, "pages": [页名…]}, …]。

    只有主面板时返回一条 —— 菜单还是「复制到 Jeily ▸ 页名」两级；
    建了副本（`pins` 里多出来的那几枚任务栏按钮各带一块面板）就多几条，
    菜单变成「复制到 Jeily ▸ 面板名 ▸ 页名」三级。

    `live` 是「还没落盘的最新页名」：某块面板刚改完页名、`panelN.dat` 还没写时，
    传给 `{面板号: [页名…]}` 让菜单用内存里这份。
    """
    import desk_config as dc

    root = cfg if isinstance(cfg, dict) else {}
    live = live if isinstance(live, dict) else {}
    pins = root.get("pins")
    pins = pins if isinstance(pins, list) else []
    copies = max(0, min(int(dc.MAX_PANELS) - 1, len(pins) - 1))
    first = live.get(0) or page_names(root)
    out = [{"name": dc.APP_NAME, "pages": [str(p) for p in first if str(p).strip()] or ["Jeily"]}]
    for index in range(1, copies + 1):
        pages = live.get(index)
        if not pages:
            try:
                pages = page_names(dc.load_panel(index, root))
            except Exception:  # noqa: BLE001
                pages = page_names(root)
        out.append({
            "name": "%s %d" % (dc.PANEL_LABEL, index),
            "pages": [str(p) for p in pages if str(p).strip()] or ["Jeily"],
        })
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


def remove(force=False) -> None:
    import winreg

    if not (_ENABLED or force):
        return
    for _op, key_name, _label, targets in _verbs():
        for target in targets:
            _delete_tree(winreg.HKEY_CURRENT_USER, "%s\\%s\\shell\\%s" % (MENU_ROOT, target, key_name))
    _cleanup_stale()
    for op in ("copy", "move", "add"):
        _delete_tree(winreg.HKEY_CURRENT_USER, "%s\\%s" % (SUB_ROOT, op))


def installed() -> bool:
    """菜单是否真的装着（没开写权限的进程一律当没装，免得它去改）。"""
    import winreg

    if not _ENABLED:
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, "%s\\%s\\shell\\%s" % (MENU_ROOT, "Directory", COPY_KEY)
        ):
            return True
    except OSError:
        return False


def _norm_panels(panels):
    """把入参统一成 [{"name": 面板名, "pages": [页名…]}, …]。

    老调用方传的是扁平的页名列表（那时候只有一块面板），照样认。
    """
    import desk_config as dc

    if not panels:
        return [{"name": dc.APP_NAME, "pages": ["Jeily"]}]
    flat = [p for p in panels if isinstance(p, str) or not p]
    if len(flat) == len(list(panels)):
        names = [str(p) for p in panels if str(p).strip()] or ["Jeily"]
        return [{"name": dc.APP_NAME, "pages": names}]
    out = []
    for idx, panel in enumerate(panels):
        if isinstance(panel, dict):
            name = str(panel.get("name") or "").strip()
            pages = [str(x) for x in (panel.get("pages") or []) if str(x).strip()]
        else:
            name, pages = "", [str(x) for x in (panel or []) if str(x).strip()]
        if not name:
            name = dc.APP_NAME if not idx else "%s %d" % (dc.PANEL_LABEL, idx)
        out.append({"name": name, "pages": pages or ["Jeily"]})
    return out


def _write_leaves(root, pages, op, panel, prefix, exe_for_icon):
    """写一层页名叶子；`panel` 为 None 就是只有一块面板时的老写法（页号直接跟操作）。"""
    import winreg

    for idx, name in enumerate(pages):
        item = "%s\\%02d" % (root, idx + 1)
        _set(winreg.HKEY_CURRENT_USER, item, "MUIVerb", name)
        _set(winreg.HKEY_CURRENT_USER, item, "MultiSelectModel", MULTI_MODEL)
        if panel is None:
            args = ["--jyl-add", op, str(idx)]
        else:
            args = ["--jyl-panel-add", op, str(panel), str(idx)]
        _set(winreg.HKEY_CURRENT_USER, item + "\\command", "",
             " ".join(prefix + args + ['"%1"']))
        if exe_for_icon:
            _set(winreg.HKEY_CURRENT_USER, item, "Icon", exe_for_icon)


def install(panels, force=False) -> bool:
    """按当前面板/页名重写一遍菜单（已经装了才需要调 sync）。

    一块面板 → 两级「复制到 Jeily ▸ 页名」；
    建了副本（多块面板）→ 三级「复制到 Jeily ▸ 面板名 ▸ 页名」。
    """
    import winreg

    if not (_ENABLED or force):
        return False
    groups = _norm_panels(panels)
    multi = len(groups) > 1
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
        # 整块 op 重建：多面板时这里下面既有 shell 又有 p0/p1…，少删一样就会留旧项
        _delete_tree(winreg.HKEY_CURRENT_USER, "%s\\%s" % (SUB_ROOT, op))
        sub_root = "%s\\%s\\shell" % (SUB_ROOT, op)
        if not multi:
            _write_leaves(sub_root, groups[0]["pages"], op, None, prefix, exe_for_icon)
            continue
        for idx, panel in enumerate(groups):
            item = "%s\\%02d" % (sub_root, idx + 1)
            _set(winreg.HKEY_CURRENT_USER, item, "MUIVerb", panel["name"])
            _set(winreg.HKEY_CURRENT_USER, item, "SubCommands", "")
            _set(winreg.HKEY_CURRENT_USER, item, "ExtendedSubCommandsKey",
                 "JeilyPages\\%s\\p%d" % (op, idx))
            _set(winreg.HKEY_CURRENT_USER, item, "MultiSelectModel", MULTI_MODEL)
            if exe_for_icon:
                _set(winreg.HKEY_CURRENT_USER, item, "Icon", exe_for_icon)
            leaf_root = "%s\\%s\\p%d\\shell" % (SUB_ROOT, op, idx)
            _write_leaves(leaf_root, panel["pages"], op, idx, prefix, exe_for_icon)
    return True


def sync(pages) -> bool:
    """装了菜单才跟着页名更新；没装就什么都不做。"""
    if not _ENABLED or not installed():
        return False
    try:
        return install(pages)
    except Exception as exc:  # noqa: BLE001
        print("右键菜单没跟上页名：%r" % (exc,), flush=True)
        return False


@contextlib.contextmanager
def sandbox(prefix=r"Software\JeilyMenuSelfTest"):
    """自检用：把整套注册表操作挪到假根下，出来清干净，真菜单一个字节都不动。"""
    old_scope, old_enabled = _SCOPE, _ENABLED
    set_scope(prefix)
    allow(True)
    try:
        yield
    finally:
        try:
            remove(force=True)
        except Exception:  # noqa: BLE001
            pass
        set_scope(old_scope)
        allow(old_enabled)
