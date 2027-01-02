//! 任务栏小方块（照 PyQt 版 `taskbar_pin.py` 一比一移植）。
//!
//! 一块面板可以挂最多 6 枚方块，贴在任务栏上，点一下开合面板、右键呼出菜单。
//! 位置四选一：托盘图标左边 / 开始按钮右侧（Windows 默认）/ 开始按钮右侧（Start11）/ 任务栏右端。
//!
//! Win11 的任务栏图标是 XAML 画的，`EnumChildWindows` 拿不到、`QScreen.grabWindow`
//! 抓回来全黑，所以「那排已固定应用图标在哪儿」只能截一条任务栏、逐列找彩色密集的那一段
//! （`icons_span`）。任务栏会被系统重建、换主题变高、换 DPI、多屏拖动，所以不缓存坐标：
//! 每 250ms 探一次 `Shell_TrayWnd`，重新摆一次；探不到就藏起来。
//!
//! 全屏游戏 / 放映时整块藏起来；「那排图标」还没画出来的那几秒先不摆（`PIN_SETTLE_SEC`），
//! 等锚点出来再落位，免得先掉到托盘左边、过一会儿再跳回来。

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

use serde_json::{json, Value};
use tauri::{AppHandle, Emitter, Manager};
use windows::core::{w, BOOL, PCWSTR};
use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, RECT, SIZE, WPARAM};
use windows::Win32::Graphics::Gdi::{
    BitBlt, CreateCompatibleDC, CreateDIBSection, DeleteDC, DeleteObject, GetDC, GetMonitorInfoW,
    MonitorFromWindow, ReleaseDC, SelectObject, AC_SRC_ALPHA, AC_SRC_OVER, BITMAPINFO,
    BITMAPINFOHEADER, BI_RGB, BLENDFUNCTION, CAPTUREBLT, DIB_RGB_COLORS, HGDIOBJ, MONITORINFO,
    MONITOR_DEFAULTTONEAREST, SRCCOPY,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::Shell::{SHQueryUserNotificationState, QUNS_BUSY,
    QUNS_PRESENTATION_MODE, QUNS_RUNNING_D3D_FULL_SCREEN};
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DispatchMessageW,
    EnumChildWindows, FindWindowW, GetAncestor, GetClassNameW, GetCursorPos, GetForegroundWindow,
    GetMessageW, GetWindowLongW, GetWindowRect, GetWindowThreadProcessId, IsWindow, IsWindowVisible,
    RegisterClassW, SetTimer, GetWindowLongPtrW, SetWindowLongPtrW, SetWindowPos, ShowWindow,
    TranslateMessage, UpdateLayeredWindow, WindowFromPoint, GA_ROOT, GWLP_USERDATA,
    GWL_STYLE, HWND_TOPMOST, IDC_ARROW, MA_NOACTIVATE, LoadCursorW, SetCursor,
    SWP_NOACTIVATE, SWP_NOSIZE, SW_HIDE, SW_SHOWNOACTIVATE, ULW_ALPHA, WM_LBUTTONUP, WM_MOUSEACTIVATE, WM_RBUTTONUP,
    WM_TIMER, WM_SETCURSOR, WNDCLASSW, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST,
    WS_POPUP, HTCLIENT,
};

/// 一枚方块要摆成什么样（从配置的 pins 清单里读出来）
#[derive(Clone, Debug)]
pub struct PinSpec {
    pub enabled: bool,
    pub place: String,
    pub size: i32,
    pub offset: i32,
    pub icon: String,
}

const MAX_PINS: usize = 6;
/// 开机 / 任务栏刚重建时锚点还没出来，先忍住不摆的宽限期（秒）
const PIN_SETTLE_SEC: f64 = 3.0;

static SPECS: Mutex<Vec<PinSpec>> = Mutex::new(Vec::new());
static APP: Mutex<Option<AppHandle>> = Mutex::new(None);
static HWNDS: Mutex<Vec<isize>> = Mutex::new(Vec::new());
static STARTED: AtomicBool = AtomicBool::new(false);
/// 配置动了（改了位置/尺寸/增删副本/外面改了配置）：下一轮 tick 重新读一遍配置
static DIRTY: AtomicBool = AtomicBool::new(true);
/// 「开机自启」当前是不是开着（右键菜单要按它打勾，由 main 同步进来）
pub static AUTOSTART_ON: AtomicBool = AtomicBool::new(false);

pub fn set_autostart_on(on: bool) {
    AUTOSTART_ON.store(on, Ordering::SeqCst);
}

/// 前端改完配置（增删副本、换位置、换图标）后调这个：下一轮 tick 立刻按新配置摆
pub fn set_specs(list: Vec<PinSpec>) {
    let mut guard = SPECS.lock().unwrap();
    *guard = list;
}

/// 前端改完配置后调这个（改位置、换图标、增删副本、从盘上被外部改过）
pub fn bump() {
    DIRTY.store(true, Ordering::SeqCst);
}

/// 某一枚小方块的位置（物理像素：left, top, 宽, 高）。点了第 N 枚就弹在第 N 枚上面，
/// 别一律按「第一枚露出来的」算。
pub fn rect_of(index: usize) -> Option<(i32, i32, i32, i32)> {
    use windows::Win32::Foundation::{HWND, RECT};
    use windows::Win32::UI::WindowsAndMessaging::{GetWindowRect, IsWindowVisible};
    let list = HWNDS.lock().unwrap().clone();
    let h = HWND(*list.get(index)? as *mut _);
    unsafe {
        if !IsWindowVisible(h).as_bool() {
            return None;
        }
        let mut r = RECT::default();
        if GetWindowRect(h, &mut r).is_err() {
            return None;
        }
        let (w, hh) = (r.right - r.left, r.bottom - r.top);
        if w <= 1 || hh <= 1 {
            return None;
        }
        Some((r.left, r.top, w, hh))
    }
}

/// 露在任务栏上那枚小方块的位置（物理像素：left, top, 宽, 高）。
/// 原版弹面板前问 `pin_rect_provider`，就是为了「图标在哪，窗口就弹在它正上方」。
pub fn first_visible_rect() -> Option<(i32, i32, i32, i32)> {
    use windows::Win32::Foundation::{HWND, RECT};
    use windows::Win32::UI::WindowsAndMessaging::{GetWindowRect, IsWindowVisible};
    let list = HWNDS.lock().unwrap().clone();
    for raw in list {
        let h = HWND(raw as *mut _);
        unsafe {
            if !IsWindowVisible(h).as_bool() {
                continue;
            }
            let mut r = RECT::default();
            if GetWindowRect(h, &mut r).is_err() {
                continue;
            }
            let (w, hh) = (r.right - r.left, r.bottom - r.top);
            if w <= 1 || hh <= 1 {
                continue;
            }
            return Some((r.left, r.top, w, hh));
        }
    }
    None
}

