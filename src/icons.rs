//! 图标：把 Windows 的「大图标 / jumbo 256」取出来，转成 PNG 的 data URL 交给前端。
//!
//! 走两条路：先 `IShellItemImageFactory`（256，带缩略图品质，文件夹/快捷方式/网址都能认），
//! 不行再退回 `SHGetFileInfoW`（32）。取到 HBITMAP 后按 DIB 转 RGBA，再编码 PNG。

use base64::Engine;
use std::ffi::c_void;

use windows::core::{Interface, HSTRING, PCWSTR};
use windows::Win32::Foundation::SIZE;
use windows::Win32::Graphics::Gdi::{
    CreateCompatibleDC, DeleteDC, DeleteObject, GetDIBits, GetObjectW, BITMAP, BITMAPINFO,
    BITMAPINFOHEADER, DIB_RGB_COLORS, HBITMAP, HDC,
};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, IPersistFile, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED,
    STGM_READ,
};
use windows::Win32::UI::Shell::{
    ExtractIconExW, IShellLinkW, SHCreateItemFromParsingName, SHGetFileInfoW, ShellLink,
    IShellItemImageFactory, SHFILEINFOW, SHGFI_ICON, SHGFI_LARGEICON, SIIGBF_BIGGERSIZEOK,
    SIIGBF_ICONONLY, SIIGBF_RESIZETOFIT,
};
use windows::Win32::UI::WindowsAndMessaging::{
    DestroyIcon, PrivateExtractIconsW, HICON,
};

fn com_ready() {
    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
    }
}

/// HBITMAP → (宽, 高, RGBA)。alpha 是预乘的，这里还原回来，免得边缘发黑。
unsafe fn hbitmap_rgba(hbm: HBITMAP) -> Option<(u32, u32, Vec<u8>)> {
    let mut bm = BITMAP::default();
    if GetObjectW(
        hbm.into(),
        std::mem::size_of::<BITMAP>() as i32,
        Some(&mut bm as *mut _ as *mut c_void),
    ) == 0
    {
        return None;
    }
    let w = bm.bmWidth;
    let h = bm.bmHeight;
    if w <= 0 || h <= 0 {
        return None;
    }
    let hdc: HDC = CreateCompatibleDC(None);
    let mut bi = BITMAPINFO::default();
    bi.bmiHeader.biSize = std::mem::size_of::<BITMAPINFOHEADER>() as u32;
    bi.bmiHeader.biWidth = w;
    bi.bmiHeader.biHeight = -h; // 负高度 = 自上而下
    bi.bmiHeader.biPlanes = 1;
    bi.bmiHeader.biBitCount = 32;
    bi.bmiHeader.biCompression = 0; // BI_RGB
    let mut buf = vec![0u8; (w as usize) * (h as usize) * 4];
    let got = GetDIBits(
        hdc,
        hbm,
        0,
        h as u32,
        Some(buf.as_mut_ptr() as *mut c_void),
        &mut bi,
        DIB_RGB_COLORS,
    );
    let _ = DeleteDC(hdc);
    if got == 0 {
        return None;
    }
    let mut rgba = Vec::with_capacity(buf.len());
    for px in buf.chunks_exact(4) {
        let (b, g, r, a) = (px[0], px[1], px[2], px[3]);
        if a == 0 {
            rgba.extend_from_slice(&[0, 0, 0, 0]);
        } else if a == 255 {
            rgba.extend_from_slice(&[r, g, b, 255]);
        } else {
            let un = |c: u8| ((c as u32 * 255) / a as u32).min(255) as u8;
            rgba.extend_from_slice(&[un(r), un(g), un(b), a]);
        }
    }
    Some((w as u32, h as u32, rgba))
}

fn encode_png(w: u32, h: u32, rgba: &[u8]) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    {
        let mut enc = png::Encoder::new(&mut out, w, h);
        enc.set_color(png::ColorType::Rgba);
        enc.set_depth(png::BitDepth::Eight);
        let mut writer = enc.write_header().ok()?;
        writer.write_image_data(rgba).ok()?;
    }
    Some(out)
}

fn jumbo_frame(path: &str) -> Option<HBITMAP> {
    com_ready();
    unsafe {
        let item: IShellItemImageFactory =
            SHCreateItemFromParsingName(&HSTRING::from(path), None).ok()?;
        let size = SIZE { cx: 256, cy: 256 };
        item.GetImage(size, SIIGBF_BIGGERSIZEOK | SIIGBF_ICONONLY).ok()
    }
}

