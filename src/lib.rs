//! 捷易理 Rust 版的核心：配置 + 主面板的条目编排（不含窗口/托盘那层）。
//!
//! 条目的语义跟 Python 版一致：`items` 里存的是路径（主面板通常是 `shortcuts\*.lnk`），
//! 页号存在 `item_pages`（键是小写路径），自定义名在 `names`，自定义图标在 `icons`。

pub mod board;
pub mod config;
pub mod dialogs;
pub mod dnd;
pub mod icons;
pub mod service;
pub mod panels;
pub mod pins;
pub mod selftest;
pub mod shell_menu;
pub mod shellops;
pub mod taskbar_pin;

use std::collections::HashSet;
use std::path::{Path, PathBuf};

/// 拉控制台小程序（reg / sc.exe …）时一律带 CREATE_NO_WINDOW：
/// 不带的话启动那一刻会有一个黑框闪一下（用户看到的就是「命令行窗口一闪而过」）。
pub fn no_window(cmd: &mut std::process::Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let _ = cmd;
}

/// 静默跑一个外部命令，返回是否成功（拿不到输出，看退出码）。
pub fn run_quiet(program: &str, args: &[&str]) -> bool {
    let mut cmd = std::process::Command::new(program);
    cmd.args(args);
    no_window(&mut cmd);
    matches!(cmd.output(), Ok(o) if o.status.success())
}

use serde_json::{json, Map, Value};

use crate::config as cfgmod;

pub struct Book {
    pub dir: PathBuf,
    pub panel: usize,
    pub data: Value,
}

fn lower(p: &str) -> String {
    p.to_lowercase()
}

impl Book {
    pub fn open(dir: PathBuf, panel: usize) -> Self {
        let data = if panel == 0 {
            cfgmod::load_config(&dir)
        } else {
            let base = cfgmod::load_config(&dir);
            crate::panels::load(&dir, panel, &base)
        };
        let mut book = Book { dir, panel, data };
        book.ensure_items();
        book
    }

    pub fn shortcuts_home(&self) -> PathBuf {
        cfgmod::panel_shortcut_dir(&self.dir, self.panel)
    }

    /// 第一次用（`items` 还是 null）就先落一个空列表：Rust 版不做「自动把桌面收进来」，
    /// 那一步留着体感差异太大，宁可空着让用户自己拖。
    fn ensure_items(&mut self) {
        let empty = self.data.get("items").map(Value::is_null).unwrap_or(true);
        if empty {
            self.data["items"] = json!([]);
        }
        for key in ["dock", "hidden", "names", "icons", "item_pages", "offsets"] {
            if !self.data.get(key).map(Value::is_object).unwrap_or(false)
                && matches!(key, "names" | "icons" | "item_pages" | "offsets")
            {
                self.data[key] = json!({});
            }
        }
        if !self.data.get("dock").map(Value::is_array).unwrap_or(false) {
            self.data["dock"] = json!([]);
        }
    }

    pub fn items(&self) -> Vec<String> {
        self.data
            .get("items")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(Value::as_str)
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or_default()
    }

    pub fn dock(&self) -> Vec<String> {
        self.data
            .get("dock")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(Value::as_str)
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or_default()
    }

    pub fn cols(&self) -> i64 {
        // 上限按屏幕可用区算（`max_grid`）；60 只是兜底，别把老配置里的大值截掉
        cfgmod::int_of(&self.data, "cols", 7).clamp(1, 60)
    }

    pub fn rows(&self) -> i64 {
        cfgmod::int_of(&self.data, "rows", 3).clamp(1, 40)
    }

    pub fn per_page(&self) -> usize {
        (self.cols() * self.rows()).max(1) as usize
    }

    pub fn icon_size(&self) -> i64 {
        let raw = cfgmod::int_of(&self.data, "icon_size", 0);
        let base = if raw <= 0 {
            cfgmod::view_metrics(&cfgmod::str_of(&self.data, "view", "medium")).2
        } else {
            raw
        };
        base.clamp(20, 80)
    }

    pub fn dock_icon_size(&self) -> i64 {
        let raw = cfgmod::int_of(&self.data, "dock_icon", 0);
        if raw <= 0 {
            self.icon_size()
        } else {
            raw.clamp(20, 80)
        }
    }

    fn page_titles_len(&self) -> usize {
        self.page_titles().len().max(1)
    }

    pub fn dock_gap(&self) -> i64 {
        let raw = cfgmod::int_of(&self.data, "dock_gap", -1);
        if raw < 0 {
            cfgmod::int_of(&self.data, "gap_x", 6).clamp(0, 30)
        } else {
            raw.clamp(0, 60)
        }
    }

    pub fn page_titles(&self) -> Vec<String> {
        let count = self.page_count();
        (0..count)
            .map(|i| {
                let custom = self
                    .data
                    .get("page_titles")
                    .and_then(|v| v.get(i.to_string()))
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .trim()
                    .to_string();
                if custom.is_empty() {
                    if i == 0 {
                        cfgmod::APP_NAME.to_string()
                    } else {
                        format!("第 {} 页", i + 1)
                    }
                } else {
                    custom
                }
            })
            .collect()
    }

