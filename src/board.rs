//! 桌面窗口（板子）：board\<面板名>\ 一个夹子，移动=真件搬进来、复制=夹子里放 .lnk。
//! 数值口径全部照 PyQt 版 desktwin.py：PAD 12、TITLE_H 30、格子 icon+26 / icon+40、gap 默认 8。

use serde_json::{json, Value};
use std::collections::HashSet;
use std::path::{Path, PathBuf};

pub const MAX_WINDOWS: usize = 6;
const PAD: f64 = 12.0;
const TITLE_H: f64 = 30.0;
const GAP: i64 = 8;
const ICON_MIN: i64 = 28;
const ICON_MAX: i64 = 96;
const COLS_MIN: i64 = 1;
const COLS_MAX: i64 = 30;
const ROWS_MIN: i64 = 1;
const ROWS_MAX: i64 = 20;
const GAP_MIN: i64 = 0;
const GAP_MAX: i64 = 30;
const OPACITY_MIN: f64 = 0.0;
const OPACITY_MAX: f64 = 1.0;

fn as_int(v: Option<&Value>, d: i64, lo: i64, hi: i64) -> i64 {
    let n = match v {
        Some(Value::Number(n)) => n.as_i64().or_else(|| n.as_f64().map(|f| f as i64)),
        Some(Value::String(s)) => s.trim().parse::<i64>().ok(),
        _ => None,
    };
    match n {
        Some(n) => n.clamp(lo, hi),
        None => d,
    }
}

fn as_f64(v: Option<&Value>, d: f64, lo: f64, hi: f64) -> f64 {
    let n = match v {
        Some(Value::Number(n)) => n.as_f64(),
        Some(Value::String(s)) => s.trim().parse::<f64>().ok(),
        _ => None,
    };
    match n {
        Some(n) => n.clamp(lo, hi),
        None => d,
    }
}

fn lower(p: &str) -> String {
    p.replace('/', "\\").to_lowercase()
}

pub fn normcase(p: &str) -> String {
    lower(p.trim())
}

pub fn window_label(index: usize) -> String {
    format!("桌面窗口 {}", index + 1)
}

fn clean_item(raw: &Value) -> Option<Value> {
    let (path, label) = if let Some(s) = raw.as_str() {
        (s.trim().to_string(), String::new())
    } else if let Some(o) = raw.as_object() {
        (
            o.get("path").and_then(Value::as_str).unwrap_or("").trim().to_string(),
            o.get("label").and_then(Value::as_str).unwrap_or("").trim().to_string(),
        )
    } else {
        return None;
    };
    if path.is_empty() {
        return None;
    }
    Some(json!({ "path": path, "label": label }))
}

