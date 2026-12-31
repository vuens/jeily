//! 副本面板的落地文件：`panels\panelN.dat` + `shortcuts\副本N`（照 `desk_config.py` 抄）。
//!
//! 第 0 块是主面板（`deskbook.dat`），不在这里；这里只管 1..=5 的副本。
//! 新副本第一次建起来只从主面板借外观，不借图标/分页/底排——那些是各面板自己的内容。

use std::path::Path;

use serde_json::{json, Map, Value};

use crate::config;
use crate::shellops;

/// 建新副本时从主面板借的外观键（跟 Python `PANEL_BORROW` 一致）。
pub const PANEL_BORROW: [&str; 13] = [
    "skin",
    "opacity",
    "view",
    "icon_size",
    "cols",
    "rows",
    "gap_x",
    "gap_y",
    "dock_icon",
    "dock_gap",
    "no_arrow",
    "align_grid",
    "auto_arrange",
];

/// 读一块副本面板：文件不在就借主面板的外观、空白开局。
pub fn load(dir: &Path, index: usize, base: &Value) -> Value {
    let mut data = config::read_config_file(&config::panel_path(dir, index))
        .filter(Value::is_object)
        .unwrap_or_else(|| {
            let mut m = Map::new();
            for key in PANEL_BORROW {
                if let Some(v) = base.get(key) {
                    m.insert(key.to_string(), v.clone());
                }
            }
            m.insert("items".into(), json!([]));
            m.insert("dock".into(), json!([]));
            m.insert("pages".into(), json!(1));
            m.insert("page_titles".into(), json!({}));
            Value::Object(m)
        });
    config::merge_defaults(&mut data);
    if !data.get("items").map(Value::is_array).unwrap_or(false) {
        data["items"] = json!([]);
    }
    data
}

/// 把一块副本面板的配置落盘（第一次建副本时就是这一步让它真的存在）。
pub fn save(dir: &Path, index: usize, cfg: &Value) {
    config::save_panel(dir, index, cfg);
}

/// 删掉一块副本面板的配置（连 `.bak` 一起丢回收站，能捞回）。
pub fn drop_panel(dir: &Path, index: usize) {
    if index == 0 {
        return;
    }
    let path = config::panel_path(dir, index);
    for suffix in ["", ".bak"] {
        let p = format!("{}{}", path.display(), suffix);
        if Path::new(&p).is_file() {
            if !shellops::recycle(&p) {
                let _ = std::fs::remove_file(&p);
            }
        }
    }
}

fn recycle_dir(path: &Path) {
    if !path.exists() {
        return;
    }
    if !shellops::recycle(&path.to_string_lossy()) {
        let _ = std::fs::remove_dir_all(path);
    }
}

fn copy_dir_all(src: &Path, dst: &Path) -> std::io::Result<()> {
    std::fs::create_dir_all(dst)?;
    for entry in std::fs::read_dir(src)? {
        let entry = entry?;
        let from = entry.path();
        let to = dst.join(entry.file_name());
        if entry.file_type()?.is_dir() {
            copy_dir_all(&from, &to)?;
        } else {
            std::fs::copy(&from, &to)?;
        }
    }
    Ok(())
}

/// 删掉第 `deleted` 块副本之后，把后面的整块往前挪一位：`panelN.dat` 与 `shortcuts\副本N` 一起挪，
/// 不然「第几枚小方块」对应的内容就串了。挪完最后一份空出来，由调用方 `drop_panel(MAX-1)` 收尾。
pub fn shift_panels(dir: &Path, deleted: usize) {
    if deleted == 0 {
        return;
    }
    for index in deleted..config::MAX_PANELS - 1 {
        let src = config::panel_path(dir, index + 1);
        let dst = config::panel_path(dir, index);
        for suffix in ["", ".bak"] {
            let s = format!("{}{}", src.display(), suffix);
            let d = format!("{}{}", dst.display(), suffix);
            if Path::new(&s).is_file() {
                if let Some(parent) = Path::new(&d).parent() {
                    let _ = std::fs::create_dir_all(parent);
                }
                let _ = std::fs::rename(&s, &d);
            } else if Path::new(&d).is_file() {
                let _ = std::fs::remove_file(&d);
            }
        }
    }
    let root = dir.join("shortcuts");
    for index in deleted..config::MAX_PANELS - 1 {
        let src = root.join(format!("副本{}", index + 1));
        let dst = root.join(format!("副本{}", index));
        if src.exists() {
            if dst.exists() {
                recycle_dir(&dst);
            }
            let _ = copy_dir_all(&src, &dst);
            recycle_dir(&src);
        } else if dst.exists() {
            recycle_dir(&dst);
        }
    }
}

/// 删掉一枚副本的落地物：它那块面板 + `shortcuts\副本N`（都进回收站）。
pub fn remove_copy_assets(dir: &Path, index: usize) {
    if index == 0 {
        return;
    }
    drop_panel(dir, index);
    recycle_dir(&dir.join("shortcuts").join(format!("副本{}", index)));
}