    pub fn page_count(&self) -> usize {
        let pages = cfgmod::int_of(&self.data, "pages", 0).max(1) as usize;
        let per = self.per_page();
        let need = self.items().len().div_ceil(per).max(1);
        pages.max(need)
    }

    fn page_map(&self) -> Map<String, Value> {
        self.data
            .get("item_pages")
            .and_then(Value::as_object)
            .cloned()
            .unwrap_or_default()
    }

    /// 条目所在页：先看 `item_pages`，没记过就按「装满一页再翻页」还原。
    pub fn page_of(&self, path: &str) -> usize {
        let key = lower(path);
        if let Some(v) = self.page_map().get(&key).and_then(Value::as_i64) {
            return v.max(0) as usize;
        }
        self.items()
            .iter()
            .position(|p| lower(p) == key)
            .map(|i| i / self.per_page())
            .unwrap_or(0)
    }

    pub fn set_page(&mut self, path: &str, page: usize) {
        let key = lower(path);
        if !self.data.get("item_pages").map(Value::is_object).unwrap_or(false) {
            self.data["item_pages"] = json!({});
        }
        self.data["item_pages"][key] = json!(page);
        // 搬页之后原来的格位就不作数了，不然两颗图标会叠在一格里
        if let Some(map) = self.data.get_mut("offsets").and_then(Value::as_object_mut) {
            map.remove(path);
            map.remove(&lower(path));
        }
    }

    pub fn name_of(&self, path: &str) -> String {
        let custom = self
            .data
            .get("names")
            .and_then(|v| v.get(path))
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        if !custom.is_empty() {
            return custom;
        }
        // 壳项（::{CLSID}）：照原版 shell_display_name —— 内置表优先，再读 CLSID 键默认值，
        // 别把 `::{26EE0668-…}` 这种原始串当名字显示出去。
        if let Some(n) = crate::shellops::shell_display_name(path) {
            return n;
        }
        Path::new(path)
            .file_stem()
            .map(|s| s.to_string_lossy().to_string())
            .unwrap_or_else(|| path.to_string())
    }

    /// 前端要的一整份视图。
    ///
    /// 照 PyQt 版 `_load_items()` 的 `_here()`：**壳项（::{CLSID}）或文件还在**才进列表。
    /// 已经不在本机上的条目直接不显示（也不给占位的空灰块），页号按过滤后的顺序还原
    /// —— 原版 `_load_page_map()` 的 alive 集合也是从过滤后的 `self._items` 来的。
    pub fn view(&self) -> Value {
        let per = self.per_page().max(1);
        let page_map = self.page_map();
        let alive: Vec<String> = self
            .items()
            .into_iter()
            .filter(|p| p.starts_with("::") || Path::new(p).exists())
            .collect();
        let items: Vec<Value> = alive
            .iter()
            .enumerate()
            .map(|(i, p)| {
                let page = page_map
                    .get(&lower(p))
                    .and_then(Value::as_i64)
                    .map(|v| v.max(0) as usize)
                    .unwrap_or(i / per);
                json!({
                    "path": p,
                    "name": self.name_of(p),
                    "page": page,
                    "exists": true,
                    "icon": self.data.get("icons").and_then(|v| v.get(p)).and_then(Value::as_str).unwrap_or(""),
                })
            })
            .collect();
        let dock: Vec<Value> = self
            .dock()
            .into_iter()
            .filter(|p| p.starts_with("::") || Path::new(p).exists())
            .map(|p| {
                json!({
                    "path": p,
                    "name": self.name_of(&p),
                    "exists": true,
                    "icon": self.data.get("icons").and_then(|v| v.get(&p)).and_then(Value::as_str).unwrap_or(""),
                })
            })
            .collect();

        let (vw, vh, _vicon) = cfgmod::view_metrics(&cfgmod::str_of(&self.data, "view", "medium"));
        let icon = self.icon_size();
        let cell_w = (icon + 44).max(68);
        let cell_h = icon + 46;
        let _ = (vw, vh);

        json!({
            "version": format!("v{}", cfgmod::APP_VERSION),
            "build": cfgmod::APP_BUILD,
            "versionText": cfgmod::version_text(),
            "panel": self.panel,
            "items": items,
            "dock": dock,
            "hiddenCount": self
                .data
                .get("hidden")
                .and_then(Value::as_array)
                .map(|a| a.len())
                .unwrap_or(0),
            "pages": self.page_count(),
            "titles": self.page_titles(),
            "layout": {
                "cols": self.cols(),
                "rows": self.rows(),
                "iconSize": icon,
                "dockIcon": self.dock_icon_size(),
                "gapX": cfgmod::int_of(&self.data, "gap_x", 6).clamp(0, 30),
                "gapY": cfgmod::int_of(&self.data, "gap_y", 6).clamp(0, 30),
                "dockGap": self.dock_gap(),
                "skin": cfgmod::str_of(&self.data, "skin", "dark"),
                "opacity": self
                    .data
                    .get("opacity")
                    .and_then(Value::as_f64)
                    .unwrap_or(0.94)
                    .clamp(0.0, 1.0),
                "view": cfgmod::str_of(&self.data, "view", "medium"),
                "noArrow": cfgmod::bool_of(&self.data, "no_arrow", true),
                "autoArrange": cfgmod::bool_of(&self.data, "auto_arrange", true),
                "alignGrid": cfgmod::bool_of(&self.data, "align_grid", true),
            },
            "metrics": {
                "cellW": cell_w,
                "cellH": cell_h,
                "dockCell": self.dock_icon_size() + 6,
            },
        })
    }

