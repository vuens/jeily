#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

//! 捷易理 RS 的进程入口：托盘、热键、面板窗口，以及给前端的那套命令。

use std::sync::{Mutex, MutexGuard};

use serde_json::{json, Value};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Listener, Manager, WindowEvent};
use windows::Win32::UI::Input::KeyboardAndMouse::{RegisterHotKey, MOD_ALT, MOD_CONTROL, MOD_NOREPEAT};
use windows::Win32::UI::WindowsAndMessaging::{
    GetMessageW, SetWindowPos, HWND_NOTOPMOST, HWND_TOPMOST, MSG, SWP_NOACTIVATE, SWP_NOMOVE,
    SWP_NOSIZE, WM_HOTKEY,
};

use jeily_rs::board;
use jeily_rs::config;
use jeily_rs::dnd;
use jeily_rs::icons;
use jeily_rs::panels;
use jeily_rs::pins;
use jeily_rs::shell_menu;
use jeily_rs::shellops;
use jeily_rs::taskbar_pin;
use jeily_rs::Book;

use tauri::{WebviewUrl, WebviewWindowBuilder};

/// 拖放目标句柄：按窗口标签存着，重开窗口时替换旧的（旧的 Drop 会自己撤销）。
/// OLE 的 drop target 只能在装它的那个线程用，所以放 thread_local（不是 Send）。
thread_local! {
    static DNDS: std::cell::RefCell<Vec<(String, dnd::Installed)>> = std::cell::RefCell::new(Vec::new());
}

fn dnd_attach(app: &AppHandle, win: &tauri::WebviewWindow) {
    let Some(inst) = dnd::install(app.clone(), win) else {
        return;
    };
    let label = win.label().to_string();
    DNDS.with(|s| {
        let mut list = s.borrow_mut();
        list.retain(|(l, _)| l != &label);
        list.push((label, inst));
    });
}

struct App {
    book: Mutex<Book>,
    /// 现在主面板开的是第几块（0 = 主按钮那块，1 起 = 副本）
    active: Mutex<usize>,
    /// 托盘里那个「开机自启」勾选项（点完要当场改勾）
    autostart_item: Mutex<Option<tauri::menu::CheckMenuItem<tauri::Wry>>>,
}

/// 切到第 index 块面板：先把手头这块存盘，再按那块重新开一份。
fn switch_panel(state: &App, index: usize) {
    let want = index.min(config::MAX_PANELS - 1);
    let mut active = state.active.lock().unwrap();
    if *active == want {
        return;
    }
    let mut book = state.book();
    if book.panel != want {
        book.save();
        let dir = config::data_dir();
        *book = Book::open(dir, want);
    }
    *active = want;
}

impl App {
    /// 拿当前这块面板。**所有命令都从这里进**，面板一换，后面全是那一块的数据。
    fn book(&self) -> MutexGuard<'_, Book> {
        let want = *self.active.lock().unwrap();
        let mut book = self.book.lock().unwrap();
        if book.panel != want {
            book.save();
            let dir = config::data_dir();
            *book = Book::open(dir, want);
        }
        book
    }
}

fn view(app: &AppHandle) -> Value {
    let state = app.state::<App>();
    let book = state.book();
    book.view()
}

#[tauri::command]
fn log_debug(text: String) {
    let path = std::env::temp_dir().join("jeily_rs_js.log");
    use std::io::Write;
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(f, "{}", text);
    }
}
#[tauri::command]
fn panel_view(app: AppHandle) -> Value {
    view(&app)
}

#[tauri::command]
fn item_icon(path: String) -> Option<String> {
    icons::icon_data_url(&path)
}

/// 壳项（回收站这类）图标的签名，前端每 3 秒比一次，变了就原地换图。
#[tauri::command]
fn shell_icon_sig(path: String) -> String {
    icons::shell_icon_sig(&path)
}

/// 桌面那个虚拟图标显示 / 隐藏（右键「桌面图标 → 放回桌面：X」）。
#[tauri::command]
fn desk_icon_set(clsid: String, visible: bool) -> bool {
    shellops::set_desk_icon(&clsid, visible)
}

#[tauri::command]
fn open_desktop() -> bool {
    shellops::open_desktop()
}

/// 「从桌面挑几个」：原版是独立的 QDialog（420x460），能比面板本身还大。
/// 塞在面板 webview 里只能跟面板一样高、被挤成一条缝，所以照配置窗口那样单开一个原生窗口。
fn build_pick_window(app: &AppHandle) -> Option<tauri::WebviewWindow> {
    let w = WebviewWindowBuilder::new(app, "pick", WebviewUrl::App("index.html".into()))
        .title("从桌面挑几个")
        .inner_size(420.0, 460.0)
        .min_inner_size(360.0, 320.0)
        .resizable(true)
        .always_on_top(true)
        .visible(false)
        .focused(false)
        .build()
        .ok()?;
    // 点右上角 X：只是收起来，别真销毁（下次还要用），顺手把面板的 hold 放开
    let ww = w.clone();
    w.on_window_event(move |ev| {
        if let tauri::WindowEvent::CloseRequested { api, .. } = ev {
            api.prevent_close();
            let _ = ww.hide();
            set_hold(false);
        }
    });
    Some(w)
}

#[tauri::command]
fn pick_open(app: AppHandle) {
    set_hold(true);
    mark_panel_shown();
    if let Some(w) = app.get_webview_window("pick") {
        let _ = w.show();
        center_cfg(&w);
        let _ = w.set_focus();
        let a = app.clone();
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(60));
            let _ = a.emit_to("pick", "open-pick", json!({}));
        });
        return;
    }
    std::thread::spawn(move || {
        if let Some(w) = build_pick_window(&app) {
            std::thread::sleep(std::time::Duration::from_millis(160));
            let _ = w.show();
            center_cfg(&w);
            let _ = w.set_focus();
            let a = app.clone();
            std::thread::spawn(move || {
                std::thread::sleep(std::time::Duration::from_millis(120));
                let _ = a.emit_to("pick", "open-pick", json!({}));
            });
        }
    });
}

#[tauri::command]
fn pick_close(app: AppHandle) {
    if let Some(w) = app.get_webview_window("pick") {
        let _ = w.hide();
    }
    set_hold(false);
}

/// 挑好了：按 copy 收进面板，然后让主面板当场刷新
#[tauri::command]
fn pick_commit(app: AppHandle, paths: Vec<String>) -> Value {
    let out = {
        let state = app.state::<App>();
        let mut book = state.book();
        let added = book.add_paths(&paths, "copy");
        book.save();
        let mut out = book.view();
        if let Some(obj) = out.as_object_mut() {
            obj.insert("added".into(), json!(added));
        }
        out
    };
    let _ = app.emit("panel-refresh", json!({}));
    if let Some(w) = app.get_webview_window("pick") {
        let _ = w.hide();
    }
    set_hold(false);
    out
}

/// 「从桌面挑几个…」的候选清单
#[tauri::command]
fn desktop_candidates(app: AppHandle) -> Vec<Value> {
    let state = app.state::<App>();
    let book = state.book();
    let out = book.desktop_candidates();
    out
}

/// 把「从面板移出」过的都放回来（落在当前页）
#[tauri::command]
fn restore_hidden(app: AppHandle, page: usize) -> usize {
    let state = app.state::<App>();
    let mut book = state.book();
    let n = book.restore_all(page);
    n
}

/// 清理 shortcuts 里没人用的快捷方式
#[tauri::command]
fn sweep_shortcuts(app: AppHandle) -> usize {
    let state = app.state::<App>();
    let book = state.book();
    let n = book.sweep_shortcuts();
    n
}

/// 「换个图标」挑的 .ico/.png 按像素取出，给前端当 data URL 用。
#[tauri::command]
fn icon_file(path: String, side: Option<i32>) -> Option<String> {
    icons::file_icon_data_url(&path, side.unwrap_or(64))
}

#[tauri::command]
fn set_layout(app: AppHandle, key: String, value: Value) -> Result<Value, String> {
    let state = app.state::<App>();
    let mut book = state.book();
    book.set_layout(&key, value)?;
    book.save();
    let v = book.view();
    drop(book);
    // 外观浮层是独立窗口，改完要叫主面板跟板子一起重画
    let _ = app.emit("layout-changed", serde_json::json!({ "key": key }));
    Ok(v)
}

#[tauri::command]
fn add_paths(app: AppHandle, paths: Vec<String>, mode: Option<String>) -> Value {
    let state = app.state::<App>();
    let mut book = state.book();
    let added = book.add_paths(&paths, mode.as_deref().unwrap_or("copy"));
    book.save();
    let mut out = book.view();
    if let Some(obj) = out.as_object_mut() {
        obj.insert("added".into(), serde_json::json!(added));
    }
    out
}

#[tauri::command]
fn remove_items(app: AppHandle, paths: Vec<String>, recycle: bool) -> Value {
    let state = app.state::<App>();
    let mut book = state.book();
    let gone = book.remove_items(&paths, recycle);
    book.save();
    let mut out = book.view();
    if let Some(obj) = out.as_object_mut() {
        obj.insert("removed".into(), serde_json::json!(gone));
    }
    out
}

#[tauri::command]
fn rename_item(app: AppHandle, path: String, name: String) -> Value {
    let state = app.state::<App>();
    let mut book = state.book();
    book.rename_item(&path, &name);
    book.save();
    book.view()
}

#[tauri::command]
fn set_page(app: AppHandle, path: String, page: usize) -> Value {
    let state = app.state::<App>();
    let mut book = state.book();
    book.set_page(&path, page);
    book.save();
    book.view()
}

#[tauri::command]
fn add_page(app: AppHandle) -> Value {
    let state = app.state::<App>();
    let mut book = state.book();
    book.add_page();
    book.save();
    let v = book.view();
    drop(book);
    // 页名/页序一变，资源管理器里「复制到 Jeily / 移动到 Jeily」的子菜单就得跟着重写
    let _ = sync_shell_menu(&config::data_dir());
    v
}

#[tauri::command]
fn remove_page(app: AppHandle, index: usize) -> Result<Value, String> {
    let state = app.state::<App>();
    let mut book = state.book();
    book.remove_page(index)?;
    book.save();
    let v = book.view();
    drop(book);
    let _ = sync_shell_menu(&config::data_dir());
    Ok(v)
}

#[tauri::command]
fn rename_page(app: AppHandle, index: usize, name: String) -> Value {
    let state = app.state::<App>();
    let mut book = state.book();
    book.rename_page(index, &name);
    book.save();
    let v = book.view();
    drop(book);
    let _ = sync_shell_menu(&config::data_dir());
    v
}

#[tauri::command]
fn drop_item(app: AppHandle, path: String, target: String, page: usize, slot: usize) -> Result<Value, String> {
    let state = app.state::<App>();
    let mut book = state.book();
    book.drop_item(&path, &target, page, slot)?;
    book.save();
    Ok(book.view())
}

/// 这个条目自己登记的右键动词（回收站的清空 / 全部还原之类）。
#[tauri::command]
fn item_verbs(path: String) -> Value {
    let list: Vec<Value> = jeily_rs::shellops::verbs_for(&path)
        .into_iter()
        .map(|(verb, label)| serde_json::json!({ "verb": verb, "label": label }))
        .collect();
    Value::Array(list)
}

#[tauri::command]
fn item_run_verb(path: String, verb: String) -> bool {
    jeily_rs::shellops::run_verb(&path, &verb)
}

/// 换图标：图标文件拷进 `item_icons\`，空串＝用回默认。
#[tauri::command]
fn item_icon_set(app: AppHandle, path: String, icon: String) -> Value {
    let stored = if icon.trim().is_empty() {
        String::new()
    } else {
        store_icon(&icon, "item_icons")
    };
    let state = app.state::<App>();
    let mut book = state.book();
    book.set_icon(&path, &stored);
    book.save();
    book.view()
}

#[tauri::command]
fn item_dock(app: AppHandle, path: String, on: bool) -> Value {
    let state = app.state::<App>();
    let mut book = state.book();
    if on {
        book.dock_item(&path);
    } else {
        book.undock_item(&path);
    }
    book.save();
    book.view()
}

#[tauri::command]
fn move_page(app: AppHandle, src: usize, dst: usize) -> Value {
    let state = app.state::<App>();
    let mut book = state.book();
    book.move_page(src, dst);
    book.save();
    let v = book.view();
    drop(book);
    // 拖动页签改了顺序：资源管理器右键「复制到 / 移动到 Jeily」的子菜单顺序要跟着重排
    let _ = sync_shell_menu(&config::data_dir());
    v
}

#[tauri::command]
fn sort_items(app: AppHandle, key: String) -> Value {
    let state = app.state::<App>();
    let mut book = state.book();
    book.sort_items(&key);
    book.save();
    book.view()
}

#[tauri::command]
fn set_flag(app: AppHandle, key: String, value: bool) -> Result<Value, String> {
    let state = app.state::<App>();
    let mut book = state.book();
    book.set_flag(&key, value)?;
    book.save();
    Ok(book.view())
}

#[tauri::command]
fn launch(path: String, admin: bool) -> bool {
    shellops::launch(&path, admin)
}

#[tauri::command]
fn reveal(path: String) -> bool {
    shellops::reveal(&path)
}

/// 面板尺寸按逻辑像素算（前端报的也是逻辑像素）。
#[tauri::command]
fn set_panel_size(app: AppHandle, width: f64, height: f64) -> bool {
    if let Some(win) = app.get_webview_window("panel") {
        let _ = win.set_size(tauri::LogicalSize::new(
            width.max(240.0),
            height.max(180.0),
        ));
        if std::env::var("JEILY_RS_DEBUG").is_ok() {
            let inner = win.inner_size().unwrap_or_default();
            let outer = win.outer_size().unwrap_or_default();
            let scale = win.scale_factor().unwrap_or(1.0);
            let _ = std::fs::write(
                std::env::temp_dir().join("jeily_rs_size.log"),
                format!(
                    "req={}x{} inner={}x{} outer={}x{} scale={}\n",
                    width, height, inner.width, inner.height, outer.width, outer.height, scale
                ),
            );
        }
        true
    } else {
        false
    }
}

/* ------------------------------------------------ 拖左上 / 右上角改行列（照 deskbook.py 那套） */

