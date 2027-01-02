//! 拖放（Windows）：照 PyQt 版 `desk_dnd`。
//!
//! wry 自带的 drop 目标只认 `CF_HDROP`。从资源管理器拖桌面上的**虚拟项**（此电脑 / 网络 /
//! 控制面板 / 回收站 / Arke 回收站）时那个格式是空的，于是整条链判定"不能放"——光标显示
//! 禁止、`drop` 也不触发，面板什么都收不到。原版是先解 `Shell IDList Array` 拿 `::{CLSID}`。
//!
//! 这里不手拆 CIDA（字节结构容易解错），改用 `SHCreateShellItemArrayFromDataObject` +
//! `SIGDN_DESKTOPABSOLUTEPARSING`：它给的正是 `::{20D04FE0-…}` 这种串，普通文件则给完整路径。
//! `CF_HDROP` 留作兜底（shell 项数组建不出来时）。
//!
//! 注册方式和 wry 一样：对窗口的每个子孙 `RevokeDragDrop` 再 `RegisterDragDrop` 自己的目标
//! （wry 的已被换掉，所以它那条 `onDragDropEvent` 不再触发），拿到路径后 `emit` 给前端。

use std::cell::UnsafeCell;
use std::ffi::OsString;
use std::os::windows::ffi::OsStringExt;
use std::ptr;
use std::rc::{Rc, Weak};
use std::sync::Once;

use serde_json::json;
use tauri::{AppHandle, Emitter};
use windows::core::{implement, BOOL};
use windows::Win32::Foundation::{DRAGDROP_E_INVALIDHWND, HWND, LPARAM, POINT, POINTL};
use windows::Win32::Graphics::Gdi::ScreenToClient;
use windows::Win32::System::Com::{
    CoTaskMemFree, DVASPECT_CONTENT, FORMATETC, IDataObject, TYMED_HGLOBAL,
};
use windows::Win32::System::Ole::{
    IDropTarget, IDropTarget_Impl, OleInitialize, RegisterDragDrop, RevokeDragDrop, CF_HDROP,
    DROPEFFECT, DROPEFFECT_COPY, DROPEFFECT_NONE,
};
use windows::Win32::System::SystemServices::MODIFIERKEYS_FLAGS;
use windows::Win32::UI::Shell::{
    DragFinish, DragQueryFileW, IShellItemArray, SHCreateShellItemArrayFromDataObject, HDROP,
    SIGDN, SIGDN_DESKTOPABSOLUTEPARSING, SIGDN_FILESYSPATH,
};
use windows::Win32::UI::WindowsAndMessaging::{EnumChildWindows, IsChild};

type Hook = Rc<dyn Fn(Vec<String>)>;

static OLE_INIT: Once = Once::new();

/// 取一条显示名，顺手把 COM 分配的串放掉。
unsafe fn display_name(item: &windows::Win32::UI::Shell::IShellItem, sig: SIGDN) -> String {
    match unsafe { item.GetDisplayName(sig) } {
        Ok(p) => {
            let text = String::from_utf16_lossy(p.as_wide());
            unsafe { CoTaskMemFree(Some(p.0 as _)) };
            text.trim().to_string()
        }
        Err(_) => String::new(),
    }
}