    /// 面板窗口该多大（逻辑像素）：格子区 + 标题/页签/底排/提示那点固定开销。
    /// 面板窗口尺寸，逐项照搬 PyQt 版 `_calc_window_size()`：
    /// 窗口 = 24 外边距 + 2×卡片 1px 边框 + 内衬(14+14 / 8+12) + 顶栏 26
    ///        + 间距 8×(块数-1) + 页面 + 页码点 14 + 底排 47
    pub fn panel_size(&self) -> (f64, f64) {
        self.panel_size_for(self.cols() as i64, self.rows() as i64)
    }

    /// 给指定行列算窗口该多大（拖边改行列的虚线预览要用，松手前后必须一模一样）
    pub fn panel_size_for(&self, cols: i64, rows: i64) -> (f64, f64) {
        let icon = self.icon_size() as f64;
        let cell_w = (icon + 44.0).max(68.0);
        let cell_h = icon + 46.0;
        let gx = cfgmod::int_of(&self.data, "gap_x", 6).clamp(0, 30) as f64;
        let gy = cfgmod::int_of(&self.data, "gap_y", 6).clamp(0, 30) as f64;
        let cols = cols.max(1) as f64;
        let rows = rows.max(1) as f64;
        let page_w = cols * cell_w + (cols - 1.0) * gx;
        let page_h = rows * cell_h + (rows - 1.0) * gy;

        // 底排：格子 = 图标 + 6，底 = 格子 + 10（再往外 5px），高度固定 47
        let dock_icon = self.dock_icon_size() as f64;
        let dock_cell = dock_icon + 6.0;
        let dock_h = dock_cell + 10.0;
        let dock_gap = self.dock_gap() as f64;
        let dock_w = (cols * dock_cell + (cols - 1.0).max(0.0) * dock_gap).max(page_w);

        let head_h = 26.0;
        let dots_h = if self.page_titles_len() > 1 { 14.0 } else { 0.0 };
        let blocks = 2.0 + if dots_h > 0.0 { 1.0 } else { 0.0 } + 1.0; // 顶栏 / 页面 / 点 / 底排
        let gaps = 8.0 * (blocks - 1.0);

        let content_w = page_w.max(dock_w).max(head_h * 12.0);
        let width = 24.0 + 2.0 + 28.0 + content_w;
        let height = 24.0 + 2.0 + 20.0 + head_h + gaps + page_h + dots_h + dock_h;
        (width, height)
    }

    /// 一个格子的步长（格宽 + 列距 / 格高 + 行距），拖边改行列时按它换算
    pub fn grid_step(&self) -> (f64, f64) {
        let icon = self.icon_size() as f64;
        let cell_w = (icon + 44.0).max(68.0);
        let cell_h = icon + 46.0;
        let gx = cfgmod::int_of(&self.data, "gap_x", 6).clamp(0, 30) as f64;
        let gy = cfgmod::int_of(&self.data, "gap_y", 6).clamp(0, 30) as f64;
        ((cell_w + gx).max(8.0), (cell_h + gy).max(8.0))
    }

    /// 给定屏幕可用区（逻辑像素）里最多能摆几列几行：照原版 `_max_grid` 的预算算，
    /// 圆点那一行一直按占位算（宁可少一列，也别让面板顶出屏幕）。
    pub fn max_grid(&self, avail_w: f64, avail_h: f64) -> (i64, i64) {
        if !(avail_w > 8.0) || !(avail_h > 8.0) {
            return (12, 8);
        }
        let icon = self.icon_size() as f64;
        let cell_w = (icon + 44.0).max(68.0);
        let cell_h = icon + 46.0;
        let gx = cfgmod::int_of(&self.data, "gap_x", 6).clamp(0, 30) as f64;
        let gy = cfgmod::int_of(&self.data, "gap_y", 6).clamp(0, 30) as f64;
        let dock_cell = self.dock_icon_size() as f64 + 6.0;
        let dock_gap = self.dock_gap() as f64;
        let dock_h = dock_cell + 10.0;
        let margin_x = 24.0 + 2.0 + 28.0;
        let margin_y = 24.0 + 2.0 + 20.0 + 26.0 + 14.0 + dock_h;
        let gaps = 8.0 * 3.0;
        let budget_w = avail_w - margin_x;
        let budget_h = avail_h - margin_y - gaps;
        let by_cell = ((budget_w + gx) / (cell_w + gx)).floor();
        let by_dock = ((budget_w + dock_gap) / (dock_cell + dock_gap)).floor();
        let cols = by_cell.min(by_dock).max(3.0);
        let rows = ((budget_h + gy) / (cell_h + gy)).floor().max(1.0);
        (cols as i64, rows as i64)
    }

