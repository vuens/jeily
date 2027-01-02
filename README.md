# 捷易理（Jeily）

捷易理（Jeily）的 **Rust + Tauri 2 重写版**。界面用原生 HTML/CSS（不引 Node 构建），
逻辑全在 Rust 里；目标是跟 PyQt6 版功能对齐后再替换旧版，**对齐之前不发布**。

当前里程碑 **M3 已完成大半**（主面板 / 桌面窗口 / 配置面板 / 外观浮层 / 副本面板 / 任务栏小方块 / 资源管理器右键菜单 / 独立帮助窗）：`Jeily.exe` 单文件 7.7 MB（旧版 40 MB / 490 文件）。

## 一、M1/M2 已做

| 能力 | 说明 |
|---|---|
| 配置格式 | 与 Python 版 `desk_config.py` 完全一致：`"JYL1"` + zlib(json) XOR SHA256-CTR；读写 `deskbook.dat`/`.bak`，老配置直接能用（原子写 + 备份） |
| 主面板 | 与 PyQt 版**同一套数值**（见下表），窗口尺寸照 `_calc_window_size()` 算 |
| 皮肤 | 暗色/亮色取色照 `DESK_SKINS`；透明度只淡面板底与边框，文字图标始终不透明 |
| 图标 | `IShellItemImageFactory` 取 256 大图标（文件夹 / 快捷方式 / exe / 网址都能认），转 PNG data URL |
| 启动 | `ShellExecuteW`；右键可「以管理员身份运行」「打开文件位置」 |
| 拖入 | Tauri 网页面拖放 → 复制/移动两种语义（程序/文件夹建 `.lnk`；`.lnk`/`.url` 复制或搬入；普通文档记原路径） |
| 右键 | 空格子、格子、页签各有菜单；重命名、移到上/下一页、移出面板（自己的 `.lnk` 进回收站） |
| 托盘 / 热键 | 托盘图标（左键显示/收起、右键退出）、`RegisterHotKey` 全局 `Ctrl+Alt+D` |
| 提示卡片 | 页内自绘，跟皮肤同步 |
| 桌面窗口（板子）| 每块板一个独立无边框窗：`board\<面板名>\` 分夹子、复制=夹子里放指向原件的 `.lnk`、移动=真件搬入 + `moved.json`、删条目先搬回原位否则进回收站、`_fit_capacity` 自动扩格、拖框位置 400ms 节流落盘 |
| 配置面板 | **照 `prefs.py` 重排**：标题行（标题 + 版本 + `?`）+ 上方 tab（任务栏按钮 / 每块桌面窗口 / ＋添加桌面窗口）+ 内容 + 底部「取消」「确定」；任务栏页左 rail 206px + 6 行设置，板子页 10 行设置，字段名与说明文字全照原程序 |
| 外观浮层 | **照 `deskbook._settings_menu_widget`**：齿轮开一个独立小窗（皮肤 / 透明度 / 格子 / 图标 / 小箭头 / 列距 / 行距 / 底排图标 / 底排间距），右上角「程序配置」再进配置面板——就是原版的二级结构 |
| 副本面板 | 一块面板 = 一枚任务栏方块 + 一份 `panels\panelN.dat` + 一个 `shortcuts\副本N`；外观键（13 个）第一次打开时借主面板，增删副本时面板文件与夹子整块前移、删掉的进回收站 |
| 任务栏小方块 | **照 `taskbar_pin.py` 移植**：自建分层窗口逐像素画那枚图标（`icon_layout.py` 同一套比例，按物理像素直接画、不缩放位图），250ms 探一次 `Shell_TrayWnd` 重摆；四个位置（图标排左边 / 开始按钮右侧 / Start11 右侧 / 任务栏右端）、逐列截屏认「那排已固定图标」、避让别的程序的按钮、多枚自动让位；全屏游戏 / 放映时藏起来；左键开合（点第 N 枚切到第 N 块面板）、右键弹原生菜单（与托盘同一个） |
| 资源管理器右键菜单 | `HKCU\Software\Classes` 静态级联：`*` / `Directory` / `lnkfile` / `InternetShortcut` 各挂「复制到 / 移动到 捷易理 ▸ 页名」，单面板两级、多面板三级（面板名一层）；键名 `JeilyRS*`，不覆盖 PyQt 版那套 |
| 命令行导入 | `--jyl-add <copy|move> <页号> <路径…>` / `--jyl-panel-add <copy|move> <面板号> <页号> <路径…>`，没在跑就直接改配置退出；单实例（找窗口标题） |
| 帮助窗 | `?` / F1 开一个独立无边框窗（640 × 屏高），正文按 `helpdoc.py` 八节全量移植；点别处 / Esc 关掉 |
| 托盘与收起 | 托盘菜单（版本行 / 配置… / 添加程序… / 打开配置文件夹 / 开机自启 / 退出）、`Ctrl+Alt+D`、点面板外面自动收起（配置面板/卡片开着时按住） |
| 面板交互 | **照原版那套手势**：单击就打开、按住拖就是排序（半透明拖影 + 虚线投放框，网格↔底排互通、跨页投放）、`Ctrl+单击` 加选/减选、空白处拖出蓝框框选、`Delete`/`Backspace` 把选中的一起移出、`Ctrl+A` 全选本页；空白右键带「自动排序 ▸ / 查看方式 ▸」两级菜单（大/中/小图标、自动排列图标、将图标与网格对齐） |
| 页签 | 按住页签左右拖换顺序（整页图标连页名一起走，落点画竖线）；双击页签就地出输入框改名，回车提交、Esc 取消 |
### 版面数值（照 `deskbook.py` 抄，动手改前先对一遍）

| 项 | 值 |
|---|---|
| 窗口留白 / 卡片圆角 / 边框 | 12px / 18px / 1px，边框 alpha =(26+12)×透明度 |
| 卡片底色 | 竖渐变三档 `stops`，alpha=透明度；上沿 30% 处一道 26×透明度 的白色高光 |
| 阴影 | blur 34、下移 6，暗色 rgba(0,0,0,0.61) / 亮色 rgba(15,23,42,0.31) |
| 卡片内衬 / 块间距 | 左 14 右 14 上 8 下 12 / 8 |
| 顶栏 | 高 26；页签高 26、圆角 8、间距 4、字号 12；选中底 rgba(127,127,127,0.30) 且加粗 |
| ⚙ / ✕ | 24×24（字 14）/ 22×22（字 12，悬停 `#E5484D` 白字） |
| 格子 | 宽 `max(图标+44,68)`、高 `图标+46`；间距默认 6×6 |
| 格子内 | 悬停/选中底内缩 3px、圆角 12；图标压在顶 12px；名字距图标 4px，宽 `格宽-6` |
| 名字字号 | 格宽 ≥88 用 11px，否则 10px；按宽度逐字折行，最多 3 行，装不下压到 9/8px，**永不写省略号** |
| 页码点 | 高 14、间距 16；当前页 14×6 胶囊，其余 6px 圆点 |
| 底排 | 格子 = 图标+6；底 = 格子群每边 +5，圆角 10，整块高 47 |
| 提示字 | 11px，带 1px 反色描边（暗色描黑、亮色描白） |
| 窗口尺寸 | 宽 `24+2+28+内容宽`；高 `24+2+20+26+8×(块数-1)+页高+点14+底排47` |