pub fn norm_win(raw: &Value, index: usize) -> Value {
    let obj = raw.as_object();
    let mut items = Vec::new();
    let mut seen = HashSet::new();
    if let Some(arr) = obj.and_then(|o| o.get("items")).and_then(Value::as_array) {
        for entry in arr {
            if let Some(it) = clean_item(entry) {
                let key = normcase(it["path"].as_str().unwrap_or(""));
                if seen.insert(key) {
                    items.push(it);
                }
            }
        }
    }
    let title = obj
        .and_then(|o| o.get("title"))
        .and_then(Value::as_str)
        .unwrap_or("")
        .trim()
        .to_string();
    let title: String = if title.is_empty() {
        window_label(index)
    } else {
        title.chars().take(24).collect()
    };
    let pos = |k: &str| -> Value {
        let v = obj.and_then(|o| o.get(k));
        match as_int(v, 0, -20000, 20000) {
            n if v.map(|x| !x.is_null()).unwrap_or(false) => json!(n),
            _ => Value::Null,
        }
    };
    json!({
        "title": title,
        "x": pos("x"),
        "y": pos("y"),
        "cols": as_int(obj.and_then(|o| o.get("cols")), 4, COLS_MIN, COLS_MAX),
        "rows": as_int(obj.and_then(|o| o.get("rows")), 2, ROWS_MIN, ROWS_MAX),
        "icon": as_int(obj.and_then(|o| o.get("icon")), 44, ICON_MIN, ICON_MAX),
        "gap_x": as_int(obj.and_then(|o| o.get("gap_x")), GAP, GAP_MIN, GAP_MAX),
        "gap_y": as_int(obj.and_then(|o| o.get("gap_y")), GAP, GAP_MIN, GAP_MAX),
        "opacity": (as_f64(obj.and_then(|o| o.get("opacity")), 1.0, OPACITY_MIN, OPACITY_MAX) * 100.0).round() / 100.0,
        "title_bar": obj.and_then(|o| o.get("title_bar")).and_then(Value::as_bool).unwrap_or(true),
        "locked": obj.and_then(|o| o.get("locked")).and_then(Value::as_bool).unwrap_or(false),
        "visible": obj.and_then(|o| o.get("visible")).and_then(Value::as_bool).unwrap_or(true),
        "board_folder": obj
            .and_then(|o| o.get("board_folder"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .chars()
            .take(60)
            .collect::<String>(),
        "items": items,
    })
}

pub fn windows(cfg: &Value) -> Vec<Value> {
    let Some(arr) = cfg.get("windows").and_then(Value::as_array) else {
        return Vec::new();
    };
    arr.iter()
        .take(MAX_WINDOWS)
        .enumerate()
        .filter(|(_, v)| v.is_object())
        .map(|(i, v)| norm_win(v, i))
        .collect()
}

// ---------------------------------------------------------------- board 目录

pub fn board_root(dir: &Path) -> PathBuf {
    dir.join("board")
}

const BAD_CHARS: &[char] = &['\\', '/', ':', '*', '?', '"', '<', '>', '|'];

pub fn folder_name(title: &str, index: usize) -> String {
    let mut name: String = title
        .trim()
        .chars()
        .map(|c| if BAD_CHARS.contains(&c) { '_' } else { c })
        .collect();
    name = name.trim_matches(|c| c == ' ' || c == '.').to_string();
    if name.is_empty() {
        window_label(index)
    } else {
        name
    }
}

/// 每块板该用的夹子名（重名时后面那块补 (2)）。
pub fn panel_folder_names(cfg: &Value) -> Vec<String> {
    let mut out = Vec::new();
    let mut taken: HashSet<String> = HashSet::new();
    if let Some(arr) = cfg.get("windows").and_then(Value::as_array) {
        for (index, win) in arr.iter().enumerate() {
            let title = win.get("title").and_then(Value::as_str).unwrap_or("");
            let base = folder_name(title, index);
            let mut want = base.clone();
            let mut n = 2;
            while taken.contains(&want.to_lowercase()) {
                want = format!("{} ({})", base, n);
                n += 1;
            }
            taken.insert(want.to_lowercase());
            out.push(want);
        }
    }
    out
}

/// 这块板自己的夹子：board 下面那个跟面板同名的文件夹。
pub fn panel_dir(dir: &Path, cfg: &Value, index: usize) -> PathBuf {
    let root = board_root(dir);
    let stored = windows(cfg)
        .get(index)
        .and_then(|w| w.get("board_folder"))
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    if !stored.is_empty() {
        return root.join(stored);
    }
    let names = panel_folder_names(cfg);
    if index < names.len() {
        root.join(&names[index])
    } else {
        root.join(folder_name(
            windows(cfg)
                .get(index)
                .and_then(|w| w.get("title"))
                .and_then(Value::as_str)
                .unwrap_or(""),
            index,
        ))
    }
}

/// 板子尺寸（逻辑像素），照 win_size()。
pub fn size(win: &Value) -> (f64, f64) {
    let icon = win.get("icon").and_then(Value::as_i64).unwrap_or(44) as f64;
    let cols = win.get("cols").and_then(Value::as_i64).unwrap_or(4) as f64;
    let rows = win.get("rows").and_then(Value::as_i64).unwrap_or(2) as f64;
    let gx = win.get("gap_x").and_then(Value::as_i64).unwrap_or(GAP) as f64;
    let gy = win.get("gap_y").and_then(Value::as_i64).unwrap_or(GAP) as f64;
    let cell_w = icon + 26.0;
    let cell_h = icon + 40.0;
    let mut width = PAD * 2.0 + cols * cell_w + (cols - 1.0) * gx;
    let mut height = PAD * 2.0 + rows * cell_h + (rows - 1.0) * gy;
    if win.get("title_bar").and_then(Value::as_bool).unwrap_or(true) {
        height += TITLE_H + 4.0;
    }
    width = width.max(1.0);
    (width.round(), height.round())
}

fn display_name(path: &str) -> String {
    if path.starts_with("::") {
        // 照原版 shell_display_name：内置表（此电脑 / 网络 / 控制面板…）优先，再读注册表
        if let Some(n) = crate::shellops::shell_display_name(path) {
            return n;
        }
        return path.trim_matches(':').to_string();
    }
    let p = Path::new(path);
    let base = p
        .file_stem()
        .map(|s| s.to_string_lossy().to_string())
        .or_else(|| p.file_name().map(|s| s.to_string_lossy().to_string()))
        .unwrap_or_else(|| path.to_string());
    base
}

fn is_shell(path: &str) -> bool {
    path.starts_with("::") || path.to_lowercase().starts_with("shell:")
}

// ---------------------------------------------------------------- moved.json

fn moved_path(dir: &Path) -> PathBuf {
    dir.join("moved.json")
}

pub fn load_moved(dir: &Path) -> serde_json::Map<String, Value> {
    let raw = std::fs::read_to_string(moved_path(dir)).unwrap_or_default();
    let v: Value = serde_json::from_str(&raw).unwrap_or_else(|_| json!({}));
    v.as_object().cloned().unwrap_or_default()
}

fn save_moved(dir: &Path, map: &serde_json::Map<String, Value>) {
    let txt = serde_json::to_string(&Value::Object(map.clone())).unwrap_or_else(|_| "{}".into());
    let _ = std::fs::write(moved_path(dir), txt);
}

fn note_moved(dir: &Path, newp: &str, old: &str) {
    let mut map = load_moved(dir);
    map.insert(newp.to_string(), json!(old));
    save_moved(dir, &map);
}

fn rekey_moved(dir: &Path, old: &str, new: &str) {
    let mut map = load_moved(dir);
    if let Some(v) = map.remove(old) {
        map.insert(new.to_string(), v);
        save_moved(dir, &map);
    }
}

fn take_moved(dir: &Path, path: &str) -> Option<String> {
    let mut map = load_moved(dir);
    let v = map.remove(path).and_then(|x| x.as_str().map(|s| s.to_string()));
    if v.is_some() {
        save_moved(dir, &map);
    }
    v
}

// ---------------------------------------------------------------- 落盘助手

fn with_config<T>(dir: &Path, f: impl FnOnce(&mut Value) -> T) -> T {
    let mut cfg = crate::config::load_config(dir);
    let out = f(&mut cfg);
    crate::config::save_config(dir, &cfg);
    out
}

/// 把规范化后的这块板写回 windows[index]，顺带把 board_folder 落定。
fn store_win(cfg: &mut Value, index: usize, win: &Value) {
    if !cfg.get("windows").map(Value::is_array).unwrap_or(false) {
        cfg["windows"] = json!([]);
    }
    let arr = cfg["windows"].as_array_mut().unwrap();
    while arr.len() <= index {
        arr.push(json!({}));
    }
    arr[index] = win.clone();
}

fn ensure_folder(dir: &Path, cfg: &mut Value, index: usize) -> PathBuf {
    let names = panel_folder_names(cfg);
    let want = names.get(index).cloned().unwrap_or_else(|| window_label(index));
    let mut win = windows(cfg)
        .get(index)
        .cloned()
        .unwrap_or_else(|| norm_win(&json!({}), index));
    let folder = panel_dir(dir, cfg, index);
    let _ = std::fs::create_dir_all(&folder);
    if win.get("board_folder").and_then(Value::as_str).unwrap_or("") != want {
        // 面板改名 → 夹子跟着改，条目路径一起改
        let old = win.get("board_folder").and_then(Value::as_str).unwrap_or("").to_string();
        let root = board_root(dir);
        let newp = root.join(&want);
        if !old.is_empty() && old != want {
            let oldp = root.join(&old);
            if oldp.is_dir() && !newp.exists() {
                let _ = std::fs::rename(&oldp, &newp);
                let head = lower(&oldp.to_string_lossy().to_string());
                if let Some(items) = win.get_mut("items").and_then(Value::as_array_mut) {
                    for it in items.iter_mut() {
                        let p = it.get("path").and_then(Value::as_str).unwrap_or("").to_string();
                        if lower(&p).starts_with(&head) {
                            let np = format!("{}{}", newp.to_string_lossy(), &p[oldp.to_string_lossy().len()..]);
                            rekey_moved(dir, &p, &np);
                            it["path"] = json!(np);
                        }
                    }
                }
            }
        }
        win["board_folder"] = json!(want);
        store_win(cfg, index, &win);
        let _ = std::fs::create_dir_all(&newp);
        return newp;
    }
    if !folder.exists() {
        let _ = std::fs::create_dir_all(&folder);
    }
    folder
}

/// 夹子里换个不重名的目标。
fn free_path(folder: &Path, base: &str) -> PathBuf {
    let p = Path::new(base);
    let stem = p.file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or_else(|| "项目".into());
    let ext = p.extension().map(|e| format!(".{}", e.to_string_lossy())).unwrap_or_default();
    let mut cand = folder.join(base);
    let mut n = 2;
    while cand.exists() {
        cand = folder.join(format!("{} ({}){}", stem, n, ext));
        n += 1;
    }
    cand
}

fn move_file(src: &Path, dst: &Path) -> bool {
    if std::fs::rename(src, dst).is_ok() {
        return true;
    }
    // 跨卷：复制再删
    let ok = if src.is_dir() {
        copy_dir(src, dst).is_ok()
    } else {
        std::fs::copy(src, dst).is_ok()
    };
    if ok {
        if src.is_dir() {
            let _ = std::fs::remove_dir_all(src);
        } else {
            let _ = std::fs::remove_file(src);
        }
        true
    } else {
        false
    }
}

fn copy_dir(src: &Path, dst: &Path) -> std::io::Result<()> {
    std::fs::create_dir_all(dst)?;
    for entry in std::fs::read_dir(src)? {
        let entry = entry?;
        let to = dst.join(entry.file_name());
        if entry.file_type()?.is_dir() {
            copy_dir(&entry.path(), &to)?;
        } else {
            std::fs::copy(entry.path(), &to)?;
        }
    }
    Ok(())
}

// ---------------------------------------------------------------- 对外：视图

pub fn view(dir: &Path, cfg: &Value, index: usize) -> Value {
    let win = windows(cfg)
        .get(index)
        .cloned()
        .unwrap_or_else(|| norm_win(&json!({}), index));
    let (w, h) = size(&win);
    let items: Vec<Value> = win["items"]
        .as_array()
        .map(|arr| {
            arr.iter()
                .map(|it| {
                    let path = it["path"].as_str().unwrap_or("").to_string();
                    let label = it["label"].as_str().unwrap_or("").to_string();
                    let name = if label.is_empty() { display_name(&path) } else { label.clone() };
                    json!({ "path": path, "label": label, "name": name })
                })
                .collect()
        })
        .unwrap_or_default();
    let skin = cfg.get("skin").and_then(Value::as_str).unwrap_or("dark");
    json!({
        "kind": "board",
        "index": index,
        "count": windows(cfg).len(),
        "title": win["title"],
        "cols": win["cols"],
        "rows": win["rows"],
        "icon": win["icon"],
        "gapX": win["gap_x"],
        "gapY": win["gap_y"],
        "opacity": win["opacity"],
        "titleBar": win["title_bar"],
        "locked": win["locked"],
        "visible": win["visible"],
        "folder": panel_dir(dir, cfg, index).to_string_lossy().to_string(),
        "x": win["x"],
        "y": win["y"],
        "width": w,
        "height": h,
        "skin": skin,
        "items": items,
        "emptyHint": "把快捷方式、文件、文件夹拖进来",
    })
}

pub fn open_view(dir: &Path, index: usize) -> Value {
    let mut cfg = crate::config::load_config(dir);
    let _ = ensure_folder(dir, &mut cfg, index);
    crate::config::save_config(dir, &cfg);
    view(dir, &cfg, index)
}

pub fn set_field(dir: &Path, index: usize, key: &str, value: Value) -> Value {
    with_config(dir, |cfg| {
        let mut win = windows(cfg)
            .get(index)
            .cloned()
            .unwrap_or_else(|| norm_win(&json!({}), index));
        match key {
            "title" => {
                let t = value.as_str().unwrap_or("").trim().chars().take(24).collect::<String>();
                if !t.is_empty() {
                    win["title"] = json!(t);
                }
            }
            "cols" => win["cols"] = json!(as_int(Some(&value), 4, COLS_MIN, COLS_MAX)),
            "rows" => win["rows"] = json!(as_int(Some(&value), 2, ROWS_MIN, ROWS_MAX)),
            "icon" => win["icon"] = json!(as_int(Some(&value), 44, ICON_MIN, ICON_MAX)),
            "gap_x" => win["gap_x"] = json!(as_int(Some(&value), GAP, GAP_MIN, GAP_MAX)),
            "gap_y" => win["gap_y"] = json!(as_int(Some(&value), GAP, GAP_MIN, GAP_MAX)),
            "opacity" => {
                let v = as_f64(Some(&value), 1.0, OPACITY_MIN, OPACITY_MAX);
                win["opacity"] = json!((v * 100.0).round() / 100.0);
            }
            "title_bar" => win["title_bar"] = json!(value.as_bool().unwrap_or(true)),
            "locked" => win["locked"] = json!(value.as_bool().unwrap_or(false)),
            "visible" => win["visible"] = json!(value.as_bool().unwrap_or(true)),
            "x" => win["x"] = json!(as_int(Some(&value), 0, -20000, 20000)),
            "y" => win["y"] = json!(as_int(Some(&value), 0, -20000, 20000)),
            _ => {}
        }
        store_win(cfg, index, &win);
        let _ = ensure_folder(dir, cfg, index);
        view(dir, cfg, index)
    })
}

// ---------------------------------------------------------------- 对外：增删

pub fn add(dir: &Path, index: usize, paths: &[String], mode: &str) -> Value {
    with_config(dir, |cfg| {
        let folder = ensure_folder(dir, cfg, index);
        let mut win = windows(cfg)
            .get(index)
            .cloned()
            .unwrap_or_else(|| norm_win(&json!({}), index));
        let mut have: HashSet<String> = win["items"]
            .as_array()
            .map(|a| a.iter().map(|i| normcase(i["path"].as_str().unwrap_or(""))).collect())
            .unwrap_or_default();
        let mut added: Vec<String> = Vec::new();
        for raw in paths {
            let p = raw.trim().to_string();
            if p.is_empty() {
                continue;
            }
            if !is_shell(&p) && !Path::new(&p).exists() {
                continue;
            }
            if p.starts_with(":::") {
                continue;
            }
            let staged = if is_shell(&p) {
                p.clone()
            } else if mode == "move" {
                let base = Path::new(&p)
                    .file_name()
                    .map(|s| s.to_string_lossy().to_string())
                    .unwrap_or_else(|| "项目".into());
                let dst = free_path(&folder, &base);
                if move_file(Path::new(&p), &dst) {
                    let d = dst.to_string_lossy().to_string();
                    note_moved(dir, &d, &p);
                    d
                } else {
                    p.clone()
                }
            } else {
                // 复制 = 原件不动，夹子里放一个指向它的快捷方式
                let stem = Path::new(&p)
                    .file_stem()
                    .map(|s| s.to_string_lossy().to_string())
                    .unwrap_or_else(|| "项目".into());
                let mut lnk = folder.join(format!("{}.lnk", crate::shellops::sanitize(&stem)));
                if lnk.exists() {
                    lnk = crate::shellops::free_lnk_path(&folder, &crate::shellops::sanitize(&stem));
                }
                if crate::shellops::make_lnk(&p, &lnk, None) {
                    lnk.to_string_lossy().to_string()
                } else {
                    p.clone()
                }
            };
            if have.insert(normcase(&staged)) {
                if let Some(arr) = win.get_mut("items").and_then(Value::as_array_mut) {
                    arr.push(json!({ "path": staged.clone(), "label": "" }));
                } else {
                    win["items"] = json!([{ "path": staged.clone(), "label": "" }]);
                }
                // 桌面虚拟项：照原版 copy 留桌面图标、move 收起来（延迟 700ms 等登记落地）
                if is_shell(&staged) {
                    let clsid = staged.trim_start_matches("::").to_string();
                    let want = mode == "copy";
                    std::thread::spawn(move || {
                        std::thread::sleep(std::time::Duration::from_millis(700));
                        crate::shellops::set_desk_icon(&clsid, want);
                    });
                }
                added.push(staged);
            }
        }
        // 格子不够自动加行（行满再加列），免得拖进来的东西看不见
        let count = win["items"].as_array().map(|a| a.len()).unwrap_or(0) as i64;
        let mut cols = win["cols"].as_i64().unwrap_or(4);
        let mut rows = win["rows"].as_i64().unwrap_or(2);
        while cols * rows < count {
            if rows < ROWS_MAX {
                rows += 1;
            } else if cols < COLS_MAX {
                cols += 1;
            } else {
                break;
            }
        }
        win["cols"] = json!(cols);
        win["rows"] = json!(rows);
        store_win(cfg, index, &win);
        json!({ "added": added, "view": view(dir, cfg, index) })
    })
}

pub fn remove(dir: &Path, index: usize, paths: &[String]) -> Value {
    with_config(dir, |cfg| {
        let folder = panel_dir(dir, cfg, index);
        let head = lower(&folder.to_string_lossy().to_string());
        let mut win = windows(cfg)
            .get(index)
            .cloned()
            .unwrap_or_else(|| norm_win(&json!({}), index));
        let drop: HashSet<String> = paths.iter().map(|p| normcase(p)).collect();
        let mut kept: Vec<Value> = Vec::new();
        let mut gone = 0usize;
        if let Some(arr) = win.get("items").and_then(Value::as_array) {
            for it in arr {
                let p = it["path"].as_str().unwrap_or("").to_string();
                if !drop.contains(&normcase(&p)) {
                    kept.push(it.clone());
                    continue;
                }
                gone += 1;
                // 搬进来的（记着来路）先搬回原位
                if let Some(origin) = take_moved(dir, &p) {
                    let dst = Path::new(&origin);
                    if dst.exists() {
                        let _ = shellops_recycle(&p);
                    } else {
                        if let Some(parent) = dst.parent() {
                            let _ = std::fs::create_dir_all(parent);
                        }
                        let mut target = dst.to_path_buf();
                        if target.exists() {
                            let folder2 = dst.parent().unwrap_or(Path::new("."));
                            let base = dst.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_default();
                            target = free_path(folder2, &base);
                        }
                        if move_file(Path::new(&p), &target) {
                            continue;
                        }
                        let _ = shellops_recycle(&p);
                    }
                    continue;
                }
                // 自己夹子里的副本（复制来的 .lnk）回收，原件不动
                if lower(&p).starts_with(&head) {
                    let _ = shellops_recycle(&p);
                }
            }
        }
        win["items"] = json!(kept);
        store_win(cfg, index, &win);
        json!({ "removed": gone, "view": view(dir, cfg, index) })
    })
}

fn shellops_recycle(p: &str) -> bool {
    crate::shellops::recycle(p)
}

pub fn rename(dir: &Path, index: usize, path: &str, name: &str) -> Value {
    with_config(dir, |cfg| {
        let mut win = windows(cfg)
            .get(index)
            .cloned()
            .unwrap_or_else(|| norm_win(&json!({}), index));
        if let Some(arr) = win.get_mut("items").and_then(Value::as_array_mut) {
            for it in arr.iter_mut() {
                if normcase(it["path"].as_str().unwrap_or("")) == normcase(path) {
                    it["label"] = json!(name.trim().chars().take(48).collect::<String>());
                }
            }
        }
        store_win(cfg, index, &win);
        view(dir, cfg, index)
    })
}

/// 右键「清理 board 里没用的东西」（原版 `sweep_board`）：
/// 每块板的夹子里，凡是没被任何一块板的 items 引用、也不是 moved.json 里记着的搬家副本，
/// 统统一键收进回收站（能还原）。返回清掉的那些路径。
pub fn sweep(dir: &Path, cfg: &Value) -> Vec<String> {
    let mut used: HashSet<String> = HashSet::new();
    let wins = windows(cfg);
    for win in &wins {
        if let Some(items) = win.get("items").and_then(Value::as_array) {
            for it in items {
                if let Some(p) = it.get("path").and_then(Value::as_str) {
                    used.insert(normcase(p));
                }
            }
        }
    }
    for (k, _) in load_moved(dir).iter() {
        used.insert(normcase(k));
    }
    let mut gone = Vec::new();
    for (index, _) in wins.iter().enumerate() {
        let folder = panel_dir(dir, cfg, index);
        let Ok(rd) = std::fs::read_dir(&folder) else {
            continue;
        };
        for ent in rd.flatten() {
            let p = ent.path();
            let ps = p.to_string_lossy().to_string();
            if used.contains(&normcase(&ps)) {
                continue;
            }
            // 目录不动：可能是「移动」搬进来的原件，删了就是丢数据
            if ent.metadata().map(|m| m.is_dir()).unwrap_or(true) {
                continue;
            }
            if shellops_recycle(&ps) {
                gone.push(ps);
            }
        }
    }
    gone
}

pub fn save_pos(dir: &Path, index: usize, x: i64, y: i64) -> bool {
    with_config(dir, |cfg| {
        let mut win = windows(cfg)
            .get(index)
            .cloned()
            .unwrap_or_else(|| norm_win(&json!({}), index));
        win["x"] = json!(x.clamp(-20000, 20000));
        win["y"] = json!(y.clamp(-20000, 20000));
        store_win(cfg, index, &win);
        true
    })
}

/// 新建一块空白板：标题按序号取，摆在已有的右下一点，别叠在一起（照 new_window）。
pub fn add_panel(dir: &Path) -> Value {
    with_config(dir, |cfg| {
        let n = windows(cfg).len().min(MAX_WINDOWS.saturating_sub(1));
        let mut win = norm_win(&json!({}), n);
        win["title"] = json!(window_label(n));
        let step = 36i64;
        win["x"] = json!(120 + step * n as i64);
        win["y"] = json!(120 + step * n as i64);
        if !cfg.get("windows").map(Value::is_array).unwrap_or(false) {
            cfg["windows"] = json!([]);
        }
        if let Some(arr) = cfg["windows"].as_array_mut() {
            if arr.len() < MAX_WINDOWS {
                arr.push(win.clone());
            }
        }
        store_win(cfg, n, &win);
        let _ = ensure_folder(dir, cfg, n);
        json!({ "index": n, "view": view(dir, cfg, n) })
    })
}

/// 删掉一块板：夹子里自己的东西回收，搬到别处的搬回原位。
pub fn remove_panel(dir: &Path, index: usize) -> Value {
    with_config(dir, |cfg| {
        let folder = panel_dir(dir, cfg, index);
        let mut wins = windows(cfg);
        if index < wins.len() {
            let win = wins.remove(index);
            restore_items(dir, &win, &folder);
            cfg["windows"] = json!(wins);
            let _ = std::fs::remove_dir_all(&folder);
        }
        view(dir, cfg, 0)
    })
}

fn restore_items(dir: &Path, win: &Value, folder: &Path) {
    let head = lower(&folder.to_string_lossy().to_string());
    if let Some(arr) = win.get("items").and_then(Value::as_array) {
        for it in arr {
            let p = it["path"].as_str().unwrap_or("").to_string();
            if p.is_empty() {
                continue;
            }
            if let Some(origin) = take_moved(dir, &p) {
                let dst = Path::new(&origin);
                if !dst.exists() {
                    let _ = move_file(Path::new(&p), dst);
                }
            } else if lower(&p).starts_with(&head) {
                let _ = crate::shellops::recycle(&p);
            }
        }
    }
}