    /// 窗口位置记在 `win_pos` 里（照原版 `_flush_pos`：两个整数，没记过就是 null）
    pub fn win_pos(&self) -> Option<(f64, f64)> {
        let arr = self.data.get("win_pos")?.as_array()?;
        if arr.len() != 2 {
            return None;
        }
        Some((arr[0].as_f64()?, arr[1].as_f64()?))
    }

    pub fn set_win_pos(&mut self, x: f64, y: f64) {
        self.data["win_pos"] = json!([x.round() as i64, y.round() as i64]);
    }

    pub fn save(&mut self) {
        if self.panel == 0 {
            if !self.data.get("item_pages").map(Value::is_object).unwrap_or(false) {
                self.data["item_pages"] = json!({});
            }
            // 有两类键不归 Book 管：任务栏按钮（`pin_set` / `pins_restore` / 副本增删）
            // 和桌面窗口清单（`board::with_config`），它们都是直接读盘-改-写盘，内存里这份
            // Book 还是老快照。写盘前先把磁盘上的值搬回来，免得「改完任务栏位置 / 加一块桌面窗口
            // → 面板随手存一次位置 → 又被盖回旧值」。
            let disk = cfgmod::load_config(&self.dir);
            for key in [
                "pins",
                "taskbar",
                "taskbar_place",
                "pin_size",
                "pin_offset",
                "pin_icon",
                "pin_icon_dir",
                "hotkey",
                "windows",
                "board_folder",
            ] {
                if let Some(v) = disk.get(key) {
                    self.data[key] = v.clone();
                }
            }
            cfgmod::save_config(&self.dir, &self.data);
        } else {
            cfgmod::save_panel(&self.dir, self.panel, &self.data);
        }
    }

    pub fn layout_key_ok(key: &str) -> bool {
        matches!(
            key,
            "cols" | "rows" | "icon_size" | "view" | "gap_x" | "gap_y" | "dock_icon"
                | "dock_gap" | "skin" | "opacity" | "no_arrow" | "auto_arrange"
                | "align_grid"
        )
    }

    pub fn set_layout(&mut self, key: &str, value: Value) -> Result<(), String> {
        if !Self::layout_key_ok(key) {
            return Err(format!("不认识的布局项：{}", key));
        }
        let value = match (key, &value) {
            ("cols", Value::Number(n)) => json!(n.as_i64().unwrap_or(7).clamp(3, 60)),
            ("rows", Value::Number(n)) => json!(n.as_i64().unwrap_or(3).clamp(1, 40)),
            ("icon_size", Value::Number(n)) => json!(n.as_i64().unwrap_or(42).clamp(20, 80)),
            ("dock_icon", Value::Number(n)) => json!(n.as_i64().unwrap_or(0).clamp(0, 80)),
            ("gap_x", Value::Number(n)) => json!(n.as_i64().unwrap_or(6).clamp(0, 30)),
            ("gap_y", Value::Number(n)) => json!(n.as_i64().unwrap_or(6).clamp(0, 30)),
            ("dock_gap", Value::Number(n)) => json!(n.as_i64().unwrap_or(10).clamp(0, 60)),
            ("opacity", Value::Number(n)) => json!(n.as_f64().unwrap_or(0.94).clamp(0.0, 1.0)),
            ("skin", Value::String(s)) => {
                let s = if s == "light" { "light" } else { "dark" };
                json!(s)
            }
            ("view", Value::String(s)) => {
                let s = match s.as_str() {
                    "large" | "small" => s.clone(),
                    _ => "medium".to_string(),
                };
                json!(s)
            }
            _ => value,
        };
        self.data[key] = value;
        Ok(())
    }