自检：`jeily-selftest.exe`，52 条断言（真机配置解密往返、图标、`.lnk`、`.url` 按 IconFile/IconIndex、
文件夹按 `desktop.ini` 的 IconResource、回收站、条目编排、拖动排序 / 拖进底排 / 整页搬位置 / 排序 / 两个开关、
页名规则（最多 10 字、写成默认名等于没改）、窗口位置 `win_pos` 落盘往返、行列上限跟着屏幕算、
pin 清单归一化与镜像、副本面板借用与前移、壳项动词清单、板子夹子清理，全部只读真机配置 + 临时目录写测试）。
当前 **52/52 通过**。

## 二、原版对齐进度

已补齐（原 M4 / M5 里列的三项都做完了）：

- **开机自启改成 `JeilyService` 系统服务**（`src/service.rs`）：`sc.exe` 装/卸，SCM 分发循环每 5 秒
  `WTSQueryUserToken` + `CreateProcessAsUserW` 在活动会话里拉起 GUI；`WTSActive` 才起、`CreateEnvironmentBlock`
  防 SYSTEM 的 TEMP 让程序起不来；退出写 `.service_pause`（带开机时刻，120 秒容差），再手动打开就清掉。
  托盘那项文案跟原版一样是「开机自启（系统服务）」，点了走 `ShellExecuteW("runas")` 提权，6 秒后按 `sc query` 校准勾选。
- **任务栏方块的自定义图标**：`file_image_rgba`（ico/exe/dll/icl/ocx/cpl/scr 抠资源，其余走
  `IShellItemImageFactory`）/ `render_custom`；有自定义图标就不画渐变底，按物理像素等比缩放居中，影子照留。
  配置页那一格也终于有预览图了（`pin_icon_preview` → `render_logo` / `render_custom` 出 PNG data url）。
- **条目右键按原版 `_cell_menu_widget` 重排**：打开 →（原生 shell 动词）→ 以管理员身份运行 → 打开所在位置 →
  改个名字 → 换个图标… → 用回默认图标 → 固定到下方 / 从下方移出 → 移到「上一页 / 下一页」→ 从面板移出
  （多选时「把选中的 N 项一起移出」）→ 刷新列表。壳项动词走 `winreg` 读 `Software\Classes\<ProgID>\shell`。
- **启动行为跟原版一致**：普通启动只留托盘（不弹面板），`--show` 或再双击一次 exe 才把面板叫出来
  （命名事件 `Local\Jeily_Show` 递信号）；「点面板外面就收起」改成原版那套 **60ms 轮询鼠标**，
  不再用窗口失焦判（无边框置顶窗口的焦点爱抖，靠它会「点托盘面板一闪就没」）。
- **配置面板与原版逐项对齐**：任务栏页两行滑块补上 − / + 小方按钮（原版 `add_step_pair`）、桌面窗口页滑块固定
  300 宽且数值带单位（`44 px` / `2 格` / `7 行` / `0 px` / `0%`）、数值列 72 宽右对齐、暗色皮肤下原生勾选框
  跟着走 `color-scheme`（不再被系统画成一块白）、左 rail 206 宽 + 底部「主按钮 1 枚 + 副本 N/5」、
  「任务栏图标」那格常显内置标预览 + 右侧状态字（内置默认 / 文件名，超 20 字截断，`用默认` 无自定义时禁用）、
  右键菜单行文案照原版（`创建右键菜单` ↔ `移除右键菜单` + 「没装：现在右键菜单里没有捷易理」）、
  左右微调那只滑块按原版 `TicksBelow` + `interval 200` 在滑槽下面画出 -200 / 0 / +200 三道小刻度。
- **桌面窗口（板子）的交互照 `desktwin.py` 重做**：单击即开（抬手没拖动、没按 Ctrl；双击第二下由 400ms
  守卫挡住）、Ctrl+单击只切换选中（加选不再清掉别人）、条目右键「打开 / 壳项动词 / 打开所在位置 /
  改个名字… / 从窗口移出 / 取消选择」、多选换成「打开所选 N 个 / 从窗口移出所选 N 个 / 取消选择」、
  空白右键补全「全选（N 个）/ 取消选择 / 这个窗口的设置… / 清理 board 里没用的东西 / 藏起标题栏 /
  固定位置（钉住）/ 删除这个桌面窗口」。其中「清理 board」是新写的 `board::sweep` + `board_sweep` 命令：
  板子夹子里没被任何一块板的 items 引用、也不是 moved.json 里记着的搬家副本，一律进回收站（目录不动）。

- **配置面板改成独立窗口 `cfg`**（照 `main.py::_open_prefs` + `_center_dialog`）：以前塞在主面板窗口里、还顺手把面板
  `center()`，用户看到的是「面板飞走 + 一圈 55% 黑罩」。现在另开 924×700 透明无边框窗（`skip_taskbar`、
  置顶、不可缩放），按光标那一屏的可用区摆正中，前端量出内容高度再 `cfg_fit` 收窗（换 tab 只夹回、左上角不动），
  `Esc` / 标题行 ✕ / 取消 都能关，关掉不惊动面板。标题行挂了 `data-tauri-drag-region="deep"` 所以能拖。
- **启动不再闪黑命令行窗**：`reg` / `sc.exe` 全部走 `no_window()` / `run_quiet()`（`CREATE_NO_WINDOW`）。
- **托盘右键立刻弹**：启动后 700ms 预建 `traymenu` 与 `cfg`（都只 `visible(false)`，不抢焦点），实测右键到菜单
  出现从 1–2 秒降到几十毫秒；预热窗不许自己 `show`（见坑 28）。
- **「在任务栏上显示」修好**：`specs_from_cfg` 之前读一个根本不存在的 `enabled` 字段，所有小方块都被判成没开；
  改成原版语义「place 非空 = 显示」，现在选完立刻在任务栏上预览。
- **配置页文案/口径逐字对齐 `prefs.py`**：位置说明跟着选项拼（`PLACE_HINTS` 五句 + 「选完立刻在任务栏上预览，
  点「确定」才保存。」）、rail 说明原句、图标大小上限按真实任务栏算（`max = clamp(round(auto*1.3),24,72) max 28`，
  本机 47 px）、数值列 `自动 / N px`、`居中 / +N px / -N px`。
- **页签改名照原版收尾**：输入框 `maxlength = 10`；提交时后端先把名字掐到 10 个字，空名或写成这个位置的
  默认名（第 1 页是软件名、后面是「第 N 页」）就等于没改、退回默认名；提交完把焦点交回面板本身
  （原版 `_end_title_edit` 里那句 `self.setFocus()`），不留在一个已经不存在的输入框上。页签提示照原版
  `"<页名>\n单击切页，双击改名，右键可新建标签页"`。