/// 拿拖进来的东西（虚拟项 + 文件），顺序照原版：外壳项清单优先，`CF_HDROP` 兜底。
/// `finish` 为真时顺手 `DragFinish` 放掉 `CF_HDROP`（只有 Drop 才需要）。
pub unsafe fn paths_of(data: &IDataObject, finish: bool) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();

    // 1) 外壳项数组：虚拟项（此电脑/网络/控制面板）只有这条路能拿到
    if let Ok(items) = unsafe { SHCreateShellItemArrayFromDataObject::<_, IShellItemArray>(data) } {
        let count = unsafe { items.GetCount() }.unwrap_or(0);
        for i in 0..count {
            let Ok(item) = (unsafe { items.GetItemAt(i) }) else {
                continue;
            };
            let mut name = unsafe { display_name(&item, SIGDN_DESKTOPABSOLUTEPARSING) };
            if name.is_empty() {
                // 老系统上桌面绝对解析可能给不出来，退回文件系统路径
                name = unsafe { display_name(&item, SIGDN_FILESYSPATH) };
            }
            if !name.is_empty() && !out.iter().any(|x| x.eq_ignore_ascii_case(&name)) {
                out.push(name);
            }
        }
    }
    if !out.is_empty() {
        return out;
    }

    // 2) CF_HDROP：普通文件的老路子
    let fmt = FORMATETC {
        cfFormat: CF_HDROP.0,
        ptd: ptr::null_mut(),
        dwAspect: DVASPECT_CONTENT.0,
        lindex: -1,
        tymed: TYMED_HGLOBAL.0 as u32,
    };
    let Ok(medium) = (unsafe { data.GetData(&fmt) }) else {
        return out;
    };
    let hdrop = HDROP(unsafe { medium.u.hGlobal }.0 as _);
    let count = unsafe { DragQueryFileW(hdrop, u32::MAX, None) };
    for i in 0..count {
        let len = unsafe { DragQueryFileW(hdrop, i, None) } as usize;
        let mut buf = vec![0u16; len + 1];
        unsafe { DragQueryFileW(hdrop, i, Some(&mut buf)) };
        let p = OsString::from_wide(&buf[0..len])
            .to_string_lossy()
            .to_string();
        if !p.is_empty() && !out.iter().any(|x| x.eq_ignore_ascii_case(&p)) {
            out.push(p);
        }
    }
    if finish {
        unsafe { DragFinish(hdrop) };
    }
    out
}

#[implement(IDropTarget)]
struct Target {
    hwnd: HWND,
    hook: Weak<dyn Fn(Vec<String>)>,
    ok: UnsafeCell<bool>,
    effect: UnsafeCell<DROPEFFECT>,
}

impl Target {
    fn fire(&self, paths: Vec<String>) {
        if let Some(h) = self.hook.upgrade() {
            h(paths);
        }
    }
}

#[allow(non_snake_case)]
impl IDropTarget_Impl for Target_Impl {
    fn DragEnter(
        &self,
        pDataObj: windows::core::Ref<'_, IDataObject>,
        _grfKeyState: MODIFIERKEYS_FLAGS,
        _pt: &POINTL,
        pdwEffect: *mut DROPEFFECT,
    ) -> windows::core::Result<()> {
        let mut paths = Vec::new();
        if let Some(d) = pDataObj.as_ref() {
            paths = unsafe { paths_of(d, false) };
        }
        let valid = !paths.is_empty();
        unsafe {
            *self.ok.get() = valid;
            *self.effect.get() = if valid {
                DROPEFFECT_COPY
            } else {
                DROPEFFECT_NONE
            };
            *pdwEffect = *self.effect.get();
        }
        Ok(())
    }

    fn DragOver(
        &self,
        _grfKeyState: MODIFIERKEYS_FLAGS,
        pt: &POINTL,
        pdwEffect: *mut DROPEFFECT,
    ) -> windows::core::Result<()> {
        let mut p = POINT { x: pt.x, y: pt.y };
        let _ = unsafe { ScreenToClient(self.hwnd, &mut p) };
        unsafe { *pdwEffect = *self.effect.get() };
        Ok(())
    }

    fn DragLeave(&self) -> windows::core::Result<()> {
        unsafe { *self.ok.get() = false };
        Ok(())
    }