    /// 把一个外部路径收进面板，语义跟 Python 版 `stage_drop` 对齐：
    /// - 程序 / 文件夹 → 在 shortcuts 里建 `.lnk`；
    /// - `.lnk` / `.url` → `copy` 复制一份进来、`move` 搬进来；
    /// - 普通文档/图片 → 直接记原路径。
    pub fn add_paths(&mut self, paths: &[String], mode: &str) -> Vec<String> {
        let home = self.shortcuts_home();
        let mut known: HashSet<String> = self.items().iter().map(|p| lower(p)).collect();
        let mut added = Vec::new();
        for path in paths {
            let p = path.trim();
            if p.is_empty() {
                continue;
            }
            // 桌面虚拟项（此电脑 / 网络 / 控制面板 / 回收站）：照原版 stage_drop 直接登记
            // 它的 `::{CLSID}`，不建快捷方式、不搬文件（桌面那个是壳里的对象，没有文件可搬）
            if p.starts_with("::") {
                if known.insert(lower(p)) {
                    if let Some(arr) = self.data["items"].as_array_mut() {
                        arr.push(json!(p));
                    }
                    let page = self.first_page_with_room();
                    self.set_page(p, page);
                    added.push(p.to_string());
                    // 原版是 QTimer.singleShot(700) 再动桌面图标：复制保证桌面那份还在，
                    // 移动才把它从桌面收起来。这边同样延迟，等登记先落地。
                    let clsid = p.trim_start_matches("::").to_string();
                    let want = mode == "copy";
                    std::thread::spawn(move || {
                        std::thread::sleep(std::time::Duration::from_millis(700));
                        crate::shellops::set_desk_icon(&clsid, want);
                    });
                }
                continue;
            }
            if !Path::new(p).exists() {
                continue;
            }
            let ext = Path::new(p)
                .extension()
                .map(|e| e.to_string_lossy().to_lowercase())
                .unwrap_or_default();
            let stem = Path::new(p)
                .file_stem()
                .map(|s| s.to_string_lossy().to_string())
                .unwrap_or_else(|| "项目".into());
            let is_app = Path::new(p).is_dir()
                || matches!(ext.as_str(), "exe" | "bat" | "cmd" | "com" | "msi" | "appref-ms");
            let staged = if is_app {
                let lnk = shellops::free_lnk_path(&home, &stem);
                if shellops::make_lnk(p, &lnk, None) {
                    Some(lnk)
                } else {
                    None
                }
            } else if matches!(ext.as_str(), "lnk" | "url") {
                let dest = shellops::free_lnk_path(&home, &stem)
                    .with_extension(if ext == "url" { "url" } else { "lnk" });
                let ok = std::fs::copy(p, &dest).is_ok();
                if ok && mode == "move" {
                    let _ = shellops::recycle(p);
                }
                if ok {
                    Some(dest)
                } else {
                    None
                }
            } else {
                Some(PathBuf::from(p))
            };
            let Some(staged) = staged else { continue };
            let staged_str = staged.to_string_lossy().to_string();
            if known.insert(lower(&staged_str)) {
                if let Some(arr) = self.data["items"].as_array_mut() {
                    arr.push(json!(staged_str.clone()));
                }
                let page = self.first_page_with_room();
                self.set_page(&staged_str, page);
                added.push(staged_str);
            }
        }
        added
    }

    /// 把「从面板移出」过的东西都放回来（原版 `_restore_all`），落在当前这一页。
    pub fn restore_all(&mut self, page: usize) -> usize {
        let hidden: Vec<String> = self
            .data
            .get("hidden")
            .and_then(Value::as_array)
            .map(|a| a.iter().filter_map(Value::as_str).map(str::to_string).collect())
            .unwrap_or_default();
        let mut items: Vec<String> = self.items();
        let mut n = 0;
        for p in hidden {
            if !Path::new(&p).exists() {
                continue;
            }
            if items.iter().any(|x| x.eq_ignore_ascii_case(&p)) {
                continue;
            }
            items.push(p.clone());
            self.set_page(&p, page);
            n += 1;
        }
        self.data["items"] = json!(items);
        self.data["hidden"] = json!([]);
        self.save();
        n
    }

    /// 扫一遍这块面板的快捷方式目录：没人引用的 .lnk/.url 全丢回收站，返回清掉几个
    /// （原版 `_sweep_shortcut_dir`）。
    pub fn sweep_shortcuts(&self) -> usize {
        let home = self.shortcuts_home();
        let mut used: HashSet<String> = self.items().iter().map(|p| lower(p)).collect();
        if let Some(dock) = self.data.get("dock").and_then(Value::as_array) {
            for d in dock {
                if let Some(s) = d.as_str() {
                    used.insert(lower(s));
                }
            }
        }
        if let Some(names) = self.data.get("names").and_then(Value::as_object) {
            for k in names.keys() {
                used.insert(lower(k));
            }
        }
        let Ok(rd) = std::fs::read_dir(&home) else { return 0 };
        let mut n = 0;
        for e in rd.flatten() {
            let p = e.path();
            let ext = p
                .extension()
                .map(|x| x.to_string_lossy().to_lowercase())
                .unwrap_or_default();
            if ext != "lnk" && ext != "url" {
                continue;
            }
            if !p.is_file() {
                continue;
            }
            let ps = p.to_string_lossy().to_string();
            if used.contains(&lower(&ps)) {
                continue;
            }
            if crate::shellops::recycle(&ps) {
                n += 1;
            }
        }
        n
    }

