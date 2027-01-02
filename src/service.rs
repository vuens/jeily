//! 开机自启：JeilyService 系统服务（照原版 `service.py` 逐段搬过来）。
//!
//! LocalSystem 常驻，每 5 秒看一眼当前交互式会话里有没有 JeilyRS.exe，
//! 没有就用那个用户的 token 在 `winsta0\default` 上把它拉起来。
//! 比注册表 Run 稳：不撞开机竞态，被管家杀了也能自己回来。
//!
//! 用户从托盘点「退出」时写一个 pause 标记，服务在同一开机周期内闭嘴。

use std::ffi::c_void;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};

use windows::core::{PCWSTR, PWSTR};
use windows::Win32::Foundation::{CloseHandle, HANDLE};
use windows::Win32::Foundation::LUID;
use windows::Win32::Security::{
    AdjustTokenPrivileges, LookupPrivilegeValueW, TOKEN_ADJUST_PRIVILEGES, TOKEN_PRIVILEGES, TOKEN_QUERY,
};
use windows::Win32::System::Environment::{CreateEnvironmentBlock, DestroyEnvironmentBlock};
use windows::Win32::System::RemoteDesktop::{
    ProcessIdToSessionId, WTSEnumerateSessionsW, WTSFreeMemory, WTSQueryUserToken, WTS_SESSION_INFOW,
    WTS_CURRENT_SERVER_HANDLE,
};
use windows::Win32::System::Services::{
    RegisterServiceCtrlHandlerW, SetServiceStatus, StartServiceCtrlDispatcherW, SERVICE_ACCEPT_SHUTDOWN,
    SERVICE_ACCEPT_STOP, SERVICE_CONTROL_INTERROGATE, SERVICE_CONTROL_SHUTDOWN, SERVICE_CONTROL_STOP,
    SERVICE_RUNNING, SERVICE_START_PENDING, SERVICE_STATUS, SERVICE_STATUS_CURRENT_STATE,
    SERVICE_STATUS_HANDLE, SERVICE_STOP_PENDING, SERVICE_STOPPED, SERVICE_TABLE_ENTRYW,
    SERVICE_WIN32_OWN_PROCESS,
};
use windows::Win32::System::Threading::{
    CreateProcessAsUserW, OpenProcessToken, CREATE_UNICODE_ENVIRONMENT,
    PROCESS_INFORMATION, STARTUPINFOW,
};
use windows::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS,
};

pub const SERVICE_NAME: &str = "JeilyService";
pub const SERVICE_DISPLAY: &str = "Jeily 桌面面板守护";
pub const SERVICE_DESC: &str = "Jeily：开机或在当前用户会话被结束后自动拉起桌面面板，轮询 5 秒";
const POLL_SECONDS: u64 = 5;
/// 服务要拉起的窗口程序名（正式版就是 `Jeily.exe`，装服务时按当前 exe 定）。
const GUI_EXE: &str = "Jeily.exe";

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

fn now_stamp() -> String {
    // 服务没有控制台，全写文件；时间戳用秒级就够，别为它引依赖
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    format!("{}", secs)
}

pub fn app_dir() -> PathBuf {
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(Path::to_path_buf))
        .unwrap_or_else(|| PathBuf::from("."))
}

pub fn log(msg: &str) {
    use std::io::Write;
    let path = app_dir().join("service.log");
    if let Ok(md) = std::fs::metadata(&path) {
        if md.len() > 512 * 1024 {
            let _ = std::fs::rename(&path, app_dir().join("service.old.log"));
        }
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&path) {
        let _ = writeln!(f, "{}  {}", now_stamp(), msg);
    }
}

/* ---------------------------------------------------------------- 暂停标记 */

fn boot_time() -> f64 {
    let ms = unsafe { windows::Win32::System::SystemInformation::GetTickCount64() };
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);
    now - ms as f64 / 1000.0
}

fn pause_path() -> PathBuf {
    app_dir().join(".service_pause")
}

/// 用户主动退出面板：同一开机周期内别拉起。
pub fn set_pause() {
    let text = format!("{{\"boot\": {:.1}}}", boot_time());
    let _ = std::fs::write(pause_path(), text);
}

pub fn clear_pause() {
    let _ = std::fs::remove_file(pause_path());
}