- **拖左上角 / 右上角改行列**（照 `_corner_zone` / `_resize_*`）：热区 22 厚、18 高、从角上往内 160 长
  （`arm = min(160, max(80, 高/3))`），光标是斜向双箭头（左上 `nesw`、右上 `nwse`）；横着往「外侧」多列、
  往「内侧」少列，竖着往上多行、往下少行；拖的时候只浮出一圈虚线格子框，松手才真改——底边钉住往上长，
  抓左上角则右边缘不动。那个框是独立小窗 `gridpreview`（透明、鼠标穿过去、不占任务栏），里面按真实格子
  画分流线（alpha 38）、外框 2px 虚线、顶上一枚深色胶囊写「N 列 × M 行」（边框取皮肤的 `sel_border`）。
  行列上限跟着屏幕算（`_max_grid` 那套预算：留白 + 内衬 + 页签高 + 底排 + 8×3 间距），电芯上限兜底 60 × 40。
- **窗口位置记忆**（照 `_restore_position` / `_flush_pos`）：位置存在配置的 `win_pos` 里（两个整数）；
  启动按上次的摆回去，越界就夹回当前屏幕可用区（四边留 4px）；没记过就贴屏幕底部居中、离任务栏 40px。
  拖完手停 500ms 才落盘（原版 `_save_pos_debounced`），从角落改完行列也顺手记一次。
  外圈那 12px 留白也能拖着走（`#root` 整块是拖动区，按在角落那两条边上仍然是改行列）。
- **滚轮 / 键盘照原版 `wheelEvent` + `keyPressEvent`**：滚轮上下翻页、← ↑ ↓ → 翻页（到头绕回另一头）、
  回车打开选中的一条、`Delete`/`Backspace` 一起移出、`Ctrl+A` 全选本页、`Esc` 收起；在输入框里打字时
  这些都不抢键。
- **弹面板的位置照 `_place_above_pin`**：任务栏那枚小方块露着时，面板弹在它正上方（中心对齐、
  底边离任务栏 8px，再夹回可用区）；小方块没开就还是按 `win_pos` 记的位置。
- **「点面板外面收起」改成原版那套判定**（`_outside_tick`）：外面**按下 + 松开、中途没挪过系统拖动阈值**
  才收；光是按住不放（在桌面/资源管理器上拖图标、拖窗口）不算，拖完松开也不收——这样才拖得进来。
  「里面」除了面板自己，还算上所有属于自己的窗口（板子、外观浮层、帮助窗、任务栏方块），
  点它们当然不收。
- **托盘右键菜单改成自绘，皮肤终于跟得上了**（`_build_tray` + `deskbook.menu_qss`）：原版那份 `QMenu` 靠
  `setStyleSheet(menu_qss(skin))` 上色，系统原生菜单做不到，所以整份菜单搬进自绘小窗 `traymenu`
  （透明、无边框、无影子、不占任务栏、置顶、不可缩放），托盘不再挂原生 `Menu`——左键单击仍然开合面板，
  **右键自己接过来**弹这份自绘的；任务栏小方块右键走 `taskbar_pin::set_menu_opener` 交给同一个入口
  （原版 `_popup_tray_menu` 也是复用同一份菜单）。
  菜单内容与顺序照原版：`捷易理 v1.1.11（2026-12-30）`（灰掉不可点）/ 分隔 / 配置… 添加程序… / 分隔 /
  打开配置文件夹 + ☑ 开机自启（系统服务）（勾选状态每次弹出时现取 `service::installed()`）/ 分隔 / 退出。
  尺寸也照那份 QSS：外框 `padding 6px`、`border 1px`、`radius 10`、字号 12px；每项 `padding 7px 22px`、
  圆角 7px（行高 30px），分隔线 1px + 上下 4px 外边距、左右 8px；悬停底色＝皮肤 `menu_accent`、字变白。
  配色取皮肤：暗 `#232730 / #E6E9EF / #3A4049 / #3B82F6`，亮 `#FFFFFF / #1D2733 / #D8DFE9 / #2F6FEB`。
  以鼠标点为左上角，超出可用区就往回收（多屏按点所在那块算）；点外面 / Esc / 点完任一项都收起。

还差的（按顺序）：

- 与 Python 版逐条走查验收——**托盘右键菜单皮肤也已补上（自绘），交互项全部对齐**：
  拖角改行列、窗口位置记忆、滚轮/键盘、页面流转、右键菜单、页签、板子、任务栏方块、服务、帮助窗。
  唯一没法用代码抹平的只剩「系统原生的输入框/滚动条这类控件外壳」，原版是 Qt 画的、这里是 WebView2。
- 真机已验的交互自测（`JEILY_RS_UI_TEST=1`，离屏合成事件，不打断用电脑）：A1–A2 Ctrl 点选、B1–B2 框选、
  C1–C3 拖动排序、D1–D3 页签拖序、E1–E2 页签改名、F1–F2 二级菜单、G1 全选、H1–H3 条目菜单、
  I1–I4 拖角改行列（预览 7×1 → 落盘 7×1 → 拖回 6×2）、J1 滚轮翻页 + 方向键回退，板子 B1–B7 同批全过。
- ~~装服务的真机验证~~ 已验（2026-12-31，管理员 + UAC 各一次）：`--service-install` 会把现成的
  `JeilyService` 的 `binPath` 改到这一份 exe 并重启；服务 `RUNNING` 后确实用
  `WTSQueryUserToken` + `CreateProcessAsUserW` 把面板拉进了 **session 1**（`service.log`：`拉起 sid=1 ok=true env=user`），
  `--service-uninstall` 删干净；验完已把服务恢复成 PyQt 版那条 `binPath`（`D:\Green_Softs\Jeily\Jeily.exe --service-run`）。
  注意两版共用同一个服务名，谁后装谁占（这是原版的设计，不是欠账）。
- 任务栏方块三个位置已在真机对上（`JEILY_RS_PIN_PLACE`）：`right` → 托盘图标左边（3264，托盘从 3324 起）、
  `start_right` / `start11_right` → 开始按钮右边（278）；三种都落在任务栏带内（y 2097，任务栏 2088..2160）。
  本机任务栏是 `TaskbarAl=0`（靠左），所以 `start11_right` 跟 `start_right` 同一个位置——这是原版
  `start11_box` 认不到时的回退，居中任务栏才有区别。

## 三、跑起来

```
Jeily.exe            主程序（首次只留托盘，Ctrl+Alt+D / 点托盘 / 再双击一次 exe 开面板）
Jeily.exe --show     起来直接把面板摊开（原版也是这个参数）
Jeily.exe --version  只打一行版本
Jeily.exe --self-test  不用，自检在同目录 jeily-selftest.exe
```

