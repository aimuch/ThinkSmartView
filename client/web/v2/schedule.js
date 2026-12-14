/* ---- 定时任务、主动告警、翻译模式 (设计画布第 12 块) ---- */
const proPost = (kind, body) => DEMO === null ? postJson('/api/proactive/' + kind, body).then(r => { if (!r.ok && r.error) toast(r.error, 'error'); return r; }) : Promise.resolve({});
const DAYS_TEXT = { daily: '每天', workdays: '工作日', weekend: '周末', once: '只一次' };
let taskArmed = null;
function renderTasks() {
  const t = ui.tasks;
  if (!t) return;
  $('tasksCount').textContent = t.tasks.length ? `${t.tasks.length} 个` : '';
  $('tasksList').innerHTML = t.tasks.length ? t.tasks.map(x => `<div class="al"><div class="al-text"><b>${DAYS_TEXT[x.days] || ''} ${esc(x.time)}</b><span>${esc(x.prompt)}</span></div>` +
    `<button class="al-del ${taskArmed === x.id ? 'armed' : ''}" data-task="${esc(x.id)}">${taskArmed === x.id ? '确认删除' : '删除'}</button></div>`).join('')
    : '<div class="alarm-empty">还没有定时任务</div>';
}
$('tasksList').addEventListener('click', e => {
  const b = e.target.closest('[data-task]');
  if (!b) return;
  if (taskArmed !== b.dataset.task) { taskArmed = b.dataset.task; renderTasks(); setTimeout(() => { taskArmed = null; renderTasks(); }, 3000); return; }
  taskArmed = null; proPost('tasks', { delete: b.dataset.task });
});
function banners() {
  document.body.classList.toggle('has-banner', !$('alertBar').hidden || !$('trBar').hidden);
  document.body.classList.toggle('both-bars', !$('alertBar').hidden && !$('trBar').hidden);   // 两条都在：翻译条排在告警条下面
}
function renderAlertsUi() {
  const a = ui.alerts;
  if (!a) return;
  $('alertLeak').setAttribute('aria-checked', String(!!a.leak));
  $('alertDoor').setAttribute('aria-checked', String(!!a.door_night));
  $('alertRack').setAttribute('aria-checked', String(!!a.rack));
  $('alertsNow').textContent = a.sensors ? `米家 ${a.sensors} 个传感器` : '';
  $('alertBar').hidden = !a.alert;
  if (a.alert) { $('alertText').textContent = a.alert.text; $('alertTime').textContent = hhmm(a.alert.time); }
  banners();
}
$('alertLeak').addEventListener('click', () => proPost('alerts', { leak: !(ui.alerts && ui.alerts.leak) }));
$('alertDoor').addEventListener('click', () => proPost('alerts', { door_night: !(ui.alerts && ui.alerts.door_night) }));
$('alertOk').addEventListener('click', () => proPost('alerts', { clear: true }));
$('alertRack').addEventListener('click', () => proPost('alerts', { rack: !(ui.alerts && ui.alerts.rack) }));
function renderTranslate() {
  const t = ui.translate;
  $('trBar').hidden = !(t && t.enabled);
  if (t && t.enabled) $('trText').textContent = `翻译模式 · ${t.a} ⇄ ${t.b}`;
  banners();
}
$('trExit').addEventListener('click', () => proPost('translate', { enabled: false }));

