"""捷易理（Jeily）配置读写。

配置跟着程序走：放在程序目录（打包后就是 Jeily.exe 所在的那个文件夹），
文件名 deskbook.dat，内容加密落盘——直接用记事本打开是一堆二进制，
看不到面板里都有什么。

加密是「zlib 压缩 + SHA256 计数器异或」，纯标准库、不引第三方依赖，够挡住
肉眼和一般文本编辑器。文件头 4 字节是 MAGIC，认不出来就当空配置。

兼容：
- 程序目录写不进去（比如装在 Program Files 又没权限）就退回 %APPDATA%\\Jeily；
- 首次运行会把 %APPDATA%\\Jeily（改名前的 %APPDATA%\\JieYiLi 也认）里的
  配置和 shortcuts 目录搬到程序目录，并把配置里写死的老路径改写掉；
- 老的明文 deskbook.json、MiStripPanel 的 config.json 都还能读，读到就转存成加密格式。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import zlib

APP_NAME = "捷易理"
APP_ID = "Jeily"
APP_ID_LEGACY = "JieYiLi"
APP_VERSION = "1.1.10"
# 出包日期：每次重新打包跟着改。界面上（托盘、配置面板、说明页）都显示它，
# 拿到一份 exe 看这一行就知道是哪一版，不用去猜。
APP_BUILD = "2026-12-29"


def version_text() -> str:
    """界面上的短版本：v1.1.0。"""
    return "v%s" % APP_VERSION


def version_build() -> str:
    """带出包日期的完整版：v1.1.0（2026-12-26）。"""
    return "v%s（%s）" % (APP_VERSION, APP_BUILD)

CONFIG_NAME = "deskbook.dat"          # 加密后的配置
CONFIG_NAME_PLAIN = "deskbook.json"   # 老版本明文配置（只读，读完成转存）
MAGIC = b"JYL1"

# 与旧版 deskbook 完全一致的默认值（第 4 节）
DEFAULTS = {
    "items": None,          # None = 首次用，去桌面扫一遍
    "dock": [],
    "hidden": [],
    "names": {},
    "offsets": {},
    "extra": [],
    "order": [],
    "pages": 0,
    "page_titles": {},
    "cols": 7,
    "rows": 3,
    "icon_size": 31,
    "view": "medium",
    "dock_icon": 30,
    "dock_gap": 10,
    "gap_x": 6,
    "gap_y": 6,
    "skin": "dark",
    "opacity": 0.94,
    "auto_arrange": True,
    "align_grid": True,
    "no_arrow": True,
    # 独立版自己的几项：开合快捷键 + 任务栏小按钮（四个位置 / 大小 / 左右微调）
    "hotkey": "Ctrl+Alt+D",
    "taskbar": False,
    "taskbar_place": "tray_left",
    "pin_size": 0,          # 任务栏小方块边长（逻辑像素）；0 = 自动，跟任务栏高度走
    "pin_offset": 0,         # 左右微调（逻辑像素，正数往右，负数往左）
    "pin_icon": "",          # 任务栏小方块的自定义图标（.ico/.png…），空 = 内置那个
    "pin_icon_dir": "",      # 上次挑图标的目录，下次直接从这里打开
    # 任务栏按钮清单：主按钮 + 最多 5 个副本，每项 {place,size,offset,icon,icon_dir}；
    # 空 = 用上面那几个扁平键拼出主按钮（见 pin_store）
    "pins": [],
    # 桌面窗口：桌面上那几块自留地（主按钮配置里「＋ 添加桌面窗口」加的），每项见 desktwin.norm_win
    "windows": [],
}


# ---------------------------------------------------------------- 加解密

_KEY = hashlib.sha256(b"Jeily|deskbook|v1|a3f19c74e5b2|Qw8sKd2LmZ").digest()


def _keystream(size: int) -> bytes:
    """SHA256 计数器模式，要多少字节出多少字节（同一密钥恒定）。"""
    out = bytearray()
    counter = 0
    while len(out) < size:
        out += hashlib.sha256(_KEY + counter.to_bytes(4, "little")).digest()
        counter += 1
    return bytes(out[:size])


def pack_config(data: dict) -> bytes:
    """dict → 加密字节串（文件内容）。"""
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    body = zlib.compress(raw, 9)
    stream = _keystream(len(body))
    return MAGIC + bytes(a ^ b for a, b in zip(body, stream))


def unpack_config(blob: bytes) -> dict:
    """加密字节串 → dict；认不出来返回 {}。"""
    if not blob or not blob.startswith(MAGIC):
        return {}
    body = blob[len(MAGIC):]
    stream = _keystream(len(body))
    try:
        raw = zlib.decompress(bytes(a ^ b for a, b in zip(body, stream)))
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def looks_encrypted(path: str) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(len(MAGIC)) == MAGIC
    except Exception:
        return False


# ---------------------------------------------------------------- 目录

def app_dir() -> str:
    """程序所在目录（打包后是 exe 所在目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _writable(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".write_probe")
        with open(probe, "wb") as fh:
            fh.write(b"1")
        os.remove(probe)
        return True
    except Exception:
        return False


