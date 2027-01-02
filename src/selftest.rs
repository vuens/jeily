//! 回归自检：`jeily-selftest.exe`。全部只读真机配置 + 临时目录写测试，不碰用户数据。

use std::path::{Path, PathBuf};

use serde_json::Value;

use crate::config;
use crate::icons;
use crate::shellops;
use crate::Book;

pub struct Checker {
    pub pass: usize,
    pub fail: usize,
}

impl Checker {
    pub fn new() -> Self {
        Checker { pass: 0, fail: 0 }
    }
    pub fn check(&mut self, ok: bool, name: &str, detail: &str) {
        if ok {
            self.pass += 1;
            println!("PASS  {}", name);
        } else {
            self.fail += 1;
            println!("FAIL  {}  {}", name, detail);
        }
    }
}

fn temp_dir(tag: &str) -> PathBuf {
    let base = std::env::temp_dir().join(format!("jeily_rs_{}_{}", tag, std::process::id()));
    let _ = std::fs::remove_dir_all(&base);
    let _ = std::fs::create_dir_all(&base);
    base
}

pub fn run() -> i32 {
    let mut c = Checker::new();
    println!("Jeily 自检（{}）", config::version_text());

    // ---- 1. 真机配置（只读）
    let real = PathBuf::from(r"D:\Green_Softs\Jeily");
    let real_cfg = real.join("deskbook.dat");
    if real_cfg.exists() {
        let blob = std::fs::read(&real_cfg).unwrap_or_default();
        c.check(blob.starts_with(config::MAGIC), "真机配置带 JYL1 头", "");
        match config::unpack_config(&blob) {
            Some(v) => {
                let items = v.get("items").and_then(Value::as_array).map(|a| a.len()).unwrap_or(0);
                let wins = v.get("windows").and_then(Value::as_array).map(|a| a.len()).unwrap_or(0);
                c.check(items > 0, "真机配置能解开（条目数 > 0）", &format!("items={}", items));
                c.check(wins >= 1, "真机配置里读得到桌面窗口", &format!("windows={}", wins));
                // 往返：解开 → 重新加密 → 再解开，内容相等
                let repacked = config::pack_config(&v);
                let back = config::unpack_config(&repacked);
                c.check(
                    back.as_ref().map(|b| *b == v).unwrap_or(false),
                    "配置加密往返内容一致",
                    "",
                );
                // 页名与页数
                let book = Book::open(real.clone(), 0);
                let titles = book.page_titles();
                c.check(
                    titles.len() == book.page_count()
                        && titles.iter().all(|t| !t.is_empty()),
                    "主面板页数与页名齐备",
                    &format!("{:?}", titles),
                );
                let first = book.items().first().cloned().unwrap_or_default();
                c.check(
                    !first.is_empty() && book.page_of(&first) < book.page_count(),
                    "条目页号能对上",
                    &format!("{} -> p{}", first, book.page_of(&first)),
                );
            }
            None => c.check(false, "真机配置能解开", "unpack 返回 None"),
        }
    } else {
        println!("SKIP  真机配置不在 {}（换机器跑就跳过这一组）", real_cfg.display());
    }

    // ---- 2. 图标
    let shots: Vec<String> = [
        r"D:\Green_Softs\Jeily\board\桌面文件夹\GameMode.exe",
        r"D:\My\Desktop\脚本",
        r"D:\Green_Softs\Jeily\board\桌面文件夹\脚本.lnk",
    ]
    .iter()
    .filter(|p| Path::new(p).exists())
    .map(|s| s.to_string())
    .collect();
    for p in &shots {
        let probe = icons::icon_probe(p);
        let ok = probe.map(|(w, h, n)| w >= 16 && h >= 16 && n > 0).unwrap_or(false);
        c.check(ok, &format!("取图标：{}", p), &format!("{:?}", probe));
    }
    let url = icons::icon_data_url(&shots[0].clone());
    c.check(
        url.as_deref().map(|u| u.starts_with("data:image/png;base64,")).unwrap_or(false),
        "图标能编成 PNG data URL",
        &format!("len={}", url.map(|u| u.len()).unwrap_or(0)),
    );

    // ---- 3. 快捷方式 / 回收站（临时目录）
    let tmp = temp_dir("ops");
    std::fs::write(tmp.join("源文件.txt"), b"hello").unwrap();
    let lnk = tmp.join("源文件.lnk");
    let made = shellops::make_lnk(&tmp.join("源文件.txt").to_string_lossy(), &lnk, Some(&tmp));
    c.check(made && lnk.exists() && std::fs::metadata(&lnk).map(|m| m.len() > 0).unwrap_or(false),
        "能建 .lnk（COM IShellLink）", "");

    let free = shellops::free_lnk_path(&tmp, "源文件");
    c.check(
        free.file_name().map(|n| n.to_string_lossy().contains("(2)")).unwrap_or(false),
        "同名快捷方式自动换名", &free.display().to_string(),
    );

    let victim = tmp.join("要进回收站.txt");
    std::fs::write(&victim, b"bye").unwrap();
    let ok = shellops::recycle(&victim.to_string_lossy());
    c.check(ok && !victim.exists(), "送回收站（FOF_ALLOWUNDO）", "");

    // ---- 3b. 图标优先级：.url 的 IconFile / 文件夹的 desktop.ini / 右键动词
    let ico = r"C:\Windows\system32\imageres.dll";
    if Path::new(ico).exists() {
        let url_file = tmp.join("网页.url");
        std::fs::write(
            &url_file,
            format!("[InternetShortcut]\r\nURL=https://example.com\r\nIconFile={}\r\nIconIndex=-112\r\n", ico),
        )
        .unwrap();
        let got = icons::icon_data_url(&url_file.to_string_lossy());
        c.check(
            got.as_deref().map(|u| u.starts_with("data:image/png;base64,")).unwrap_or(false),
            ".url 按 IconFile/IconIndex 抠图标",
            &format!("len={}", got.map(|u| u.len()).unwrap_or(0)),
        );

        let folder = tmp.join("我的文档");
        std::fs::create_dir_all(&folder).unwrap();
        let ini = format!("[.ShellClassInfo]\r\nIconResource={},-112\r\n", ico);
        // 系统自己写的是 UTF-16LE，这里照那个格式写，顺带验一遍解码
        let mut bytes: Vec<u8> = vec![0xff, 0xfe];
        for u in ini.encode_utf16() {
            bytes.extend_from_slice(&u.to_le_bytes());
        }
        std::fs::write(folder.join("desktop.ini"), &bytes).unwrap();
        let got = icons::icon_data_url(&folder.to_string_lossy());
        c.check(
            got.as_deref().map(|u| u.starts_with("data:image/png;base64,")).unwrap_or(false),
            "文件夹按 desktop.ini 的 IconResource 抠图标",
            &format!("len={}", got.map(|u| u.len()).unwrap_or(0)),
        );
    }
    c.check(
        shellops::verbs_for(r"C:\Windows\System32\drivers\etc\hosts.nonexistext").is_empty(),
        "不认识的扩展名不会瞎列动词",
        "",
    );

    // ---- 4. 面板编排（临时数据目录）
    let data = temp_dir("book");
    let mut book = Book::open(data.clone(), 0);

    // 普通文档：按 Python 版语义记原路径（不建快捷方式）
    std::fs::write(data.join("目标.txt"), b"x").unwrap();
    let doc = book.add_paths(&[data.join("目标.txt").to_string_lossy().to_string()], "copy");
    c.check(
        doc.len() == 1 && doc[0].to_lowercase().ends_with("目标.txt"),
        "普通文档记原路径（不另建快捷方式）",
        &format!("{:?}", doc),
    );

    // 文件夹：在面板自己的 shortcuts 里建 .lnk
    let folder = data.join("资料夹");
    std::fs::create_dir_all(&folder).unwrap();
    let added = book.add_paths(&[folder.to_string_lossy().to_string()], "copy");
    c.check(
        added.len() == 1 && added[0].to_lowercase().ends_with(".lnk"),
        "文件夹落成本面板 shortcuts 里的 .lnk",
        &format!("{:?}", added),
    );
    c.check(
        Path::new(&added[0]).exists()
            && Path::new(&added[0])
                .parent()
                .map(|p| p.ends_with("shortcuts"))
                .unwrap_or(false),
        "新建的 .lnk 就在 shortcuts 目录里",
        &added[0],
    );
    book.set_page(&added[0], 1);
    c.check(book.page_of(&added[0]) == 1, "能改条目页号", "");
    book.rename_item(&added[0], "改个名");
    c.check(book.name_of(&added[0]) == "改个名", "能改条目显示名", "");
    book.add_page();
    book.rename_page(1, "游戏");
    c.check(book.page_titles().get(1).map(|s| s == "游戏").unwrap_or(false), "能改页名", "");
    // 页名规则照原版 `_apply_page_title`：超过 10 字掐掉、写成默认名就退回默认名
    book.rename_page(1, "一二三四五六七八九十十一");
    c.check(
        book.page_titles().get(1).map(|s| s == "一二三四五六七八九十").unwrap_or(false),
        "页名最多 10 个字",
        &format!("{:?}", book.page_titles().get(1)),
    );
    book.rename_page(1, "第 2 页");
    c.check(
        book.data.get("page_titles").and_then(Value::as_object).map(|m| m.is_empty()).unwrap_or(false),
        "页名改成默认名就等于没改",
        &format!("{:?}", book.data.get("page_titles")),
    );

    // 存盘 → 重新打开，全部还在（加密文件往返）
    book.save();
    let mut reopen = Book::open(data.clone(), 0);
    c.check(
        reopen.items().len() == 2 && reopen.name_of(&added[0]) == "改个名",
        "存盘后重新打开，条目与名字都在",
        "",
    );
    let blob = std::fs::read(config::config_path(&data)).unwrap_or_default();
    c.check(blob.starts_with(config::MAGIC), "写出来的是 JYL1 加密文件", "");

    // 窗口位置记忆：记下来、存盘、重开还能读回来（原版 `win_pos`）
    c.check(reopen.win_pos().is_none(), "没记过位置时 win_pos 是空的", "");
    reopen.set_win_pos(200.0, 300.0);
    reopen.save();
    let reopen2 = Book::open(data.clone(), 0);
    c.check(
        reopen2.win_pos() == Some((200.0, 300.0)),
        "位置落盘 win_pos",
        &format!("{:?}", reopen2.win_pos()),
    );

    // 移出面板：自己建的 .lnk 进回收站，原文件夹不动
    let n = reopen.remove_items(&added, true);
    c.check(n == 1, "移出面板删掉 1 条", &format!("n={}", n));
    c.check(
        !Path::new(&added[0]).exists() && folder.exists(),
        "移出时只收走自己建的 .lnk，原文件夹不动",
        "",
    );

    // ---- 拖拽排序 / 页签搬位置 / 排序 / 开关（照 drag_drop、_move_page、_sort_by）
    {
        let d2 = temp_dir("drag");
        for (name, body) in [("a.txt", "1"), ("b.txt", "22"), ("c.txt", "333")] {
            std::fs::write(d2.join(name), body).unwrap();
        }
        let mut b2 = Book::open(d2.clone(), 0);
        let pa = d2.join("a.txt").to_string_lossy().to_string();
        let pb = d2.join("b.txt").to_string_lossy().to_string();
        let pc = d2.join("c.txt").to_string_lossy().to_string();
        b2.add_paths(&[pa.clone(), pb.clone(), pc.clone()], "copy");
        let names = |b: &Book| -> Vec<String> {
            b.items()
                .iter()
                .map(|p| {
                    Path::new(p)
                        .file_name()
                        .map(|s| s.to_string_lossy().to_string())
                        .unwrap_or_default()
                })
                .collect()
        };
        // 最后一条拖到第 0 格：勾着「自动排列」时是插入
        let ok = b2.drop_item(&pc, "grid", 0, 0).unwrap_or(false);
        c.check(
            ok && names(&b2).first().map(|s| s == "c.txt").unwrap_or(false),
            "拖动排序：拖到第 0 格就排到最前",
            &format!("{:?}", names(&b2)),
        );
        // 从网格拖进底排
        let ok2 = b2.drop_item(&pa, "dock", 0, 0).unwrap_or(false);
        c.check(
            ok2 && b2.dock().iter().any(|p| *p == pa) && !names(&b2).contains(&"a.txt".to_string()),
            "能从网格拖进底排（网格里那一条同时撤掉）",
            &format!("dock={:?} items={:?}", b2.dock(), names(&b2)),
        );
        // 页签搬位置：把第 1 页整页搬到第 0 位
        b2.add_page();
        b2.add_page();
        b2.set_page(&pb, 1);
        b2.rename_page(1, "第二");
        b2.move_page(1, 0);
        c.check(
            b2.page_of(&pb) == 0,
            "整页搬位置时图标跟着走",
            &format!("page_of={}", b2.page_of(&pb)),
        );
        c.check(
            b2.page_titles().first().map(|s| s == "第二").unwrap_or(false),
            "整页搬位置时页名跟着走",
            &format!("{:?}", b2.page_titles()),
        );
        // 按名称 / 大小排序
        b2.sort_items("name");
        let sorted = names(&b2);
        let mut want = sorted.clone();
        want.sort();
        c.check(sorted == want, "按名称排序排好了", &format!("{:?}", sorted));
        b2.sort_items("size");
        let by_size = names(&b2);
        c.check(
            by_size.len() >= 2 && by_size.first().map(|s| s == "c.txt").unwrap_or(false),
            "按大小排序（大的在前）",
            &format!("{:?}", by_size),
        );
        // 两个开关
        c.check(
            b2.set_flag("align_grid", false).is_ok()
                && b2.set_flag("align_grid", true).is_ok()
                && b2.set_flag("auto_arrange", true).is_ok()
                && b2.set_flag("乱写", true).is_err(),
            "能存「自动排列图标 / 将图标与网格对齐」，认不出的键会拒",
            "",
        );
        let _ = std::fs::remove_dir_all(&d2);
    }

    // ---- 拖左上/右上角改行列：上限跟着屏幕算（照 `_max_grid`）
    {
        let d3 = temp_dir("grid");
        let mut g = Book::open(d3.clone(), 0);
        let (cs, rs) = g.max_grid(3840.0, 2088.0);
        let (cs2, rs2) = g.max_grid(1280.0, 720.0);
        c.check(
            cs >= 3 && rs >= 1 && cs > cs2 && rs > rs2,
            "屏幕越大能摆的格子越多（列数行数跟着可用区算）",
            &format!("大屏 {}x{} / 小屏 {}x{}", cs, rs, cs2, rs2),
        );
        let (sx, sy) = g.grid_step();
        c.check(sx >= 8.0 && sy >= 8.0, "一格占的宽高不小于 8", &format!("{}x{}", sx, sy));
        let _ = g.set_layout("cols", serde_json::json!(99));
        let _ = g.set_layout("rows", serde_json::json!(99));
        c.check(
            g.cols() == 60 && g.rows() == 40,
            "行列上限兜底到 60 × 40（再大就离谱了）",
            &format!("{}x{}", g.cols(), g.rows()),
        );
        let _ = std::fs::remove_dir_all(&d3);
    }

    let _ = std::fs::remove_dir_all(&tmp);

    // ---- 任务栏按钮清单（照 pin_store.py）
    {
        use crate::pins;
        let mut legacy = serde_json::json!({
            "taskbar": true, "taskbar_place": "start_left", "pin_size": 44,
            "pin_offset": -12, "hotkey": "Ctrl+Alt+D",
        });
        let list = pins::load(&legacy);
        c.check(
            list.len() == 1
                && list[0]["place"] == "start_right" // 老的 start_left 迁到 start_right
                && list[0]["size"] == 44
                && list[0]["hotkey"] == "Ctrl+Alt+D",
            "老的单按钮配置能拼成一枚 pin（位置别名也迁了）",
            &format!("{:?}", list),
        );

        pins::ensure(&mut legacy);
        c.check(
            legacy["taskbar"] == true && legacy["taskbar_place"] == "start_right",
            "ensure 之后第 0 枚镜像回老的扁平键",
            &format!("{}", legacy),
        );

        let bad = pins::norm(&serde_json::json!({
            "place": "somewhere", "size": 999, "offset": -9999, "hotkey": "  "
        }));
        c.check(
            bad["place"] == ""
                && bad["size"] == 96
                && bad["offset"] == -200
                && bad["hotkey"] == "",
            "没认出来的位置当不显示，数值夹回合法范围",
            &format!("{}", bad),
        );

        let mut cfg = serde_json::json!({ "pins": [] });
        let mut list = pins::ensure(&mut cfg);
        c.check(list.len() == 1 && pins::copy_label(0) == "主按钮", "空清单兜底成一枚主按钮", "");
        let copy = pins::new_copy(&list);
        c.check(
            copy["place"] == "tray_left" && copy["hotkey"] == "",
            "新副本挑一个空位置、不占快捷键",
            &format!("{}", copy),
        );
        list.push(copy);
        let full = vec![
            serde_json::json!({"place": "tray_left"}),
            serde_json::json!({"place": "start_right"}),
            serde_json::json!({"place": "start11_right"}),
            serde_json::json!({"place": "right"}),
        ];
        c.check(pins::free_place(&full) == "right", "四个位置都占了就叠回任务栏右侧", "");
        c.check(pins::copy_label(2) == "副本 2", "副本的 tab 名字", "");
    }

    // ---- 副本面板（panels\panelN.dat）
    {
        use crate::panels;
        let pdir = temp_dir("panels");
        let mut base_cfg: Value = Value::Object(config::defaults());
        base_cfg["skin"] = serde_json::json!("light");
        base_cfg["cols"] = serde_json::json!(5);
        let borrowed = panels::load(&pdir, 1, &base_cfg);
        c.check(
            borrowed["skin"] == "light"
                && borrowed["cols"] == 5
                && borrowed["items"].as_array().map(|a| a.is_empty()).unwrap_or(false),
            "新副本先借主面板的外观、内容空白",
            &format!("{}", borrowed),
        );
        let mut own = borrowed.clone();
        own["cols"] = serde_json::json!(3);
        own["items"] = serde_json::json!([{ "path": "C:\\Windows", "name": "Windows", "page": 0 }]);
        panels::save(&pdir, 1, &own);
        c.check(
            config::panel_path(&pdir, 1).is_file(),
            "副本面板落在 panels\\panelN.dat",
            &format!("{:?}", config::panel_path(&pdir, 1)),
        );
        let again = panels::load(&pdir, 1, &base_cfg);
        c.check(
            again["cols"] == 3 && again["items"].as_array().map(|a| a.len() == 1).unwrap_or(false),
            "副本自己的配置读得回来（不再借主面板）",
            &format!("{}", again),
        );
        // 往前挪：删掉第 1 块，第 2 块的内容挪到第 1 块
        panels::save(&pdir, 2, &own);
        panels::shift_panels(&pdir, 1);
        let moved = panels::load(&pdir, 1, &base_cfg);
        c.check(
            moved["cols"] == 3 && !config::panel_path(&pdir, 2).is_file(),
            "删掉一块副本后，后面的整块往前挪一位",
            &format!("{}", moved),
        );
        let _ = std::fs::remove_dir_all(&pdir);
    }

    // ---- 板子夹子清理（原版 sweep_board）
    {
        use crate::board;
        let sdir = temp_dir("sweep");
        let src = sdir.join("源文件.txt");
        let _ = std::fs::write(&src, b"hello");
        let _ = board::open_view(&sdir, 0); // 建出这块板的夹子
        let _ = board::add(&sdir, 0, &[src.to_string_lossy().to_string()], "copy");
        let cfg = config::load_config(&sdir);
        let folder = board::panel_dir(&sdir, &cfg, 0);
        let kept: Vec<String> = cfg["windows"][0]["items"]
            .as_array()
            .map(|a| a.iter().filter_map(|it| it["path"].as_str().map(String::from)).collect())
            .unwrap_or_default();
        let stray = folder.join("没人用的.lnk");
        let _ = std::fs::write(&stray, b"x");
        let gone = board::sweep(&sdir, &cfg);
        c.check(
            gone.len() == 1 && !stray.exists() && kept.iter().all(|p| Path::new(p).exists()),
            "清理 board 只收走没人引用的，在用的不动",
            &format!("gone={:?} kept={:?}", gone, kept),
        );
        let _ = std::fs::remove_dir_all(&sdir);
    }

    let _ = std::fs::remove_dir_all(&data);

    println!("---- {}/{} 通过", c.pass, c.pass + c.fail);
    if c.fail == 0 {
        0
    } else {
        1
    }
}