    /// 「从桌面挑几个…」的候选（照原版 `_pick_from_desktop` + `_scan`）：
    /// 先四个桌面虚拟项（还没上面板的），再用户桌面、公共桌面里能启动的东西。
    pub fn desktop_candidates(&self) -> Vec<Value> {
        let mut have: HashSet<String> = self.items().iter().map(|p| lower(p)).collect();
        if let Some(dock) = self.data.get("dock").and_then(Value::as_array) {
            for d in dock {
                if let Some(s) = d.as_str() {
                    have.insert(lower(s));
                }
            }
        }
        let mut out: Vec<Value> = Vec::new();
        for (clsid, name) in crate::shellops::DESKTOP_VIRTUALS {
            let p = format!("::{}", clsid);
            if !have.contains(&lower(&p)) {
                out.push(json!({ "path": p, "label": name, "shell": true }));
            }
        }
        const EXTS: [&str; 7] = [".lnk", ".url", ".exe", ".bat", ".cmd", ".msc", ".appref-ms"];
        use std::os::windows::fs::MetadataExt;
        let mut seen: HashSet<String> = HashSet::new();
        for dir in crate::shellops::desktop_dirs() {
            let Ok(rd) = std::fs::read_dir(&dir) else { continue };
            let mut entries: Vec<_> = rd.flatten().collect();
            // 按名字排，跟资源管理器看着的顺序一致
            entries.sort_by_key(|e| e.file_name().to_string_lossy().to_lowercase());
            for e in entries {
                let low = e.file_name().to_string_lossy().to_lowercase();
                if low == "desktop.ini" || low == "thumbs.db" || low.ends_with(".tmp") {
                    continue;
                }
                let Ok(md) = e.metadata() else { continue };
                if md.file_attributes() & 0x2 != 0 {
                    continue; // 隐藏项不进候选
                }
                if !md.is_dir() && !EXTS.iter().any(|x| low.ends_with(x)) {
                    continue;
                }
                let path = e.path();
                let ps = path.to_string_lossy().to_string();
                let key = lower(&ps);
                if have.contains(&key) || !seen.insert(key) {
                    continue;
                }
                let label = self.name_of(&ps);
                out.push(json!({ "path": ps, "label": label, "shell": false }));
            }
        }
        out
    }

    fn first_page_with_room(&self) -> usize {
        let per = self.per_page();
        let mut counts = vec![0usize; self.page_count().max(1)];
        for p in self.items() {
            let page = self.page_of(&p);
            if page < counts.len() {
                counts[page] += 1;
            }
        }
        for (i, c) in counts.iter().enumerate() {
            if *c < per {
                return i;
            }
        }
        counts.len()
    }

    /// 把条目移出面板。`recycle_own` = 顺手把自己建的快捷方式也送进回收站（还被别处用着的不动）。
    pub fn remove_items(&mut self, paths: &[String], recycle_own: bool) -> usize {
        let drop: HashSet<String> = paths.iter().map(|p| lower(p)).collect();
        let home = lower(&self.shortcuts_home().to_string_lossy());
        let mut gone = 0;
        for key in ["items", "dock"] {
            if let Some(arr) = self.data.get_mut(key).and_then(Value::as_array_mut) {
                let before = arr.len();
                arr.retain(|v| {
                    v.as_str()
                        .map(|s| !drop.contains(&lower(s)))
                        .unwrap_or(true)
                });
                gone += before - arr.len();
            }
        }
        for p in paths {
            if let Some(map) = self.data.get_mut("item_pages").and_then(Value::as_object_mut) {
                map.remove(&lower(p));
            }
            if let Some(map) = self.data.get_mut("names").and_then(Value::as_object_mut) {
                map.remove(p);
                map.remove(&lower(p));
            }
            if let Some(map) = self.data.get_mut("icons").and_then(Value::as_object_mut) {
                map.remove(p);
            }
        }
        if recycle_own {
            let alive: HashSet<String> = self
                .items()
                .into_iter()
                .chain(self.dock())
                .map(|p| lower(&p))
                .collect();
            for p in paths {
                let key = lower(p);
                if key.starts_with(&home) && !alive.contains(&key) && Path::new(p).exists() {
                    let _ = shellops::recycle(p);
                }
            }
        }
        gone
    }

    pub fn rename_item(&mut self, path: &str, name: &str) {
        if !self.data.get("names").map(Value::is_object).unwrap_or(false) {
            self.data["names"] = json!({});
        }
        let name = name.trim();
        if name.is_empty() {
            if let Some(map) = self.data.get_mut("names").and_then(Value::as_object_mut) {
                map.remove(path);
            }
        } else {
            self.data["names"][path] = json!(name);
        }
    }

    pub fn add_page(&mut self) -> usize {
        let pages = self.page_count() + 1;
        self.data["pages"] = json!(pages);
        pages - 1
    }