fn small_frame(path: &str) -> Option<HBITMAP> {
    unsafe {
        let mut info = SHFILEINFOW::default();
        let wide: Vec<u16> = path.encode_utf16().chain(std::iter::once(0)).collect();
        let ok = SHGetFileInfoW(
            windows::core::PCWSTR(wide.as_ptr()),
            Default::default(),
            Some(&mut info),
            std::mem::size_of::<SHFILEINFOW>() as u32,
            SHGFI_ICON | SHGFI_LARGEICON,
        );
        if ok == 0 || info.hIcon.is_invalid() {
            return None;
        }
        let icon = info.hIcon;
        // HICON → HBITMAP：GetIconInfo 拿到两张位图，用彩色那张
        use windows::Win32::UI::WindowsAndMessaging::{GetIconInfo, ICONINFO};
        let mut ii = ICONINFO::default();
        if GetIconInfo(icon, &mut ii).is_err() {
            let _ = DestroyIcon(icon);
            return None;
        }
        let hb = ii.hbmColor;
        let _ = DestroyIcon(icon);
        if hb.is_invalid() {
            return None;
        }
        // 这张位图是调用方所有，取完要自己删；先复制成 DIB 保住数据
        Some(hb)
    }
}

/// 取图标，返回 `data:image/png;base64,...`
///
/// 优先级照原版 `desk_icons.icon_for`：
/// `.url` 先按它自己写的 `IconFile/IconIndex` 抠（Qt 对你只会画白纸）；
/// `.lnk` 先看快捷方式里写死的图标（Chrome/Edge 的网页应用就在这儿），
/// 再看它指向的文件夹的 `desktop.ini`；文件夹本身就按 `desktop.ini` 的
/// `IconResource` 抠（「我的文档」那张文档图标就在这条路上）；
/// 都没命中才走壳的 jumbo / 32px。
pub fn icon_data_url(path: &str) -> Option<String> {
    com_ready();
    if let Some(png) = special_icon(path) {
        let b64 = base64::engine::general_purpose::STANDARD.encode(&png);
        return Some(format!("data:image/png;base64,{}", b64));
    }
    let frame = jumbo_frame(path).or_else(|| small_frame(path))?;
    let parsed = unsafe { hbitmap_rgba(frame) };
    unsafe {
        let _ = DeleteObject(frame.into());
    }
    let (w, h, rgba) = parsed?;
    let png = encode_png(w, h, &rgba)?;
    let b64 = base64::engine::general_purpose::STANDARD.encode(&png);
    Some(format!("data:image/png;base64,{}", b64))
}

/// 别的模块（任务栏方块的配置页预览）也要出 PNG data url，统一走这里
pub fn png_data_url(w: u32, h: u32, rgba: &[u8]) -> Option<String> {
    let png = encode_png(w, h, rgba)?;
    let b64 = base64::engine::general_purpose::STANDARD.encode(&png);
    Some(format!("data:image/png;base64,{}", b64))
}

/* ---------------------------------------------------------------- 特殊图标来源 */

/// 壳项（`::{CLSID}`）自己登记的 `DefaultIcon` 文件 + 图标号。
///
/// 照原版 `desk_icons.shell_default_icon`：**不能**走 `SHGetFileInfoW` —— 那条路取的是
/// 系统图标表里的缓存位图，壳项换了 `DefaultIcon`（回收站清空变空桶）之后系统还会给旧图。
/// 直接照注册表读 .ico / .png 文件，每次都是新读的。
fn shell_default_icon_indexed(path: &str) -> Option<(String, i32)> {
    let clsid = path.trim().strip_prefix("::")?;
    if !clsid.starts_with('{') {
        return None;
    }
    let key = format!("Software\\Classes\\CLSID\\{}\\DefaultIcon", clsid);
    for root in [
        winreg::enums::HKEY_CURRENT_USER,
        winreg::enums::HKEY_LOCAL_MACHINE,
    ] {
        let Ok(k) = winreg::RegKey::predef(root).open_subkey(&key) else {
            continue;
        };
        let Ok(raw) = k.get_value::<String, _>("") else {
            continue;
        };
        let mut text = raw.trim().to_string();
        if text.is_empty() {
            continue;
        }
        let mut index = 0i32;
        if text.starts_with('"') {
            if let Some(end) = text[1..].find('"') {
                let tail = text[end + 2..].trim_start_matches(',').trim().to_string();
                if let Ok(v) = tail.parse::<i32>() {
                    index = v;
                }
                text = text[1..1 + end].to_string();
            }
        } else if let Some((head, tail)) = text.rsplit_once(',') {
            if let Ok(v) = tail.trim().parse::<i32>() {
                index = v;
                text = head.trim().to_string();
            }
        }
        let file = expand_env(&text);
        let low = file.to_lowercase();
        if (low.ends_with(".ico") || low.ends_with(".png"))
            && std::path::Path::new(&file).is_file()
        {
            return Some((file, index));
        }
    }
    None
}