fn paused() -> bool {
    let Ok(text) = std::fs::read_to_string(pause_path()) else {
        return false;
    };
    let boot = text
        .split("\"boot\"")
        .nth(1)
        .and_then(|s| s.split(':').nth(1))
        .map(|s| s.trim().trim_end_matches('}').trim().to_string())
        .and_then(|s| s.parse::<f64>().ok())
        .unwrap_or(0.0);
    (boot - boot_time()).abs() < 120.0
}

/* ---------------------------------------------------------------- 查询 / 安装 / 卸载
   安装与卸载走 `sc.exe`：同一个 SCM，命令短、不受 UAC 之外的坑影响；
   查询也走它，省得为几个结构体引一堆 feature。 */

fn sc(args: &[&str]) -> std::process::Output {
    let mut cmd = std::process::Command::new("sc.exe");
    cmd.args(args);
    // 启动时会查一次服务状态（installed）；不隐藏的话那个黑框会闪一下
    crate::no_window(&mut cmd);
    cmd.output()
        .unwrap_or_else(|_| std::process::Output {
            status: std::process::ExitStatus::default(),
            stdout: Vec::new(),
            stderr: Vec::new(),
        })
}

/// 把 `sc.exe` 的输出压成一行，出错时给界面提示用
fn brief(out: &std::process::Output) -> String {
    let text = format!(
        "{}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    let line = text
        .lines()
        .map(str::trim)
        .find(|l| !l.is_empty())
        .unwrap_or("没有输出")
        .to_string();
    line
}

pub fn installed() -> bool {    let out = sc(&["query", SERVICE_NAME]);
    String::from_utf8_lossy(&out.stdout).contains("SERVICE_NAME")
}

/// (状态文本, 是否在跑)
pub fn state() -> (String, bool) {
    let out = sc(&["query", SERVICE_NAME]);
    let text = String::from_utf8_lossy(&out.stdout).to_string();
    if !text.contains("SERVICE_NAME") {
        return ("未安装".into(), false);
    }
    for line in text.lines() {
        if let Some((k, v)) = line.split_once(':') {
            if k.trim().eq_ignore_ascii_case("STATE") {
                let v = v.trim();
                let running = v.starts_with("4");
                let name = match v.split_whitespace().next().unwrap_or("") {
                    "1" => "已停止",
                    "2" => "启动中",
                    "3" => "停止中",
                    "4" => "运行中",
                    _ => v,
                };
                return (name.to_string(), running);
            }
        }
    }
    ("未知".into(), false)
}

/// 写进服务 binPath 的命令行：同一个 exe + `--service-run`
pub fn service_command_line() -> String {
    let exe = std::env::current_exe()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_default();
    format!("\"{}\" --service-run", exe)
}

/// 装服务（要管理员）。已经装过就改成当前 exe 再重启，保证 binPath 指向这一份 exe。
///
/// 成败一律看 `sc.exe` 的退出码，不看输出文字：它的提示是本地化的，中文系统里
/// 根本没有 `FAILED`，靠文字判断会把「服务已存在」当成创建成功，路径永远改不过来。
pub fn install() -> (bool, String) {
    let bin = service_command_line();
    let create = sc(&[
        "create",
        SERVICE_NAME,
        "binPath=",
        &bin,
        "start=",
        "auto",
        "DisplayName=",
        SERVICE_DISPLAY,
        "obj=",
        "LocalSystem",
    ]);
    if !create.status.success() {
        // 创建失败多半是「服务已存在」（1073）：把路径改到当前 exe 上
        let cfg = sc(&[
            "config",
            SERVICE_NAME,
            "binPath=",
            &bin,
            "start=",
            "auto",
            "obj=",
            "LocalSystem",
        ]);
        if !cfg.status.success() {
            return (false, format!("更新服务失败：{}", brief(&cfg)));
        }
        // 先停，SCM 松开旧 exe 之后才会按新路径起
        let _ = sc(&["stop", SERVICE_NAME]);
        for _ in 0..40 {
            std::thread::sleep(std::time::Duration::from_millis(250));
            if !state().1 {
                break;
            }
        }
    }
    let _ = sc(&["description", SERVICE_NAME, SERVICE_DESC]);
    let _ = sc(&["start", SERVICE_NAME]);
    // 起没起来也看状态：已经在跑（1056）同样算成功
    for _ in 0..20 {
        if state().1 {
            return (true, "服务已安装并启动".into());
        }
        std::thread::sleep(std::time::Duration::from_millis(250));
    }
    let (st, _) = state();
    (true, format!("服务已装好，但没起来（{}）", st))
}

/// 卸服务（要管理员）
pub fn uninstall() -> (bool, String) {
    if !installed() {
        return (true, "服务本来就没装".into());
    }
    let _ = sc(&["stop", SERVICE_NAME]);
    for _ in 0..20 {
        std::thread::sleep(std::time::Duration::from_millis(250));
        let (_, running) = state();
        if !running {
            break;
        }
    }
    let out = sc(&["delete", SERVICE_NAME]);
    if !out.status.success() && installed() {
        return (false, format!("删除服务失败：{}", brief(&out)));
    }
    (true, "服务已停止并删除".into())
}

/// 以管理员身份重新启动自己跑某个参数（用户点 UAC 才算成功）
pub fn elevate(flag: &str) -> bool {
    let exe = std::env::current_exe()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_default();
    let verb = wide("runas");
    let file = wide(&exe);
    let params = wide(flag);
    let rc = unsafe {
        windows::Win32::UI::Shell::ShellExecuteW(
            None,
            PCWSTR(verb.as_ptr()),
            PCWSTR(file.as_ptr()),
            PCWSTR(params.as_ptr()),
            None,
            windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL,
        )
    };
    rc.0 as usize > 32
}

/* ---------------------------------------------------------------- 在用户会话里拉起面板 */

fn enable_privileges() {
    unsafe {
        let mut token = HANDLE::default();
        if OpenProcessToken(
            windows::Win32::System::Threading::GetCurrentProcess(),
            TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
            &mut token,
        )
        .is_err()
        {
            return;
        }
        for name in ["SeAssignPrimaryTokenPrivilege", "SeIncreaseQuotaPrivilege"] {
            let w = wide(name);
            let mut luid = LUID::default();
            if LookupPrivilegeValueW(None, PCWSTR(w.as_ptr()), &mut luid).is_err() {
                continue;
            }
            let tp = TOKEN_PRIVILEGES {
                PrivilegeCount: 1,
                Privileges: [windows::Win32::Security::LUID_AND_ATTRIBUTES {
                    Luid: luid,
                    Attributes: windows::Win32::Security::TOKEN_PRIVILEGES_ATTRIBUTES(0x2),
                }],
            };
            let _ = AdjustTokenPrivileges(token, false, Some(&tp), 0, None, None);
        }
        let _ = CloseHandle(token);
    }
}

fn sessions() -> Vec<(u32, i32)> {
    let mut out = Vec::new();
    let mut ptr: *mut WTS_SESSION_INFOW = std::ptr::null_mut();
    let mut count = 0u32;
    let ok = unsafe { WTSEnumerateSessionsW(Some(WTS_CURRENT_SERVER_HANDLE), 0, 1, &mut ptr, &mut count) };
    if ok.is_err() || ptr.is_null() {
        return out;
    }
    for i in 0..count as usize {
        let item = unsafe { *ptr.add(i) };
        out.push((item.SessionId, item.State.0));
    }
    unsafe { WTSFreeMemory(ptr as *mut c_void) };
    out
}

fn process_running(exe_name: &str, session_id: u32) -> bool {
    let snap = unsafe { CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) };
    let Ok(snap) = snap else {
        return false;
    };
    let mut entry = PROCESSENTRY32W {
        dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32,
        ..Default::default()
    };
    let mut found = false;
    unsafe {
        if Process32FirstW(snap, &mut entry).is_ok() {
            loop {
                let name = String::from_utf16_lossy(
                    &entry
                        .szExeFile
                        .iter()
                        .copied()
                        .take_while(|c| *c != 0)
                        .collect::<Vec<u16>>(),
                );
                if name.eq_ignore_ascii_case(exe_name) {
                    let mut sid = 0u32;
                    if ProcessIdToSessionId(entry.th32ProcessID, &mut sid).is_ok()
                        && sid == session_id
                        && entry.th32ProcessID != std::process::id()
                    {
                        found = true;
                        break;
                    }
                }
                if Process32NextW(snap, &mut entry).is_err() {
                    break;
                }
            }
        }
        let _ = CloseHandle(snap);
    }
    found
}

