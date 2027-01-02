//! 一次性自检：确认 set_desk_icon 真能写进注册表、并且对非内置项不动手。
//! 跑完会把桌面「回收站」图标 hide 一下再显示回来（现场闪一下，属正常）。

use jeily_rs::shellops;

fn read(sub: &str, name: &str) -> Option<u32> {
    let path = format!(
        "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\HideDesktopIcons\\{}",
        sub
    );
    let key = winreg::RegKey::predef(winreg::enums::HKEY_CURRENT_USER)
        .open_subkey(&path)
        .ok()?;
    key.get_value::<u32, _>(name).ok()
}

fn dump(tag: &str, c: &str) {
    println!(
        "{tag}: NewStartPanel={:?} ClassicStartMenu={:?}",
        read("NewStartPanel", c),
        read("ClassicStartMenu", c)
    );
}

fn main() {
    let bin = "{645FF040-5081-101B-9F08-00AA002F954E}";
    dump("before", bin);

    println!("hide -> {}", shellops::set_desk_icon(bin, false));
    std::thread::sleep(std::time::Duration::from_millis(700));
    dump("hidden", bin);

    println!("show -> {}", shellops::set_desk_icon(bin, true));
    std::thread::sleep(std::time::Duration::from_millis(700));
    dump("restored", bin);

    // 不在内置 6 项里（Arke 回收站这种自定义外壳项）：原版也是直接返回 False
    println!(
        "custom clsid -> {}",
        shellops::set_desk_icon("::{7B2E4C31-0000-0000-0000-000000000000}", false)
    );
}