/// 由 main 在启动时调一次：建窗、起消息循环
pub fn start(app: AppHandle) {
    if STARTED.swap(true, Ordering::SeqCst) {
        return;
    }
    *APP.lock().unwrap() = Some(app);
    std::thread::Builder::new()
        .name("jeily-pin".to_string())
        .spawn(|| unsafe { run() })
        .ok();
}

unsafe fn run() {
    let hinst = GetModuleHandleW(None).unwrap_or_default();
    let class = w!("JeilyPin");
    // 已有同类窗口（上一次运行没退干净）就不再注册，避免 RegisterClassW 失败
    let mut wc = WNDCLASSW::default();
    wc.lpfnWndProc = Some(pin_proc);
    wc.hInstance = hinst.into();
    wc.lpszClassName = class;
    // 类里必须给一个光标：hCursor 留空时，悬停到方块上系统不改光标，
    // 上一个程序留下的「忙 / 转圈」光标就会一直挂在那儿（用户看到的就是一直转圈）。
    wc.hCursor = LoadCursorW(None, IDC_ARROW).unwrap_or_default();
    RegisterClassW(&wc);

    let mut handles: Vec<isize> = Vec::new();
    for i in 0..MAX_PINS {
        let hwnd = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST,
            class,
            w!("JeilyPin"),
            WS_POPUP,
            0,
            0,
            40,
            40,
            None,
            None,
            Some(hinst.into()),
            None,
        )
        .unwrap_or_default();
        if hwnd.0.is_null() {
            continue;
        }
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, i as isize);
        handles.push(hwnd.0 as isize);
    }
    *HWNDS.lock().unwrap() = handles.clone();
    if handles.is_empty() {
        return;
    }
    // 定时器挂在第一枚窗口上：所有方块共用一个 250ms 的钟
    SetTimer(Some(HWND(handles[0] as *mut _)), 1, 250, None);
    sync_all();

    let mut msg = windows::Win32::UI::WindowsAndMessaging::MSG::default();
    while GetMessageW(&mut msg, None, 0, 0).as_bool() {
        let _ = TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
}

unsafe extern "system" fn pin_proc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    match msg {
        WM_TIMER => {
            // 兜一层 panic：这一轮万一炸了，别让整个摆位线程跟着死 ——
            // 线程一死，方块窗口还在但再也不会贴像素 / show，用户看到的就是「任务栏图标没了」。
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(sync_all));
            LRESULT(0)
        }
        WM_MOUSEACTIVATE => LRESULT(MA_NOACTIVATE as isize),
        WM_SETCURSOR => {
            // 光标压在方块上就明确给箭头（别让系统沿用别人留下的忙碌光标）
            if (lp.0 as u32 & 0xffff) == HTCLIENT as u32 {
                if let Ok(cur) = LoadCursorW(None, IDC_ARROW) {
                    SetCursor(Some(cur));
                }
                return LRESULT(1);
            }
            DefWindowProcW(hwnd, msg, wp, lp)
        }
        WM_LBUTTONUP => {
            let idx = GetWindowLongPtrW(hwnd, GWLP_USERDATA);
            if let Some(app) = APP.lock().unwrap().as_ref() {
                let _ = app.emit("pin-toggle", json!({ "index": idx }));
            }
            LRESULT(0)
        }
        WM_RBUTTONUP => {
            show_menu(hwnd);
            LRESULT(0)
        }
        _ => DefWindowProcW(hwnd, msg, wp, lp),
    }
}

// ------------------------------------------------------------------ 右键菜单
//
// 原版 `_popup_tray_menu(pos)`：小方块右键弹的就是托盘那份菜单（所以样式也跟皮肤走）。
// RS 里那份菜单是自绘小窗，这里只把「鼠标点」交给 main 注册进来的回调，不再建原生菜单。

pub static MENU_OPENER: Mutex<Option<fn(i32, i32)>> = Mutex::new(None);

pub fn set_menu_opener(f: fn(i32, i32)) {
    *MENU_OPENER.lock().unwrap() = Some(f);
}

unsafe fn show_menu(_hwnd: HWND) {
    let mut pt = POINT::default();
    if GetCursorPos(&mut pt).is_err() {
        return;
    }
    let opener = *MENU_OPENER.lock().unwrap();
    if let Some(f) = opener {
        f(pt.x, pt.y);
    }
}

// ------------------------------------------------------------------ 探测任务栏

#[derive(Clone, Debug)]
struct TbInfo {
    left: i32,
    top: i32,
    right: i32,
    bottom: i32,
    height: i32,
    start_right: i32,
    start11_right: i32,
    tray_left: i32,
    clock_left: Option<i32>,
}

fn window_rect(hwnd: HWND) -> Option<RECT> {
    unsafe {
        let mut r = RECT::default();
        if GetWindowRect(hwnd, &mut r).is_err() || r.right <= r.left || r.bottom <= r.top {
            return None;
        }
        Some(r)
    }
}

struct ProbeAcc {
    bar: RECT,
    bar_h: i32,
    start: Vec<RECT>,
    start11: Vec<RECT>,
    app_area: Vec<i32>,
    notify: Vec<i32>,
    clock: Vec<i32>,
}

unsafe extern "system" fn probe_cb(hwnd: HWND, lp: LPARAM) -> BOOL {
    let acc = &mut *(lp.0 as *mut ProbeAcc);
    let mut name = [0u16; 96];
    let n = GetClassNameW(hwnd, &mut name);
    let cls = String::from_utf16_lossy(&name[..n.max(0) as usize]);
    let Some(box_) = window_rect(hwnd) else {
        return BOOL(1);
    };
    let (w, h) = (box_.right - box_.left, box_.bottom - box_.top);
    // Win11 有些壳窗口会报 0xFFFF 这种假矩形，先筛掉
    if w <= 0 || h <= 0 || box_.left < acc.bar.left - 8 || box_.right > acc.bar.right + 8
        || h > acc.bar_h + 8
    {
        return BOOL(1);
    }
    let low = cls.to_lowercase();
    if low.contains("start11") {
        acc.start11.push(box_);
    } else if matches!(
        cls.as_str(),
        "Start" | "StartMenu" | "StartAllBackStart"
    ) {
        acc.start.push(box_);
    }
    if matches!(
        cls.as_str(),
        "MSTaskSwWClass"
            | "MSTaskListWClass"
            | "TaskListButton"
            | "ReBarWindow32"
            | "Taskband"
    ) {
        acc.app_area.push(box_.left);
    }
    if matches!(cls.as_str(), "TrayNotifyWnd" | "NotifyIconOverflowWindow") {
        acc.notify.push(box_.left);
    }
    if cls.contains("TrayClockWClass") || cls.contains("Clock") {
        acc.clock.push(box_.left);
    }
    // 认不出类名时：接近方形、且高度接近任务栏的，当成开始按钮
    if !low.starts_with("start") && h >= acc.bar_h * 7 / 10
        && (w - h).abs() <= std::cmp::max(14, h * 6 / 10)
    {
        acc.start.push(box_);
    }
    BOOL(1)
}