- 数据目录：默认 **exe 所在目录**（写不进去退回 `%APPDATA%\Jeily`）；环境变量 `JEILY_DATA`
  可临时指到别处（自检、对比用）。
- `D:\Green_Softs\Jeily\` 是一份**快照**：里面有从 PyQt6 版复制过来的 `deskbook.dat` 和
  `shortcuts\`，改布局只写这份副本，**不动 `D:\Green_Softs\Jeily` 的真实数据**。
- 调试开关（都不影响正常使用）：`JEILY_RS_UI_TEST=1` 跑交互自测、`JEILY_RS_BOARDS=1` 摊开板子、
  `JEILY_RS_GRIDPREVIEW=1` 亮一次行列预览、`JEILY_RS_PIN*` 摆任务栏方块、`JEILY_RS_DEBUG=1` 写
  `%TEMP%\jeily_rs_show.log`；菜单这条线用 `JEILY_RS_TRAYMENU=1`（起来 2.5 秒弹一次；`=2` 收起再弹第二次）、
  `JEILY_RS_TRAYMENU_QUIT=1`（自己点一下「退出」验动作链路）、`JEILY_RS_KEEP=1`（别自动收起）。

## 四、源码结构

```
src/config.rs   配置层：JYL1 加解密、数据目录、面板文件、默认值（与 Python DEFAULTS 对齐）
src/lib.rs      Book：条目/页号/页名/布局/增删改，面板尺寸计算
src/board.rs    桌面窗口（板子）：规范化、夹子名、尺寸、视图、增删、moved.json、增删板子
src/icons.rs    IShellItemImageFactory → HBITMAP → RGBA → PNG
src/shellops.rs ShellExecuteW / IShellLink / SHFileOperation(回收站) / explorer /select
src/dialogs.rs  IFileOpenDialog（STA 线程里跑，挑文件/文件夹）
src/service.rs  JeilyService：sc.exe 装/卸、SCM 分发循环、会话内拉起 GUI、暂停标记、提权
src/selftest.rs 回归自检
src/main.rs     Tauri：托盘（含自绘右键菜单）、热键、命令、多窗口（panel / board-N / gear / help / gridpreview / traymenu）、单实例叫面板
ui/             index.html + style.css + app.js（原生，无打包步骤）
```

## 五、坑（写在前面，省得下次再踩）

1. Tauri 窗口 `resizable: false` 时 `set_size` 会被忽略 → 要能按列行改尺寸就必须 `resizable: true`。
2. `frontendDist` 的路径是**相对 tauri.conf.json**（`"ui"`，不是 `"../ui"`）。
3. 前端 `event.listen` / 窗口 API 需要 `capabilities/default.json` 授权，否则启动就报
   `event.listen not allowed`。
4. `window.innerWidth` 跟 `set_size` 传的都是**逻辑像素**；别自己乘 `devicePixelRatio`，
   否则面板会缩成一半（旧版踩过）。
5. `windows` crate 的 `SHGetFileInfoW` 要同时开 `Win32_Storage_FileSystem`；图标主路走
   `IShellItemImageFactory` 就够，别指望它给 256。
6. Tauri 的 `WebviewUrl::App("index.html?x=1")` 在新建窗口里 **query 会被吃掉**（地址退化成
   `http://tauri.localhost/`）→ 多窗口身份一律用 `getCurrentWindow().label` 判断（`board-N` / `gear`）。
7. 在命令线程里直接 `WebviewWindowBuilder::build()` 会 **卡死**（IPC 不返回、窗口不出现）→
   建窗丢到 `std::thread::spawn` 里做（板子、外观浮层都这样）。
8. 弹出式小窗（外观浮层）创建时窗口还没拿到焦点，会立刻收到一次 `Focused(false)`，若直接
   `hide()` 就等于刚开就被自己关掉 → 记下创建时刻，400ms 内的失焦不算。
9. 前端改了 `index.html` / `css` / `js` 之后，WebView2 可能还吃旧缓存（表现为"改了没反应"）→
   调试时删掉 `%LOCALAPPDATA%\com.vuens.jeily.rs\EBWebView` 再跑。
10. CSS 里隐藏是对的：主面板根容器是 `#root`（不是 `#panel`），写错选择器就会出现
    "浮层窗口里显示整个主面板"。
11. 强杀进程后 `%LOCALAPPDATA%\com.vuens.jeily.rs` 里的 WebView2 profile 可能还锁着，下一次启动直接
    `HRESULT(0x800700AA)`、退出码 101、一个字日志都没有 → 删掉那个目录再起（纯缓存）。
12. `cargo build --release` 报 `failed to link or copy …Jeily.exe` 是目标 exe 被占用：
    `Stop-Process -Name Jeily` 再编。
13. 主面板**启动时是隐藏的**（跟原版一致），WebView2 里页面可能已经跑起来但窗口不显示；要核对界面就用
    `--show`，不要靠前端自己去 `show_panel`（那样会把原版行为改掉）。
14. 页面日志 `%TEMP%\jeily_rs_js.log` 有时长时间不增长，别只靠它判断前端死活：
    用 `EnumWindows` 看窗口 `IsWindowVisible` + 截图更准。
15. 配置面板开到一半「自己缩回去、只剩左上角一小块」= 主面板某次重画调了 `resize()` 把窗口按面板尺寸
    `set_panel_size` 了 → `resize()` 里必须跳过「配置面板开着 / 配置窗口状态」的时候，窗口尺寸归它自己管。
16. 前端自测里用 `dispatchEvent` 合成的 `mouseup`/`mousemove` 只派发到 `window`，**不会往下跑到 `document`**；
    监听器一律挂 `window`（真鼠标事件照样冒泡上来），否则自测里所有「按住/抬手」判定都是假的（曾误报 PASS）。
17. 判 `sc.exe` 成败**只能看退出码**：它的提示是本地化的，中文系统里创建已存在的服务输出是「失败 1073」，
    根本没有 `FAILED`——按文字判断会把「服务已存在」当成创建成功，`binPath` 永远改不过去（RS 装服务时踩过，
    `--service-install` 报「已安装并启动」但服务还指着旧 exe）。同理 `sc start` 的「1056 已在运行」也别靠文字认。
18. **改完 `ui/` 里任何文件都要重新 `cargo build --release`**：前端是编译期嵌进 exe 的
    （`frontendDist: "ui"`），只改 js/css 不重编，跑起来还是旧的（本轮自测 J1 就因此「看着没生效」，白查一轮）。
19. 预览窗是**用到才建**的，第一次建出来时页面还没跑起来，那一发 `emit` 会丢 → Rust 里留一份最近一次的
    内容（`GRID_PAYLOAD`），页面起来自己 `grid_preview_state` 取一次补画，别指望 `emit` 一定送到。
20. 自绘托盘菜单要**先把原生菜单摘掉**（`TrayIconBuilder` 不挂 `.menu()`），否则右键先弹系统那份、再叠一份
    自绘的；摘掉后右键走 `TrayIconEvent::Click{button:Right, button_state:Up}` 自己接管，左键照旧开合。