/* ---- weather broadcasts and the home address (broadcast.py, 设计画布第 6 块) ---- */
const bc = { holding: false, busy: false, found: null, armed: null, open: null, sayOpen: null, swiped: null };
function holdMeter(btn, v) {
  btn.querySelectorAll('.ww-meter i').forEach((b, i) => {
    const shape = [.45, .75, 1, .6, .9, .5, .3][i];
    b.style.transform = `scaleY(${Math.max(.15, Math.min(1, v * shape * (0.8 + Math.random() * 0.4)))})`;
  });
}
const BC_DAYS = { daily: '每天', workdays: '工作日', weekend: '周末' };
const WEEK_CN = '一二三四五六日';
function bcDaysText(d) { return BC_DAYS[d] || ('每周' + d.map(x => WEEK_CN[x - 1]).join('、')); }
function renderBroadcast() {
  const b = ui.broadcast;
  if (!b || !b.items) return;
  const on = b.items.filter(x => x.on).length;
  $('bcCount').textContent = b.items.length ? `${on} / ${b.items.length} 条开着` : '';
  $('bcAdd').hidden = b.items.length >= b.max;
  if (bc.open && !b.items.some(x => x.id === bc.open)) bc.open = null;
  $('bcItems').innerHTML = (b.items.length ? b.items.map(it => {
    const what = it.what.map(w => w === 'say' ? `「${esc(it.say)}」` : esc(b.what[w])).join('、');
    const row = `<div class="bc-row${it.on ? '' : ' off'}${bc.open === it.id ? ' open' : ''}${bc.swiped === it.id ? ' swiped' : ''}" data-row="${it.id}"><button class="bc-main" data-open="${it.id}">` +
      `<b>${it.time}</b><span>${esc(bcDaysText(it.days))} · ${it.about === 'tomorrow' ? '讲明天' : '讲今天'}</span><small>${what}</small></button>` +
      (bc.swiped === it.id ? `<button class="bc-swdel" data-swdel="${it.id}">删除</button>`
        : `<button class="switch" role="switch" data-on="${it.id}" aria-checked="${it.on}" aria-label="${it.time} 的播报"><i></i></button>`) + `</div>`;
    if (bc.open !== it.id) return row;
    const custom = Array.isArray(it.days);
    const armed = bc.armed === it.id;
    return row + `<div class="bc-edit">` +
      `<div class="bc-time"><button data-shift="-${b.step}" aria-label="提前">−</button><b>${it.time}</b><button data-shift="${b.step}" aria-label="推后">+</button></div>` +
      `<div class="minutes bc-chips">${Object.entries(BC_DAYS).map(([k, n]) => `<button data-days="${k}" class="${it.days === k ? 'on' : ''}">${n}</button>`).join('')}</div>` +
      `<div class="minutes bc-week">${[1, 2, 3, 4, 5, 6, 7].map(d => `<button data-wd="${d}" class="${custom ? (it.days.includes(d) ? 'on' : '') : ''}">${WEEK_CN[d - 1]}</button>`).join('')}</div>` +
      `<div class="minutes bc-what">${Object.entries(b.what).map(([k, n]) => `<button data-what="${k}" class="${it.what.includes(k) ? 'on' : ''}">${n}</button>`).join('')}</div>` +
      (it.what.includes('say') || bc.sayOpen === it.id ? `<input class="bc-say" id="bcSay" data-kb-lang="zh" maxlength="80" placeholder="念什么，比如：周末要带孩子去上课外班" value="${esc(it.say || '')}">` : '') +
      `<div class="bc-acts"><button class="upd-btn" data-test="${it.id}">▶ 现在播一次</button><button class="al-del${armed ? ' armed' : ''}" data-del="${it.id}">${armed ? '确认删除' : '删除'}</button></div></div>`;
  }).join('') : '<p class="opt-note">还没有定时播报：点「＋ 加一条」，或者说「每天早上七点半播报天气」。</p>');
  renderHome();
}
function renderHome() {
  const b = ui.broadcast;
  const f = bc.found;
  $('bcHome').classList.toggle('warn', !!(f && f.error));
  $('bcConfirm').hidden = !(f && f.place);
  $('bcHold').hidden = !!(f && f.place);
  if (f && f.place) {
    $('bcHomeLabel').textContent = `听到「${f.heard}」，找到的是`;
    $('bcHomeName').textContent = f.place.name;
    $('bcHomeSub').textContent = coords(f.place);
  } else {
    $('bcHomeLabel').textContent = '住宅地址（音箱所在地）';
    $('bcHomeName').textContent = b && b.home ? b.home.name : '还没设';
    $('bcHomeSub').textContent = f && f.error ? '⚠ ' + f.error : b && b.home ? coords(b.home) : '没设时按网关后台「查天气」里的设备所在地';
  }
  $('bcHold').disabled = bc.busy;
  $('bcHold').classList.toggle('on', bc.holding);
  $('bcHoldText').textContent = bc.holding ? '正在听，说完松手' : bc.busy ? '正在查找…' : f && f.error ? '按住重说' : '按住说新地址';
}
function coords(p) {
  const lat = Number(p.latitude), lon = Number(p.longitude);
  return `${Math.abs(lat).toFixed(2)}°${lat >= 0 ? 'N' : 'S'} ${Math.abs(lon).toFixed(2)}°${lon >= 0 ? 'E' : 'W'}`;
}
async function setBroadcast(body) {
  if (DEMO !== null) return;
  const r = await postJson('/api/broadcast', body);
  if (r.ok && r.broadcast) { ui.broadcast = r.broadcast; renderBroadcast(); }
  return r;
}
$('bcAdd').addEventListener('click', async () => {
  // 默认一小时后的整点（最后一条再往后一小时），天气 + 闹钟和提醒
  const items = ui.broadcast.items, last = items.length ? items[items.length - 1].time : '06:30';
  const [h, m] = last.split(':').map(Number);
  const r = await setBroadcast({ add: { ...ui.broadcast.new, time: pad((h + 1) % 24) + ':' + pad(m) } });
  if (r && r.ok) { const added = r.broadcast.items.find(x => !items.some(y => y.id === x.id)); bc.open = added && added.id; renderBroadcast(); }
});
// 左滑一条：右边露出「删除」，点它就删（设计画布第 82 块）；再点别处或右滑收回去
const swipe = { x: 0, y: 0, id: null, moved: false };
$('bcItems').addEventListener('pointerdown', e => {
  const r = e.target.closest('[data-row]');
  Object.assign(swipe, { x: e.clientX, y: e.clientY, id: r && r.dataset.row, moved: false });
});
$('bcItems').addEventListener('pointerup', e => {
  if (!swipe.id) return;
  const dx = e.clientX - swipe.x, dy = Math.abs(e.clientY - swipe.y);
  if (Math.abs(dx) > 50 && dy < 40) {
    swipe.moved = true;   // 是滑，不是点：接下来的 click 不算
    bc.swiped = dx < 0 ? swipe.id : null;
    renderBroadcast();
  }
});
$('bcItems').addEventListener('click', e => {
  if (swipe.moved) { swipe.moved = false; e.stopPropagation(); return; }
  const sd = e.target.closest('[data-swdel]');
  if (sd) { e.stopPropagation(); bc.swiped = null; if (bc.open === sd.dataset.swdel) bc.open = null; return setBroadcast({ delete: sd.dataset.swdel }); }
  if (bc.swiped) { e.stopPropagation(); bc.swiped = null; renderBroadcast(); }
}, true);
$('bcItems').addEventListener('click', e => {
  const t = e.target, b = ui.broadcast, it = bc.open && b.items.find(x => x.id === bc.open);
  const sw = t.closest('[data-on]');
  if (sw) { const x = b.items.find(y => y.id === sw.dataset.on); return setBroadcast({ update: x.id, on: !x.on }); }
  const op = t.closest('[data-open]');
  if (op) { bc.open = bc.open === op.dataset.open ? null : op.dataset.open; bc.armed = null; return renderBroadcast(); }
  if (!it) return;
  const sh = t.closest('[data-shift]');
  if (sh) return setBroadcast({ shift: { id: it.id, minutes: Number(sh.dataset.shift) } });
  const dy = t.closest('[data-days]');
  if (dy) return setBroadcast({ update: it.id, days: dy.dataset.days });
  const wd = t.closest('[data-wd]');
  if (wd) {
    const d = Number(wd.dataset.wd), cur = Array.isArray(it.days) ? it.days : [];
    const next = cur.includes(d) ? cur.filter(x => x !== d) : [...cur, d];
    return next.length ? setBroadcast({ update: it.id, days: next }) : toast('至少选一天', 'error');
  }
  const wh = t.closest('[data-what]');
  if (wh) {
    const k = wh.dataset.what, next = it.what.includes(k) ? it.what.filter(x => x !== k) : [...it.what, k];
    if (k === 'say' && !it.what.includes('say') && !it.say) { bc.sayOpen = it.id; renderBroadcast(); const s = $('bcSay'); if (s) s.focus(); return; }
    return next.length ? setBroadcast({ update: it.id, what: next }) : toast('至少要播一样', 'error');
  }
  const ts = t.closest('[data-test]');
  if (ts) { setBroadcast({ test: ts.dataset.test }); return toast('马上播一次'); }
  const del = t.closest('[data-del]');
  if (!del) return;
  if (bc.armed !== it.id) {
    bc.armed = it.id; renderBroadcast();
    setTimeout(() => { if (bc.armed === it.id) { bc.armed = null; renderBroadcast(); } }, 3000);
    return;
  }
  bc.armed = null; bc.open = null;
  setBroadcast({ delete: it.id });
});
$('bcItems').addEventListener('change', e => {
  if (e.target.id !== 'bcSay' || !bc.open) return;
  const it = ui.broadcast.items.find(x => x.id === bc.open), say = e.target.value.trim();
  if (!it) return;
  bc.sayOpen = null;
  const what = say ? [...new Set([...it.what, 'say'])] : it.what.filter(x => x !== 'say');
  if (!what.length) return toast('至少要播一样', 'error');
  setBroadcast({ update: it.id, say, what });
});
async function homeHoldStart(e) {
  e.preventDefault();
  if (bc.holding || bc.busy) return;
  bc.holding = true; bc.found = null; renderBroadcast();
  if (DEMO !== null) return;
  const r = await postJson('/api/home/record/start');
  if (!r.ok) { bc.holding = false; renderBroadcast(); if (r.error) toast(r.error, 'error'); }
}
async function homeHoldEnd() {
  if (!bc.holding) return;
  bc.holding = false; bc.busy = true; renderBroadcast();
  if (DEMO !== null) {
    bc.busy = false; bc.found = { heard: '杭州西湖区', place: { name: '浙江省杭州市西湖区', latitude: 30.26, longitude: 120.13 } };
    return renderBroadcast();
  }
  const r = await postJson('/api/home/record/stop');
  bc.busy = false;
  bc.found = r.ok ? r : { heard: '', error: r.error };
  renderBroadcast();
}
$('bcHold').addEventListener('pointerdown', homeHoldStart);
$('bcHold').addEventListener('pointerup', homeHoldEnd);
$('bcHold').addEventListener('pointercancel', homeHoldEnd);
$('bcHold').addEventListener('pointerleave', homeHoldEnd);
$('bcRetry').addEventListener('click', () => { bc.found = null; renderBroadcast(); });
$('bcUse').addEventListener('click', async () => {
  const f = bc.found;
  if (!f || !f.place) return;
  if (DEMO !== null) { ui.broadcast.home = f.place; bc.found = null; return renderBroadcast(); }
  const r = await postJson('/api/home', { place: f.place });
  if (r.ok) { bc.found = null; ui.broadcast = r.broadcast; renderBroadcast(); toast(`住宅地址改成了${f.place.name}`); }
  else toast(r.error || '没改成', 'error');
});