_DATA_DIR: str | None = None


def data_dir() -> str:
    """配置目录 = 程序目录（写不进去才退回 %APPDATA%\\Jeily）。

    环境变量 JEILY_DATA（旧名 JIEYILI_DATA 仍认）可临时改掉，自检用，
    绝不拿用户配置做实验。
    """
    global _DATA_DIR
    override = str(
        os.environ.get("JEILY_DATA") or os.environ.get("JIEYILI_DATA") or ""
    ).strip()
    if override:
        try:
            os.makedirs(override, exist_ok=True)
        except Exception:
            pass
        return override
    if _DATA_DIR:
        return _DATA_DIR
    path = app_dir()
    if not _writable(path):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        path = os.path.join(base, APP_ID)
        if not _writable(path):
            path = os.path.expanduser("~")
    _DATA_DIR = path
    _migrate_from_appdata(path)
    return path


def config_path() -> str:
    return os.path.join(data_dir(), CONFIG_NAME)


def shortcut_dir() -> str:
    path = os.path.join(data_dir(), "shortcuts")
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        return path
    return path


# ---------------------------------------------------------------- 读写

def _read_bytes(path: str) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except Exception:
        return b""


def _read_json(path: str) -> dict:
    """读明文 json（老配置 / MiStripPanel 的 config.json）。"""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _read_config_file(path: str) -> dict:
    """加密的 .dat 和老的明文 .json 都能读。"""
    if not os.path.exists(path):
        return {}
    if path.lower().endswith(".json"):
        return _read_json(path)
    return unpack_config(_read_bytes(path))


def _write_config_file(path: str, data: dict) -> None:
    """原子写：临时文件 + os.replace，老内容留一份 .bak（同样加密）。"""
    blob = pack_config(data)
    tmp = path + ".tmp"
    backup = path + ".bak"
    try:
        with open(tmp, "wb") as fh:
            fh.write(blob)
        if os.path.exists(path):
            try:
                with open(backup, "wb") as fh:
                    fh.write(_read_bytes(path))
            except Exception:
                pass
        os.replace(tmp, path)
    except Exception:
        try:
            with open(path, "wb") as fh:
                fh.write(blob)
        except Exception as exc:  # noqa: BLE001
            print("配置保存失败：%s" % exc, file=sys.stderr)


def _remap_paths(obj, old: str, new: str):
    """把配置里以老目录开头的字符串（键和值都算）换成新目录。"""
    if isinstance(obj, str):
        if obj and obj.lower().startswith(old.lower()):
            return new + obj[len(old):]
        return obj
    if isinstance(obj, list):
        return [_remap_paths(x, old, new) for x in obj]
    if isinstance(obj, dict):
        return {_remap_paths(k, old, new): _remap_paths(v, old, new) for k, v in obj.items()}
    return obj