fn probe_taskbar() -> Option<TbInfo> {
    unsafe {
        let tray = FindWindowW(w!("Shell_TrayWnd"), PCWSTR::null()).ok()?;
        let bar = window_rect(tray)?;
        let (bar_w, bar_h) = (bar.right - bar.left, bar.bottom - bar.top);
        if bar_h < 24 || bar_w < 160 {
            return None; // 自动隐藏或正在重建，这一轮先不摆
        }
        let mut acc = ProbeAcc {
            bar,
            bar_h,
            start: Vec::new(),
            start11: Vec::new(),
            app_area: Vec::new(),
            notify: Vec::new(),
            clock: Vec::new(),
        };
        let _ = EnumChildWindows(
            Some(tray),
            Some(probe_cb),
            LPARAM(&mut acc as *mut ProbeAcc as isize),
        );
        let start_box = acc.start.iter().min_by_key(|b| b.left);
        let start11_box = acc.start11.iter().min_by_key(|b| b.left);
        let start_right = start_box.map(|b| b.right).unwrap_or(bar.left + bar_h);
        let start11_right = start11_box.map(|b| b.right).unwrap_or(start_right);
        Some(TbInfo {
            left: bar.left,
            top: bar.top,
            right: bar.right,
            bottom: bar.bottom,
            height: bar_h,
            start_right,
            start11_right,
            tray_left: acc.notify.iter().min().copied().unwrap_or(bar.right),
            clock_left: acc.clock.iter().min().copied(),
        })
    }
}

// ------------------------------------------------- 认出「那排已固定的应用图标」

/// 把任务栏那一条抓成 BGRA 裸数据（物理像素）。`GetDC(0)+BitBlt` 才拿得到真实画面。
fn grab_bar(left: i32, top: i32, right: i32, bottom: i32) -> Option<(Vec<u8>, i32, i32)> {
    let w = right - left;
    let h = bottom - top;
    if w <= 0 || h <= 0 || w > 16000 || h > 400 {
        return None;
    }
    unsafe {
        let screen = GetDC(None);
        if screen.is_invalid() {
            return None;
        }
        let mem = CreateCompatibleDC(Some(screen));
        if mem.is_invalid() {
            ReleaseDC(None, screen);
            return None;
        }
        let mut head = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: w,
                biHeight: -h, // 负数 = 自上而下
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        let mut bits: *mut std::ffi::c_void = std::ptr::null_mut();
        let dib = CreateDIBSection(
            Some(mem),
            &head,
            DIB_RGB_COLORS,
            &mut bits,
            None,
            0,
        );
        let Ok(dib) = dib else {
            let _ = DeleteDC(mem);
            ReleaseDC(None, screen);
            return None;
        };
        if bits.is_null() {
            let _ = DeleteObject(HGDIOBJ(dib.0));
            let _ = DeleteDC(mem);
            ReleaseDC(None, screen);
            return None;
        }
        let old = SelectObject(mem, HGDIOBJ(dib.0));
        let _ = BitBlt(mem, 0, 0, w, h, Some(screen), left, top, SRCCOPY | CAPTUREBLT);
        let raw = std::slice::from_raw_parts(bits as *const u8, (w * h * 4) as usize).to_vec();
        SelectObject(mem, old);
        let _ = DeleteObject(HGDIOBJ(dib.0));
        let _ = DeleteDC(mem);
        ReleaseDC(None, screen);
        let _ = &mut head;
        Some((raw, w, h))
    }
}

/// 找「那排已固定应用图标」的 (左边缘, 右边缘)（物理像素），找不到返回 None
fn icons_span(info: &TbInfo, exclude: Option<(i32, i32, i32, i32)>) -> Option<(i32, i32)> {
    let (raw, w, h) = grab_bar(info.left, info.top, info.right, info.bottom)?;
    if h < 16 || w < 160 {
        return None;
    }
    let rows: Vec<i32> = (4..h - 4).step_by(3).collect();
    if rows.is_empty() {
        return None;
    }
    let n_row = rows.len() as f64;
    let step: i32 = if w > 1200 { 2 } else { 1 };
    let xs: Vec<i32> = (0..w).step_by(step as usize).collect();
    if xs.is_empty() {
        return None;
    }
    let mut probe_xs: Vec<i32> = xs.iter().step_by(12).copied().collect();
    if probe_xs.is_empty() {
        probe_xs.push(0);
    }
    let mid_idx = probe_xs.len() / 2;

    let mut ex0: Option<i32> = None;
    let mut ex1: Option<i32> = None;
    if let Some((x0, _y0, x1, _y1)) = exclude {
        ex0 = Some(std::cmp::max(0, x0 - info.left - 4));
        ex1 = Some(std::cmp::min(w - 1, x1 - info.left + 4));
    }

    // 每一行的底色 = 这一行所有采样列的中位数（任务栏是毛玻璃渐变，逐行取才准）
    let mut bg_rows: Vec<(u8, u8, u8)> = Vec::with_capacity(rows.len());
    for &y in &rows {
        let base = (y * w * 4) as usize;
        let mut vb: Vec<u8> = probe_xs.iter().map(|&x| raw[base + (x * 4) as usize]).collect();
        let mut vg: Vec<u8> = probe_xs
            .iter()
            .map(|&x| raw[base + (x * 4) as usize + 1])
            .collect();
        let mut vr: Vec<u8> = probe_xs
            .iter()
            .map(|&x| raw[base + (x * 4) as usize + 2])
            .collect();
        vb.sort_unstable();
        vg.sort_unstable();
        vr.sort_unstable();
        let m = std::cmp::min(mid_idx, vr.len() - 1);
        bg_rows.push((vr[m], vg[m], vb[m]));
    }

    let limit = 55.0 * n_row;
    let mut hits: Vec<bool> = Vec::with_capacity(xs.len());
    for &x in &xs {
        if let (Some(a), Some(b)) = (ex0, ex1) {
            if x >= a && x <= b {
                hits.push(false);
                continue;
            }
        }
        let mut score = 0i32;
        for (i, &y) in rows.iter().enumerate() {
            let (br, bg, bb) = bg_rows[i];
            let at = ((y * w + x) * 4) as usize;
            let b = raw[at] as i32;
            let g = raw[at + 1] as i32;
            let r = raw[at + 2] as i32;
            score += (r - br as i32).abs() + (g - bg as i32).abs() + (b - bb as i32).abs();
        }
        hits.push(score as f64 > limit);
    }

    // 相邻的有内容的列并成簇（容差 50px）
    let mut groups: Vec<(i32, i32)> = Vec::new();
    let mut start: Option<i32> = None;
    let mut last: Option<i32> = None;
    for (idx, &on) in hits.iter().enumerate() {
        let x = idx as i32 * step;
        if on {
            match (start, last) {
                (None, _) => start = Some(x),
                (Some(_), Some(l)) if x - l > 50 => {
                    groups.push((start.unwrap(), l));
                    start = Some(x);
                }
                _ => {}
            }
            last = Some(x);
        } else if let (Some(s), Some(l)) = (start, last) {
            if x - l > 50 {
                groups.push((s, l));
                start = None;
                last = None;
            }
        }
    }
    if let (Some(s), Some(l)) = (start, last) {
        groups.push((s, l));
    }
    let wide: Vec<(i32, i32)> = groups.into_iter().filter(|(a, b)| b - a >= 180).collect();
    if wide.is_empty() {
        return None;
    }
    let (a, b) = wide
        .iter()
        .copied()
        .max_by_key(|(a, b)| b - a)
        .unwrap();
    let _ = (a, b);
    Some((info.left + std::cmp::max(0, a - 8), info.left + b + 8))
}

