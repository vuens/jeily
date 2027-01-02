// 捷易理 的前端：只干画界面和转发命令，逻辑都在 Rust 里。
const T = window.__TAURI__;
const invoke = T.core.invoke;

const ICONS = new Map(); // 路径 -> data URL
let ST = null; // 后端给的视图
let INFO = null; // app_info 返回的版本 / 数据目录
let SHEET_TAB = 'look'; // 配置面板当前 tab
let PAGE = 0;
let SEL = new Set(); // 选中的条目路径（原版支持 Ctrl 加选、框选、按 Delete 一起移出）
const LAUNCH_GUARD = { path: '', at: 0 }; // 双击的第二下别再开一遍

const $ = (id) => document.getElementById(id);

/* ---------------------------------------------------------------- 启动 */

/// 把当前渲染状态写进临时日志，出问题时能看出是哪一层没生效。
function logState() {
  const card = $('card');
  const cs = getComputedStyle(card);
  const lines = [
    `inner=${window.innerWidth}x${window.innerHeight} dpr=${window.devicePixelRatio}`,
    `bg=${cs.backgroundImage.slice(0, 120)}`,
    `bgColor=${cs.backgroundColor}`,
    `cardRect=${JSON.stringify(card.getBoundingClientRect())}`,
    `gridRect=${JSON.stringify($('grid').getBoundingClientRect())}`,
    `dockRect=${JSON.stringify($('dockArea').getBoundingClientRect())}`,
    `skin=${document.documentElement.dataset.skin} bg1=${getComputedStyle(document.documentElement).getPropertyValue('--bg1')}`,
  ];
  invoke('log_debug', { text: lines.join(' | ') }).catch(() => {});
}

async function boot() {
  ST = await invoke('panel_view');
  applySkin();
  render();
  await resize();
  INFO = await invoke('app_info');
  // 跟原版一样：启动只留托盘，页面自己不去把面板弹出来。
  // 面板什么时候出来由 Rust 那边定（托盘点击 / 热键 / 再双击一次 exe / --show）。
  wire();
  wireBand();
  wireCornerResize();
  wirePosSave();
  // 整块卡片（含标题行空白、底排空白、卡片那圈边距）按住都能挪窗口 —— 照原版
  // DeskBook.eventFilter 里 _card / tab_bar / dock_area 三处。真正有自己鼠标语义的地方
  // （分页标签、网格区框选、底排图标拖放、分页圆点、菜单与浮层）必须让开，否则点一下
  // 就变成拖窗口，click / mouseup 全被 Win32 的移动循环吃掉（"这一排 tab 点了没反应"）。
  wireDrag(document.body);
  setTimeout(logState, 900);

  // 托盘/热键那边发过来的提示卡片
  await T.event.listen('toast', (e) => toast(e.payload.text, e.payload.kind));

  // 板子上的齿轮 / 托盘「配置…」现在都开独立的配置窗（label=cfg），面板这边不画配置页；
  // 配置改完 Rust 会发 panel-refresh，下面那条监听负责重画。

  // 外观浮层改了版式：跟着重画
  await T.event.listen('layout-changed', async () => {
    ST = await invoke('panel_view');
    applySkin();
    render();
    await resize();
  });

  // 外面改了配置（右键菜单「复制到 ▸ 页名」是另开一个进程写进去的）
  await T.event.listen('panel-refresh', async () => {
    ST = await invoke('panel_view');
    applySkin();
    render();
    await resize();
  });

  // 换了一块面板（点任务栏小方块 / 副本）
  await T.event.listen('panel-switched', async () => {
    ST = await invoke('panel_view');
    CFG_SNAP = null;
    CFG_TOP = 0;
    CFG_PIN = 0;
    applySkin();
    render();
    await resize();
  });

  // 外观浮层收掉了：配置面板没开着就把「别收起」放开
  await T.event.listen('gear-closed', () => {
    if ($('sheet') && $('sheet').classList.contains('hidden')) {
      invoke('panel_hold', { on: false }).catch(() => {});
    }
  });

  // 托盘的「添加程序…」：跟面板右键「添加」一样的活
  await T.event.listen('pick-add', async () => {
    const paths = await invoke('pick_files');
    if (paths && paths.length) await dropPaths(paths);
  });

  // 拖文件进来（原生接管那条：桌面虚拟项「此电脑 / 网络 / 控制面板」也能拖，给的是 ::{CLSID}）
  await T.event.listen('native-drop', async (e) => {
    const paths = (e.payload && e.payload.paths) || [];
    if (paths.length) await dropPaths(paths);
  });

  // 拖文件进来
  try {
    const wv = T.webview.getCurrentWebview();
    await wv.onDragDropEvent(async (e) => {
      const p = e.payload || {};
      if (p.type === 'drop' && Array.isArray(p.paths) && p.paths.length) {
        await dropPaths(p.paths);
      }
    });
  } catch (err) {
    console.warn('拖放没挂上', err);
  }
}

const SKINS = {
  dark: {
    c: ['36, 40, 48', '26, 30, 37', '20, 23, 29'],
    border: 255,
    borderAlpha: 26,
    hover: 'rgba(255,255,255,0.10)',
    sel: 'rgba(255,255,255,0.15)',
    selBorder: 'rgba(110,170,250,0.84)',
    dockBg: 'rgba(255,255,255,0.055)',
    dot: 'rgba(255,255,255,0.275)',
    dotOn: '#FFFFFF',
    title: '#E9EDF3',
    text: '#DCE2EC',
    hint: '#A6B2C2',
    halo: 'rgba(0,0,0,0.67)',
    shadow: 'rgba(0,0,0,0.61)',
    menuBg: '#232730',
    menuFg: '#E6E9EF',
    menuBorder: '#3A4049',
    accent: '#3B82F6',
    editBg: '#2B313B',
  },
  light: {
    c: ['255, 255, 255', '248, 250, 253', '240, 244, 250'],
    border: 16,
    borderAlpha: 28,
    hover: 'rgba(16,24,40,0.063)',
    sel: 'rgba(16,24,40,0.094)',
    selBorder: 'rgba(59,130,246,0.86)',
    dockBg: 'rgba(16,24,40,0.047)',
    dot: 'rgba(16,24,40,0.235)',
    dotOn: '#111827',
    title: '#1D2733',
    text: '#28323D',
    hint: '#39424F',
    halo: 'rgba(255,255,255,0.745)',
    shadow: 'rgba(15,23,42,0.31)',
    menuBg: '#FFFFFF',
    menuFg: '#1D2733',
    menuBorder: '#D8DFE9',
    accent: '#2F6FEB',
    editBg: '#FFFFFF',
  },
};

function applySkin() {
  const L = ST.layout;
  const light = L.skin === 'light';
  const pal = SKINS[light ? 'light' : 'dark'];
  document.documentElement.dataset.skin = light ? 'light' : 'dark';
  // 原生勾选框 / 下拉这些跟着皮肤的深浅走，否则暗色皮肤下未勾选的框会被系统画成一块白
  document.documentElement.style.colorScheme = light ? 'light' : 'dark';
  // 滑块下面的小刻度：暗皮肤用浅灰、亮皮肤用深灰（原版是 Qt 画的 tick，颜色跟槽走）
  document.documentElement.style.setProperty(
    '--tickColor', light ? 'rgba(0, 0, 0, 0.26)' : 'rgba(255, 255, 255, 0.32)');

  // 透明度只作用在面板底色 / 边框上，文字图标始终不透明（跟 PyQt 版一个口径）
  const op = Math.max(0, Math.min(1, Number(L.opacity)));
  const b = pal.border;
  const borderA = ((pal.borderAlpha + 12) * op) / 255;

  const s = document.documentElement.style;
  s.setProperty('--c1', pal.c[0]);
  s.setProperty('--c2', pal.c[1]);
  s.setProperty('--c3', pal.c[2]);
  s.setProperty('--op', String(op));
  s.setProperty('--borderCol', `rgba(${b}, ${b}, ${b}, ${borderA.toFixed(4)})`);
  s.setProperty('--gloss', `rgba(255, 255, 255, ${(0.102 * op).toFixed(4)})`);
  s.setProperty('--title', pal.title);
  s.setProperty('--text', pal.text);
  s.setProperty('--hint', pal.hint);
  s.setProperty('--hover', pal.hover);
  s.setProperty('--sel', pal.sel);
  s.setProperty('--selborder', pal.selBorder);
  s.setProperty('--dockBg', pal.dockBg);
  s.setProperty('--dot', pal.dot);
  s.setProperty('--dotOn', pal.dotOn);
  s.setProperty('--halo', pal.halo);
  s.setProperty('--shadow', pal.shadow);
  s.setProperty('--menuBg', pal.menuBg);
  s.setProperty('--menuFg', pal.menuFg);
  s.setProperty('--menuBorder', pal.menuBorder);
  s.setProperty('--accent', pal.accent);
  s.setProperty('--editBg', pal.editBg);

  // 版面尺寸：格子 = max(图标+44, 68) × (图标+46)，底排 = 图标+6
  const M = ST.metrics;
  s.setProperty('--cellW', `${M.cellW}px`);
  s.setProperty('--cellH', `${M.cellH}px`);
  s.setProperty('--icon', `${L.iconSize}px`);
  s.setProperty('--gapX', `${L.gapX}px`);
  s.setProperty('--gapY', `${L.gapY}px`);
  s.setProperty('--dockCell', `${M.dockCell}px`);
  s.setProperty('--dockIcon', `${L.dockIcon}px`);
  s.setProperty('--dockGap', `${L.dockGap}px`);
  s.setProperty('--cols', String(L.cols));
  s.setProperty('--rows', String(L.rows));
}

/* ---------------------------------------------------------------- 画 */

function itemsOnPage() {
  return ST.items.filter((it) => it.page === PAGE);
}

function render() {
  renderTabs();
  renderGrid();
  renderDots();
  renderDock();
  renderHints();
}

/// 页码圆点：PyQt 版 `_layout_cells()` 末尾一句 `self.dots.setVisible(False)` ——
/// 「分页已经在顶上用 tab 表示，圆点就不重复了」。所以这里一直空着、不占高度。
function renderDots() {
  const box = $('dots');
  if (box.childElementCount) box.innerHTML = '';
  box.style.height = '0';
}

function renderHints() {
  $('pageHint').style.display = itemsOnPage().length ? 'none' : '';
  $('dockHint').style.display = ST.dock.length ? 'none' : '';
}

/// 名字排法照 Qt 版：先按手打换行拆，再按宽度逐字折；放不下就压字号，绝不写省略号，
/// 实在塞不下宁可少显示一行。
function fitLabel(text, width, height, px0) {
  const probe = document.createElement('span');
  probe.style.cssText = 'position:absolute;visibility:hidden;white-space:pre;font-family:inherit';
  document.body.appendChild(probe);
  const measure = (str, px) => {
    probe.style.fontSize = `${px}px`;
    probe.textContent = str;
    return probe.getBoundingClientRect().width;
  };
  const wrap = (chunks, px) => {
    const out = [];
    chunks.forEach((chunk) => {
      let cur = '';
      for (const ch of chunk) {
        if (!cur || measure(cur + ch, px) <= width) cur += ch;
        else {
          out.push(cur);
          cur = ch;
        }
      }
      if (cur) out.push(cur);
    });
    return out;
  };
  const chunks = String(text || '')
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .map((s) => s.trim())
    .filter(Boolean);
  if (!chunks.length) chunks.push(String(text || '').trim());

  for (const px of [px0, px0 - 1, px0 - 2, 9, 8]) {
    if (px < 8) break;
    const lines = wrap(chunks, px);
    if (!lines.length) continue;
    const lineH = Math.round(px * 1.32);
    const fit = Math.max(1, Math.floor(height / lineH));
    if (lines.length <= fit) {
      probe.remove();
      return { lines, px, lineH };
    }
    // 每行最多 3 行（Qt 的 NAME_MAX_LINES），超了直接砍掉后面的行
    const cut = lines.slice(0, Math.min(fit, 3));
    if (cut.length === Math.min(fit, 3) && px <= 9) {
      probe.remove();
      return { lines: cut, px, lineH };
    }
  }
  probe.remove();
  return { lines: [String(text || '')], px: 8, lineH: 11 };
}

/// 量一段文字在 tab 字号下的宽度（等价 Qt 的 QFontMetrics.horizontalAdvance）。
let __probe = null;
function textWidth(str, px) {
  if (!__probe) {
    __probe = document.createElement('span');
    __probe.style.cssText =
      'position:absolute;visibility:hidden;white-space:pre;left:-9999px;top:-9999px';
    document.body.appendChild(__probe);
  }
  __probe.style.fontSize = `${px || 12}px`;
  __probe.style.fontWeight = '400';
  __probe.textContent = String(str || '');
  return __probe.getBoundingClientRect().width;
}

/// 按宽度从尾部截断加省略号（照 Qt 的 elidedText ElideRight）。
function elideText(str, width) {
  const s = String(str || '');
  if (textWidth(s) <= width) return s;
  let out = '';
  for (const ch of s) {
    if (textWidth(out + ch + '…') > width) break;
    out += ch;
  }
  return out ? out + '…' : '…';
}

/// 页签：照 PyQt 版 `_layout_tabs()` ——
///   每个宽 = max(46, 文字宽 + 26)；总宽挤不下时每个 = max(34, 房间 // 页数) 并把字省略。
/// 原版没有「＋」按钮、也不画页码圆点（`dots.setVisible(False)`：分页顶上已经用 tab 表示了）。
function renderTabs() {
  const nav = $('tabs');
  nav.innerHTML = '';
  const titles = ST.titles;
  const count = Math.max(1, titles.length);
  const spacing = 4;
  const barW = nav.getBoundingClientRect().width || ST.layout.cols * ST.metrics.cellW;
  const room = Math.max(80, barW - spacing * (count - 1));
  const wants = titles.map((t) => Math.max(46, textWidth(t) + 26));
  const total = wants.reduce((a, b) => a + b, 0);
  const widths =
    total > room
      ? wants.map((w) => Math.min(w, Math.max(34, Math.floor(room / count))))
      : wants;
  titles.forEach((t, i) => {
    const el = document.createElement('div');
    el.className = 'tab' + (i === PAGE ? ' on' : '');
    el.style.width = `${widths[i]}px`;
    // Qt 那边 QSS 是 padding 0 2px，可用宽度就是 fixedWidth-4；省略阈值给 -8
    el.textContent = textWidth(t) > widths[i] - 8 ? elideText(t, widths[i] - 8) : t;
    el.dataset.index = i;
    el.title = t + '\n单击切页，双击改名，右键可新建标签页';
    el.addEventListener('mousedown', (ev) => tabPress(ev, el, i));
    el.ondblclick = () => beginTabRename(i, el);
    el.oncontextmenu = (ev) => {
      ev.preventDefault();
      pageMenu(ev, i);
    };
    nav.appendChild(el);
  });
}

/* 页签：按住左右拖换顺序（拖的是整页，页名跟着走）；双击在页签上直接改名 */
function tabPress(ev, el, index) {
  if (ev.button !== 0) return;
  ev.stopPropagation();      // 别让外层「按住卡片拖窗口」接走这一下
  // 上一下要是把 mouseup 丢了（被窗口拖动吃掉），那条蓝线会一直挂在标题栏上
  document.querySelectorAll('.tabMark').forEach((m) => m.remove());
  const st = { el, index, sx: ev.clientX, sy: ev.clientY, dragging: false, marker: null };
  const onMove = (e) => {
    if (!st.dragging) {
      if (Math.abs(e.clientX - st.sx) + Math.abs(e.clientY - st.sy) < 6) return;
      st.dragging = true;
      clearSel();
      const m = document.createElement('div');
      m.className = 'tabMark';
      $('tabs').appendChild(m);
      st.marker = m;
    }
    tabMark(st, e.clientX);
  };
  const onUp = (e) => {
    window.removeEventListener('mousemove', onMove);
    window.removeEventListener('mouseup', onUp);
    if (st.marker) st.marker.remove();
    if (st.dragging) {
      const to = tabDropIndex(e.clientX);
      const dst = to <= index ? to : to - 1;
      if (dst !== index) {
        invoke('move_page', { src: index, dst }).then((v) => {
          ST = v;
          PAGE = dst;
          render();
        });
      }
      return;
    }
    PAGE = index;
    render();
  };
  window.addEventListener('mousemove', onMove);
  window.addEventListener('mouseup', onUp);
}

function tabRects() {
  return Array.from(document.querySelectorAll('#tabs .tab:not(.add)')).map((t) => t.getBoundingClientRect());
}

function tabDropIndex(x) {
  const rects = tabRects();
  let index = 0;
  rects.forEach((r) => { if (x > r.left + r.width / 2) index += 1; });
  return index;
}

function tabMark(st, x) {
  const nav = $('tabs').getBoundingClientRect();
  const rects = tabRects();
  const to = tabDropIndex(x);
  let left;
  if (to < rects.length) left = rects[to].left - nav.left - 2;
  else if (rects.length) left = rects[rects.length - 1].right - nav.left + 1;
  else left = 0;
  st.marker.style.left = Math.max(0, left) + 'px';
  st.marker.style.top = '3px';
  st.marker.style.height = '20px';
}

function beginTabRename(index, el) {
  if (!el || el.querySelector('input')) return;
  const input = document.createElement('input');
  input.className = 'tabEdit';
  input.maxLength = 10;
  input.value = ST.titles[index] || '';
  el.textContent = '';
  el.appendChild(input);
  let done = false;
  const finish = async (commit) => {
    if (done) return;
    done = true;
    const value = input.value;
    if (commit) {
      ST = await invoke('rename_page', { index, name: value });
    }
    render();
    // 原版 `_end_title_edit` 的收尾：把焦点交回面板本身，别留在已经不存在的输入框上
    if (!document.querySelector('input.tabEdit')) {
      document.body.setAttribute('tabindex', '-1');
      document.body.focus();
      window.focus();
    }
  };
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); finish(true); }
    else if (e.key === 'Escape') { e.preventDefault(); finish(false); }
  });
  input.addEventListener('blur', () => finish(true));
  setTimeout(() => { input.focus(); input.select(); }, 0);
}

function makeCell(item, small) {
  const L = ST.layout;
  const el = document.createElement('div');
  el.className = 'cell' + (SEL.has(item.path) ? ' sel' : '') + (item.exists ? '' : ' missing');
  el.dataset.path = item.path;

  const pic = document.createElement('div');
  pic.className = 'pic';
  const todo = document.createElement('div');
  todo.className = 'todo';
  pic.appendChild(todo);
  el.appendChild(pic);

  if (!small) {
    const M = ST.metrics;
    const areaW = M.cellW - 6;
    const areaH = Math.max(10, M.cellH - (12 + L.iconSize + 4) - 3);
    const px0 = M.cellW >= 88 ? 11 : 10;
    const fit = fitLabel(item.name || '', areaW, areaH, px0);
    const label = document.createElement('div');
    label.className = 'label';
    label.style.setProperty('--labelPx', `${fit.px}px`);
    label.style.setProperty('--labelLine', `${fit.lineH}px`);
    fit.lines.slice(0, 3).forEach((ln) => {
      const row = document.createElement('i');
      row.textContent = ln;
      label.appendChild(row);
    });
    el.appendChild(label);
  }
  el.title = item.path;

  const icon = iconFromCustom(item.icon) || ICONS.get(item.path);
  if (icon) {
    const img = document.createElement('img');
    img.src = icon;
    img.style.width = '100%';
    img.style.height = '100%';
    pic.innerHTML = '';
    pic.appendChild(img);
  } else {
    loadIcon(item.path).then((url) => {
      if (url && el.isConnected) {
        const img = document.createElement('img');
        img.src = url;
        img.style.width = '100%';
        img.style.height = '100%';
        pic.innerHTML = '';
        pic.appendChild(img);
      }
    });
  }

  el.addEventListener('mousedown', (ev) => {
    if (ev.button === 0) cellPress(ev, el, item, small ? 'dock' : 'grid');
  });
  el.ondragstart = (ev) => ev.preventDefault();
  el.oncontextmenu = (ev) => {
    ev.preventDefault();
    if (!SEL.has(item.path)) selectOnly(item.path);
    cellMenu(ev, item, small);
  };
  return el;
}

/* --------------------------------------------- 选中 / 拖拽排序 / 框选
   原版（deskbook.py）：单击即开、按住拖就是排序、Ctrl+单击加选、空白处拖出框选、
   Delete 一起移出；页签按住左右拖换顺序、双击改页名。 */

function paintSel() {
  document.querySelectorAll('#grid .cell, #dock .cell').forEach((c) => {
    c.classList.toggle('sel', !!c.dataset.path && SEL.has(c.dataset.path));
  });
}

function selectOnly(path) {
  SEL.clear();
  if (path) SEL.add(path);
  paintSel();
}

function clearSel() {
  if (!SEL.size) return;
  SEL.clear();
  paintSel();
}

function selectAllOnPage() {
  SEL.clear();
  itemsOnPage().forEach((it) => SEL.add(it.path));
  paintSel();
}

async function deleteSelected() {
  const paths = Array.from(SEL);
  if (!paths.length) return;
  const ok = await ask({
    title: `把选中的 ${paths.length} 项移出？`,
    text: '在这里建的快捷方式会一起进回收站，原来的文件不动。',
    buttons: [
      { label: '移出', value: true, primary: true },
      { label: '算了', value: null },
    ],
  });
  if (!ok) return;
  SEL.clear();
  await removeItems(paths, true);
  toast(`移出去了 ${paths.length} 项`);
}

function stepPx() {
  const L = ST.layout;
  const M = ST.metrics;
  return { sx: M.cellW + L.gapX, sy: M.cellH + L.gapY, w: M.cellW, h: M.cellH };
}

function cloneGhost(el) {
  const r = el.getBoundingClientRect();
  const g = document.createElement('div');
  g.className = 'dragGhost';
  g.style.width = r.width + 'px';
  g.style.height = r.height + 'px';
  const img = el.querySelector('.pic img');
  g.innerHTML = `<div class="gpic">${img ? `<img src="${img.src}">` : ''}</div>` +
    `<div class="glabel">${(el.querySelector('.label') ? el.querySelector('.label').textContent : '')}</div>`;
  document.body.appendChild(g);
  return g;
}

