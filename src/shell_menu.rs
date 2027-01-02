//! 资源管理器右键菜单：文件 / 文件夹 / 快捷方式 / 网址快捷方式上多出
//! 「复制到捷易理 RS ▸ 页名」「移动到捷易理 RS ▸ 页名」（建了副本就多一层面板名）。
//!
//! 做法跟 Python 版一样：**纯注册表**的级联菜单（`ExtendedSubCommandsKey`），不写 shell 扩展。
//! 挂四个位置、各命中一次：`*`（文件，用 `AppliesTo` 把 .lnk 排掉）、`Directory`、
//! `lnkfile`（快捷方式）、`InternetShortcut`（.url）。
//!
//! RS 版用自己的一套键名（`JeilyRS…`），跟 PyQt 版装的菜单互不覆盖，两边能同时存在。
//! 键的增删走 `reg.exe`：只在「点安装 / 页名变了」时跑一次，几十毫秒一条，不常跑。

use std::path::PathBuf;
use std::process::Command;

use serde_json::Value;

const COPY_KEY: &str = "JeilyRSCopyToJeily";
const MOVE_KEY: &str = "JeilyRSMoveToJeily";
const COPY_LABEL: &str = "复制到 Jeily";
const MOVE_LABEL: &str = "移动到 Jeily";
const SUB_ROOT: &str = r"Software\Classes\JeilyRSPages";
const MENU_ROOT: &str = r"Software\Classes";
/// `*` 不作用于文件夹；快捷方式必须挂 `lnkfile`（挂 `*` 下会被解析成它指向的程序）。
const TARGETS: [&str; 4] = ["*", "Directory", "lnkfile", "InternetShortcut"];
/// `*` 上那条要把 .lnk 排掉，不然跟 `lnkfile` 撞成两遍（实测只有这个写法有效）。
const FILES_ONLY: &str = r#"System.FileExtension:~<>".lnk""#;
const MULTI_MODEL: &str = "Document";

fn exe_path() -> String {
    std::env::current_exe()
        .unwrap_or_else(|_| PathBuf::from("JeilyRS.exe"))
        .to_string_lossy()
        .to_string()
}

fn reg(args: &[&str]) -> bool {
    reg_msg(args).0
}

/// 同 `reg`，但把失败原因带回来（写不进去的时候日志里要看得见是哪条、报什么）。
fn reg_msg(args: &[&str]) -> (bool, String) {
    match Command::new("reg")
        .args(args)
        .creation_flags_hidden()
        .output()
    {
        Ok(o) => {
            let mut msg = String::from_utf8_lossy(&o.stdout).trim().to_string();
            let err = String::from_utf8_lossy(&o.stderr).trim().to_string();
            if !err.is_empty() {
                if !msg.is_empty() {
                    msg.push(' ');
                }
                msg.push_str(&err);
            }
            (o.status.success(), msg)
        }
        Err(e) => (false, format!("spawn error: {e}")),
    }
}

trait Hidden {
    fn creation_flags_hidden(&mut self) -> &mut Self;
}

impl Hidden for Command {
    fn creation_flags_hidden(&mut self) -> &mut Self {
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            self.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
        }
        self
    }
}

fn set(root: &str, name: &str, value: &str) -> bool {
    reg(&["add", root, "/v", name, "/t", "REG_SZ", "/d", value, "/f"])
}

fn set_default(root: &str, value: &str) -> bool {
    reg(&["add", root, "/ve", "/t", "REG_SZ", "/d", value, "/f"])
}

fn del_tree(root: &str) {
    let _ = reg(&["delete", root, "/f"]);
}

/// 装菜单偶尔会「键装了、子菜单却是空的」（Explorer 只画一条带箭头的空项）。
/// 这种时候光看界面看不出哪儿没写进去，落一条日志到程序目录的 shell.log 里。
fn log(msg: &str) {
    use std::io::Write;
    let dir = crate::config::data_dir();
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(dir.join("shell.log"))
    {
        let _ = writeln!(f, "[{}] {}", crate::config::version_text(), msg);
    }
}