/// 面板所在屏幕的可用区（物理像素）：left, top, right, bottom
fn work_area_of(win: &tauri::WebviewWindow) -> Option<(f64, f64, f64, f64)> {
    use windows::Win32::Foundation::HWND;
    use windows::Win32::Graphics::Gdi::{
        GetMonitorInfoW, MonitorFromWindow, MONITORINFO, MONITOR_DEFAULTTONEAREST,
    };
    let hwnd = win.hwnd().ok()?;
    unsafe {
        let mon = MonitorFromWindow(HWND(hwnd.0 as *mut _), MONITOR_DEFAULTTONEAREST);
        if mon.is_invalid() {
            return None;
        }
        let mut info = MONITORINFO {
            cbSize: std::mem::size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        if !GetMonitorInfoW(mon, &mut info).as_bool() {
            return None;
        }
        let r = info.rcWork;
        Some((r.left as f64, r.top as f64, r.right as f64, r.bottom as f64))
    }
}

/// 松手后窗口该待的地方：底边钉住往上长；抓左上角则右边缘不动。最后夹进屏幕可用区。
fn grid_target_pos(win: &tauri::WebviewWindow, w: f64, h: f64, side: &str) -> (f64, f64) {
    let scale = win.scale_factor().unwrap_or(1.0);
    let pos = win.outer_position().unwrap_or_default();
    let size = win.outer_size().unwrap_or_default();
    let left = pos.x as f64 / scale;
    let right = (pos.x as f64 + size.width as f64) / scale;
    let bottom = (pos.y as f64 + size.height as f64) / scale;
    let mut x = if side == "left" { right - w } else { left };
    let mut y = bottom - h;
    if let Some((wl, wt, wr, wb)) = work_area_of(win) {
        let (wl, wt, wr, wb) = (wl / scale, wt / scale, wr / scale, wb / scale);
        x = x.max(wl).min((wr - w).max(wl));
        y = y.max(wt).min((wb - h).max(wt));
    }
    (x, y)
}

static GRID_PREVIEW: Mutex<Option<tauri::WebviewWindow>> = Mutex::new(None);
/// 预览框最近一次该画成什么样：页面起来晚了就靠它补画
static GRID_PAYLOAD: Mutex<Option<Value>> = Mutex::new(None);

#[tauri::command]
fn grid_preview_state() -> Option<Value> {
    GRID_PAYLOAD.lock().unwrap().clone()
}

/// 整块窗口必须留在屏幕可用区里，四边留 4px（照 `_move_clamped`）
fn clamp_panel_pos(win: &tauri::WebviewWindow, x: f64, y: f64, w: f64, h: f64) -> (f64, f64) {
    let scale = win.scale_factor().unwrap_or(1.0);
    match work_area_of(win) {
        Some((wl, wt, wr, wb)) => {
            let (wl, wt, wr, wb) = (wl / scale, wt / scale, wr / scale, wb / scale);
            (
                x.max(wl + 4.0).min((wr - w - 4.0).max(wl + 4.0)),
                y.max(wt + 4.0).min((wb - h - 4.0).max(wt + 4.0)),
            )
        }
        None => (x, y),
    }
}

/// 启动时摆回上次的位置；没记过就贴屏幕底部居中、离任务栏 40px（照 `_restore_position`）
fn restore_panel_pos(win: &tauri::WebviewWindow) {
    let scale = win.scale_factor().unwrap_or(1.0);
    let (w, h, saved) = {
        let state = win.state::<App>();
        let book = state.book();
        let (w, h) = book.panel_size();
        (w, h, book.win_pos())
    };
    if let Some((x, y)) = saved {
        let (x, y) = clamp_panel_pos(win, x, y, w, h);
        let _ = win.set_position(tauri::LogicalPosition::new(x, y));
        dbg_show(&format!("restore pos -> {x},{y} (w={w} h={h})"));
        return;
    }
    if let Some((wl, _, wr, wb)) = work_area_of(win) {
        let (wl, wr, wb) = (wl / scale, wr / scale, wb / scale);
        let (x, y) = clamp_panel_pos(win, (wl + wr - w) / 2.0, wb - h - 40.0, w, h);
        let _ = win.set_position(tauri::LogicalPosition::new(x, y));
        dbg_show(&format!("first pos -> {x},{y} (w={w} h={h})"));
    }
}

/// 拖完记一下位置（原版 `_save_pos_debounced` / `_flush_pos`：停手才落盘，越界顺手夹回来）
#[tauri::command]
fn panel_save_pos(app: AppHandle) {
    let Some(win) = app.get_webview_window("panel") else {
        return;
    };
    let scale = win.scale_factor().unwrap_or(1.0);
    let pos = win.outer_position().unwrap_or_default();
    let size = win.outer_size().unwrap_or_default();
    let (x, y) = clamp_panel_pos(
        &win,
        pos.x as f64 / scale,
        pos.y as f64 / scale,
        size.width as f64 / scale,
        size.height as f64 / scale,
    );
    let moved = {
        let state = app.state::<App>();
        let mut book = state.book();
        let same = book
            .win_pos()
            .map(|(ox, oy)| (ox - x).abs() < 0.5 && (oy - y).abs() < 0.5)
            .unwrap_or(false);
        if same {
            false
        } else {
            book.set_win_pos(x, y);
            book.save();
            true
        }
    };
    if moved && ((pos.x as f64 / scale - x).abs() > 0.5 || (pos.y as f64 / scale - y).abs() > 0.5) {
        let _ = win.set_position(tauri::LogicalPosition::new(x, y));
    }
}

/// 拖动时那圈「虚线格子预览」：窗口跟着松手后的尺寸走，里面按真实格子画分流线
#[tauri::command]
fn grid_preview(app: AppHandle, cols: i64, rows: i64, side: String, color: String) {
    let (cols, rows, w, h, step) = {
        let state = app.state::<App>();
        let book = state.book();
        let cols = cols.clamp(3, 60);
        let rows = rows.clamp(1, 40);
        let (w, h) = book.panel_size_for(cols, rows);
        (cols, rows, w, h, book.grid_step())
    };
    let Some(win) = app.get_webview_window("panel") else {
        return;
    };
    let (x, y) = grid_target_pos(&win, w, h, &side);
    let payload = serde_json::json!({
        "cols": cols,
        "rows": rows,
        "stepX": step.0,
        "stepY": step.1,
        // 卡片外 12 + 卡片内衬：左 14 / 上 8 / 右 14 / 下 12
        "padLeft": 26.0,
        "padTop": 20.0,
        "padRight": 26.0,
        "padBottom": 24.0,
        "color": color,
    });
    // 预览页刚建出来还没跑起来，事件会丢：留一份最近一次的内容，页面起来了自己来取
    *GRID_PAYLOAD.lock().unwrap() = Some(payload.clone());
    if let Some(p) = GRID_PREVIEW.lock().unwrap().clone() {
        let _ = p.set_size(tauri::LogicalSize::new(w, h));
        let _ = p.set_position(tauri::LogicalPosition::new(x, y));
        let _ = p.emit("grid-preview", payload);
        let _ = p.show();
        return;
    }
    // 第一次：另起线程建窗（命令线程里 build 会卡死），建完记住句柄，后面就只挪不动
    let a = app.clone();
    std::thread::spawn(move || {
        let built = WebviewWindowBuilder::new(
            &a,
            "gridpreview",
            WebviewUrl::App("index.html".into()),
        )
        .title("Jeily · 行列预览")
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .skip_taskbar(true)
        .always_on_top(true)
        .resizable(false)
        .visible(false)
        .inner_size(w, h)
        .position(x, y)
        .build();
        if let Ok(win) = built {
            // 预览框只负责看，鼠标要能穿过去（原版 WA_TransparentForMouseEvents）
            let _ = win.set_ignore_cursor_events(true);
            *GRID_PREVIEW.lock().unwrap() = Some(win.clone());
            let _ = win.show();
            let _ = win.emit("grid-preview", payload);
        }
    });
}

#[tauri::command]
fn grid_preview_hide() {
    *GRID_PAYLOAD.lock().unwrap() = None;
    if let Some(p) = GRID_PREVIEW.lock().unwrap().clone() {
        let _ = p.hide();
    }
}

/// 松手：行列落盘、按新尺寸铺开、窗口挪到「底边钉住」的位置，顺手弹一句「N 列 × M 行」
#[tauri::command]
fn panel_apply_grid(app: AppHandle, cols: i64, rows: i64, side: String) -> Option<Value> {
    let (cols, rows, w, h) = {
        let state = app.state::<App>();
        let mut book = state.book();
        let cols = cols.clamp(3, 60);
        let rows = rows.clamp(1, 40);
        if cols == book.cols() && rows == book.rows() {
            return None;
        }
        let _ = book.set_layout("cols", serde_json::json!(cols));
        let _ = book.set_layout("rows", serde_json::json!(rows));
        book.save();
        let (w, h) = book.panel_size();
        (cols, rows, w, h)
    };
    let win = app.get_webview_window("panel")?;
    let (x, y) = grid_target_pos(&win, w, h, &side);
    // 自测时面板被挪到屏幕外：只改配置，别把它拽回屏幕上（也不要把 -4000 记成用户位置）
    let testing = std::env::var("JEILY_RS_UI_TEST").is_ok();
    if !testing {
        let _ = win.set_size(tauri::LogicalSize::new(w.max(240.0), h.max(180.0)));
        let _ = win.set_position(tauri::LogicalPosition::new(x, y));
        // 原版 `_resize_end` 里也顺手记了位置：下次打开还是这个角
        let state = app.state::<App>();
        let mut book = state.book();
        book.set_win_pos(x, y);
        book.save();
    }
    grid_preview_hide();
    let _ = app.emit("layout-changed", serde_json::json!({ "key": "grid" }));
    let _ = app.emit(
        "toast",
        serde_json::json!({ "text": format!("{} 列 × {} 行", cols, rows), "kind": "info" }),
    );
    Some(serde_json::json!({ "cols": cols, "rows": rows, "w": w, "h": h }))
}

fn dbg_show(note: &str) {    // 只有带 JEILY_RS_DEBUG 跑才写这行日志：平时别在用户临时目录里堆文件
    if std::env::var_os("JEILY_RS_DEBUG").is_none() {
        return;
    }
    use std::io::Write;
    let p = std::env::temp_dir().join("jeily_rs_show.log");
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(p) {
        let _ = writeln!(f, "{}", note);
    }
}

#[tauri::command]
fn show_panel(app: AppHandle) {
    dbg_show("show_panel called");
    if let Some(win) = app.get_webview_window("panel") {
        mark_panel_shown();
        // 原版 `toggle()`：小方块在任务栏上就弹在它正上方，没开就按记的位置
        place_above_pin(&win);
        let _ = win.show();
        let _ = win.set_always_on_top(true);
    }
}

/// 前端：配置面板 / 弹卡片 / 挑文件期间别因为失焦把面板收起来
#[tauri::command]
fn panel_hold(app: AppHandle, on: bool) {
    // 配置窗还开着的时候，别让「齿轮浮层收了」之类的消息把按住状态放掉，
    // 否则点一下配置窗（在面板外面）面板就自己收起来了
    if !on {
        if let Some(c) = app.get_webview_window("cfg") {
            if c.is_visible().unwrap_or(false) {
                set_hold(true);
                return;
            }
        }
    }
    set_hold(on);
    if on {
        mark_panel_shown();
    }
}

#[tauri::command]
fn hide_panel(app: AppHandle) {
    dbg_show("cmd: hide_panel");
    // 刚弹出来的头 900ms 不算「点外面」：窗口这时候还在拿焦点，
    // 前端会因为一次 blur 就把自己收掉，用户看到的就成了"双击没反应"。
    let fresh = panel_shown_at()
        .map(|at| at.elapsed().as_millis() < 900)
        .unwrap_or(false);
    if fresh || is_held() {
        return;
    }
    if let Some(win) = app.get_webview_window("panel") {
        let _ = win.hide();
    }
}

#[tauri::command]
fn toast(app: AppHandle, text: String, kind: String) {
    let _ = app.emit("toast", serde_json::json!({ "text": text, "kind": kind }));
}

#[tauri::command]
fn app_info() -> Value {
    serde_json::json!({
        "version": config::APP_VERSION,
        "build": config::APP_BUILD,
        "versionText": config::version_text(),
        "dataDir": config::data_dir().to_string_lossy().to_string(),
        // 调试用：JEILY_RS_CFG=1 启动就把配置面板摊开（填数字直达某页），方便截图核对
        "openCfg": std::env::var("JEILY_RS_CFG").is_ok(),
        "openGear": std::env::var("JEILY_RS_GEAR").is_ok(),
        "openCfgTop": std::env::var("JEILY_RS_CFG").ok()
            .and_then(|v| v.trim().parse::<usize>().ok())
            .unwrap_or(0),
        "cfgTab": std::env::var("JEILY_RS_CFG").unwrap_or_default(),
        // 调试用：JEILY_RS_BOARDS=1 时只摊桌面窗口，主面板不自动弹出来（免得挡人）
        "openBoards": std::env::var("JEILY_RS_BOARDS").is_ok()
            || std::env::var("JEILY_RS_UI_TEST").is_ok(),
        // 调试用：前端交互自测在跑（板子那一侧的「单击即开」在测试里不能真开程序）
        "uiTest": std::env::var("JEILY_RS_UI_TEST").is_ok(),
        // 调试用：JEILY_RS_HELP=1 启动就把「?」使用说明摊开（截图核对用）
        "openHelp": std::env::var("JEILY_RS_HELP").is_ok(),
    })
}

/// 拖动无边框窗口：不走 Tauri 的 drag-region（那条路依赖 ACL + 注入脚本，出问题就悄悄不灵），
/// 直接像普通 Win32 程序那样：ReleaseCapture 之后发一发 WM_NCLBUTTONDOWN(HTCAPTION)，
/// 系统自己接管拖动。只在左键确实按着时动手（别在没人按时把窗口甩出去）。
static DRAG_CALLS: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);

#[tauri::command]
fn drag_calls() -> u64 {
    DRAG_CALLS.load(std::sync::atomic::Ordering::Relaxed) as u64
}

#[tauri::command]
fn drag_self(window: tauri::WebviewWindow) -> bool {
    use windows::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, ReleaseCapture, VK_LBUTTON};
    use windows::Win32::UI::WindowsAndMessaging::{
        PostMessageW, HTCAPTION, WM_NCLBUTTONDOWN,
    };
    // 自测用：前端「该拖的地方才拖」靠这个计数验证（点分页标签不该跳到这儿）
    DRAG_CALLS.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let Ok(h) = window.hwnd() else {
        return false;
    };
    let down = (unsafe { GetAsyncKeyState(VK_LBUTTON.0 as i32) } as u16 & 0x8000) != 0;
    if !down {
        return false;
    }
    unsafe {
        let _ = ReleaseCapture();
        let _ = PostMessageW(
            Some(windows::Win32::Foundation::HWND(h.0)),
            WM_NCLBUTTONDOWN,
            windows::Win32::Foundation::WPARAM(HTCAPTION as usize),
            windows::Win32::Foundation::LPARAM(0),
        );
    }
    true
}

#[tauri::command]
fn quit_app(app: AppHandle) {    // 用户主动退出：写暂停标记，服务在同一开机周期内别把我们拉回来
    jeily_rs::service::set_pause();
    app.exit(0);
}

// ---------------------------------------------------------------- 桌面窗口（板子）