21. 复用隐藏过的菜单窗时，`hide()` 之后**往那个窗口 `emit` 常常到不了页面**（WebView2 挂起期间 IPC 会丢，
    实测同一份代码有时到、有时不到）；靠 `eval` 也只是概率。可靠做法是：`show` 之后**把窗口尺寸抖 1 像素再还原**，
    页面恢复时会自己收到 `resize`（浏览器内部事件，不丢），JS 在 `resize` 里重画一遍；`eval` 只当补刀。
    也别图省事改成「挪到屏幕外面代替隐藏」——离屏的窗口 WebView2 一样会挂起，重画更难到位。
22. 自测「点菜单项」这类会自己消失的窗口，**必须等页面真画完再点**：先挂一个 `window.trayMenuClick(id)`
    （查不到元素返回 false），Rust 侧隔 500ms 重试直到点上；直接一次性 `querySelector(...).click()` 会在
    页面还没画完时静默失败（本轮就白等了一轮 40 秒）。



23. **配置面板必须是独立窗口 `cfg`，不能塞进主面板窗口**：塞进去就得把面板 `set_size(940,664)` 再
    `center()`，用户看到的是「面板飞走了」；原版是另开 QDialog 摆在光标那一屏的正中，面板原地不动
    （`main.py::_open_prefs` / `_center_dialog`）。RS 现在 `build_cfg_window` 建 924×700 透明无边框窗，
    `center_cfg()` 用 `GetCursorPos` + `work_area_at` 算正中，`cfg_fit` 再按前端量出的内容收窗。
24. 配置窗那圈「大黑边」只有一个来源：`#sheet{background:rgba(0,0,0,0.55)}` 这层遮罩。cfg 模式必须
    `body.cfg-mode #sheet{background:transparent; padding:12px}`，同时把 `#card`/`#menu`/`#gearMenu` 藏掉；
    `#modal` 千万留着（`ask()` 删副本的确认框要它）。
25. cfg 模式里 `.sheetCard` 必须 `max-width:none`：原规则 `max-width:94vw` 会让「按内容收窗 → 卡片变窄 →
    内容变高 → 再收窗」一轮轮缩下去，最后卡片挤成一条。宽度写死 900（原版就是 900）。
26. 配置窗首次打开「内容显示三遍、滚动条很长」= `openSheet` 并发。托盘、齿轮、板子齿轮会几乎同时
    `open-cfg`；老代码每条都先 `body.innerHTML=''` 再 `await invoke` 再 append，三份叠一起。现在用
    `SHEET_SEQ` 序号串行：后来的作废前面的，每次 `await` 回来先验 `seq!==SHEET_SEQ` 就 return。
27. 无边框配置窗要自己补两样原版由系统标题栏给的：`data-tauri-drag-region="deep"` 挂在 `.cfgTitleRow`
    （Tauri 2.13 的 deep 模式＝整个子树可拖，?/✕ 这类可点元素默认挡拖，所以照样能点）和标题行右侧的自绘 ✕
    （`body:not(.cfg-mode) .cfgX{display:none}`，Esc 也能关）。
28. **预热托盘菜单会把它自己 show 在 0,0**：菜单页 boot 时会调 `tray_menu_fit`，那命令顺手把窗摆出来。
    预热建的窗只能 `set_hold` 不显示 → `tray_menu_fit` 开头加 `TRAY_MENU_AT.is_none() → return false`。
    预热本身是为了「右键立刻弹」（首次右键现建 WebView2 要 1–2 秒），`setup` 末尾起线程 delay 700ms 预建
    `traymenu` 与 `cfg`，都 `visible(false)`。
29. 启动闪一下黑命令行窗 = 有 `reg` / `sc.exe` 没带 `CREATE_NO_WINDOW`（启动路径上
    `autostart_enabled()` → `service::installed()` → `sc query`）。`lib.rs` 统一 `no_window(&mut Command)`
    + `run_quiet()`，`sc()` 里也补上；`explorer` / `ShellExecuteW(runas)` 拉的是 GUI 子系统，不会闪。
30. 「在任务栏上显示」整排不生效、任务栏上什么都没有 = `taskbar_pin::specs_from_cfg` 读 `p["enabled"]`，
    但 `pins::norm()` 产出的对象里**没有 `enabled` 字段**，`unwrap_or(false)` 全部判成没开。原版语义是
    「place 空 = 这枚不显示」，所以改成 `enabled: !place.is_empty()`。
31. 配置页的数值列口径照 `prefs.py::_update_labels`：图标大小勾了「自动」写「自动」、否则「%d px」；
    左右微调 0 写「居中」，正数「+%d px」，负数「%d px」。滑块上限也是算出来的：
    `max = clamp(round(auto*1.3), 24, 72).max(28)`，`auto` 来自 `taskbar_pin::auto_and_max_size()`（按真实任务栏高
    和 DPI 折算），别写死 72。

32. **`data-tauri-drag-region` 写了不生效＝没给权限**：`drag.js` 只是调 `plugin:window|start_dragging`，
    而 `core:window:default` 里**没有** `allow-start-dragging`（只有 `allow-internal-toggle-maximize`），
    所以面板 / 板子 / 配置窗全都拖不动、也不报错。`capabilities/default.json` 里必须显式加
    `"core:window:allow-start-dragging"`（顺带补 `allow-set-focus`、`allow-set-always-on-top`）。
    另外属性值要按需选：裸 `data-tauri-drag-region` 只对「直接点在它身上」生效，标题栏里还有子元素就用
    `"deep"`（可点元素默认仍然挡拖，所以按钮照样能点）。
