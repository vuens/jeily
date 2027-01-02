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
    IShellLinkW, ShellExecuteW, ShellLink, SHChangeNotify, SHFileOperationW, FOF_ALLOWUNDO,
    FOF_NOCONFIRMATION, FOF_NOERRORUI, FOF_SILENT, FO_DELETE, SHFILEOPSTRUCTW, SHCNE_ASSOCCHANGED,
    SHCNF_IDLIST,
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
    // 壳项（`::{CLSID}`，此电脑 / 网络 / 控制面板 / 系统回收站，以及第三方往桌面塞的
    // 外壳对象，比如 Arke 回收站）：直接把 `::{…}` 当路径扔给 ShellExecuteW 是**不会有
    // 反应的**——系统把它抛给注册在它身上的某个文件夹处理器，处理器收下就完了（Arke 的
    // 日志里只有一句 `folder COM: execute … verb "open"`，没有下文，窗口一个都不开）。
    // 桌面双击走的是这个 CLSID 的 `shell` 键默认动词（Arke 写的是 `0open`），所以这边也
    // 照 `shell\<默认动词>\command` 那条命令行走。系统那几项（此电脑 / 网络 / 控制面板 /
    // 回收站）不登记 command，取不到就照旧 fallback 到 ShellExecuteW。
    let p = path.trim();
    if !admin {
        if let Some(verb) = shell_item_default_verb(p) {
            if run_verb(p, &verb) {
                return true;
            }
        }
    }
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

/// 桌面壳项（`::{CLSID}`）的显示名：照原版 desk_icons.shell_display_name ——
/// 内置表优先（这些 CLSID 的键在 HKLM，有的干脆没有默认值），再读 CLSID 键默认值（HKCU → HKLM）。
/// 认不出就返回 None，让调用方回退到原来的路径处理。
pub fn shell_display_name(path: &str) -> Option<String> {
    let clsid = path.trim().strip_prefix("::")?;
    if !clsid.starts_with('{') {
        return None;
    }
    const KNOWN: [(&str, &str); 6] = [
        ("{20D04FE0-3AEA-1069-A2D8-08002B30309D}", "此电脑"),
        ("{645FF040-5081-101B-9F08-00AA002F954E}", "回收站"),
        ("{F02C1A0D-BE21-4350-88B0-7367FC96EF3C}", "网络"),
        ("{26EE0668-A00A-44D7-9371-BEB064C98683}", "控制面板"),
        ("{5399E694-6CE5-4D6C-8FCE-1D8870FDCBA0}", "控制面板(经典)"),
        ("{59031A47-3F72-44A7-89C5-5595FE6B30EE}", "用户文件夹"),
    ];
    for (c, n) in KNOWN.iter() {
        if c.eq_ignore_ascii_case(clsid) {
            return Some((*n).to_string());
        }
    }
    let key = format!("Software\\Classes\\CLSID\\{}", clsid);
    for root in [HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE] {
        let r = RegKey::predef(root);
        let d = reg_default(&r, &key);
        let t = d.trim();
        if !t.is_empty() && !t.starts_with('@') {
            return Some(t.to_string());
        }
    }
    None
}

/// 右键「桌面图标」子菜单里那四项（原版 `DESKTOP_VIRTUALS`）。
pub const DESKTOP_VIRTUALS: [(&str, &str); 4] = [
    ("{20D04FE0-3AEA-1069-A2D8-08002B30309D}", "此电脑"),
    ("{645FF040-5081-101B-9F08-00AA002F954E}", "回收站"),
    ("{F02C1A0D-BE21-4350-88B0-7367FC96EF3C}", "网络"),
    ("{26EE0668-A00A-44D7-9371-BEB064C98683}", "控制面板"),
];

/// 用户桌面 + 公共桌面（原版 `_desktop_dirs`）。
pub fn desktop_dirs() -> Vec<PathBuf> {
    use windows::Win32::UI::Shell::{
        SHGetKnownFolderPath, FOLDERID_Desktop, FOLDERID_PublicDesktop, KF_FLAG_DEFAULT,
    };
    let mut out = Vec::new();
    for id in [&FOLDERID_Desktop, &FOLDERID_PublicDesktop] {
        unsafe {
            if let Ok(p) = SHGetKnownFolderPath(id, KF_FLAG_DEFAULT, None) {
                if !p.is_null() {
                    let s = p.to_string().unwrap_or_default();
                    windows::Win32::System::Com::CoTaskMemFree(Some(p.0 as *const c_void));
                    if !s.is_empty() {
                        out.push(PathBuf::from(s));
                    }
                }
            }
        }
    }
    out
}

/// 桌面那 6 个虚拟项（原版 `SHELL_DESK_ICONS` 的键）。
pub const DESK_ICON_CLSIDS: [&str; 6] = [
    "{20D04FE0-3AEA-1069-A2D8-08002B30309D}",
    "{645FF040-5081-101B-9F08-00AA002F954E}",
    "{F02C1A0D-BE21-4350-88B0-7367FC96EF3C}",
    "{26EE0668-A00A-44D7-9371-BEB064C98683}",
    "{5399E694-6CE5-4D6C-8FCE-1D8870FDCBA0}",
    "{59031A47-3F72-44A7-89C5-5595FE6B30EE}",
];

