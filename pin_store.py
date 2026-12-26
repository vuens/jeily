"""捷易理 任务栏按钮清单：主按钮 + 最多 5 个副本，各管各的位置/大小/微调/图标/快捷键。

配置里存成 ``cfg["pins"] = [{place, size, offset, icon, icon_dir}, ...]``，第 0 项是主按钮；
``place`` 为空字符串表示这一枚没开（对应配置面板下拉里的「不在任务栏显示」）。

兼容老配置：老版本是扁平的 ``taskbar / taskbar_place / pin_size / pin_offset / pin_icon /
pin_icon_dir`` 几个键。读的时候没有 ``pins`` 就用这几个键拼出第 0 项；写的时候再把第 0 项
镜像回这几个键，这样升级后老配置不丢，万一退回旧版也还能读。
"""

from __future__ import annotations

from taskbar_pin import PLACE_ALIAS, PLACE_LABELS, PLACE_ORDER

MAX_PINS = 6                 # 主按钮 + 最多 5 个副本
MAX_COPIES = MAX_PINS - 1

# 新建副本时优先挑的位置顺序：先把四个位置铺开，再回头叠着放（叠着会自动让开）
_PLACE_PREF = tuple(PLACE_ORDER)


def _alias(place: str) -> str:
    place = str(place or "")
    return PLACE_ALIAS.get(place, place)


def norm_pin(raw) -> dict:
    """把一项配置整理成干净的样子（认不出来的位置当「不显示」，数值夹回合法范围）。"""
    item = raw if isinstance(raw, dict) else {}
    place = _alias(item.get("place"))
    if place not in PLACE_LABELS:
        place = ""
    try:
        size = int(item.get("size") or 0)
    except Exception:
        size = 0
    try:
        offset = int(item.get("offset") or 0)
    except Exception:
        offset = 0
    return {
        "place": place,
        "size": max(0, min(size, 96)),
        "offset": max(-200, min(200, offset)),
        "icon": str(item.get("icon") or ""),
        "icon_dir": str(item.get("icon_dir") or ""),
        "hotkey": str(item.get("hotkey") or "").strip(),
    }


def from_legacy(cfg: dict) -> dict:
    """老的单按钮配置 → 一项 pin。"""
    place = _alias(cfg.get("taskbar_place") or "tray_left")
    if not cfg.get("taskbar"):
        place = ""
    return norm_pin({
        "place": place,
        "size": cfg.get("pin_size"),
        "offset": cfg.get("pin_offset"),
        "icon": cfg.get("pin_icon"),
        "icon_dir": cfg.get("pin_icon_dir"),
        "hotkey": cfg.get("hotkey"),      # 老配置只有一枚，那个快捷键就归主按钮
    })


def mirror(cfg: dict, pin: dict) -> None:
    """把主按钮那项写回老的扁平键（旧版本 / 老自检仍读得到）。"""
    pin = norm_pin(pin)
    cfg["taskbar"] = bool(pin["place"])
    if pin["place"]:
        cfg["taskbar_place"] = pin["place"]
    cfg["pin_size"] = int(pin["size"])
    cfg["pin_offset"] = int(pin["offset"])
    cfg["pin_icon"] = pin["icon"]
    cfg["pin_icon_dir"] = pin["icon_dir"]
    cfg["hotkey"] = pin["hotkey"]          # 快捷键也镜像：老版本只认这一个键


def load(cfg: dict) -> list:
    """只读地算出清单（不改 cfg）：没有 pins 就用老键拼，老 pins 缺 hotkey 时主按钮沿用 cfg["hotkey"]。"""
    raw = cfg.get("pins")
    if isinstance(raw, list) and raw:
        pins = [norm_pin(x) for x in raw][:MAX_PINS]
        first = raw[0] if isinstance(raw[0], dict) else {}
        if "hotkey" not in first:                 # 上一版还没把快捷键存进每一项
            pins[0]["hotkey"] = str(cfg.get("hotkey") or "").strip()
        return pins
    return [from_legacy(cfg)]


def ensure(cfg: dict) -> list:
    """读取（没有就从老键生成）、整理、截到上限，并把第 0 项镜像回老键。"""
    pins = load(cfg)
    cfg["pins"] = pins
    mirror(cfg, pins[0])
    return pins


def free_place(pins: list) -> str:
    """挑一个还没人用的位置；四个都占了就叠回「任务栏右侧」（叠着会自动让开）。"""
    used = {norm_pin(p)["place"] for p in (pins or [])}
    for key in _PLACE_PREF:
        if key not in used:
            return key
    return "right"


def new_copy(pins: list) -> dict:
    """按当前清单造一个新副本：位置挑空位，大小跟上家，图标回到内置那个，不占快捷键。"""
    pins = [norm_pin(p) for p in (pins or [])]
    base = pins[-1] if pins else {"size": 0}
    return {
        "place": free_place(pins),
        "size": int(base.get("size") or 0),
        "offset": 0,
        "icon": "",
        "icon_dir": str(base.get("icon_dir") or ""),
        "hotkey": "",
    }


def copy_label(index: int) -> str:
    """左侧那列 tab 上的名字。"""
    return "主按钮" if not index else "副本 %d" % index
