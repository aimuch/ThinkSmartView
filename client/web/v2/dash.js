// 仪表盘（设计画布第 35 块）：首页布局选「仪表盘」时，顶上换成页签（首页、家居、日程、对话），
// 「对话」就是原来的首页（app.js 的 main）。数据都是页面已有的：ui.*（app.js）和 window.miApi（home.js 的米家）。
// 每秒看一次要不要重画，内容没变不动 DOM（和 home.js 的磁贴一样），设备上很省。对话一开始（叫醒、在想、在说）
// 自动切到「对话」，说完 8 秒回到原来那一页。
(() => {
// tab：现在看的页，页面打开时是「外观」里选的默认页（looks.dash_default），之后点哪页是哪页
const D = { tab: null, talk: false, idleAt: 0, room: '全屋', cost: null, costAt: 0, sig: {}, month: 0, day: null, placed: '' };
const portrait = () => innerHeight > innerWidth;

const on = () => !!(ui.looks && ui.looks.layout === 'dashboard');
const mi = () => (window.miApi && window.miApi.view()) || null;
const n0 = v => (v === null || v === undefined ? '?' : Math.round(v));
function set(id, html) {
  if (D.sig[id] === html) return;
  D.sig[id] = html;
  const box = $(id);
  box.innerHTML = html;
  if (id === 'dTimers' || id === 'dAlarm') updateCountdowns(box);
  if (id === 'dMedia') muTick();
}
const head = (ic, title, small = '') => `<div class="dc-h"><span class="dc-ic">${ic}</span><b>${title}</b>${small ? `<small>${esc(small)}</small>` : ''}</div>`;
const WD = ['日', '一', '二', '三', '四', '五', '六'];

function setTab(t) {
  D.tab = t;
  apply();
  refreshClocks();
  // 先把页签和那一页换过来画出去，内容（没变的不动）下一帧再补：点下去到看见换页少 50 多毫秒
  requestAnimationFrame(() => setTimeout(() => { if (D.tab === t) { render(); loadCost(); } }, 0));
}
function apply() {
  const dash = on();
  if (dash && !D.tab) D.tab = (ui.looks.dash_default in { home: 1, smart: 1, plan: 1, tools: 1, chat: 1 }) ? ui.looks.dash_default : 'home';
  document.body.classList.toggle('dash-on', dash);
  const shown = D.talk ? 'chat' : (D.tab || 'home');
  const want = dash ? shown : '';
  // 值没变也重设，body 上挂着的样式就全部重算、整屏重画（每 2 秒一次，这台机器上是 CPU 画的）：变了才写
  if (document.body.dataset.dash !== want) document.body.dataset.dash = want;
  document.querySelectorAll('#dashTabs [data-dt]').forEach(b => {
    const selected = b.dataset.dt === shown;
    if (selected !== b.classList.contains('on')) {
      b.classList.toggle('on', selected);
      if (selected) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
    }
  });
  document.querySelectorAll('.dash-pane').forEach(p => {
    const show = p.dataset.dp === shown;
    if (show === p.classList.contains('on')) return;
    // 藏着的页还排着版（looks.css），滚到哪儿会留着：离开时回到顶上，下次进来从头看
    if (!show) for (const el of [p, ...p.querySelectorAll('.dg, .dp-mid')]) if (el.scrollTop) el.scrollTop = 0;
    p.classList.toggle('on', show);
  });
  if (window.miApi) window.miApi.visible(dash && shown === 'smart' && !document.hidden);
}

/* ---- 首页 ---- */
// 空气质量的颜色：优、良是绿的，轻度污染黄的，再差红的（原来一律绿色，「严重污染」也是）
const airClass = a => /优|良/.test(a) ? 'd-ok' : /轻度/.test(a) ? 'd-warn' : 'd-bad';
// 天气服务都连不上时网关给的是上一次的（设计画布第 56 块）
const staleText = m => m < 60 ? `${m} 分钟前的` : `${Math.floor(m / 60)} 小时前的`;
function weather() {
  const w = ui.today && ui.today.weather, now = new Date(), lunar = ui.today && ui.today.lunar;
  const t = w && w.today || {};
  return `<div class="dw-top"><div><div class="dw-time" id="dTime">${pad(now.getHours())}:${pad(now.getMinutes())}</div>` +
    `<div class="dm dw-two"><span>${now.getMonth() + 1}月${now.getDate()}日 周${WD[now.getDay()]}</span>${lunar && lunar.text ? `<span>${esc(lunar.text)}</span>` : ''}</div></div>` +
    (w ? `<div class="dw-now"><span class="dw-ic">${esc(w.icon || '')}</span><b>${n0(w.temp)}°</b><span class="dm dw-two"><span>${esc(w.place || '')}</span><span>${esc(w.text || '')}</span></span></div>` : '') + '</div>' +
    (w ? `<div class="dm dw-row"><span>${n0(t.min)}° / ${n0(t.max)}°</span>${t.rain !== null && t.rain !== undefined ? `<span>降水 ${n0(t.rain)}%</span>` : ''}${w.air ? `<span class="${airClass(w.air)}">空气${esc(w.air)}</span>` : ''}${w.stale_min ? `<span class="dw-stale">${staleText(w.stale_min)}</span>` : ''}</div>`
      : `<div class="dm">${esc((ui.today && ui.today.weather_error) || '天气还没取到')}</div>`);
}
function todoItems(max) {
  const l = ui.lists && ui.lists.lists;
  if (!l) return [];
  const out = [];
  for (const name of Object.keys(l).sort((a, b) => (a === '购物清单' ? -1 : b === '购物清单' ? 1 : 0)))
    for (const x of l[name]) if (!x.done) out.push({ list: name, text: x.text });
  return out.slice(0, max);
}
function todo() {
  if (!ui.lists?.lists) return head('✓', '待办') + '<div class="dm">等待清单同步</div>';
  const items = todoItems(3);
  return head('✓', '待办', Object.keys(ui.lists.lists).join(' · ')) +
    (items.length ? items.map(x => `<button class="d-todo" data-check="${esc(x.list)}" data-text="${esc(x.text)}"><i></i>${esc(x.text)}</button>`).join('')
      : '<div class="dm">没有待办。说「把牛奶加到购物清单」</div>');
}
function alarmRows(max) {
  const a = ui.alarms;
  return a && a.items ? a.items.slice(0, max).map(v =>
    `<div class="d-ev"><b>${v.kind === 'timer' ? `<span data-left="${v.at}"></span>` : dayText(v.at) + ' ' + hhmm(v.at)}</b>${esc(v.label || ({ alarm: '闹钟', reminder: '提醒', timer: '倒计时', broadcast: '天气播报' }[v.kind] || ''))}</div>`).join('') : '';
}
function alarms() {
  const rows = alarmRows(4);
  // 倒数日、今天的药（工具箱；点一下打开那一页）
  const days = (window.daysInfo ? window.daysInfo() : []).map(x => `<div class="d-tl${x.hot ? ' hot' : ''}" data-days="${x.k}"><b>${esc(x.short)}</b><span>${x.icon} ${esc(x.label)}</span><i>${x.k === 'cd' ? '倒数日' : '吃药'}</i></div>`).join('');
  const count = ui.alarms.missed?.length;
  const missed = count ? `<button class="d-missed" data-missed>错过 ${count} 条 ›</button>` : '';
  return `<div class="dc-h"><span class="dc-ic">⏰</span><b>闹钟和提醒</b>${missed}</div>` + (rows || days ? (rows || '') + days : '<div class="dm">没有闹钟。说「明早 7 点叫我」</div>');
}
function brief() {
  const w = ui.today?.weather, t = w?.today || {};
  const lists = ui.lists?.lists, all = lists ? Object.values(lists).flat() : [];
  const done = all.filter(x => x.done).length, remaining = all.length - done;
  const now = new Date(), data = agenda(now);
  const today = data.byDay.get(data.start) || [], next = data.items[0];
  const when = next ? dayText(+next.at / 1000) + ' ' + hhmm(+next.at / 1000) : '';
  const summary = (window.daysInfo ? window.daysInfo() : []).map(x => x.say).join(' · ');
  const tip = !w ? '查看天气' : w.stale_min ? staleText(w.stale_min) : t.rain >= 50 ? '出门带伞'
    : /差|污染/.test(w.air) ? '少开窗' : t.max - t.min >= 8 ? '早晚添衣' : w.text || '天气预报';
  const avatar = window.dashAvSrc && window.dashAvSrc(false);
  const tile = (action, title, value, note, progress = '') =>
    `<button data-brief="${action}"><small>${title}<i aria-hidden="true">›</i></small><b>${esc(value)}</b><span>${esc(note)}</span>${progress}</button>`;
  return `<div class="db-top"><span class="d-orb big"><img alt=""${avatar ? ` src="${esc(avatar)}"` : ''}></span><div><div class="db-hi">${esc($('greet').textContent)}！</div>` +
    `<div class="dm db-say">${esc(summary || (next ? '下一项 · ' + when + ' ' + next.title : '接下来没有安排'))}</div></div></div>` +
    '<div class="db-boxes">' +
    tile('plan', '我的日程', today.length ? '今天 ' + today.length + ' 项' : '查看安排', today.length ? '下一项 ' + hhmm(+next.at / 1000) : '闹钟 · 播报') +
    tile('weather', '天气', tip, w && t.min != null && t.max != null ? n0(t.min) + '° 至 ' + n0(t.max) + '°' : '逐小时预报') +
    tile('lists', '清单', !lists ? '等待同步' : remaining ? remaining + ' 项待办' : all.length ? '都办完了' : '还没有待办',
      all.length ? '已完成 ' + done + ' / ' + all.length : '查看清单',
      all.length ? `<div class="d-bar"><i style="transform:scaleX(${done / all.length})"></i></div>` : '') + '</div>';
}
function devTile(c) {
  const api = window.miApi, s = c.state || {};
  const sw = c.controls && c.controls.power && c.online ? `<span class="d-sw${api.isOn(c) ? ' on' : ''}"></span>` : '';
  const bars = [];
  if (s.brightness !== undefined && api.isOn(c)) bars.push(`<div class="d-bar"><i style="transform:scaleX(${(s.brightness || 0) / 100})"></i></div>`);
  // 第一行图标和名字（名字要看得全），第二行状态和开关
  return `<button class="d-dev${api.isOn(c) ? ' on' : ''}${c.online ? '' : ' off'}" data-dev="${esc(c.id)}"><div class="dd-r"><span class="dd-ic">${api.icon(c.kind, 20)}</span>` +
    `<b>${esc(c.name)}</b></div><div class="dd-r"><span class="dm${api.isOn(c) ? ' d-ok' : ''}">${esc(c.online ? c.summary : '离线')}</span>${sw}</div>${bars.join('')}</button>`;
}
function devices() {
  const v = mi(), lightTiles = window.igApi && window.igApi.lightTiles ? window.igApi.lightTiles() : '';
  const all = v && v.account && window.miApi ? v.rooms.flatMap(r => r.cards) : [];
  const favs = (v && v.favorites && v.favorites.length ? v.favorites : all).slice(0, 6);
  if (favs.length) return head('⌂', '常用设备', `米家 · ${all.filter(c => c.online).length} 个在线`) + `<div class="d-devs">${favs.map(devTile).join('')}</div>`;
  // 米家没登录、或者里面没设备：有蓝牙灯就放蓝牙灯（以前这么大一块只写一句「米家里还没有设备」）
  const few = (lightTiles.match(/data-light=/g) || []).length <= 2 ? ' two' : '';   // 只有一两盏：两列，名字放得下
  if (lightTiles) return head('⌂', '常用设备', '蓝牙灯') + `<div class="d-devs${few}">${lightTiles}</div>` +
    (v && v.account ? '' : '<button class="d-empty d-empty-sm" data-open="home">＋ 连上米家，家里的灯、插座、空调也放到这里</button>');
  return head('⌂', '常用设备') + emptyState('⌂', v && v.account ? '米家里还没有设备' : '还没连上米家',
    v && v.account ? '在米家 App 里加好设备，过一会儿就会出现在这里' : '用米家 App 扫一下码，常用的灯、插座、空调就放在这里，点一下就开关',
    v && v.account ? '' : '<button class="d-cta" data-open="home">扫码连米家</button>');
}
// 空着的时候：图标、一句话、一行说明、一个按钮，放在卡片正中（不是左上角一行小字）
const emptyState = (ic, title, sub, btn = '') => `<div class="d-blank"><span class="d-blank-ic">${ic}</span><b>${title}</b><span class="dm">${sub}</span>${btn}</div>`;
function scenes() {
  const x = (ui.scenes && ui.scenes.scenes) || [];
  return head('✦', '场景') + (x.length ? `<div class="d-scenes">${x.slice(0, 4).map(sc => `<button data-scene="${esc(sc.name)}"><b>${esc(sc.name)}</b><span class="dm">${esc(sc.steps)}</span></button>`).join('')}</div>`
    : '<div class="dm">说「以后我说『我出门了』，就把灯和空调都关了」，就会多一个场景</div>');
}
function media() {
  const m = ui.media || {}, now = m.playing, mu = window.musicApi;
  if (now && now.kind === 'music' && mu) {          // 音乐（设计画布第 58 块）：封面、歌名、进度、按钮、下一首
    const [ic, modeName] = mu.modes[now.mode] || mu.modes.loop;
    return head('▶', '媒体', now.list ? `${now.list} · ${now.index}/${now.count}` : `${now.index}/${now.count}`) +
      `<div class="dm-row">${mu.cover(now, 'dm-cover')}<div class="dm-tx"><b>${esc(now.name)}</b><div class="dm">${esc([now.artist, now.album].filter(Boolean).join(' · ')) || (now.paused ? '暂停了' : '正在放')}</div></div></div>` +
      mu.progress(now, true) +
      `<div class="dm-ctl"><button data-mact="mode" aria-label="${modeName}" title="${modeName}">${ic}</button><button data-mact="prev" aria-label="上一首">⏮</button>` +
      `<button class="pp" data-mact="toggle" aria-label="${now.paused ? '继续' : '暂停'}">${now.paused ? '▶' : '❚❚'}</button><button data-mact="next" aria-label="下一首">⏭</button><button data-mact="stop" aria-label="停">■</button></div>` +
      (now.next ? `<div class="dm dm-next">下一${now.media === 'video' ? '集' : '首'} <b>${esc(now.next.name)}</b></div>` : '');
  }
  if (now) {
    const left = now.ends ? Math.max(0, Math.round((now.ends - Date.now() / 1000) / 60)) : null;
    return head('▶', '媒体', '正在放') + `<div class="dm-row"><span class="dm-cover"></span><div><b>${esc(now.name)}</b><div class="dm">${now.kind === 'radio' ? '电台直播' : left !== null ? `还有 ${left} 分钟停` : '一直放'}</div></div>` +
      '<button class="da-mic small" data-media="stop" aria-label="停">❚❚</button></div>';
  }
  // 卡片窄：分区一行排下去（儿童区在前、带黄边），没有分区时才放电台
  const secs = ((m.music || {}).ready && (m.music.sections || [])) || [];
  const chips = secs.length ? secs.slice(0, 8).map(x => `<button data-msec="${esc(x.id)}" class="${x.kid ? 'kid' : ''}">${esc(x.name)}${x.lesson ? `<small>${x.lesson}</small>` : ''}</button>`).join('')
    : (m.stations || []).slice(0, 3).map(s => `<button data-media="${esc(s.id)}">${esc(s.name)}</button>`).join('');
  if (!chips) return head('▶', '媒体') + '<button class="dp-link" data-media-settings>选择音乐、电台或助眠声 ›</button>';
  return head('▶', '媒体', secs.length ? '黄边是儿童区' : '') + `<div class="d-chips dm-secs">${chips}</div>`;
}
function nums() {
  const v = mi(), plugs = v && v.account ? v.rooms.flatMap(r => r.cards).filter(c => c.state && typeof c.state.power_w === 'number') : [];
  const watts = plugs.reduce((a, c) => a + c.state.power_w, 0);
  const k = ui.kids;
  const cells = [];
  if (D.cost !== null) cells.push(`<div><b>${esc(D.cost)}</b><span class="dm ai-ink">大模型费用</span></div>`);
  if (k && k.enabled) cells.push(`<div><b>${k.used_minutes}<small> 分</small></b><span class="dm">孩子聊了</span></div>`);
  if (plugs.length) cells.push(`<div><b>${Math.round(watts)}<small> W</small></b><span class="dm">插座正在用电</span></div>`);
  const lists = ui.lists?.lists;
  if (lists && !cells.length) {
    const tasks = Object.values(lists).flat();
    if (tasks.length) cells.push(`<div><b>${tasks.filter(x => x.done).length}</b><span class="dm">已完成</span></div>`,
      `<div><b>${tasks.filter(x => !x.done).length}</b><span class="dm">待办</span></div>`);
  }
  return head('◷', '今天') + (cells.length ? `<div class="d-nums">${cells.join('')}</div>` : '<div class="dm">有用量后，这里会显示模型费用和设备统计。</div>');
}

/* ---- 首页的卡片：按「外观」里的顺序和开关摆（looks.dash_cards，设计画布第 36 块） ----
   横屏三列：早安小结、常用设备这两张宽的在中间，其余按顺序前一半在左、后一半在右；竖屏按顺序往下排，小卡片两张一行 */
const CARDS = { wx: ['dWx', weather], todo: ['dTodo', todo], alarm: ['dAlarm', alarms], brief: ['dBrief', brief],
  dev: ['dDev', devices], scene: ['dScene', scenes], media: ['dMedia', media], nums: ['dNums', nums],
  // 工作台、蓝牙灯（work.js，设计画布第 38 块）
  work: ['dWork', () => window.igApi ? window.igApi.workCard(head) : ''], lights: ['dLights', () => window.igApi ? window.igApi.lightsCard(head) : ''] };
const WIDE = { brief: 1, dev: 1 };
for (const [k, [id]] of Object.entries(CARDS)) {
  const el = document.createElement('div');
  el.className = 'dc' + (k === 'wx' ? ' dc-wx' : k === 'brief' ? ' dc-brief' : '') + (WIDE[k] ? ' dc-wide' : '');
  el.id = id; el.hidden = true;
  $('dhM').appendChild(el);
}
// 「常用设备」在放蓝牙灯（米家没设备）：右边那张「蓝牙灯」卡片就不再放一遍
function devShowsLights() {
  const v = mi();
  const mine = v && v.account && window.miApi ? v.rooms.some(r => r.cards.length) : false;
  return !mine && !!(window.igApi && window.igApi.lightTiles && window.igApi.lightTiles());
}
function shownCards() {
  const list = (ui.looks && ui.looks.dash_cards) || Object.keys(CARDS).map(id => ({ id, on: true }));
  const ids = list.filter(c => c.on && CARDS[c.id]).map(c => c.id);
  return ids.includes('dev') && devShowsLights() ? ids.filter(k => k !== 'lights') : ids;
}
function placeHome(ids) {
  const key = ids.join(',') + (portrait() ? '|p' : '|l');
  if (key === D.placed) return;
  D.placed = key;
  const L = $('dhL'), M = $('dhM'), R = $('dhR');
  for (const [k, [id]] of Object.entries(CARDS)) { $(id).hidden = !ids.includes(k); $(id).classList.remove('dc-grow', 'dc-span'); }
  if (portrait()) {       // 竖屏小卡片两张一行：落单的那张（后面是宽卡片，或者是最后一张）占满一行
    let run = [];
    const close = () => { if (run.length % 2) $(CARDS[run[run.length - 1]][0]).classList.add('dc-span'); run = []; };
    for (const k of ids) { if (WIDE[k]) close(); else run.push(k); }
    close();
  }
  let cols;
  if (portrait()) cols = [[], ids, []];
  else {
    const wide = ids.filter(k => WIDE[k]), small = ids.filter(k => !WIDE[k]);
    if (wide.length) { const h = Math.ceil(small.length / 2); cols = [small.slice(0, h), wide, small.slice(h)]; }
    else { const t = Math.ceil(small.length / 3); cols = [small.slice(0, t), small.slice(t, 2 * t), small.slice(2 * t)]; }
  }
  [L, M, R].forEach((col, i) => {
    cols[i].forEach(k => col.appendChild($(CARDS[k][0])));
    col.hidden = !cols[i].length;
    if (!portrait() && cols[i].length) $(CARDS[cols[i][cols[i].length - 1]][0]).classList.add('dc-grow');
  });
  $('dash').querySelector('[data-dp="home"]').dataset.cols = String(cols.filter(c => c.length).length);
}
function home() {
  const shown = shownCards();
  placeHome(shown);
  for (const k of shown) set(CARDS[k][0], CARDS[k][1]());
  document.body.classList.toggle('dash-media', shown.includes('media'));   // 首页有「音乐和电台」卡片：顶上的播放条就不用了
}

/* ---- 家居：左边房间栏（能上下滑、能拖宽），右边场景一行、分类计数、按房间的设备 ---- */
function smart() {
  const v = mi();
  // 家居只放米家（设计画布第 75 块）：智能中枢在工作台里
  const pane = document.querySelector('.dash-pane[data-dp="smart"]');
  const none = !v || !v.account || !v.rooms.some(r => r.cards.length);
  pane.classList.toggle('empty', none);
  if (none) {   // 没登录、或者米家里没设备：整页一张卡片说清楚，不再是左边一条窄栏、右边一大片空
    const lt = window.igApi && window.igApi.lightTiles ? window.igApi.lightTiles() : '';
    set('dHomeRooms', ''); set('dKinds', ''); set('dSceneBar', '');
    set('dRooms', `<div class="dc d-blank-card">${!v || !v.account
      ? emptyState('⌂', '还没连上米家', '用米家 App 扫一下码，家里的灯、插座、空调、窗帘按房间出现在这里，也能直接说「打开客厅的灯」', '<button class="d-cta" data-open="home">扫码连米家</button>')
      : emptyState('⌂', '米家里还没有设备', '在米家 App 里加好设备，过一会儿就会按房间出现在这里')}</div>` +
      (lt ? `<div class="dc"><div class="dc-h"><span class="dc-ic">✦</span><b>蓝牙灯</b></div><div class="d-devs wide">${lt}</div></div>` : ''));
    return;
  }
  const all = v.rooms.flatMap(r => r.cards), home = (v.homes || []).find(h => h.id === v.home_id);
  const rooms = ['全屋', ...v.rooms.map(r => r.name)];
  if (!rooms.includes(D.room)) D.room = '全屋';
  const haBtn = window.miApi && window.miApi.haOn && window.miApi.haOn() ? '<button class="d-ha" data-openha="1">Home Assistant ›</button>' : '';   // 设计画布第 84 块
  set('dHomeRooms', haBtn + `<b class="dh-name">${esc(home ? home.name : '我的家')}</b><span class="dm d-ok">● ${all.filter(c => c.online).length} / ${all.length} 在线</span>` +
    `<div class="ds-roomlist">${rooms.map(r => `<button class="d-room${r === D.room ? ' on' : ''}" data-room="${esc(r)}">${esc(r)}` +
      `<small>${r === '全屋' ? all.length : v.rooms.find(x => x.name === r).cards.length}</small></button>`).join('')}</div>`);
  const sc = (ui.scenes && ui.scenes.scenes) || [];
  set('dSceneBar', sc.map(x => `<button data-scene="${esc(x.name)}">✦ ${esc(x.name)}</button>`).join(''));
  $('dSceneBar').hidden = !sc.length;
  const scope = D.room === '全屋' ? all : v.rooms.find(r => r.name === D.room).cards;
  const kinds = [['light', '灯', () => `${scope.filter(x => x.kind === 'light' && window.miApi.isOn(x)).length} 个开着`],
    ['plug', '插座', () => { const w = scope.filter(x => x.kind === 'plug' && x.state && typeof x.state.power_w === 'number').reduce((a, x) => a + x.state.power_w, 0); return w ? `正在用 ${Math.round(w)} W` : `${scope.filter(x => x.kind === 'plug' && window.miApi.isOn(x)).length} 个开着`; }],
    ['sensor', '传感器', () => { const t = scope.find(x => x.state && typeof x.state.temp === 'number'); return t ? `${t.state.temp}°${typeof t.state.humidity === 'number' ? ' · ' + t.state.humidity + '%' : ''}` : ''; }],
    ['cover', '窗帘', () => `${scope.filter(x => x.kind === 'cover' && window.miApi.isOn(x)).length} 个开着`],
    ['climate', '空调暖气', () => `${scope.filter(x => x.kind === 'climate' && window.miApi.isOn(x)).length} 个开着`]]
    .map(([k, name, sub]) => [k, name, scope.filter(x => x.kind === k).length, sub]).filter(x => x[2]).slice(0, 4);
  set('dKinds', kinds.map(([k, name, count, sub]) => `<div class="dc d-kind"><span class="dd-ic">${window.miApi.icon(k, 22)}</span><b>${name} ${count}</b><span class="dm">${sub()}</span></div>`).join(''));
  $('dKinds').style.gridTemplateColumns = `repeat(${Math.max(1, kinds.length)}, minmax(0, 1fr))`;
  const shown = D.room === '全屋' ? v.rooms : v.rooms.filter(r => r.name === D.room);
  set('dRooms', shown.map(r => `<div class="dc d-roomcard"><div class="dc-h"><b>${esc(r.name)}</b><small>${r.cards.length} 个设备 · ${r.cards.filter(c => window.miApi.isOn(c)).length} 个开着</small></div>` +
    `<div class="d-devs wide">${r.cards.map(devTile).join('')}</div></div>`).join('') || '<div class="dc dm">这个房间没有设备</div>');
}
// 房间栏的宽度：按住中间的竖条左右拖，横竖屏各记各的
const RZ = { min: 110, max: 380 };
function roomWidth(w) {
  const key = 'dashRoomW-' + (portrait() ? 'p' : 'l');
  if (w === undefined) { try { w = Number(localStorage.getItem(key)); } catch (e) { w = 0; } w = w || (portrait() ? 150 : 240); }
  else try { localStorage.setItem(key, String(w)); } catch (e) { /* private storage */ }
  $('dash').style.setProperty('--ds-w', Math.min(RZ.max, Math.max(RZ.min, w)) + 'px');
}
$('dRz').addEventListener('pointerdown', e => {
  const bar = e.currentTarget, left = $('dHomeRooms').getBoundingClientRect().left;
  bar.setPointerCapture(e.pointerId); bar.classList.add('drag');
  let w = 0;
  const move = ev => { w = Math.round(Math.min(RZ.max, Math.max(RZ.min, ev.clientX - left - 8))); $('dash').style.setProperty('--ds-w', w + 'px'); };
  const up = () => { bar.classList.remove('drag'); bar.removeEventListener('pointermove', move); if (w) roomWidth(w); };
  bar.addEventListener('pointermove', move);
  bar.addEventListener('pointerup', up, { once: true }); bar.addEventListener('pointercancel', up, { once: true });
});
roomWidth();

/* ---- 日程：月历、接下来（闹钟、提醒、天气播报、定时任务、作息排成一条时间线）、快捷倒计时、清单、留言 ---- */
const readAgenda = createAgendaCache();
function agenda(now) {
  const data = readAgenda(ui, now);
  if (D.day && (D.day < data.start || D.day >= data.end)) D.day = null;
  if (D.month && !D.day && D.monthOfYear !== now.getMonth()) D.month = 0;
  D.monthOfYear = now.getMonth();
  return data;
}
function calendar(now, data) {
  if (D.day) D.month = new Date(D.day).getMonth() === now.getMonth() ? 0 : 1;
  const first = new Date(now.getFullYear(), now.getMonth() + D.month, 1);
  const start = new Date(first);
  start.setDate(1 - ((first.getDay() + 6) % 7));
  const month = first.getMonth() + 1;
  let cells = '';
  for (let i = 0; i < 42; i++) {
    const d = new Date(start); d.setDate(start.getDate() + i);
    const key = +d, day = d.getDate(), other = d.getMonth() !== first.getMonth();
    if (i >= 35 && other) break;
    const hd = data.holiday(d), count = data.byDay.get(key)?.length || 0;
    const tag = hd ? (hd.off ? '休' : '班') : '';
    const label = (d.getMonth() + 1) + '月' + day + '日' + (hd ? ' ' + hd.name + tag : '') + (count ? ' ' + count + ' 项安排' : '');
    const cls = [other && 'o', key === data.start && 't', count && 'e', hd && (hd.off ? 'hol' : 'wk')].filter(Boolean).join(' ');
    cells += `<button class="${cls}" data-day="${key}" aria-pressed="${D.day === key}" aria-label="${esc(label)}"${key < data.start || d >= data.end ? ' disabled' : ''}>${day}${hd ? `<i class="dc-tag">${tag}</i>` : ''}</button>`;
  }
  const lunar = ui.today?.lunar?.text;
  set('dCal', `<div class="dc-h"><b>${first.getFullYear()} 年 ${month} 月</b><button class="dp-link" data-month="${1 - D.month}">${D.month ? '‹ 本月' : '下月 ›'}</button></div>` +
    `<div class="d-cal">${['一', '二', '三', '四', '五', '六', '日'].map(w => `<span>${w}</span>`).join('')}${cells}</div>` +
    `<div class="dm dp-legend"><span>有安排</span>${lunar ? '今天农历' + esc(lunar) : '点日期筛选'}</div>`);
}
function timeline(now, data) {
  const day = D.day && new Date(D.day);
  const monthStart = new Date(now.getFullYear(), now.getMonth() + 1, 1);
  const upcoming = D.month && !day ? data.items.filter(x => x.at >= monthStart && x.at < data.end) : data.items;
  const list = day ? data.byDay.get(D.day) || [] : upcoming.slice(0, 12);
  const title = day ? `${day.getMonth() + 1}月${day.getDate()}日 周${WD[day.getDay()]}` : D.month ? '下月安排' : '接下来';
  const hd = day && data.holiday(day);
  const sub = hd ? esc(hd.name) + (hd.off ? '放假' : '调休上班') : '';
  let html = `<div class="dc-h"><b>${title}</b><small>${sub}${sub ? ' · ' : ''}${!day && upcoming.length > 12 ? '前 ' : ''}${list.length} 项</small>` +
    (day || D.month ? '<button class="dp-link" data-month="0">看全部</button>' : '<button class="dp-link" data-schedule>管理闹钟</button>') + '</div>';
  if (!ui.alarms.synced) html += '<div class="d-warn">设备时间未同步，闹钟已暂停</div>';
  let last;
  for (const x of list) {
    const key = x.at.toDateString();
    if (!day && key !== last) {
      last = key;
      const relative = dayText(x.at / 1000);
      html += `<div class="d-dayh">${relative.length === 2 ? relative + ' · ' : ''}${x.at.getMonth() + 1}月${x.at.getDate()}日 周${WD[x.at.getDay()]}</div>`;
    }
    html += `<div class="dp-event"><time>${hhmm(x.at / 1000)}</time><div><b>${esc(x.title)}</b>` +
      `<small hidden></small></div><span>${esc(x.kind)}</span></div>`;
  }
  if (!list.length) html += `<div class="d-blank"><b>${day ? '这一天没有后续安排' : '暂时没有安排'}</b><span class="dm">说出时间和要做的事，例如「明早七点叫我」。</span>` +
    (day || D.month ? '<button class="d-cta" data-schedule>管理闹钟和提醒</button>' : '') + '</div>';
  set('dNext', html);
  const labels = $('dNext').querySelectorAll('.dp-event small');
  D.rows = list.map((item, i) => ({ item, label: labels[i] }));
  D.nextLabel = 0;
}
// 保留滚动位置、焦点和事件节点。只更新即将到来的安排，秒数不必对齐整分钟。
function updateLabels(now) {
  if (+now < D.nextLabel) return;
  D.nextLabel = Infinity;
  for (const {item, label} of D.rows) {
    const mins = Math.ceil((item.at - now) / 60000);
    const until = mins > 0 && mins < 60 ? '还有 ' + mins + ' 分钟' : '';
    const desc = [until, item.sub].filter(Boolean).join(' · ');
    if (label.textContent !== desc) label.textContent = desc;
    if (label.hidden === !!desc) label.hidden = !desc;
    if (mins > 0) D.nextLabel = Math.min(D.nextLabel, item.at - Math.min(mins - 1, 59) * 60000);
  }
}
function plan() {
  const now = new Date(), data = agenda(now);
  const lunar = ui.today?.lunar?.text;
  const changed = data !== D.calendar || D.displayedMonth !== D.month || D.lunar !== lunar;
  if (changed || D.selected !== D.day || D.synced !== ui.alarms.synced) {
    if (changed) calendar(now, data);
    else if (D.selected !== D.day) {
      for (const el of $('dCal').querySelectorAll('[data-day]')) {
        const selected = +el.dataset.day === D.day;
        if (selected !== (el.getAttribute('aria-pressed') === 'true')) el.setAttribute('aria-pressed', String(selected));
      }
    }
    timeline(now, data);
    D.lunar = lunar;
    D.calendar = data;
    D.selected = D.day;
    D.displayedMonth = D.month;
    D.synced = ui.alarms.synced;
  }
  updateLabels(now);
  if (D.planTimers === ui.alarms.items && D.lists === ui.lists && D.notes === ui.notes && D.date === data.start) return;
  D.planTimers = ui.alarms.items;
  D.lists = ui.lists;
  D.notes = ui.notes;
  D.date = data.start;
  const timers = ui.alarms.items.filter(v => v.kind === 'timer');
  set('dTimers', head('◷', '快捷倒计时', '点一下就开始') + `<div class="d-quick">${[3, 5, 10, 15, 30, 60].map(n => `<button data-timer="${n}">${n} 分</button>`).join('')}</div>` +
    timers.map(v => `<div class="d-tl"><b data-left="${v.at}"></b><span>${esc(v.label || '倒计时')}</span><i>${hhmm(v.at)} 响</i></div>`).join(''));
  // 清单（带进度）
  const l = ui.lists && ui.lists.lists;
  const all = l ? Object.values(l).flat() : [], done = all.filter(x => x.done).length;
  set('dPlanLists', head('✓', '清单', all.length ? `办完 ${done} / ${all.length}` : '') +
    (all.length ? `<div class="d-bar"><i style="transform:scaleX(${done / all.length})"></i></div>` : '') +
    (l ? Object.keys(l).map(name => `<div class="dp-list"><b>${esc(name)}<em class="li-scope${(ui.lists.scopes || {})[name] === 'family' ? ' fam' : ''}">${(ui.lists.scopes || {})[name] === 'family' ? '全家' : '这台'}</em></b>` +
      (l[name].length ? l[name].slice(0, 6).map(x => `<button class="d-todo${x.done ? ' done' : ''}" data-check="${esc(name)}" data-text="${esc(x.text)}" data-done="${x.done ? 1 : 0}"><i></i>${window.listItemText ? window.listItemText(x) : esc(x.text)}</button>`).join('') : '<div class="dm">空的</div>') + '</div>').join('')
      : '<div class="dm">清单还没取到</div>') + '<div class="d-chips"><button data-phone="1">手机看</button><button data-ask="购物清单里有什么">念一遍</button></div>');
  const notes = (ui.notes && ui.notes.notes) || [];
  set('dPlanNotes', head('✉', '留言', notes.length ? `${notes.length} 条` : '') +
    (notes.length ? notes.slice(0, 5).map(n => `<button class="d-note" data-note="${esc(n.id)}"><b>${n.from ? esc(n.from) + ' → ' : '→ '}${esc(n.to)}</b><span>${esc(n.text)}</span><i>点一下念</i></button>`).join('')
      : '<div class="dm">说「给爸爸留言：记得取快递」，留言会出现在这里和首页</div>'));
}

/* ---- 底部一条：随时能说话 ---- */
const ASK = ['明天下雨吗？', '放雨声半小时', '我有哪些闹钟', '讲个冷笑话'];
function ask() {
  const st = ui.status && ui.status.state;
  const sub = st === 'listening' ? '在听…' : st === 'thinking' ? '在想…' : st === 'speaking' ? '在说…'
    : ui.status && ui.status.mic === false ? '麦克风已关，拨开机身侧面的开关就能说话'
    : `我在呢，叫「${(ui.wake && ui.wake.primary) || '小麦小麦'}」或者点话筒`;
  if ($('dAskSub').textContent !== sub) $('dAskSub').textContent = sub;
  set('dAskChips', ASK.map(q => `<button data-ask="${esc(q)}">${esc(q)}</button>`).join(''));
}

/* ---- 工具（2026-12-12）：工具箱的每一样、专注、AI 讲题各一块，点一下直接打开那一样。以前挤在「日程」左上角，
   计算器、词典和日程没关系，找不到 ---- */
const APPS = [
  ['calc', '🧮', '科学计算', '加减乘除、函数、单位'],
  ['dict', '📖', '英语词典', '查词、发音、生词本'],
  ['sched', '🗓️', '课程表', '孩子一周的课'],
  ['fx', '💴', '汇率换算', '各国货币'],
  ['worldclock', '🌏', '世界时钟', '各地时间和天气'],
  ['tide', '🌊', '潮汐', '赶海、海钓看潮'],
  ['meds', '💊', '吃药提醒', '到点像闹钟一样响'],
  ['cd', '📅', '倒数日', '纪念日、考试、生日'],
  ['focus', '🍅', '专注', '番茄钟和自然声音'],
  ['tutor', '📝', 'AI 讲题', '拍题讲解、听写、错题本'],
];
function apps() {
  const live = {};
  for (const x of (window.daysInfo ? window.daysInfo() : [])) live[x.k] = { text: x.k === 'cd' ? `${x.label} · ${x.short}` : x.label, hot: x.hot };
  set('dApps', APPS.map(([k, ic, name, sub]) => `<button class="dc d-app${live[k] && live[k].hot ? ' hot' : ''}" data-app="${k}"><span class="d-app-ic">${ic}</span>` +
    `<span class="d-app-tx"><b>${name}</b><small>${esc(live[k] ? live[k].text : sub)}</small></span></button>`).join(''));
}
function render() {
  apply();
  if (!on() || D.talk || D.tab === 'chat') return;
  ask();
  if (D.tab === 'home') {
    home();
    // 在首页空闲时准备第一次月历，避免用户首次进入日程时先看到空面板。
    if (!D.calendar && !D.preparing && !document.hidden) {
      D.preparing = true;
      setTimeout(() => {
        D.preparing = false;
        if (on() && !D.talk && D.tab === 'home' && !D.calendar && activePanel() === 'home') plan();
      }, 600);
    }
  }
  if (D.tab === 'smart') smart();
  if (D.tab === 'plan') plan();
  if (D.tab === 'tools') apps();
}

async function loadCost() {
  if (DEMO !== null || !on() || D.tab !== 'home' || D.talk || document.hidden || !shownCards().includes('nums') || Date.now() - D.costAt < 10 * 60e3) return;
  D.costAt = Date.now();
  try {
    const d = await (await fetch('/api/billing')).json();
    if (d && d.ok !== false) {
      const sym = c => (d.currencies || {})[c] || c + ' ';
      const p = Object.entries(d.today || {}).filter(([, v]) => v > 0).map(([c, v]) => sym(c) + (v < 1 ? v.toFixed(2) : v.toFixed(1)));
      D.cost = p.length ? p.join(' + ') : '¥0';
    }
  } catch (e) { /* the hub is away: no number */ }
}

// 对话一开始切到「对话」页，回到待机 8 秒后切回来
function watchTalk() {
  if (!on()) return;
  const st = ui.status && ui.status.state;
  const busy = st && !['idle', 'sleep', 'offline'].includes(st) || !!(ui.photo);
  if (busy) { D.idleAt = 0; if (!D.talk && D.tab !== 'chat') { D.talk = true; apply(); } }
  else if (D.talk) {
    if (!D.idleAt) D.idleAt = Date.now();
    else if (Date.now() - D.idleAt > 8000) { D.talk = false; D.idleAt = 0; render(); }
  }
}

$('dashTabs').addEventListener('click', e => { const b = e.target.closest('[data-dt]'); if (b) { D.talk = false; setTab(b.dataset.dt); } });
$('dash').addEventListener('click', e => {
  const t = e.target;
  const ap = t.closest('[data-app]');
  if (ap) { const k = ap.dataset.app; return k === 'focus' ? openFocus(true) : k === 'tutor' ? openTutor(true) : openTools(true, k); }
  if (t.closest('[data-hpress]') && window.hubClick) return window.hubClick({ target: t });
  const hp = t.closest('[data-hpower]');
  if (hp && window.igApi) return window.igApi.toggleLight(hp.dataset.hpower);
  const hb = t.closest('[data-hub]');
  if (hb && window.igApi) return window.igApi.openLight(hb.dataset.hub);
  if (t.closest('[data-work]') && window.igApi) return window.igApi.openWork();
  const lt = t.closest('[data-light]');
  if (lt && window.igApi) return window.igApi.toggleLight(lt.dataset.light);
  const dev = t.closest('[data-dev]');
  if (dev && window.miApi) {
    const c = window.miApi.findCard(dev.dataset.dev);
    if (c && c.controls.power && c.online) window.miApi.control(c.id, c.kind === 'cover' ? (window.miApi.isOn(c) ? 'close' : 'open') : 'toggle');
    else if (c) window.miApi.openDetail(c.id);
    return;
  }
  const sc = t.closest('[data-scene]');
  if (sc) return post('/api/text', { text: sc.dataset.scene });
  const ck = t.closest('[data-check]');
  if (ck) return dailyPost('lists', { op: 'check', name: ck.dataset.check, items: [ck.dataset.text], done: ck.dataset.done !== '1' });
  if ((t.closest('[data-mact]') || t.closest('[data-mtag]') || t.closest('[data-msec]')) && window.musicApi) return window.musicApi.click(t);
  const md = t.closest('[data-media]');
  if (md) return dailyPost('media', md.dataset.media === 'stop' ? { stop: true } : { kind: 'radio', name: md.dataset.media });
  if (t.closest('[data-missed]')) return openSettingCard($('missedSettings'));
  if (t.closest('[data-schedule]')) return openSettingCard($('alarmList'));
  if (t.closest('[data-media-settings]')) return openSettingCard($('mediaCard'));
  const shortcut = t.closest('[data-brief]');
  if (shortcut) {
    const action = shortcut.dataset.brief;
    if (action === 'weather') return window.openWeather(true);
    if (action === 'lists') return openSettingCard($('listsCard'));
    D.month = 0; D.day = null; $('dNext').scrollTop = 0;
    return setTab('plan');
  }
  const dy = t.closest('[data-day]'), month = t.closest('[data-month]');
  if (dy || month) {
    if (month) D.month = Number(month.dataset.month);
    D.day = dy && D.day !== +dy.dataset.day ? +dy.dataset.day : null;
    if (D.day) D.month = new Date(D.day).getMonth() === new Date().getMonth() ? 0 : 1;
    $('dNext').scrollTop = 0;
    return plan();
  }
  const tm = t.closest('[data-timer]');
  if (tm) return post('/api/text', { text: `倒计时 ${tm.dataset.timer} 分钟` });
  const nt = t.closest('[data-note]');
  if (nt) return dailyPost('notes', { read: nt.dataset.note });
  if (t.closest('[data-phone]')) return $('listsPhone').click();
  const rm = t.closest('[data-room]');
  if (rm) { D.room = rm.dataset.room; return smart(); }
  if (t.closest('[data-openha]') && window.miApi) return window.miApi.openHome(true, 'ha');
  const op = t.closest('[data-open]');
  if (op && window.miApi) return window.miApi.openHome(true);
  const q = t.closest('[data-ask]');
  if (q) return post('/api/text', { text: q.dataset.ask });
  if (t.closest('#dMic')) return post('/api/wake');
});
if (window.miApi) window.miApi.longPress($('dash'), '[data-dev]', el => window.miApi.openDetail(el.dataset.dev));
if (window.miApi && window.igApi) window.miApi.longPress($('dash'), '[data-light]', el => window.igApi.openLight(el.dataset.light));
document.addEventListener('visibilitychange', () => document.hidden ? apply() : render());
document.addEventListener('screenchange', e => {
  if (on() && e.detail.visible && e.detail.view.startsWith('main/') && (e.detail.view === e.detail.from || !e.detail.from.startsWith('main/'))) render();
});

let n = 0;
setInterval(() => {
  watchTalk();
  if (!on()) { if (document.body.classList.contains('dash-on')) apply(); return; }
  const screen = window.screenNow?.();
  if (D.talk || D.tab === 'chat' || !screen?.visible || !screen.view.startsWith('main/')) return;
  if (++n % 2 === 0) render();
  if (n % 30 === 0) loadCost();
}, 1000);
window.dashTab = t => { if (!on()) return false; D.talk = false; setTab(t); return true; };   // 待机时有人走近：去选好的那页
window.dashRender = () => { render(); loadCost(); };
window.dashMedia = () => { if (on() && !D.talk && D.tab === 'home' && shownCards().includes('media')) set('dMedia', media()); };   // 放歌换了一首：只重画这张卡片
addEventListener('resize', () => { roomWidth(); render(); });
})();
