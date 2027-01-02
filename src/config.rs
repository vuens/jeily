//! 配置层：与 Python 版 `desk_config.py` 的文件格式一字不差。
//!
//! `deskbook.dat` = `"JYL1"` + zlib(json) XOR SHA256-CTR 流。
//! Rust 版必须先能原样读、原样写这份文件，老用户的配置才能直接用。

use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

/// 对外用的名字一律英文（托盘提示、窗口标题、右键菜单、配置页文案都拿它）；
/// 中文名「捷易理」只在帮助页里当译名出现。
pub const APP_NAME: &str = "Jeily";
pub const APP_NAME_CN: &str = "捷易理";
pub const APP_VERSION: &str = "2.0.0";
pub const APP_BUILD: &str = "2027-01-01";
pub const CONFIG_NAME: &str = "deskbook.dat";
pub const MAGIC: &[u8; 4] = b"JYL1";
pub const MAX_PANELS: usize = 6;
const KEY_SEED: &[u8] = b"Jeily|deskbook|v1|a3f19c74e5b2|Qw8sKd2LmZ";

/// 默认值与 Python 版 `DEFAULTS` 对齐（键、顺序、值都一样）。
pub fn defaults() -> Map<String, Value> {
    let mut m = Map::new();
    m.insert("items".into(), Value::Null);
    m.insert("dock".into(), json!([]));
    m.insert("hidden".into(), json!([]));
    m.insert("names".into(), json!({}));
    m.insert("offsets".into(), json!({}));
    m.insert("extra".into(), json!([]));
    m.insert("order".into(), json!([]));
    m.insert("pages".into(), json!(0));
    m.insert("page_titles".into(), json!({}));
    m.insert("cols".into(), json!(7));
    m.insert("rows".into(), json!(3));
    m.insert("icon_size".into(), json!(31));
    m.insert("view".into(), json!("medium"));
    m.insert("dock_icon".into(), json!(30));
    m.insert("dock_gap".into(), json!(10));
    m.insert("gap_x".into(), json!(6));
    m.insert("gap_y".into(), json!(6));
    m.insert("skin".into(), json!("dark"));
    m.insert("opacity".into(), json!(0.94));
    m.insert("auto_arrange".into(), json!(true));
    m.insert("align_grid".into(), json!(true));
    m.insert("no_arrow".into(), json!(true));
    m.insert("hotkey".into(), json!("Ctrl+Alt+D"));
    m.insert("taskbar".into(), json!(false));
    m.insert("taskbar_place".into(), json!("tray_left"));
    m.insert("pin_size".into(), json!(0));
    m.insert("pin_offset".into(), json!(0));
    m.insert("pin_icon".into(), json!(""));
    m.insert("pin_icon_dir".into(), json!(""));
    m.insert("pins".into(), json!([]));
    m.insert("windows".into(), json!([]));
    m
}

// ---------------------------------------------------------------- 加解密

fn keystream(size: usize) -> Vec<u8> {
    let key = Sha256::digest(KEY_SEED);
    let mut out: Vec<u8> = Vec::with_capacity(size + 32);
    let mut counter: u32 = 0;
    while out.len() < size {
        let mut h = Sha256::new();
        h.update(key);
        h.update(counter.to_le_bytes());
        out.extend_from_slice(&h.finalize());
        counter = counter.wrapping_add(1);
    }
    out.truncate(size);
    out
}

pub fn pack_config(data: &Value) -> Vec<u8> {
    let raw = serde_json::to_vec(data).unwrap_or_else(|_| b"{}".to_vec());
    let mut enc = flate2::write::ZlibEncoder::new(Vec::new(), flate2::Compression::best());
    use std::io::Write;
    let _ = enc.write_all(&raw);
    let body = enc.finish().unwrap_or_default();
    let stream = keystream(body.len());
    let mut out = Vec::with_capacity(body.len() + 4);
    out.extend_from_slice(MAGIC);
    out.extend(body.iter().zip(stream.iter()).map(|(a, b)| a ^ b));
    out
}

pub fn unpack_config(blob: &[u8]) -> Option<Value> {
    if blob.len() <= 4 || &blob[..4] != MAGIC {
        return None;
    }
    let body = &blob[4..];
    let stream = keystream(body.len());
    let plain: Vec<u8> = body.iter().zip(stream.iter()).map(|(a, b)| a ^ b).collect();
    let mut dec = flate2::read::ZlibDecoder::new(&plain[..]);
    let mut raw = Vec::new();
    use std::io::Read;
    dec.read_to_end(&mut raw).ok()?;
    serde_json::from_slice::<Value>(&raw).ok()
}

// ---------------------------------------------------------------- 目录

fn writable(dir: &Path) -> bool {
    if std::fs::create_dir_all(dir).is_err() {
        return false;
    }
    let probe = dir.join(".write_probe");
    let ok = std::fs::write(&probe, b"1").is_ok();
    let _ = std::fs::remove_file(probe);
    ok
}