fn side_px_for(info: &TbInfo, dpr: f64, size_override: i32) -> i32 {
    let bar_h = info.height;
    let auto = std::cmp::max(18, (bar_h - std::cmp::max(10, (bar_h as f64 * 0.26) as i32)) as i32);
    if size_override <= 0 {
        return auto;
    }
    let px = (size_override as f64 * dpr).round() as i32;
    px.clamp(12, std::cmp::max(12, bar_h - 4))
}

/// 配置页要用：「自动」时这一枚多大（逻辑像素）、滑块能拖到多大。
/// 照 prefs.py：`_auto = side_px_for(0) / dpr`，`_max = clamp(round(auto*1.3), 24, 72) max 28`。
pub fn auto_and_max_size() -> (i32, i32) {
    use windows::Win32::UI::HiDpi::GetDpiForSystem;
    let dpr = unsafe { GetDpiForSystem() as f64 } / 96.0;
    let dpr = if dpr <= 0.0 { 1.0 } else { dpr };
    let auto = match probe_taskbar() {
        Some(info) => (side_px_for(&info, dpr, 0) as f64 / dpr).round() as i32,
        None => 40,
    };
    let max = ((auto as f64 * 1.3).round() as i32).clamp(24, 72).max(28);
    (auto.max(18), max)
}

fn pin_rect(
    info: &TbInfo,
    place: &str,
    side: i32,
    gap: i32,
    icons_left: Option<i32>,
    offset_px: i32,
) -> RECT {
    let bar_h = info.height;
    let y = info.top + (bar_h - side) / 2;
    let mut x = match place {
        "start11_right" => info.start11_right + gap,
        "start_right" => info.start_right + gap,
        "right" => {
            let tray = info.tray_left;
            let clock = info.clock_left;
            let mut x = if tray - info.left > side * 3 {
                tray - gap - side
            } else if let Some(clock) = clock {
                if clock - info.left > side + gap {
                    clock - gap - side
                } else {
                    info.right - (bar_h as f64 * 2.4) as i32 - gap - side
                }
            } else {
                info.right - (bar_h as f64 * 2.4) as i32 - gap - side
            };
            x = std::cmp::max(info.left + gap, x);
            x
        }
        _ => {
            // tray_left：那排图标左边（认不出来时退回托盘那排的左边）
            let anchor = icons_left.unwrap_or(info.tray_left);
            let mut x = anchor - gap - side;
            if x < info.left + gap {
                x = info.start_right + gap;
            }
            x
        }
    };
    if offset_px != 0 {
        x += offset_px;
    }
    x = std::cmp::min(std::cmp::max(x, info.left + 2), info.right - side - 2);
    RECT {
        left: x,
        top: y,
        right: x + side,
        bottom: y + side,
    }
}

fn foreign_under(x: i32, y: i32, tray: HWND, my_pid: u32) -> bool {
    unsafe {
        let hwnd = WindowFromPoint(POINT { x, y });
        if hwnd.0.is_null() {
            return false;
        }
        let mut pid = 0u32;
        GetWindowThreadProcessId(hwnd, Some(&mut pid));
        if pid == my_pid {
            return false;
        }
        if GetAncestor(hwnd, GA_ROOT) == tray {
            return false; // 任务栏自己不算
        }
        true
    }
}

fn first_free_x(
    info: &TbInfo,
    x0: i32,
    side: i32,
    gap: i32,
    my_pid: u32,
    backwards: bool,
) -> Option<i32> {
    unsafe {
        let Ok(tray) = FindWindowW(w!("Shell_TrayWnd"), PCWSTR::null()) else {
            return Some(x0);
        };
        let y = info.top + (info.height - side) / 2;
        let step = std::cmp::max(6, (side as f64 * 0.4) as i32);
        let margin = std::cmp::max(6, gap);
        let low = info.left + gap;
        let high = info.right - side - gap;
        let mut x = x0.clamp(low, high);
        while x >= low && x <= high {
            let mut busy = false;
            for dx in [
                -margin,
                side / 4,
                side / 2,
                side * 3 / 4,
                side + margin,
            ] {
                for fy in [0.2f64, 0.5, 0.8] {
                    if foreign_under(x + dx, y + (side as f64 * fy) as i32, tray, my_pid) {
                        busy = true;
                        break;
                    }
                }
                if busy {
                    break;
                }
            }
            if !busy {
                return Some(x);
            }
            x += if backwards { -step } else { step };
        }
        None
    }
}

fn pin_target(
    info: &TbInfo,
    place: &str,
    side: i32,
    gap: i32,
    icons_left: Option<i32>,
    offset_px: i32,
    my_pid: u32,
    allow_fallback: bool,
) -> Option<RECT> {
    if place == "tray_left" && icons_left.is_none() && !allow_fallback {
        return None;
    }
    let mut rect = pin_rect(info, place, side, gap, icons_left, offset_px);
    if place == "start_right" || place == "start11_right" {
        match first_free_x(info, rect.left, side, gap, my_pid, false) {
            Some(x) => rect.left = x,
            None => {
                if !allow_fallback {
                    return None;
                }
            }
        }
        rect.right = rect.left + side;
    } else if place == "right" {
        if let Some(x) = first_free_x(info, rect.left, side, gap, my_pid, true) {
            if x > info.right - (info.height as f64 * 5.0) as i32 {
                rect.left = x;
                rect.right = x + side;
            }
        }
    }
    Some(rect)
}

// ---------------------------------------------------------------- 全屏判定