/// 壳项图标的签名（DefaultIcon 文件 + 图标号 + 修改时间 + 大小）。
/// 前端每 3 秒比一次，变了就原地换图 —— 照原版 `DeskBook._watch_shell_icons`。
pub fn shell_icon_sig(path: &str) -> String {
    let Some((file, index)) = shell_default_icon_indexed(path) else {
        return String::new();
    };
    let md = std::fs::metadata(&file).ok();
    let mtime = md
        .as_ref()
        .and_then(|m| m.modified().ok())
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let len = md.map(|m| m.len()).unwrap_or(0);
    format!("{}|{}|{}|{}", file, index, mtime, len)
}

/// 这些路径自己带图标信息，别交给壳去猜。
fn special_icon(path: &str) -> Option<Vec<u8>> {
    // 壳项：先按它自己的 DefaultIcon 抠（换状态能跟着变），没有才退回壳的缓存图标
    if path.trim().starts_with("::") {
        if let Some((ico, index)) = shell_default_icon_indexed(path) {
            if let Some(png) = icon_from_file(&ico, index, 256) {
                return Some(png);
            }
        }
        return None;
    }
    let low = path.to_lowercase();
    if low.ends_with(".url") {
        if let Some(png) = url_icon(path, 128) {
            return Some(png);
        }
    }
    if low.ends_with(".lnk") {
        // 快捷方式自己写死的图标（网页应用的图标写在这里，光看目标只能拿到浏览器那张）
        if let Some((ico, index)) = lnk_icon_location(path) {
            if std::path::Path::new(&ico).is_file() && !path.eq_ignore_ascii_case(&ico) {
                if let Some(png) = icon_from_file(&ico, index, 256) {
                    return Some(png);
                }
            }
        }
        // 指向的是文件夹：那张图标写在文件夹自己的 desktop.ini 里
        if let Some(target) = lnk_target(path) {
            if std::path::Path::new(&target).is_dir() {
                if let Some(png) = desktop_ini_icon(&target, 256) {
                    return Some(png);
                }
            }
        }
    }
    if std::path::Path::new(path).is_dir() {
        if let Some(png) = desktop_ini_icon(path, 256) {
            return Some(png);
        }
    }
    None
}

fn rgba_to_png(w: u32, h: u32, rgba: &[u8]) -> Option<Vec<u8>> {
    encode_png(w, h, rgba)
}

fn expand_env(text: &str) -> String {
    let mut out = String::new();
    let chars: Vec<char> = text.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        if chars[i] == '%' {
            if let Some(end) = chars[i + 1..].iter().position(|c| *c == '%') {
                let name: String = chars[i + 1..i + 1 + end].iter().collect();
                if let Ok(v) = std::env::var(&name) {
                    out.push_str(&v);
                    i = i + end + 2;
                    continue;
                }
            }
            out.push('%');
            i += 1;
        } else {
            out.push(chars[i]);
            i += 1;
        }
    }
    out
}

/// `.url`（InternetShortcut 那套 ini）里的字段，键一律小写。
fn url_fields(path: &str) -> std::collections::HashMap<String, String> {
    let mut out = std::collections::HashMap::new();
    let Ok(raw) = std::fs::read(path) else {
        return out;
    };
    let text = String::from_utf8_lossy(&raw).trim_start_matches('\u{feff}').to_string();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('[') || line.starts_with(';') {
            continue;
        }
        if let Some((k, v)) = line.split_once('=') {
            out.insert(k.trim().to_lowercase(), v.trim().to_string());
        }
    }
    out
}

/// `.url` 的图标：按它自己写的 IconFile / IconIndex 抠。
fn url_icon(path: &str, size: i32) -> Option<Vec<u8>> {
    let fields = url_fields(path);
    let mut ico = expand_env(fields.get("iconfile").map(String::as_str).unwrap_or("").trim());
    if !ico.is_empty() && !std::path::Path::new(&ico).is_file() {
        // 有些游戏把图标写在安装目录里，程序卸了/盘挪了就剩个失效路径
        ico = String::new();
    }
    let index = fields
        .get("iconindex")
        .and_then(|v| v.trim().parse::<i32>().ok())
        .unwrap_or(0);
    if !ico.is_empty() {
        if let Some(png) = icon_from_file(&ico, index, size.max(64)) {
            return Some(png);
        }
    }
    None
}

