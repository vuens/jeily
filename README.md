# 捷易理（Jeily）

仿「小 Q 书桌」的桌面图标面板：桌面上那块分页图标板、底下那排常驻栏、任务栏上那枚小方块，
`Ctrl+Alt+D` 一按就开合。

- 当前版本 **2.0.0**（Rust + Tauri 正式版）
- **正式版**：Rust（Tauri 2 + 纯静态前端，无 Node 构建），源码就在本仓库根目录，单文件产物 `Jeily.exe`（约 8 MB）
- **旧版**：Python（PyQt6），源码在 [`py/`](py/)，冻结在 1.1.11，不再更新，只作存档与对照；
  成品包见[五、旧版下载](https://github.com/vuens/jeily/releases/download/v1.1.11/jeily-1.1.11-win64.zip)

两个版本互不干扰：各自的程序目录里各有一份加密配置 `deskbook.dat`，可以同时装着用。

![暗色面板](py/shots/01-暗色面板.png)

## 一、它是什么

一块贴在桌面上的图标面板，把常用程序、文件夹、文档收进来，按页分类摆格子：

- **面板**：顶部按页切换（页名可改，右键菜单建页/删页/排序），格子里拖进来的东西双击就打开；
  空白处按住能拖整块面板，格子里拖出虚线框是框选，`Ctrl+单击` 加选。
- **底排常驻栏**：面板下面那一条，放最常用的几个，跟上面的格子互不占位。
- **任务栏小方块**：贴任务栏的一枚方块，点一下开合面板、右键出菜单；
  位置四选一（已固定图标左侧 / 开始按钮右侧 / Start11 开始按钮右侧 / 任务栏右侧），大小可自动跟任务栏高度走。
- **快捷键**：默认 `Ctrl+Alt+D`，每一枚方块各有一枚自己的键。
- **外观（齿轮 ⚙）**：皮肤（暗色 / 亮色 / 跟随系统）、透明度、格子行列、图标大小、列距行距、
  底排图标与间距、隐藏快捷方式小箭头。改哪项只动哪项，不重建整页。
- **桌面窗口**：最多 6 块「桌面上自己的小面板」，各自有名字、行列、透明度、
  藏起标题栏、钉住位置，拖进去的东西能记住来路、删板子时搬回原位。
- **右键集成**：资源管理器里多出「复制到捷易理 ▸ 页名」「移动到捷易理 ▸ 页名」。
- **托盘**：配置…、添加程序…、打开配置文件夹、开机自启、退出；开机自启交给系统服务，
  被管家杀掉也能自己回来。

## 二、下载

正式版直接从 [Releases](../../releases) 拿 `jeily-2.0.0-win64.zip`（单文件 `Jeily.exe` + 说明），
或者照下一节自己编。

`1.1.11` 及更早的都是旧版（PyQt6）实现，最后一个能下载的老版本是
[1.1.11](https://github.com/vuens/jeily/releases/download/v1.1.11/jeily-1.1.11-win64.zip)，
Gitee 镜像在[这里](https://gitee.com/vuens/jeily/releases/download/v1.1.11/%E6%8D%B7%E6%98%93%E7%90%86-1.1.11-win64.zip)。

## 三、从源码构建（正式版）

需要 Rust 工具链，Windows 10/11 自带 WebView2 运行时。

```powershell
cargo build --release
```

产物 `target\release\Jeily.exe`。

- 前端在 `ui/`（`index.html` / `app.js` / `style.css`），**没有 Node 构建链**，用 `tauri.conf.json` 的
  `frontendDist: "ui"` 直接打进 exe，所以改完 `ui/` 要重新 `cargo build`。
- 自检：`cargo run --release --bin jeily-selftest`（配置加密往返、取图标、建快捷方式、排序、存盘等几十项）。

## 四、目录

```
Cargo.toml  Cargo.lock  build.rs  tauri.conf.json
src/            Rust 实现
  main.rs       进程入口：托盘、热键、面板窗口、命令行
  lib.rs        Tauri 命令（配置、面板、图标、对话框……）
  board.rs      桌面窗口（板子）
  panels.rs     多面板副本
  pins.rs       任务栏小方块配置
  taskbar_pin.rs 原生小方块窗口（Win32 分层窗，自己画图标）
  shell_menu.rs 资源管理器右键菜单（注册表）
  shellops.rs   文件操作：建 .lnk、送回收站、取图标
  service.rs    系统服务（开机自启保活）
  config.rs     加密配置（JYL1 格式）读写
  icons.rs      图标提取（.exe/.lnk/.url/desktop.ini）
  dialogs.rs    原生对话框
  selftest.rs   自检
ui/             前端（无构建）
assets/         app.ico / app.png
py/             旧版 PyQt6 实现（冻结存档，见 py/README.md）
```

## 五、旧版（py/）

`py/` 里是 1.1.11 的 PyQt6 实现——正式版就是照它 1:1 复刻的（同样的面板尺寸、格子算法、
配置面板布局、任务栏方块摆位）。**这一份以后不再更新**，留着是为了对照行为、查历史实现。
用法见 [`py/README.md`](py/README.md)。

**老版最终版 1.1.11 下载**（PyQt6 打包，约 40 MB，开箱即用的 exe + `_internal`）：

- GitHub：[jeily-1.1.11-win64.zip](https://github.com/vuens/jeily/releases/download/v1.1.11/jeily-1.1.11-win64.zip)
- Gitee：[捷易理-1.1.11-win64.zip](https://gitee.com/vuens/jeily/releases/download/v1.1.11/%E6%8D%B7%E6%98%93%E7%90%86-1.1.11-win64.zip)

**这一版永久保留**：`v1.1.11` 是 PyQt6 版的唯一存档包，GitHub 与 Gitee 各留一份，以后清理历史版本（`v1.1.1` ~ `v1.1.10`）也不会删它。

解压后直接跑里面的 `Jeily.exe`（老版），和正式版互不干扰：配置各存各的 `deskbook.dat`，
任务栏小方块的窗口类、右键菜单的注册表键名也各用一套。两个版本别同时用同一个面板位置。

## 六、许可

MIT，见 [LICENSE](LICENSE)。