def _migrate_from_appdata(new_dir: str) -> None:
    """%APPDATA%\\Jeily（改名前的 JieYiLi 也认）→ 程序目录 的一次性搬迁。

    只在「程序目录还没有配置、老目录有」时动手一次；搬 shortcuts 目录，
    并把配置里写死的老路径改掉，面板里那些快捷方式仍然指得到。
    """
    try:
        target = os.path.join(new_dir, CONFIG_NAME)
        if os.path.exists(target):
            return
        base = os.environ.get("APPDATA") or ""
        if not base:
            return
        for old_name in (APP_ID, APP_ID_LEGACY):
            old = os.path.join(base, old_name)
            if os.path.abspath(old).lower() == os.path.abspath(new_dir).lower():
                continue
            if not os.path.isdir(old):
                continue
            src = ""
            for name in (CONFIG_NAME, CONFIG_NAME_PLAIN):
                cand = os.path.join(old, name)
                if os.path.exists(cand):
                    src = cand
                    break
            src_short = os.path.join(old, "shortcuts")
            if not src and not os.path.isdir(src_short):
                continue
            if os.path.isdir(src_short):
                try:
                    shutil.copytree(src_short, os.path.join(new_dir, "shortcuts"), dirs_exist_ok=True)
                except Exception as exc:  # noqa: BLE001
                    print("搬 shortcuts 失败（忽略）：%r" % (exc,), flush=True)
            data = _read_config_file(src) if src else {}
            if data:
                data = _remap_paths(data, old, new_dir)
                _write_config_file(target, data)
            print("已从旧目录搬迁配置：%s -> %s" % (old, new_dir), flush=True)
            return
    except Exception as exc:  # noqa: BLE001  搬迁失败也不能挡启动
        print("旧配置搬迁失败（忽略）：%r" % (exc,), flush=True)


def _legacy_sources() -> list[str]:
    """旧版 MiStripPanel 的 config.json（只读，用来首次导入面板）。

    不写死某个人的安装盘：环境变量 `MISTRIP_HOME` 优先，其余按
    「用户配置目录 / Program Files / 程序目录」这些通用位置挨个试。
    """
    out = []
    env_home = (os.environ.get("MISTRIP_HOME") or "").strip()
    cands = [
        os.path.join(env_home, "config.json") if env_home else "",
        os.path.join(os.path.dirname(app_dir()), "MiStripPanel", "config.json"),
        os.path.join(os.environ.get("APPDATA") or "", "MiStripPanel", "config.json"),
        os.path.join(os.environ.get("LOCALAPPDATA") or "", "MiStripPanel", "config.json"),
        os.path.join(os.environ.get("ProgramFiles") or "", "MiStripPanel", "config.json"),
        os.path.join(os.environ.get("ProgramFiles(x86)") or "", "MiStripPanel", "config.json"),
        os.path.join(app_dir(), "config.json"),
    ]
    for cand in cands:
        if cand and os.path.exists(cand) and cand not in out:
            out.append(cand)
    return out


def _import_legacy() -> dict:
    for path in _legacy_sources():
        data = _read_json(path)
        desk = data.get("deskbook")
        if isinstance(desk, dict) and (desk.get("items") is not None or desk.get("dock")):
            print("首次启动：从旧配置导入面板 %s" % path, flush=True)
            return {k: v for k, v in desk.items() if k in DEFAULTS}
    return {}


def load_config() -> dict:
    folder = data_dir()
    path = os.path.join(folder, CONFIG_NAME)
    cfg: dict = {}
    if os.path.exists(path):
        cfg = _read_config_file(path)
        if not cfg:
            # 主配置坏了就退回上次成功保存时的备份
            cfg = _read_config_file(path + ".bak")
    if not cfg:
        plain = os.path.join(folder, CONFIG_NAME_PLAIN)
        if os.path.exists(plain):
            cfg = _read_json(plain)   # 老明文配置：读出来，下面存盘时转成加密的
            if cfg:
                print("已把明文配置转成加密格式：%s" % plain, flush=True)
    if not cfg:
        cfg = _import_legacy()
    for key, value in DEFAULTS.items():
        cfg.setdefault(key, value)
    if not isinstance(cfg.get("win_pos"), list):
        cfg["win_pos"] = None
    return cfg


def save_config(cfg: dict) -> None:
    _write_config_file(config_path(), cfg)