/// `C:\Windows\system32\imageres.dll,-112` → (文件, -112)
fn split_icon_resource(text: &str) -> (String, i32) {
    let text = expand_env(text.trim().trim_matches('"'));
    if text.is_empty() {
        return (String::new(), 0);
    }
    match text.rsplit_once(',') {
        None => (text, 0),
        Some((head, tail)) => {
            let index = tail.trim().parse::<i32>().unwrap_or(0);
            (head.trim().trim_matches('"').to_string(), index)
        }
    }
}

/// 文件夹自己在 desktop.ini 里登记的图标（Explorer 就按这个画）。
fn desktop_ini_icon(folder: &str, size: i32) -> Option<Vec<u8>> {
    if !std::path::Path::new(folder).is_dir() {
        return None;
    }
    let ini = std::path::Path::new(folder).join("desktop.ini");
    let raw = std::fs::read(&ini).ok()?;
    // desktop.ini 多数是 UTF-16LE（系统自己写的那种），也有 ANSI/UTF-8 的
    let text = if raw.len() >= 2 && (raw[0..2] == [0xff, 0xfe] || raw[0..2] == [0xfe, 0xff]) {
        let mut units: Vec<u16> = Vec::with_capacity(raw.len() / 2);
        for ch in raw.chunks_exact(2) {
            units.push(u16::from_le_bytes([ch[0], ch[1]]));
        }
        String::from_utf16_lossy(&units)
    } else {
        String::from_utf8_lossy(&raw).trim_start_matches('\u{feff}').to_string()
    };
    let mut info: std::collections::HashMap<String, String> = std::collections::HashMap::new();
    let mut section = String::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with(';') || line.starts_with('#') {
            continue;
        }
        if line.starts_with('[') && line.ends_with(']') {
            section = line[1..line.len() - 1].trim().to_lowercase();
            continue;
        }
        if section != ".shellclassinfo" {
            continue;
        }
        if let Some((k, v)) = line.split_once('=') {
            info.insert(k.trim().to_lowercase(), v.trim().to_string());
        }
    }
    let mut file_path = String::new();
    let mut index = 0;
    if let Some(res) = info.get("iconresource") {
        let (f, i) = split_icon_resource(res);
        file_path = f;
        index = i;
    }
    if file_path.is_empty() {
        if let Some(f) = info.get("iconfile") {
            let pair = format!("{},{}", f, info.get("iconindex").map(String::as_str).unwrap_or("0"));
            let (a, b) = split_icon_resource(&pair);
            file_path = a;
            index = b;
        }
    }
    if file_path.is_empty() || !std::path::Path::new(&file_path).is_file() {
        return None;
    }
    icon_from_file(&file_path, index, size.max(64))
}

/// 从 .ico / 带图标的 exe / dll 里按索引取一张（PrivateExtractIconsW，跟原版一致）
fn icon_from_file(file: &str, index: i32, size: i32) -> Option<Vec<u8>> {
    if file.is_empty() || !std::path::Path::new(file).is_file() {
        return None;
    }
    let mut name = [0u16; 260];
    for (i, ch) in file.encode_utf16().take(259).enumerate() {
        name[i] = ch;
    }
    let mut icons = [HICON::default(); 1];
    let got = unsafe {
        PrivateExtractIconsW(
            &name,
            index,
            size,
            size,
            Some(&mut icons[..]),
            None,
            0,
        )
    };
    if got == 0 || icons[0].is_invalid() {
        return None;
    }
    let px = hicon_rgba(icons[0]);
    unsafe {
        let _ = DestroyIcon(icons[0]);
    }
    let (w, h, rgba) = px?;
    rgba_to_png(w, h, &rgba)
}

/// `.lnk` 里写死的图标（文件, 图标号）
fn lnk_icon_location(path: &str) -> Option<(String, i32)> {
    com_ready();
    unsafe {
        let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER).ok()?;
        let file: IPersistFile = link.cast().ok()?;
        file.Load(&HSTRING::from(path), STGM_READ)
            .ok()?;
        let mut buf = [0u16; 1024];
        let mut index = 0i32;
        link.GetIconLocation(&mut buf, &mut index).ok()?;
        let len = buf.iter().position(|c| *c == 0).unwrap_or(buf.len());
        let ico = String::from_utf16_lossy(&buf[..len]);
        if ico.trim().is_empty() {
            return None;
        }
        Some((expand_env(ico.trim()), index))
    }
}