function cellPress(ev, el, item, kind) {
  if (ev.button !== 0) return;
  const additive = ev.ctrlKey;
  if (additive) {
    if (SEL.has(item.path)) SEL.delete(item.path);
    else SEL.add(item.path);
  } else if (!SEL.has(item.path)) {
    SEL.clear();
    SEL.add(item.path);
  }
  paintSel();
  const st = {
    el, item, kind, additive,
    sx: ev.clientX, sy: ev.clientY,
    dragging: false, moved: 0, ghost: null, marker: null, drop: null,
  };
  const onMove = (e) => {
    st.moved = Math.abs(e.clientX - st.sx) + Math.abs(e.clientY - st.sy);
    if (!st.dragging) {
      if (st.moved < 7) return;
      st.dragging = true;
      dragBegin(st);
    }
    dragMove(st, e);
  };
  const onUp = (e) => {
    window.removeEventListener('mousemove', onMove);
    window.removeEventListener('mouseup', onUp);
    if (st.dragging) {
      dragDrop(st, e);
      return;
    }
    if (additive) return;             // Ctrl+单击只是加选，不开程序
    const now = Date.now();
    if (LAUNCH_GUARD.path === item.path && now - LAUNCH_GUARD.at < 400) return;
    LAUNCH_GUARD.path = item.path;
    LAUNCH_GUARD.at = now;
    clearSel();
    launch(item.path, false);
  };
  window.addEventListener('mousemove', onMove);
  window.addEventListener('mouseup', onUp);
}

function dragBegin(st) {
  st.ghost = cloneGhost(st.el);
  const m = document.createElement('div');
  m.className = 'dropMark';
  m.style.width = ST.metrics.cellW - 6 + 'px';
  m.style.height = ST.metrics.cellH - 6 + 'px';
  m.style.display = 'none';
  $('pageArea').appendChild(m);
  st.marker = m;
  st.el.style.opacity = '0.35';
}

function dockSlots() {
  const cells = Array.from(document.querySelectorAll('#dock .cell'));
  return cells.map((c) => c.getBoundingClientRect());
}

function dropTargetAt(e) {
  const grid = $('grid').getBoundingClientRect();
  const L = ST.layout;
  const M = ST.metrics;
  const { sx, sy } = stepPx();
  if (e.clientX >= grid.left && e.clientX <= grid.right && e.clientY >= grid.top && e.clientY <= grid.bottom) {
    const col = Math.max(0, Math.min(L.cols - 1, Math.floor((e.clientX - grid.left) / sx)));
    const row = Math.max(0, Math.min(L.rows - 1, Math.floor((e.clientY - grid.top) / sy)));
    return { target: 'grid', slot: row * L.cols + col, col, row };
  }
  const dockArea = $('dockArea').getBoundingClientRect();
  if (e.clientX >= dockArea.left && e.clientX <= dockArea.right &&
      e.clientY >= dockArea.top && e.clientY <= dockArea.bottom) {
    const rects = dockSlots();
    let index = 0;
    rects.forEach((r) => { if (e.clientX > r.left + r.width / 2) index += 1; });
    return { target: 'dock', slot: Math.min(index, rects.length) };
  }
  return null;
}

function dragMove(st, e) {
  if (!st.ghost) return;
  const r = st.ghost.getBoundingClientRect();
  st.ghost.style.left = e.clientX - r.width / 2 + 'px';
  st.ghost.style.top = e.clientY - r.height / 2 + 'px';
  const drop = dropTargetAt(e);
  st.drop = drop;
  const m = st.marker;
  if (!drop) {
    m.style.display = 'none';
    return;
  }
  const gridRect = $('grid').getBoundingClientRect();
  const { sx, sy, w, h } = stepPx();
  if (drop.target === 'grid') {
    m.style.display = 'block';
    m.style.left = gridRect.left - $('pageArea').getBoundingClientRect().left + drop.col * sx + 3 + 'px';
    m.style.top = gridRect.top - $('pageArea').getBoundingClientRect().top + drop.row * sy + 3 + 'px';
    m.style.width = w - 6 + 'px';
    m.style.height = h - 6 + 'px';
  } else {
    const rects = dockSlots();
    const host = $('dockArea').getBoundingClientRect();
    const base = $('pageArea').getBoundingClientRect();
    const side = ST.metrics.dockCell;
    let left;
    let top = host.top - base.top + 5;
    if (!rects.length) left = host.left + 5 - base.left;
    else if (drop.slot >= rects.length) left = rects[rects.length - 1].right - base.left + ST.layout.dockGap / 2;
    else left = rects[drop.slot].left - base.left;
    m.style.display = 'block';
    m.style.left = left + 'px';
    m.style.top = top + 'px';
    m.style.width = side - 6 + 'px';
    m.style.height = side - 6 + 'px';
  }
}

async function dragDrop(st, e) {
  if (st.ghost) st.ghost.remove();
  if (st.marker) st.marker.remove();
  st.el.style.opacity = '';
  const drop = dropTargetAt(e);
  if (!drop) return;
  try {
    ST = await invoke('drop_item', {
      path: st.item.path, target: drop.target, page: PAGE, slot: drop.slot,
    });
    render();
    await resize();
  } catch (err) {
    toast(String(err), 'warn');
    render();
  }
}

/* 空白处拖出框选；点一下空白 = 取消选择 */
function wireBand() {
  const area = $('pageArea');
  area.addEventListener('mousedown', (ev) => {
    if (ev.button !== 0) return;
    if (ev.target.closest('.cell')) return;
    if (!$('menu').classList.contains('hidden')) closeMenu();
    const base = area.getBoundingClientRect();
    const st = {
      ox: ev.clientX - base.left, oy: ev.clientY - base.top,
      cx: ev.clientX, cy: ev.clientY, additive: ev.ctrlKey, box: null,
    };
    const onMove = (e) => {
      if (!st.box) {
        if (Math.abs(e.clientX - st.cx) < 4 && Math.abs(e.clientY - st.cy) < 4) return;
        const b = document.createElement('div');
        b.className = 'band';
        area.appendChild(b);
        st.box = b;
      }
      const x = e.clientX - base.left;
      const y = e.clientY - base.top;
      st.box.style.left = Math.min(st.ox, x) + 'px';
      st.box.style.top = Math.min(st.oy, y) + 'px';
      st.box.style.width = Math.abs(x - st.ox) + 'px';
      st.box.style.height = Math.abs(y - st.oy) + 'px';
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      if (!st.box) {
        clearSel();
        return;
      }
      const b = st.box.getBoundingClientRect();
      st.box.remove();
      if (b.width < 4 && b.height < 4) {
        clearSel();
        return;
      }
      const picked = [];
      document.querySelectorAll('#grid .cell').forEach((c) => {
        const r = c.getBoundingClientRect();
        if (!(r.right < b.left || r.left > b.right || r.bottom < b.top || r.top > b.bottom)) {
          picked.push(c.dataset.path);
        }
      });
      if (!st.additive) SEL.clear();
      picked.forEach((p) => p && SEL.add(p));
      paintSel();
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  });
}

/* 自定义图标：先把文件按像素取成 data URL 塞进 CFGICONS，之后同步取用。
   还没取到就先返回 null，取到后一次性重画。 */
const CFGICONS = new Map(); // 图标文件路径 -> data URL
const CFGWAIT = new Set();  // 正在取的

function iconFromCustom(raw) {
  if (!raw || typeof raw !== 'string') return null;
  if (CFGICONS.has(raw)) return CFGICONS.get(raw);
  if (!CFGWAIT.has(raw) && !CFGICONS.has(raw)) {
    CFGWAIT.add(raw);
    invoke('icon_file', { path: raw, side: 96 })
      .then((url) => {
        CFGWAIT.delete(raw);
        CFGICONS.set(raw, url || null);
        if (typeof BOARD_INDEX !== 'undefined' && BOARD_INDEX !== null) bRender();
        else render();
      })
      .catch(() => {
        CFGWAIT.delete(raw);
        CFGICONS.set(raw, null);
      });
  }
  return null;
}

async function loadIcon(path) {
  if (ICONS.has(path)) return ICONS.get(path);
  try {
    const url = await invoke('item_icon', { path });
    if (url) {
      ICONS.set(path, url);
      return url;
    }
    ICONS.set(path, null);
  } catch (e) {
    ICONS.set(path, null);
  }
  return null;
}

function renderGrid() {
  const g = $('grid');
  g.innerHTML = '';
  itemsOnPage().forEach((it) => g.appendChild(makeCell(it, false)));
  g.oncontextmenu = (ev) => {
    if (ev.target === g) {
      ev.preventDefault();
      blankMenu(ev);
    }
  };
}

function renderDock() {
  const d = $('dock');
  d.innerHTML = '';
  ST.dock.forEach((it) => d.appendChild(makeCell(it, true)));
  d.oncontextmenu = (ev) => {
    ev.preventDefault();
    dockMenu(ev);
  };
}

/* ---------------------------------------------------------------- 尺寸 */

/// 窗口尺寸照 PyQt 版 `_calc_window_size()` 算，两边必须一模一样，
/// 否则卡片里会多出或差掉一截留白。
function panelSize() {
  const L = ST.layout;
  const M = ST.metrics;
  const pageW = L.cols * M.cellW + (L.cols - 1) * L.gapX;
  const pageH = L.rows * M.cellH + (L.rows - 1) * L.gapY;
  const dockH = M.dockCell + 10;
  const dockW = Math.max(pageW, L.cols * M.dockCell + Math.max(0, L.cols - 1) * L.dockGap);
  const headH = 26;
  // 原版 dots 永远隐藏 → 高度按 0 算，面板才和 PyQt 版一样高（534×294）
  const dotsH = 0;
  const blocks = 2 + (dotsH ? 1 : 0) + 1;
  const gaps = 8 * (blocks - 1);
  const contentW = Math.max(pageW, dockW, headH * 12);
  return {
    w: Math.round(24 + 2 + 28 + contentW),
    h: Math.round(24 + 2 + 20 + headH + gaps + pageH + dotsH + dockH),
  };
}

async function resize() {
  // 配置面板、齿轮浮层、帮助窗开着时，窗口尺寸由它们自己说了算，
  // 别被主面板的重画顺手缩回去（不然设置页会被裁成一小块）
  const sheetOn = !$('sheet').classList.contains('hidden');
  if (sheetOn || CFG_WIN_ON) return;
  const { w, h } = panelSize();
  await invoke('set_panel_size', { width: w, height: h });
}

/// 这块面板在当前屏幕里最多能摆几列几行：照原版 `_max_grid` 那套预算算，
/// 圆点那一行一直按占位算（宁可少一列，也别让面板顶出屏幕）。
function maxGrid() {
  const L = ST.layout;
  const icon = L.iconSize;
  const cellW = Math.max(icon + 44, 68);
  const cellH = icon + 46;
  const gx = Math.max(0, L.gapX);
  const gy = Math.max(0, L.gapY);
  const dockCell = L.dockIcon + 6;
  const dgx = Math.max(0, L.dockGap);
  const dockH = dockCell + 10;
  const marginX = 24 + 2 + 28;
  const marginY = 24 + 2 + 20 + 26 + 14 + dockH;
  const gaps = 8 * 3;
  const bw = (window.screen.availWidth || 1920) - marginX;
  const bh = (window.screen.availHeight || 1080) - marginY - gaps;
  const byCell = Math.floor((bw + gx) / (cellW + gx));
  const byDock = Math.floor((bw + dgx) / (dockCell + dgx));
  return {
    cols: Math.max(3, Math.min(byCell, byDock)),
    rows: Math.max(1, Math.floor((bh + gy) / (cellH + gy))),
  };
}

/* ------------------------------------------------ 拖左上 / 右上角改行列
   照 deskbook.py：卡片外 12 + 卡片内 14 那圈才是「摸着像边」的地方，所以热区
   22 厚、18 高、从角上往内 160 长；拖的时候浮出一圈虚线格子框（单独的小窗，
   鼠标能穿过去），松手才真的改行列——底边钉住往上长，抓哪头哪条竖边不动。 */

const CORNER = { side: 22, top: 18, arm: 160 };
let RES = null;

function cornerZone(x, y) {
  const w = window.innerWidth;
  const h = window.innerHeight;
  const arm = Math.min(CORNER.arm, Math.max(80, Math.floor(h / 3)));
  if (x <= CORNER.side && y <= arm) return 'left';
  if (x >= w - CORNER.side && y <= arm) return 'right';
  if (y <= CORNER.top && x <= arm) return 'left';
  if (y <= CORNER.top && x >= w - arm) return 'right';
  return null;
}

/* 预览框的颜色跟皮肤走：原版取 skin 里的 sel_border */
function accentRgb() {
  const raw = (SKINS[ST.layout.skin] || SKINS.dark).selBorder;
  const nums = String(raw).match(/[\d.]+/g) || ['110', '170', '250'];
  return 'rgb(' + nums.slice(0, 3).map((n) => Math.round(Number(n))).join(',') + ')';
}

/* 左上角是从右下往左上拉、右上角往右上拉，斜向正好相反（原版 SizeBDiag / SizeFDiag） */
function cornerCursor(side) {
  if (side === 'left') return 'nesw-resize';
  if (side === 'right') return 'nwse-resize';
  return '';
}

function wireCornerResize() {
  window.addEventListener('mousemove', (e) => {
    if (RES) return;
    document.body.style.cursor = cornerCursor(cornerZone(e.clientX, e.clientY));
  }, true);

  window.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    const zone = cornerZone(e.clientX, e.clientY);
    if (!zone) return;
    e.stopPropagation();
    e.preventDefault();
    clearSel();
    RES = {
      side: zone,
      x0: e.clientX,
      y0: e.clientY,
      cols: ST.layout.cols,
      rows: ST.layout.rows,
      colsTo: ST.layout.cols,
      rowsTo: ST.layout.rows,
    };
  }, true);

  window.addEventListener('mousemove', (e) => {
    if (!RES) return;
    const L = ST.layout;
    const M = ST.metrics;
    const stepX = Math.max(8, M.cellW + L.gapX);
    const stepY = Math.max(8, M.cellH + L.gapY);
    const mg = maxGrid();
    // 横：往「外侧」多列、往「内侧」少列；纵：往上多行、往下少行（面板贴屏幕下方，往上拖永远有地方）
    const dx = RES.side === 'left' ? -(e.clientX - RES.x0) : (e.clientX - RES.x0);
    const cols = Math.max(3, Math.min(mg.cols, RES.cols + Math.round(dx / stepX)));
    const rows = Math.max(1, Math.min(mg.rows, RES.rows - Math.round((e.clientY - RES.y0) / stepY)));
    if (cols === RES.colsTo && rows === RES.rowsTo) return;
    RES.colsTo = cols;
    RES.rowsTo = rows;
    invoke('grid_preview', { cols, rows, side: RES.side, color: accentRgb() }).catch(() => {});
  }, true);

  window.addEventListener('mouseup', async () => {
    if (!RES) return;
    const { side, cols, rows, colsTo, rowsTo } = RES;
    RES = null;
    document.body.style.cursor = '';
    try {
      if (colsTo !== cols || rowsTo !== rows) {
        await invoke('panel_apply_grid', { cols: colsTo, rows: rowsTo, side });
        ST = await invoke('panel_view');
        applySkin();
        render();
      } else {
        await invoke('grid_preview_hide');
      }
    } catch (err) {
      invoke('grid_preview_hide').catch(() => {});
      invoke('log_debug', { text: 'GRID ' + (err && err.message) }).catch(() => {});
    }
  }, true);
}

/* 窗口拖完、手停 500ms 才把位置写进配置（原版 `_save_pos_debounced`）。
   自测在跑时面板是挪到屏幕外测的，别把 -4000 记成用户的位置。 */
function wirePosSave() {
  let timer = null;
  try {
    const w = T.window.getCurrentWindow();
    w.onMoved(() => {
      if (INFO && INFO.uiTest) return;
      clearTimeout(timer);
      timer = setTimeout(() => invoke('panel_save_pos').catch(() => {}), 500);
    });
  } catch (e) {
    /* 老 WebView2 拿不到 onMoved 就算了，位置只是不记，不影响用 */
  }
}

/* ---------------------------------------------------------------- 动作 */

async function launch(path, admin) {
  const ok = await invoke('launch', { path, admin });
  if (!ok) toast(`打不开：${path}`, 'warn');
}

async function dropPaths(paths) {
  const mode = await ask({
    title: '怎么放进去？',
    text: '「复制」原件不动，只在这里留一个入口；「移动」会把它从原来的地方收进来。',
    buttons: [
      { label: '复制', value: 'copy', primary: true },
      { label: '移动', value: 'move' },
      { label: '算了', value: null },
    ],
  });
  if (!mode) return;
  ST = await invoke('add_paths', { paths, mode });
  render();
  const n = (ST.added || []).length;
  toast(n ? `放进来了 ${n} 个` : '这些已经在面板上了');
}

async function addByDialog(kind) {
  const paths = kind === 'folder' ? await invoke('pick_folder') : await invoke('pick_files');
  if (!paths || !paths.length) return;
  ST = await invoke('add_paths', { paths, mode: 'copy' });
  render();
  toast(`放进来了 ${(ST.added || []).length} 个`);
}

async function removeItems(paths, recycle) {
  ST = await invoke('remove_items', { paths, recycle });
  render();
  await resize();
}

function pageOf(path) {
  const it = ST.items.find((i) => i.path === path);
  return it && typeof it.page === 'number' ? it.page : 0;
}

/* 照原版 `flip`：翻页到头就绕回另一头（滚轮、左右上下方向键都走这条） */
function flipPages(delta) {
  if (!ST || ST.pages <= 1) return;
  const step = delta > 0 ? 1 : -1;
  PAGE = (PAGE + step + ST.pages) % ST.pages;
  render();
}

/* 照原版 _move_to_page：以这一项自己所在的页为准，后面没页就当场开一页 */
async function movePage(path, delta) {
  const here = pageOf(path);
  const target = here + delta;
  if (target < 0) {
    toast('已经是第 1 页了', 'warn');
    return;
  }
  while (ST.pages <= target) {
    ST = await invoke('add_page');
  }
  ST = await invoke('set_page', { path, page: target });
  PAGE = target;
  render();
  await resize();
  toast(`已移到「${ST.titles[target]}」`);
}

/* ---------------------------------------------------------------- 菜单 */

function closeMenu() {
  ['menu', 'menu2'].forEach((id) => {
    const el = $(id);
    el.classList.add('hidden');
    el.innerHTML = '';
  });
}

function closeSub() {
  const m = $('menu2');
  m.classList.add('hidden');
  m.innerHTML = '';
}

function fillMenu(el, entries) {
  el.innerHTML = '';
  entries.forEach((e) => {
    if (e.sep) {
      const s = document.createElement('div');
      s.className = 'sep';
      el.appendChild(s);
      return;
    }
    const mi = document.createElement('div');
    mi.className = 'mi' + (e.danger ? ' danger' : '') + (e.items ? ' sub' : '') + (e.head ? ' head' : '');
    mi.textContent = e.label;
    if (e.items) {
      mi.addEventListener('mouseenter', () => openSub(mi, e.items));
    } else if (e.fn) {
      mi.addEventListener('mouseenter', () => closeSub());
      mi.onclick = () => {
        closeMenu();
        e.fn();
      };
    }
    el.appendChild(mi);
  });
}

/* 原版 DESKTOP_VIRTUALS：右键「桌面图标」子菜单里能放回桌面的那四个 */
const DESK_VIRTUALS = [
  { clsid: '{20D04FE0-3AEA-1069-A2D8-08002B30309D}', name: '此电脑' },
  { clsid: '{645FF040-5081-101B-9F08-00AA002F954E}', name: '回收站' },
  { clsid: '{F02C1A0D-BE21-4350-88B0-7367FC96EF3C}', name: '网络' },
  { clsid: '{26EE0668-A00A-44D7-9371-BEB064C98683}', name: '控制面板' },
];

function openMenu(ev, entries) {
  closeSub();
  const m = $('menu');
  fillMenu(m, entries);
  m.classList.remove('hidden');
  const r = m.getBoundingClientRect();
  let x = ev.clientX;
  let y = ev.clientY;
  if (x + r.width > window.innerWidth) x = window.innerWidth - r.width - 6;
  if (y + r.height > window.innerHeight) y = window.innerHeight - r.height - 6;
  m.style.left = Math.max(4, x) + 'px';
  m.style.top = Math.max(4, y) + 'px';
}

/* 二级菜单：鼠标移到带「›」的那一行，就在它右边摊开（跟 QMenu 级联一个样） */
function openSub(anchorEl, entries) {
  const m = $('menu2');
  fillMenu(m, entries);
  m.classList.remove('hidden');
  const r = anchorEl.getBoundingClientRect();
  const w = m.getBoundingClientRect().width;
  let x = r.right - 3;
  if (x + w > window.innerWidth - 4) x = r.left - w + 3;
  m.style.left = Math.max(4, x) + 'px';
  m.style.top = Math.max(4, r.top) + 'px';
}

/* 条目右键：顺序与文案照原版 deskbook._cell_menu_widget */
async function cellMenu(ev, item, small) {
  const entries = [];
  const multi = SEL.size > 1;
  entries.push({ label: '打开', fn: () => launch(item.path, false) });
  // 这个条目自己登记的动词（回收站的「清空回收站」之类），原版紧跟在「打开」后面
  try {
    const verbs = await invoke('item_verbs', { path: item.path });
    verbs.forEach((v) => {
      entries.push({ label: v.label, fn: () => invoke('item_run_verb', { path: item.path, verb: v.verb }).then(() => afterShellVerb()) });
    });
  } catch (e) {
    /* 读注册表失败就当没有动词 */
  }
  entries.push({ label: '以管理员身份运行', fn: () => launch(item.path, true) });
  entries.push({ label: '打开所在位置', fn: () => invoke('reveal', { path: item.path }) });
  entries.push({ sep: true });
  entries.push({
    label: '改个名字',
    fn: async () => {
      const name = await prompt2('改个名字', item.name);
      if (name === null) return;
      ST = await invoke('rename_item', { path: item.path, name });
      render();
    },
  });
  entries.push({
    label: '换个图标…',
    fn: async () => {
      const got = await invoke('pick_icon');
      if (!got || !got.length) return;
      ST = await invoke('item_icon_set', { path: item.path, icon: got[0] });
      ICONS.clear();
      render();
    },
  });
  if (item.icon) {
    entries.push({
      label: '用回默认图标',
      fn: async () => {
        ST = await invoke('item_icon_set', { path: item.path, icon: '' });
        ICONS.clear();
        render();
      },
    });
  }
  if (small) {
    entries.push({
      label: '从下方移出',
      fn: async () => {
        ST = await invoke('item_dock', { path: item.path, on: false });
        render();
      },
    });
  } else {
    entries.push({
      label: '固定到下方',
      fn: async () => {
        ST = await invoke('item_dock', { path: item.path, on: true });
        render();
      },
    });
    // 文案跟着目标页的名字走：那页改过名，这里立刻显示新名字
    const here = pageOf(item.path);
    if (here > 0) entries.push({ label: `移到「${ST.titles[here - 1]}」`, fn: () => movePage(item.path, -1) });
    if (here + 1 < ST.pages) entries.push({ label: `移到「${ST.titles[here + 1]}」`, fn: () => movePage(item.path, 1) });
  }
  entries.push({
    label: '从面板移出',
    fn: async () => {
      const ok = await ask({
        title: '从面板移出？',
        text: '在这里建的快捷方式会一起进回收站，原来的文件不动。',
        buttons: [
          { label: '移出', value: true, primary: true },
          { label: '算了', value: null },
        ],
      });
      if (ok) {
        await removeItems([item.path], true);
        toast('移出去了');
      }
    },
  });
  if (multi) {
    entries.push({ sep: true });
    entries.push({ label: `把选中的 ${SEL.size} 项一起移出`, danger: true, fn: () => deleteSelected() });
  }
  entries.push({ sep: true });
  entries.push({
    label: '刷新列表',
    fn: async () => {
      ICONS.clear();
      ST = await invoke('panel_view');
      render();
    },
  });
  openMenu(ev, entries);
}

