//! 任务栏按钮清单：主按钮 + 最多 5 个副本（照 Python 版 `pin_store.py` 抄）。
//!
//! 配置里存成 `cfg["pins"] = [{place, size, offset, icon, icon_dir, hotkey}, …]`，
//! 第 0 项是主按钮；`place` 空字符串 = 这一枚没开（配置面板下拉里的「不在任务栏显示」）。
//! 老版是扁平的 `taskbar / taskbar_place / pin_size / …`，读的时候拼出第 0 项，
//! 写的时候再把第 0 项镜像回去，老配置照用、退回旧版也读得到。

use serde_json::{json, Value};

pub const MAX_PINS: usize = 6;
pub const MAX_COPIES: usize = MAX_PINS - 1;

pub const PLACE_ORDER: [&str; 4] = ["tray_left", "start_right", "start11_right", "right"];

pub fn place_label(key: &str) -> &'static str {
    match key {
        "tray_left" => "固定在任务栏图标左侧",
        "start_right" => "开始按钮右侧（Windows 默认）",
        "start11_right" => "开始按钮右侧（Start11）",
        "right" => "任务栏右侧",
        _ => "不在任务栏显示",
    }
}

/// 老配置里的键名（开始按钮左侧 / 最初的 app_left）迁到新键上。
pub fn alias(place: &str) -> String {
    match place {
        "start_left" => "start_right".to_string(),
        "app_left" => "tray_left".to_string(),
        other => other.to_string(),
    }
}

fn int_or(v: Option<&Value>, fallback: i64) -> i64 {
    match v {
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_f64().map(|f| f as i64))
            .unwrap_or(fallback),
        Some(Value::String(s)) => s.trim().parse::<i64>().unwrap_or(fallback),
        _ => fallback,
    }
}

/// 把一项配置整理成干净的样子（认不出来的位置当「不显示」，数值夹回合法范围）。
pub fn norm(raw: &Value) -> Value {
    let empty = Value::Object(Default::default());
    let item = if raw.is_object() { raw } else { &empty };
    let mut place = alias(item.get("place").and_then(Value::as_str).unwrap_or(""));
    if !PLACE_ORDER.contains(&place.as_str()) {
        place = String::new();
    }
    let size = int_or(item.get("size"), 0).clamp(0, 96);
    let offset = int_or(item.get("offset"), 0).clamp(-200, 200);
    json!({
        "place": place,
        "size": size,
        "offset": offset,
        "icon": item.get("icon").and_then(Value::as_str).unwrap_or(""),
        "icon_dir": item.get("icon_dir").and_then(Value::as_str).unwrap_or(""),
        "hotkey": item.get("hotkey").and_then(Value::as_str).unwrap_or("").trim(),
    })
}

/// 老的单按钮配置 → 一项 pin。
pub fn from_legacy(cfg: &Value) -> Value {
    let on = cfg.get("taskbar").and_then(Value::as_bool).unwrap_or(false);
    let place = if on {
        let p = alias(cfg.get("taskbar_place").and_then(Value::as_str).unwrap_or("tray_left"));
        if p.is_empty() {
            "tray_left".to_string()
        } else {
            p
        }
    } else {
        String::new()
    };
    let mut raw = json!({
        "place": place,
        "size": cfg.get("pin_size").cloned().unwrap_or(json!(0)),
        "offset": cfg.get("pin_offset").cloned().unwrap_or(json!(0)),
        "icon": cfg.get("pin_icon").cloned().unwrap_or(json!("")),
        "icon_dir": cfg.get("pin_icon_dir").cloned().unwrap_or(json!("")),
        "hotkey": cfg.get("hotkey").cloned().unwrap_or(json!("")),
    });
    if !raw.is_object() {
        raw = json!({});
    }
    norm(&raw)
}

/// 把主按钮那项写回老的扁平键（旧版本 / 老自检仍读得到）。
pub fn mirror(cfg: &mut Value, pin: &Value) {
    let pin = norm(pin);
    let place = pin.get("place").and_then(Value::as_str).unwrap_or("");
    cfg["taskbar"] = json!(!place.is_empty());
    if !place.is_empty() {
        cfg["taskbar_place"] = json!(place);
    }
    cfg["pin_size"] = pin.get("size").cloned().unwrap_or(json!(0));
    cfg["pin_offset"] = pin.get("offset").cloned().unwrap_or(json!(0));
    cfg["pin_icon"] = pin.get("icon").cloned().unwrap_or(json!(""));
    cfg["pin_icon_dir"] = pin.get("icon_dir").cloned().unwrap_or(json!(""));
    cfg["hotkey"] = pin.get("hotkey").cloned().unwrap_or(json!(""));
}