fn fullscreen_busy(my_pid: u32) -> bool {
    unsafe {
        if let Ok(state) = SHQueryUserNotificationState() {
            if matches!(
                state,
                QUNS_BUSY | QUNS_RUNNING_D3D_FULL_SCREEN | QUNS_PRESENTATION_MODE
            ) {
                return true;
            }
        }
        let hwnd = GetForegroundWindow();
        if hwnd.0.is_null() {
            return false;
        }
        let Some(rect) = window_rect(hwnd) else {
            return false;
        };
        let mon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
        if mon.0.is_null() {
            return false;
        }
        let mut mi = MONITORINFO {
            cbSize: std::mem::size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        if GetMonitorInfoW(mon, &mut mi).as_bool() == false {
            return false;
        }
        let m = mi.rcMonitor;
        let covers = rect.left <= m.left + 2
            && rect.top <= m.top + 2
            && rect.right >= m.right - 2
            && rect.bottom >= m.bottom - 2;
        if !covers {
            return false;
        }
        let mut name = [0u16; 96];
        let n = GetClassNameW(hwnd, &mut name);
        let cls = String::from_utf16_lossy(&name[..n.max(0) as usize]);
        if matches!(
            cls.as_str(),
            "Progman"
                | "WorkerW"
                | "Shell_TrayWnd"
                | "Shell_SecondaryTrayWnd"
                | "Windows.UI.Core.CoreWindow"
                | "MultitaskingViewFrame"
        ) {
            return false;
        }
        let mut pid = 0u32;
        GetWindowThreadProcessId(hwnd, Some(&mut pid));
        if pid == my_pid {
            return false;
        }
        let style = GetWindowLongW(hwnd, GWL_STYLE) as u32;
        if style & 0x00C0_0000 != 0 {
            return false; // WS_CAPTION：普通最大化窗口
        }
        style & 0x8000_0000 != 0 // WS_POPUP
    }
}

// ---------------------------------------------------------------- 画那枚方块

// 图标版式真值（跟 icon_layout.py 同一套比例）
const LOGO_TOP: (f32, f32, f32) = (40.0, 82.0, 212.0);
const LOGO_BOTTOM: (f32, f32, f32) = (64.0, 142.0, 244.0);
const LOGO_BOLT: (f32, f32, f32) = (27.0, 61.0, 186.0);
const BOLT_PTS: [(f32, f32); 6] = [
    (72.0, 0.0),
    (0.0, 70.0),
    (46.0, 70.0),
    (34.0, 122.0),
    (99.0, 44.0),
    (54.0, 44.0),
];

struct Lay {
    margin: f32,
    gap: f32,
    top: f32,
    tile_r: f32,
    pill: Option<(f32, f32, f32, f32)>,
    bolt: f32,
    grow: f32,
}

fn layout_for(size: f32) -> Lay {
    let s = size;
    if s >= 128.0 {
        Lay { margin: 0.1543, gap: 0.0674, top: 0.1563, tile_r: 0.036,
              pill: Some((0.1416, 0.6680, 0.8594, 0.8447)), bolt: 0.676, grow: 1.0 }
    } else if s >= 96.0 {
        Lay { margin: 0.1530, gap: 0.0670, top: 0.1550, tile_r: 0.036,
              pill: Some((0.1390, 0.6660, 0.8610, 0.8460)), bolt: 0.740, grow: 1.02 }
    } else if s >= 64.0 {
        Lay { margin: 0.150, gap: 0.066, top: 0.153, tile_r: 0.038,
              pill: Some((0.136, 0.664, 0.864, 0.847)), bolt: 0.850, grow: 1.05 }
    } else if s >= 40.0 {
        Lay { margin: 0.146, gap: 0.064, top: 0.150, tile_r: 0.042,
              pill: Some((0.132, 0.660, 0.868, 0.850)), bolt: 0.920, grow: 1.10 }
    } else if s >= 32.0 {
        Lay { margin: 0.126, gap: 0.080, top: 0.125, tile_r: 0.050,
              pill: Some((0.112, 0.632, 0.888, 0.858)), bolt: 0.950, grow: 1.55 }
    } else {
        let (margin, gap) = (0.072, 0.088);
        let tile = (1.0 - 2.0 * margin - 2.0 * gap) / 3.0;
        Lay { margin, gap, top: (1.0 - (2.0 * tile + gap)) / 2.0, tile_r: 0.055,
              pill: None, bolt: 0.0, grow: 1.0 }
    }
}

/// 圆角矩形的覆盖率（SDF 抗锯齿，返回 0~1）
fn round_cov(px: f32, py: f32, x0: f32, y0: f32, x1: f32, y1: f32, r: f32) -> f32 {
    let cx = (x0 + x1) / 2.0;
    let cy = (y0 + y1) / 2.0;
    let hw = (x1 - x0) / 2.0;
    let hh = (y1 - y0) / 2.0;
    let r = r.min(hw).min(hh).max(0.0);
    let qx = (px - cx).abs() - (hw - r);
    let qy = (py - cy).abs() - (hh - r);
    let outside = (qx.max(0.0).powi(2) + qy.max(0.0).powi(2)).sqrt();
    let d = outside + qx.max(qy).min(0.0) - r;
    (0.5 - d).clamp(0.0, 1.0)
}

fn over(dst: &mut [f32; 4], src: [f32; 4], cov: f32) {
    let a = src[3] * cov;
    if a <= 0.0 {
        return;
    }
    let out_a = a + dst[3] * (1.0 - a);
    if out_a <= 0.0 {
        return;
    }
    for i in 0..3 {
        dst[i] = (src[i] * a + dst[i] * dst[3] * (1.0 - a)) / out_a;
    }
    dst[3] = out_a;
}

fn in_poly(px: f32, py: f32, pts: &[(f32, f32)]) -> bool {
    let mut inside = false;
    let n = pts.len();
    let mut j = n - 1;
    for i in 0..n {
        let (xi, yi) = pts[i];
        let (xj, yj) = pts[j];
        if (yi > py) != (yj > py) && px < (xj - xi) * (py - yi) / (yj - yi) + xi {
            inside = !inside;
        }
        j = i;
    }
    inside
}

/// 按物理像素画出那枚方块（RGBA，straight alpha），side = 物理边长
fn render_logo(side: i32) -> Vec<[f32; 4]> {
    let s = side.max(1);
    let mut px = vec![[0.0f32; 4]; (s * s) as usize];
    let f = s as f32;
    let radius = f * 0.28;
    // 底下一层淡淡的影子（跟原版一样，往下偏 2px、左右各让 1px）
    for y in 0..s {
        for x in 0..s {
            let cov = round_cov(x as f32 + 0.5, y as f32 + 0.5, 1.0, 2.0, f - 1.0, f, radius);
            if cov > 0.0 {
                let idx = (y * s + x) as usize;
                over(&mut px[idx], [0.0, 0.0, 0.0, 60.0 / 255.0], cov);
            }
        }
    }
    // 渐变底板 + 顶部高光 + 6 格 + 药丸闪电
    let lay = layout_for(f);
    let margin = lay.margin * f;
    let gap = lay.gap * f;
    let top = lay.top * f;
    let tile = (f - 2.0 * margin - 2.0 * gap) / 3.0;
    let tile_r = (lay.tile_r * f).max(1.0);
    let (pill, bolt) = match lay.pill {
        Some(p) => (Some((
            p.0 * f,
            p.1 * f,
            p.2 * f,
            p.3 * f,
        )), lay.bolt),
        None => (None, 0.0),
    };
    for y in 0..s {
        for x in 0..s {
            let fx = x as f32 + 0.5;
            let fy = y as f32 + 0.5;
            let idx = (y * s + x) as usize;
            let cov = round_cov(fx, fy, 0.0, 0.0, f, f, radius);
            if cov <= 0.0 {
                continue;
            }
            let t = (fy / f).clamp(0.0, 1.0);
            let base = [
                LOGO_TOP.0 + (LOGO_BOTTOM.0 - LOGO_TOP.0) * t,
                LOGO_TOP.1 + (LOGO_BOTTOM.1 - LOGO_TOP.1) * t,
                LOGO_TOP.2 + (LOGO_BOTTOM.2 - LOGO_TOP.2) * t,
            ];
            over(&mut px[idx], [base[0] / 255.0, base[1] / 255.0, base[2] / 255.0, 1.0], cov);
            // 顶部极淡高光
            let g = if t < 0.4 {
                (16.0 / 255.0) * (1.0 - t / 0.4)
            } else {
                0.0
            };
            if g > 0.0 {
                over(&mut px[idx], [1.0, 1.0, 1.0, g], cov);
            }
            // 6 个白格
            for row in 0..2 {
                let y0 = top + row as f32 * (tile + gap);
                if fy >= y0 - 1.0 && fy <= y0 + tile + 1.0 {
                    for col in 0..3 {
                        let x0 = margin + col as f32 * (tile + gap);
                        let c2 = round_cov(fx, fy, x0, y0, x0 + tile, y0 + tile, tile_r);
                        if c2 > 0.0 {
                            over(&mut px[idx], [1.0, 1.0, 1.0, 1.0], c2);
                        }
                    }
                }
            }
            // 药丸 + 闪电
            if let (Some((pl, pt, pr, pb)), true) = (pill, bolt > 0.0) {
                let ph = pb - pt;
                let c3 = round_cov(fx, fy, pl, pt, pr, pb, ph / 2.0);
                if c3 > 0.0 {
                    over(&mut px[idx], [1.0, 1.0, 1.0, 1.0], c3);
                    let bh = lay.bolt * ph;
                    let cx = (pl + pr) / 2.0;
                    let cy = (pt + pb) / 2.0 + ph * 0.010;
                    let w = bh * 99.0 / 123.0 * lay.grow;
                    let pts: Vec<(f32, f32)> = BOLT_PTS
                        .iter()
                        .map(|&(bx, by)| {
                            (
                                cx + (bx / 99.0 - 0.5) * w,
                                cy + (by / 123.0 - 0.5) * bh,
                            )
                        })
                        .collect();
                    if in_poly(fx, fy, &pts) {
                        over(&mut px[idx],
                             [LOGO_BOLT.0 / 255.0, LOGO_BOLT.1 / 255.0, LOGO_BOLT.2 / 255.0, 1.0],
                             1.0);
                    }
                }
            }
        }
    }
    px
}

/* ---------------- 自定义图标（配置里挑的 .ico / .png）
   照原版 `_custom_pixmap()`：缩进方块里、等比、居中，不裁不拉伸；底下那层淡影子照旧留着。 */

static CUSTOM: Mutex<Option<(String, i32, i64, Vec<[f32; 4]>)>> = Mutex::new(None);

fn render_custom(path: &str, side: i32) -> Option<Vec<[f32; 4]>> {
    let stamp = std::fs::metadata(path)
        .ok()
        .and_then(|m| m.modified().ok())
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0);
    {
        let cache = CUSTOM.lock().unwrap();
        if let Some((p, s, st, px)) = cache.as_ref() {
            if p == path && *s == side && *st == stamp {
                return Some(px.clone());
            }
        }
    }
    let (w, h, rgba) = crate::icons::file_image_rgba(path, side)?;
    if w == 0 || h == 0 || rgba.len() < (w as usize * h as usize * 4) {
        return None;
    }
    let s = side.max(1);
    let f = s as f32;
    let radius = f * 0.28;
    let mut out = vec![[0.0f32; 4]; (s * s) as usize];
    // 影子
    for y in 0..s {
        for x in 0..s {
            let cov = round_cov(x as f32 + 0.5, y as f32 + 0.5, 1.0, 2.0, f - 1.0, f, radius);
            if cov > 0.0 {
                over(&mut out[(y * s + x) as usize], [0.0, 0.0, 0.0, 60.0 / 255.0], cov);
            }
        }
    }
    // 等比缩到方块里、居中
    let k = (f / w as f32).min(f / h as f32);
    let dw = (w as f32 * k).max(1.0);
    let dh = (h as f32 * k).max(1.0);
    let ox = (f - dw) / 2.0;
    let oy = (f - dh) / 2.0;
    for y in 0..s {
        for x in 0..s {
            let fx = x as f32 + 0.5 - ox;
            let fy = y as f32 + 0.5 - oy;
            if fx < 0.0 || fy < 0.0 || fx >= dw || fy >= dh {
                continue;
            }
            // 双线性采样，缩小时不至于锯齿成一片
            let sx = fx / dw * w as f32 - 0.5;
            let sy = fy / dh * h as f32 - 0.5;
            let x0 = sx.floor();
            let y0 = sy.floor();
            let tx = sx - x0;
            let ty = sy - y0;
            let tex = |px: i32, py: i32| -> [f32; 4] {
                let px = px.clamp(0, w as i32 - 1) as usize;
                let py = py.clamp(0, h as i32 - 1) as usize;
                let i = (py * w as usize + px) * 4;
                [
                    rgba[i] as f32 / 255.0,
                    rgba[i + 1] as f32 / 255.0,
                    rgba[i + 2] as f32 / 255.0,
                    rgba[i + 3] as f32 / 255.0,
                ]
            };
            let (x0, y0) = (x0 as i32, y0 as i32);
            let c00 = tex(x0, y0);
            let c10 = tex(x0 + 1, y0);
            let c01 = tex(x0, y0 + 1);
            let c11 = tex(x0 + 1, y0 + 1);
            let mut c = [0.0f32; 4];
            for i in 0..4 {
                let top = c00[i] + (c10[i] - c00[i]) * tx;
                let bot = c01[i] + (c11[i] - c01[i]) * tx;
                c[i] = top + (bot - top) * ty;
            }
            if c[3] > 0.002 {
                over(&mut out[(y * s + x) as usize], c, 1.0);
            }
        }
    }
    *CUSTOM.lock().unwrap() = Some((path.to_string(), side, stamp, out.clone()));
    Some(out)
}