function pageMenu(ev, index) {
  openMenu(ev, [
    {
      label: '重命名这一页…',
      fn: async () => {
        const name = await prompt2('这页叫什么', ST.titles[index]);
        if (name === null) return;
        ST = await invoke('rename_page', { index, name });
        render();
      },
    },
    {
      label: '新建一页',
      fn: async () => {
        ST = await invoke('add_page');
        PAGE = ST.pages - 1;
        render();
        await resize();
      },
    },
    { sep: true },
    {
      label: '删除这一页',
      danger: true,
      fn: async () => {
        try {
          ST = await invoke('remove_page', { index });
          if (PAGE >= ST.pages) PAGE = ST.pages - 1;
          render();
          await resize();
          toast('这一页删了');
        } catch (e) {
          toast(String(e), 'warn');
        }
      },
    },
  ]);
}

function blankMenu(ev) {
  const entries = [];
  if (SEL.size) {
    entries.push({ label: '全选本页', fn: selectAllOnPage });
    entries.push({ label: `删除选中的 ${SEL.size} 项`, danger: true, fn: () => deleteSelected() });
    entries.push({ sep: true });
  }
  entries.push({
    label: '自动排序',
    items: [
      { label: '名称', fn: () => sortBy('name') },
      { label: '大小', fn: () => sortBy('size') },
      { label: '项目类型', fn: () => sortBy('type') },
      { label: '修改日期', fn: () => sortBy('date') },
    ],
  });
  const view = ST.layout.view;
  entries.push({
    label: '查看方式',
    items: [
      { label: (view === 'large' ? '✓ ' : '') + '大图标', fn: () => setView('large') },
      { label: (view === 'medium' ? '✓ ' : '') + '中等图标', fn: () => setView('medium') },
      { label: (view === 'small' ? '✓ ' : '') + '小图标', fn: () => setView('small') },
      { sep: true },
      {
        label: (ST.layout.autoArrange ? '✓ ' : '') + '自动排列图标',
        fn: () => toggleFlag('auto_arrange', !ST.layout.autoArrange),
      },
      {
        label: (ST.layout.alignGrid ? '✓ ' : '') + '将图标与网格对齐',
        fn: () => toggleFlag('align_grid', !ST.layout.alignGrid),
      },
    ],
  });
  entries.push({ sep: true });
  entries.push({ label: '重命名本页…', fn: () => renamePageDialog(PAGE) });
  entries.push({
    label: '刷新列表',
    fn: async () => {
      ICONS.clear();
      ST = await invoke('panel_view');
      render();
    },
  });
  entries.push({ sep: true });
  entries.push({ label: '从桌面挑几个…', fn: () => invoke('pick_open').catch(() => {}) });
  entries.push({ label: '添加程序…', fn: () => addByDialog('file') });
  entries.push({ label: '添加文件夹…', fn: () => addByDialog('folder') });
  // 原版这两项紧跟「添加文件夹…」：打开桌面文件夹，以及把拖走/收起过的桌面图标放回去
  entries.push({ label: '打开桌面文件夹', fn: () => invoke('open_desktop').catch(() => {}) });
  entries.push({
    label: '桌面图标',
    items: [
      ...DESK_VIRTUALS.map((v) => ({
        label: `放回桌面：${v.name}`,
        fn: () => invoke('desk_icon_set', { clsid: v.clsid, visible: true }).catch(() => {}),
      })),
      { sep: true },
      {
        label: '把四个都放回桌面',
        fn: () => {
          DESK_VIRTUALS.forEach((v) => {
            invoke('desk_icon_set', { clsid: v.clsid, visible: true }).catch(() => {});
          });
        },
      },
    ],
  });
  entries.push({ sep: true });
  // 原版：有「移出过」的东西时才给这一项
  if (ST.hiddenCount > 0) {
    entries.push({
      label: '把移出的都放回来',
      fn: async () => {
        try {
          const n = await invoke('restore_hidden', { page: PAGE });
          ICONS.clear();
          ST = await invoke('panel_view');
          render();
          await resize();
          toast(n ? `放回来 ${n} 个` : '没有能放回来的');
        } catch (e) {
          toast(String(e), 'warn');
        }
      },
    });
  }
  entries.push({ sep: true });
  entries.push({
    label: '清理 shortcuts 里没用的快捷方式',
    fn: async () => {
      try {
        const n = await invoke('sweep_shortcuts');
        ST = await invoke('panel_view');
        render();
        toast(n ? `清掉 ${n} 个没人用的快捷方式（都在回收站）` : 'shortcuts 里没有多余的快捷方式');
      } catch (e) {
        toast(String(e), 'warn');
      }
    },
  });
  entries.push({ sep: true });
  entries.push({ label: '配置…', fn: () => invoke('cfg_open', { top: 0 }).catch(() => {}) });
  openMenu(ev, entries);
}

async function sortBy(key) {
  ST = await invoke('sort_items', { key });
  PAGE = 0;
  render();
  const names = { name: '名称', size: '大小', type: '类型', date: '修改日期' };
  toast(`按${names[key] || key}排好了`);
}

async function setView(key) {
  ST = await invoke('set_layout', { key: 'view', value: key });
  render();
  await resize();
}

async function toggleFlag(key, value) {
  ST = await invoke('set_flag', { key, value });
  render();
}

async function renamePageDialog(index) {
  const name = await prompt2('这页叫什么', ST.titles[index]);
  if (name === null) return;
  ST = await invoke('rename_page', { index, name });
  render();
}

function dockMenu(ev) {
  openMenu(ev, [
    { label: '添加文件…', fn: () => addByDialog('file') },
    { label: '添加文件夹…', fn: () => addByDialog('folder') },
    { sep: true },
    { label: '配置…', fn: openSheet },
  ]);
}

/* ---------------------------------------------------------------- 弹窗 */

function ask({ title, text, buttons }) {
  return new Promise((resolve) => {
    const box = $('modal');
    // 卡片开着的时候别因为面板失焦就把面板收掉
    invoke('panel_hold', { on: true }).catch(() => {});
    $('modalTitle').textContent = title;
    $('modalText').textContent = text || '';
    const row = $('modalBtns');
    row.innerHTML = '';
    buttons.forEach((b) => {
      const el = document.createElement('button');
      el.className = 'btn' + (b.primary ? ' primary' : '');
      el.textContent = b.label;
      el.onclick = () => {
        box.classList.add('hidden');
        if ($('sheet').classList.contains('hidden')) {
          invoke('panel_hold', { on: false }).catch(() => {});
        }
        resolve(b.value);
      };
      row.appendChild(el);
    });
    box.classList.remove('hidden');
  });
}

function prompt2(title, value) {
  return new Promise((resolve) => {
    const box = $('modal');
    $('modalTitle').textContent = title;
    const body = $('modalText');
    body.innerHTML = '';
    const input = document.createElement('textarea');
    input.rows = 3;
    input.value = value || '';
    input.style.cssText =
      'width:100%;height:68px;padding:6px 9px;border-radius:8px;border:1px solid var(--menuBorder);' +
      'background:var(--editBg);color:var(--menuFg);font-size:12px;outline:none;resize:none;' +
      'line-height:1.5;font-family:inherit;box-sizing:border-box';
    body.appendChild(input);
    const row = $('modalBtns');
    row.innerHTML = '';
    let done = false;
    const finish = (val) => {
      if (done) return;
      done = true;
      box.onkeydown = null;
      box.classList.add('hidden');
      resolve(val);
    };
    const ok = document.createElement('button');
    ok.className = 'btn primary';
    ok.textContent = '确定';
    ok.onclick = () => finish(input.value.trim());
    const no = document.createElement('button');
    no.className = 'btn';
    no.textContent = '算了';
    no.onclick = () => finish(null);
    row.appendChild(ok);
    row.appendChild(no);
    box.classList.remove('hidden');
    // 多行输入：Enter 就是换行，不再抢；提交用 Ctrl+Enter 或点「确定」，Esc 取消。
    // 输入法组合态（isComposing / keyCode 229）先放过，免得把半截拼音提交上去。
    box.onkeydown = (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault(); e.stopPropagation(); finish(input.value.trim());
      } else if (e.key === 'Escape') {
        e.preventDefault(); e.stopPropagation(); finish(null);
      }
    };
    setTimeout(() => { input.focus(); input.select(); }, 0);
  });
}

/* 原版 _pick_from_desktop：「从桌面挑几个」是个独立的 QDialog（420x460），比面板本身还高。
   塞进面板 webview 里只能跟着面板 411 高、列表被挤成一条缝，所以单开一个原生窗口（label=pick）。 */
async function pickBoot() {
  document.body.classList.add('pick-mode');
  try {
    const st = await invoke('panel_view');
    const skin = (st && st.layout && st.layout.skin) || 'dark';
    document.documentElement.dataset.skin = skin;
    document.documentElement.style.colorScheme = skin;
  } catch (e) {
    /* 取不到皮肤就按默认来 */
  }

  async function paint() {
    let items = [];
    try {
      items = await invoke('desktop_candidates');
    } catch (e) {
      items = [];
    }
    document.body.innerHTML = '';
    const card = document.createElement('div');
    card.className = 'pickCard';
    const tip = document.createElement('div');
    tip.className = 'pickTip';
    tip.textContent = items.length
      ? '想加的打勾，勾几个就加几个，顺序按你现在看到的排。最上面四个是桌面上的「此电脑 / 回收站 / 网络 / 控制面板」，从桌面拖不进来时在这里勾就行。'
      : '桌面上的东西都已经在面板上了。';
    card.appendChild(tip);

    const tools = document.createElement('div');
    tools.className = 'pickTools';
    const list = document.createElement('div');
    list.className = 'pickList';
    const boxes = [];
    items.forEach((it) => {
      const row = document.createElement('label');
      row.className = 'pickRow';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      const name = document.createElement('span');
      name.className = 'pickName';
      name.textContent = it.label || it.path;
      row.title = it.shell ? '桌面上的系统图标' : it.path;
      row.appendChild(cb);
      row.appendChild(name);
      list.appendChild(row);
      boxes.push(cb);
    });
    let ok;
    const mkBtn = (text, fn) => {
      const b = document.createElement('button');
      b.className = 'btn';
      b.textContent = text;
      b.onclick = fn;
      tools.appendChild(b);
      return b;
    };
    mkBtn('全选', () => boxes.forEach((b) => (b.checked = true)));
    mkBtn('全不选', () => boxes.forEach((b) => (b.checked = false)));
    card.appendChild(tools);
    card.appendChild(list);

    const foot = document.createElement('div');
    foot.className = 'pickBtns';
    ok = document.createElement('button');
    ok.className = 'btn primary';
    ok.textContent = '确定';
    ok.onclick = async () => {
      const picked = items.filter((_, i) => boxes[i].checked).map((it) => it.path);
      if (!picked.length) {
        invoke('pick_close').catch(() => {});
        return;
      }
      try {
        await invoke('pick_commit', { paths: picked });
      } catch (e) {
        invoke('log_debug', { text: 'pick_commit ' + e }).catch(() => {});
      }
    };
    const no = document.createElement('button');
    no.className = 'btn';
    no.textContent = '算了';
    no.onclick = () => invoke('pick_close').catch(() => {});
    foot.appendChild(ok);
    foot.appendChild(no);
    card.appendChild(foot);
    document.body.appendChild(card);
    document.onkeydown = (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === 'Enter') {
        e.preventDefault();
        ok.click();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        no.click();
      }
    };
  }

  await T.event.listen('open-pick', () => {
    paint().catch(() => {});
  });
  await paint();
}

function toast(text, kind) {
  const el = document.createElement('div');
  el.className = 'toast' + (kind === 'warn' ? ' warn' : '');
  el.innerHTML = `<span class="k">Jeily</span>${text}`;
  $('toasts').appendChild(el);
  setTimeout(() => {
    el.style.transition = 'opacity .3s';
    el.style.opacity = '0';
    setTimeout(() => el.remove(), 320);
  }, 2600);
}

/* ---------------------------------------------------------------- 齿轮的外观浮层
   照 deskbook._settings_menu_widget：皮肤 / 透明度 / 格子 / 图标 / 小箭头 / 列距 / 行距 / 底排；
   右上角「程序配置」开「捷易理 · 配置」。 */

function gmIds() {
  return {
    opacity: ['gmOpacity', 'gmOpacityVal', 'opacity', 100, '%'],
    icon: ['gmIcon', 'gmIconVal', 'icon_size', 1, ' px'],
    gapX: ['gmGapX', 'gmGapXVal', 'gap_x', 1, ' px'],
    gapY: ['gmGapY', 'gmGapYVal', 'gap_y', 1, ' px'],
    dockIcon: ['gmDockIcon', 'gmDockIconVal', 'dock_icon', 1, ' px'],
    dockGap: ['gmDockGap', 'gmDockGapVal', 'dock_gap', 1, ' px'],
  };
}

function gmFill() {
  const L = ST.layout;
  const m = {
    gmOpacity: [Math.round(L.opacity * 100), '%'],
    gmIcon: [L.iconSize, ' px'],
    gmGapX: [L.gapX, ' px'],
    gmGapY: [L.gapY, ' px'],
    gmDockIcon: [L.dockIcon, ' px'],
    gmDockGap: [L.dockGap, ' px'],
  };
  Object.entries(m).forEach(([id, [val, unit]]) => {
    const input = $(id);
    if (input) input.value = val;
    const out = $(id + 'Val');
    if (out) out.textContent = val + (unit === '%' ? '%' : unit);
  });
  // 格子数的上下限跟着屏幕算（原版 cols_spin 是 setRange(3, max_cols)）
  const mg = maxGrid();
  const ci = $('gmCols');
  const ri = $('gmRows');
  if (ci) {
    ci.min = 3;
    ci.max = mg.cols;
    ci.value = Math.min(L.cols, mg.cols);
  }
  if (ri) {
    ri.min = 1;
    ri.max = mg.rows;
    ri.value = Math.min(L.rows, mg.rows);
  }
  $('gmNoArrow').checked = !!L.noArrow;
  document.querySelectorAll('.gmSkin').forEach((b) => {
    b.classList.toggle('on', b.dataset.skin === L.skin);
  });
}

async function gmApply(key, value) {
  ST = await invoke('set_layout', { key, value });
  applySkin();
  // 浮层是独立小窗，自己这边没有网格；主面板与板子由 layout-changed 事件跟着重画
  if ($('grid')) {
    render();
    await resize();
  }
}

async function openGearMenu() {
  // 原版 `_open_settings`：菜单左上角 = 齿轮按钮左下角往下 4px（`gear_btn.mapToGlobal(QPoint(0, h+4))`）
  const el = $('btnGear');
  const r = el ? el.getBoundingClientRect() : { left: 0, bottom: 28 };
  const ax = Math.round(r.left);
  const ay = Math.round(r.bottom + 4);
  invoke('log_debug', { text: 'GEARRECT ' + JSON.stringify({ left: r.left, bottom: r.bottom, ax, ay }) }).catch(() => {});
  await invoke('open_gear', { ax, ay });
}

/* 浮层窗口是常驻复用的：每次弹出前按主面板的最新皮肤/数值重画一遍，
   否则面板换了皮肤、改过格子，浮层还停在第一次打开时那套样子 */
window.gearRefresh = async () => {
  if (!document.body.classList.contains('gear-mode')) return;
  ST = await invoke('panel_view');
  applySkin();
  gmFill();
  await gmFit();
};

/* 浮层按内容撑高：原版 QMenu 是 setDefaultWidget + adjustSize，量出来 350×302 */
async function gmFit() {
  const m = $('gearMenu');
  if (!m || m.classList.contains('hidden')) return;
  // 窗口比内容矮时 getBoundingClientRect 只能量到窗口那块，scrollHeight 才是内容真高
  const rectH = Math.ceil(m.getBoundingClientRect().height);
  const scrollH = Math.ceil(m.scrollHeight);
  const rows = [...m.querySelectorAll('.gmRow')].map((r) => Math.round(r.getBoundingClientRect().height));
  invoke('log_debug', { text: 'GMFIT rect=' + rectH + ' scroll=' + scrollH + ' rows=' + rows.join(',') }).catch(() => {});
  const h = Math.max(rectH, scrollH);
  if (h < 60) return;
  await invoke('gear_fit', { height: h });
}

function closeGearMenu() {
  $('gearMenu').classList.add('hidden');
}

/* 浮层窗口（?gear=1）自己的一套启动 */
async function gearBoot() {
  document.body.classList.add('gear-mode');
  const menu = $('gearMenu');
  document.body.appendChild(menu);   // 挪出 #panel，免得跟着被藏
  ST = await invoke('panel_view');
  applySkin();
  menu.classList.remove('hidden');
  gmFill();
  wireGearMenu();
  // 内容摆好了再按真实高度把窗口收一收（原版 adjustSize 的效果）
  await gmFit();
}

function wireGearMenu() {
  const bindSlider = (id, key, scale) => {
    const input = $(id);
    const out = $(id + 'Val');
    const unit = id === 'gmOpacity' ? '%' : ' px';
    input.oninput = () => {
      out.textContent = input.value + unit;
    };
    input.onchange = async () => {
      const v = scale ? Number(input.value) / scale : Number(input.value);
      await gmApply(key, v);
      gmFill();
    };
  };
  bindSlider('gmOpacity', 'opacity', 100);
  bindSlider('gmIcon', 'icon_size');
  bindSlider('gmGapX', 'gap_x');
  bindSlider('gmGapY', 'gap_y');
  bindSlider('gmDockIcon', 'dock_icon');
  bindSlider('gmDockGap', 'dock_gap');

  document.querySelectorAll('.gmStep').forEach((b) => {
    b.onclick = () => {
      const input = $(b.dataset.for);
      const v = Number(input.value) + Number(b.dataset.step);
      input.value = Math.max(Number(input.min), Math.min(Number(input.max), v));
      input.onchange();
    };
  });

  document.querySelectorAll('.gmSkin').forEach((b) => {
    b.onclick = async () => {
      await gmApply('skin', b.dataset.skin);
      gmFill();
    };
  });

  $('gmNoArrow').onchange = async (e) => {
    await gmApply('no_arrow', e.target.checked);
    gmFill();
  };

  const onGrid = async () => {
    const mg = maxGrid();
    const cols = Math.max(3, Math.min(mg.cols, Number($('gmCols').value) || 3));
    const rows = Math.max(1, Math.min(mg.rows, Number($('gmRows').value) || 1));
    await gmApply('cols', cols);
    await gmApply('rows', rows);
    gmFill();
  };
  $('gmCols').onchange = onGrid;
  $('gmRows').onchange = onGrid;

  $('gmCfg').onclick = () => {
    invoke('gear_cfg');
  };

  // 只有主面板内的浮层才靠"点外面收起"；独立浮层窗口由失焦自动收
  if (!document.body.classList.contains('gear-mode')) {
    window.addEventListener('mousedown', (e) => {
      const menu = $('gearMenu');
      if (menu.classList.contains('hidden')) return;
      if (menu.contains(e.target) || e.target === $('btnGear')) return;
      closeGearMenu();
    });
  }
}

/* ---------------------------------------------------------------- 拖动无边框窗口
   标题行 / 标题栏按住就能拖。不用 Tauri 的 data-tauri-drag-region（那条路要 ACL 里的
   allow-start-dragging，还得靠注入脚本，一不满足就静悄悄不灵），改走 Rust 的 drag_self：
   跟普通 Win32 程序一样 ReleaseCapture + WM_NCLBUTTONDOWN(HTCAPTION)。
   点在按钮/输入框上不拖（那些要能点）。 */
const DRAG_SKIP = 'button,input,select,textarea,a,label,[contenteditable="true"]';

/* 「按住这里拖窗口」的排除清单（照原版 DeskBook.eventFilter / desktwin.mousePressEvent 分区）：
   分页标签、网格区（框选）、分页圆点、底排图标、板子网格（框选）、菜单和各种浮层，其余空白都能拖。 */
const WIN_DRAG_SKIP = [
  DRAG_SKIP,
  '.tab', '.tabMark',
  '#pageArea', '#grid', '#dots',
  '#dock', '.cell',
  '#boardGrid', '.bcell',
  '#menu', '#menu2', '#gearMenu', '#modal', '#sheet', '#gridPreview', '#toasts', '.helpWrap',
].join(',');

function wireDrag(el, extraSkip) {
  if (!el || el.__dragWired) return;
  el.__dragWired = true;
  el.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    if (e.target.closest(extraSkip || WIN_DRAG_SKIP)) return;
    invoke('drag_self').catch(() => {});
  });
}

/* ---------------------------------------------------------------- 配置面板
   布局照 prefs.py：标题行（标题 + 版本 + ?）/ 上方一排 tab（任务栏按钮 + 每块桌面窗口 + ＋添加）/
   内容（任务栏那页左边 rail、右边设置；每块板一页设置）/ 底部「取消」「确定」。
   每个字段的名字与说明文字都照原程序的 _setting(...) 抄。 */

let CFG_TOP = 0;          // 0 = 任务栏按钮那页；1.. = 第几块桌面窗口
let CFG_PIN = 0;          // 任务栏按钮那页左 rail 选中的是第几枚
let CFG_SNAP = null;      // 打开时的快照，点「取消」按它回滚
let CFG_WIN_ON = false;   // 配置面板开着时窗口被撑大，关掉要缩回去

const PLACES = [
  ['', '不在任务栏显示'],
  ['tray_left', '固定在任务栏图标左侧'],
  ['start_right', '开始按钮右侧（Windows 默认）'],
  ['start11_right', '开始按钮右侧（Start11）'],
  ['right', '任务栏右侧'],
];

function cfgSnapOf(v) {
  return {
    title: v.title, cols: v.cols, rows: v.rows, icon: v.icon,
    gapX: v.gapX, gapY: v.gapY, opacity: v.opacity,
    titleBar: v.titleBar, locked: v.locked,
  };
}