fn board_size_to(app: &AppHandle, view: &Value) {
    let label = view["index"].as_u64().map(|i| format!("board-{}", i)).unwrap_or_default();
    if let Some(win) = app.get_webview_window(&label) {
        let w = view["width"].as_f64().unwrap_or(240.0);
        let h = view["height"].as_f64().unwrap_or(240.0);
        let _ = win.set_size(tauri::LogicalSize::new(w, h));
    }
}

fn open_board(app: &AppHandle, index: usize) {
    let label = format!("board-{}", index);
    if let Some(win) = app.get_webview_window(&label) {
        let _ = win.show();
        return;
    }
    let dir = config::data_dir();
    let v = board::open_view(&dir, index);
    let w = v["width"].as_f64().unwrap_or(240.0);
    let h = v["height"].as_f64().unwrap_or(240.0);
    let built = WebviewWindowBuilder::new(
        app,
        &label,
        WebviewUrl::App("index.html".into()),
    )
    .title("Jeily")
    .inner_size(w, h)
    .min_inner_size(120.0, 80.0)
    .decorations(false)
    .transparent(true)
    .shadow(false)
    .skip_taskbar(true)
    // 原版桌面窗口不置顶（desktwin.py 的 flags 只有 Tool|FramelessWindowHint|NoDropShadowWindowHint），
    // 这里原来多写了 always_on_top(true)，结果板子一直压在别的窗口上面挡路。
    .always_on_top(false)
    .resizable(true)
    .visible(false)
    .build();
    match built {
        Ok(win) => {
            if let (Some(x), Some(y)) = (v["x"].as_f64(), v["y"].as_f64()) {
                let _ = win.set_position(tauri::LogicalPosition::new(x, y));
            }
            let _ = win.show();
            // 板子也要能接虚拟项（此电脑/网络/控制面板）拖进来
            dnd_attach(&app.clone(), &win);
        }
        Err(e) => {
            let log = std::env::temp_dir().join("jeily_rs_board.log");
            let _ = std::fs::write(log, format!("board {} 建窗失败：{}", index, e));
        }
    }
}

#[tauri::command]
fn board_view(index: usize) -> Value {
    let dir = config::data_dir();
    board::open_view(&dir, index)
}

#[tauri::command]
fn board_open(app: AppHandle, index: usize) -> Value {
    open_board(&app, index);
    let dir = config::data_dir();
    board::open_view(&dir, index)
}

#[tauri::command]
fn board_open_all(app: AppHandle) -> Value {
    let dir = config::data_dir();
    let cfg = config::load_config(&dir);
    let wins = board::windows(&cfg);
    let mut out = Vec::new();
    for (i, win) in wins.iter().enumerate() {
        if win["visible"].as_bool().unwrap_or(true) {
            open_board(&app, i);
            out.push(i);
        }
    }
    serde_json::json!({ "opened": out })
}

#[tauri::command]
fn board_close(app: AppHandle, index: usize) {
    if let Some(win) = app.get_webview_window(&format!("board-{}", index)) {
        let _ = win.hide();
    }
}

#[tauri::command]
fn board_set(app: AppHandle, index: usize, key: String, value: Value) -> Value {
    let dir = config::data_dir();
    let v = board::set_field(&dir, index, &key, value);
    if matches!(key.as_str(), "cols" | "rows" | "icon" | "gap_x" | "gap_y" | "title_bar") {
        board_size_to(&app, &v);
    }
    let _ = app.emit("board-refresh", serde_json::json!({ "index": index }));
    v
}

#[tauri::command]
fn board_add(app: AppHandle, index: usize, paths: Vec<String>, mode: Option<String>) -> Value {
    let dir = config::data_dir();
    let v = board::add(&dir, index, &paths, mode.as_deref().unwrap_or("copy"));
    board_size_to(&app, &v["view"]);
    let _ = app.emit("board-refresh", serde_json::json!({ "index": index }));
    v
}

#[tauri::command]
fn board_remove(app: AppHandle, index: usize, paths: Vec<String>) -> Value {
    let dir = config::data_dir();
    let v = board::remove(&dir, index, &paths);
    let _ = app.emit("board-refresh", serde_json::json!({ "index": index }));
    v
}

#[tauri::command]
fn board_rename(app: AppHandle, index: usize, path: String, name: String) -> Value {
    let dir = config::data_dir();
    let v = board::rename(&dir, index, &path, &name);
    let _ = app.emit("board-refresh", serde_json::json!({ "index": index }));
    v
}

#[tauri::command]
fn board_save_pos(app: AppHandle, index: usize, x: i64, y: i64) -> bool {
    let dir = config::data_dir();
    let ok = board::save_pos(&dir, index, x, y);
    let _ = app.emit("board-pos-saved", serde_json::json!({ "index": index, "x": x, "y": y }));
    ok
}

/// 右键「清理 board 里没用的东西」：把板子夹子里没人引用的东西收进回收站。
#[tauri::command]
fn board_sweep() -> Value {
    let dir = config::data_dir();
    let cfg = config::load_config(&dir);
    let gone = board::sweep(&dir, &cfg);
    serde_json::json!({ "gone": gone, "count": gone.len() })
}

#[tauri::command]
fn board_delete(app: AppHandle, index: usize) -> Value {
    if let Some(win) = app.get_webview_window(&format!("board-{}", index)) {
        let _ = win.destroy();
    }
    let dir = config::data_dir();
    board::remove_panel(&dir, index)
}

#[tauri::command]
fn board_new(app: AppHandle) -> Value {
    let dir = config::data_dir();
    let cfg = config::load_config(&dir);
    let count = board::windows(&cfg).len();
    let _ = app.emit("board-changed", serde_json::json!({ "count": count }));
    serde_json::json!({ "count": count })
}

/// ＋ 添加桌面窗口：真加一块空白板并开出来
#[tauri::command]
fn board_add_panel(app: AppHandle) -> Value {
    let dir = config::data_dir();
    let out = board::add_panel(&dir);
    if let Some(i) = out["index"].as_u64() {
        open_board(&app, i as usize);
    }
    out
}

/// 外观浮层刚开出来的时间（用来忽略"还没拿到焦点就失焦"的那一下）
static GEAR_AT: std::sync::Mutex<Option<std::time::Instant>> = std::sync::Mutex::new(None);

fn gear_shown_at() -> Option<std::time::Instant> {
    *GEAR_AT.lock().unwrap()
}

fn mark_gear_shown() {
    *GEAR_AT.lock().unwrap() = Some(std::time::Instant::now());
}

/// 主面板是刚弹出来的？头 500ms 里的失焦不算「点外面」（窗口还没拿到焦点就会先失焦一次）。
static PANEL_AT: Mutex<Option<std::time::Instant>> = Mutex::new(None);

fn panel_shown_at() -> Option<std::time::Instant> {
    *PANEL_AT.lock().unwrap()
}

fn mark_panel_shown() {
    *PANEL_AT.lock().unwrap() = Some(std::time::Instant::now());
}

/// 前端按住「别因为失焦收起」：配置面板 / 选择卡片 / 挑文件 / 外观浮层开着的时候。
static HOLD: Mutex<bool> = Mutex::new(false);

fn set_hold(on: bool) {
    *HOLD.lock().unwrap() = on;
}

fn is_held() -> bool {
    *HOLD.lock().unwrap()
}

/// 刚因为「在面板外面按了一下」收起来的那一下（原版 closed_by_outside 的同一手）：
/// 托盘/小方块紧跟着的这次 toggle 不能再把面板打开，否则点一下等于没点。
static OUTSIDE_AT: Mutex<Option<std::time::Instant>> = Mutex::new(None);

fn mark_outside_closed() {
    *OUTSIDE_AT.lock().unwrap() = Some(std::time::Instant::now());
}

fn closed_by_outside() -> bool {
    OUTSIDE_AT
        .lock()
        .unwrap()
        .map(|at| at.elapsed().as_millis() < 400)
        .unwrap_or(false)
}

/// 说明窗口有没有真正拿到过焦点（新窗刚建时也会报一次失焦，不能据此自己关掉）
static HELP_FOCUSED: Mutex<bool> = Mutex::new(false);

fn set_help_focused(on: bool) {
    *HELP_FOCUSED.lock().unwrap() = on;
}

/// 「?」使用说明：跟原程序一样是另开一个对话框窗口（640 × 屏高），不是塞在主面板里。
#[tauri::command]
fn open_help(app: AppHandle) {
    let handle = app.clone();
    std::thread::spawn(move || open_help_now(handle));
}