/// 只读地算出清单：没有 `pins` 就用老键拼；老 `pins` 第一项缺 `hotkey` 时沿用 `cfg["hotkey"]`。
pub fn load(cfg: &Value) -> Vec<Value> {
    let raw = cfg.get("pins").and_then(Value::as_array);
    if let Some(arr) = raw {
        if !arr.is_empty() {
            let mut pins: Vec<Value> = arr.iter().take(MAX_PINS).map(norm).collect();
            let first_has_hotkey = arr
                .first()
                .and_then(Value::as_object)
                .map(|m| m.contains_key("hotkey"))
                .unwrap_or(false);
            if !first_has_hotkey {
                let fallback = cfg
                    .get("hotkey")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .trim()
                    .to_string();
                pins[0]["hotkey"] = json!(fallback);
            }
            return pins;
        }
    }
    vec![from_legacy(cfg)]
}

/// 读取（没有就从老键生成）、整理、截到上限，并把第 0 项镜像回老键。
pub fn ensure(cfg: &mut Value) -> Vec<Value> {
    let pins = load(cfg);
    cfg["pins"] = Value::Array(pins.clone());
    let first = pins.first().cloned().unwrap_or_else(|| norm(&json!({})));
    mirror(cfg, &first);
    pins
}

/// 挑一个还没人用的位置；四个都占了就叠回「任务栏右侧」（叠着会自动让开）。
pub fn free_place(pins: &[Value]) -> String {
    let used: Vec<String> = pins
        .iter()
        .map(|p| norm(p).get("place").and_then(Value::as_str).unwrap_or("").to_string())
        .collect();
    for key in PLACE_ORDER {
        if !used.iter().any(|u| u == key) {
            return key.to_string();
        }
    }
    "right".to_string()
}

/// 按当前清单造一个新副本：位置挑空位，大小跟上家，图标回到内置那个，不占快捷键。
pub fn new_copy(pins: &[Value]) -> Value {
    let pins: Vec<Value> = pins.iter().map(norm).collect();
    let base = pins.last().cloned().unwrap_or_else(|| json!({ "size": 0 }));
    json!({
        "place": free_place(&pins),
        "size": base.get("size").cloned().unwrap_or(json!(0)),
        "offset": 0,
        "icon": "",
        "icon_dir": base.get("icon_dir").cloned().unwrap_or(json!("")),
        "hotkey": "",
    })
}

/// 左侧那列 tab 上的名字。
pub fn copy_label(index: usize) -> String {
    if index == 0 {
        "主按钮".to_string()
    } else {
        format!("副本 {}", index)
    }
}

/// 前端要的整份清单：带上 tab 上的名字与位置的中文名。
pub fn view(cfg: &Value) -> Value {
    let pins = load(cfg);
    let (auto_size, max_size) = crate::taskbar_pin::auto_and_max_size();
    let list: Vec<Value> = pins
        .iter()
        .enumerate()
        .map(|(i, p)| {
            let place = p.get("place").and_then(Value::as_str).unwrap_or("");
            json!({
                "label": copy_label(i),
                "place": place,
                "placeLabel": place_label(place),
                "size": p.get("size").cloned().unwrap_or(json!(0)),
                "offset": p.get("offset").cloned().unwrap_or(json!(0)),
                "icon": p.get("icon").cloned().unwrap_or(json!("")),
                "icon_dir": p.get("icon_dir").cloned().unwrap_or(json!("")),
                "hotkey": p.get("hotkey").cloned().unwrap_or(json!("")),
            })
        })
        .collect();
    json!({
        "pins": list,
        "maxPins": MAX_PINS,
        "maxCopies": MAX_COPIES,
        // 下拉的选项照原版 prefs.py：第一项是空值「不在任务栏显示」，后面才是四个位置
        "places": std::iter::once(json!({ "key": "", "label": place_label("") }))
            .chain(
                PLACE_ORDER
                    .iter()
                    .map(|k| json!({ "key": k, "label": place_label(k) })),
            )
            .collect::<Vec<_>>(),
        "labels": (0..MAX_PINS).map(copy_label).collect::<Vec<_>>(),
        // 配置页的「任务栏图标大小」：自动多大、滑块最大能拖到多少（逻辑像素）
        "autoSize": auto_size,
        "maxSize": max_size,
    })
}