async function cfgBoards() {
  const raw = await invoke('cfg_raw', { key: 'windows' });
  const n = Array.isArray(raw) ? raw.length : 0;
  const out = [];
  for (let i = 0; i < n; i++) out.push(await invoke('board_view', { index: i }));
  return out;
}

/* 「?」使用说明：正文照 helpdoc.py 的八节抄，配色跟当前皮肤走 */
function helpSections() {
  return [
    ['一分钟上手', [
      '启动后只在右下角留一个托盘图标，不弹窗、不占屏幕。',
      '按 <k>Ctrl+Alt+D</k>（可在配置里改），或者单击托盘图标，面板弹出；再按一次收起。',
      '把桌面上的快捷方式、程序、文件夹、文档直接拖进面板或板子，松手时问一句「复制 / 移动」，按需要选一个即可。',
      '托盘右键第一项「配置…」（或在面板里点右上角 ⚙ → 最右「程序配置」）打开配置面板，'
      + '改快捷键、任务栏小方块、每块板的样子。',
    ]],
    ['面板', [
      '点面板<b>外面</b>任意处就自动收起，不用去找关闭按钮；点面板里面不会收。',
      '图标<b>单击即开</b>，不用双击；空白处按住拖动是框选，<k>Ctrl+单击</k> 是加选/取消（不会打开）。',
      '按住某一格拖动可以换位置；拖标题栏、卡片边距或底排空白处是整块移动面板。',
      '想改行列：把鼠标放到<b>左上角 / 右上角</b>那条边（变成斜向双箭头），拖动时只浮出一圈虚线的「N 列 × M 行」，松手才真的变大变小。行列上限跟着屏幕算，不会拖出屏幕。',
      '双击图标上的名字可以改名，名字太长会折成多行并自动缩小，不会切字。',
      '底排是常驻栏，最多放「列数」个，多出来的自动进上面的网格；页数按图标数量自己长。',
      '全屏游戏、看片、放映 PPT 的时候面板会自动藏起来，退出全屏自己回来。',
      '卡片底色是当场抓屏做的毛玻璃；抓不到（远程桌面、纯色壁纸）就退回纯渐变，不影响使用。',
    ]],
    ['桌面窗口（板子）', [
      '配置面板上方最右「＋ 添加桌面窗口」就能在桌面上放一块空白板，最多 6 块，每块板在配置里占一个 tab，板子改了名字 tab 也跟着改。',
      '拖整块：按<b>标题栏、标题字，或板子最外那圈边距</b>拖；空着的地方拖是框选，不会带着板子跑。',
      '改行列：拖<b>四个角</b>。拖左上角保右下角、拖右下角保左上角，列和行能一起改。',
      '板子上空白处框选可以一次选多格；选了两格以上右键就换成批量菜单。',
      '板子菜单（标题栏 / 标题字 / 空白处右键都一样）：添加文件…、添加文件夹…、这个窗口的设置…、藏起标题栏、固定位置（钉住）、删除这个桌面窗口。',
      '钉住以后板子拖不动、也改不了大小，拖东西进去<b>照样收</b>；不会再描任何蓝框。',
      '设置页里能改：窗口名字、显示标题栏、固定位置、图标大小、每行几格（最多 30）、能放几行（最多 20）、列距、行距、透明度（0%～100%）、里面的东西清单、删除这块。',
      '透明度只让<b>底子</b>变透，图标和名字始终实的；拉到 0% 也还能点、能拖东西进去。',
      '格子不够时往里拖会<b>自动加行</b>（行满再加列），不会出现「拖进去看不见」；真塞满 600 格才会提示这块板满了。',
    ]],
    ['任务栏按钮与快捷键', [
      '任务栏上那枚小方块，是主按钮；还能再加最多 5 个副本，每枚都能单独设快捷键、位置、大小、左右微调、图标，互不干扰。',
      '位置四档：固定在任务栏图标左侧、开始按钮右侧（Windows 默认）、开始按钮右侧（Start11）、任务栏右侧（贴托盘左边，不挡时间）。下拉一选，任务栏上立刻摆过去预览。',
      '大小可以勾「自动」跟着任务栏高矮走，也能自己拖；「左右微调」−200～+200，默认居中，只挪这一枚。',
      '图标默认是内置的「方块 + 闪电」，也能挑自己的 .ico / .png，会等比缩放居中、不拉伸；选完会拷进程序目录，原图删了也不影响。',
      '快捷键：点进那个框直接按组合键（只按 Ctrl / Alt / Shift 不会打断录入）；<k>Delete</k> 清空表示这一枚不占快捷键，<k>Esc</k> 退出不改。',
      '每一枚点开的面板都会摆在这一枚的正上方，不会跑到别的屏幕角落。',
      '副本还各有<b>自己的一块面板</b>：图标、分页、页名、底排、皮肤/透明度/行列/图标大小全是独立的，点哪一枚开的就是哪一块；'
      + '里面的快捷方式也存在它自己的 <code>shortcuts\\副本N</code> 里，不跟主面板混在一起。'
      + '删掉一枚副本时，它那块面板的配置和那个目录会一起丢进回收站（能捞回）。',
    ]],
    ['拖进来的东西去哪了', [
      '松手后先问一句「复制」还是「移动」，点菜单外面或按 Esc 就是不放进来了。',
      '选<b>复制</b>：只记路径，原件原地不动。',
      '选<b>移动</b>：原件搬进程序目录（快捷方式进 shortcuts，板子里的进 board），并且记住它原来在哪。'
      + '删掉这块板、或者把某一格「从窗口移出」时，当初移动进来的会<b>自动搬回原位置</b>；原位置又有同名东西就换个名放旁边，绝不覆盖。',
      '快捷方式的图标按它<b>指向的目标</b>取，并且不带左上角那个小箭头；快捷方式自己写死了图标就用它自己那张'
      + '（Chrome / Edge「创建快捷方式」出来的网页应用就是这种）；网址快捷方式（<code>.url</code>，Steam 游戏那种）按它自己写的图标取；'
      + '指向的是<b>文件夹</b>时，按那个文件夹 <code>desktop.ini</code> 里登记的图标取，跟资源管理器里看到的一样。目标被删了就显示成白纸，重新指一下即可。',
      '从面板「移出」的条目，如果它的 <code>.lnk</code> 是当初自动建在 <code>shortcuts</code>（副本是 <code>shortcuts\\副本N</code>）里的，'
      + '那份快捷方式也会跟着丢进回收站，不会留在目录里越攒越多；还被别的面板/板子用着的不动。',
      '想拿回去：把这一格<b>拖出面板</b>，拖到桌面或任何文件夹都行，面板里这一格随之撤掉；当初是「移动」搬进来的，右键还有「还回原来的位置」。',
      '同一路径只留一份，重复拖不会出两份。',
    ]],
    ['配置面板怎么用', [
      '最上面一排圆角 tab：「任务栏按钮」加每块板各一格，最右是「＋ 添加桌面窗口」。',
      '改哪一项，桌面上的面板 / 板子 / 任务栏小方块<b>立刻就变</b>（即时预览）；点「确定」才保存，点「取消」全部摆回原样。',
      '从某块板的 ⚙ 或右键「这个窗口的设置…」打开时，配置面板会摆到<b>屏幕正中</b>；从托盘打开就摆在鼠标所在屏幕正中。',
      '右上角这个「?」（或按 <k>F1</k>）随时能翻出这一页说明。',
    ]],
    ['开机自启与配置放哪', [
      '开机自启跟原版一样交给 <code>JeilyService</code> 系统服务：LocalSystem 常驻，每 5 秒看一眼当前登录会话里有没有 <code>Jeily.exe</code>，没有就把面板拉起来——开机即起，被管家杀掉也能自己回来。',
      '勾上/取消托盘菜单里的「开机自启（系统服务）」会弹一次 UAC（装服务要管理员）。从面板点「退出」时服务在同一开机周期内不会把你再拉起来。',
      '所有配置都放在程序目录里的 <code>deskbook.dat</code>（就是 Jeily.exe 所在的那个文件夹），是<b>加密</b>的，记事本打开只会看到乱码；旁边还有一份同名的 .bak 备份。',
      '程序目录写不进去（例如装在 Program Files 又没给权限）会自动退回 <code>%APPDATA%\\Jeily</code>。',
      '升级、搬机器只要把整个程序目录带走，配置和搬进来的东西都还在。',
    ]],
    ['常见问题', [
      '<b>板子拖不进东西？</b>先看是不是钉住了——钉住只拦「拖着板子跑」，不拦拖入；如果是格子满了，会自动加行，加到 30×20 还满才会提示。',
      '<b>图标变成白纸？</b>快捷方式指向的目标被删/改名了，重新拖一份即可。',
      '<b>任务栏那枚位置偏了？</b>用「左右微调」往反方向拉一点，负数是往左。',
      '<b>快捷键没反应？</b>多半被别的程序占了，配置面板里换一组，被占用时右下角会弹提示。',
      '<b>点了任务栏那枚没反应？</b>看它的「显示/隐藏快捷键」是不是空的、以及「在任务栏上显示」是不是选了「不在任务栏显示」。',
    ]],
  ];
}

function helpCardElement(onClose) {
  const accent = (SKINS[ST.skin] && SKINS[ST.skin].accent) || '#4C8DFF';
  const card = cfgEl('div', 'helpCard');

  // 头部：logo + 名字。程序里别的地方一律用英文名 Jeily，只有这一页写中文名「捷易理」
  const hero = cfgEl('div', 'helpHero');
  // 无边框窗口没有系统标题栏：整条头部当拖动区（点住 logo / 名字 / 版本胶囊都能拖）
  hero.setAttribute('data-tauri-drag-region', '');
  const logo = document.createElement('img');
  logo.className = 'helpLogo';
  logo.src = 'logo.png';
  logo.alt = 'Jeily';
  logo.draggable = false;
  logo.setAttribute('data-tauri-drag-region', '');
  hero.appendChild(logo);
  const heroText = cfgEl('div', 'helpHeroText');
  heroText.setAttribute('data-tauri-drag-region', '');
  const nameEl = cfgEl('div', 'helpName', '捷易理');
  nameEl.setAttribute('data-tauri-drag-region', '');
  heroText.appendChild(nameEl);
  const subEl = cfgEl('div', 'helpSub', 'Jeily · 桌面启动面板');
  subEl.setAttribute('data-tauri-drag-region', '');
  heroText.appendChild(subEl);
  const chips = cfgEl('div', 'helpChips');
  chips.setAttribute('data-tauri-drag-region', '');
  const verText = (INFO && INFO.versionText) || (ST && ST.versionText) || '';
  const chip1 = cfgEl('span', 'helpChip', verText);
  chip1.setAttribute('data-tauri-drag-region', '');
  chips.appendChild(chip1);
  const chip2 = cfgEl('span', 'helpChip', 'Windows · Tauri 2');
  chip2.setAttribute('data-tauri-drag-region', '');
  chips.appendChild(chip2);
  heroText.appendChild(chips);
  hero.appendChild(heroText);
  card.appendChild(hero);

  const body = cfgEl('div', 'helpBody');

  // 开场白单独一块（浅底卡片），先把「这是什么」说清楚，再往下分节
  const intro = cfgEl('div', 'helpIntro');
  intro.innerHTML =
    'Jeily（捷易理）是一个常驻托盘的<b>桌面启动面板</b>：把最常用的快捷方式收进一块面板，'
    + '再在桌面上留几块<b>桌面窗口</b>（板子），开关都在一两下鼠标之内，桌面本身不用堆满图标。';
  body.appendChild(intro);
  const intro2 = cfgEl('div', 'helpIntro sub');
  intro2.innerHTML =
    '这个程序是为了<b>复刻「小 Q 书桌」</b>而开发的：桌面图标面板、底下的常驻栏、一按就开合的用法都照着它做；'
    + '分页、任务栏小方块、配置面板是后来自己补的。';
  body.appendChild(intro2);

  helpSections().forEach(([head, items], si) => {
    const sec = cfgEl('div', 'helpSec');
    const h = cfgEl('div', 'helpSecHead');
    const num = cfgEl('span', 'helpNum', String(si + 1));
    num.style.background = accent;
    h.appendChild(num);
    h.appendChild(document.createTextNode(head));
    sec.appendChild(h);
    items.forEach((it) => {
      const p = cfgEl('div', 'helpP');
      // 只认我们自己写进去的 <b> <k> <code>，其余一律按文字显示
      p.innerHTML = it.replace(/<k>/g, '<span class="helpK" style="color:' + accent + '">')
        .replace(/<\/k>/g, '</span>');
      sec.appendChild(p);
    });
    body.appendChild(sec);
  });

  card.appendChild(body);

  const foot = cfgEl('div', 'helpFoot');
  foot.appendChild(cfgEl('div', 'helpVer',
    '当前版本 ' + verText + '　　这份说明跟着程序走；看完按 Esc 或点「知道了」关闭。'));
  const close = cfgEl('button', 'cfgBtn primary', '知道了');
  close.style.cssText = 'min-width:92px;height:32px;flex:0 0 auto';
  close.onclick = onClose;
  foot.appendChild(close);
  card.appendChild(foot);
  return card;
}

/* 主面板里点「?」：开说明窗口（跟原程序一样是另开的对话框） */
function showHelp() {
  if (HELP_MODE) return;
  invoke('open_help').catch(() => showHelpOverlay());
}

/* 开不了独立窗口时的兜底：在主面板里叠一张卡片 */
function showHelpOverlay() {
  const wrap = cfgEl('div', 'helpWrap');
  const close = () => {
    if (wrap.parentNode) document.body.removeChild(wrap);
    invoke('panel_hold', { on: $('sheet') && !$('sheet').classList.contains('hidden') }).catch(() => {});
  };
  wrap.appendChild(helpCardElement(close));
  wrap.onclick = (e) => {
    if (e.target === wrap) close();
  };
  document.body.appendChild(wrap);
  invoke('panel_hold', { on: true }).catch(() => {});
}

/* 说明窗口自己的一套启动（label = help） */
async function helpBoot() {
  document.body.classList.add('help-mode');
  ST = await invoke('panel_view');
  applySkin();
  INFO = await invoke('app_info');
  // 关窗一律走后端 help_close：前端直接 getCurrentWindow().hide() 在这台机器上
  // 有时静默不生效（点了「知道了」窗口纹丝不动），所以只当兜底
  const closeMe = () => {
    invoke('help_close').catch(() => {
      try {
        window.__TAURI__.window.getCurrentWindow().hide();
      } catch (e) { /* 忽略 */ }
    });
  };
  const card = helpCardElement(closeMe);
  card.classList.add('helpCardFull');
  // 直接上内联样式：.helpCard 那套「680px 浮层卡」的尺寸在独立窗口里跟 CSS 层叠打架，
  // 内联优先级最高，窗户多大卡片就多大
  card.style.cssText = 'position:fixed;left:0;top:0;width:100vw;height:100vh;'
    + 'max-width:none;max-height:none;margin:0;box-sizing:border-box;';
  document.body.appendChild(card);
  window.addEventListener('keydown', (e) => {
    if (e.isComposing) return;
    if (e.key === 'Escape') closeMe();
  });
}

function cfgEl(tag, cls, text) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text != null) el.textContent = text;
  return el;
}

/* 一行设置：左标签 132、右控件；说明落在右列下一行。
   说明元素挂在 box.hintEl 上 —— 有些设置项（在任务栏上显示）要随选项改那一行字。
   给了第 5 个参数 parent 时，这一项不进 page 而是装成 `.cfgCell` 塞进那个容器
   （「桌面窗口」页把六条滑块排成三行两列就靠这个）。 */
function cfgSetting(page, title, ctrl, hint, parent) {
  const row = cfgEl('div', 'cfgRow');
  row.appendChild(cfgEl('label', 'cfgField', title));
  const box = cfgEl('div', 'cfgCtrl');
  box.appendChild(ctrl);
  row.appendChild(box);
  let holder = page;
  if (parent) {
    holder = cfgEl('div', 'cfgCell');
    holder.appendChild(row);
  } else {
    page.appendChild(row);
  }
  if (hint) {
    const h = cfgEl('div', 'cfgHint', hint);
    holder.appendChild(h);
    box.hintEl = h;
  }
  if (parent) parent.appendChild(holder);
  return box;
}

/* 滑块 + 右边数值（原版 300 宽 + 72 数值；opts.steps 时两边各加一颗 − / +） */
function cfgSlider(page, title, hint, min, max, value, unit, onPick, opts) {
  opts = opts || {};
  const wrap = cfgEl('div', 'cfgCtrl');
  const input = cfgEl('input', opts.wide ? 'cfgRange cfgRangeWide' : 'cfgRange');
  input.type = 'range';
  input.min = min;
  input.max = max;
  input.step = 1;
  input.value = value;
  const fmt = (v) => (unit ? v + unit : String(v));
  const val = cfgEl('span', 'cfgVal', fmt(value));
  input.oninput = () => { val.textContent = fmt(input.value); };
  input.onchange = () => onPick(Number(input.value));
  const stepBy = (d) => {
    const v = Math.max(min, Math.min(max, Number(input.value) + d));
    input.value = v;
    val.textContent = fmt(v);
    onPick(v);
  };
  if (opts.steps) {
    const minus = cfgEl('button', 'cfgStep', '−');
    minus.onclick = () => stepBy(-1);
    wrap.appendChild(minus);
  }
  // 原版左右微调那只滑块是 TicksBelow + interval 200 → 滑槽下面有三道小刻度（-200 / 0 / +200）
  if (opts.ticks) {
    const box = cfgEl('div', 'cfgRangeBox ticks');
    box.appendChild(input);
    wrap.appendChild(box);
  } else {
    wrap.appendChild(input);
  }
  if (opts.steps) {
    const plus = cfgEl('button', 'cfgStep', '+');
    plus.onclick = () => stepBy(1);
    wrap.appendChild(plus);
  }
  wrap.appendChild(val);
  if (opts.tail) wrap.appendChild(opts.tail);
  cfgSetting(page, title, wrap, hint, opts.parent);
  return { input, val };
}

async function cfgSetBoard(index, key, value) {
  const v = await invoke('board_set', { index, key, value });
  return v;
}

function renderCfgWin(board, index) {
  const page = cfgEl('div', 'cfgPage');

  // 窗口名字
  const name = cfgEl('input', 'cfgInput');
  name.type = 'text';
  name.maxLength = 24;
  name.placeholder = '这块板叫什么（比如：工作）';
  name.value = board.title || '';
  name.onchange = async () => {
    const t = name.value.trim();
    if (!t) return;
    await cfgSetBoard(index, 'title', t);
    openSheet(CFG_TOP);
  };
  cfgSetting(page, '窗口名字', name,
    '只用在这块板的标题栏上，跟面板、别的桌面窗口不串。');

  // 标题栏与位置
  const checks = cfgEl('div', 'cfgChecks');
  const mkCheck = (text, on, key) => {
    const lb = cfgEl('label', 'cfgCheck');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = !!on;
    cb.onchange = () => cfgSetBoard(index, key, cb.checked);
    lb.appendChild(cb);
    lb.appendChild(document.createTextNode(text));
    checks.appendChild(lb);
  };
  mkCheck('显示标题栏', board.titleBar, 'title_bar');
  mkCheck('固定位置（拖不动）', board.locked, 'locked');
  cfgSetting(page, '标题栏与位置', checks,
    '藏起标题栏就只剩一块板（右键空白处能叫回来）；勾「固定位置」就拖不走。');

  // 六条滑块排成三行两列（图标大小/每行几格、能放几行/列距、行距/透明度），
  // 免得一页被拉得老长要滚半天
  const grid = cfgEl('div', 'cfgGrid');
  page.appendChild(grid);
  const g = { wide: true, parent: grid };

  cfgSlider(grid, '图标大小', '拖一下，板子里的图标跟着变大变小。',
    28, 96, board.icon, ' px', (v) => cfgSetBoard(index, 'icon', v), g);

  cfgSlider(grid, '每行几格', '格子多板子就宽；一般 3～5 格，最多 30 格。',
    1, 30, board.cols, ' 格', (v) => cfgSetBoard(index, 'cols', v), g);

  cfgSlider(grid, '能放几行', '只影响板子高度；最多 20 行，满了往里拖会自动往后挤。',
    1, 20, board.rows, ' 行', (v) => cfgSetBoard(index, 'rows', v), g);

  cfgSlider(grid, '列距', '左右两格之间空多少；拉小点格子挨得紧。',
    0, 30, board.gapX, ' px', (v) => cfgSetBoard(index, 'gap_x', v), g);

  cfgSlider(grid, '行距', '上下两行之间空多少；改了板子尺寸立刻跟着变。',
    0, 30, board.gapY, ' px', (v) => cfgSetBoard(index, 'gap_y', v), g);

  cfgSlider(grid, '透明度',
    '只让底子变透，图标和名字始终是实的；拉到 0%（只剩图标和名字）也照样能点、能拖东西。',
    0, 100, Math.round(Number(board.opacity) * 100), '%',
    (v) => cfgSetBoard(index, 'opacity', v / 100), g);

  // 里面的东西：列表 112 高 + 四个按钮
  const holder = cfgEl('div', 'cfgCtrlWrap');
  holder.style.cssText = 'flex:1 1 auto;min-width:0;display:flex;flex-direction:column';
  const list = cfgEl('div', 'cfgList');
  const selected = new Set();
  (board.items || []).forEach((it) => {
    const line = cfgEl('div', 'cfgListItem', it.name + '    ' + it.path);
    line.dataset.path = it.path;
    line.onclick = (e) => {
      if (e.ctrlKey || e.metaKey || e.shiftKey) {
        if (selected.has(it.path)) {
          selected.delete(it.path);
          line.classList.remove('on');
        } else {
          selected.add(it.path);
          line.classList.add('on');
        }
      } else {
        const on = !line.classList.contains('on');
        list.querySelectorAll('.cfgListItem.on').forEach((el) => el.classList.remove('on'));
        selected.clear();
        if (on) {
          selected.add(it.path);
          line.classList.add('on');
        }
      }
    };
    line.ondblclick = () => invoke('reveal', { path: it.path });
    list.appendChild(line);
  });
  holder.appendChild(list);

  const picks = cfgEl('div', 'cfgPicks');
  const pickBtn = (text, fn) => {
    const b = cfgEl('button', 'cfgBtn', text);
    b.style.height = '28px';
    b.onclick = fn;
    picks.appendChild(b);
  };
  pickBtn('添加文件…', async () => {
    const paths = await invoke('pick_files');
    if (!paths || !paths.length) return;
    await invoke('board_add', { index, paths, mode: 'copy' });
    openSheet(CFG_TOP);
  });
  pickBtn('添加文件夹…', async () => {
    const paths = await invoke('pick_folder');
    if (!paths || !paths.length) return;
    await invoke('board_add', { index, paths, mode: 'copy' });
    openSheet(CFG_TOP);
  });
  pickBtn('打开所在位置', () => {
    const first = [...selected][0] || (board.items || [])[0];
    if (!first) return;
    invoke('reveal', { path: first.path });
  });
  pickBtn('移出选中', async () => {
    const paths = [...selected];
    if (!paths.length) return;
    await invoke('board_remove', { index, paths });
    openSheet(CFG_TOP);
  });
  holder.appendChild(picks);
  cfgSetting(page, '里面的东西', holder,
    '也可以直接在桌面那块板上把快捷方式、文件夹拖进去；图标一律不带小箭头。');

  // 不要了
  const delWrap = cfgEl('div', 'cfgCtrl');
  const del = cfgEl('button', 'cfgBtn danger', '删除这个桌面窗口');
  del.onclick = async () => {
    const ok = await ask({
      title: '删掉这块板？',
      text: '删掉只影响这块板，它里面的东西还在原来的位置，没动过。',
      buttons: [
        { label: '删掉', value: true, primary: true },
        { label: '算了', value: null },
      ],
    });
    if (!ok) return;
    await invoke('board_delete', { index });
    CFG_TOP = 0;
    CFG_SNAP = null;
    openSheet(0);
  };
  delWrap.appendChild(del);
  cfgSetting(page, '不要了', delWrap,
    '删掉只影响这块板，它里面的东西还在原来的位置，没动过。');

  return page;
}