/// 原版 `PrefsDialog` 是 `exec()` 的模态框，配置窗因此一直压在最上面（Tauri 里靠
/// `always_on_top` 顶着主面板）。说明窗口是它的模态子框，得压在它**上面**：
/// 打开说明时把配置窗那层置顶先摘掉，再把说明窗插到配置窗紧上头；说明关了把置顶戴回去。
/// 这样说明窗不会被配置窗盖住，也不会像常驻置顶那样挡住别人的程序。
fn win_topmost(win: &tauri::WebviewWindow, on: bool) {
    if let Ok(h) = win.hwnd() {
        unsafe {
            let _ = SetWindowPos(
                h,
                Some(if on { HWND_TOPMOST } else { HWND_NOTOPMOST }),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
        }
    }
}

/// 把窗口提到**普通窗口层**的最上面：先置顶再立刻摘掉置顶。
/// 结果不是常驻 topmost（不会压在别人的程序上让人点不到），但在同一层里排最前。
fn raise_window(win: &tauri::WebviewWindow) {
    if let Ok(h) = win.hwnd() {
        unsafe {
            let _ = SetWindowPos(
                h,
                Some(HWND_TOPMOST),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
            let _ = SetWindowPos(
                h,
                Some(HWND_NOTOPMOST),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
        }
    }
}

fn help_sink_cfg(app: &AppHandle) {
    if let Some(c) = app.get_webview_window("cfg") {
        if c.is_visible().unwrap_or(false) {
            win_topmost(&c, false);
        }
    }
}

/// 把说明窗提到最前（配置窗上也一样）。`hWndInsertAfter` 指的是「插到谁后面」，
/// 直接传配置窗反而会排到它下面，所以走「先置顶再摘置顶」这条老路：
/// 结果是说明窗落在普通窗口层的最上面，配置窗在它下面，别家程序照样能盖住它们。
fn help_above_cfg(app: &AppHandle) {
    let Some(h) = app.get_webview_window("help") else {
        return;
    };
    let cfg_visible = app
        .get_webview_window("cfg")
        .map(|c| c.is_visible().unwrap_or(false))
        .unwrap_or(false);
    if !cfg_visible {
        return;
    }
    if let Ok(hh) = h.hwnd() {
        unsafe {
            let _ = SetWindowPos(
                hh,
                Some(HWND_TOPMOST),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
            let _ = SetWindowPos(
                hh,
                Some(HWND_NOTOPMOST),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
        }
    }
}

fn help_restore_cfg(app: &AppHandle) {
    if let Some(c) = app.get_webview_window("cfg") {
        if c.is_visible().unwrap_or(false) {
            // 配置窗不再常驻置顶，这里也只把它顶回普通层最上，别又变成压别人程序的浮层
            raise_window(&c);
            let _ = c.set_focus();
        }
    }
}

/// 关说明窗口：后端来做（前端那次 hide 经 WebView2 偶发不生效，用户点了「知道了」没反应）。
#[tauri::command]
fn help_close(app: AppHandle) {
    if let Some(w) = app.get_webview_window("help") {
        let _ = w.hide();
    }
    help_restore_cfg(&app);
    set_help_focused(false);
    set_hold(false);
}

fn open_help_now(app: AppHandle) {
    dbg_show("open_help_now enter");
    set_hold(true);
    set_help_focused(false);
    if let Some(w) = app.get_webview_window("help") {
        let _ = w.show();
        help_sink_cfg(&app);
        help_above_cfg(&app);
        let _ = w.set_focus();
        return;
    }
    let scale = app
        .get_webview_window("panel")
        .and_then(|p| p.scale_factor().ok())
        .unwrap_or(1.0);
    // 屏幕逻辑高扣掉任务栏再留点余量；不足 640 就按屏高走
    let avail = (screen_h_logical(scale) - 140.0).clamp(420.0, 660.0);
    dbg_show(&format!("open_help: scale={} avail={}", scale, avail));
    let built = WebviewWindowBuilder::new(&app, "help", WebviewUrl::App("index.html".into()))
        .title("Jeily · 使用说明")
        // 原版 `build_help_dialog`：resize(780, 680)、最小 680×560
        .inner_size(780.0, avail.clamp(560.0, 680.0))
        // 老老实实用系统标题栏：无边框 + 透明的大窗口在这套 WebView2 上会变成「看不见
        // 又点不到下面任何东西」的一层膜，用户只能靠杀进程脱身。系统边框自带 ×、拖动、
        // Alt+F4，也不会透出下面的窗口。
        .decorations(true)
        .transparent(false)
        .shadow(true)
        .skip_taskbar(false)
        .resizable(true)
        .min_inner_size(680.0, 560.0)
        .visible(false)
        .build();
    match built {
        Ok(w) => {
            dbg_show("open_help: built ok");
            let _ = w.center();
            let _ = w.show();
            help_sink_cfg(&app);
            help_above_cfg(&app);
            let _ = w.set_focus();
            dbg_show(&format!("open_help: shown visible={:?}", w.is_visible()));
        }
        Err(err) => {
            dbg_show(&format!("open_help: build err {}", err));
            let _ = std::fs::write(
                std::env::temp_dir().join("jeily_rs_help.log"),
                format!("build help failed: {}", err),
            );
            set_hold(false);
        }
    }
}

/// 主屏逻辑高（按 dpi 缩放折算，给「浮层刚开 400ms 内别收」和帮助窗口定高用）
fn screen_h_logical(scale: f64) -> f64 {
    use windows::Win32::UI::WindowsAndMessaging::{
        GetSystemMetrics, SM_CYSCREEN,
    };
    let h = unsafe { GetSystemMetrics(SM_CYSCREEN) } as f64;
    if h <= 0.0 {
        return 720.0;
    }
    // GetSystemMetrics 已经是按 DPI 感知算的物理像素；除以缩放回到逻辑像素
    let s = if scale > 0.0 { scale } else { 1.0 };
    h / s
}

/// 板子上的齿轮：打开「捷易理 · 配置」并停在这块板那一页（原版 `_open_prefs_for_window`）
#[tauri::command]
fn open_cfg_for_board(app: AppHandle, index: usize) {
    // 配置面板长在「主按钮那块」上：先把主面板切回第 0 块，别在副本上弹
    let state = app.state::<App>();
    switch_panel(&state, 0);
    let _ = app.emit("panel-refresh", json!({}));
    let a = app.clone();
    let top = index as i32 + 1;
    std::thread::spawn(move || open_cfg_now(a, top));
}

/// 齿轮的外观浮层（原程序是 QMenu：左上角摆在齿轮按钮**左下角**往下 4px，宽 350、高随内容）
#[tauri::command]
fn open_gear(app: AppHandle, ax: Option<f64>, ay: Option<f64>) {
    // 建窗放到独立线程里做（跟板子那条成功路数一致，命令线程里直接 build 会卡住）
    let a = app.clone();
    std::thread::spawn(move || open_gear_now(a, ax, ay));
}

/// 浮层宽度照原版 `_desk-gear-shot` 量出来的 350（内容 330 + 两侧 10）
const GEAR_W: f64 = 350.0;
/// 原版内容高 302（九行 + 行距 10 + 上下 8/10）
const GEAR_H: f64 = 302.0;

fn gear_size_file() -> std::path::PathBuf {
    config::data_dir().join("gear.size")
}

fn gear_saved_height() -> f64 {
    std::fs::read_to_string(gear_size_file())
        .ok()
        .and_then(|t| t.trim().split_once('x').map(|(_, h)| h.to_string()))
        .and_then(|h| h.parse::<f64>().ok())
        .filter(|h| *h > 80.0)
        .unwrap_or(GEAR_H)
}

fn open_gear_now(app: AppHandle, ax: Option<f64>, ay: Option<f64>) {
    // 浮层是另开的窗口，弹出来会把主面板的焦点抢走：先按住「别因为失焦收起」，
    // 等浮层收掉再放开（不然点一下齿轮面板就没了）。
    set_hold(true);
    mark_panel_shown();
    // 面板逻辑坐标；浮层左上角 = 面板原点 + 齿轮按钮左下（前端给的 CSS 像素）
    let (px, py, scale) = match app.get_webview_window("panel") {
        Some(p) => {
            let s = p.scale_factor().unwrap_or(1.0);
            let pos = p.outer_position().unwrap_or_default();
            (pos.x as f64 / s, pos.y as f64 / s, s)
        }
        None => (200.0, 200.0, 1.0),
    };
    let w = GEAR_W;
    let h = gear_saved_height();
    let ax = ax.unwrap_or(GEAR_W - 38.0).max(0.0);
    let ay = ay.unwrap_or(36.0).max(0.0);
    let mut x = px + ax;
    let mut y = py + ay;
    // 夹进那块屏幕的可用区；下面放不下就翻到按钮上方（Qt QMenu 也是这么翻的）
    if let Some((l, t, r, b)) = work_area_at((x * scale) as i32, (y * scale) as i32) {
        let (l, t, r, b) = (
            l as f64 / scale,
            t as f64 / scale,
            r as f64 / scale,
            b as f64 / scale,
        );
        if y + h > b && (py + ay - 4.0 - h) >= t {
            y = py + ay - 4.0 - h;
        }
        if x + w > r {
            x = (r - w).max(l);
        }
        if y + h > b {
            y = (b - h).max(t);
        }
        if x < l {
            x = l;
        }
        if y < t {
            y = t;
        }
    }
    if let Some(win) = app.get_webview_window("gear") {
        *GEAR_AT.lock().unwrap() = Some(std::time::Instant::now());
        // 复用也重新摆位置：面板被拖过以后浮层不能还钉在旧地方
        let _ = win.set_size(tauri::LogicalSize::new(w, h));
        let _ = win.set_position(tauri::LogicalPosition::new(x, y));
        // 窗口是常驻复用的，页面里的皮肤/数值会过期：先让它按最新配置重画，再露面
        let _ = win.eval("window.gearRefresh && window.gearRefresh()");
        std::thread::sleep(std::time::Duration::from_millis(90));
        let _ = win.show();
        let _ = win.set_focus();
        return;
    }
    let built = WebviewWindowBuilder::new(
        &app,
        "gear",
        WebviewUrl::App("index.html".into()),
    )
    .title("Jeily 菜单")
    .decorations(false)
    .transparent(true)
    .shadow(false)
    .skip_taskbar(true)
    .always_on_top(true)
    .resizable(false)
    .visible(false)
    .inner_size(w, h)
    .position(x, y)
    .build();
    match built {
        Ok(win) => {
            let _ = scale;
            mark_gear_shown();
            let _ = win.show();
            let _ = std::fs::write(
                config::data_dir().join("gear.log"),
                format!("gear ok url={:?}\n", win.url()),
            );
            // 调试截图时不抢焦点，免得打断用户
            if std::env::var("JEILY_RS_GEAR").is_err() {
                let _ = win.set_focus();
            }
        }
        Err(e) => {
            let _ = std::fs::write(
                config::data_dir().join("gear.log"),
                format!("gear 建窗失败：{}", e),
            );
        }
    }
}

/// 前端量出来的内容高：浮层按内容撑高（原版 QMenu 是 setDefaultWidget + adjustSize = 350×302）
#[tauri::command]
fn gear_fit(app: AppHandle, height: f64) {
    let h = height.clamp(120.0, 900.0);
    let Some(w) = app.get_webview_window("gear") else {
        return;
    };
    let _ = w.set_size(tauri::LogicalSize::new(GEAR_W, h));
    let _ = std::fs::write(gear_size_file(), format!("{}x{}", GEAR_W, h));
    // 变高以后底下可能伸出屏幕，夹回来
    if let Ok(pos) = w.outer_position() {
        let s = w.scale_factor().unwrap_or(1.0);
        if let Some((l, t, r, b)) = work_area_at(pos.x, pos.y) {
            let (l, t, r, b) = (
                l as f64 / s,
                t as f64 / s,
                r as f64 / s,
                b as f64 / s,
            );
            let x = pos.x as f64 / s;
            let y = pos.y as f64 / s;
            let mut nx = x;
            let mut ny = y;
            if nx + GEAR_W > r {
                nx = (r - GEAR_W).max(l);
            }
            if ny + h > b {
                ny = (b - h).max(t);
            }
            if (nx - x).abs() > 0.5 || (ny - y).abs() > 0.5 {
                let _ = w.set_position(tauri::LogicalPosition::new(nx, ny));
            }
        }
    }
}

/// 浮层里点「程序配置」：收掉浮层，另开配置窗（原版 Qt 是 QMenu 关掉再弹 QDialog）
#[tauri::command]
fn gear_cfg(app: AppHandle) {
    let a = app.clone();
    std::thread::spawn(move || {
        open_cfg_now(a, 0);
        if let Some(w) = app.get_webview_window("gear") {
            let _ = w.hide();
        }
    });
}

/// 开配置时把面板窗口撑到够放 900px 的表单，关掉再缩回主面板原尺寸
/* ------------------------------------------------ 「捷易理 · 配置」独立窗口
 *
 * 原版（main.py `_open_prefs` + `_center_dialog`）是一个独立的 QDialog：摆在那块板/鼠标所在
 * 那一屏的正中，跟主面板是两个窗口 —— 面板在原地不动，配置面板自己浮上来。
 * 早期 RS 版偷懒把它塞进主面板窗口里（先把面板挪到正中再撑大），结果就是用户看到的
 * 「面板飘飞到屏幕正中」+「卡片外一圈大黑边」。这里改成跟原版一样另开一个窗口（label=cfg）：
 *   · 尺寸按内容自适应（900 宽，高随这一页的内容走，照 `_sync_min_size`）
 *   · 位置：鼠标所在那一屏的可用区域正中（照 `_center_dialog`）
 *   · 面板那边只按住「别因为失焦收起」，关掉配置再放开
 */

/// 这次要停在哪一页（前端 boot 起来时先取一次；之后靠 open-cfg 事件换页）
static CFG_TOP_PENDING: Mutex<i32> = Mutex::new(0);

/// 调试：配置窗的开合/尺寸/耗时记一行（只有开着 JEILY_RS_DEBUG / JEILY_RS_CFG 才写）
fn cfg_dbg(msg: &str) {
    if std::env::var("JEILY_RS_DEBUG").is_err() && std::env::var("JEILY_RS_CFG").is_err() {
        return;
    }
    use std::io::Write;
    let ms = CFG_T0
        .get_or_init(|| std::time::Instant::now())
        .elapsed()
        .as_millis();
    let _ = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(config::data_dir().join("cfg.log"))
        .and_then(|mut f| writeln!(f, "[{ms}ms] {msg}"));
}

static CFG_T0: std::sync::OnceLock<std::time::Instant> = std::sync::OnceLock::new();

/// 配置窗当前记着的页号（换页时前端会回写，切到别的窗口再回来还能停在原地）
#[tauri::command]
fn cfg_pending_top() -> i32 {
    *CFG_TOP_PENDING.lock().unwrap()
}

/// 摆到鼠标那一屏的正中（照 `_center_dialog`：多屏时别甩到两屏之间的空白区）
fn center_cfg(win: &tauri::WebviewWindow) {
    use windows::Win32::Foundation::POINT;
    use windows::Win32::UI::WindowsAndMessaging::GetCursorPos;
    let mut pt = POINT::default();
    let ok = unsafe { GetCursorPos(&mut pt) }.is_ok();
    let (x, y) = if ok { (pt.x, pt.y) } else { (0, 0) };
    let Some((wl, wt, wr, wb)) = work_area_at(x, y) else {
        let _ = win.center();
        return;
    };
    let scale = win.scale_factor().unwrap_or(1.0);
    let size = win
        .outer_size()
        .map(|s| (s.width as f64 / scale, s.height as f64 / scale))
        .unwrap_or((924.0, 700.0));
    let (ww, wh) = (wr - wl, wb - wt);
    let px = wl + ((ww - (size.0 * scale) as i32).max(0) / 2);
    let py = wt + ((wh - (size.1 * scale) as i32).max(0) / 2);
    let _ = win.set_position(tauri::LogicalPosition::new(
        px as f64 / scale,
        py as f64 / scale,
    ));
}

fn build_cfg_window(app: &AppHandle) -> Option<tauri::WebviewWindow> {
    WebviewWindowBuilder::new(app, "cfg", WebviewUrl::App("index.html".into()))
        .title("Jeily · 配置")
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .skip_taskbar(true)
        // 不能常驻置顶：这块有 900 多宽，一置顶就把下面别的程序（比如奇奇邮的侧栏）
        // 整片压住，用户点哪儿都点不动。压在面板上面改用「临时摘面板置顶 + raise_window」。
        .always_on_top(false)
        .resizable(false)
        .visible(false)
        .focused(false)
        .inner_size(924.0, 700.0)
        .build()
        .ok()
}

/// 打开配置面板并停在 top 那一页（托盘「配置…」、面板右键、板子齿轮都走这里）
fn open_cfg_now(app: AppHandle, top: i32) {
    *CFG_TOP_PENDING.lock().unwrap() = top;
    cfg_dbg(&format!("open top={top} existing={}", app.get_webview_window("cfg").is_some()));
    set_hold(true);
    mark_panel_shown();
    if let Some(w) = app.get_webview_window("cfg") {
        let _ = w.show();
        // 配置窗不常驻置顶（置顶会压住下面别的程序，比如奇奇邮的侧栏整片点不到）。
        // 它要压在面板上面，所以先把主面板的置顶临时摘掉，再把配置窗提到普通层最上面；
        // 关配置窗时由 cfg_close 把面板的置顶戴回去。
        if let Some(p) = app.get_webview_window("panel") {
            win_topmost(&p, false);
        }
        win_topmost(&w, false);
        raise_window(&w);
        // 说明窗还开着就别让它被压下去（原版是模态框，父窗一直在子框底下）
        help_above_cfg(&app);
        // 每次弹都摆回正中（原版每次都是新建 QDialog、摆到屏正中）
        center_cfg(&w);
        let _ = w.set_focus();
        // 页面一直在跑（启动预热时就建好、WebView2 不再挂起），60ms 那发生效；
        // 420ms 再补一发只为极端情况（首帧还没来得及挂监听）
        let a = app.clone();
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(60));
            let _ = a.emit_to("cfg", "open-cfg", json!({ "top": top }));
            std::thread::sleep(std::time::Duration::from_millis(420));
            let _ = a.emit_to("cfg", "open-cfg", json!({ "top": top }));
        });
        return;
    }
    std::thread::spawn(move || match build_cfg_window(&app) {
        Some(w) => {
            let first = *CFG_TOP_PENDING.lock().unwrap();
            let a = app.clone();
            std::thread::spawn(move || {
                // 页面起来前先亮窗口（透明底 + 卡片自己收紧），免得用户以为没反应
                std::thread::sleep(std::time::Duration::from_millis(160));
                let _ = w.show();
                // 同 open 分支：面板置顶临时摘掉，配置窗只在普通层里排最前
                if let Some(p) = a.get_webview_window("panel") {
                    win_topmost(&p, false);
                }
                win_topmost(&w, false);
                raise_window(&w);
                center_cfg(&w);
                let _ = w.set_focus();
                std::thread::sleep(std::time::Duration::from_millis(120));
                let _ = a.emit_to("cfg", "open-cfg", json!({ "top": first }));
            });
        }
        None => {
            let _ = std::fs::write(
                config::data_dir().join("cfg.log"),
                "cfg window build fail\n",
            );
        }
    });
}

/// 打开（托盘 / 端口右键调过来）
#[tauri::command]
fn cfg_open(app: AppHandle, top: Option<i32>) {
    open_cfg_now(app, top.unwrap_or(0));
}

/// 前端按内容量出来的尺寸：窗口跟着卡片收紧，并重新居中
#[tauri::command]
fn cfg_fit(app: AppHandle, width: f64, height: f64) {
    let Some(w) = app.get_webview_window("cfg") else {
        return;
    };
    let scale = w.scale_factor().unwrap_or(1.0);
    let (mut ww, mut hh) = (width.max(420.0), height.max(220.0));
    if let Some((wl, wt, wr, wb)) = w
        .outer_position()
        .ok()
        .and_then(|p| work_area_at(p.x + 8, p.y + 8))
    {
        let max_w = (wr - wl) as f64 / scale - 16.0;
        let max_h = (wb - wt) as f64 / scale - 16.0;
        ww = ww.min(max_w);
        hh = hh.min(max_h);
    }
    let _ = w.set_size(tauri::LogicalSize::new(ww, hh));
    // 换 tab 时高度会变：跟原版一样，左上角不动（用户自己拖过就留在那儿），只夹回可用区
    if let Ok(p) = w.outer_position() {
        if let Some((wl, wt, wr, wb)) = work_area_at(p.x + 8, p.y + 8) {
            let max_x = (wr - (ww * scale) as i32).max(wl);
            let max_y = (wb - (hh * scale) as i32).max(wt);
            let nx = p.x.min(max_x).max(wl);
            let ny = p.y.min(max_y).max(wt);
            if nx != p.x || ny != p.y {
                let _ = w.set_position(tauri::LogicalPosition::new(
                    nx as f64 / scale,
                    ny as f64 / scale,
                ));
            }
        }
    }
    let pos = w.outer_position().unwrap_or_default();
    cfg_dbg(&format!(
        "fit {ww}x{hh} at {},{}{}",
        pos.x,
        pos.y,
        if (width - ww).abs() > 1.0 || (height - hh).abs() > 1.0 {
            " (clamped)"
        } else {
            ""
        }
    ));
}

/// 关掉配置窗口：放开「别收起」，顺手让主面板按新配置重画一遍
#[tauri::command]
fn cfg_close(app: AppHandle) {
    cfg_dbg("close");
    if let Some(w) = app.get_webview_window("cfg") {
        let _ = w.hide();
    }
    set_hold(false);
    let _ = app.emit("panel-refresh", json!({}));
    if let Some(p) = app.get_webview_window("panel") {
        // 配置窗开着的时候把面板的置顶临时摘了，关掉时戴回去（面板本来就该一直在最前）
        win_topmost(&p, true);
        if p.is_visible().unwrap_or(false) {
            let _ = p.set_focus();
        }
    }
}

// ---------------------------------------------------------------- 任务栏按钮清单（照 pin_store.py）

#[tauri::command]
fn pins_view() -> Value {
    let dir = config::data_dir();
    let cfg = config::load_config(&dir);
    pins::view(&cfg)
}

/// 改某一枚的一项（place / size / offset / icon / icon_dir / hotkey）。
#[tauri::command]
fn pin_set(index: usize, key: String, value: Value) -> Value {
    let dir = config::data_dir();
    let mut cfg = config::load_config(&dir);
    let mut list = pins::ensure(&mut cfg);
    if index >= list.len() {
        return pins::view(&cfg);
    }
    let mut item = pins::norm(&list[index]);
    let allowed = ["place", "size", "offset", "icon", "icon_dir", "hotkey"];
    if !allowed.contains(&key.as_str()) {
        return pins::view(&cfg);
    }
    item[&key] = value;
    let clean = pins::norm(&item);
    list[index] = clean.clone();
    if index == 0 {
        pins::mirror(&mut cfg, &clean);
    }
    cfg["pins"] = Value::Array(list);
    config::save_config(&dir, &cfg);
    taskbar_pin::bump();
    pins::view(&cfg)
}

/// ＋ 创建副本：清单多一枚，同时把它那块面板（`panels\panelN.dat`）先落一份空白的，
/// 免得第一次点开它时还是一份借来的临时配置。
#[tauri::command]
fn pin_copy_add() -> Value {
    let dir = config::data_dir();
    let mut cfg = config::load_config(&dir);
    let mut list = pins::ensure(&mut cfg);
    if list.len() >= pins::MAX_PINS {
        return pins::view(&cfg);
    }
    let fresh = pins::new_copy(&list);
    list.push(fresh);
    cfg["pins"] = Value::Array(list.clone());
    config::save_config(&dir, &cfg);
    let index = list.len() - 1;
    let panel_cfg = panels::load(&dir, index, &cfg);
    panels::save(&dir, index, &panel_cfg);
    let _ = sync_shell_menu(&dir);
    taskbar_pin::bump();
    let mut out = pins::view(&cfg);
    out["index"] = json!(index);
    out
}

/// 删除副本（主按钮删不掉）：它那块面板和 `shortcuts\副本N` 一起进回收站，后面的往前挪一位。
#[tauri::command]
fn pin_copy_del(index: usize) -> Value {
    let dir = config::data_dir();
    let mut cfg = config::load_config(&dir);
    let mut list = pins::ensure(&mut cfg);
    if index == 0 || index >= list.len() {
        return pins::view(&cfg);
    }
    list.remove(index);
    cfg["pins"] = Value::Array(list);
    config::save_config(&dir, &cfg);
    panels::remove_copy_assets(&dir, index);
    panels::shift_panels(&dir, index);
    panels::drop_panel(&dir, config::MAX_PANELS - 1);
    let _ = sync_shell_menu(&dir);
    taskbar_pin::bump();
    let mut out = pins::view(&cfg);
    out["index"] = json!(index.saturating_sub(1));
    out
}

/// 切主面板开的是哪一块（任务栏小方块 / 托盘点开时用）
#[tauri::command]
fn panel_switch(app: AppHandle, index: usize) -> Value {
    let state = app.state::<App>();
    switch_panel(&state, index);
    let v = {
        let book = state.book();
        book.view()
    };
    let _ = app.emit("panel-switched", json!({ "panel": v["panel"] }));
    v
}

// ---------------------------------------------------------------- 资源管理器右键菜单

/// 菜单该列几块面板：每块面板的名字 + 它自己的页名（内部改动时用来重写菜单）。
fn menu_groups(dir: &std::path::Path) -> Value {
    let cfg = config::load_config(dir);
    let list = pins::load(&cfg);
    let copies = list.len().saturating_sub(1).min(config::MAX_PANELS - 1);
    let mut groups = vec![{
        let book = Book::open(dir.to_path_buf(), 0);
        json!({ "name": config::APP_NAME, "pages": book.page_titles() })
    }];
    for index in 1..=copies {
        let book = Book::open(dir.to_path_buf(), index);
        groups.push(json!({
            "name": format!("副本 {}", index),
            "pages": book.page_titles(),
        }));
    }
    Value::Array(groups)
}

fn sync_shell_menu(dir: &std::path::Path) -> bool {
    if !shell_menu::installed() {
        return false;
    }
    shell_menu::install(&menu_groups(dir))
}

#[tauri::command]
fn shell_menu_state() -> Value {
    json!({ "installed": shell_menu::installed() })
}

/// 点一下就装好 / 再点一下撤掉（页名跟面板标签页同步）。
#[tauri::command]
fn shell_menu_toggle(on: bool) -> Value {
    let dir = config::data_dir();
    if on {
        // 装着的时候顺手把冻结版（PyQt）留下的「复制到 Jeily」「移动到 Jeily」清掉
        shell_menu::clean_legacy();
        shell_menu::install(&menu_groups(&dir));
    } else {
        shell_menu::remove_all();
    }
    json!({ "installed": shell_menu::installed() })
}

/// 菜单里点了某页：把文件 / 文件夹登记进那一块的某一页。
#[tauri::command]
fn add_to_page(app: AppHandle, panel: usize, page: usize, paths: Vec<String>, mode: String) -> Value {
    let state = app.state::<App>();
    switch_panel(&state, panel);
    let (added, total) = {
        let mut book = state.book();
        let added = book.add_paths(&paths, &mode);
        for p in &added {
            book.set_page(p, page);
        }
        book.save();
        let total = book.view();
        (added, total)
    };
    let _ = app.emit("panel-refresh", json!({}));
    json!({ "added": added, "view": total })
}

fn pick_icon_file() -> Vec<String> {
    jeily_rs::dialogs::pick(false, true, "挑一张 .ico / .png 当任务栏图标")
        .into_iter()
        .map(|p| p.to_string_lossy().to_string())
        .collect()
}

#[tauri::command]
async fn pick_icon() -> Vec<String> {
    tauri::async_runtime::spawn_blocking(pick_icon_file)
        .await
        .unwrap_or_default()
}

/// 挑进来的图标拷进程序目录的某个子目录，返回落地路径；拷不动就原样返回。
fn store_icon(path: &str, sub: &str) -> String {
    let dir = config::data_dir();
    let src = std::path::Path::new(path);
    let ext = src
        .extension()
        .map(|e| e.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    if !matches!(ext.as_str(), "ico" | "png" | "jpg" | "jpeg" | "bmp") {
        return path.to_string();
    }
    let home = dir.join(sub);
    let _ = std::fs::create_dir_all(&home);
    let stem = src
        .file_stem()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "icon".into());
    let dest = home.join(format!("{}.{}", shellops::sanitize(&stem), ext));
    if std::fs::copy(src, &dest).is_ok() {
        dest.to_string_lossy().to_string()
    } else {
        path.to_string()
    }
}

/// 挑进来的图标拷进程序目录（`pin_icons\`），原图删了也不影响。
#[tauri::command]
fn pin_icon_store(path: String) -> Value {
    let stored = store_icon(&path, "pin_icons");
    json!({ "icon": stored, "dir": config::data_dir().join("pin_icons").to_string_lossy().to_string() })
}

/// 配置页那一格的预览图：没挑过图标就是内置的「方块 + 闪电」标
#[tauri::command]
fn pin_icon_preview(icon: String, side: Option<i32>) -> Option<String> {
    taskbar_pin::preview_data_url(&icon, side.unwrap_or(34))
}

/// 配置里任意一段原样读（`windows` 这类不常改的清单用得着）
#[tauri::command]
fn cfg_raw(key: String) -> Value {
    let dir = config::data_dir();
    let cfg = config::load_config(&dir);
    cfg.get(&key).cloned().unwrap_or(Value::Null)
}

/// 「取消」时把任务栏按钮清单整份写回去（照打开时的快照）。
#[tauri::command]
fn pins_restore(value: Value) -> Value {
    let dir = config::data_dir();
    let mut cfg = config::load_config(&dir);
    let list: Vec<Value> = value
        .as_array()
        .map(|a| a.iter().map(pins::norm).collect())
        .unwrap_or_default();
    if list.is_empty() {
        return pins::view(&cfg);
    }
    cfg["pins"] = Value::Array(list.clone());
    if let Some(first) = list.first() {
        pins::mirror(&mut cfg, first);
    }
    config::save_config(&dir, &cfg);
    taskbar_pin::bump();
    pins::view(&cfg)
}

#[tauri::command]
async fn pick_files() -> Vec<String> {
    tauri::async_runtime::spawn_blocking(|| {
        jeily_rs::dialogs::pick(false, true, "挑要加到这块面板上的文件")
            .into_iter()
            .map(|p| p.to_string_lossy().to_string())
            .collect::<Vec<_>>()
    })
    .await
    .unwrap_or_default()
}

#[tauri::command]
async fn pick_folder() -> Vec<String> {
    tauri::async_runtime::spawn_blocking(|| {
        jeily_rs::dialogs::pick(true, false, "挑一个文件夹加到这块面板上")
            .into_iter()
            .map(|p| p.to_string_lossy().to_string())
            .collect::<Vec<_>>()
    })
    .await
    .unwrap_or_default()
}

/// 托盘菜单和任务栏小方块的右键菜单共用这一套（原程序也是同一个菜单）
fn handle_menu_id(app: &AppHandle, id: &str) {
    match id {
        "prefs" => {
            // 原版是另开一个配置窗摆在屏幕正中，主面板原地不动（不跟着挪）
            let handle = app.clone();
            std::thread::spawn(move || open_cfg_now(handle, 0));
        }
        "addapp" => {
            let handle = app.clone();
            std::thread::spawn(move || {
                if let Some(w) = handle.get_webview_window("panel") {
                    let _ = w.show();
                    let _ = w.set_focus();
                }
                let _ = handle.emit("pick-add", json!({}));
            });
        }
        "opendir" => {
            let _ = shellops::launch(&config::data_dir().to_string_lossy(), false);
        }
        "autostart" => {
            let now = autostart_enabled();
            let want = !now;
            // 装/卸服务要管理员：提权拉起自己的 --service-install / --service-uninstall
            let spawned = autostart_set(want);
            let state = app.state::<App>();
            if spawned {
                // 勾先按用户意思改上，服务真装好之前不谎报；6 秒后按实际状态校准
                let guard = state.autostart_item.lock().unwrap();
                if let Some(item) = guard.as_ref() {
                    let _ = item.set_checked(want);
                }
                drop(guard);
                let app2 = app.clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_secs(6));
                    let real = autostart_enabled();
                    taskbar_pin::set_autostart_on(real);
                    let state = app2.state::<App>();
                    let guard = state.autostart_item.lock().unwrap();
                    if let Some(item) = guard.as_ref() {
                        let _ = item.set_checked(real);
                    }
                });
            } else {
                let _ = app.emit(
                    "toast",
                    json!({ "text": format!(
                        "没有拿到管理员权限，开机自启没改成。可以右键用管理员身份运行 {} --service-install",
                        std::env::current_exe().map(|p| p.to_string_lossy().to_string()).unwrap_or_default()
                    ), "kind": "warn" }),
                );
            }
        }
        "quit" => {
            {
                let state = app.state::<App>();
                let mut book = state.book();
                book.save();
            }
            // 自己点「退出」＝别让服务再拉起来
            jeily_rs::service::set_pause();
            // 事件循环偶尔会因为还有隐藏的 WebView2 窗口在做收尾而不放手，1.5 秒兜底硬退
            let _ = std::thread::spawn(|| {
                std::thread::sleep(std::time::Duration::from_millis(1500));
                std::process::exit(0);
            });
            app.exit(0);
        }
        _ => {}
    }
}

