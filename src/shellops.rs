//! shell 相关的动作：启动、定位、建快捷方式、进回收站。
//!
//! 全部走 Win32，不再借 PowerShell / ctypes，所以比 Python 版快一截。

use std::ffi::c_void;
use std::path::{Path, PathBuf};

use windows::core::{Interface, HSTRING, PCWSTR};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, IPersistFile, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED,
};
use windows::Win32::UI::Shell::{
    IShellLinkW, ShellExecuteW, ShellLink, SHFileOperationW, FOF_ALLOWUNDO, FOF_NOCONFIRMATION,
    FOF_NOERRORUI, FOF_SILENT, FO_DELETE, SHFILEOPSTRUCTW,
};
use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;

fn com_ready() {
    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
    }
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// 打开一个路径；`admin` = 以管理员身份。
pub fn launch(path: &str, admin: bool) -> bool {
    let verb = if admin { HSTRING::from("runas") } else { HSTRING::from("open") };
    let file = HSTRING::from(path);
    let dir = Path::new(path)
        .parent()
        .map(|p| HSTRING::from(p.to_string_lossy().to_string()))
        .unwrap_or_default();
    unsafe {
        let r = ShellExecuteW(
            None,
            &verb,
            &file,
            None,
            &dir,
            SW_SHOWNORMAL,
        );
        r.0 as usize > 32
    }
}

/// 在资源管理器里定位（选中）这个文件。
pub fn reveal(path: &str) -> bool {
    let arg = format!("/select,\"{}\"", path);
    std::process::Command::new("explorer")
        .arg(arg)
        .spawn()
        .is_ok()
}

/// 建一个 `.lnk`。同名文件已存在就直接覆盖。
pub fn make_lnk(target: &str, lnk: &Path, workdir: Option<&Path>) -> bool {
    com_ready();
    unsafe {
        let link: IShellLinkW = match CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER) {
            Ok(v) => v,
            Err(_) => return false,
        };
        let t = HSTRING::from(target);
        if link.SetPath(&t).is_err() {
            return false;
        }
        let wd = workdir
            .map(|p| HSTRING::from(p.to_string_lossy().to_string()))
            .or_else(|| {
                Path::new(target)
                    .parent()
                    .map(|p| HSTRING::from(p.to_string_lossy().to_string()))
            });
        if let Some(wd) = wd {
            let _ = link.SetWorkingDirectory(&wd);
        }
        let file: IPersistFile = match link.cast() {
            Ok(v) => v,
            Err(_) => return false,
        };
        let lp = HSTRING::from(lnk.to_string_lossy().to_string());
        file.Save(&lp, true).is_ok()
    }
}

/// 给一个目标起个不重名的 `.lnk` 路径：`名字.lnk`、`名字 (2).lnk`…
pub fn free_lnk_path(home: &Path, stem: &str) -> PathBuf {
    let base = sanitize(stem);
    let mut candidate = home.join(format!("{}.lnk", base));
    let mut n = 2;
    while candidate.exists() {
        candidate = home.join(format!("{} ({}).lnk", base, n));
        n += 1;
        if n > 999 {
            break;
        }
    }
    candidate
}

/// 文件名里 Windows 不认的字符换成 `_`。
pub fn sanitize(name: &str) -> String {
    let cleaned: String = name
        .chars()
        .map(|c| match c {
            '\\' | '/' | ':' | '*' | '?' | '"' | '<' | '>' | '|' => '_',
            _ => c,
        })
        .collect();
    let trimmed = cleaned.trim().trim_end_matches('.').trim();
    if trimmed.is_empty() {
        "未命名".to_string()
    } else {
        trimmed.to_string()
    }
}

/// 送进回收站（能撤销的那种）。返回是否成功。
pub fn recycle(path: &str) -> bool {
    if !Path::new(path).exists() {
        return false;
    }
    let mut from = wide(path);
    from.push(0); // 列表结尾要双 0
    let mut op = SHFILEOPSTRUCTW {
        wFunc: FO_DELETE,
        pFrom: PCWSTR(from.as_ptr()),
        fFlags: (FOF_ALLOWUNDO.0 | FOF_NOCONFIRMATION.0 | FOF_SILENT.0 | FOF_NOERRORUI.0) as u16,
        ..Default::default()
    };
    unsafe { SHFileOperationW(&mut op) == 0 }
}