function renderCfgPins(pv) {
  const pins = (pv && pv.pins) || [];
  const labels = (pv && pv.labels) || ['主按钮'];
  const places = ((pv && pv.places) || PLACES.map(([key, label]) => ({ key, label })));
  if (CFG_PIN >= pins.length) CFG_PIN = 0;
  const idx = Math.max(0, Math.min(CFG_PIN, pins.length - 1));
  const pin = pins[idx] || { place: '', size: 0, offset: 0, icon: '', icon_dir: '', hotkey: '' };
  const wrap = cfgEl('div', 'cfgPins');

  // 左 rail：任务栏按钮清单（主按钮 + 每枚副本各一行）
  const rail = cfgEl('div', 'cfgRail');
  rail.appendChild(cfgEl('div', 'cfgRailHead', '任务栏按钮'));
  const tabs = cfgEl('div', 'cfgRailTabs');
  pins.forEach((p, i) => {
    const b = cfgEl('button', 'cfgRailTab' + (i === idx ? ' on' : ''), labels[i] || ('副本 ' + i));
    b.onclick = () => {
      CFG_PIN = i;
      openSheet(0);
    };
    if (!p.place) b.classList.add('off');
    tabs.appendChild(b);
  });
  rail.appendChild(tabs);
  rail.appendChild(cfgEl('div', 'cfgRailNote',
    '每一枚都能单独设快捷键、位置、大小、图标，最多 6 枚。\n'
    + '副本还各有自己的一块面板：图标、分页、底排、外观都独立，'
    + '快捷方式存在 shortcuts\\副本N 里，跟主面板互不干扰。'));

  const addCopy = cfgEl('button', 'cfgBtn', '＋ 创建副本');
  addCopy.style.marginTop = 'auto';
  addCopy.disabled = pins.length >= (pv.maxPins || 6);
  addCopy.onclick = async () => {
    if (pins.length >= (pv.maxPins || 6)) return;
    const out = await invoke('pin_copy_add');
    CFG_SNAP = null;
    CFG_PIN = out.index || pins.length;
    toast('已创建副本，它有自己的一块面板（在面板上右键能切过去）', 'ok');
  };
  const delCopy = cfgEl('button', 'cfgBtn', '删除副本');
  delCopy.disabled = idx === 0;
  delCopy.onclick = async () => {
    if (idx === 0) return;
    const ok = await ask({
      title: '删掉这枚副本？',
      text: '这枚副本的那块面板，和 shortcuts\\副本N 里它的副本文件，会一起进回收站；后面的副本往前挪一位。',
      buttons: [
        { label: '删掉', value: true, primary: true },
        { label: '算了', value: null },
      ],
    });
    if (!ok) return;
    const out = await invoke('pin_copy_del', { index: idx });
    CFG_SNAP = null;
    CFG_PIN = out.index || 0;
  };
  rail.appendChild(addCopy);
  rail.appendChild(delCopy);
  // 原版 rail 最下面那行「主按钮 1 枚 + 副本 N/6」
  const railHint = cfgEl('div', 'cfgRailNote');
  railHint.style.textAlign = 'center';
  railHint.textContent = `主按钮 1 枚 + 副本 ${Math.max(0, pins.length - 1)}/${(pv.maxPins || 6) - 1}`;
  rail.appendChild(railHint);
  wrap.appendChild(rail);

  // 右边设置
  const page = cfgEl('div', 'cfgPage');
  const setPin = (key, value) => invoke('pin_set', { index: idx, key, value }).catch(() => {});

  // 显示/隐藏快捷键
  const hotRow = cfgEl('div', 'cfgCtrl');
  const hot = cfgEl('input', 'cfgInput');
  // 照 prefs.py 的 HotkeyButton：260×28
  hot.style.width = '260px';
  hot.style.height = '28px';
  hot.value = pin.hotkey || '';
  hot.placeholder = '点这里按组合键';
  hot.readOnly = true;
  hot.onkeydown = (e) => {
    if (e.key === 'Delete' || e.key === 'Backspace') {
      hot.value = '';
      e.preventDefault();
      return;
    }
    const mods = [];
    if (e.ctrlKey) mods.push('Ctrl');
    if (e.altKey) mods.push('Alt');
    if (e.shiftKey) mods.push('Shift');
    if (e.metaKey) mods.push('Win');
    const key = e.key;
    if (['Control', 'Alt', 'Shift', 'Meta'].includes(key)) return;
    if (!mods.length) return;
    const k = key.length === 1 ? key.toUpperCase() : key;
    hot.value = mods.join('+') + '+' + k;
    e.preventDefault();
  };
  const clearHot = cfgEl('button', 'cfgBtn', '清除');
  clearHot.style.width = '72px';
  clearHot.onclick = () => {
    hot.value = '';
    setPin('hotkey', '');
  };
  hot.onchange = () => setPin('hotkey', hot.value);
  hotRow.appendChild(hot);
  hotRow.appendChild(clearHot);
  cfgSetting(page, '显示/隐藏快捷键', hotRow,
    '点按钮后直接按组合键，Delete 清空表示这枚不用快捷键；每一枚的键各管各的，点「确定」后生效。');

  // 在任务栏上显示
  const sel = cfgEl('select', 'cfgSelect');
  places.forEach((p) => {
    const o = document.createElement('option');
    o.value = p.key;
    o.textContent = p.label;
    sel.appendChild(o);
  });
  sel.value = pin.place || '';
  // 说明文字跟着选项走（照 prefs.py `_update_place_hint`）
  const PLACE_HINTS = {
    '': '不占任务栏位置，只能用托盘图标或快捷键开合。',
    tray_left: '贴在那排已固定应用图标（星标、浏览器、微信那一排）的左边。',
    start_right: '紧贴 Windows 默认开始按钮右边。',
    start11_right: '紧贴 Start11 开始按钮右边；没装 Start11 时按默认开始按钮算。',
    right: '贴右端、落在时钟左边的空白处，不会挡住时间。',
  };
  const placeHint = () => {
    const key = sel.value || '';
    let text = '点一下开合面板。位置：' + (PLACE_HINTS[key] || '');
    if (key) text += '选完立刻在任务栏上预览，点「确定」才保存。';
    return text;
  };
  sel.onchange = () => {
    setPin('place', sel.value);
    if (hint2 && hint2.hintEl) hint2.hintEl.textContent = placeHint();
  };
  const hint2 = cfgSetting(page, '在任务栏上显示', sel, placeHint());

  // 任务栏图标大小（上限跟着真实任务栏算，照 prefs.py：auto*1.3 夹在 24..72，最小 28）
  const AUTO_SIZE = Number(pv.autoSize) || 40;
  const MAX_SIZE = Number(pv.maxSize) || Math.max(28, Math.min(72, Math.round(AUTO_SIZE * 1.3)));
  const sizeRow = cfgEl('div', 'cfgCtrl');
  const autoLb = cfgEl('label', 'cfgCheck');
  const auto = document.createElement('input');
  auto.type = 'checkbox';
  auto.checked = !Number(pin.size);
  const size = document.createElement('input');
  size.className = 'cfgRange';
  size.type = 'range';
  size.min = 20;
  size.max = MAX_SIZE;
  size.value = Math.max(20, Math.min(Number(pin.size) || AUTO_SIZE, MAX_SIZE));
  size.disabled = auto.checked;
  // 原版数值列：勾了「自动」就写「自动」，否则「N px」（数值右对齐，带空格）
  const sizeLabel = (v) => (auto.checked ? '自动' : `${v} px`);
  const sizeVal = cfgEl('span', 'cfgVal', sizeLabel(size.value));
  auto.onchange = () => {
    size.disabled = auto.checked;
    sizeVal.textContent = sizeLabel(size.value);
    setPin('size', auto.checked ? 0 : Number(size.value));
  };
  autoLb.appendChild(auto);
  autoLb.appendChild(document.createTextNode('自动'));
  sizeRow.appendChild(autoLb);
  size.oninput = () => (sizeVal.textContent = sizeLabel(size.value));
  size.onchange = () => {
    auto.checked = false;
    sizeVal.textContent = sizeLabel(size.value);
    setPin('size', Number(size.value));
  };
  // 原版这两颗「小 1px / 大 1px」的小方按钮
  const sizeNudge = (d) => {
    const v = Math.max(20, Math.min(MAX_SIZE, Number(size.value) + d));
    size.value = v;
    auto.checked = false;
    size.disabled = false;
    sizeVal.textContent = sizeLabel(v);
    setPin('size', v);
  };
  const sizeMinus = cfgEl('button', 'cfgStep', '−');
  sizeMinus.onclick = () => sizeNudge(-1);
  sizeRow.appendChild(sizeMinus);
  sizeRow.appendChild(size);
  const sizePlus = cfgEl('button', 'cfgStep', '+');
  sizePlus.onclick = () => sizeNudge(1);
  sizeRow.appendChild(sizePlus);
  sizeRow.appendChild(sizeVal);
  cfgSetting(page, '任务栏图标大小', sizeRow,
    `「自动」跟着任务栏高矮走；取消勾选就能自己拖，最大 ${MAX_SIZE} px。`);

  // 左右微调
  const offRow = cfgEl('div', 'cfgCtrl');
  const off = document.createElement('input');
  off.className = 'cfgRange';
  off.type = 'range';
  off.min = -200;
  off.max = 200;
  off.value = Number(pin.offset) || 0;
  // 原版数值列：0 写「居中」，正数「+N px」，负数「-N px」（照 prefs.py `_update_labels`）
  const offLabel = (v) => {
    const n = Number(v) || 0;
    if (!n) return '居中';
    return n > 0 ? `+${n} px` : `${n} px`;
  };
  const offVal = cfgEl('span', 'cfgVal', offLabel(off.value));
  off.oninput = () => (offVal.textContent = offLabel(off.value));
  off.onchange = () => setPin('offset', Number(off.value));
  const zero = cfgEl('button', 'cfgBtn', '归零');
  zero.style.height = '28px';
  zero.onclick = () => {
    off.value = 0;
    offVal.textContent = offLabel(0);
    setPin('offset', 0);
  };
  // 原版 TicksBelow：滑槽下面三道刻度 -200 / 0 / +200
  const offBox = cfgEl('div', 'cfgRangeBox ticks');
  offBox.appendChild(off);
  offRow.appendChild(offBox);
  offRow.appendChild(offVal);
  offRow.appendChild(zero);
  // 原版这两颗「左移 1px / 右移 1px」的小方按钮（在滑块两边）
  const offNudge = (d) => {
    const v = Math.max(-200, Math.min(200, Number(off.value) + d));
    off.value = v;
    offVal.textContent = offLabel(v);
    setPin('offset', v);
  };
  const offMinus = cfgEl('button', 'cfgStep', '−');
  offMinus.onclick = () => offNudge(-1);
  const offPlus = cfgEl('button', 'cfgStep', '+');
  offPlus.onclick = () => offNudge(1);
  offRow.insertBefore(offMinus, offBox);
  offRow.insertBefore(offPlus, offVal);
  cfgSetting(page, '左右微调', offRow,
    '默认居中，左右各能拖 200px；负数往左、正数往右，只挪这一枚。');

  // 任务栏图标
  const iconRow = cfgEl('div', 'cfgCtrl');
  const swatch = cfgEl('div', 'cfgSwatch');
  swatch.style.cssText = 'width:38px;height:38px;border:1px solid var(--menuBorder);'
    + 'border-radius:10px;display:flex;align-items:center;justify-content:center;overflow:hidden';
  const paintIcon = async () => {
    swatch.innerHTML = '';
    // 没挑过图标也要画出内置那枚「方块 + 闪电」标（原版这一格一直是有图的）
    const url = await invoke('pin_icon_preview', { icon: pin.icon || '', side: 34 }).catch(() => null);
    if (!url) return;
    const img = document.createElement('img');
    img.src = url;
    img.style.cssText = 'max-width:34px;max-height:34px;object-fit:contain';
    swatch.appendChild(img);
  };
  paintIcon();
  const pickIcon = cfgEl('button', 'cfgBtn', '选图标…');
  pickIcon.onclick = async () => {
    const paths = await invoke('pick_icon');
    if (!paths || !paths.length) return;
    // 挑进来的图先拷进程序目录，原图删了也不影响
    const kept = await invoke('pin_icon_store', { path: paths[0] });
    pin.icon = (kept && kept.icon) || '';
    pin.icon_dir = (kept && kept.dir) || '';
    await setPin('icon', pin.icon);
    await setPin('icon_dir', pin.icon_dir);
    paintIcon();
    paintIconLbl();
  };
  const resetIcon = cfgEl('button', 'cfgBtn', '用默认');
  resetIcon.onclick = async () => {
    pin.icon = '';
    await setPin('icon', '');
    paintIcon();
    paintIconLbl();
  };
  // 原版那行状态字：「内置默认」/ 文件名（超 20 字截断）/ 文件没了
  const iconLbl = cfgEl('span', 'cfgHint', '');
  iconLbl.style.cssText = 'margin:0 0 0 4px;font-size:12px;color:var(--hint)';
  const paintIconLbl = () => {
    const p = (pin.icon || '').trim();
    if (!p) {
      iconLbl.textContent = '内置默认';
      resetIcon.disabled = true;
      return;
    }
    resetIcon.disabled = false;
    const name = p.split(/[\\/]/).pop() || p;
    iconLbl.textContent = name.length <= 20 ? name : (name.slice(0, 18) + '…');
  };
  paintIconLbl();
  iconRow.appendChild(swatch);
  iconRow.appendChild(pickIcon);
  iconRow.appendChild(resetIcon);
  iconRow.appendChild(iconLbl);
  cfgSetting(page, '任务栏图标', iconRow,
    '默认是内置的「方块 + 闪电」标；也能挑自己的 .ico / .png，等比缩放居中，不会拉伸变形。');

  // 资源管理器右键菜单
  const shellRow = cfgEl('div', 'cfgCtrl');
  const shellBtn = cfgEl('button', 'cfgBtn', '创建右键菜单');
  const shellLbl = cfgEl('span', 'cfgHint', '读一下…');
  shellLbl.style.cssText = 'margin:0;font-size:12px;color:var(--hint)';
  const paintShell = (on) => {
    shellLbl.textContent = on
      ? '已装好：右键文件或文件夹就能看到那两行'
      : '没装：现在右键菜单里没有 Jeily';
    shellBtn.textContent = on ? '移除右键菜单' : '创建右键菜单';
  };
  invoke('shell_menu_state').then((s) => paintShell(s && s.installed)).catch(() => paintShell(false));
  shellBtn.onclick = async () => {
    const cur = await invoke('shell_menu_state').catch(() => ({ installed: false }));
    const out = await invoke('shell_menu_toggle', { on: !(cur && cur.installed) });
    paintShell(out && out.installed);
    toast(out && out.installed ? '右键菜单已装好' : '右键菜单已撤掉', 'ok');
  };
  shellRow.appendChild(shellBtn);
  shellRow.appendChild(shellLbl);
  cfgSetting(page, '资源管理器右键菜单', shellRow,
    '点一下就装好：在文件 / 文件夹上右键会多出「复制到 Jeily ▸ 页名」「移动到 Jeily ▸ 页名」'
    + '两行，可以一次选多个一起送进去；子菜单里的页名跟面板标签页同步，不想用了再点一次就撤掉。');

  wrap.appendChild(page);
  return wrap;
}

/* 同一时刻只允许一份渲染在跑：以前托盘、齿轮、板子齿轮会同时把 open-cfg 送进来，
   三个 openSheet 并发（每个都先清空再 await 取数据，最后一个 append 完才发现前面又清过），
   结果同一个「任务栏按钮」页被叠着画了三遍、滚动条长得离谱。
   这里用序号串行：后来的把前面的作废，页面永远只有最新那一次画出来的那一份。 */
let SHEET_SEQ = 0;

async function openSheet(top) {
  if (top === undefined) top = CFG_TOP;
  const seq = ++SHEET_SEQ;
  // 配置面板是模态的（原版是 QDialog）：开着的时候点面板外面不许把面板收掉，
  // 否则挑图标 / 挑文件那一步一点就整个没了
  if (!CFG_MODE) invoke('panel_hold', { on: true }).catch(() => {});
  CFG_TOP = top;
  const boards = await cfgBoards();
  if (seq !== SHEET_SEQ) return;
  if (CFG_TOP > boards.length) CFG_TOP = 0;
  if (!CFG_SNAP) {
    const pv = await invoke('pins_view');
    if (seq !== SHEET_SEQ) return;
    CFG_SNAP = {
      boards: boards.map(cfgSnapOf),
      pins: (pv && pv.pins) || [],
      layout: JSON.parse(JSON.stringify(ST.layout)),
    };
  }

  $('sheetVer').textContent =
    (INFO && INFO.versionText) || ST.versionText || `${ST.version}（${ST.build}）`;

  // 上方一排 tab
  const bar = $('cfgTabs');
  bar.innerHTML = '';
  const addTab = (text, on, fn, width) => {
    const b = cfgEl('button', 'cfgTab' + (on ? ' on' : ''), text);
    if (width) b.style.maxWidth = width + 'px';
    b.onclick = fn;
    bar.appendChild(b);
  };
  addTab('任务栏按钮', CFG_TOP === 0, () => openSheet(0));
  boards.forEach((b, i) => {
    addTab(b.title || ('桌面窗口 ' + (i + 1)), CFG_TOP === i + 1, () => openSheet(i + 1));
  });
  const addWin = cfgEl('button', 'cfgAdd', '＋ 添加桌面窗口');
  addWin.disabled = boards.length >= 6;
  addWin.title = boards.length >= 6 ? '最多 6 块桌面窗口'
    : '在桌面上放一块空白面板，把快捷方式、文件夹拖进去';
  addWin.onclick = async () => {
    const out = await invoke('board_add_panel');
    CFG_SNAP = null;
    openSheet((out.index || 0) + 1);
  };
  bar.appendChild(addWin);

  // 内容
  const body = $('sheetBody');
  let piece;
  if (CFG_TOP === 0) {
    const pv = await invoke('pins_view');
    if (seq !== SHEET_SEQ) return;
    piece = renderCfgPins(pv);
  } else {
    piece = renderCfgWin(boards[CFG_TOP - 1], CFG_TOP - 1);
  }
  body.innerHTML = '';          // 画之前再清一次，并发也不会叠
  body.appendChild(piece);
  body.scrollTop = 0;
  $('sheet').classList.remove('hidden');
  // 配置面板开着时：面板不许因为「点外面」自动收（要等点确定/取消）
  if (!CFG_MODE) invoke('panel_hold', { on: true }).catch(() => {});
  if (CFG_MODE) {
    fitCfgWindow();
    // 逐块量一遍，跟原版 prefs_dump 的标准答案对坐标（1:1 复刻只认数值，不认「看着像」）
    const R = (sel) => {
      const e = document.querySelector(sel);
      if (!e) return 'null';
      const b = e.getBoundingClientRect();
      return `${Math.round(b.x)},${Math.round(b.y)} ${Math.round(b.width)}x${Math.round(b.height)}`;
    };
    const rows = [...document.querySelectorAll('.cfgRow')].slice(0, 3).map((e, i) => {
      const b = e.getBoundingClientRect();
      const c = e.querySelector('.cfgCtrl');
      const cb = c ? c.getBoundingClientRect() : null;
      const f = e.querySelector('.cfgField');
      const fb = f ? f.getBoundingClientRect() : null;
      return `row${i} y=${Math.round(b.y)} h=${Math.round(b.height)}`
        + ` field=${fb ? Math.round(fb.x) : '?'}/${fb ? Math.round(fb.width) : '?'}`
        + ` ctrl=${cb ? Math.round(cb.x) + ',' + Math.round(cb.width) : '?'}`;
    }).join(' | ');
    const rng = document.querySelector('.cfgCtrl input[type=range]');
    const rb = rng ? rng.getBoundingClientRect() : null;
    invoke('log_debug', {
      text: `CFGLAY card=${R('.sheetCard')} title=${R('.cfgTitleRow')} tabs=${R('.cfgTabs')}`
        + ` body=${R('.cfgBody') || R('#sheetBody')} rail=${R('.cfgRail')} foot=${R('.cfgFoot') || R('.cfgBtns')}`
        + ` ${rows}`
        + ` range=${rb ? Math.round(rb.x) + ',' + Math.round(rb.width) : '?'}`
        + ` bodyScroll=${body.clientHeight}/${body.scrollHeight} win=${window.innerWidth}x${window.innerHeight}`,
    }).catch(() => {});
  }
}

/* 配置窗尺寸照 prefs.py：宽固定 900（卡片，外面 12px 透明边 → 窗口 924）。
   原版 QStackedWidget 的 sizeHint 取所有页里最大的一条，所以窗口一直顶到 900×1002。
   这里改成按「当前这一页的自然高度」收 —— 页短窗口就矮，页长（任务栏按钮）才长，
   夹在 600～1026 之间（1026 = 原版卡片 1002 + 上下各 12 透明边）。
   量自然高度要先把卡片的 100vh 和内容区的 flex:1 临时放开，否则量到的永远是窗口高度。 */
