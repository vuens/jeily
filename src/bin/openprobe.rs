//! 一次性自检：壳项（`::{CLSID}`）的「打开」是不是走它自己 `shell` 键登记的默认动词。
//!
//! `cargo run --bin openprobe -- "::{7B2E4C31-9F45-4C8A-9E77-3D1A6B2C4E51}"`
//! 期望：Arke 打开回收站页（`arke.exe --api '{"cmd":"state"}'` 里 `kind: recycle_bin`）。

fn main() {
    let path = std::env::args()
        .nth(1)
        .unwrap_or_else(|| "::{7B2E4C31-9F45-4C8A-9E77-3D1A6B2C4E51}".to_string());
    let ok = jeily_rs::shellops::launch(&path, false);
    println!("launch({}) = {}", path, ok);
}
