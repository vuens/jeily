"""捷易理 全局快捷键：字符串 <-> Win32 注册参数。

配置里存人类看得懂的写法（"Ctrl+Alt+D"），注册时换成 (MOD_*, VK)。
空字符串表示"不设快捷键"。
"""

from __future__ import annotations

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

# 名字要按这个顺序拼，读起来才顺
_MOD_ORDER = (("ctrl", MOD_CONTROL, "Ctrl"), ("alt", MOD_ALT, "Alt"),
              ("shift", MOD_SHIFT, "Shift"), ("win", MOD_WIN, "Win"))

_ALIASES = {
    "ctrl": "ctrl", "control": "ctrl", "ctl": "ctrl",
    "alt": "alt", "option": "alt",
    "shift": "shift",
    "win": "win", "meta": "win", "super": "win", "cmd": "win",
}

_KEY_VK = {
    "space": 0x20, "空格": 0x20,
    "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "esc": 0x1B, "escape": 0x1B,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
}

_VK_KEY = {
    0x20: "Space", 0x09: "Tab", 0x0D: "Enter", 0x1B: "Esc",
    0x08: "Backspace", 0x2E: "Delete", 0x2D: "Insert",
    0x24: "Home", 0x23: "End", 0x21: "PageUp", 0x22: "PageDown",
    0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down",
    0xC0: "`", 0xBD: "-", 0xBB: "=", 0xDB: "[", 0xDD: "]",
    0xDC: "\\", 0xBA: ";", 0xDE: "'", 0xBC: ",", 0xBE: ".", 0xBF: "/",
}


def parse_hotkey(text) -> tuple[int, int] | None:
    """'Ctrl+Alt+D' -> (MOD_CONTROL|MOD_ALT, 0x44)；看不懂或为空就 None。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    mods = 0
    key = None
    for piece in raw.replace("＋", "+").split("+"):
        name = piece.strip().lower()
        if not name:
            continue
        if name in _ALIASES:
            mods |= {"ctrl": MOD_CONTROL, "alt": MOD_ALT,
                     "shift": MOD_SHIFT, "win": MOD_WIN}[_ALIASES[name]]
            continue
        up = name.upper()
        if len(up) == 1 and (up.isalpha() or up.isdigit()):
            key = ord(up)
        elif up.startswith("F") and up[1:].isdigit() and 1 <= int(up[1:]) <= 24:
            key = 0x6F + int(up[1:])
        elif name in _KEY_VK:
            key = _KEY_VK[name]
        else:
            return None
    if key is None:
        return None
    return mods, key


def format_hotkey(mods: int, vk: int) -> str:
    parts = [label for _k, mask, label in _MOD_ORDER if mods & mask]
    if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
        parts.append(chr(vk))
    elif 0x70 <= vk <= 0x87:
        parts.append("F%d" % (vk - 0x6F))
    else:
        parts.append(_VK_KEY.get(vk, "0x%02X" % vk))
    return "+".join(parts)


def hotkey_from_qt(key: int, modifiers) -> tuple[int, int] | None:
    """把 Qt 的按键事件换成 (MODS, VK)；只按修饰键时返回 None。"""
    from PyQt6.QtCore import Qt

    mods = 0
    if modifiers & Qt.KeyboardModifier.ControlModifier:
        mods |= MOD_CONTROL
    if modifiers & Qt.KeyboardModifier.AltModifier:
        mods |= MOD_ALT
    if modifiers & Qt.KeyboardModifier.ShiftModifier:
        mods |= MOD_SHIFT
    if modifiers & Qt.KeyboardModifier.MetaModifier:
        mods |= MOD_WIN

    if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
        return mods, key
    if Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
        return mods, key
    if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24:
        return mods, 0x6F + (key - Qt.Key.Key_F1 + 1)
    mapping = {
        Qt.Key.Key_Space: 0x20,
        Qt.Key.Key_Tab: 0x09,
        Qt.Key.Key_Return: 0x0D,
        Qt.Key.Key_Enter: 0x0D,
        Qt.Key.Key_Escape: 0x1B,
        Qt.Key.Key_Backspace: 0x08,
        Qt.Key.Key_Delete: 0x2E,
        Qt.Key.Key_Insert: 0x2D,
        Qt.Key.Key_Home: 0x24,
        Qt.Key.Key_End: 0x23,
        Qt.Key.Key_PageUp: 0x21,
        Qt.Key.Key_PageDown: 0x22,
        Qt.Key.Key_Left: 0x25,
        Qt.Key.Key_Up: 0x26,
        Qt.Key.Key_Right: 0x27,
        Qt.Key.Key_Down: 0x28,
    }
    if key in mapping:
        return mods, mapping[key]
    return None