function fitCfgWindow() {
  if (!CFG_MODE) return;
  const card = document.querySelector('.sheetCard');
  const body = $('sheetBody');
  if (!card || !body) return;
  const prevCard = card.style.height;
  const prevBody = body.style.cssText;
  card.style.height = 'auto';
  body.style.flex = '0 0 auto';
  body.style.minHeight = '0';
  body.style.overflow = 'visible';
  const natural = Math.ceil(card.getBoundingClientRect().height);
  card.style.height = prevCard;
  body.style.cssText = prevBody;
  const h = Math.min(1026, Math.max(600, natural + 24));
  invoke('cfg_fit', { width: 924, height: h }).catch(() => {});
}

/* 取消：把打开时的快照写回去 */
async function cfgRollback() {
  if (!CFG_SNAP) return;
  const boards = await cfgBoards();
  for (let i = 0; i < Math.min(boards.length, CFG_SNAP.boards.length); i++) {
    const now = cfgSnapOf(boards[i]);
    const was = CFG_SNAP.boards[i];
    if (now.title !== was.title) await invoke('board_set', { index: i, key: 'title', value: was.title });
    if (now.cols !== was.cols) await invoke('board_set', { index: i, key: 'cols', value: was.cols });
    if (now.rows !== was.rows) await invoke('board_set', { index: i, key: 'rows', value: was.rows });
    if (now.icon !== was.icon) await invoke('board_set', { index: i, key: 'icon', value: was.icon });
    if (now.gapX !== was.gapX) await invoke('board_set', { index: i, key: 'gap_x', value: was.gapX });
    if (now.gapY !== was.gapY) await invoke('board_set', { index: i, key: 'gap_y', value: was.gapY });
    if (now.opacity !== was.opacity) await invoke('board_set', { index: i, key: 'opacity', value: was.opacity });
    if (now.titleBar !== was.titleBar) await invoke('board_set', { index: i, key: 'title_bar', value: was.titleBar });
    if (now.locked !== was.locked) await invoke('board_set', { index: i, key: 'locked', value: was.locked });
  }
  await invoke('pins_restore', { value: CFG_SNAP.pins });
}

function cfgClose(keep) {
  $('sheet').classList.add('hidden');
  if (CFG_MODE) {
    // 配置窗自己就是原版的 QDialog：关掉＝把这个窗口收起来，主面板按新配置重画
    SHEET_SEQ++;
    const done = () => invoke('cfg_close').catch(() => {});
    if (!keep) cfgRollback().then(done).catch(done);
    else {
      CFG_SNAP = null;
      done();
    }
    return;
  }
  invoke('panel_hold', { on: false }).catch(() => {});
  if (!keep) cfgRollback().then(() => {
    CFG_SNAP = null;
    return invoke('panel_view');
  }).then((v) => {
    if (v) {
      ST = v;
      applySkin();
      render();
      resize();
    }
  }).catch(() => {});
  else CFG_SNAP = null;
}


/* ---------------------------------------------------------------- 事件绑定 */

window.addEventListener('error', (e) => {
  const where = `${e.filename || ''}:${e.lineno || 0}`;
  invoke('log_debug', { text: `JSERR ${e.message} @ ${where}` }).catch(() => {});
});

function wire() {
  $('btnClose').onclick = () => invoke('hide_panel');
  $('btnGear').onclick = () => openGearMenu();
  wireGearMenu();
  $('cfgOk').onclick = () => cfgClose(true);
  $('cfgCancel').onclick = () => cfgClose(false);
  $('sheetHelp').onclick = () => showHelp();
  if ($('btnHelp')) $('btnHelp').onclick = () => showHelp();
  $('modal').onclick = (e) => {
    if (e.target === $('modal')) $('modal').classList.add('hidden');
  };
  window.addEventListener('mousedown', (e) => {
    if ($('menu').classList.contains('hidden')) return;
    if ($('menu').contains(e.target) || $('menu2').contains(e.target)) return;
    closeMenu();
  });
  window.addEventListener('keydown', (e) => {
    // 在输入框里打字时别抢键（改名字、配置里的数字框都算）
    const typing = e.target && (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA'
      || e.target.isContentEditable);
    // Delete / Backspace 把选中的一起移出；Ctrl+A 全选本页（照原版 _key）
    if (WIN_LABEL === 'panel' && !typing && $('sheet').classList.contains('hidden') && $('modal').classList.contains('hidden')) {
      if ((e.key === 'Delete' || e.key === 'Backspace') && SEL.size) {
        e.preventDefault();
        deleteSelected();
        return;
      }
      if (e.ctrlKey && (e.key === 'a' || e.key === 'A')) {
        e.preventDefault();
        selectAllOnPage();
        return;
      }
      // 方向键翻页、回车打开选中的（照原版 keyPressEvent）
      if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
        e.preventDefault();
        flipPages(-1);
        return;
      }
      if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
        e.preventDefault();
        flipPages(1);
        return;
      }
      if ((e.key === 'Enter' || e.key === 'Return') && SEL.size) {
        e.preventDefault();
        const one = SEL.values().next().value;
        clearSel();
        launch(one, false);
        return;
      }
    }
    if (e.key === 'F1') {
      e.preventDefault();
      showHelp();
      return;
    }
    if (e.key === 'Escape') {
      const help = document.querySelector('.helpWrap');
      if (help) {
        document.body.removeChild(help);
        return;
      }
      closeMenu();
      if (!$('sheet').classList.contains('hidden')) {
        cfgClose(false);
        return;
      }
      if (!$('modal').classList.contains('hidden')) {
        $('modal').classList.add('hidden');
        return;
      }
      invoke('hide_panel');
    }
  });
  // 滚轮翻页（照原版 wheelEvent：往上滚是上一页）
  window.addEventListener('wheel', (e) => {
    if (WIN_LABEL !== 'panel' || !e.deltaY) return;
    if (!$('sheet').classList.contains('hidden') || !$('modal').classList.contains('hidden')) return;
    flipPages(e.deltaY > 0 ? 1 : -1);
  }, { passive: true });
  window.addEventListener('resize', () => {
    // 窗口尺寸变了（比如换了屏的缩放），图标按新 dpr 再来一遍
  });
  invoke('app_info').then((info) => {
    INFO = info;
    invoke('log_debug', { text: 'INFO ' + JSON.stringify(info) }).catch(() => {});
    // 调试开关：JEILY_RS_CFG=<tab> 时启动直接打开配置窗
    if (info.openCfg) {
      setTimeout(() => invoke('cfg_open', { top: Number(info.openCfgTop) || 0 }).catch(() => {}), 300);
    }
    if (info.openGear) {
      // 页面安定再弹：之前直接调时脚本还在建 DOM，偶尔 Invoke 就丢了
      setTimeout(() => {
        openGearMenu()
          .then(() => invoke('log_debug', { text: 'GEAROK' }))
          .catch((e) => invoke('log_debug', { text: 'GEARERR ' + e }));
      }, 1200);
    }
    if (info.openHelp) setTimeout(() => showHelp(), 900);
  });
}

/* ============================================================ 桌面窗口（板子）
   一个板子一个窗口：?board=N 指到第几块。数值照 desktwin.py（WIN_SKINS / WinCell / paintEvent）。 */

/* 当前 webview 的 label：panel / board-N / gear —— Tauri 里 App 地址的 ?query 会被编码掉，
   所以多窗口的身份一律先看 label（在主面板与板子都复用同一份 index.html）。 */
const WIN_LABEL = (() => {
  try {
    return (window.__TAURI__.window.getCurrentWindow().label || '');
  } catch (e) {
    return '';
  }
})();

const BOARD_INDEX = (() => {
  const raw = new URLSearchParams(location.search).get('board');
  if (raw !== null && raw !== '') {
    const n = Number(raw);
    if (Number.isFinite(n) && n >= 0) return n;
  }
  // Tauri 的 App 地址会把 ?query 编码进路径，靠窗口 label（board-N）兜底
  const m = WIN_LABEL.match(/^board-(\d+)$/);
  return m ? Number(m[1]) : null;
})();

let BV = null;
const BICONS = new Map();
// 板子上的按下状态（原版 WinCell：按住拖过 7px 就不算点击）
let bPress = null;
const BLAUNCH = { path: '', at: 0 };

const BWIN = {
  dark: {
    bg: '24, 27, 34', bgA: 246,
    border: '255, 255, 255', borderA: 30,
    title: '#E9EDF3', text: '#DCE2EC', hint: '#98A4B4',
    hover: 'rgba(255,255,255,0.102)', press: 'rgba(255,255,255,0.157)',
    accent: '#5B9DFF',
  },
  light: {
    bg: '252, 253, 255', bgA: 250,
    border: '16, 24, 40', borderA: 30,
    title: '#1D2733', text: '#28323D', hint: '#5D6876',
    hover: 'rgba(16,24,40,0.063)', press: 'rgba(16,24,40,0.102)',
    accent: '#2F6FEB',
  },
};

function bSkin() {
  return BWIN[BV && BV.skin === 'light' ? 'light' : 'dark'];
}

function bApplySkin() {
  const s = bSkin();
  const op = Math.max(0, Math.min(1, Number(BV.opacity == null ? 1 : BV.opacity)));
  const root = $('boardRoot');
  const st = root.style;
  st.setProperty('--bbg', 'rgba(' + s.bg + ', ' + (s.bgA / 255 * op).toFixed(3) + ')');
  st.setProperty('--bborder', 'rgba(' + s.border + ', ' + (s.borderA / 255 * op).toFixed(3) + ')');
  st.setProperty('--btitle', s.title);
  st.setProperty('--btext', s.text);
  st.setProperty('--bhint', s.hint);
  st.setProperty('--bhover', s.hover);
  st.setProperty('--bpress', s.press);
  st.setProperty('--baccent', s.accent);
  const icon = Number(BV.icon) || 44;
  st.setProperty('--bicon', icon + 'px');
  st.setProperty('--bcellW', (icon + 26) + 'px');
  st.setProperty('--bcellH', (icon + 40) + 'px');
  st.setProperty('--bgapX', (Number(BV.gapX) || 0) + 'px');
  st.setProperty('--bgapY', (Number(BV.gapY) || 0) + 'px');
  st.setProperty('--bcols', String(Number(BV.cols) || 4));
  st.setProperty('--brows', String(Number(BV.rows) || 2));
  root.dataset.titlebar = BV.titleBar ? '1' : '0';
  root.dataset.locked = BV.locked ? '1' : '0';
  $('boardTitle').textContent = BV.title || '桌面窗口';
  document.documentElement.dataset.skin = BV.skin === 'light' ? 'light' : 'dark';
  document.title = BV.title || '桌面窗口';
}

const BM = document.createElement('canvas').getContext('2d');
const BFONT = '"Microsoft YaHei UI", "Segoe UI", system-ui, sans-serif';

/* 与 Qt 的 _wrap 一致：按字符折，最多 maxLines 行，不出现省略号 */
function bWrap(text, width, px, maxLines) {
  BM.font = px + 'px ' + BFONT;
  const lines = [];
  let cur = '';
  for (const ch of String(text == null ? '' : text)) {
    if (ch === '\n') {
      lines.push(cur);
      cur = '';
      if (lines.length >= maxLines) return lines.slice(0, maxLines);
      continue;
    }
    if (cur && BM.measureText(cur + ch).width > width) {
      lines.push(cur);
      cur = ch;
      if (lines.length >= maxLines) return lines.slice(0, maxLines);
    } else {
      cur += ch;
    }
  }
  if (cur || !lines.length) lines.push(cur);
  return lines.slice(0, maxLines);
}

/* 板子上的名字：11/10/9/8 逐档压，最多 2 行，整体垂直居中 */
function bFitName(text, width, height) {
  BM.font = '11px ' + BFONT;
  for (const px of [11, 10, 9, 8]) {
    const lines = bWrap(text, width, px, 2);
    const ok = lines.length * px * 1.16 <= height
      && lines.every((ln) => {
        BM.font = px + 'px ' + BFONT;
        return BM.measureText(ln).width <= width;
      });
    if (ok) return { px, lines };
  }
  return { px: 8, lines: bWrap(text, width, 8, 2) };
}

function bPaintName(cell) {
  const box = cell.querySelector('.bname');
  const name = cell.dataset.name || '';
  const icon = Number(BV.icon) || 44;
  const w = (Number(BV.icon) || 44) + 26 - 4;
  const h = (icon + 40) - (4 + icon + 4);
  const fit = bFitName(name, w, h);
  box.style.fontSize = fit.px + 'px';
  box.innerHTML = '';
  fit.lines.forEach((ln) => {
    const span = document.createElement('span');
    span.textContent = ln;
    box.appendChild(span);
  });
}

async function bLoadIcon(path) {
  // 换了自定义图标的，按换的来（跟主面板同一套）
  const it = (BV.items || []).find((x) => x.path === path);
  if (it && it.icon) {
    const custom = iconFromCustom(it.icon);
    if (custom) return custom;
  }
  if (BICONS.has(path)) return BICONS.get(path);
  let url = null;
  try {
    url = await invoke('item_icon', { path });
  } catch (e) {
    url = null;
    invoke('log_debug', { text: 'BICON ' + path + ' 出错：' + (e && e.message) }).catch(() => {});
  }
  if (!url) invoke('log_debug', { text: 'BICON 空 ' + path }).catch(() => {});
  BICONS.set(path, url);
  return url;
}

function bItemOf(cell) {
  const path = cell.dataset.path;
  return (BV.items || []).find((it) => it.path === path) || { path, name: cell.dataset.name || '' };
}

function bRender() {
  const grid = $('boardGrid');
  grid.innerHTML = '';
  const items = BV.items || [];
  items.forEach((it) => {
    const cell = document.createElement('div');
    cell.className = 'bcell';
    cell.dataset.path = it.path;
    cell.dataset.name = it.name || '';
    const img = document.createElement('img');
    img.draggable = false;
    img.alt = '';
    cell.appendChild(img);
    const name = document.createElement('div');
    name.className = 'bname';
    cell.appendChild(name);
    bPaintName(cell);
    bLoadIcon(it.path).then((url) => {
      if (!cell.isConnected) return;
      if (url) {
        img.src = url;
      } else {
        img.remove();
        const ph = document.createElement('div');
        ph.className = 'bph';
        cell.insertBefore(ph, cell.firstChild);
      }
    });
    grid.appendChild(cell);
  });
  $('boardEmpty').classList.toggle('hidden', items.length > 0);
}

async function bRefresh(view) {
  BV = view || await invoke('board_view', { index: BOARD_INDEX });
  bApplySkin();
  bRender();
}

async function bDropPaths(paths) {
  if (!paths || !paths.length) return;
  const mode = await ask({
    title: '怎么放进去？',
    text: '「复制」原件不动，只在这里留一个入口；「移动」会把它从原来的地方收进来。',
    buttons: [
      { label: '复制', value: 'copy', primary: true },
      { label: '移动', value: 'move' },
      { label: '算了', value: null },
    ],
  });
  if (!mode) return;
  const out = await invoke('board_add', { index: BOARD_INDEX, paths, mode });
  BV = out.view || await invoke('board_view', { index: BOARD_INDEX });
  bApplySkin();
  bRender();
  const n = (out.added || []).length;
  toast(n ? `放进来了 ${n} 个` : '这些已经在这块板上了');
}

async function bAddByDialog(kind) {
  const paths = kind === 'folder' ? await invoke('pick_folder') : await invoke('pick_files');
  if (!paths || !paths.length) return;
  const out = await invoke('board_add', { index: BOARD_INDEX, paths, mode: 'copy' });
  BV = out.view || await invoke('board_view', { index: BOARD_INDEX });
  bApplySkin();
  bRender();
  toast(`放进来了 ${(out.added || []).length} 个`);
}

async function bRemove(paths) {
  const out = await invoke('board_remove', { index: BOARD_INDEX, paths });
  BV = out.view || await invoke('board_view', { index: BOARD_INDEX });
  bApplySkin();
  bRender();
}

async function bCellMenu(ev, cell) {
  const it = bItemOf(cell);
  let sel = bSelCells();
  if (!sel.includes(cell)) {
    bSelect(cell, false);          // 右键没选中的格子：只当这一格办事
    sel = [cell];
  }
  // 选中好几格时换成批量项（原版 cell_menu_actions）
  if (sel.length > 1) {
    const n = sel.length;
    const paths = sel.map((c) => bItemOf(c).path);
    openMenu(ev, [
      { label: `打开所选 ${n} 个`, fn: () => paths.forEach((p) => invoke('launch', { path: p, admin: false })) },
      { sep: true },
      { label: `从窗口移出所选 ${n} 个`, danger: true, fn: () => bRemove(paths) },
      { label: '取消选择', fn: bClearSel },
    ]);
    return;
  }
  // 壳项（回收站 / 此电脑这类）自己登记的动词也列出来，比如「清空回收站」
  const shell = String(it.path || '').startsWith('::');
  const verbs = shell ? await invoke('item_verbs', { path: it.path }).catch(() => []) : [];
  const out = [{ label: '打开', fn: () => invoke('launch', { path: it.path, admin: false }) }];
  (verbs || []).forEach((v) => out.push({
    label: v.label,
    fn: () => invoke('item_run_verb', { path: it.path, verb: v.verb }).then(() => afterShellVerb()),
  }));
  if (!shell) out.push({ label: '打开所在位置', fn: () => invoke('reveal', { path: it.path }) });
  out.push({ sep: true });
  out.push({
    label: '改个名字…',
    fn: async () => {
      const name = await prompt2('改个名字', it.name);
      if (name === null) return;
      BV = await invoke('board_rename', { index: BOARD_INDEX, path: it.path, name });
      bRender();
    },
  });
  out.push({ sep: true });
  out.push({ label: '从窗口移出', danger: true, fn: () => bRemove([it.path]) });
  if (sel.length) out.push({ label: '取消选择', fn: bClearSel });
  openMenu(ev, out);
}

async function bBlankMenu(ev) {
  const n = (BV.items || []).length;
  const out = [
    { label: '添加文件…', fn: () => bAddByDialog('file') },
    { label: '添加文件夹…', fn: () => bAddByDialog('folder') },
    { sep: true },
  ];
  if (n) {
    out.push({ label: `全选（${n} 个）`, fn: bSelectAll });
    if (bSelCells().length) out.push({ label: '取消选择', fn: bClearSel });
    out.push({ sep: true });
  }
  out.push({
    label: '这个窗口的设置…',
    fn: () => invoke('open_cfg_for_board', { index: BOARD_INDEX }),
  });
  out.push({
    label: '清理 board 里没用的东西',
    fn: async () => {
      const r = await invoke('board_sweep').catch(() => null);
      const k = (r && r.count) || 0;
      toast(k ? `board 里没人用的 ${k} 样已收进回收站，需要还能还原` : 'board 里没有多余的东西，不用清');
      bRender();
    },
  });
  out.push({
    label: BV.titleBar ? '藏起标题栏' : '显示标题栏',
    fn: async () => {
      BV = await invoke('board_set', { index: BOARD_INDEX, key: 'title_bar', value: !BV.titleBar });
      bApplySkin();
    },
  });
  out.push({
    label: BV.locked ? '取消固定位置' : '固定位置（钉住）',
    fn: async () => {
      BV = await invoke('board_set', { index: BOARD_INDEX, key: 'locked', value: !BV.locked });
      bApplySkin();
    },
  });
  out.push({ sep: true });
  out.push({
    label: '删除这个桌面窗口',
    danger: true,
    fn: async () => {
      const ok = await ask({
        title: '删除这个桌面窗口？',
        text: '板上的东西会搬回原来的位置；复制来的入口会被收掉，原件不受影响。',
        buttons: [
          { label: '删掉', value: true, primary: true },
          { label: '算了', value: null },
        ],
      });
      if (!ok) return;
      await invoke('board_delete', { index: BOARD_INDEX });
    },
  });
  openMenu(ev, out);
}

function bCellFromEvent(e) {
  const el = e.target && e.target.closest ? e.target.closest('.bcell') : null;
  return el;
}

function bSelect(cell, additive) {
  // Ctrl+单击是加选，不能把别人先清掉（原版 toggle_cell 只动这一格）
  if (!additive) {
    document.querySelectorAll('.bcell.sel').forEach((el) => {
      if (el !== cell) el.classList.remove('sel');
    });
  }
  if (cell) {
    if (additive) cell.classList.toggle('sel');
    else cell.classList.add('sel');
  }
}

/* 板子上的选中集（原版 desktwin 的 selected_cells）：右键批量项、全选、取消都用它 */
function bSelCells() {
  return Array.from(document.querySelectorAll('.bcell.sel'));
}
function bSelPaths() {
  return bSelCells().map((el) => bItemOf(el).path);
}
function bClearSel() {
  document.querySelectorAll('.bcell.sel').forEach((el) => el.classList.remove('sel'));
}
function bSelectAll() {
  document.querySelectorAll('.bcell').forEach((el) => el.classList.add('sel'));
}

/* 这块板的设置：直接在板子里弹一层（列/行/图标/间距/透明度/标题栏/名字） */
function bBoardSheet() {
  const sheet = $('sheet');
  const num = (label, key, min, max, step) => {
    const row = document.createElement('div');
    row.className = 'kv';
    const lb = document.createElement('label');
    lb.textContent = label;
    const inp = document.createElement('input');
    inp.type = 'number';
    inp.min = min;
    inp.max = max;
    inp.step = step || 1;
    inp.value = BV[key] == null ? '' : BV[key];
    inp.style.flex = '1 1 auto';
    inp.onchange = async () => {
      const v = Number(inp.value);
      if (!Number.isFinite(v)) return;
      BV = await invoke('board_set', { index: BOARD_INDEX, key, value: v });
      bApplySkin();
      bRender();
    };
    row.appendChild(lb);
    row.appendChild(inp);
    return row;
  };
  const pane = document.createElement('div');
  pane.className = 'pane';
  const head = document.createElement('div');
  head.className = 'sheetTabs';
  const t = document.createElement('div');
  t.className = 't on';
  t.textContent = '这块板';
  head.appendChild(t);
  pane.appendChild(head);

  const titleRow = document.createElement('div');
  titleRow.className = 'kv';
  const tl = document.createElement('label');
  tl.textContent = '名字';
  const ti = document.createElement('input');
  ti.type = 'text';
  ti.maxLength = 24;
  ti.value = BV.title || '';
  ti.style.flex = '1 1 auto';
  ti.onchange = async () => {
    const v = ti.value.trim();
    if (!v) return;
    BV = await invoke('board_set', { index: BOARD_INDEX, key: 'title', value: v });
    bApplySkin();
  };
  titleRow.appendChild(tl);
  titleRow.appendChild(ti);
  pane.appendChild(titleRow);

  pane.appendChild(num('列', 'cols', 1, 30));
  pane.appendChild(num('行', 'rows', 1, 20));
  pane.appendChild(num('图标大小', 'icon', 28, 96));
  pane.appendChild(num('列距', 'gap_x', 0, 30));
  pane.appendChild(num('行距', 'gap_y', 0, 30));
  pane.appendChild(num('透明度', 'opacity', 0, 1, 0.05));

  const tb = document.createElement('label');
  tb.style.cssText = 'display:flex;gap:6px;align-items:center;font-size:12px';
  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.checked = !!BV.titleBar;
  cb.onchange = async () => {
    BV = await invoke('board_set', { index: BOARD_INDEX, key: 'title_bar', value: cb.checked });
    bApplySkin();
  };
  tb.appendChild(cb);
  tb.appendChild(document.createTextNode('显示标题栏'));
  pane.appendChild(tb);

  const note = document.createElement('div');
  note.className = 'note';
  note.textContent = '夹子：' + (BV.folder || '');
  pane.appendChild(note);

  const close = document.createElement('button');
  close.className = 'btn2';
  close.textContent = '关上';
  close.onclick = () => sheet.classList.add('hidden');
  pane.appendChild(close);

  sheet.innerHTML = '';
  sheet.appendChild(pane);
  Object.assign(pane.style, {
    background: 'var(--menuBg)',
    color: 'var(--menuFg)',
    border: '1px solid var(--menuBorder)',
    borderRadius: '12px',
    padding: '12px 14px',
    width: '320px',
    maxHeight: '90vh',
    overflow: 'auto',
  });
  Object.assign(sheet.style, {
    position: 'fixed', inset: '0', display: 'flex',
    alignItems: 'center', justifyContent: 'center',
    background: 'rgba(0,0,0,0.32)', zIndex: '70',
  });
  sheet.classList.remove('hidden');
  sheet.onclick = (e) => {
    if (e.target === sheet) sheet.classList.add('hidden');
  };
}

