//! 临时自检：验证拖放解析链能把「此电脑 / 网络 / 控制面板」解成 `::{CLSID}`。
//! 不建窗口、不碰用户配置，只跑一次 COM 解析然后打印。

use windows::core::{Interface, HSTRING};
use windows::Win32::System::Com::{CoInitializeEx, IDataObject, COINIT_APARTMENTTHREADED};
use windows::Win32::UI::Shell::{
    BHID_DataObject, IShellItem, SHCreateItemFromIDList, SHParseDisplayName,
};

fn main() {
    unsafe {
        let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        let targets = [
            "::{20D04FE0-3AEA-1069-A2D8-08002B30309D}",
            "::{F02C1A0D-BE21-4350-88B0-7367FC96EF3C}",
            "::{26EE0668-A00A-44D7-9371-BEB064C98683}",
            "::{7B2E4C31-9F45-4C8A-9E77-3D1A6B2C4E51}",
        ];
        for t in targets {
            let mut pidl = std::ptr::null_mut();
            let mut attrs = 0u32;
            let parsed =
                SHParseDisplayName(&HSTRING::from(t), None, &mut pidl, 0, Some(&mut attrs));
            if parsed.is_err() || pidl.is_null() {
                println!("{t} -> SHParseDisplayName 失败");
                continue;
            }
            let item: Result<IShellItem, _> = SHCreateItemFromIDList(pidl);
            let Ok(item) = item else {
                println!("{t} -> SHCreateItemFromIDList 失败");
                continue;
            };
            let data: Result<IDataObject, _> = item.BindToHandler(None, &BHID_DataObject);
            let Ok(data) = data else {
                println!("{t} -> BindToHandler(DataObject) 失败");
                continue;
            };
            let paths = jeily_rs::dnd::paths_of(&data, false);
            println!("{t} -> {:?}", paths);
        }
    }
}