/// 服务该拉起的 exe / 工作目录（就是服务自己那个 exe）
fn gui_target() -> (PathBuf, PathBuf) {
    let exe = std::env::current_exe().unwrap_or_else(|_| PathBuf::from(GUI_EXE));
    let dir = exe.parent().map(Path::to_path_buf).unwrap_or_else(|| PathBuf::from("."));
    (exe, dir)
}

fn launch_in_session(session_id: u32, exe: &Path, workdir: &Path) -> (bool, String) {
    unsafe {
        let mut token = HANDLE::default();
        if WTSQueryUserToken(session_id, &mut token).is_err() {
            return (false, "WTSQueryUserToken 失败".into());
        }
        // 用用户 token 生成环境块：子进程才拿到自己的 TEMP/TMP（否则继承 SYSTEM 的）
        let mut env: *mut c_void = std::ptr::null_mut();
        let env_ok = CreateEnvironmentBlock(&mut env, Some(token), false).is_ok() && !env.is_null();

        let mut si = STARTUPINFOW {
            cb: std::mem::size_of::<STARTUPINFOW>() as u32,
            ..Default::default()
        };
        let desktop = wide("winsta0\\default");
        si.lpDesktop = windows::core::PWSTR(desktop.as_ptr() as *mut u16);

        let mut file = wide(&exe.to_string_lossy());
        // 带 --service：GUI 由此知道自己是「服务自动拉起」的一份，
        // 已经有一份在跑时只许安静退出，不许去 nudge 把面板弹出来。
        let mut cmdline = wide(&format!("\"{}\" --service", exe.display()));
        let dir = wide(&workdir.to_string_lossy());
        let mut pi = PROCESS_INFORMATION::default();
        let created = CreateProcessAsUserW(
            Some(token),
            PCWSTR(file.as_mut_ptr()),
            Some(PWSTR(cmdline.as_mut_ptr())),
            None,
            None,
            false,
            if env_ok {
                CREATE_UNICODE_ENVIRONMENT
            } else {
                Default::default()
            },
            if env_ok { Some(env) } else { None },
            PCWSTR(dir.as_ptr()),
            &si,
            &mut pi,
        );
        let ok = created.is_ok();
        let msg = if ok {
            format!("pid={} env={}", pi.dwProcessId, if env_ok { "user" } else { "inherit" })
        } else {
            format!("CreateProcessAsUser 失败 {:?}", created.err())
        };
        if ok {
            let _ = CloseHandle(pi.hThread);
            let _ = CloseHandle(pi.hProcess);
        }
        if env_ok {
            let _ = DestroyEnvironmentBlock(env);
        }
        let _ = CloseHandle(token);
        (ok, msg)
    }
}