33. **隐藏过再 `show` 又白又卡、期间 `emit` 常丢＝WebView2 的 Occlusion 节流**：窗口一被判「被遮挡/被隐藏」，
    渲染进程就挂起。启动时设 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS`：
    `--disable-features=CalculateNativeWinOcclusion,msWebOOUI,msPdfOOUI` +
    `--disable-backgrounding-occluded-windows --disable-renderer-backgrounding --disable-background-timer-throttling`，
    页面就一直跑着，弹窗立刻是现成画面（之前靠「抖 1 像素尺寸」叫醒的那招现在可以撤掉）。
    核对办法：`Win32_Process` 里那串 msedgewebview2 的浏览器进程命令行能看到这些参数。
34. **点任务栏小方块弹面板要「跟着这一枚走」**：`pin_clicked` 以前只 `show()`，面板就停在记下来的位置（用户看到
    「弹到屏幕中间去了」）。原版 `toggle()` 是弹在**被点的那枚**正上方（中心对齐、底边离任务栏 8px）→
    `taskbar_pin::rect_of(idx)` 拿第 idx 枚的矩形，`place_above_pin_index()` 算位置，夹回当前屏可用区。
    没开小方块时才回落到记的位置。
35. **服务在跑的时候 `Jeily.exe` 是删不掉、也覆盖不了的**（SCM 拉起的那份把镜像映射住了）：
    部署新版先 `Move-Item Jeily.exe Jeily.old.exe`（运行中的镜像允许改名），再拷新的过去；
    但**不能先删旧的**：运行中镜像删不掉（`Remove-Item` 会静默失败，接着 `Move-Item` 报「文件已存在」），
    改名的方向反过来——把要替换的 `Jeily.exe` 改名成 `Jeily.lane<时间>.exe`，再把新 exe 拷到
    `Jeily.exe`；之后杀掉 GUI 进程，服务 5 秒内就会按新文件重新拉起（不用动服务本身，也不用管理员权限）。

36. **任务栏方块上悬停光标一直转圈（忙）**：`WNDCLASSW` 注册时没给 `hCursor`，类光标是空的，系统就不会
    在悬停时改光标，上一个程序留下的 IDC_WAIT / 「启动中」光标就一路挂在那儿。两头都要做：
    `wc.hCursor = LoadCursorW(None, IDC_ARROW)`，再在窗口过程里接 `WM_SETCURSOR`（命中 `HTCLIENT` 就
    `SetCursor(IDC_ARROW)` 并 `return TRUE`）。核对：`GetClassLongPtrW(hwnd, -12)` 非 0 就说明类光标有了。
37. **拖动改走自己发的 Win32 消息，别押在 Tauri 的 drag-region 上**：前端在标题行 `mousedown` 时
    `invoke('drag_self')`，Rust 侧 `GetAsyncKeyState(VK_LBUTTON)` 确认左键真按着，再
    `ReleaseCapture()` + `PostMessageW(WM_NCLBUTTONDOWN, HTCAPTION)`，由系统接管拖动（面板标题栏、
    桌面窗口标题栏、配置窗标题行都挂上）。这样不受 ACL/注入脚本影响，也不会在没人按键时把窗口甩走。

38. **「按住卡片拖窗口」挂得太高，把分页标签整排吞掉了**：一开始 `wireDrag($('head'))` 挂在标题行上，
    而 `#tabs` 就在 `#head` 里面 —— 点标签的 `mousedown` 冒泡到标题行，`drag_self` 发出
    `WM_NCLBUTTONDOWN(HTCAPTION)`，系统进入移动循环，**`mouseup` 被吃掉**，标签自己的
    「抬手切页」永远等不到；顺带那条拖动标记（蓝竖线）也留在标题栏上不消失。
    原版 `DeskBook.eventFilter` 是分区域认的：`_card`（卡片边距）、`tab_bar`（标签行空白）、`dock_area`
    （底排空白）按住拖窗口，而 `page_area` 是框选、`DeskTab` 自己处理鼠标。
    照这个改成 `wireDrag($('card'), 跳过清单)`，跳过 `.tab/.tabMark`、`#pageArea`、`#dots`、`#dock`、
    菜单浮层等；`tabPress` 里再 `stopPropagation()` 兜一层。
    自测要专门查这个：合成事件测不出窗口拖动，所以 Rust 侧加 `drag_calls` 计数，
    `K1` 点标签前后计数必须为 0、`K3` 点标题行空白必须 +1。
39. `data-tauri-drag-region` 属性全部摘掉（能力已有了，两套一起上会重复触发拖动），只留 `drag_self` 一条路。
40. 桌面窗口（板子）也要照 `desktwin.py`：**最外那圈边距按住拖整块**、**格子区空白按住拖出虚线框框选**。
    前者 `wireDrag($('boardCard'), '#boardGrid, .bcell')`；后者 `wireBoardBand()`（band 挂在 `#boardCard` 上，
    用它的矩形换算坐标），空白处点一下 = 取消选中。

41. **托盘/任务栏右键菜单「先沉到屏幕外、再跳上来」**：自绘菜单是复用的同一扇窗，旧代码在复用路径里
    `set_position(鼠标点)` 之后就 `show()` —— 任务栏上右键的 y 本来就是屏幕底边、窗口高两百多，
    于是先整块出现在屏幕外，几十毫秒后页面回调 `tray_menu_fit` 才把它收回可用区，看着就是「沉下去又跳上来」；
    冷启动第一次还会先露出建窗时的 200×220 再被撑成 228×221。
    改成：位置计算抽成 `menu_place(at, w, h, scale)`（以鼠标点为左上、超出那屏可用区往里收）；
    `tray_menu_fit` **只量尺寸和位置、不亮窗**；亮窗统一由 `open_tray_menu_at` 的线程在
    「eval 重画 → 等页面量好尺寸 → 再夹一次位置 → show」之后做，一露面就是最终尺寸和位置。
    实测：右键到可见约 90ms，第一次可见即 228×221 @ 58,1171，采样全程「越界帧=0」。
42. 菜单被 blur / Esc 收掉之后，主进程里排着的那两发延迟 `trayMenuRender`（400/900ms）会把菜单**又拉出来一下**
    （`fit` 当时代替它 show）。修法：`tray_menu_hide` 里把 `TRAY_MENU_AT` 清成 `None` 当「没有挂起的弹出」，
    线程里每次 eval / show 之前都查一眼，`tray_menu_fit` 见 `None` 只定尺寸不定位不亮窗。

43. **服务把面板一遍遍往外弹（用户「面板不停自动往外弹，打字都不能打」）**：根因是两层叠着——
    服务靠「进程名里有没有 Jeily.exe」判断 GUI 在不在；而我们的部署流程本身会改 exe 名
    （`lane<时间>.exe`）或把同名文件换掉，服务就会一直以为「没在跑」，每 5 秒拉一份新的；
    旧逻辑里每一份新进程发现「已有实例」都要 `signal_nudge()` 把面板叫出来再退出，
    于是每 5 秒弹一次面板、弹出来还抢焦点，用户没法打字。
    修法两条：
    ①`ensure_running` 判活改成「进程名命中 **或** 这个会话里存在标题含『捷易理』的窗口（隐藏的也算）」，
      窗口判据用 `EnumWindows` + `GetWindowThreadProcessId` + `ProcessIdToSessionId` 过滤会话；
    ②服务拉起时命令行带 `--service`（`CreateProcessAsUserW` 的 lpCommandLine 要给 `PWSTR`）；
      GUI 侧 `launched_by_service()`（Toolhelp 快照取父进程 pid，父进程在 session 0 即为服务）兜底识别，
      这种「自动拉起的一份」发现已有实例就直接 `return`，**绝不 nudge**。手动双击才 nudge。
44. **别用 `FindWindowW(None, "捷易理")` 判断「面板是不是弹出来了」**：任务栏小方块（类 `JeilyRSPin`、
    25×25）的窗口标题也是「捷易理」，会先被找到，测试脚本就会把「小方块可见」误读成「面板弹出来了」。
    验收要按类名 `Tauri Window` 或尺寸（497×296 那扇）区分。

