//! 系统对话框：挑文件 / 挑文件夹（可多选）。
//!
//! IFileOpenDialog 要求 STA，而 Tauri 的命令跑在 MTA 线程上，所以这里单开一条
//! STA 线程跑对话框，结果用 channel 送回来。

use std::path::PathBuf;


use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_INPROC_SERVER,
    COINIT_APARTMENTTHREADED,
};
use windows::Win32::UI::Shell::{
    FileOpenDialog, IFileOpenDialog, IShellItem, SIGDN_FILESYSPATH,
    FOS_ALLOWMULTISELECT, FOS_FILEMUSTEXIST, FOS_FORCEFILESYSTEM, FOS_PATHMUSTEXIST,
    FOS_PICKFOLDERS,
};

fn run_sta<F, T>(work: F) -> Option<T>
where
    F: FnOnce() -> Option<T> + Send + 'static,
    T: Send + 'static,
{
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        unsafe {
            let hr = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
            let out = work();
            if hr.is_ok() {
                CoUninitialize();
            }
            let _ = tx.send(out);
        }
    });
    rx.recv_timeout(std::time::Duration::from_secs(600)).ok().flatten()
}

fn item_path(item: &IShellItem) -> Option<PathBuf> {
    unsafe {
        let pw = item.GetDisplayName(SIGDN_FILESYSPATH).ok()?;
        let s = pw.to_string().ok()?;
        Some(PathBuf::from(s))
    }
}

/// `folders=true` 挑文件夹，否则挑文件；`multi` 允许多选。
pub fn pick(folders: bool, multi: bool, title: &str) -> Vec<PathBuf> {
    let title = title.to_string();
    run_sta(move || unsafe {
        let dialog: IFileOpenDialog =
            CoCreateInstance(&FileOpenDialog, None, CLSCTX_INPROC_SERVER).ok()?;
        let mut opts = dialog.GetOptions().unwrap_or_default();
        opts |= FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST;
        if folders {
            opts |= FOS_PICKFOLDERS;
        } else {
            opts |= FOS_FILEMUSTEXIST;
        }
        if multi {
            opts |= FOS_ALLOWMULTISELECT;
        }
        let _ = dialog.SetOptions(opts);
        let wide: Vec<u16> = title.encode_utf16().chain(std::iter::once(0)).collect();
        let _ = dialog.SetTitle(windows::core::PCWSTR(wide.as_ptr()));
        if dialog.Show(None).is_err() {
            return None;
        }
        let results = dialog.GetResults().ok()?;
        let count = results.GetCount().unwrap_or(0);
        let mut out = Vec::new();
        for i in 0..count {
            if let Ok(item) = results.GetItemAt(i) {
                if let Some(p) = item_path(&item) {
                    out.push(p);
                }
            }
        }
        Some(out)
    })
    .unwrap_or_default()
}