/* 板子格子区空白：按住拖出虚线框、框住的一起选中（照 desktwin 的 _band_begin/_band_move/_band_end）。
   最外那圈边距按住仍是拖整块（_in_margin），所以这里只认 #boardGrid 里的空白。 */
function wireBoardBand() {
  const area = $('boardGrid');
  const host = $('boardCard');
  area.addEventListener('mousedown', (ev) => {
    if (ev.button !== 0) return;
    if (ev.target.closest('.bcell')) return;
    const base = host.getBoundingClientRect();
    const st = {
      ox: ev.clientX - base.left, oy: ev.clientY - base.top,
      cx: ev.clientX, cy: ev.clientY, additive: ev.ctrlKey, box: null,
    };
    const onMove = (e) => {
      if (!st.box) {
        if (Math.abs(e.clientX - st.cx) < 4 && Math.abs(e.clientY - st.cy) < 4) return;
        const b = document.createElement('div');
        b.className = 'band';
        host.appendChild(b);
        st.box = b;
      }
      const x = e.clientX - base.left;
      const y = e.clientY - base.top;
      st.box.style.left = Math.min(st.ox, x) + 'px';
      st.box.style.top = Math.min(st.oy, y) + 'px';
      st.box.style.width = Math.abs(x - st.ox) + 'px';
      st.box.style.height = Math.abs(y - st.oy) + 'px';
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      if (!st.box) {
        if (!st.additive) bClearSel();
        return;
      }
      const b = st.box.getBoundingClientRect();
      st.box.remove();
      if (b.width < 4 && b.height < 4) {
        if (!st.additive) bClearSel();
        return;
      }
      const picked = [];
      document.querySelectorAll('.bcell').forEach((c) => {
        const r = c.getBoundingClientRect();
        if (!(r.right < b.left || r.left > b.right || r.bottom < b.top || r.top > b.bottom)) {
          picked.push(c);
        }
      });
      if (!st.additive) bClearSel();
      picked.forEach((el) => el.classList.add('sel'));
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  });
}

function bWire() {
  // 板子右上角齿轮：原程序是打开「捷易理 · 配置」并停在这块板那一页
  $('boardGear').onclick = () => invoke('open_cfg_for_board', { index: BOARD_INDEX });
  const grid = $('boardGrid');
  grid.addEventListener('mouseover', (e) => {
    const c = bCellFromEvent(e);
    if (c) c.classList.add('hover');
  });
  grid.addEventListener('mouseout', (e) => {
    const c = bCellFromEvent(e);
    if (c) c.classList.remove('hover', 'down');
  });
  grid.addEventListener('mousedown', (e) => {
    const c = bCellFromEvent(e);
    if (c && e.button === 0) {
      c.classList.add('down');
      bPress = { el: c, x: e.clientX, y: e.clientY, moved: 0 };
    } else {
      bPress = null;
    }
  });
  window.addEventListener('mousemove', (e) => {
    if (!bPress) return;
    bPress.moved = Math.abs(e.clientX - bPress.x) + Math.abs(e.clientY - bPress.y);
  });
  // 原版 desktwin.py 的 WinCell：抬手那一刻没拖动过、也没按 Ctrl 就直接开；
  // Ctrl+单击只是加选/取消，双击的第二下不重复开（BLAUNCH 400ms 守卫）
  window.addEventListener('mouseup', (e) => {
    document.querySelectorAll('.bcell.down').forEach((el) => el.classList.remove('down'));
    const p = bPress;
    bPress = null;
    if (!p || e.button !== 0) return;
    if (p.moved > 7) return;
    if (e.ctrlKey) {
      bSelect(p.el, true);
      return;
    }
    const it = bItemOf(p.el);
    const now = Date.now();
    if (BLAUNCH.path === it.path && now - BLAUNCH.at < 400) return;
    BLAUNCH.path = it.path;
    BLAUNCH.at = now;
    if (INFO && INFO.uiTest) {
      invoke('log_debug', { text: 'UITEST 单击即开（自测里不真开） ' + it.path }).catch(() => {});
      return;
    }
    invoke('launch', { path: it.path, admin: false });
  });
  grid.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    const c = bCellFromEvent(e);
    if (c) bCellMenu(e, c);
    else bBlankMenu(e);
  });
  window.addEventListener('mousedown', (e) => {
    if ($('menu').classList.contains('hidden')) return;
    if ($('menu').contains(e.target) || $('menu2').contains(e.target)) return;
    closeMenu();
  });
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeMenu();
  });
  $('modal').onclick = (e) => {
    if (e.target === $('modal')) $('modal').classList.add('hidden');
  };
}

async function boardBoot() {
  document.body.classList.add('board-mode');
  $('boardRoot').classList.remove('hidden');
  wireDrag(document.body);
  BV = await invoke('board_view', { index: BOARD_INDEX });
  bApplySkin();
  bRender();
  bWire();
  wireBoardBand();
  // 板子：最外那圈边距 / 标题栏按住拖整块（原版 _in_margin + begin_drag），格子区留给框选。
  // 这一条 wireDrag 在 boot()/boardBoot() 里对 body 挂过一次，这里不再重复。
  // 自测（Rust 侧 eval 调用）：把「单击即开 / Ctrl 加选 / 条目菜单 / 批量项 / 空白菜单」走一遍
  window.boardSelfTest = async function () {
    const log = (t) => invoke('log_debug', { text: 'UITEST ' + t }).catch(() => {});
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
    const mk = (el, type, x, y, extra) => el.dispatchEvent(new MouseEvent(type, Object.assign({
      bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0, buttons: 1,
    }, extra || {})));
    try {
      if (window.__boardTested) { await log('B9 这块板已经测过，跳过'); return; }
      window.__boardTested = true;
      await sleep(400);
      bClearSel();
      const cells = () => Array.from(document.querySelectorAll('.bcell'));
      if (!cells().length) { await log('B0 SKIP 这块板没有条目'); return; }
      const c0 = cells()[0];
      const r0 = c0.getBoundingClientRect();
      // 单击（没拖动、没按 Ctrl）= 原版那样直接开，不该把它选中
      mk(c0, 'mousedown', r0.left + 8, r0.top + 8);
      mk(window, 'mouseup', r0.left + 8, r0.top + 8);
      await sleep(150);
      await log('B1 单击即开后选中 ' + bSelCells().length + (bSelCells().length === 0 ? ' PASS' : ' FAIL'));
      // Ctrl+单击 = 只切换选中
      mk(c0, 'mousedown', r0.left + 8, r0.top + 8, { ctrlKey: true });
      mk(window, 'mouseup', r0.left + 8, r0.top + 8, { ctrlKey: true });
      await sleep(150);
      await log('B2 Ctrl+单击选中 ' + bSelCells().length + (bSelCells().length === 1 ? ' PASS' : ' FAIL'));
      // 条目右键菜单（照 desktwin.cell_menu_actions）
      await bCellMenu({ clientX: r0.left + 8, clientY: r0.top + 8 }, c0);
      await sleep(250);
      const items = Array.from(document.querySelectorAll('#menu .mi')).map((m) => m.textContent);
      await log('B3 条目菜单 ' + items.join('/'));
      // 壳项（回收站这类）按原版没有「打开所在位置」，所以只有普通条目才要求它
      const shellItem = String(bItemOf(c0).path || '').startsWith('::');
      const need = ['打开', '改个名字…', '从窗口移出', '取消选择']
        .concat(shellItem ? [] : ['打开所在位置']);
      const miss = need.filter((n) => !items.includes(n));
      await log('B4 原版项齐全 ' + (miss.length ? '缺 ' + miss.join(',') + ' FAIL' : 'PASS'));
      closeMenu();
      // 多选 → 批量项
      if (cells().length >= 2) {
        bSelect(cells()[0], false);
        bSelect(cells()[1], true);
        await bCellMenu({ clientX: r0.left + 8, clientY: r0.top + 8 }, cells()[0]);
        await sleep(250);
        const multi = Array.from(document.querySelectorAll('#menu .mi')).map((m) => m.textContent);
        await log('B5 多选菜单 ' + multi.join('/') +
          (multi.some((m) => m.indexOf('打开所选 2 个') === 0) ? ' PASS' : ' FAIL'));
        closeMenu();
        bClearSel();
      }
      // 空白右键菜单（照 desktwin.blank_menu_actions）
      const g = $('boardGrid').getBoundingClientRect();
      await bBlankMenu({ clientX: g.left + g.width - 3, clientY: g.top + g.height - 3 });
      await sleep(250);
      const blank = Array.from(document.querySelectorAll('#menu .mi')).map((m) => m.textContent);
      await log('B6 空白菜单 ' + blank.join('/'));
      const need2 = ['添加文件…', '添加文件夹…', '这个窗口的设置…', '清理 board 里没用的东西', '删除这个桌面窗口'];
      const miss2 = need2.filter((n) => !blank.includes(n));
      await log('B7 原版项齐全 ' + (miss2.length ? '缺 ' + miss2.join(',') + ' FAIL' : 'PASS'));
      closeMenu();
      await log('BOARD DONE');
    } catch (e) {
      await log('BOARD ERROR ' + (e && e.message));
    }
  };
  try {
    await T.event.listen('board-refresh', async (e) => {
      const p = e.payload || {};
      if (Number(p.index) === BOARD_INDEX) {
        BV = await invoke('board_view', { index: BOARD_INDEX });
        bApplySkin();
        bRender();
      }
    });
  } catch (err) {
    invoke('log_debug', { text: 'BLISTEN ' + (err && err.message) }).catch(() => {});
  }
  try {
    await T.event.listen('layout-changed', async () => {
      BV = await invoke('board_view', { index: BOARD_INDEX });
      bApplySkin();
      bRender();
    });
  } catch (err) {
    invoke('log_debug', { text: 'BLAYOUT ' + (err && err.message) }).catch(() => {});
  }
  try {
    // 原生接管那条拖放：虚拟项（此电脑 / 网络 / 控制面板）也能拖进板子
    await T.event.listen('native-drop', async (e) => {
      const paths = (e.payload && e.payload.paths) || [];
      if (paths.length) await bDropPaths(paths);
    });
  } catch (err) {
    invoke('log_debug', { text: 'BNDROP ' + (err && err.message) }).catch(() => {});
  }
  try {
    const wv = T.webview.getCurrentWebview();
    await wv.onDragDropEvent(async (e) => {
      const p = e.payload || {};
      if (p.type === 'drop' && Array.isArray(p.paths) && p.paths.length) {
        await bDropPaths(p.paths);
      }
    });
  } catch (err) {
    invoke('log_debug', { text: 'BDRAG ' + (err && err.message) }).catch(() => {});
  }
}

const TRAY_MODE = WIN_LABEL === 'traymenu';

/* 托盘 / 任务栏方块右键菜单：原版是 QMenu + menu_qss(skin) 上色，这里用同一个页面的小窗画，
   尺寸/内距/圆角/分隔线全部照 QMenu 那份样式表；内容每次弹出都重新取一次当前状态。 */
async function trayMenuBoot() {
  document.body.classList.add('traymenu-mode');
  window.addEventListener('error', (e) => {
    invoke('log_debug', { text: 'TRAYUI err ' + (e && (e.message || e.type)) }).catch(() => {});
  });
  let shown = false;
  let busy = false;
  let again = false;

  // 一次只画一遍：main 那边为了保险会连唤几次，叠在一起会量到已经被换掉的节点
  async function render() {
    if (busy) {
      again = true;
      return;
    }
    busy = true;
    try {
      await paint();
    } finally {
      busy = false;
      if (again) {
        again = false;
        render().catch(() => {});
      }
    }
  }

  async function paint() {
    const st = await invoke('tray_menu_state');
    const key = st.skin === 'light' ? 'light' : 'dark';
    const pal = SKINS[key];
    document.documentElement.dataset.skin = key;
    document.documentElement.style.colorScheme = key;
    const s = document.documentElement.style;
    s.setProperty('--menuBg', pal.menuBg);
    s.setProperty('--menuFg', pal.menuFg);
    s.setProperty('--menuBorder', pal.menuBorder);
    s.setProperty('--accent', pal.accent);

    // 顺序照原版：版本行（不可点）/ 分隔 / 配置… 添加程序… / 分隔 /
    // 打开配置文件夹 + 开机自启（可勾）/ 分隔 / 退出
    const rows = [
      { cls: 'tmVer', text: String(st.title || '') },
      { sep: true },
      { id: 'prefs', text: '配置…' },
      { id: 'addapp', text: '添加程序…' },
      { sep: true },
      { id: 'opendir', text: '打开配置文件夹' },
      { id: 'autostart', text: '开机自启（系统服务）', check: !!st.autostart },
      { sep: true },
      { id: 'quit', text: '退出' },
    ];
    document.body.innerHTML = '<div id="trayMenu"></div>';
    const box = document.getElementById('trayMenu');
    for (const r of rows) {
      const d = document.createElement('div');
      if (r.sep) {
        d.className = 'tmSep';
        box.appendChild(d);
        continue;
      }
      d.className = 'tmItem' + (r.cls ? ' ' + r.cls : '') + (r.check ? ' on' : '');
      const tick = document.createElement('span');
      tick.className = 'tmTick';
      tick.textContent = '✓';
      const txt = document.createElement('span');
      txt.textContent = r.text;
      d.appendChild(tick);
      d.appendChild(txt);
      if (r.id) {
        d.dataset.id = r.id;
        d.addEventListener('click', () => {
          invoke('log_debug', { text: 'TRAYUI click ' + r.id }).catch(() => {});
          invoke('tray_menu_action', { id: r.id }).catch((e) => {
            invoke('log_debug', { text: 'TRAYUI action fail ' + (e && e.message) }).catch(() => {});
          });
        });
      }
      box.appendChild(d);
    }
    await new Promise((res) => requestAnimationFrame(() => res()));
    const rect = box.getBoundingClientRect();
    await invoke('tray_menu_fit', {
      width: Math.ceil(rect.width),
      height: Math.ceil(rect.height),
    });
    shown = true;
    const bg = getComputedStyle(box).backgroundColor;
    const first = box.querySelector('.tmItem');
    const itemH = first ? Math.round(first.getBoundingClientRect().height) : 0;
    invoke('log_debug', {
      text: `TRAYUI items=${rows.filter((r) => r.id).length} check=${st.autostart ? 1 : 0}` +
        ` size=${Math.ceil(rect.width)}x${Math.ceil(rect.height)} itemH=${itemH} bg=${bg} skin=${key}` +
        ` ms=${Math.round(performance.now())}`,
    }).catch(() => {});
  }

  await render();
  // main 那边每弹一次都会调 window.trayMenuRender() 让页面按最新皮肤/勾选状态重画
  window.trayMenuRender = () => {
    render().catch((e) => {
      invoke('log_debug', { text: 'TRAYUI rerender fail ' + (e && e.message) }).catch(() => {});
    });
  };
  // 自测入口：直接点某一项（页面没画完时返回 false，交给调用方重试）
  window.trayMenuClick = (id) => {
    const el = document.querySelector('[data-id="' + id + '"]');
    if (!el) return false;
    el.click();
    return true;
  };
  // 兜底：窗口被重新摆出来时会收到 resize（浏览器内部事件，不会丢），照新尺寸重画一遍
  window.addEventListener('resize', () => {
    if (shown) render().catch(() => {});
  });
  window.addEventListener('blur', () => {
    if (shown) invoke('tray_menu_hide').catch(() => {});
  });
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') invoke('tray_menu_hide').catch(() => {});
  });
}

const GEAR_MODE = WIN_LABEL === 'gear'
  || new URLSearchParams(location.search).has('gear')
  || String(location.hash || '').includes('gear');
const HELP_MODE = WIN_LABEL === 'help';
const PICK_MODE = WIN_LABEL === 'pick';
const GRID_MODE = WIN_LABEL === 'gridpreview';
/* 「捷易理 · 配置」是独立窗口（label=cfg）：里面只画那张表，不画主面板。
   原版 PrefsDialog 就是这么个独立 QDialog —— 面板不跟着挪、卡片外也不铺黑罩。 */
const CFG_MODE = WIN_LABEL === 'cfg';

/* 配置窗起来：先按当前皮肤把页面调好，再把这一页画出来 */
async function cfgBoot() {
  document.body.classList.add('cfg-mode');
  ST = await invoke('panel_view');
  applySkin();
  INFO = await invoke('app_info');
  // 标题行按住就能拖（原版是系统标题栏在拖）。这里必须传只排按钮/输入的 DRAG_SKIP：
  // 默认 WIN_DRAG_SKIP 里含 '#sheet'，而标题行本身就在 #sheet 里面，closest('#sheet') 一命中
  // 就整条排除掉，等于永远拖不动。
  wireDrag(document.querySelector('.cfgTitleRow'), DRAG_SKIP);

  $('cfgOk').onclick = () => cfgClose(true);
  $('cfgCancel').onclick = () => cfgClose(false);
  if ($('sheetClose')) $('sheetClose').onclick = () => cfgClose(false);
  $('sheetHelp').onclick = () => showHelp();

  window.addEventListener('keydown', (e) => {
    const help = document.querySelector('.helpWrap');
    if (e.key === 'Escape') {
      if (help) {
        document.body.removeChild(help);
        return;
      }
      cfgClose(false);
      return;
    }
    if (e.key === 'F1') {
      e.preventDefault();
      showHelp();
    }
  });

  // 换页（托盘再点一次「配置…」/ 板子齿轮进不同页）
  await T.event.listen('open-cfg', (e) => {
    const top = Number((e.payload || {}).top) || 0;
    CFG_SNAP = null;
    openSheet(top);
  });

  // 窗口被重新亮出来时把尺寸再校一次（页面在隐藏期间可能没量准）
  window.addEventListener('resize', () => {
    if ($('sheet') && !$('sheet').classList.contains('hidden')) fitCfgWindow();
  });

  const pending = await invoke('cfg_pending_top').catch(() => 0);
  await openSheet(Number(pending) || 0);
  invoke('log_debug', { text: `CFGBOOT first done ms=${Math.round(performance.now())}` }).catch(() => {});
  window.cfgOpen = (top) => {
    CFG_SNAP = null;
    openSheet(Number(top) || 0);
  };
}

/* 行列预览小窗：只画一圈虚线格子框 + 顶上一枚「N 列 × M 行」胶囊（照 DeskGridPreview） */
function gridPreviewBoot() {
  document.body.classList.add('grid-mode');
  document.body.innerHTML = '<div id="gridPreview"></div>';
  T.event.listen('grid-preview', (ev) => drawGridPreview(ev.payload || {}));
  // 窗口是拖到一半才建出来的，第一次那个事件常常赶不上页面启动：起来后自己取一次当前该画什么
  setTimeout(() => {
    invoke('grid_preview_state')
      .then((p) => {
        if (p) drawGridPreview(p);
      })
      .catch(() => {});
  }, 220);
}

function drawGridPreview(p) {
  const box = $('gridPreview');
  if (!box) return;
  const w = window.innerWidth;
  const h = window.innerHeight;
  const color = p.color || 'rgb(110,170,250)';
  const fill = String(color).replace('rgb(', 'rgba(').replace(')', ',0.10)');
  box.style.borderColor = color;
  box.style.background = fill;
  box.innerHTML = '';
  const stepX = Number(p.stepX) || 100;
  const stepY = Number(p.stepY) || 110;
  const pl = Number(p.padLeft) || 26;
  const pt = Number(p.padTop) || 20;
  const pr = Number(p.padRight) || 26;
  const pb = Number(p.padBottom) || 24;
  const line = (css) => {
    const el = document.createElement('div');
    el.className = 'gridLine';
    el.style.borderColor = color;
    el.style.cssText += css;
    box.appendChild(el);
  };
  // 里面按真实格子画分流线：一眼看出会摆成几列几行
  for (let c = 1; c < Number(p.cols || 0); c++) {
    const x = pl + c * stepX;
    if (!(x > pl + 2 && x < w - pr - 2)) continue;
    line(`left:${x}px;top:${pt + 4}px;height:${h - pb - 8}px;width:0;border-left-style:dashed;border-left-width:1px;`);
  }
  for (let r = 1; r < Number(p.rows || 0); r++) {
    const y = pt + r * stepY;
    if (!(y > pt + 2 && y < h - pb - 2)) continue;
    line(`top:${y}px;left:${pl + 4}px;width:${w - pr - pl - 8}px;height:0;border-top-style:dashed;border-top-width:1px;`);
  }
  const chip = document.createElement('div');
  chip.id = 'gridChip';
  chip.textContent = `${p.cols} 列 × ${p.rows} 行`;
  chip.style.borderColor = color;
  box.appendChild(chip);
  invoke('log_debug', {
    text: `GRIDUI ${p.cols}x${p.rows} lines=${box.querySelectorAll('.gridLine').length} `
      + `chip=${chip.textContent} win=${w}x${h}`,
  }).catch(() => {});
}

/* ------------------------------------------------ 前端交互自测（只在设了
   JEILY_RS_UI_TEST=1 时由主程序 eval 调用，用合成的鼠标事件把「选中 / 框选 /
   拖动排序 / 页签拖动 / 页签改名」走一遍，结果写进 %TEMP%\jeily_rs_js.log） */