/// 子菜单真的落地了吗（查第一个叶子，`muiverb` 有值才算）。
fn leaves_ok(op: &str) -> bool {
    let leaf = format!(r"HKCU\{}\{}\shell\01", SUB_ROOT, op);
    reg(&["query", &leaf, "/v", "MUIVerb"])
}

/// 菜单是否装着（看「文件夹」那一条在不在）。
pub fn installed() -> bool {
    let key = format!(r"HKCU\{}\Directory\shell\{}", MENU_ROOT, COPY_KEY);
    reg(&["query", &key])
}

/// 卸掉自己写的所有键（含老版本留下的「添加到」）。
pub fn remove_all() -> bool {
    for key in [COPY_KEY, MOVE_KEY, "JeilyRSAddToJeily"] {
        for target in TARGETS {
            del_tree(&format!(r"HKCU\{}\{}\shell\{}", MENU_ROOT, target, key));
        }
    }
    del_tree(&format!(r"HKCU\{}", SUB_ROOT));
    true
}

/// 冻结掉的 PyQt 版当年注册过另一套键名（`JeilyCopyToJeily` / `JeilyMoveToJeily`
/// + 子菜单根 `Software\Classes\JeilyPages`）。新版转正后这两条会在资源管理器右键里
/// 变成「复制到 Jeily」「移动到 Jeily」两条死项，还指向已经换成新版的 exe。
/// 启动时顺手清一遍，幂等（没有就什么都不做），新版自己那套 `JeilyRS…` 一概不碰。
pub fn clean_legacy() {
    const LEGACY_KEYS: [&str; 2] = ["JeilyCopyToJeily", "JeilyMoveToJeily"];
    const LEGACY_SUB_ROOT: &str = r"Software\Classes\JeilyPages";
    for key in LEGACY_KEYS {
        for target in TARGETS {
            let path = format!(r"HKCU\{}\{}\shell\{}", MENU_ROOT, target, key);
            if reg(&["query", &path]) {
                del_tree(&path);
            }
        }
    }
    let sub = format!(r"HKCU\{}", LEGACY_SUB_ROOT);
    if reg(&["query", &sub]) {
        del_tree(&sub);
    }
    // 旧版写叶子时多拼了一层 HKCU（`HKCU\HKCU\…`），菜单于是成了空壳，顺手清掉这棵赃树。
    let junk = r"HKCU\HKCU";
    if reg(&["query", junk]) {
        del_tree(junk);
    }
}