/// 任务栏小方块：建窗、按当前配置摆好，并把点击/右键菜单接回主程序
fn setup_pin(app: &AppHandle) {
    taskbar_pin::set_autostart_on(autostart_enabled());
    let left = app.clone();
    let _ = app.listen("pin-toggle", move |ev| {
        let idx = serde_json::from_str::<Value>(ev.payload())
            .ok()
            .and_then(|v| v["index"].as_i64())
            .unwrap_or(0)
            .max(0) as usize;
        let handle = left.clone();
        std::thread::spawn(move || pin_clicked(&handle, idx));
    });
    let menu = app.clone();
    let _ = app.listen("pin-menu", move |ev| {
        if let Ok(v) = serde_json::from_str::<Value>(ev.payload()) {
            if let Some(id) = v["id"].as_str() {
                handle_menu_id(&menu, id);
            }
        }
    });
    taskbar_pin::start(app.clone());
}

/// 点了任务栏第 N 枚方块：没开就切到那一块再摊开，开着且就是这一块就收起（跟原程序一致）
fn pin_clicked(app: &AppHandle, idx: usize) {
    let state = app.state::<App>();
    // 同上：这一下刚被轮询当成"点外面"收掉，就照收处理
    if closed_by_outside() {
        return;
    }
    let visible = app
        .get_webview_window("panel")
        .map(|w| w.is_visible().unwrap_or(false))
        .unwrap_or(false);
    let cur = {
        let book = state.book();
        book.panel
    };
    if visible && cur == idx {
        if let Some(w) = app.get_webview_window("panel") {
            let _ = w.hide();
        }
        return;
    }
    if cur != idx {
        switch_panel(&state, idx);
        let _ = app.emit("panel-switched", json!({ "panel": idx }));
    }
    if let Some(w) = app.get_webview_window("panel") {
        mark_panel_shown();
        // 原版 `toggle()`：小方块露在任务栏上就弹在它正上方，不能停在记下来的位置
        place_above_pin_index(&w, Some(idx));
        let _ = w.show();
        let _ = w.set_focus();
    }
}