# ---------------------------------------------------------------- 副本面板
# 任务栏按钮的副本（第 2、3… 枚）各自有一块自己的面板：图标、分页、底排、外观都独立，
# 快捷方式也各自放在 shortcuts\副本N 里。配置就一个副本一个文件：
#   <程序目录>\panels\panel2.dat、panel3.dat …
# 主面板（第 1 枚）仍然用上面那个 deskbook.dat，老配置不用动。

PANEL_DIR = "panels"
MAX_PANELS = 6          # 主面板 + 最多 5 个副本（跟任务栏按钮上限一致）
PANEL_LABEL = "副本"     # 副本面板对外就这个叫法（目录 shortcuts\副本N、菜单三级里的那一层）

# 新副本第一次建起来时，从主面板借这么几项外观键，省得用户每建一个副本都要重调一遍。
# 只借外观，不借图标/分页/底排——那些是各面板自己的内容。
PANEL_BORROW = (
    "skin", "opacity", "view", "icon_size", "cols", "rows",
    "gap_x", "gap_y", "dock_icon", "dock_gap", "no_arrow",
    "align_grid", "auto_arrange",
)


def panel_path(index: int) -> str:
    """第 index 块副本面板的配置文件（index 从 1 起；0 是主面板，不在这个目录里）。"""
    return os.path.join(data_dir(), PANEL_DIR, "panel%d.dat" % int(index))


def panel_shortcut_dir(index: int) -> str:
    """这块面板自己的快捷方式目录：主面板 = shortcuts，副本 = shortcuts\\副本N。"""
    if int(index) <= 0:
        return shortcut_dir()
    path = os.path.join(shortcut_dir(), "副本%d" % int(index))
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        return path
    return path


def load_panel(index: int, base: dict | None = None) -> dict:
    """读副本面板的配置；没有过就从主面板借一份外观、空白开局。"""
    data = _read_config_file(panel_path(index))
    if not data:
        data = {}
        for key in PANEL_BORROW:
            if isinstance(base, dict) and key in base:
                data[key] = base[key]
        data["items"] = []
        data["dock"] = []
        data["pages"] = 1
        data["page_titles"] = {}
    for key, value in DEFAULTS.items():
        data.setdefault(key, value)
    if not isinstance(data.get("items"), list):
        data["items"] = []
    if not isinstance(data.get("win_pos"), list):
        data["win_pos"] = None
    return data


def save_panel(index: int, cfg: dict) -> None:
    path = panel_path(index)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except Exception:
        pass
    _write_config_file(path, cfg)


def drop_panel(index: int) -> None:
    """删掉一块副本面板的配置（连备份一起）。"""
    for suffix in ("", ".bak"):
        path = panel_path(index) + suffix
        try:
            if os.path.isfile(path):
                from desk_dnd import recycle

                if not recycle(path):
                    os.remove(path)
        except Exception:
            try:
                os.remove(path)
            except Exception:
                pass


def shift_panels(deleted: int) -> None:
    """删掉第 deleted 块副本之后，把后面的整块往前挪一位。

    副本编号是「第几枚小方块」，删掉中间那枚时后面的编号会往前顶，它那块面板
    （panelN.dat）和它的 shortcuts\\副本N 也得跟着挪，不然内容就串了：
    挪完最后一份空出来，由调用方 drop_panel(MAX_PANELS-1) 收尾。
    """
    try:
        deleted = int(deleted)
    except Exception:
        return
    if deleted <= 0:
        return
    for index in range(deleted, MAX_PANELS - 1):
        src, dst = panel_path(index + 1), panel_path(index)
        for suffix in ("", ".bak"):
            s, d = src + suffix, dst + suffix
            try:
                if os.path.isfile(s):
                    os.replace(s, d)
                elif os.path.isfile(d):
                    os.remove(d)
            except Exception:
                pass
    try:
        root = shortcut_dir()
    except Exception:
        return
    for index in range(deleted, MAX_PANELS - 1):
        src = os.path.join(root, "副本%d" % (index + 1))
        dst = os.path.join(root, "副本%d" % index)
        try:
            if os.path.isdir(src):
                if os.path.isdir(dst):
                    shutil.rmtree(dst, ignore_errors=True)
                os.replace(src, dst)
            elif os.path.isdir(dst):
                shutil.rmtree(dst, ignore_errors=True)
        except Exception:
            pass