45. **面板顶部 tab 行（用户「你这 tab 太紧凑了吧，看看原版什么样」）**：按 `deskbook.py` 逐条对齐后
    面板尺寸才和原版一模一样（部署数据 497×274、demo 数据 534×294，像素级同值）。四处硬伤：
    ①原版主面板 tab 行**没有「＋」**（新建页走 tab 右键菜单）——RS 多画了一个，删掉；
    ②原版**页码圆点永久隐藏**（`dots.setVisible(False)`，分页已经在顶上用 tab 表示）——RS 多画了一条，
      `renderDots` 改成永远清空，`panelSize()` 的 `dotsH` 固定 0（面板高因此 316→294，正好等于原版）；
    ③tab 宽度照 `_layout_tabs`：`setFixedWidth(max(46, 文字宽+26))`，挤不下才 `max(34, 余宽//页数)` 并
      `elidedText`；CSS 里 `.tab` 必须 `flex: 0 0 auto` + `min-width:46px; padding:0 2px`，宽度只认 `el.style.width`；
    ④**失效条目要过滤**（原版 `_here()` = 壳项或文件存在），数据里 `Argus (2).lnk` 已经删了，RS 还渲染成
      灰块 + 名字，页号也得按过滤后的索引还原。
    另加一条 1px：Qt 的 QFrame 1px 线不占内容区，CSS 用 `border:1px` 会让里面每一样都往右下偏 1px
    （`#head` 该在 26,20 变成 27,21）——卡片边框一律改 `box-shadow: inset 0 0 0 1px`。

46. **配置面板尺寸/行距照 `prefs.py`（用户「设置面板挡住了面板」「看看原版什么样」）**：
    原版那张是 **900×1002**，高度不是「按当前页收」而是「按最高的那一页撑满」——
    `QStackedWidget` 的 sizeHint 取所有页最大的一条，切到矮页也不缩，所以内容靠上、按钮贴底、下面留白。
    RS 原来 `fitCfgWindow` 只按当前页 `scrollHeight` 算，收成 900×695，内容挤满、底栏上浮。
    改法：`fitCfgWindow` 里 `h = max(1026, 页面需要高 + 24)`（1026 = 卡片 1002 + 上下各 12 透明边），
    卡片 `height: calc(100vh - 24px)` 撑满。行距照 QGridLayout：行距 10、字段标签 `margin-top:7`、
    说明 `margin: 10px 0 8px 146px` —— 加起来「上一行控件底 → 下一行控件顶」正好 61（原版 111→200 实测）。
    控件宽度照常量：标签列 132、滑块 194（`cfgRange`）、HotkeyButton 260×28、「＋添加桌面窗口」靠最右
    （原版 `addStretch` 顶过去）。量下来：title 22、tabs 69、内容区顶 110、rail 206×822、底栏 950，全对上。

47. **「点一下选择，选择框就消失了」（`在任务栏上显示` 那个下拉框）**：`sel.onchange` 里
    `hint2.textContent = placeHint()`，而 `hint2` 是 `cfgSetting()` 返回的 **`.cfgCtrl` 控件容器**，
    不是说明文字那个 `div` —— 给容器 `textContent` 赋值会把它的所有子节点（下拉框自己）先清空，
    于是选完一项、说明文字换了，下拉框也没了。
    修法：`cfgSetting()` 把说明元素挂在 `box.hintEl` 上，改字只动 `hint2.hintEl.textContent`。
    （凡是「选完要跟着改一行说明」的设置项都走这条，别碰容器。）

48. **齿轮浮层的底子要跟面板同一套玻璃**：`body.gear-mode #gearMenu` 的 `background` 就是面板那组
    三档渐变 + 面板自己的 `--op`，面板 94% 它 94%，面板拉透它一起透。
    别写成 `rgba(var(--c1), max(var(--op), 0.62))` —— 带函数那种写法在 Chromium 里会让**整条 background
    声明失效**，浮层变成几乎全透（用户会说「风格不随面板改变」）。实测 94% 时浮层内采样 RGB 30,34,41
    稳定，透出来的只是 6% 的桌面残影。

49. **测试/并存**：`JEILY_RS_UI_TEST=1` 或 `JEILY_RS_ALLOW_MULTI=1` 起实例时不走「已有实例就 nudge 退出」，
    可以和服务拉起的那份并存（换一份 `JEILY_DATA` 就能在真实桌面上量图，不必先停服务）。

50. **任务栏方块「窗口还在、但屏幕上没有」（用户「任务栏图标又没了」）**：`sync_all` 里只有 `need_paint`
    那一支才 `blit + ShowWindow`，之后各轮只 `SetWindowPos` 挪位置。只要有一轮「贴像素 / 亮窗」没成
    （启动瞬间任务栏正在重建、`UpdateLayeredWindow` 偶发失败、被别的置顶 shell 窗口压掉），
    窗口就一直 `IsWindowVisible=false`，看着就是图标没了，而且去设置里重新选一遍也救不回来
    （`st.painted` 已是 true，就再也不画了；实测那台常驻实例 6 个 `JeilyRSPin` 全是 visible=False，
    杀掉重启后立刻恢复）。
    两条补：①每轮末尾自愈 —— `if !IsWindowVisible(hwnd) { st.painted = false; }`，下一轮强制重画
    （250ms 一轮，2 秒内自愈）；②`WM_TIMER` 里 `catch_unwind(AssertUnwindSafe(sync_all))`，
    别让某次 panic 把整个摆位线程带走（线程一死，窗口还在但永远不会贴像素，正是这个现象）。
    排查手段：`JEILY_RS_PIN_DEBUG=1` 会写 `%TEMP%\jeily_rs_pin.log`，正常每轮是
    `tick / specs=1 handles=6 / probe... / blit at 219,2105 side=38 ok=true`；只有 tick + probe 没有 blit，
    就是 `painted` 卡住了。


51. **改任务栏位置 / 加桌面窗口，重开配置页又回原样（用户 2027-01-01 报）**：`pin_set`、`pins_restore`、
    副本增删和 `board::with_config` 都是「读盘 - 改 - 写盘」，压根不碰 `App` 里那份常驻的 `Book`。
    可 `Book::save()` 是拿内存里的**整份** `data` 覆盖 `deskbook.dat` —— 拖一下面板（`panel_save_pos`）、
    改一次布局、关一次面板都会存盘，于是刚写进去的 `pins` / `windows` 被旧快照盖回去。
    表现就是「选完位置点确定，再打开配置页又回默认」，而且面板里新加的桌面窗口也会莫名消失。
    修法：`Book::save()` 落盘前先把**不归 Book 管**的键从磁盘搬回来（`pins`、`taskbar`、
    `taskbar_place`、`pin_size`、`pin_offset`、`pin_icon`、`pin_icon_dir`、`hotkey`、`windows`、
    `board_folder`）。
    验收方法（临时 bin，验完已删）：先 `Book::open` 拿一份旧快照 → 直接改盘 `place=right` →
    `book.save()` → 再读盘还是 `right` 才算过；改之前这条必然回 `start11_right`。