fn toggle_panel(app: &AppHandle) {
    // 托盘那一下按下时，轮询已经把它判成"点外面"收掉了：这次 toggle 就当"收起"用，别再打开
    if closed_by_outside() {
        return;
    }
    if let Some(win) = app.get_webview_window("panel") {
        if win.is_visible().unwrap_or(false) {
            let _ = win.hide();
        } else {
            mark_panel_shown();
            place_above_pin(&win);
            let _ = win.show();
            let _ = win.set_focus();
        }
    }
}

/// 「点面板外面就收起」：跟原版一样 60ms 轮询鼠标，只看「在面板外面按下的那一下」。
/// 不用窗口失焦来判，是因为无边框置顶窗口的焦点本来就会抖（点托盘时面板会一闪就没）。
/// 我们自己的窗口矩形（面板 / 板子 / 浮层 / 帮助 / 任务栏方块 …），物理像素
fn own_rects() -> Vec<(i32, i32, i32, i32)> {
    use windows::Win32::Foundation::{HWND, LPARAM, RECT};
    use windows::Win32::System::Threading::GetCurrentProcessId;
    use windows::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetWindowRect, GetWindowThreadProcessId, IsWindowVisible,
    };
    unsafe extern "system" fn cb(h: HWND, l: LPARAM) -> windows::core::BOOL {
        unsafe {
            let acc = &mut *(l.0 as *mut (u32, Vec<(i32, i32, i32, i32)>));
            let mut owner = 0u32;
            GetWindowThreadProcessId(h, Some(&mut owner));
            if owner != acc.0 || !IsWindowVisible(h).as_bool() {
                return true.into();
            }
            let mut r = RECT::default();
            if GetWindowRect(h, &mut r).is_err() {
                return true.into();
            }
            acc.1.push((r.left, r.top, r.right - r.left, r.bottom - r.top));
            true.into()
        }
    }
    let mut acc: (u32, Vec<(i32, i32, i32, i32)>) =
        (unsafe { GetCurrentProcessId() }, Vec::new());
    unsafe {
        let _ = EnumWindows(Some(cb), LPARAM(&mut acc as *mut _ as isize));
    }
    acc.1
}

fn point_in_any(x: i32, y: i32, rects: &[(i32, i32, i32, i32)]) -> bool {
    rects
        .iter()
        .any(|(l, t, w, h)| x >= *l && x < *l + *w && y >= *t && y < *t + *h)
}

/// 原版 `_place_above_pin`：小方块露在任务栏上就弹在它正上方（中心对齐、底边离任务栏 8px），
/// 没开小方块就还是按记的位置。
fn place_above_pin(win: &tauri::WebviewWindow) {
    place_above_pin_index(win, None);
}

fn place_above_pin_index(win: &tauri::WebviewWindow, index: Option<usize>) {
    let rect = index
        .and_then(taskbar_pin::rect_of)
        .or_else(taskbar_pin::first_visible_rect);
    let Some((px, py, pw, _ph)) = rect else {
        return;
    };
    let scale = win.scale_factor().unwrap_or(1.0);
    let size = win.outer_size().unwrap_or_default();
    let (w, h) = (size.width as f64 / scale, size.height as f64 / scale);
    let cx = (px as f64 + pw as f64 / 2.0) / scale;
    let top = py as f64 / scale;
    let (x, y) = clamp_panel_pos(win, cx - w / 2.0, top - h - 8.0, w, h);
    let _ = win.set_position(tauri::LogicalPosition::new(x, y));
    dbg_show(&format!("place above pin -> {x},{y}"));
}

fn setup_outside_poll(app: AppHandle) {
    std::thread::spawn(move || {
        use windows::Win32::Foundation::POINT;
        use windows::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, VK_LBUTTON};
        use windows::Win32::UI::WindowsAndMessaging::{GetCursorPos, GetSystemMetrics, SM_CXDRAG};
        let drag_limit = unsafe { GetSystemMetrics(SM_CXDRAG) }.max(4) as i64;
        let mut was_down = false;
        let mut press_pos = (0i32, 0i32);
        let mut close_ok = false;
        let mut dragged = false;
        // 调试：第一轮把自己所有窗口的矩形打一行，核对「哪些地方算面板自己」
        if std::env::var_os("JEILY_RS_DEBUG").is_some() {
            dbg_show(&format!("own rects: {:?}", own_rects()));
        }
        loop {
            std::thread::sleep(std::time::Duration::from_millis(60));
            let down = (unsafe { GetAsyncKeyState(VK_LBUTTON.0 as i32) } as u16 & 0x8000) != 0;
            let Some(win) = app.get_webview_window("panel") else {
                was_down = down;
                continue;
            };
            if !win.is_visible().unwrap_or(false) {
                was_down = down;
                close_ok = false;
                dragged = false;
                continue;
            }
            let mut pt = POINT::default();
            let got_pos = unsafe { GetCursorPos(&mut pt) }.is_ok();
            // 按下：只有在「外面」且此刻允许收，才算一次可能的「点外面收起」
            if down && !was_down {
                let held = std::env::var("JEILY_RS_KEEP").is_ok()
                    || is_held()
                    || panel_shown_at()
                        .map(|at| at.elapsed().as_millis() < 500)
                        .unwrap_or(false);
                let inside = got_pos && point_in_any(pt.x, pt.y, &own_rects());
                close_ok = got_pos && !inside && !held;
                dragged = false;
                press_pos = (pt.x, pt.y);
                was_down = true;
                continue;
            }
            // 一直按着：挪过系统拖动阈值就当成拖动（在桌面/资源管理器上拖图标），松开也不收
            if down {
                if close_ok && !dragged && got_pos {
                    let moved = (pt.x - press_pos.0).abs() as i64 + (pt.y - press_pos.1).abs() as i64;
                    if moved >= drag_limit {
                        dragged = true;
                    }
                }
                was_down = true;
                continue;
            }
            // 松开：才判收不收（原版 `_outside_tick`：外面「点一下」才收）
            if !down && was_down {
                was_down = false;
                let ok = close_ok && !dragged && !is_held()
                    && std::env::var("JEILY_RS_KEEP").is_err();
                close_ok = false;
                dragged = false;
                if ok {
                    mark_outside_closed();
                    let _ = win.hide();
                    let _ = app.emit("panel-closed", json!({}));
                }
            }
        }
    });
}

fn open_all_boards(app: &AppHandle) {
    let dir = config::data_dir();
    let cfg = config::load_config(&dir);
    for (i, win) in board::windows(&cfg).iter().enumerate() {
        if win["visible"].as_bool().unwrap_or(true) {
            open_board(app, i);
        }
    }
}

fn setup_tray(app: &AppHandle) -> tauri::Result<()> {
    // 原版托盘菜单是 QMenu + menu_qss(skin) 上色的；系统原生菜单套不了皮肤，
    // 所以整份菜单改成自绘小窗（label=traymenu，前端照 menu_qss 画）。
    // 这里不再给托盘挂 menu，右键自己接过来弹那份自绘的；左键仍然是开合面板。
    let mut builder = TrayIconBuilder::with_id("main")
        .tooltip(format!("{} {}", config::APP_NAME, config::version_text()))
        .show_menu_on_left_click(false)
        .on_tray_icon_event(|tray, ev| match ev {
            TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } => toggle_panel(tray.app_handle()),
            TrayIconEvent::Click {
                button: MouseButton::Right,
                button_state: MouseButtonState::Up,
                ..
            } => {
                let handle = tray.app_handle().clone();
                std::thread::spawn(move || open_tray_menu_now(&handle));
            }
            _ => {}
        });
    if let Ok(img) = tauri::image::Image::from_bytes(include_bytes!("../assets/app.png")) {
        builder = builder.icon(img);
    }
    builder.build(app)?;
    Ok(())
}

// ---------------------------------------------------------------- 自绘托盘菜单（照 QMenu + menu_qss）
//
// 原版：托盘右键和任务栏小方块右键弹的是同一份 QMenu，样式跟着皮肤走——
//   QMenu{background:menu_bg;color:menu_fg;border:1px solid menu_border;border-radius:10px;padding:6px;font-size:12px}
//   QMenu::item{padding:7px 22px;border-radius:7px}  QMenu::item:selected{background:menu_accent;color:#fff}
//   QMenu::separator{height:1px;background:menu_border;margin:4px 8px}
// 菜单项：版本行（不可点）/ 分隔 / 配置… 添加程序… / 分隔 / 打开配置文件夹 + ☑开机自启（系统服务）/ 分隔 / 退出

/// 已经建出来的那份菜单窗（右键再点时复用，不用每次重建）
static TRAY_MENU: Mutex<Option<tauri::WebviewWindow>> = Mutex::new(None);
/// 这次要在哪儿弹（物理像素，取的是鼠标点）
static TRAY_MENU_AT: Mutex<Option<(i32, i32)>> = Mutex::new(None);
/// 托盘/方块那边拿到的是 AppHandle，跨线程回调走这个
static MENU_APP: Mutex<Option<AppHandle>> = Mutex::new(None);

/// 某个物理点所在显示器的可用区（多屏时按点所在那块算）
fn work_area_at(x: i32, y: i32) -> Option<(i32, i32, i32, i32)> {
    use windows::Win32::Foundation::POINT;
    use windows::Win32::Graphics::Gdi::{
        GetMonitorInfoW, MonitorFromPoint, MONITORINFO, MONITOR_DEFAULTTONEAREST,
    };
    unsafe {
        let mon = MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST);
        if mon.is_invalid() {
            return None;
        }
        let mut info = MONITORINFO {
            cbSize: std::mem::size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        if !GetMonitorInfoW(mon, &mut info).as_bool() {
            return None;
        }
        let r = info.rcWork;
        Some((r.left, r.top, r.right, r.bottom))
    }
}

/// 菜单内容与当前状态（前端每次弹出都来取一次，勾选状态不会过期）
#[tauri::command]
fn tray_menu_state() -> Value {
    let cfg = config::load_config(&config::data_dir());
    let skin = config::str_of(&cfg, "skin", "dark");
    json!({
        "title": format!("{} {}", config::APP_NAME, config::version_text()),
        "skin": if skin.eq_ignore_ascii_case("light") { "light" } else { "dark" },
        "autostart": autostart_enabled(),
    })
}

/// 菜单该摆在哪：以鼠标点为左上角，超出那屏可用区就往回收（跟 QMenu 一样）。
/// 返回 logical 坐标；`scale` 是那扇窗的 DPI 缩放。
fn menu_place(at: (i32, i32), w: f64, h: f64, scale: f64) -> (f64, f64) {
    let mut x = at.0 as f64 / scale;
    let mut y = at.1 as f64 / scale;
    if let Some((l, t, r, b)) = work_area_at(at.0, at.1) {
        let (l, t, r, b) = (l as f64 / scale, t as f64 / scale, r as f64 / scale, b as f64 / scale);
        if x + w > r {
            x = (r - w).max(l);
        }
        if y + h > b {
            y = (b - h).max(t);
        }
        x = x.max(l);
        y = y.max(t);
    }
    (x, y)
}

/// 前端按内容量好尺寸后回调：夹进可用区、摆到鼠标点。
/// 这里**不负责亮出来** —— 亮窗统一交给 open_tray_menu_at 的线程：等页面按新状态重画、
/// 尺寸也定下来之后才 show，这样一露面就是最终尺寸和位置，不会先露旧尺寸再变宽变高。
#[tauri::command]
fn tray_menu_fit(app: AppHandle, width: f64, height: f64) -> bool {
    let Some(win) = app.get_webview_window("traymenu") else {
        return false;
    };
    // 预热（启动时先建好藏着的那份）期间页面也会来调一次 fit：
    // 那时还没人点右键，只把尺寸定下来，位置等真弹出时再算
    let at = match *TRAY_MENU_AT.lock().unwrap() {
        Some(v) => v,
        None => {
            let _ = win.set_size(tauri::LogicalSize::new(width.max(120.0), height.max(60.0)));
            return false;
        }
    };
    let scale = win.scale_factor().unwrap_or(1.0);
    let w = width.max(120.0);
    let h = height.max(60.0);
    let (x, y) = menu_place(at, w, h, scale);
    let _ = win.set_size(tauri::LogicalSize::new(w, h));
    let _ = win.set_position(tauri::LogicalPosition::new(x, y));
    true
}

#[tauri::command]
fn tray_menu_hide(app: AppHandle) {
    // 清掉「挂起的弹出」：页面那边被 blur 关掉之后，主进程里排着的延迟 render/show 全都不许再把菜单拉出来
    *TRAY_MENU_AT.lock().unwrap() = None;
    let win = TRAY_MENU
        .lock()
        .unwrap()
        .clone()
        .or_else(|| app.get_webview_window("traymenu"));
    if let Some(w) = win {
        let _ = w.hide();
    }
}

/// 点了某一项：先收菜单，再走跟原生菜单同一套动作
#[tauri::command]
fn tray_menu_action(app: AppHandle, id: String) {
    tray_menu_hide(app.clone());
    handle_menu_id(&app, id.as_str());
}