fn write_leaves(sub_root: &str, pages: &[String], op: &str, panel: Option<usize>) {
    let exe = exe_path();
    // 注意 sub_root 已经带 HKCU 前缀（`HKCU\Software\Classes\JeilyRSPages\…\shell`），
    // 这里千万不能再补一个 HKCU —— 之前就是这样写成了 `HKCU\HKCU\…`：
    // reg add 全成功、Explorer 里却是空的子菜单。
    for (idx, name) in pages.iter().enumerate() {
        let item = format!("{}\\{:02}", sub_root, idx + 1);
        let (ok, msg) = reg_msg(&[
            "add",
            &item,
            "/v",
            "MUIVerb",
            "/t",
            "REG_SZ",
            "/d",
            name,
            "/f",
        ]);
        if !ok {
            log(&format!(
                "leaf#{} 写 MUIVerb 失败({}页): {} → {}",
                idx + 1,
                pages.len(),
                item,
                msg
            ));
        }
        set(&item, "MultiSelectModel", MULTI_MODEL);
        set(&item, "Icon", &exe);
        let args = match panel {
            None => format!(r#"--jyl-add {} {} "%1""#, op, idx),
            Some(p) => format!(r#"--jyl-panel-add {} {} {} "%1""#, op, p, idx),
        };
        let (ok2, msg2) = reg_msg(&[
            "add",
            &format!("{}\\command", item),
            "/ve",
            "/t",
            "REG_SZ",
            "/d",
            &format!(r#""{}" {}"#, exe, args),
            "/f",
        ]);
        if !ok2 {
            log(&format!("leaf#{} 写 command 失败: {}", idx + 1, msg2));
        }
    }
}

/// 按当前面板/页名重写一遍菜单：一块面板 = 两级「复制到 ▸ 页名」，
/// 建了副本 = 三级「复制到 ▸ 面板名 ▸ 页名」。
pub fn install(panels: &Value) -> bool {
    let groups: Vec<(String, Vec<String>)> = panels
        .as_array()
        .map(|arr| {
            arr.iter()
                .enumerate()
                .map(|(i, g)| {
                    let name = g
                        .get("name")
                        .and_then(Value::as_str)
                        .filter(|s| !s.trim().is_empty())
                        .map(str::to_string)
                        .unwrap_or_else(|| {
                            if i == 0 {
                                "Jeily".to_string()
                            } else {
                                format!("副本 {}", i)
                            }
                        });
                    let pages: Vec<String> = g
                        .get("pages")
                        .and_then(Value::as_array)
                        .map(|a| {
                            a.iter()
                                .filter_map(Value::as_str)
                                .map(|s| s.trim().to_string())
                                .filter(|s| !s.is_empty())
                                .collect()
                        })
                        .unwrap_or_default();
                    let pages = if pages.is_empty() {
                        vec!["Jeily".to_string()]
                    } else {
                        pages
                    };
                    (name, pages)
                })
                .collect()
        })
        .unwrap_or_default();
    let groups = if groups.is_empty() {
        vec![("Jeily".to_string(), vec!["Jeily".to_string()])]
    } else {
        groups
    };
    let multi = groups.len() > 1;
    let exe = exe_path();

    for (op, key, label) in [("copy", COPY_KEY, COPY_LABEL), ("move", MOVE_KEY, MOVE_LABEL)] {
        for target in TARGETS {
            let base = format!(r"HKCU\{}\{}\shell\{}", MENU_ROOT, target, key);
            set_default(&base, label);
            set(&base, "MUIVerb", label);
            set(&base, "SubCommands", "");
            set(&base, "ExtendedSubCommandsKey", &format!(r"JeilyRSPages\{}", op));
            set(&base, "MultiSelectModel", MULTI_MODEL);
            if target == "*" {
                set(&base, "AppliesTo", FILES_ONLY);
            }
            set(&base, "Icon", &exe);
        }
        // 整块 op 重建：多面板时这下面既有 shell 又有 p0/p1…
        del_tree(&format!(r"HKCU\{}\{}", SUB_ROOT, op));
        let sub_root = format!(r"HKCU\{}\{}\shell", SUB_ROOT, op);
        if !multi {
            write_leaves(&sub_root, &groups[0].1, op, None);
            log(&format!(
                "install {op}: 单面板 {} 页 leaf={}",
                groups[0].1.len(),
                leaves_ok(op)
            ));
            continue;
        }
        for (idx, (name, pages)) in groups.iter().enumerate() {
            let item = format!("{}\\{:02}", sub_root, idx + 1);
            set(&format!("HKCU\\{}", item), "MUIVerb", name);
            set(&format!("HKCU\\{}", item), "SubCommands", "");
            set(
                &format!("HKCU\\{}", item),
                "ExtendedSubCommandsKey",
                &format!(r"JeilyRSPages\{}\p{}", op, idx),
            );
            set(&format!("HKCU\\{}", item), "MultiSelectModel", MULTI_MODEL);
            set(&format!("HKCU\\{}", item), "Icon", &exe);
            let leaf_root = format!(r"HKCU\{}\{}\p{}\shell", SUB_ROOT, op, idx);
            write_leaves(&leaf_root, pages, op, Some(idx));
        }
        if multi {
            log(&format!(
                "install {op}: {} 块面板 leaf={}",
                groups.len(),
                leaves_ok(op)
            ));
        }
    }
    true
}

/// 装了才跟着页名更新。
pub fn sync(panels: &Value) -> bool {
    if !installed() {
        return false;
    }
    install(panels)
}