/* ---- countdowns, alarms and reminders (alarms.py: the client keeps and rings them) ---- */
const KIND_ICON = { timer: '计时', alarm: '闹钟', reminder: '提醒', broadcast: '播报' };
const now_s = () => Date.now() / 1000;
function hhmm(t) {
  const d = new Date(t * 1000);
  return pad(d.getHours()) + ':' + pad(d.getMinutes());
}
function dayText(t) {
  const d = new Date(t * 1000), today = new Date();
  today.setHours(0, 0, 0, 0);
  const days = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - today) / 86400000);
  return { '-1': '昨天', 0: '今天', 1: '明天', 2: '后天' }[days] || `${d.getMonth() + 1}月${d.getDate()}日 星期${WEEK[d.getDay()]}`;
}
function left(t) {
  const s = Math.max(0, Math.round(t - now_s()));
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
  return (h ? h + ':' + pad(m) : m) + ':' + pad(s % 60);
}
function alarmRow(v) {
  if (v.kind === 'timer') {
    return [`<span data-left="${v.at}">${left(v.at)}</span>${v.label ? ' ' + esc(v.label) : ''}`,
            `倒计时，${hhmm(v.at)} 响${v.snoozed ? ' · 再睡中' : ''}`];
  }
  const sub = [dayText(v.at)];
  if (v.repeat) sub.push(esc(v.repeat));
  if (v.snoozed) sub.push('再睡中');
  if (v.kind === 'reminder') sub.push(v.spoken ? '到点念出来' : v.spoken === false ? '只响铃（没合成出语音）' : '正在合成语音');
  return [`${hhmm(v.at)}${v.label ? ' ' + esc(v.label) : ''}`, sub.join(' · ')];
}
function renderAlarms() {
  const a = ui.alarms;
  document.body.classList.toggle('alarms-paused', !a.synced);
  document.body.classList.toggle('ringing', !!a.ringing);
  document.body.classList.toggle('has-timer', a.items.some(v => v.kind === 'timer'));
  // home: the running countdowns and the next alarm or reminder
  const timers = a.items.filter(v => v.kind === 'timer').slice(0, 3);
  const next = a.items.find(v => v.kind !== 'timer');
  const chips = timers.map(v => `<button class="na timer" data-schedule>倒计时 <b data-left="${v.at}">${left(v.at)}</b>${v.label ? `<span>${esc(v.label)}</span>` : ''}</button>`);
  if (next) chips.push(`<button class="na" data-schedule>${KIND_ICON[next.kind]} <b>${dayText(next.at)} ${hhmm(next.at)}</b>${next.label ? `<span>${esc(next.label)}</span>` : ''}</button>`);
  if (!a.synced && a.items.length) chips.unshift('<div class="na paused">时间未同步，闹钟暂停</div>');
  chips.push(...daysChips());
  $('nextAlarms').innerHTML = chips.join('');
  // settings: the list, the tones, the missed ones
  $('alarmCount').textContent = a.items.length ? `${a.items.length} 条` : '';
  $('alarmList').innerHTML = a.items.length ? a.items.map(v => {
    const [main, sub] = alarmRow(v);
    return `<div class="al ${v.kind}"><i>${KIND_ICON[v.kind]}</i><div class="al-text"><b>${main}</b><span>${sub}</span></div>` +
      `<button class="al-del" data-id="${v.id}">删除</button></div>`;
  }).join('') : '<div class="alarm-empty">还没有闹钟和提醒</div>';
  $('tones').innerHTML = Object.entries(a.tones || {}).map(([k, name]) =>
    `<button data-tone="${esc(k)}" class="${k === a.tone ? 'on' : ''}">${esc(name)}</button>`).join('');
  // home: the missed ones (newest first, at most 3 shown) until 知道了
  $('missedBox').hidden = $('missedSettings').hidden = !a.missed.length;
  const missed = a.missed.map(m =>
    `<div class="mh"><b>${dayText(m.at)} ${hhmm(m.at)}</b>${KIND_ICON[m.kind] || ''}${m.label ? ' · ' + esc(m.label) : ''}` +
    `<small>${m.why === 'off' ? '设备关着' : m.why === 'busy' ? '当时一直在忙，没有播' : m.kind === 'reminder' ? '提醒了 3 分钟没人停' : '响了 10 分钟没人停'}</small></div>`);
  $('missedHistory').innerHTML = missed.join('');
  $('missedList').innerHTML = missed.slice(0, 3).join('') +
    (a.missed.length > 3 ? `<div class="mh more">还有 ${a.missed.length - 3} 条</div>` : '');
  renderAlarmVol();
  renderRing();
  tickAlarms();
}
function renderRing() {
  const r = ui.alarms.ringing;
  if (!r) return;
  const items = r.items || [];
  $('ringKind').textContent = [...new Set(items.map(v => v.type))].join('、') || '闹钟';
  $('ringLabel').textContent = items.map(v => v.label).filter(Boolean).join('、');
  $('ringNote').textContent = (r.notes || []).join('；');
}
function setCountdown(el, text) {
  if (el.textContent === text) return;
  // 从时分秒走到分秒时才收窄，秒数变化不影响同一行的标签位置。
  const width = Math.max(6, text.length + 1) + 'ch';
  if (el.style.getPropertyValue('--clock-width') !== width) el.style.setProperty('--clock-width', width);
  if (el.firstChild) el.firstChild.data = text;
  else el.textContent = text;
}
function updateCountdowns(root) {
  for (const el of root.querySelectorAll('[data-left]')) {
    setCountdown(el, left(Number(el.dataset.left)));
  }
}
function tickAlarms(panel = activePanel()) {
  const timer = ui.alarms.items.find(v => v.kind === 'timer');
  if (!timer || !panel) return;
  const root = { home: 'dAlarm', plan: 'dTimers', chat: 'nextAlarms', 'settings/alarms': 'alarmList' }[panel];
  if (root && $(root) && !$(root).hidden) updateCountdowns($(root));
  if (!document.body.classList.contains('fresh') && !panel.startsWith('settings/')) setCountdown($('timerText'), left(timer.at));
}
$('alarmList').addEventListener('click', e => {
  const b = e.target.closest('.al-del');
  if (!b) return;
  if (!b.classList.contains('armed')) {
    b.classList.add('armed');
    b.textContent = '确认删除';
    setTimeout(() => { b.classList.remove('armed'); b.textContent = '删除'; }, 4000);
    return;
  }
  if (DEMO) { ui.alarms.items = ui.alarms.items.filter(v => v.id !== Number(b.dataset.id)); return renderAlarms(); }
  postJson('/api/alarms/delete', { id: Number(b.dataset.id) }).then(r => { if (r.ok) toast('已删除'); });
});
$('tones').addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  if (DEMO) { ui.alarms.tone = b.dataset.tone; return renderAlarms(); }
  postJson('/api/alarm-tone', { tone: b.dataset.tone }).then(() => postJson('/api/alarm-tone', { tone: b.dataset.tone, preview: true }));
});
function acknowledgeMissed() {
  if (DEMO !== null) handlers.alarms({ ...ui.alarms, missed: [] });
  else postJson('/api/alarms/missed/clear');
}
$('missedClear').addEventListener('click', acknowledgeMissed);
$('ackMissed').addEventListener('click', acknowledgeMissed);
$('ringStop').addEventListener('click', () => post('/api/alarms/stop'));
$('ringSnooze').addEventListener('click', () => {
  if (DEMO) return post('/api/alarms/snooze');
  postJson('/api/alarms/snooze').then(r => { if (r.ok) toast('好的，10 分钟后再叫你'); });   // postJson shows the error
});