/// 数据目录：`JEILY_DATA` 优先（自检用），否则 exe 所在目录，写不进去退回 %APPDATA%\Jeily。
pub fn data_dir() -> PathBuf {
    for name in ["JEILY_DATA", "JIEYILI_DATA"] {
        if let Ok(v) = std::env::var(name) {
            let v = v.trim().to_string();
            if !v.is_empty() {
                let p = PathBuf::from(v);
                let _ = std::fs::create_dir_all(&p);
                return p;
            }
        }
    }
    let exe = std::env::current_exe().unwrap_or_else(|_| PathBuf::from("."));
    let dir = exe.parent().map(Path::to_path_buf).unwrap_or_else(|| PathBuf::from("."));
    if writable(&dir) {
        return dir;
    }
    let base = std::env::var("APPDATA").unwrap_or_default();
    let alt = PathBuf::from(base).join("Jeily");
    if writable(&alt) {
        return alt;
    }
    dir
}

pub fn config_path(dir: &Path) -> PathBuf {
    dir.join(CONFIG_NAME)
}

pub fn shortcut_dir(dir: &Path) -> PathBuf {
    let p = dir.join("shortcuts");
    let _ = std::fs::create_dir_all(&p);
    p
}

pub fn panel_shortcut_dir(dir: &Path, index: usize) -> PathBuf {
    if index == 0 {
        return shortcut_dir(dir);
    }
    let p = dir.join("shortcuts").join(format!("副本{}", index));
    let _ = std::fs::create_dir_all(&p);
    p
}

pub fn panel_path(dir: &Path, index: usize) -> PathBuf {
    dir.join("panels").join(format!("panel{}.dat", index))
}

/// 读一份配置：先读主文件，坏了退回 `.bak`；都没有就给默认值。
pub fn read_config_file(path: &Path) -> Option<Value> {
    let blob = std::fs::read(path).ok()?;
    unpack_config(&blob)
}

pub fn load_config(dir: &Path) -> Value {
    let path = config_path(dir);
    let mut data = read_config_file(&path);
    if data.is_none() {
        let bak = PathBuf::from(format!("{}.bak", path.display()));
        data = read_config_file(&bak);
    }
    let mut cfg = match data {
        Some(Value::Object(m)) => Value::Object(m),
        _ => Value::Object(Map::new()),
    };
    merge_defaults(&mut cfg);
    cfg
}

pub fn merge_defaults(cfg: &mut Value) {
    if let Value::Object(map) = cfg {
        for (k, v) in defaults() {
            map.entry(k).or_insert(v);
        }
        let need_pos = !matches!(map.get("win_pos"), Some(Value::Array(_)));
        if need_pos {
            map.insert("win_pos".into(), Value::Null);
        }
    }
}

/// 原子写：临时文件 + rename，老内容留一份 `.bak`（同样加密）。
pub fn save_config(dir: &Path, cfg: &Value) {
    write_config_file(&config_path(dir), cfg);
}

pub fn write_config_file(path: &Path, cfg: &Value) {
    let blob = pack_config(cfg);
    let tmp = PathBuf::from(format!("{}.tmp", path.display()));
    let bak = PathBuf::from(format!("{}.bak", path.display()));
    if std::fs::write(&tmp, &blob).is_ok() {
        if path.exists() {
            if let Ok(old) = std::fs::read(path) {
                let _ = std::fs::write(&bak, old);
            }
        }
        let _ = std::fs::rename(&tmp, path);
    } else {
        let _ = std::fs::write(path, &blob);
    }
}

pub fn load_panel(dir: &Path, index: usize) -> Value {
    let mut cfg = read_config_file(&panel_path(dir, index))
        .filter(|v| v.is_object())
        .unwrap_or_else(|| Value::Object(Map::new()));
    merge_defaults(&mut cfg);
    cfg
}

pub fn save_panel(dir: &Path, index: usize, cfg: &Value) {
    let path = panel_path(dir, index);
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    write_config_file(&path, cfg);
}

/// 面板尺寸表（与 Python `DESK_VIEWS` 一致）：(格宽, 格高, 图标边长)
pub fn view_metrics(view: &str) -> (i64, i64, i64) {
    match view {
        "large" => (116, 108, 56),
        "small" => (78, 80, 32),
        _ => (94, 92, 42),
    }
}

pub fn bool_of(cfg: &Value, key: &str, fallback: bool) -> bool {
    cfg.get(key).and_then(Value::as_bool).unwrap_or(fallback)
}

pub fn int_of(cfg: &Value, key: &str, fallback: i64) -> i64 {
    cfg.get(key).and_then(Value::as_i64).unwrap_or(fallback)
}

pub fn str_of(cfg: &Value, key: &str, fallback: &str) -> String {
    cfg.get(key)
        .and_then(Value::as_str)
        .unwrap_or(fallback)
        .to_string()
}

pub fn version_text() -> String {
    format!("v{}（{}）", APP_VERSION, APP_BUILD)
}