/// 一枚方块最终的像素：有自定义图标就画图标，没有就画内置那个渐变方块
fn render_pin(spec: &PinSpec, side: i32) -> Vec<[f32; 4]> {
    if !spec.icon.trim().is_empty() {
        if let Some(px) = render_custom(&spec.icon, side) {
            return px;
        }
    }
    render_logo(side)
}

/// 配置页「任务栏图标」那一格的预览：内置标（方块 + 闪电）或用户自己挑的图，
/// 按给出的边长等比画一张，返回 PNG data url 给 <img> 用。
pub fn preview_data_url(icon: &str, side: i32) -> Option<String> {
    let px = if icon.trim().is_empty() {
        render_logo(side)
    } else {
        render_custom(icon, side)?
    };
    let mut rgba = Vec::with_capacity(px.len() * 4);
    for p in &px {
        let a = p[3].clamp(0.0, 1.0);
        rgba.push((p[0].clamp(0.0, 1.0) * 255.0).round() as u8);
        rgba.push((p[1].clamp(0.0, 1.0) * 255.0).round() as u8);
        rgba.push((p[2].clamp(0.0, 1.0) * 255.0).round() as u8);
        rgba.push((a * 255.0).round() as u8);
    }
    crate::icons::png_data_url(side.max(1) as u32, side.max(1) as u32, &rgba)
}

