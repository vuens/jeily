fn main() {
    // 前端是纯静态的 ui/ 目录：改了 html/css/js 之后必须让 build script 重跑，
    // 否则 cargo 认为 crate 没变、嵌进去的还是旧前端（表现是"改了没反应"或整页白）。
    println!("cargo:rerun-if-changed=ui");
    println!("cargo:rerun-if-changed=ui/index.html");
    println!("cargo:rerun-if-changed=ui/style.css");
    println!("cargo:rerun-if-changed=ui/app.js");
    println!("cargo:rerun-if-changed=tauri.conf.json");
    println!("cargo:rerun-if-changed=capabilities");
    tauri_build::build()
}