/* 布局量测（只在自测里调用）：把每个元素的视口外接矩形打出来，
   好和 PyQt 版 `orig_dump.py` 打的那份数逐项对齐（1:1 复刻的验收口径）。 */
window.layoutDump = async function () {
  const log = (t) => invoke('log_debug', { text: 'LAY ' + t }).catch(() => {});
  const R = (el) => {
    if (!el) return 'null';
    const b = el.getBoundingClientRect();
    return `${Math.round(b.left)},${Math.round(b.top)},${Math.round(b.width)}x${Math.round(b.height)}`;
  };
  const parts = [];
  parts.push(`WIN ${window.innerWidth}x${window.innerHeight} dpr=${window.devicePixelRatio}`);
  parts.push(`card ${R($('card'))}`);
  const cardCs = getComputedStyle($('card'));
  const rootCs = getComputedStyle($('root'));
  parts.push(`cardPad ${cardCs.paddingTop}/${cardCs.paddingLeft}/${cardCs.paddingRight}/${cardCs.paddingBottom}`
    + ` cardBorder ${cardCs.borderTopWidth} rootPad ${rootCs.paddingTop}/${rootCs.paddingLeft}`);
  parts.push(`head ${R($('head'))}`);
  parts.push(`tabs ${R($('tabs'))}`);
  Array.from(document.querySelectorAll('#tabs .tab')).forEach((el, i) => {
    parts.push(`tab${i}(${el.textContent}) ${R(el)}`);
  });
  parts.push(`gear ${R($('btnGear'))}`);
  parts.push(`close ${R($('btnClose'))}`);
  parts.push(`pageArea ${R($('pageArea'))}`);
  parts.push(`grid ${R($('grid'))}`);
  Array.from(document.querySelectorAll('#grid .cell')).forEach((el, i) => {
    parts.push(`cell${i} ${R(el)}`);
  });
  parts.push(`dots ${R($('dots'))} display=${$('dots') ? getComputedStyle($('dots')).display : '-'}`);
  parts.push(`dockArea ${R($('dockArea'))}`);
  parts.push(`dockBg ${R($('dockBg'))}`);
  parts.push(`dock ${R($('dock'))}`);
  Array.from(document.querySelectorAll('#dock .cell')).forEach((el, i) => {
    parts.push(`dcell${i} ${R(el)}`);
  });
  const cs = getComputedStyle(document.documentElement);
  parts.push(`op=${cs.getPropertyValue('--op').trim()} cellW=${cs.getPropertyValue('--cellW').trim()} dockCell=${cs.getPropertyValue('--dockCell').trim()}`);
  await log(parts.join(' | '));
};

window.uiSelfTest = async function () {
  const log = (t) => invoke('log_debug', { text: 'UITEST ' + t }).catch(() => {});
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const fire = (el, type, x, y, extra) => el.dispatchEvent(new MouseEvent(type, Object.assign({
    bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0, buttons: 1,
  }, extra || {})));
  const cells = () => Array.from(document.querySelectorAll('#grid .cell'));
  const order = () => cells().map((c) => c.dataset.path.split('\\').pop());

  try {
    await sleep(300);
    if (window.layoutDump) await window.layoutDump();
    if (!cells().length) { await log('SKIP 这一页没有条目'); return; }
    await log('START 页=' + PAGE + ' 格数=' + cells().length + ' 顺序=' + order().join(','));

    // 1) Ctrl+单击第一格：加选；再点一次：减选（单击即开，所以只用 Ctrl 那一路测选中）
    const c0 = cells()[0];
    let r = c0.getBoundingClientRect();
    fire(c0, 'mousedown', r.left + 12, r.top + 12, { ctrlKey: true });
    fire(window, 'mouseup', r.left + 12, r.top + 12, { ctrlKey: true });
    await sleep(60);
    await log('A1 ctrl点一格 → 选中 ' + SEL.size + (SEL.size === 1 ? ' PASS' : ' FAIL'));
    fire(c0, 'mousedown', r.left + 12, r.top + 12, { ctrlKey: true });
    fire(window, 'mouseup', r.left + 12, r.top + 12, { ctrlKey: true });
    await sleep(60);
    await log('A2 再ctrl点同一格 → 选中 ' + SEL.size + (SEL.size === 0 ? ' PASS' : ' FAIL'));

    // 2) 框选：从右下空白拖到左上，盖住前两格
    const area = $('pageArea');
    const ar = area.getBoundingClientRect();
    const gridRect = $('grid').getBoundingClientRect();
    const inside = (which, x, y) => {
      const b = which.getBoundingClientRect();
      return x >= b.left && x <= b.right && y >= b.top && y <= b.bottom;
    };
    let blank = null;
    for (let yy = gridRect.bottom - 6; yy > gridRect.top && !blank; yy -= 8) {
      for (let xx = gridRect.right - 6; xx > gridRect.left; xx -= 8) {
        if (!cells().some((c) => inside(c, xx, yy))) { blank = [xx, yy]; break; }
      }
    }
    if (!blank) { await log('B0 找不到空白点，跳过框选'); }
    else {
      const c1 = cells()[1];
      const r1 = c1.getBoundingClientRect();
      fire(area, 'mousedown', blank[0], blank[1]);
      fire(area, 'mousemove', r1.left + 6, r1.top + 6);
      fire(area, 'mouseup', r1.left + 6, r1.top + 6);
      await sleep(80);
      await log('B1 框选盖住两格 → 选中 ' + SEL.size + (SEL.size >= 2 ? ' PASS' : ' FAIL'));
      fire(area, 'mousedown', blank[0], blank[1]);
      fire(area, 'mouseup', blank[0], blank[1]);
      await sleep(60);
      await log('B2 点空白 → 选中 ' + SEL.size + (SEL.size === 0 ? ' PASS' : ' FAIL'));
    }

    // 3) 拖动排序：把第一格拖到第三格上
    if (cells().length >= 3) {
      const before = order();
      const from = cells()[0];
      const rf = from.getBoundingClientRect();
      const to = cells()[2];
      const rt = to.getBoundingClientRect();
      fire(from, 'mousedown', rf.left + 12, rf.top + 12, { ctrlKey: true });
      fire(window, 'mousemove', rf.left + 40, rf.top + 30);
      fire(window, 'mousemove', rt.left + rt.width / 2, rt.top + rt.height / 2);
      const mark = document.querySelector('.dropMark');
      await log('C1 拖动中出现投放框 ' + (mark && mark.style.display !== 'none' ? '显示 PASS' : '没显示 FAIL'));
      fire(window, 'mouseup', rt.left + rt.width / 2, rt.top + rt.height / 2);
      await sleep(600);
      const after = order();
      const changed = before.join(',') !== after.join(',');
      await log('C2 拖完顺序 ' + after.join(',') + ' → ' + (changed ? '换了 PASS' : '没变 FAIL'));
      // 拖回去
      const back = cells()[0];
      const rb = back.getBoundingClientRect();
      const first = cells().findIndex((c) => c.dataset.path.split('\\').pop() === before[0].split('\\').pop());
      if (first > 0) {
        const tgt = cells()[0];
        const rg = tgt.getBoundingClientRect();
        fire(back, 'mousedown', rb.left + 12, rb.top + 12, { ctrlKey: true });
        fire(window, 'mousemove', rb.left + 40, rb.top + 30);
        fire(window, 'mousemove', rg.left + rg.width / 2, rg.top + rg.height / 2);
        fire(window, 'mouseup', rg.left + rg.width / 2, rg.top + rg.height / 2);
        await sleep(600);
        await log('C3 拖回原位 ' + order().join(','));
      }
    }

    // 4) 页签：拖动换顺序 + 双击改名
    const tabs = () => Array.from(document.querySelectorAll('#tabs .tab:not(.add)'));
    if (tabs().length >= 3) {
      const titlesBefore = tabs().map((t) => t.textContent);
      const t0 = tabs()[0];
      const r0 = t0.getBoundingClientRect();
      const t2 = tabs()[2];
      const r2 = t2.getBoundingClientRect();
      fire(t0, 'mousedown', r0.left + 8, r0.top + 8);
      fire(window, 'mousemove', r0.left + 20, r0.top + 8);
      fire(window, 'mousemove', r2.left + r2.width / 2, r2.top + 8);
      const tm = document.querySelector('.tabMark');
      await log('D1 页签拖动出现标记 ' + (tm ? 'PASS' : 'FAIL'));
      fire(window, 'mouseup', r2.left + r2.width / 2, r2.top + 8);
      await sleep(700);
      const titlesAfter = tabs().map((t) => t.textContent);
      await log('D2 页签顺序 ' + titlesBefore.join('|') + ' → ' + titlesAfter.join('|') +
        (titlesBefore.join('|') !== titlesAfter.join('|') ? ' PASS' : ' FAIL'));
      // 拖回去
      const tA = tabs()[0];
      const rb0 = tA.getBoundingClientRect();
      const last = tabs()[tabs().length - 1].getBoundingClientRect();
      fire(tA, 'mousedown', rb0.left + 8, rb0.top + 8);
      fire(window, 'mousemove', rb0.left + 20, rb0.top + 8);
      fire(window, 'mousemove', last.left + 4, last.top + 8);
      fire(window, 'mouseup', last.left + 4, last.top + 8);
      await sleep(700);
      await log('D3 拖回后 ' + tabs().map((t) => t.textContent).join('|'));
    }

    // 5) 页签双击改名（直接在页签里出输入框，回车提交）
    const el = tabs()[0];
    if (el) {
      el.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
      await sleep(220);
      const input = el.querySelector('input.tabEdit');
      await log('E1 双击页签出现输入框 ' + (input ? 'PASS' : 'FAIL'));
      if (input) {
        input.value = (input.value || '页') + '·测';
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
        await sleep(500);
        await log('E2 回车后页名 ' + tabs().map((t) => t.textContent).join('|'));
        // 改回去
        const el2 = tabs()[0];
        el2.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
        await sleep(220);
        const input2 = el2.querySelector('input.tabEdit');
        if (input2) {
          input2.value = ST ? (el2.textContent || '').replace('·测', '') : '';
          input2.value = ST.titles[0] && ST.titles[0].endsWith('·测') ? ST.titles[0].slice(0, -3) : input2.value;
          input2.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
          await sleep(400);
        }
      }
    }

    // 6) 右键菜单的二级（自动排序 ▸）
    const g = $('grid');
    g.dispatchEvent(new MouseEvent('contextmenu', {
      bubbles: true, cancelable: true, clientX: gridRect.left + 4, clientY: gridRect.top + 4,
    }));
    await sleep(150);
    const sub = Array.from(document.querySelectorAll('#menu .mi.sub'));
    await log('F1 空白菜单出现二级项 ' + sub.length + (sub.length >= 2 ? ' PASS' : ' FAIL'));
    if (sub.length) {
      sub[0].dispatchEvent(new MouseEvent('mouseenter', { bubbles: false }));
      await sleep(150);
      const subItems = Array.from(document.querySelectorAll('#menu2 .mi'));
      await log('F2 二级菜单项 ' + subItems.map((m) => m.textContent).join('/') +
        (subItems.length >= 4 ? ' PASS' : ' FAIL'));
    }
    closeMenu();

    // 7) 全选本页 + 取消
    selectAllOnPage();
    await sleep(60);
    const all = cells().length;
    await log('G1 全选本页 ' + SEL.size + '/' + all + (SEL.size === all ? ' PASS' : ' FAIL'));
    clearSel();

    // 8) 条目右键：顺序与项名要跟原版 _cell_menu_widget 对得上
    const item = itemsOnPage()[0];
    await cellMenu({ clientX: gridRect.left + 6, clientY: gridRect.top + 6 }, item, false);
    await sleep(250);
    const milets = Array.from(document.querySelectorAll('#menu .mi')).map((m) => m.textContent);
    await log('H1 条目菜单 ' + milets.join('/'));
    const need = ['打开', '打开所在位置', '改个名字', '换个图标…', '固定到下方', '从面板移出', '刷新列表'];
    const miss = need.filter((n) => !milets.includes(n));
    await log('H2 原版项齐全 ' + (miss.length ? '缺 ' + miss.join(',') + ' FAIL' : 'PASS'));
    const pageMove = milets.filter((m) => m.startsWith('移到「'));
    await log('H3 移到「页名」 ' + pageMove.join('/') + (pageMove.length ? ' PASS' : '（本页无相邻页）'));
    closeMenu();

    // 9) 拖左上角改行列：先多一列少一行，再拖回来（自测态 Rust 不动窗口，只改配置）
    {
      const beforeCols = ST.layout.cols;
      const beforeRows = ST.layout.rows;
      const stepX = Math.max(8, ST.metrics.cellW + ST.layout.gapX);
      const stepY = Math.max(8, ST.metrics.cellH + ST.layout.gapY);
      const zx = 6;
      const zy = 40;
      fire(window, 'mousemove', zx, zy);
      await sleep(60);
      const cur = document.body.style.cursor;
      await log('I1 左上角变成斜向双箭头 ' + (cur === 'nesw-resize' ? 'PASS' : 'FAIL(' + cur + ')'));
      fire(window, 'mousedown', zx, zy);
      fire(window, 'mousemove', zx - Math.round(stepX), zy + Math.round(stepY));
      await sleep(500);
      const wantCols = beforeCols + 1;
      const wantRows = Math.max(1, beforeRows - 1);
      await log('I2 拖动中预览 ' + (RES ? RES.colsTo + '×' + RES.rowsTo : '没起') +
        (RES && RES.colsTo === wantCols && RES.rowsTo === wantRows ? ' PASS' : ' FAIL'));
      fire(window, 'mouseup', zx - Math.round(stepX), zy + Math.round(stepY));
      await sleep(900);
      await log('I3 松手后行列 ' + ST.layout.cols + '×' + ST.layout.rows +
        (ST.layout.cols === wantCols && ST.layout.rows === wantRows ? ' PASS' : ' FAIL'));
      // 拖回去：这次是「少一列、多一行」
      fire(window, 'mousedown', zx, zy);
      fire(window, 'mousemove', zx + Math.round(stepX), zy - Math.round(stepY));
      await sleep(300);
      fire(window, 'mouseup', zx + Math.round(stepX), zy - Math.round(stepY));
      await sleep(900);
      await log('I4 拖回原样 ' + ST.layout.cols + '×' + ST.layout.rows +
        (ST.layout.cols === beforeCols && ST.layout.rows === beforeRows ? ' PASS' : ' FAIL'));
    }

    // 10) 滚轮 / 方向键翻页（照原版 flip：到头绕回另一头）
    if (ST.pages > 1) {
      const p0 = PAGE;
      window.dispatchEvent(new WheelEvent('wheel', { deltaY: 120, bubbles: true }));
      await sleep(120);
      const p1 = PAGE;
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
      await sleep(120);
      const p2 = PAGE;
      await log('J1 滚轮往下翻到第 ' + (p1 + 1) + ' 页、方向键退回来 ' +
        (p1 === (p0 + 1) % ST.pages && p2 === p0 ? 'PASS' : 'FAIL(' + p0 + '>' + p1 + '>' + p2 + ')'));
    }

    // 11) 单击页签必须能切页 —— 这一下以前被「按住卡片拖窗口」吞掉了（Win32 的移动循环
    //     会吃掉 mouseup，切页那步永远等不到）；合成事件测不出窗口拖动，所以顺手查 drag_self
    //     有没有被误调用：点页签 0 次，点标题行空白 1 次。
    {
      const all = () => Array.from(document.querySelectorAll('#tabs .tab:not(.add)'));
      const before = await invoke('drag_calls');
      if (all().length < 2) await log('K0 只有一页，页签点击这项跳过');
      else {
        const t2 = all()[1];
        const r2 = t2.getBoundingClientRect();
        fire(t2, 'mousedown', r2.left + 8, r2.top + 8);
        fire(window, 'mouseup', r2.left + 8, r2.top + 8);
        await sleep(350);
        const used = (await invoke('drag_calls')) - before;
        await log('K1 单击第 2 个页签 → 第 ' + (PAGE + 1) + ' 页' +
          (PAGE === 1 ? ' PASS' : ' FAIL') + '｜误触拖动 ' + used +
          (used === 0 ? ' PASS' : ' FAIL'));
        const t1 = all()[0];
        const r1b = t1.getBoundingClientRect();
        fire(t1, 'mousedown', r1b.left + 8, r1b.top + 8);
        fire(window, 'mouseup', r1b.left + 8, r1b.top + 8);
        await sleep(350);
        const used2 = (await invoke('drag_calls')) - before - used;
        await log('K2 切回第 1 页 → 第 ' + (PAGE + 1) + ' 页' +
          (PAGE === 0 ? ' PASS' : ' FAIL') + '｜误触拖动 ' + used2 +
          (used2 === 0 ? ' PASS' : ' FAIL'));
        // 标题行上页签以外的那块空白：按住是要拖面板的（原版 tab_bar 空白）
        const nav = $('tabs').getBoundingClientRect();
        let spot = null;
        for (let x = nav.right - 3; x > nav.left; x -= 4) {
          if (!all().some((t) => {
            const b = t.getBoundingClientRect();
            return x >= b.left && x <= b.right;
          })) { spot = x; break; }
        }
        if (spot === null) await log('K3 标题行没有空白处，拖动这项跳过');
        else {
          const n0 = await invoke('drag_calls');
          fire($('tabs'), 'mousedown', spot, nav.top + 8);
          await sleep(250);
          const n1 = (await invoke('drag_calls')) - n0;
          fire(window, 'mouseup', spot, nav.top + 8);
          await sleep(120);
          await log('K3 标题行空白按住 → 拖动 ' + n1 + (n1 > 0 ? ' PASS' : ' FAIL'));
        }
      }
    }

    await log('DONE');
  } catch (e) {
    await log('ERROR ' + (e && e.message) + ' @ ' + (e && e.stack ? e.stack.split('\n')[1] : ''));
  }
};

/* ---------------------------------------------------------------- 壳项图标盯梢
   照原版 DeskBook._watch_shell_icons：回收站这类壳项的图会跟着状态变（清空 → 空桶），
   面板自己不知道，所以每 3 秒对一次 DefaultIcon 签名，变了就原地换图，
   不整盘重载（不动选中、不动当前页）。签名由后端 shell_icon_sig 算。 */
const SHELL_SIG = new Map();

function shellPathsHere() {
  const out = new Set();
  try {
    if (typeof ST === 'object' && ST) {
      (ST.items || []).forEach((i) => out.add(i.path));
      (ST.dock || []).forEach((i) => out.add(i.path));
    }
  } catch (e) { /* 板子窗口里没有 ST */ }
  try {
    if (typeof BV === 'object' && BV) (BV.items || []).forEach((i) => out.add(i.path));
  } catch (e) { /* 主面板窗口里没有 BV */ }
  return [...out].filter((p) => typeof p === 'string' && p.startsWith('::'));
}

function customIconOf(path) {
  const list = (typeof ST === 'object' && ST ? [...(ST.items || []), ...(ST.dock || [])] : []);
  const it = list.find((x) => x.path === path);
  if (it && it.icon) return true; // 换过自定义图标的，不动它
  return false;
}

async function refreshShellIcon(path) {
  if (customIconOf(path)) return;
  ICONS.delete(path);
  BICONS.delete(path);
  document.querySelectorAll('.cell').forEach((el) => {
    if (el.dataset.path !== path || !el.isConnected) return;
    loadIcon(path).then((url) => {
      const pic = el.querySelector('.pic');
      if (!pic || !el.isConnected) return;
      pic.innerHTML = '';
      if (url) {
        const img = document.createElement('img');
        img.src = url;
        img.style.width = '100%';
        img.style.height = '100%';
        pic.appendChild(img);
      } else {
        const t = document.createElement('div');
        t.className = 'todo';
        pic.appendChild(t);
      }
    });
  });
  document.querySelectorAll('.bcell').forEach((cell) => {
    if (cell.dataset.path !== path || !cell.isConnected) return;
    bLoadIcon(path).then((url) => {
      if (!url || !cell.isConnected) return;
      const img = cell.querySelector('img');
      if (img) {
        img.src = url;
        return;
      }
      const ph = cell.querySelector('.bph');
      if (ph) ph.remove();
      const ni = document.createElement('img');
      ni.draggable = false;
      ni.alt = '';
      ni.src = url;
      cell.insertBefore(ni, cell.firstChild);
    });
  });
}

async function watchShellIcons() {
  for (const p of shellPathsHere()) {
    let sig = '';
    try {
      sig = await invoke('shell_icon_sig', { path: p });
    } catch (e) {
      continue;
    }
    const old = SHELL_SIG.get(p);
    SHELL_SIG.set(p, sig);
    if (old === undefined || old === sig) continue;
    await refreshShellIcon(p);
  }
}

/* 点了「清空回收站 / 全部还原」之后立刻查一次（脚本写完 DefaultIcon 要一点时间），
   过 2.5 秒再补一次，不指望 3 秒定时器那一下正好赶上。 */
function afterShellVerb() {
  setTimeout(() => { watchShellIcons().catch(() => {}); }, 700);
  setTimeout(() => { watchShellIcons().catch(() => {}); }, 3200);
}

if (!TRAY_MODE && !GEAR_MODE && !HELP_MODE && !PICK_MODE) {
  setInterval(() => { watchShellIcons().catch(() => {}); }, 3000);
}

if (TRAY_MODE) {
  trayMenuBoot().catch((e) => {
    document.body.innerHTML = `<pre style="color:#f88;padding:12px;font-size:11px">菜单启动失败：${e}</pre>`;
  });
} else if (CFG_MODE) {
  cfgBoot().catch((e) => {
    document.body.innerHTML = `<pre style="color:#f88;padding:12px;font-size:11px">配置窗口启动失败：${e}</pre>`;
  });
} else if (GRID_MODE) {
  gridPreviewBoot();
} else if (GEAR_MODE) {
  gearBoot().catch((e) => {
    document.body.innerHTML = `<pre style="color:#f88;padding:12px;font-size:11px">浮层启动失败：${e}</pre>`;
  });
} else if (HELP_MODE) {
  helpBoot().catch((e) => {
    document.body.innerHTML = `<pre style="color:#f88;padding:12px;font-size:11px">说明窗口启动失败：${e}</pre>`;
  });
} else if (PICK_MODE) {
  pickBoot().catch((e) => {
    document.body.innerHTML = `<pre style="color:#f88;padding:12px;font-size:11px">挑选窗口启动失败：${e}</pre>`;
  });
} else if (BOARD_INDEX === null) {
  boot().catch((e) => {
    document.body.innerHTML = `<pre style="color:#f88;padding:12px;font-size:11px">启动失败：${e}</pre>`;
  });
} else {
  boardBoot().catch((e) => {
    document.body.innerHTML = `<pre style="color:#f88;padding:12px;font-size:11px">板子启动失败：${e}</pre>`;
  });
}