/// 在 (x,y)（物理像素）弹菜单；已有窗口就只重算内容再摆一次
fn open_tray_menu_at(app: AppHandle, x: i32, y: i32) {
    *TRAY_MENU_AT.lock().unwrap() = Some((x, y));
    let existing = TRAY_MENU.lock().unwrap().clone();
    if std::env::var("JEILY_RS_TRAYMENU").is_ok() {
        let _ = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(config::data_dir().join("traymenu.log"))
            .and_then(|mut f| {
                use std::io::Write;
                writeln!(f, "open_at {x},{y} existing={}", existing.is_some())
            });
    }
    if let Some(win) = existing {
        // 这里是「复用那扇已经建好的窗」，也是用户看到的那个毛病所在：
        // 以前先 set_position(鼠标点) → show()，可任务栏右键的 y 就是屏幕底边、窗口高两百多，
        // 菜单整块落在屏幕外，过几十毫秒页面回调 tray_menu_fit 才把它拉上来 —— 看着就是
        // 「先沉下去再跳上来」。现在的顺序是：先按上次尺寸夹好位置 → 让页面按最新状态重画 →
        // 拿重画后的真实尺寸再夹一次 → 这时才 show，一露面就在该在的地方，也不先露旧内容。
        let scale = win.scale_factor().unwrap_or(1.0);
        let size = win.outer_size().unwrap_or_default();
        let (w0, h0) = (size.width as f64 / scale, size.height as f64 / scale);
        let (px, py) = menu_place((x, y), w0.max(120.0), h0.max(60.0), scale);
        let _ = win.set_position(tauri::LogicalPosition::new(px, py));
        let guard = win.clone();
        let quiet = std::env::var("JEILY_RS_TRAYMENU").is_ok();
        std::thread::spawn(move || {
            let _ = guard.eval("window.trayMenuRender && window.trayMenuRender()");
            // 等页面画完并量好尺寸（render() 里会自己调 tray_menu_fit 把尺寸/位置定下来）
            std::thread::sleep(std::time::Duration::from_millis(120));
            // 这期间要是已经被关掉了（点了别处），就别再拉出来
            if TRAY_MENU_AT.lock().unwrap().is_none() {
                return;
            }
            if !guard.is_visible().unwrap_or(false) {
                let scale = guard.scale_factor().unwrap_or(1.0);
                let size = guard.outer_size().unwrap_or_default();
                let (w, h) = (size.width as f64 / scale, size.height as f64 / scale);
                let at = match *TRAY_MENU_AT.lock().unwrap() {
                    Some(v) => v,
                    None => return,
                };
                let (px, py) = menu_place(at, w.max(120.0), h.max(60.0), scale);
                let _ = guard.set_position(tauri::LogicalPosition::new(px, py));
                let _ = guard.show();
                if !quiet {
                    let _ = guard.set_focus();
                }
            }
            for delay in [400u64, 900] {
                std::thread::sleep(std::time::Duration::from_millis(delay));
                // 已经收起来的菜单不许被这些补发叫醒（以前会「关了又冒出来一下」）
                if TRAY_MENU_AT.lock().unwrap().is_none() {
                    return;
                }
                let _ = guard.eval("window.trayMenuRender && window.trayMenuRender()");
            }
        });
        return;
    }
    std::thread::spawn(move || {
        // 建窗不能放在命令/回调线程里（会卡），跟齿轮、板子一样另起线程
        match build_tray_menu_window(&app) {
            Some(win) => {
                *TRAY_MENU.lock().unwrap() = Some(win.clone());
                // fit 只量尺寸不亮窗（见 tray_menu_fit 的注释），所以这里负责叫醒页面并亮出来
                let guard = win.clone();
                let quiet = std::env::var("JEILY_RS_TRAYMENU").is_ok();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_millis(120));
                    let _ = guard.eval("window.trayMenuRender && window.trayMenuRender()");
                    std::thread::sleep(std::time::Duration::from_millis(260));
                    if TRAY_MENU_AT.lock().unwrap().is_none() {
                        return;
                    }
                    if !guard.is_visible().unwrap_or(false) {
                        let scale = guard.scale_factor().unwrap_or(1.0);
                        let size = guard.outer_size().unwrap_or_default();
                        let (w, h) = (size.width as f64 / scale, size.height as f64 / scale);
                        let at = match *TRAY_MENU_AT.lock().unwrap() {
                            Some(v) => v,
                            None => return,
                        };
                        let (px, py) = menu_place(at, w.max(120.0), h.max(60.0), scale);
                        let _ = guard.set_position(tauri::LogicalPosition::new(px, py));
                        let _ = guard.show();
                        if !quiet {
                            let _ = guard.set_focus();
                        }
                    }
                });
            }
            None => {
                let _ = std::fs::write(
                    config::data_dir().join("traymenu.log"),
                    "traymenu build fail\n",
                );
            }
        }
    });
}

/// 造那扇自绘菜单窗（启动时先建一份藏着，右键时只 show，第一次右键才不慢）
fn build_tray_menu_window(app: &AppHandle) -> Option<tauri::WebviewWindow> {
    WebviewWindowBuilder::new(app, "traymenu", WebviewUrl::App("index.html".into()))
        .title("Jeily 菜单")
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .skip_taskbar(true)
        .always_on_top(true)
        .resizable(false)
        .visible(false)
        .focused(false)
        .inner_size(200.0, 220.0)
        .build()
        .ok()
}

/// 托盘右键：取鼠标点再弹（托盘回调线程里只做取值，建窗在别处）
fn open_tray_menu_now(app: &AppHandle) {
    use windows::Win32::Foundation::POINT;
    use windows::Win32::UI::WindowsAndMessaging::GetCursorPos;
    let mut pt = POINT::default();
    if unsafe { GetCursorPos(&mut pt) }.is_ok() {
        open_tray_menu_at(app.clone(), pt.x, pt.y);
    }
}

/// 任务栏小方块右键也走这一份（taskbar_pin 在自己的消息线程里回调进来）
fn open_tray_menu_global(x: i32, y: i32) {
    let app = MENU_APP.lock().unwrap().clone();
    if let Some(a) = app {
        open_tray_menu_at(a, x, y);
    }
}

fn setup_hotkey(app: AppHandle) {
    std::thread::spawn(move || unsafe {
        let ok = RegisterHotKey(
            None,
            0x4A59,
            MOD_CONTROL | MOD_ALT | MOD_NOREPEAT,
            'D' as u32,
        );
        if ok.is_err() {
            return;
        }
        let mut msg = MSG::default();
        while GetMessageW(&mut msg, None, 0, 0).as_bool() {
            if msg.message == WM_HOTKEY {
                toggle_panel(&app);
            }
        }
    });
}

// ---------------------------------------------------------------- 开机自启 / 单实例 / 右键菜单参数

const RUN_KEY: &str = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run";
/// 以前用注册表 Run 自启，现在改成服务；这几个名字启动时都要清掉，否则会双开
const RUN_NAMES: [&str; 3] = ["Jeily", "JeilyRS", "JieYiLi"];

/// 自启＝JeilyService 服务装着没有（跟原版 autostart_enabled 一致）
fn autostart_enabled() -> bool {
    jeily_rs::service::installed()
}

/// 勾上/取消：提权装或卸服务（用户点 UAC 才算成功）。返回操作是否被发起。
fn autostart_set(on: bool) -> bool {
    jeily_rs::service::elevate(if on { "--service-install" } else { "--service-uninstall" })
}

/// 注册表 Run 里的老项清掉（自启已经交给服务）
fn drop_run_entries() {
    for name in RUN_NAMES {
        jeily_rs::run_quiet("reg", &["delete", RUN_KEY, "/v", name, "/f"]);
    }
}

/// 右键菜单调过来的命令：`--jyl-add <copy|move> <页号> <路径…>`
/// 或 `--jyl-panel-add <copy|move> <面板号> <页号> <路径…>`。
struct PageCmd {
    op: String,
    panel: usize,
    page: usize,
    paths: Vec<String>,
}

fn parse_page_cmd() -> Option<PageCmd> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    for (pos, arg) in args.iter().enumerate() {
        let head = arg.to_lowercase();
        let panel_mode = match head.as_str() {
            "--jyl-add" => false,
            "--jyl-panel-add" => true,
            _ => continue,
        };
        let mut rest: Vec<String> = args[pos + 1..].to_vec();
        let mut panel = 0usize;
        if panel_mode {
            if rest.len() < 4 {
                return None;
            }
            panel = rest[1].parse::<usize>().unwrap_or(0);
            rest.remove(1);
        }
        if rest.len() < 3 {
            return None;
        }
        let op = match rest[0].to_lowercase().as_str() {
            "move" => "move",
            "add" => "move",
            _ => "copy",
        }
        .to_string();
        let page = rest[1].parse::<usize>().unwrap_or(0);
        let paths = rest[2..]
            .iter()
            .map(|s| s.trim_matches('"').to_string())
            .filter(|s| !s.is_empty())
            .collect();
        return Some(PageCmd {
            op,
            panel,
            page,
            paths,
        });
    }
    None
}

/// 没有正在跑的实例（或者那个实例忙不过来）时，自己把这条命令落进配置。
fn apply_page_cmd_offline(cmd: &PageCmd) -> bool {
    let dir = config::data_dir();
    let panel = cmd.panel.min(config::MAX_PANELS - 1);
    let mut book = Book::open(dir, panel);
    let added = book.add_paths(&cmd.paths, &cmd.op);
    for p in &added {
        book.set_page(p, cmd.page);
    }
    book.save();
    true
}

/// 单实例：主面板那个窗口（标题「捷易理 RS」）已经在就说明托盘里有一份了。
/// 用找窗口而不是互斥体，是因为隐藏的窗口照样能被找到，而进程一退窗口就没了。
fn single_instance_exists() -> bool {
    use windows::core::HSTRING;
    use windows::Win32::UI::WindowsAndMessaging::FindWindowW;
    let title = HSTRING::from(config::APP_NAME);
    unsafe { FindWindowW(None, &title).is_ok() }
}

/// 父进程 pid（Toolhelp 快照里的一行）。
fn parent_pid() -> u32 {
    use windows::Win32::Foundation::CloseHandle;
    use windows::Win32::System::Diagnostics::ToolHelp::{
        CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS,
    };
    let me = std::process::id();
    let mut parent = 0u32;
    unsafe {
        if let Ok(snap) = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) {
            let mut e = PROCESSENTRY32W {
                dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32,
                ..Default::default()
            };
            if Process32FirstW(snap, &mut e).is_ok() {
                loop {
                    if e.th32ProcessID == me {
                        parent = e.th32ParentProcessID;
                        break;
                    }
                    if Process32NextW(snap, &mut e).is_err() {
                        break;
                    }
                }
            }
            let _ = CloseHandle(snap);
        }
    }
    parent
}

/// 这一份是「JeilyService 自动拉起」的吗（父进程在 session 0）？
/// 服务误判时会一直每 5 秒拉一份新的；那种情况**绝对不能**去 nudge 让面板弹出来，
/// 否则用户会遇到「面板自己一遍遍往外弹、打字都被打断」。
fn launched_by_service() -> bool {
    use windows::Win32::System::RemoteDesktop::ProcessIdToSessionId;
    let p = parent_pid();
    if p == 0 {
        return false;
    }
    let mut sid = u32::MAX;
    let ok = unsafe { ProcessIdToSessionId(p, &mut sid) }.is_ok();
    ok && sid == 0
}

/// 已经有一份在托盘里时，再双击一次 exe 的「叫面板出来」信号（跟原版递 show 一样）。
/// 用命名事件而不是发消息，因为发消息要自己定义 WM_APP 和窗口过程，事件一行就够。
const NUDGE_NAME: &str = "Local\\Jeily_Show";

fn signal_nudge() {
    use windows::core::HSTRING;
    use windows::Win32::System::Threading::{CreateEventW, SetEvent};
    let name = HSTRING::from(NUDGE_NAME);
    unsafe {
        if let Ok(ev) = CreateEventW(None, false, false, &name) {
            let _ = SetEvent(ev);
        }
    }
}

fn setup_nudge(app: AppHandle) {
    std::thread::spawn(move || {
        use windows::core::HSTRING;
        use windows::Win32::Foundation::WAIT_OBJECT_0;
        use windows::Win32::System::Threading::{CreateEventW, WaitForSingleObject, INFINITE};
        let name = HSTRING::from(NUDGE_NAME);
        let Ok(ev) = (unsafe { CreateEventW(None, false, false, &name) }) else {
            return;
        };
        loop {
            let r = unsafe { WaitForSingleObject(ev, INFINITE) };
            if r != WAIT_OBJECT_0 {
                break;
            }
            let h = app.clone();
            let _ = app.run_on_main_thread(move || {
                if let Some(w) = h.get_webview_window("panel") {
                    mark_panel_shown();
                    let _ = w.show();
                    let _ = w.set_focus();
                }
            });
        }
    });
}