pub fn ensure_running() {
    if paused() {
        return;
    }
    let (exe, workdir) = gui_target();
    let name = exe
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| GUI_EXE.to_string());
    for (sid, st) in sessions() {
        if st != 0 {
            // WTSActive == 0
            continue;
        }
        // 有没有在跑：先看进程名，再看这个会话里有没有「捷易理」的窗口（隐藏的也算）。
        // 只看进程名会漏掉「程序换了个文件名还在跑」的那种，一漏就每 5 秒拉一份新的。
        if process_running(&name, sid) || gui_window_alive(sid) {
            continue;
        }
        let (ok, msg) = launch_in_session(sid, &exe, &workdir);
        log(&format!("拉起 sid={} ok={} {}", sid, ok, msg));
    }
}

static GW_SID: AtomicU32 = AtomicU32::new(u32::MAX);
static GW_FOUND: AtomicBool = AtomicBool::new(false);

unsafe extern "system" fn gw_proc(
    hwnd: windows::Win32::Foundation::HWND,
    _l: windows::Win32::Foundation::LPARAM,
) -> windows::core::BOOL {
    use windows::Win32::UI::WindowsAndMessaging::{GetWindowTextW, GetWindowThreadProcessId};
    let mut buf = [0u16; 160];
    let n = unsafe { GetWindowTextW(hwnd, &mut buf) };
    if n <= 0 {
        return true.into();
    }
    let title = String::from_utf16_lossy(&buf[..(n as usize).min(buf.len())]);
    if !title.contains(crate::config::APP_NAME) {
        return true.into();
    }
    let mut pid = 0u32;
    unsafe { GetWindowThreadProcessId(hwnd, Some(&mut pid)) };
    let mut sid = u32::MAX;
    if unsafe { ProcessIdToSessionId(pid, &mut sid) }.is_ok()
        && sid == GW_SID.load(Ordering::SeqCst)
    {
        GW_FOUND.store(true, Ordering::SeqCst);
        return false.into();
    }
    true.into()
}