/* ---- 首页和仪表盘：最近的倒数日、今天的药（工具箱的倒数日、吃药提醒；来自 fubin0478/thinksmart-view） ---- */
ui.days = { cd: null, med: null };
function daysInfo() {
  const out = [], cd = ui.days.cd, m = ui.days.med;
  if (cd) out.push({ k: 'cd', icon: '📅', strong: cd.title, text: cd.kind === 'countup' ? `第 ${Math.abs(cd.days) + 1} 天` : cd.days === 0 ? '就是今天' : `还有 ${cd.days} 天`,
    short: cd.kind === 'countup' ? `第${Math.abs(cd.days) + 1}天` : cd.days === 0 ? '今天' : `${cd.days} 天`, label: cd.title,
    say: cd.kind === 'countup' ? `${cd.title}第 ${Math.abs(cd.days) + 1} 天` : cd.days === 0 ? `今天是${cd.title}` : `离${cd.title}还有 ${cd.days} 天` });
  if (m && m.due_now) out.push({ k: 'meds', icon: '💊', strong: `${m.due_now} 次`, text: '药到点了', hot: true, say: `有 ${m.due_now} 次药到点了`, short: `${m.due_now} 次`, label: '药到点了' });
  else if (m && m.pending) out.push({ k: 'meds', icon: '💊', strong: `${m.pending} 次`, text: `药今天还没吃${m.next_label ? ' · ' + m.next_label : ''}`, say: `今天还有 ${m.pending} 次药`,
    short: `${m.pending} 次`, label: `药还没吃${m.next_label ? ' · ' + m.next_label : ''}` });
  return out;
}
function daysChips() {
  return daysInfo().map(x => `<div class="na days${x.hot ? ' hot' : ''}" data-days="${x.k}">${x.icon} <b>${esc(x.strong)}</b>${esc(x.text)}</div>`);
}
window.daysInfo = daysInfo;
async function loadDays() {
  if (DEMO !== null) return;
  try {
    const [c, m] = await Promise.all([fetch('/api/home/countdowns', { cache: 'no-store' }).then(r => r.json()), fetch('/api/home/checkins', { cache: 'no-store' }).then(r => r.json())]);
    const items = (c && c.items) || [];
    ui.days.cd = items.find(x => x.pinned) || items.filter(x => x.kind !== 'countup' && x.days >= 0).sort((a, b) => a.days - b.days)[0] || null;
    ui.days.med = m && m.ok !== false && m.total ? m : null;
  } catch (e) { return; }
  if (ui.alarms) renderAlarms();
  if (window.dashRender) window.dashRender();
}
document.addEventListener('click', e => { const b = e.target.closest('#nextAlarms [data-days], #dash [data-days]'); if (b && window.openTools) window.openTools(true, b.dataset.days); });
handlers.countdowns = () => loadDays();
handlers.near = () => goNear();
setTimeout(loadDays, 3000);
setInterval(loadDays, 5 * 60000);