/// RGBA(float) → 预乘 BGRA 字节，供 UpdateLayeredWindow 用
fn to_bgra(px: &[[f32; 4]]) -> Vec<u8> {    let mut out = Vec::with_capacity(px.len() * 4);
    for p in px {
        let a = p[3].clamp(0.0, 1.0);
        out.push((p[2].clamp(0.0, 1.0) * a * 255.0).round() as u8);
        out.push((p[1].clamp(0.0, 1.0) * a * 255.0).round() as u8);
        out.push((p[0].clamp(0.0, 1.0) * a * 255.0).round() as u8);
        out.push((a * 255.0).round() as u8);
    }
    out
}

/// 排障用：设了 JEILY_RS_PIN_DEBUG 就把摆位/绘制写进临时目录的日志
fn dbg(note: &str) {
    if std::env::var("JEILY_RS_PIN_DEBUG").is_err() {
        return;
    }
    use std::io::Write;
    if let Ok(mut fh) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(std::env::temp_dir().join("jeily_rs_pin.log"))
    {
        let _ = writeln!(fh, "{}", note);
    }
}

/// 把一张 BGRA 像素贴到窗口上（分层窗口：位置 + 尺寸 + 像素一起换，不闪）
unsafe fn blit(hwnd: HWND, x: i32, y: i32, side: i32, pixels: &[u8]) {
    let screen = GetDC(None);
    if screen.is_invalid() {
        return;
    }
    let mem = CreateCompatibleDC(Some(screen));
    if mem.is_invalid() {
        ReleaseDC(None, screen);
        return;
    }
    let head = BITMAPINFO {
        bmiHeader: BITMAPINFOHEADER {
            biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
            biWidth: side,
            biHeight: -side,
            biPlanes: 1,
            biBitCount: 32,
            biCompression: BI_RGB.0,
            ..Default::default()
        },
        ..Default::default()
    };
    let mut bits: *mut std::ffi::c_void = std::ptr::null_mut();
    let Ok(dib) = CreateDIBSection(Some(mem), &head, DIB_RGB_COLORS, &mut bits, None, 0) else {
        let _ = DeleteDC(mem);
        ReleaseDC(None, screen);
        return;
    };
    if !bits.is_null() {
        std::ptr::copy_nonoverlapping(pixels.as_ptr(), bits as *mut u8, pixels.len());
        let old = SelectObject(mem, HGDIOBJ(dib.0));
        let size = SIZE { cx: side, cy: side };
        let dst = POINT { x, y };
        let src = POINT { x: 0, y: 0 };
        let blend = BLENDFUNCTION {
            BlendOp: AC_SRC_OVER as u8,
            BlendFlags: 0,
            SourceConstantAlpha: 255,
            AlphaFormat: AC_SRC_ALPHA as u8,
        };
        let r = UpdateLayeredWindow(
            hwnd,
            Some(screen),
            Some(&dst as *const POINT),
            Some(&size as *const SIZE),
            Some(mem),
            Some(&src as *const POINT),
            windows::Win32::Foundation::COLORREF(0),
            Some(&blend),
            ULW_ALPHA,
        );
        if std::env::var("JEILY_RS_PIN_DEBUG").is_ok() {
            let _ = std::fs::write(std::env::temp_dir().join("jeily_rs_pin.raw"), pixels);
            let _ = std::fs::write(
                std::env::temp_dir().join("jeily_rs_pin.txt"),
                format!("{} {}", side, side),
            );
        }
        dbg(&format!(
            "blit at {},{} side={} ok={:?} first={:?}",
            x,
            y,
            side,
            r.is_ok(),
            &pixels[..4.min(pixels.len())]
        ));
        SelectObject(mem, old);
    }
    let _ = DeleteObject(HGDIOBJ(dib.0));
    let _ = DeleteDC(mem);
    ReleaseDC(None, screen);
}

// ---------------------------------------------------------------- 摆位 + 刷新

struct SlotState {
    side: i32,
    painted: bool,
    /// 这枚现在画的是哪个自定义图标（换了要重画）
    icon: String,
}

static SLOTS: Mutex<Vec<SlotState>> = Mutex::new(Vec::new());
static START_AT: Mutex<Option<std::time::Instant>> = Mutex::new(None);
static ICONS_LEFT: Mutex<Option<(i32, std::time::Instant)>> = Mutex::new(None);