    fn Drop(
        &self,
        pDataObj: windows::core::Ref<'_, IDataObject>,
        _grfKeyState: MODIFIERKEYS_FLAGS,
        pt: &POINTL,
        _pdwEffect: *mut DROPEFFECT,
    ) -> windows::core::Result<()> {
        let mut p = POINT { x: pt.x, y: pt.y };
        let _ = unsafe { ScreenToClient(self.hwnd, &mut p) };
        let mut paths = Vec::new();
        if let Some(d) = pDataObj.as_ref() {
            paths = unsafe { paths_of(d, true) };
        }
        if !paths.is_empty() {
            self.fire(paths);
        }
        Ok(())
    }
}

/// 注册拖放目标。返回的句柄要一直留着（丢了 `IDropTarget` 会被提前释放）。
pub struct Installed {
    hwnd: HWND,
    targets: Vec<(HWND, IDropTarget)>,
    _hook: Hook,
}

impl Drop for Installed {
    fn drop(&mut self) {
        for (hwnd, _) in self.targets.drain(..) {
            if !unsafe { IsChild(self.hwnd, hwnd) }.as_bool() {
                continue;
            }
            let _ = unsafe { RevokeDragDrop(hwnd) };
        }
    }
}

fn inject(inst: &mut Installed, hwnd: HWND) -> bool {
    let target: IDropTarget = Target {
        hwnd,
        hook: Rc::downgrade(&inst._hook),
        ok: false.into(),
        effect: DROPEFFECT_NONE.into(),
    }
    .into();
    if unsafe { RevokeDragDrop(hwnd) } != Err(DRAGDROP_E_INVALIDHWND.into())
        && unsafe { RegisterDragDrop(hwnd, &target) }.is_ok()
    {
        inst.targets.push((hwnd, target));
    }
    true
}

/// 给这个窗口（含它的所有子孙，WebView2 的宿主就在子孙里）装上拖放目标。
pub fn install(app: AppHandle, window: &tauri::WebviewWindow) -> Option<Installed> {
    let hwnd = HWND(window.hwnd().ok()?.0 as isize as _);
    OLE_INIT.call_once(|| unsafe {
        let _ = OleInitialize(None);
    });
    let label = window.label().to_string();
    let label_echo = label.clone();
    let hook: Hook = Rc::new(move |paths: Vec<String>| {
        // 排查用：把这次 drop 到的路径记一行（用户拖了没反应时看这里）
        {
            let log = std::env::temp_dir().join("jeily_dnd.log");
            let line = format!("drop label={} n={} {:?}\n", label, paths.len(), paths);
            use std::io::Write;
            if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(log) {
                let _ = f.write_all(line.as_bytes());
            }
        }
        let _ = app.emit_to(label.as_str(), "native-drop", json!({ "paths": paths }));
    });
    let mut inst = Installed {
        hwnd,
        targets: Vec::new(),
        _hook: hook,
    };

    // 照 wry：窗口的每个子孙都挂一遍
    {
        let mut cb = |h: HWND| inject(&mut inst, h);
        let mut trait_obj: &mut dyn FnMut(HWND) -> bool = &mut cb;
        let p: *mut std::os::raw::c_void = unsafe { std::mem::transmute(&mut trait_obj) };
        let lparam = LPARAM(p as isize);
        unsafe extern "system" fn enumerate_callback(hwnd: HWND, lparam: LPARAM) -> BOOL {
            unsafe {
                let closure =
                    &mut *(lparam.0 as *mut std::os::raw::c_void as *mut &mut dyn FnMut(HWND) -> bool);
                BOOL::from(closure(hwnd))
            }
        }
        let _ = unsafe { EnumChildWindows(Some(hwnd), Some(enumerate_callback), lparam) };
    }
    // 排查用：注册了几个子孙窗口（0 = 没挂上，拖放会退化成抳不到东西）
    {
        let log = std::env::temp_dir().join("jeily_dnd.log");
        let line = format!(
            "{} install label={} hwnd={:?} targets={}\n",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0),
            label_echo,
            hwnd,
            inst.targets.len()
        );
        use std::io::Write;
        if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(log) {
            let _ = f.write_all(line.as_bytes());
        }
    }
    Some(inst)
}