/// 这个会话里有没有「捷易理」的窗口（主面板 / 任务栏小方块 / 菜单都算；隐藏的也算）。
fn gui_window_alive(session_id: u32) -> bool {
    use windows::Win32::Foundation::LPARAM;
    use windows::Win32::UI::WindowsAndMessaging::EnumWindows;
    GW_SID.store(session_id, Ordering::SeqCst);
    GW_FOUND.store(false, Ordering::SeqCst);
    unsafe {
        let _ = EnumWindows(Some(gw_proc), LPARAM(0));
    }
    GW_FOUND.load(Ordering::SeqCst)
}

/* ---------------------------------------------------------------- 服务本体 */

static STOP: AtomicBool = AtomicBool::new(false);
static mut STATUS_HANDLE: usize = 0;

unsafe fn report(current: SERVICE_STATUS_CURRENT_STATE, accepted: u32) {
    let handle = STATUS_HANDLE;
    if handle == 0 {
        return;
    }
    let handle = SERVICE_STATUS_HANDLE(handle as *mut c_void);
    let st = SERVICE_STATUS {
        dwServiceType: SERVICE_WIN32_OWN_PROCESS,
        dwCurrentState: current,
        dwControlsAccepted: accepted,
        dwWin32ExitCode: 0,
        dwServiceSpecificExitCode: 0,
        dwCheckPoint: 0,
        dwWaitHint: 3000,
    };
    let _ = SetServiceStatus(handle, &st);
}

unsafe extern "system" fn on_control(ctrl: u32) {
    match ctrl {
        SERVICE_CONTROL_STOP | SERVICE_CONTROL_SHUTDOWN => {
            report(SERVICE_STOP_PENDING, SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN);
            STOP.store(true, Ordering::SeqCst);
        }
        SERVICE_CONTROL_INTERROGATE => {
            report(SERVICE_RUNNING, SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN);
        }
        _ => {}
    }
}

unsafe extern "system" fn service_main(_argc: u32, _argv: *mut windows::core::PWSTR) {
    let name = wide(SERVICE_NAME);
    STATUS_HANDLE = match RegisterServiceCtrlHandlerW(PCWSTR(name.as_ptr()), Some(on_control)) {
        Ok(h) => h.0 as usize,
        Err(_) => 0,
    };
    if STATUS_HANDLE == 0 {
        log("RegisterServiceCtrlHandler 失败");
        return;
    }
    report(SERVICE_START_PENDING, 0);
    enable_privileges();
    report(SERVICE_RUNNING, SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN);
    log(&format!("服务启动，目标 {}", gui_target().0.display()));
    while !STOP.load(Ordering::SeqCst) {
        ensure_running();
        for _ in 0..POLL_SECONDS * 4 {
            if STOP.load(Ordering::SeqCst) {
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(250));
        }
    }
    report(SERVICE_STOPPED, 0);
    log("服务已停止");
}

/// 由 SCM 调用：进入服务分发循环。返回进程退出码。
pub fn run_service() -> i32 {
    let name = wide(SERVICE_NAME);
    let table = [
        SERVICE_TABLE_ENTRYW {
            lpServiceName: windows::core::PWSTR(name.as_ptr() as *mut u16),
            lpServiceProc: Some(service_main),
        },
        SERVICE_TABLE_ENTRYW {
            lpServiceName: windows::core::PWSTR(std::ptr::null_mut()),
            lpServiceProc: None,
        },
    ];
    let ok = unsafe { StartServiceCtrlDispatcherW(&table as *const _) };
    if ok.is_err() {
        println!("StartServiceCtrlDispatcher 失败（这个参数只能由服务管理器调用）");
        return 1;
    }
    0
}