fn main() {
    // --version：只打一行版本，不开界面
    if std::env::args().any(|a| a == "--version") {
        println!("Jeily {}", config::version_text());
        return;
    }
    // 服务模式：由服务管理器（SCM）调用，进分发循环常驻
    if std::env::args().any(|a| a == "--service-run") {
        std::process::exit(jeily_rs::service::run_service());
    }
    // 提权后跑的那两条：装 / 卸服务，干完就退
    if std::env::args().any(|a| a == "--service-install") {
        let (ok, msg) = jeily_rs::service::install();
        jeily_rs::service::log(&format!("install ok={} {}", ok, msg));
        println!("{}", msg);
        std::process::exit(if ok { 0 } else { 1 });
    }
    if std::env::args().any(|a| a == "--service-uninstall") {
        let (ok, msg) = jeily_rs::service::uninstall();
        jeily_rs::service::log(&format!("uninstall ok={} {}", ok, msg));
        println!("{}", msg);
        std::process::exit(if ok { 0 } else { 1 });
    }
    // 右键菜单递进来的命令：直接改进配置就退出（在跑的那个实例会自己发现配置变了重画）
    if let Some(cmd) = parse_page_cmd() {
        let _ = apply_page_cmd_offline(&cmd);
        return;
    }
    // 自测（JEILY_RS_UI_TEST）要能和常驻的那份并存，否则一跑就被「已有实例」nudge 掉；
    // JEILY_RS_ALLOW_MULTI 同理，给「换一份数据目录单独开一份」留门（互不干扰）
    let multi_ok = std::env::var("JEILY_RS_UI_TEST").is_ok()
        || std::env::var("JEILY_RS_ALLOW_MULTI").is_ok();
    if single_instance_exists() && !multi_ok {
        // 服务自动拉起的一份：已经有一份在跑了就安静退，**不许**把面板叫出来。
        // （服务靠进程名判断「有没有在跑」，我们部署时改过名、或用户开的是旧名 exe 时它会误判，
        //  每 5 秒拉一份新的；旧代码每份都 nudge → 面板一遍遍往外弹，用户连字都打不了。）
        let auto = std::env::args().any(|a| a == "--service") || launched_by_service();
        if auto {
            dbg_show("main: service-launched, instance exists, silent exit");
            return;
        }
        // 用户手动再开一次：按原版的做法把面板叫出来，然后安静退出（不开第二份）
        dbg_show("main: second instance, nudge");
        signal_nudge();
        return;
    }
    dbg_show("main: first instance");
    // WebView2 一旦发现窗口「被遮挡 / 被隐藏」就会把渲染进程挂起（Occlusion），
    // 于是隐藏过的面板/配置窗再 show 出来是白屏卡一下、期间 emit 还常丢。
    // 关掉这套节流：隐藏期间照常画，弹出来就是现成的画面。
    if std::env::var_os("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS").is_none() {
        std::env::set_var(
            "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
            "--disable-features=CalculateNativeWinOcclusion,msWebOOUI,msPdfOOUI \
             --disable-backgrounding-occluded-windows \
             --disable-renderer-backgrounding \
             --disable-background-timer-throttling",
        );
    }
    // 自启已经交给服务：注册表 Run 里的老项（含改名前的）一并清掉，免得双开
    drop_run_entries();
    // 手动打开：把"退出过"的暂停标记清掉，服务下一个 5 秒就会正常守护
    jeily_rs::service::clear_pause();

    let dir = config::data_dir();
    let book = Book::open(dir, 0);

    tauri::Builder::default()
        .manage(App {
            book: Mutex::new(book),
            active: Mutex::new(0),
            autostart_item: Mutex::new(None),
        })
        .invoke_handler(tauri::generate_handler![
            panel_view,
            item_icon,
            shell_icon_sig,
            desk_icon_set,
            open_desktop,
            desktop_candidates,
            pick_open,
            pick_close,
            pick_commit,
            restore_hidden,
            sweep_shortcuts,
            set_layout,
            add_paths,
            remove_items,
            rename_item,
            set_page,
            add_page,
            remove_page,
            rename_page,
            drop_item,
            move_page,
            item_verbs,
            item_run_verb,
            item_icon_set,
            item_dock,
            icon_file,
            sort_items,
            set_flag,
            launch,
            reveal,
            set_panel_size,
            grid_preview,
            grid_preview_hide,
            grid_preview_state,
            panel_apply_grid,
            panel_save_pos,
            show_panel,
            panel_hold,
            hide_panel,
            toast,
            app_info,
            log_debug,
            quit_app,
            board_view,
            board_open,
            board_open_all,
            board_close,
            board_set,
            board_add,
            board_remove,
            board_rename,
            board_save_pos,
            board_sweep,
            board_delete,
            board_new,
            board_add_panel,
            open_cfg_for_board,
            open_gear,
            gear_fit,
            open_help,
            help_close,
            gear_cfg,
            cfg_open,
            cfg_pending_top,
            cfg_fit,
            cfg_close,
            cfg_raw,
            pins_restore,
            pins_view,
            pin_set,
            pin_copy_add,
            pin_copy_del,
            pin_icon_store,
            pin_icon_preview,
            pick_icon,
            panel_switch,
            add_to_page,
            shell_menu_state,
            shell_menu_toggle,
            pick_files,
            pick_folder,
            tray_menu_state,
            tray_menu_fit,
            tray_menu_hide,
            tray_menu_action,
            drag_self,
            drag_calls
        ])
        .setup(|app| {
            dbg_show("setup: enter");
            // 两件事都放后台线程跑，别拖慢 UI 起来：
            // ① 冻结掉的 PyQt 版留下的右键菜单（「复制到 Jeily」「移动到 Jeily」）物理清掉；
            // ② 菜单要是装着的，按当前页名整体重写一遍 —— 老版本有装成「空子菜单」的，
            //    这里每次都重建，Explorer 里那两条带箭头的项下面就一定有页名。
            std::thread::spawn(|| {
                shell_menu::clean_legacy();
                let dir = config::data_dir();
                if shell_menu::installed() {
                    shell_menu::sync(&menu_groups(&dir));
                }
            });
            setup_tray(app.handle())?;
            dbg_show("setup: tray ok");
            // 自绘托盘菜单：任务栏小方块那边右键也要弹同一份，把回调先接上
            *MENU_APP.lock().unwrap() = Some(app.handle().clone());
            taskbar_pin::set_menu_opener(open_tray_menu_global);
            setup_hotkey(app.handle().clone());
            setup_pin(app.handle());
            if let Some(win) = app.get_webview_window("panel") {
                let state = app.state::<App>();
                let (w, h) = state.book().panel_size();
                let _ = win.set_size(tauri::LogicalSize::new(w, h));
                // 摆回上次那个位置（越界夹回可用区；第一次用就贴屏幕底部居中）
                restore_panel_pos(&win);
                // 拖放接管：wry 只认 CF_HDROP，拖「此电脑 / 网络 / 控制面板」这种虚拟项进不来，
                // 换成自己那套（内部先解 Shell 项数组，拿到 `::{CLSID}`）
                dnd_attach(&app.handle().clone(), &win);
            }
            // 跟原版一样：普通启动只留托盘，不弹面板（面板靠托盘点击 / 热键 / 再双击一次 exe 叫出来）。
            // 命令行带了 --show（原版也是这个参数）才在起来 300ms 后把面板摊出来。
            setup_nudge(app.handle().clone());
            setup_outside_poll(app.handle().clone());
            // 先把两个弹窗（托盘菜单 / 配置面板）在后台建好藏起来：
            // WebView2 建窗本身要几百毫秒到一秒多，等到用户第一次右键才建就会「点了很久才出来」。
            // 这里只是提前把窗和页面造好，不 show，用户看不见。
            {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_millis(700));
                    if TRAY_MENU.lock().unwrap().is_none() {
                        if let Some(win) = build_tray_menu_window(&handle) {
                            *TRAY_MENU.lock().unwrap() = Some(win);
                        }
                    }
                    if handle.get_webview_window("cfg").is_none() {
                        let _ = build_cfg_window(&handle);
                    }
                });
            }
            if std::env::args().any(|a| a == "--show") {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_millis(300));
                    show_panel(handle.clone());
                    let _ = handle.emit("panel-refresh", json!({}));
                });
            }
            // 正常启动：把配置里 visible 的桌面窗口都摊出来。
            // 原版 PyQt 启动就把桌面上那几块板画出来；这里以前只有 JEILY_RS_BOARDS 调试开关会摊，
            // 正常启动桌面上根本看不到板子（配置里 board 都在，就是没建窗）。
            {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_millis(700));
                    open_all_boards(&handle);
                });
            }
            // 调试开关：JEILY_RS_BOARDS=1 启动就把所有桌面窗口摊出来（截图核对用；只摊板子，不动主面板）
            if std::env::var("JEILY_RS_BOARDS").is_ok() {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_millis(700));
                    open_all_boards(&handle);
                });
            }
            // 调试开关：JEILY_RS_UI_TEST=1 在前端跑一遍交互自测（选中/框选/拖动排序/页签拖动/改名/二级菜单），
            // 结果写进 %TEMP%\jeily_rs_js.log。合成事件，不需要真的动鼠标，不会打断用户操作。
            if std::env::var("JEILY_RS_UI_TEST").is_ok() {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    // 先把面板挪到屏幕外面再「显示」：WebView2 不显示就不跑页面，挪出去既不挡人也拿到布局
                    if let Some(win) = handle.get_webview_window("panel") {
                        let _ = win.set_position(tauri::LogicalPosition::new(-4000.0, -3000.0));
                        win.show().ok();
                    }
                    std::thread::sleep(std::time::Duration::from_millis(2000));
                    if let Some(win) = handle.get_webview_window("panel") {
                        let _ = win.eval("window.uiSelfTest && window.uiSelfTest()");
                    }
                    // 桌面窗口那一侧也跑一遍（单击即开 / Ctrl 加选 / 条目菜单 / 批量项 / 空白菜单）
                    std::thread::sleep(std::time::Duration::from_millis(6000));
                    let mut wins: Vec<(String, tauri::WebviewWindow)> = handle
                        .webview_windows()
                        .into_iter()
                        .filter(|(label, _)| label.starts_with("board-"))
                        .collect();
                    if wins.is_empty() {
                        // 自测没开 JEILY_RS_BOARDS 时也把板子建出来，不然板子那一侧没得测
                        open_all_boards(&handle);
                        std::thread::sleep(std::time::Duration::from_millis(4000));
                        wins = handle
                            .webview_windows()
                            .into_iter()
                            .filter(|(label, _)| label.starts_with("board-"))
                            .collect();
                    }
                    for (label, win) in wins {
                        let idx = label.trim_start_matches("board-").parse::<f64>().unwrap_or(0.0);
                        let _ = win.set_position(tauri::LogicalPosition::new(
                            -4000.0,
                            -2600.0 + idx * 700.0,
                        ));
                        win.show().ok();
                        std::thread::sleep(std::time::Duration::from_millis(2600));
                        let _ = win.eval("window.boardSelfTest && window.boardSelfTest()");
                        std::thread::sleep(std::time::Duration::from_millis(2500));
                        // 页面刚起来那一下可能还没挂上函数，再补一次
                        let _ = win.eval("window.boardSelfTest && window.boardSelfTest()");
                    }
                });
            }
            // 调试开关：JEILY_RS_TRAYMENU=1 起来 2.5 秒后在屏幕左上偏中弹一次自绘菜单，
            // 用来核对它的尺寸/落点/配色（不点任何项，也不抢面板的活）
            if std::env::var("JEILY_RS_TRAYMENU").is_ok() {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_millis(2500));
                    open_tray_menu_at(handle.clone(), 700, 400);
                    // JEILY_RS_TRAYMENU=2：收起来再弹第二次，验「复用同一扇窗 + 重新定位/重画」
                    if std::env::var("JEILY_RS_TRAYMENU").map(|v| v == "2").unwrap_or(false) {
                        std::thread::sleep(std::time::Duration::from_secs(3));
                        tray_menu_hide(handle.clone());
                        std::thread::sleep(std::time::Duration::from_secs(2));
                        open_tray_menu_at(handle.clone(), 900, 600);
                        return;
                    }
                    // 连点击一起验：JEILY_RS_TRAYMENU_CFG=1 时自己点一下「配置…」，
                    // 走的就是 tray_menu_action → handle_menu_id → 配置窗那条真路
                    if std::env::var("JEILY_RS_TRAYMENU_CFG").is_ok() {
                        std::thread::sleep(std::time::Duration::from_secs(1));
                        for _ in 0..10 {
                            if let Some(w) = handle.get_webview_window("traymenu") {
                                let _ = w.eval("window.trayMenuClick && window.trayMenuClick('prefs')");
                            }
                            std::thread::sleep(std::time::Duration::from_millis(400));
                        }
                        return;
                    }
                    // 连点击一起验：JEILY_RS_TRAYMENU_QUIT=1 时自己点一下「退出」，
                    // 走的就是 tray_menu_action → handle_menu_id 那条路，进程应当自己收掉
                    if std::env::var("JEILY_RS_TRAYMENU_QUIT").is_ok() {
                        std::thread::sleep(std::time::Duration::from_secs(2));
                        // 页面可能还没画完，隔半秒点一次直到点上（点上了进程就会退）
                        for _ in 0..40 {
                            if let Some(w) = handle.get_webview_window("traymenu") {
                                let _ = w.eval("window.trayMenuClick && window.trayMenuClick('quit')");
                            }
                            std::thread::sleep(std::time::Duration::from_millis(500));
                        }
                        return;
                    }
                    if std::env::var("JEILY_RS_KEEP").is_err() {
                        std::thread::sleep(std::time::Duration::from_secs(9));
                        tray_menu_hide(handle.clone());
                    }
                });
            }
            // 调试开关：JEILY_RS_GRIDPREVIEW=1 直接把「9 列 × 5 行」的虚线预览框亮 4 秒，
            // 用来单独验这条链路（小窗尺寸/位置、里面画了几条分流线、胶囊文案）。
            if std::env::var("JEILY_RS_GRIDPREVIEW").is_ok() {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_millis(3500));
                    grid_preview(
                        handle.clone(),
                        9,
                        5,
                        "right".into(),
                        "rgb(110,170,250)".into(),
                    );
                    std::thread::sleep(std::time::Duration::from_millis(9000));
                    grid_preview_hide();
                    dbg_show("gridpreview: hidden");
                });
            }
            // 调试开关：JEILY_RS_HELP2=1 启动 4 秒后从 Rust 直接开一次说明窗口（不经过前端），
            // 单独验证「?」那条建窗链路（截图核对用）。
            if std::env::var("JEILY_RS_HELP2").is_ok() {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_millis(4000));
                    open_help_now(handle);
                });
            }
            // 外面改了配置（右键菜单「复制到 ▸ 某页」是另开一个进程改的）：轮一下 mtime，
            // 变了就让主面板重读。3 秒一次、只 stat 一个文件，几乎不占 CPU。
            {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    let path = config::config_path(&config::data_dir());
                    let mut last = std::fs::metadata(&path).and_then(|m| m.modified()).ok();
                    loop {
                        std::thread::sleep(std::time::Duration::from_secs(3));
                        let now = std::fs::metadata(&path).and_then(|m| m.modified()).ok();
                        if now.is_none() || now == last {
                            continue;
                        }
                        last = now;
                        taskbar_pin::bump();
                        // 只从盘上重读，不回写：别把外面刚写进去的东西盖掉
                        let state = handle.state::<App>();
                        let mut changed = false;
                        {
                            let mut book = state.book();
                            let panel = book.panel;
                            let before: Vec<String> = book.items();
                            let dir = config::data_dir();
                            let fresh = Book::open(dir, panel);
                            if fresh.items() != before {
                                *book = fresh;
                                changed = true;
                            }
                        }
                        if changed {
                            let _ = handle.emit("panel-refresh", json!({}));
                        }
                    }
                });
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            match event {
                WindowEvent::CloseRequested { api, .. } => {
                    api.prevent_close();
                    let _ = window.hide();
                    // 说明窗口被 Alt+F4 / 任务栏关掉时，也要松开面板的「别收起」
                    if window.label() == "help" {
                        set_help_focused(false);
                        set_hold(false);
                        let app = window.app_handle();
                        help_restore_cfg(&app);
                    }
                }
                // 外观浮层是弹出菜单：一点别处（失焦）就收起来。刚开出来的头 400ms 不算，
                // 免得窗口还没拿到焦点就被自己关掉。
                WindowEvent::Focused(true) => {
                    if window.label() == "help" {
                        set_help_focused(true);
                    }
                }
                WindowEvent::Focused(false) => {
                    let label = window.label();
                    if label == "gear" {
                        let fresh = gear_shown_at()
                            .map(|at| at.elapsed().as_millis() < 400)
                            .unwrap_or(false);
                        if !fresh {
                            let _ = window.hide();
                            // 浮层收掉：松不松「别收起」由前端决定（它还开着配置面板就得按着）
                            let _ = window.app_handle().emit("gear-closed", json!({}));
                        }
                    } else if label == "help" {
                        // 说明窗口不再「点别处就关」：它是普通窗口（不置顶、任务栏有按钮、能拖），
                        // 鼠标一扫过去就消失比挡着更烦；关法给足了（×、知道了、Esc、Alt+F4、任务栏）。
                        let _ = label;
                    } else if label == "panel" {
                        // 主面板「点外面收起」不走失焦：无边框置顶窗口的焦点本来就爱抖，
                        // 靠它会出现"点托盘面板一闪就没"。这里交给 setup_outside_poll（跟原版一样 60ms 轮询鼠标）。
                        let _ = label;
                    }
                }
                // 板子拖动后把新位置记进配置（节流：同一块板 400ms 内只写一次）
                WindowEvent::Moved(pos) => {
                    let label = window.label().to_string();
                    if let Some(rest) = label.strip_prefix("board-") {
                        if let Ok(index) = rest.parse::<usize>() {
                            let scale = window.scale_factor().unwrap_or(1.0);
                            let x = (pos.x as f64 / scale).round() as i64;
                            let y = (pos.y as f64 / scale).round() as i64;
                            static LAST: Mutex<Option<(i64, i64, std::time::Instant)>> = Mutex::new(None);
                            let now = std::time::Instant::now();
                            let mut last = LAST.lock().unwrap();
                            let fresh = match *last {
                                Some((lx, ly, at)) => {
                                    lx != x || ly != y || at.elapsed().as_millis() > 400
                                }
                                None => true,
                            };
                            if fresh {
                                *last = Some((x, y, now));
                                let dir = config::data_dir();
                                board::save_pos(&dir, index, x, y);
                            }
                        }
                    }
                }
                _ => {}
            }
        })
        .run(tauri::generate_context!())
        .expect("Jeily 启动失败");
}