fn sync_all() {
    dbg("tick");    if DIRTY.swap(false, Ordering::SeqCst) {
        let dir = crate::config::data_dir();
        let cfg = crate::config::load_config(&dir);
        let mut list = specs_from_cfg(&cfg);
        // 调试开关：JEILY_RS_PIN=1 时强制摊一枚（只用来核对摆位/画法，不改配置）
        if std::env::var("JEILY_RS_PIN").is_ok() {
            list = vec![PinSpec {
                enabled: true,
                place: std::env::var("JEILY_RS_PIN_PLACE").unwrap_or_else(|_| "tray_left".into()),
                size: 0,
                offset: 0,
                icon: std::env::var("JEILY_RS_PIN_ICON").unwrap_or_default(),
            }];
        }
        *SPECS.lock().unwrap() = list;
    }
    let specs = SPECS.lock().unwrap().clone();
    let app = APP.lock().unwrap().clone();
    let handles = HWNDS.lock().unwrap().clone();
    if handles.is_empty() {
        return;
    }
    if START_AT.lock().unwrap().is_none() {
        *START_AT.lock().unwrap() = Some(std::time::Instant::now());
    }
    dbg(&format!("specs={} handles={}", specs.len(), handles.len()));
    let enabled: Vec<(usize, &PinSpec)> = specs
        .iter()
        .enumerate()
        .filter(|(i, s)| s.enabled && *i < handles.len())
        .collect();
    if enabled.is_empty() {
        for h in &handles {
            unsafe {
                let _ = ShowWindow(HWND(*h as *mut _), SW_HIDE);
            }
        }
        return;
    }
    let my_pid = std::process::id();
    if fullscreen_busy(my_pid) {
        for h in &handles {
            unsafe {
                let _ = ShowWindow(HWND(*h as *mut _), SW_HIDE);
            }
        }
        return;
    }
    dbg("probe...");
    let Some(info) = probe_taskbar() else {
        for h in &handles {
            unsafe {
                let _ = ShowWindow(HWND(*h as *mut _), SW_HIDE);
            }
        }
        return;
    };
    let started = START_AT.lock().unwrap().unwrap_or_else(std::time::Instant::now);
    let allow_fallback = started.elapsed().as_secs_f64() > PIN_SETTLE_SEC;
    let dpr = app
        .as_ref()
        .and_then(|a| a.get_webview_window("panel"))
        .and_then(|w| w.scale_factor().ok())
        .unwrap_or(1.0);
    let gap_px = std::cmp::max(4, (info.height as f64 * 0.08).round() as i32);

    dbg(&format!("info left={} top={} right={} bottom={} tray_left={} clock={:?}", info.left, info.top, info.right, info.bottom, info.tray_left, info.clock_left));
    let mut placed: Vec<RECT> = Vec::new();
    let mut states = SLOTS.lock().unwrap();
    if states.len() < handles.len() {
        states.resize_with(handles.len(), || SlotState { side: 0, painted: false, icon: String::new() });
    }
    for (idx, spec) in enabled {
        let hwnd = HWND(handles[idx] as *mut _);
        let place = crate::pins::alias(&spec.place);
        let side_px = side_px_for(&info, dpr, spec.size);
        let off_px = (spec.offset as f64 * dpr).round() as i32;
        let icons_left = if place == "tray_left" {
            icons_left_cached(&info, allow_fallback)
        } else {
            None
        };
        let Some(mut rect) = pin_target(
            &info,
            &place,
            side_px,
            gap_px,
            icons_left,
            off_px,
            my_pid,
            allow_fallback,
        ) else {
            unsafe {
                let _ = ShowWindow(hwnd, SW_HIDE);
            }
            continue;
        };
        rect = avoid_siblings(rect, &info, side_px, gap_px, &place, &placed);
        placed.push(rect);
        let st = &mut states[idx];
        let want = (rect.right - rect.left).max(16);
        let need_paint = !st.painted || st.side != want || st.icon != spec.icon;
        if need_paint {
            let rgba = render_pin(spec, want);
            let bytes = to_bgra(&rgba);
            unsafe {
                blit(hwnd, rect.left, rect.top, want, &bytes);
                let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
            }
            st.side = want;
            st.painted = true;
            st.icon = spec.icon.clone();
        } else {
            unsafe {
                // 只挪不动画：TOPMOST + 不抢焦点（任务栏自己也置顶，压住了就抬回来）
                let _ = SetWindowPos(
                    hwnd,
                    Some(HWND_TOPMOST),
                    rect.left,
                    rect.top,
                    0,
                    0,
                    SWP_NOSIZE | SWP_NOACTIVATE,
                );
                if !IsWindow(Some(hwnd)).as_bool() {
                    st.painted = false;
                }
            }
        }
        // 自愈：这一枚该露着却不可见（贴像素那一步偶发失败、或窗口被别的 shell 窗口压掉）
        // → 下轮强制重画，不用等用户重启程序。
        if !unsafe { IsWindowVisible(hwnd).as_bool() } {
            st.painted = false;
        }
    }
    // 关掉不用的槽（副本删掉之后剩下的窗口要藏起来）
    for (i, h) in handles.iter().enumerate() {
        if !enabled_indices(&specs, i) {
            unsafe {
                let _ = ShowWindow(HWND(*h as *mut _), SW_HIDE);
            }
        }
    }
}

fn enabled_indices(specs: &[PinSpec], idx: usize) -> bool {
    specs.get(idx).map(|s| s.enabled).unwrap_or(false)
}

fn avoid_siblings(
    rect: RECT,
    info: &TbInfo,
    side: i32,
    gap: i32,
    place: &str,
    placed: &[RECT],
) -> RECT {
    if placed.is_empty() {
        return rect;
    }
    let step = std::cmp::max(side + gap, side + 2);
    let low = info.left + 2;
    let high = std::cmp::max(low, info.right - side - 2);
    let back = place == "tray_left" || place == "right";
    let mut out = rect;
    let mut tried: Vec<i32> = vec![out.left];
    for _ in 0..24 {
        if !placed
            .iter()
            .any(|b| out.left < b.right && b.left < out.right && out.top < b.bottom && b.top < out.bottom)
        {
            return out;
        }
        let mut moved = false;
        let cands = [
            if back { out.left - step } else { out.left + step },
            if back { out.left + step } else { out.left - step },
        ];
        for nx in cands {
            if nx < low || nx > high || tried.contains(&nx) {
                continue;
            }
            tried.push(nx);
            out.left = nx;
            out.right = nx + side;
            moved = true;
            break;
        }
        if !moved {
            return out;
        }
    }
    out
}

/// 「那排应用图标」的左边缘：截屏很贵，2 秒算一次，抖动超过半格才认
fn icons_left_cached(info: &TbInfo, allow_fallback: bool) -> Option<i32> {
    let now = std::time::Instant::now();
    let mut guard = ICONS_LEFT.lock().unwrap();
    let due = match *guard {
        None => true,
        Some((_, at)) => now.duration_since(at).as_secs_f64() > 2.0,
    };
    if due {
        let own = HWNDS.lock().unwrap().first().map(|h| HWND(*h as *mut _));
        let exclude = own.and_then(|h| window_rect(h)).map(|r| (r.left, r.top, r.right, r.bottom));
        if let Some((l, _r)) = icons_span(info, exclude) {
            let keep = match *guard {
                Some((old, _)) => (l - old).abs() <= 40,
                None => false,
            };
            if keep {
                if let Some((_, at)) = guard.as_mut() {
                    *at = now;
                }
            } else {
                *guard = Some((l, now));
            }
        } else if !allow_fallback {
            // 宽限期内没算出来：下一轮立刻重试
            *guard = None;
        } else if let Some((_, at)) = guard.as_mut() {
            *at = now;
        }
    }
    guard.as_ref().map(|(l, _)| *l)
}

/// 从配置的 pins 清单转成方块要的参数
pub fn specs_from_cfg(cfg: &Value) -> Vec<PinSpec> {
    crate::pins::load(cfg)
        .iter()
        .map(|p| PinSpec {
            // 「在任务栏上显示」选的不是「不显示」就算开：place 空 = 这一枚没开
            enabled: !p["place"].as_str().unwrap_or("").is_empty(),
            place: p["place"].as_str().unwrap_or("tray_left").to_string(),
            size: p["size"].as_i64().unwrap_or(0) as i32,
            offset: p["offset"].as_i64().unwrap_or(0) as i32,
            icon: p["icon"].as_str().unwrap_or("").to_string(),
        })
        .collect()
}