/// 把桌面那个虚拟图标显示 / 隐藏掉（照原版 `desk_icons.set_desk_icon`：
/// 复制就该留着桌面那份，移动才把它从桌面收起来）。
///
/// 只认上面那 6 个内置 CLSID —— 自定义外壳项（Arke 回收站）原版也不动它，
/// 写了 HideDesktopIcons 反而会让它的状态机和资源管理器打架。
pub fn set_desk_icon(clsid: &str, visible: bool) -> bool {
    let c = clsid
        .trim()
        .trim_start_matches("::")
        .to_uppercase();
    if !DESK_ICON_CLSIDS.iter().any(|k| k.eq_ignore_ascii_case(&c)) {
        return false;
    }
    let value: u32 = if visible { 0 } else { 1 };
    let mut ok = true;
    for sub in ["NewStartPanel", "ClassicStartMenu"] {
        let path = format!(
            "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\HideDesktopIcons\\{}",
            sub
        );
        match winreg::RegKey::predef(winreg::enums::HKEY_CURRENT_USER).create_subkey(&path) {
            Ok((key, _)) => {
                if key.set_value(&c, &value).is_err() {
                    ok = false;
                }
            }
            Err(_) => ok = false,
        }
    }
    // 光改注册表桌面不会自己重画
    unsafe {
        SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None);
    }
    ok
}

/// 打开桌面文件夹（原版右键菜单里的「打开桌面文件夹」）。
pub fn open_desktop() -> bool {
    let verb = HSTRING::from("open");
    let what = HSTRING::from("shell:Desktop");
    unsafe {
        let r = ShellExecuteW(None, &verb, &what, None, None, SW_SHOWNORMAL);
        r.0 as usize > 32
    }
}

/// 把注册表里那条命令拆成「程序 + 参数」，认得双引号。
/// 例：`"C:\WINDOWS\System32\wscript.exe" //nologo "…\run-task.vbs" ArkeBinRestore`
fn split_cmdline(cmd: &str) -> Option<(String, Vec<String>)> {
    let mut args: Vec<String> = Vec::new();
    let mut cur = String::new();
    let mut quote = false;
    for ch in cmd.trim().chars() {
        match ch {
            '"' => quote = !quote,
            ' ' | '\t' if !quote => {
                if !cur.is_empty() {
                    args.push(std::mem::take(&mut cur));
                }
            }
            _ => cur.push(ch),
        }
    }
    if !cur.is_empty() {
        args.push(cur);
    }
    if args.is_empty() {
        return None;
    }
    let prog = args.remove(0);
    Some((prog, args))
}

/// 对某个文件 / 壳项执行它自己登记的动词（比如回收站的「清空回收站」）。
pub fn run_verb(path: &str, verb: &str) -> bool {
    // 壳项（::{CLSID}）：ShellExecuteW 拿 `::{…}` 当路径是走不通的，照原版
    // desk_icons.run_verb 走注册表里那条 `shell\<verb>\command` 命令行。
    if let Some(clsid) = path.trim().strip_prefix("::") {
        let key = format!("Software\\Classes\\CLSID\\{}\\shell\\{}\\command", clsid, verb);
        for root in [HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE] {
            let r = RegKey::predef(root);
            if let Ok(k) = r.open_subkey_with_flags(&key, KEY_READ) {
                if let Ok(cmd) = k.get_value::<String, _>("") {
                    if let Some((prog, args)) = split_cmdline(&cmd) {
                        return std::process::Command::new(prog).args(args).spawn().is_ok();
                    }
                }
            }
        }
    }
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
    // 注册表枚举顺序不保证稳定，按动词名排一遍（0open/1restore/2empty 这样的前缀就是顺序）
    out.sort_by(|a, b| a.0.cmp(&b.0));
    out
}

/// 这个条目能用的动词（文件按扩展名的 ProgID 找，壳项按 CLSID 找）。
pub fn verbs_for(path: &str) -> Vec<(String, String)> {
    let p = path.trim();
    if p.is_empty() {
        return Vec::new();
    }
    // 桌面虚拟项：::{20D04FE0-…}（注意注册表键名本身带花括号，别剥掉）
    if let Some(rest) = p.strip_prefix("::{") {
        let inner = rest.trim_end_matches('}');
        return verbs_under(&format!("Software\\Classes\\CLSID\\{{{}}}\\shell", inner));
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

/// 壳项（`::{CLSID}`）`shell` 键登记的默认动词（双击走的那一个）。
/// 没有登记、或者不是 `::{…}` 形状，都返回 None。
fn shell_item_default_verb(path: &str) -> Option<String> {
    let clsid = path.trim().strip_prefix("::")?;
    if !clsid.starts_with('{') || !clsid.ends_with('}') {
        return None;
    }
    let key = format!("Software\\Classes\\CLSID\\{}\\shell", clsid);
    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    let hklm = RegKey::predef(HKEY_LOCAL_MACHINE);
    for root in [&hkcu, &hklm] {
        let d = reg_default(root, &key);
        if !d.is_empty() {
            return Some(d);
        }
    }
    None
}

/// 抹掉指针里没用到的那个 0 长度参数的占位（保持跟其它模块一致的类型签名）。
pub fn _unused(_p: *const c_void) {}