    /// 删一页：只有空页能删（跟 Python 版一致），条目不动。
    pub fn remove_page(&mut self, index: usize) -> Result<usize, String> {
        let pages = self.page_count();
        if index >= pages || pages <= 1 {
            return Err("这一页删不掉".into());
        }
        let used = self.items().iter().any(|p| self.page_of(p) == index);
        if used {
            return Err("这页上还有东西，先把它们挪走".into());
        }
        let mut map = self.page_map();
        for (_, v) in map.iter_mut() {
            if let Some(n) = v.as_i64() {
                if n > index as i64 {
                    *v = json!(n - 1);
                }
            }
        }
        self.data["item_pages"] = Value::Object(map);
        // 页名整体往前挪
        let mut titles = Map::new();
        if let Some(old) = self.data.get("page_titles").and_then(Value::as_object) {
            for (k, v) in old {
                if let Ok(i) = k.parse::<i64>() {
                    if i < index as i64 {
                        titles.insert(k.clone(), v.clone());
                    } else if i > index as i64 {
                        titles.insert((i - 1).to_string(), v.clone());
                    }
                }
            }
        }
        self.data["page_titles"] = Value::Object(titles);
        self.data["pages"] = json!(pages - 1);
        Ok(pages - 1)
    }

    /// 把某一页换成新顺序，别的页原样保留（结果按页排整齐）。照 Python 版 `_merge_page`。
    fn merge_page(&self, page: usize, page_paths: &[String]) -> Vec<String> {
        use std::collections::BTreeMap;
        let mut buckets: BTreeMap<usize, Vec<String>> = BTreeMap::new();
        for p in self.items() {
            let owner = self.page_of(&p);
            if owner == page {
                continue;
            }
            buckets.entry(owner).or_default().push(p);
        }
        buckets.insert(page, page_paths.to_vec());
        let mut out = Vec::new();
        for (_k, v) in buckets {
            out.extend(v);
        }
        out
    }

    fn flag(&self, key: &str, fallback: bool) -> bool {
        self.data.get(key).and_then(Value::as_bool).unwrap_or(fallback)
    }

    /// 拖拽投放（照 `drag_drop`）：`target` = "grid"（第 page 页第 slot 格）或 "dock"（第 slot 个）。
    /// 勾着「自动排列图标」是插入、后面的顺次往前挪；没勾是跟原位的互换。
    /// 返回 Ok(true) = 变了；Err(文案) = 放不下（底排满了）。
    pub fn drop_item(
        &mut self,
        path: &str,
        target: &str,
        page: usize,
        slot: usize,
    ) -> Result<bool, String> {
        let items = self.items();
        let dock = self.dock();
        let key = lower(path);
        let in_items = items.iter().any(|p| lower(p) == key);
        let from_dock = dock.iter().any(|p| lower(p) == key);
        if !in_items && !from_dock {
            return Ok(false);
        }
        let auto = self.flag("auto_arrange", true);
        let mut items_new = items.clone();
        let mut dock_new = dock.clone();

        if target == "grid" {
            let page = page.max(0);
            let mut page_paths: Vec<String> = items
                .iter()
                .filter(|p| self.page_of(p) == page)
                .cloned()
                .collect();
            if from_dock {
                dock_new.retain(|p| lower(p) != key);
                let slot = slot.min(page_paths.len());
                page_paths.insert(slot, path.to_string());
            } else if auto {
                page_paths.retain(|p| lower(p) != key);
                let slot = slot.min(page_paths.len());
                page_paths.insert(slot, path.to_string());
            } else if page_paths.iter().any(|p| lower(p) == key) {
                let cur = page_paths.iter().position(|p| lower(p) == key).unwrap();
                let slot = slot.min(page_paths.len().saturating_sub(1));
                if cur != slot {
                    page_paths.swap(cur, slot);
                }
            }
            items_new = self.merge_page(page, &page_paths);
            if !self.data.get("item_pages").map(Value::is_object).unwrap_or(false) {
                self.data["item_pages"] = json!({});
            }
            self.data["item_pages"][key] = json!(page);
        } else {
            if !from_dock {
                if dock_new.len() >= self.cols().max(1) as usize {
                    return Err(format!("底排最多放 {} 个", self.cols().max(1)));
                }
                items_new.retain(|p| lower(p) != key);
            }
            dock_new.retain(|p| lower(p) != key);
            let slot = slot.min(dock_new.len());
            dock_new.insert(slot, path.to_string());
        }
        self.data["items"] = json!(items_new);
        self.data["dock"] = json!(dock_new);
        Ok(true)
    }

    /// 整页搬位置：这一页的图标、页名一起走，中间那些页各让一位（照 `_move_page`）。
    pub fn move_page(&mut self, src: usize, dst: usize) {
        let total = self.page_count();
        let src = src.min(total.saturating_sub(1));
        let dst = dst.min(total.saturating_sub(1));
        if src == dst || total <= 1 {
            return;
        }
        let remap = |i: usize| -> usize {
            if i == src {
                dst
            } else if src < i && i <= dst {
                i - 1
            } else if dst <= i && i < src {
                i + 1
            } else {
                i
            }
        };
        let mut map = self.page_map();
        for (_k, v) in map.iter_mut() {
            if let Some(n) = v.as_i64() {
                *v = json!(remap(n.max(0) as usize));
            }
        }
        self.data["item_pages"] = Value::Object(map);
        if let Some(titles) = self.data.get("page_titles").and_then(Value::as_object) {
            let mut moved = Map::new();
            for (k, text) in titles {
                if let Ok(pos) = k.parse::<usize>() {
                    moved.insert(remap(pos).to_string(), text.clone());
                }
            }
            self.data["page_titles"] = Value::Object(moved);
        }
    }

