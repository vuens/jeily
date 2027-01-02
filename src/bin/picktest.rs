//! 一次性自检：看看「从桌面挑几个…」的候选清单是不是照原版拼出来的
//! （四个桌面虚拟项在前，然后是用户桌面 + 公共桌面里还没上面板的可启动项）。

fn main() {
    let dir = jeily_rs::config::data_dir();
    let book = jeily_rs::Book::open(dir, 0);
    let list = book.desktop_candidates();
    println!("共 {} 条候选", list.len());
    for (i, v) in list.iter().enumerate().take(12) {
        println!(
            "{:>2}. shell={:<5} label={} path={}",
            i + 1,
            v["shell"].as_bool().unwrap_or(false),
            v["label"].as_str().unwrap_or(""),
            v["path"].as_str().unwrap_or("")
        );
    }
}