/// 对某个文件 / 壳项执行它自己登记的动词（比如回收站的「清空回收站」）。
pub fn run_verb(path: &str, verb: &str) -> bool {
    let v = HSTRING::from(verb);
    let file = HSTRING::from(path);
    unsafe { ShellExecuteW(None, &v, &file, None, None, SW_SHOWNORMAL).0 as usize > 32 }
}

/* ------------------------------------------------- 文件类型 / 壳项自带的动词
   照 Python 版 desk_icons.file_verbs / shell_verbs / _verbs_under：
   读 `Software\Classes\.ext` 的默认 ProgID，再去 `ProgID\shell` 下把动词列出来；
   「::{CLSID}」这种桌面虚拟项则直接读 `Software\Classes\CLSID\{…}\shell`。
   跳过默认动词、open、ProgrammaticAccessOnly、LegacyDisable，以及没写 command 的。 */

use winreg::enums::{HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, KEY_READ};
use winreg::RegKey;

fn reg_default(root: &RegKey, path: &str) -> String {
    root.open_subkey_with_flags(path, KEY_READ)
        .and_then(|k| k.get_value::<String, _>(""))
        .unwrap_or_default()
}

fn reg_has(root: &RegKey, path: &str, name: &str) -> bool {
    root.open_subkey_with_flags(path, KEY_READ)
        .map(|k| k.get_value::<String, _>(name).is_ok() || k.get_raw_value(name).is_ok())
        .unwrap_or(false)
}

fn verbs_under(shell_key: &str) -> Vec<(String, String)> {
    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    let hklm = RegKey::predef(HKEY_LOCAL_MACHINE);
    let mut default_verb = String::new();
    for root in [&hkcu, &hklm] {
        let d = reg_default(root, shell_key);
        if !d.is_empty() {
            default_verb = d;
            break;
        }
    }
    let mut out: Vec<(String, String)> = Vec::new();
    let mut seen: std::collections::HashSet<String> = std::collections::HashSet::new();
    for root in [&hkcu, &hklm] {
        let Ok(shell) = root.open_subkey_with_flags(shell_key, KEY_READ) else {
            continue;
        };
        for name in shell.enum_keys().filter_map(Result::ok) {
            let low = name.to_lowercase();
            if seen.contains(&low) || name == default_verb || low == "open" {
                continue;
            }
            let item_key = format!("{}\\{}", shell_key, name);
            let label = reg_default(root, &item_key).replace('&', "").trim().to_string();
            if label.is_empty() || label.starts_with('@') {
                continue;
            }
            if reg_has(root, &item_key, "ProgrammaticAccessOnly")
                || reg_has(root, &item_key, "LegacyDisable")
            {
                continue;
            }
            if !reg_has(root, &format!("{}\\command", item_key), "") {
                continue;
            }
            seen.insert(low);
            out.push((name.clone(), label));
        }
    }
    out
}

/// 这个条目能用的动词（文件按扩展名的 ProgID 找，壳项按 CLSID 找）。
pub fn verbs_for(path: &str) -> Vec<(String, String)> {
    let p = path.trim();
    if p.is_empty() {
        return Vec::new();
    }
    // 桌面虚拟项：::{20D04FE0-…}
    if let Some(rest) = p.strip_prefix("::{") {
        let clsid = rest.trim_end_matches('}');
        return verbs_under(&format!("Software\\Classes\\CLSID\\{}\\shell", clsid));
    }
    let Some(ext) = Path::new(p)
        .extension()
        .map(|e| format!(".{}", e.to_string_lossy().to_lowercase()))
    else {
        return Vec::new();
    };
    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    let hklm = RegKey::predef(HKEY_LOCAL_MACHINE);
    let mut prog = reg_default(&hkcu, &format!("Software\\Classes\\{}", ext));
    if prog.is_empty() {
        prog = reg_default(&hklm, &format!("Software\\Classes\\{}", ext));
    }
    if prog.is_empty() {
        return Vec::new();
    }
    verbs_under(&format!("Software\\Classes\\{}\\shell", prog))
}

/// 抹掉指针里没用到的那个 0 长度参数的占位（保持跟其它模块一致的类型签名）。
pub fn _unused(_p: *const c_void) {}