    /// 按名称/大小/类型/修改日期排整份清单（照 `_sort_by`），排完回到第一页。
    pub fn sort_items(&mut self, key: &str) {
        let mut list = self.items();
        let stat = |p: &str| -> (f64, f64) {
            match std::fs::metadata(p) {
                Ok(m) => {
                    let size = m.len() as f64;
                    let mtime = m
                        .modified()
                        .ok()
                        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
                        .map(|d| d.as_secs_f64())
                        .unwrap_or(0.0);
                    (size, mtime)
                }
                Err(_) => (0.0, 0.0),
            }
        };
        list.sort_by(|a, b| {
            let la = self.name_of(a).to_lowercase();
            let lb = self.name_of(b).to_lowercase();
            match key {
                "size" => {
                    let (sa, _) = stat(a);
                    let (sb, _) = stat(b);
                    (-sa).partial_cmp(&-sb).unwrap_or(std::cmp::Ordering::Equal).then(la.cmp(&lb))
                }
                "type" => {
                    let ea = Path::new(a)
                        .extension()
                        .map(|s| s.to_string_lossy().to_lowercase())
                        .unwrap_or_default();
                    let eb = Path::new(b)
                        .extension()
                        .map(|s| s.to_string_lossy().to_lowercase())
                        .unwrap_or_default();
                    ea.cmp(&eb).then(la.cmp(&lb))
                }
                "date" => {
                    let (_, ma) = stat(a);
                    let (_, mb) = stat(b);
                    (-ma).partial_cmp(&-mb).unwrap_or(std::cmp::Ordering::Equal).then(la.cmp(&lb))
                }
                _ => la.cmp(&lb),
            }
        });
        self.data["items"] = json!(list);
        self.data["offsets"] = json!({});
    }

    /// 「自动排列图标 / 将图标与网格对齐」这两个开关（照 `_set_auto_arrange` / `_set_align_grid`）。
    pub fn set_flag(&mut self, key: &str, value: bool) -> Result<(), String> {
        match key {
            "auto_arrange" => {
                self.data["auto_arrange"] = json!(value);
                Ok(())
            }
            "align_grid" => {
                self.data["align_grid"] = json!(value);
                if value {
                    self.data["offsets"] = json!({});
                }
                Ok(())
            }
            other => Err(format!("不认识的开关：{other}")),
        }
    }

    /// 给某个条目换图标（空串＝用回默认）。原版把路径记在 `icons` 里。
    pub fn set_icon(&mut self, path: &str, icon: &str) {
        if !self.data.get("icons").map(Value::is_object).unwrap_or(false) {
            self.data["icons"] = json!({});
        }
        let icon = icon.trim();
        if icon.is_empty() {
            if let Some(map) = self.data.get_mut("icons").and_then(Value::as_object_mut) {
                map.remove(path);
            }
        } else {
            self.data["icons"][path] = json!(icon);
        }
    }

    /// 固定到下方（挪到最后一页的底排末尾）。
    pub fn dock_item(&mut self, path: &str) -> bool {
        if self.items().iter().all(|p| lower(p) != lower(path)) {
            // 已经在底排了就当成功，免得点了报错
            return self.dock().iter().any(|p| lower(p) == lower(path));
        }
        let dock_len = self.dock().len();
        self.drop_item(path, "dock", 0, dock_len).unwrap_or(false)
    }

    /// 从下方移出（回到当前页的网格末尾）。
    pub fn undock_item(&mut self, path: &str) -> bool {
        if self.dock().iter().all(|p| lower(p) != lower(path)) {
            return false;
        }
        let page = self.page_of(path).min(self.page_count().saturating_sub(1));
        let used = self.items().into_iter().filter(|p| self.page_of(p) == page).count();
        self.drop_item(path, "grid", page, used).unwrap_or(false)
    }

    pub fn rename_page(&mut self, index: usize, name: &str) {
        if !self.data.get("page_titles").map(Value::is_object).unwrap_or(false) {
            self.data["page_titles"] = json!({});
        }
        // 照原版 `_apply_page_title`：先掐前 10 个字；空名、或跟这个位置的默认名一样，就退回默认名
        let name: String = name.trim().chars().take(10).collect();
        let name = name.trim();
        let default_title = if index == 0 {
            cfgmod::APP_NAME.to_string()
        } else {
            format!("第 {} 页", index + 1)
        };
        if name.is_empty() || name == default_title {
            if let Some(map) = self.data.get_mut("page_titles").and_then(Value::as_object_mut) {
                map.remove(&index.to_string());
            }
        } else {
            self.data["page_titles"][index.to_string()] = json!(name);
        }
    }
}