/// `.lnk` 指向的目标路径
fn lnk_target(path: &str) -> Option<String> {
    com_ready();
    unsafe {
        let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER).ok()?;
        let file: IPersistFile = link.cast().ok()?;
        file.Load(&HSTRING::from(path), STGM_READ)
            .ok()?;
        let mut buf = [0u16; 1024];
        link.GetPath(&mut buf, std::ptr::null_mut(), 0).ok()?;
        let len = buf.iter().position(|c| *c == 0).unwrap_or(buf.len());
        if len == 0 {
            return None;
        }
        Some(String::from_utf16_lossy(&buf[..len]))
    }
}

/// 「换个图标」挑的那个文件按像素取出来，返回 `data:image/png;base64,...`
pub fn file_icon_data_url(path: &str, side: i32) -> Option<String> {
    com_ready();
    let (w, h, rgba) = file_image_rgba(path, side)?;
    // file_image_rgba 交出来的是非预乘 RGBA
    let png = encode_png(w, h, &rgba)?;
    let b64 = base64::engine::general_purpose::STANDARD.encode(&png);
    Some(format!("data:image/png;base64,{}", b64))
}

/// 只要尺寸信息（自检用）。
pub fn icon_probe(path: &str) -> Option<(u32, u32, usize)> {
    com_ready();
    let frame = jumbo_frame(path).or_else(|| small_frame(path))?;
    let parsed = unsafe { hbitmap_rgba(frame) };
    unsafe {
        let _ = DeleteObject(frame.into());
    }
    parsed.map(|(w, h, px)| (w, h, px.len()))
}

/* ---------------------------------------------------------------- 自定义图标
   配置里挑的 .ico / .png（任务栏小方块、「换图标」）要按像素直接画：
   - .ico / .exe / .dll / .icl 按图标号抠（ExtractIconExW）
   - .png / .jpg / .bmp 走壳缩略图（IShellItemImageFactory，RESIZETOFIT）
   两条路都交出 (宽, 高, RGBA)，alpha 已还原成非预乘。 */

/// HICON → RGBA（彩色位图取完就删，掩码位图也删，别漏）
pub fn hicon_rgba(icon: HICON) -> Option<(u32, u32, Vec<u8>)> {
    use windows::Win32::UI::WindowsAndMessaging::{GetIconInfo, ICONINFO};
    unsafe {
        if icon.is_invalid() {
            return None;
        }
        let mut ii = ICONINFO::default();
        if GetIconInfo(icon, &mut ii).is_err() {
            return None;
        }
        let hb = ii.hbmColor;
        let out = if hb.is_invalid() {
            None
        } else {
            let px = hbitmap_rgba(hb);
            let _ = DeleteObject(hb.into());
            px
        };
        if !ii.hbmMask.is_invalid() {
            let _ = DeleteObject(ii.hbmMask.into());
        }
        out
    }
}

/// 从 .ico / exe / dll 里按图标号抠一张出来（side 只是兜底壳图用的边长）。
pub fn resource_icon_rgba(file: &str, index: i32, side: i32) -> Option<(u32, u32, Vec<u8>)> {
    com_ready();
    unsafe {
        let wide: Vec<u16> = file.encode_utf16().chain(std::iter::once(0)).collect();
        let mut large = HICON::default();
        let got = ExtractIconExW(PCWSTR(wide.as_ptr()), index, Some(&mut large), None, 1);
        if got > 0 && !large.is_invalid() {
            let px = hicon_rgba(large);
            let _ = DestroyIcon(large);
            if px.is_some() {
                return px;
            }
        }
    }
    // 抠不出来（图标号超范围、文件其实是图片）就退回壳图
    image_frame(file, side.max(16))
}

/// 任意图片文件按指定边长取一张。
pub fn file_image_rgba(path: &str, side: i32) -> Option<(u32, u32, Vec<u8>)> {
    let low = path.to_lowercase();
    let ext = std::path::Path::new(&low)
        .extension()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_default();
    if matches!(ext.as_str(), "ico" | "exe" | "dll" | "icl" | "ocx" | "cpl" | "scr") {
        return resource_icon_rgba(path, 0, side);
    }
    image_frame(path, side.max(16))
}

/// 壳缩略图（RESIZETOFIT，不带 ICONONLY：要的是图片本身而不是「图片文件的图标」）
fn image_frame(path: &str, side: i32) -> Option<(u32, u32, Vec<u8>)> {
    com_ready();
    unsafe {
        let item: IShellItemImageFactory =
            SHCreateItemFromParsingName(&HSTRING::from(path), None).ok()?;
        let size = SIZE {
            cx: side,
            cy: side,
        };
        let bm = item
            .GetImage(size, SIIGBF_RESIZETOFIT | SIIGBF_BIGGERSIZEOK)
            .ok()?;
        let px = hbitmap_rgba(bm);
        let _ = DeleteObject(bm.into());
        px
    }
}