52. **下拉少了「不在任务栏显示」**：`pins::view` 的 `places` 一开始只发了 `PLACE_ORDER` 那 4 项，
    原版 `prefs.py:347` 第一项是空值「不在任务栏显示」。少了这一项，`place` 为空的那一枚下拉会落回
    第一项，看着像被改成了「固定在任务栏图标左侧」。现在按原版补上（空值在头、四档在后）。

53. **exe 名 / 安装目录改名（2027-01-01）**：正式版进程名 `Jeily.exe`、安装目录 `D:\Green_Softs\Jeily`；
    老 PyQt 版归档到 `D:\Green_Softs\Jeily-py`，它自己的 exe 改名 `Jeily-py.exe`——两个版本进程名必须错开，
    不然服务按 `GUI_EXE` 找进程时会认错（看到老版在跑就不再拉正式版）。
    `JeilyService` 的 binPath 跟着改成 `"D:\Green_Softs\Jeily\Jeily.exe" --service-run`。
    一键脚本：`tools\迁移到正式版目录.ps1`（自提权、幂等、可反复跑，全程写 `D:\Green_Softs\Jeily迁移.log`）。
    改名的坑：`service.rs` 的 `GUI_EXE`、`main.rs` 的 `RUN_NAMES` / `NUDGE_NAME` 三处必须一起改，
    漏了 `GUI_EXE` 就是「服务每 5 秒重复拉起、面板反复往外弹」。

54. **桌面窗口里的快捷方式/文件夹悬停时是箭头（用户 2027-01-01 报）**：原版 `desktwin.py:509` 是
    `self.setCursor(Qt.CursorShape.PointingHandCursor)`，格子进去就该变小手。Tauri 版 `.bcell`
    写的是 `cursor: default`，照原版改成 `pointer`。格子里的图标 `img` 是 `pointer-events: none`、
    名字层直接继承父级光标，所以只改 `.bcell` 一处就够，不用给子元素再挂。
    验收：`GetCursorInfo` 逐点采样，格子内 = HAND、窗口空白与滚动条 = ARROW。

55. **KikiMail（奇奇邮）开发期间顺带改过 Jeily 的窗口置顶（2027-01-01，用户要求记录）**：
    配置窗原来是 `.always_on_top(true)` 顶着主面板，可它有 900 多宽，常驻置顶会把 KikiMail 的侧栏
    整片压住——点哪儿都点不动，还一直响系统「窗口不响应」的提示音。改成：`build_cfg_window` 里
    `.always_on_top(false)`；`open_cfg_now` 先 `win_topmost(&panel, false)` 摘掉主面板置顶，再
    `raise_window(&cfg)`（先 `HWND_TOPMOST` 再 `HWND_NOTOPMOST`，落到普通窗口层最前）并 `center_cfg`；
    关窗由 `cfg_close` 把面板置顶戴回去。辅助函数都在 `main.rs`：`win_topmost` / `raise_window`，
    说明窗那一层是 `help_sink_cfg` / `help_above_cfg` / `help_restore_cfg`。
    动这几处要连带看：`show_panel` 每次弹面板仍会 `set_always_on_top(true)`，别再引入常驻 topmost。


56. **拖动页签改顺序后，资源管理器「复制到 / 移动到 Jeily」子菜单页序不跟（用户 2027-01-02 报，
    图 1 面板已是 常用/影音/游戏/工具/系统/脚本，图 2 子菜单还是 常用/脚本/影音/游戏/工具/系统）**：
    子菜单内容来自注册表 `HKCU\Software\Classes\JeilyRSPages\{copy,move}\shell\01..06`，
    由 `sync_shell_menu(dir)`（`installed()` 才写 → `shell_menu::install(menu_groups(dir))`）刷新；
    `menu_groups` 用 `Book::open(dir, 0)` 从盘现读，所以**必须先 `book.save()` 落盘**再同步。
    原先只有 `pin_copy_add` / `pin_copy_del` 两处调它，`add_page` / `remove_page` / `rename_page` /
    `move_page` 四条命令都没调，于是页序只在下次启动（`setup` 里 `shell_menu::sync`）才被纠正。
    四条命令统一改成：`book.save(); let v = book.view(); drop(book);
    let _ = sync_shell_menu(&config::data_dir()); v`——`drop(book)` 必须留，同步内部要重新
    `Book::open` 读盘，锁没放会自锁；`save()` 只写主面板（`panel == 0`）的 `deskbook.dat`，正好是
    子菜单读的那份。`shell_menu::install` 每次都 `del_tree` 整个子树再重写 01..N，所以删页也不会
    留旧叶子（实测两个操作叶子数恒等于页数 6）。
    验收：改完页序后 `reg query "HKCU\Software\Classes\JeilyRSPages\copy\shell" /s` 看 MUIVerb 顺序；
    注册表一变，资源管理器下次右键就按新序显示，不用重启 explorer。

57. **面板 dock 与桌面板子里的回收站点了没反应（用户 2027-01-02 报）**：这两处存的都是
    `::{7B2E4C31-9F45-4C8A-9E77-3D1A6B2C4E51}`——Arke 自己在桌面塞的那个「Arke 回收站」
    自定义外壳项（`InprocServer32` = mscoree.dll + `ArkeBinShell.dll`）。`shellops::launch`
    原来一律 `ShellExecuteW("open", "::{CLSID}")`，实测**返回 42（>32，前端当作成功）却一个窗口
    都不开**：系统把这个壳项抛给它身上注册的文件夹处理器，Arke 那边只留下一行
    `folder COM: execute for 1 items (verb "open")` 就没有下文了。因为返回成功，前端连
    「打不开」的 toast 都不弹，看着就是完全没反应。
    正解：壳项的「打开」在 Windows 上等于执行它 `shell` 键登记的**默认动词**（Arke 写的是
    `0open` → `"…\ArkeBin.exe" --verb-open`），桌面双击走的就是这条。`launch` 里对 `::{…}` 形状
    先读 `HKCU/HKLM Software\Classes\CLSID\{…}\shell` 的默认值，再交给现成的
    `run_verb`（它本来就会读 `shell\<动词>\command` 并拆命令行 + spawn），跑不动才 fallback
    回 ShellExecuteW。系统那几项（此电脑 / 网络 / 控制面板 / 回收站）不登记 command，读不到就
    照旧走 ShellExecuteW，行为不变。
    补充事实：本机系统回收站 `{645FF040-…}` 已被 Arke 的文件夹处理器接管，所以 fallback 那条
    打开时也落到 Arke 的回收站页（窗口标题「回收站 - Arke」）。
    验收：`arke.exe --api '{"v":1,"cmd":"state","selection":false}'` 看 `windows[].tabs[].panes[].location.kind`
    是否为 `recycle_bin`；实测点板子上的回收站 → 新 hwnd 且激活标签 `kind: recycle_bin`，
    关窗后回到 `windows: []`。单测入口：`cargo run --bin openprobe -- "::{CLSID}"`。
