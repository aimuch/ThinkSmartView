// ThinkSmart voice client page v2: renders what the client streams on /events and sends the buttons back.
// Same contract as v1. Open with ?demo (or ?demo=<scene>) to preview without a client.
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const pad = n => String(n).padStart(2, '0');
const WEEK = '日一二三四五六';
const DEMO = new URLSearchParams(location.search).get('demo');   // null when not a demo
if (DEMO !== null && /[?&]still\b/.test(location.search)) document.documentElement.classList.add('still');

/* ---- 触摸：一碰就有反应，顺便量一量点下去要多久才看见变化 ----
   WebKitGTK 在触摸屏上要等手指抬起才补鼠标按下、松开、点击（系统层的 tapguard.js 现在抬手就发 click、丢掉补来的那组）。
   手指一落下就给按钮加 pressing（app.css：变淡一点，按下的样式都写在 .pressing 上，不用 :active），抬起或滑走就去掉。每 20 次点按把「抬手到 click」「click 到画出下一帧」「事件排队」的中位数和
   90% 分位写进客户端日志（kind: taps），设备上有没有卡、卡在哪一段，看日志就知道。 */
(() => {
  const HIT = 'button, [role="button"], [role="switch"], a[href], label, .card, .h-tile, .d-tl, .d-todo, .chip, .d-dev, .d-room, .d-note, ' +
    '.hd-tile, .wk-src, .dk-src, .pk-t, .home-work, .hl-chip, [data-dev], [data-light], [data-app], [data-scene], [data-check], [data-days]';
  let held = null, up = 0, lag = 0;
  const rec = { up: [], frame: [], lag: [] };
  const release = () => { if (held) { held.classList.remove('pressing'); held = null; } };
  const q = (a, p) => { const b = a.slice().sort((x, y) => x - y); return Math.round(b[Math.min(b.length - 1, Math.floor(b.length * p))]); };
  addEventListener('pointerdown', e => {
    if (e.pointerType === 'mouse') return;
    release();
    const now = performance.now();
    lag = e.timeStamp > 0 && e.timeStamp <= now ? now - e.timeStamp : 0;
    const t = e.target.closest && e.target.closest(HIT);
    if (t && !t.disabled) { held = t; t.classList.add('pressing'); setTimeout(() => { if (held === t) release(); }, 1500); }
  }, { capture: true, passive: true });
  addEventListener('pointerup', e => { if (e.pointerType !== 'mouse') { up = performance.now(); setTimeout(release, 90); } }, { capture: true, passive: true });
  addEventListener('pointercancel', release, { capture: true, passive: true });
  addEventListener('click', () => {
    if (!up) return;
    const t0 = performance.now(), u = t0 - up; up = 0;
    if (u > 1000) return;
    const l = lag;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      rec.up.push(u); rec.frame.push(performance.now() - t0); rec.lag.push(l);
      if (rec.up.length < 20 || DEMO !== null) return;
      const body = JSON.stringify({ kind: 'taps', n: rec.up.length, up_click: [q(rec.up, .5), q(rec.up, .9)],
        click_frame: [q(rec.frame, .5), q(rec.frame, .9)], queue: [q(rec.lag, .5), q(rec.lag, .9)] });
      rec.up = []; rec.frame = []; rec.lag = [];
      fetch('/api/page-log', { method: 'POST', body }).catch(() => {});
    }));
  }, { capture: true, passive: true });
})();

const ui = {
  status: { state: 'idle', connected: false, uploading: false },
  models: { current: null, options: [] },
  thread: { entry: null, messages: [] },
  ptt: false,
  alarms: { synced: true, items: [], missed: [], ringing: null, volume: 70, tone: 'coffee', tones: {} },
  bluetooth: null,
  wake: null,   // wake words (wake_words.py): {words: [{label, pinyin}], primary, custom, recording, max}
};
const wakeName = () => esc((ui.wake && ui.wake.primary) || '小麦小麦');

const SUGGEST = [
  ['明天北京天气怎么样？', '#ffb54729', '#ffcf7a', '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M4.6 4.6L6 6M18 18l1.4 1.4M2.5 12h2M19.5 12h2M4.6 19.4L6 18M18 6l1.4-1.4"/>'],
  ['帮我想个周末计划', '#5ee0ff24', '#8ff0ff', '<path d="M12 3l2.2 5.8L20 11l-5.8 2.2L12 19l-2.2-5.8L4 11l5.8-2.2z"/>'],
  ['讲个冷笑话', '#ff7ac824', '#ff9bd6', '<circle cx="12" cy="12" r="9"/><path d="M8 14.5a5 5 0 0 0 8 0M9 9.5h.01M15 9.5h.01"/>'],
  ['把音量调小一点', '#9b7bff2b', '#c8b4ff', '<path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M17 12h4"/>'],
];

/* ---- 开页面：第一份状态画好再露出来（index.html 开头的 booting） ---- */
function bootDone() {
  if (!document.body.classList.contains('booting')) return;
  if (window.dashRender) window.dashRender();   // 仪表盘布局要等 dash.js 下一秒才排：现在就排好
  setTimeout(() => {   // 不用 requestAnimationFrame：页面藏着、熄屏时它不跑
    document.body.classList.add('boot-reveal');
    document.body.classList.remove('booting');
    setTimeout(() => document.body.classList.remove('boot-reveal'), 400);
  }, 30);
}
window.bootDone = bootDone;

/* ---- 静音和勿扰（设计画布第 81 块；客户端 quiet.py） ---- */
function renderQuiet() {
  const q = (ui.status && ui.status.quiet) || ui.quiet;
  if (!q) return;
  ui.quiet = q;
  $('mutePill').hidden = !q.mute;
  $('mutePillText').textContent = q.lock ? '静音 🔒' : '静音';
  $('dndPill').hidden = !q.dnd;
  document.body.classList.toggle('quiet-on', !!(q.mute || q.dnd));
  // 顶栏放不下长字：「勿扰到 07:00」「勿扰」（一直）
  const until = q.dnd && q.dnd_until > 0 ? new Date(q.dnd_until * 1000) : null;
  $('dndPillText').textContent = until ? `${pad(until.getHours())}:${pad(until.getMinutes())}` : '勿扰';
  $('mutePill').title = q.lock ? '静音中（锁住了），点一下取消' : '静音中，点一下取消';
  $('dndPill').title = `勿扰${q.dnd_text || ''}，点一下关掉`;
  $('muteSwitch').setAttribute('aria-checked', String(q.mute));
  $('muteLock').hidden = !q.mute;
  $('muteLock').querySelector('button').classList.toggle('on', !!q.lock);
  $('dndNow').textContent = q.dnd ? q.dnd_text : '没开';
  $('quietAlarms').setAttribute('aria-checked', String(q.alarms));
  const end = ui.status && ui.status.sleep && ui.status.sleep.enabled && ui.status.sleep.end;
  $('dndMorning').textContent = `到明早 ${end || '07:00'}`;
  document.querySelectorAll('#dndChips button').forEach(b => b.classList.toggle('on', b.dataset.dnd === 'off' ? !q.dnd
    : q.dnd && (b.dataset.dnd === 'forever' ? q.dnd_until === -1 : false)));
}
async function sendQuiet(changes) {
  if (DEMO !== null) { ui.quiet = Object.assign({}, ui.quiet || {}, changes); return renderQuiet(); }
  const r = await postJson('/api/quiet', changes);
  if (r && r.ok) { ui.quiet = r.quiet; if (ui.status) ui.status.quiet = r.quiet; renderQuiet(); }   // 没成 postJson 已经提示了
}
$('muteSwitch').addEventListener('click', () => sendQuiet({ mute: !(ui.quiet && ui.quiet.mute) }));
$('muteLock').addEventListener('click', () => sendQuiet({ lock: !(ui.quiet && ui.quiet.lock) }));
$('quietAlarms').addEventListener('click', () => sendQuiet({ alarms: !(ui.quiet && ui.quiet.alarms !== false) }));
$('dndChips').addEventListener('click', e => {
  const b = e.target.closest('[data-dnd]');
  if (b) sendQuiet({ dnd: /^\d+$/.test(b.dataset.dnd) ? Number(b.dataset.dnd) : b.dataset.dnd });
});
$('mutePill').addEventListener('click', () => sendQuiet({ mute: false }));   // 屏幕上点：锁住的也能取消
$('dndPill').addEventListener('click', () => sendQuiet({ dnd: 'off' }));

/* ---- clock ---- */
// 每秒走一次，但字一分钟才变：只在变了的时候写，别让 168px 的渐变大字每秒重排重画（设备上很贵）
function setText(id, text) { const el = $(id); if (el && el.textContent !== text) el.textContent = text; }
function tick() {
  const now = new Date();
  const hm = pad(now.getHours()) + ':' + pad(now.getMinutes());
  setText('time', hm);
  setText('bigTime', hm);
  const lunar = ui.today && ui.today.lunar;
  // 日期一行，农历、节日、放假另起一行（长的节日名不再把一行挤断、剩一个字掉到下一行）
  const sub = [lunar && lunar.text ? `农历${lunar.text}` : '', lunar && lunar.term || '', lunar && lunar.festival || '',
    ui.today && ui.today.holiday ? (ui.today.holiday[1] ? ui.today.holiday[0] + '放假' : '调休上班') : ''].filter(Boolean).join(' · ');
  const dateHtml = `<span class="bd-main">${now.getMonth() + 1}月${now.getDate()}日  星期${WEEK[now.getDay()]}</span>` + (sub ? `<span class="bd-sub">${esc(sub)}</span>` : '');
  if (tick.date !== dateHtml) { tick.date = dateHtml; $('bigDate').innerHTML = dateHtml; }
  const h = now.getHours();
  setText('greet', h < 5 ? '夜深了' : h < 9 ? '早上好' : h < 12 ? '上午好' : h < 14 ? '中午好' : h < 18 ? '下午好' : h < 23 ? '晚上好' : '夜深了');
  setText('ringTime', hm);
  tickAlarms();
}

/* ---- the orb's corona: 48 bars around the orb, one shape per state ----
   idle: short and still. connecting: 12 dashes, turned slowly by CSS. thinking: a comet orbiting (CSS).
   listening: the whole ring pushes outward with your voice, all bars together — loud is big, quiet barely moves.
   speaking: three lobes turning round the ring, swelling with the reply's volume.
   Only listening/speaking redraw every frame; any state change morphs the bars over 0.4 s, then the loop stops.
   All bars are drawn on one canvas: as 48 elements, restyling them 30 times a second kept
   the device's main thread at ~93% and the page at ~17 fps. */
const BARS = 48, R_IN = 110, BAR_W = 6, REST = 8, REACH = 46;   // px; REST + REACH stays inside the canvas
const corona = document.createElement('canvas');
const CSIZE = 330, DPR = Math.min(2, window.devicePixelRatio || 1);
corona.width = corona.height = CSIZE * DPR;
corona.style.width = corona.style.height = '100%';
$('corona').appendChild(corona);
const cx = corona.getContext('2d');
const ANG = Array.from({ length: BARS }, (_, i) => i / BARS * Math.PI * 2);
const COS = ANG.map(Math.cos), SIN = ANG.map(Math.sin);
// per bar: [length px, opacity]; what is on screen, where a morph starts, and where the state wants it
const cur = new Float32Array(BARS * 2), from = new Float32Array(BARS * 2), tgt = new Float32Array(BARS * 2);
let barFill = null, barFillState = '';
function fillFor(state) {
  // one radial gradient for all bars: inner end --c2, outer end --c1
  if (barFillState !== state) {
    const css = getComputedStyle(document.body);
    barFill = cx.createRadialGradient(0, 0, R_IN, 0, 0, R_IN + REST + REACH);
    barFill.addColorStop(0, css.getPropertyValue('--c2').trim());
    barFill.addColorStop(1, css.getPropertyValue('--c1').trim());
    barFillState = state;
  }
  return barFill;
}
// Bars of (nearly) the same opacity share one path and one fill: 48 separate fills cost the device's
// main thread ~20% of a core while speaking. The path takes each bar's transform as it is added.
const bucket = new Uint8Array(BARS);
function drawBars(bars) {
  const c = CSIZE * DPR / 2;
  cx.setTransform(1, 0, 0, 1, 0, 0);
  cx.clearRect(0, 0, corona.width, corona.height);
  cx.fillStyle = fillFor(document.body.dataset.state || 'idle');
  for (let i = 0; i < BARS; i++) bucket[i] = bars[i * 2] < .5 ? 0 : Math.max(1, Math.round(bars[i * 2 + 1] * 20));
  for (let q = 1; q <= 20; q++) {
    if (!bucket.includes(q)) continue;
    cx.beginPath();
    for (let i = 0; i < BARS; i++) {
      if (bucket[i] !== q) continue;
      cx.setTransform(COS[i] * DPR, SIN[i] * DPR, -SIN[i] * DPR, COS[i] * DPR, c, c);
      cx.roundRect(-BAR_W / 2, -R_IN - bars[i * 2], BAR_W, bars[i * 2], BAR_W / 2);
    }
    cx.setTransform(DPR, 0, 0, DPR, c, c);   // the radial gradient is centred on the orb
    cx.globalAlpha = q / 20;
    cx.fill();
  }
  cx.globalAlpha = 1;
}

// target shape of a state into out; v = sound level 0..1, p = phase (s), t = seconds in this state
function shapeOf(state, v, p, t, out) {
  for (let i = 0; i < BARS; i++) {
    const a = ANG[i], f = i / BARS;
    let len = REST, alpha = 1;
    if (state === 'thinking') { len = 6.6 + 28.5 * f * f; alpha = .1 + .9 * f ** 1.6; }
    else if (state === 'connecting') { len = i % 4 ? 4.2 : 16.5; alpha = i % 4 ? .35 : 1; }
    else if (state === 'listening') {
      // a short burst on waking says "I'm here", then the ring follows the voice as one
      const env = Math.max(v, .5 * Math.max(0, 1 - t / .6) ** 2);
      const grain = .84 + .16 * Math.sin(a * 5 + p * 3.1) * Math.sin(a * 3 - p * 2.3);
      len = REST - 1 + 1.2 * Math.sin(a * 4 + p * 1.5) + REACH * env * grain;
    } else if (state === 'speaking') {
      const lobe = .5 + .5 * Math.sin(a * 3 - p * 1.3);
      len = REST + 4 * lobe + REACH * v * (.3 + .7 * lobe);
      alpha = .6 + .4 * lobe;
    }
    out[i * 2] = len;
    out[i * 2 + 1] = alpha;
  }
}

// The mic level (RMS) in decibels, so a quiet voice visibly moves the corona. Measured on the device
// (2026-11-01, 9 listening turns): room noise -74..-80 dBFS with rare blips to -62, normal speech
// -60..-42 dBFS. The old linear scale (full at -23 dBFS) moved the corona 1–7% for that speech.
// Now noise stays 0, a quiet voice (-55) reaches ~30%, a normal one (-45) ~58%, a loud one (-30) 100%.
const MIC_FLOOR = -66, MIC_FULL = -30;   // dBFS
const micLevel = rms => Math.min(1, Math.max(0, (20 * Math.log10(rms + 1e-6) - MIC_FLOOR) / (MIC_FULL - MIC_FLOOR)));

const STILL = document.documentElement.classList.contains('still');
const level = { target: 0, value: 0, phase: 0, raf: 0, last: 0, state: '', since: 0, mix: 1 };
const isLive = s => s === 'listening' || s === 'speaking';
function setCorona(state) {
  if (state === level.state) return;
  // morph from what is on screen; a spinning corona is turned by CSS, so carry its angle into the bars
  const m = getComputedStyle($('corona')).transform.match(/matrix\(([^,]+),\s*([^,]+)/);
  const k = m ? Math.round(Math.atan2(+m[2], +m[1]) / (Math.PI * 2) * BARS) : 0;
  for (let i = 0; i < BARS; i++) {
    const j = ((i - k) % BARS + BARS) % BARS;
    from[i * 2] = cur[j * 2]; from[i * 2 + 1] = cur[j * 2 + 1];
  }
  level.state = state;
  level.since = performance.now();
  level.mix = level.last ? 0 : 1;   // the first paint just draws
  if (!isLive(state)) level.target = 0;
  if (STILL) {   // screenshots: one fairly loud, settled frame
    shapeOf(state, isLive(state) ? .7 : 0, 1.2, 9, cur);
    drawBars(cur);
    if (isLive(state)) drawLive(.7, 1.2);
    return;
  }
  if (!level.raf && !document.body.classList.contains('screen-dark')) {
    level.last = performance.now() - 34;
    level.raf = requestAnimationFrame(levelLoop);
  }
}
function levelLoop(now) {
  level.raf = requestAnimationFrame(levelLoop);
  if (now - level.last < 33) return;      // ~30 fps is plenty
  const dt = Math.min(.1, (now - level.last) / 1000);
  level.last = now;
  level.value += (level.target - level.value) * (level.target > level.value ? .55 : .2);
  level.phase += dt * 2.4;
  const live = isLive(level.state);
  shapeOf(level.state, level.value, level.phase, (now - level.since) / 1000, tgt);
  if (level.mix < 1) {
    level.mix = Math.min(1, level.mix + dt / .4);
    const e = 1 - (1 - level.mix) ** 3;
    for (let i = 0; i < tgt.length; i++) cur[i] = from[i] + (tgt[i] - from[i]) * e;
  } else cur.set(tgt);
  drawBars(cur);
  if (live || level.mix < 1) drawLive(level.value, level.phase);   // after live: let the level settle
  else {
    cancelAnimationFrame(level.raf);
    level.raf = 0;
    level.target = level.value = 0;
    $('corona').style.transform = $('core').style.transform = $('micRing').style.transform = $('mouth').style.transform = '';
  }
}
// The whole corona layer grows with the level too (compositor only, no repaint): with the longer bars,
// the tips go from r ≈ 117 px when quiet to ≈ 190 px when loud. Core, mouth, mic ring and the wave follow.
function drawLive(v, p) {
  $('corona').style.transform = `scale(${(1 + v * .16).toFixed(3)})`;
  $('core').style.transform = `scale(${(1 + v * .13).toFixed(3)})`;
  $('mouth').style.transform = `scaleY(${(.55 + v * 1.6).toFixed(3)})`;
  if (level.state === 'listening') $('micRing').style.transform = `scale(${(1 + v * .16).toFixed(3)})`;   // invisible otherwise
  const pending = $('pending');
  if (pending) pending.querySelectorAll('.wave b').forEach((b, i) => { b.style.transform = `scaleY(${(.18 + v * (.5 + .5 * Math.sin(p * 3 + i * 1.3))).toFixed(3)})`; });
}

/* ---- status: orb, title, hint, buttons ---- */
function modelName() {
  const cur = ui.models.current;
  return cur ? cur.label : '模型';
}
const shownState = () => (ui.ptt ? 'listening' : ui.status.state);

function renderStatus() {
  const { state, connected } = ui.status;
  const shown = shownState();
  renderQuiet();
  document.body.dataset.state = shown;
  // 睡眠时段里没在对话：形象去睡觉（设计画布第 29 块）
  document.body.classList.toggle('sleeping', !!(ui.status.sleep && ui.status.sleep.active) && shown === 'idle');
  if (typeof showAvPose === 'function') showAvPose();
  // 叫醒时家居页、设备详情自动收起，屏幕让给对话（上游 client issue #1 网友的建议）
  if (shown === 'listening' && window.miAutoClose) window.miAutoClose();
  const text = {
    idle: [`说<em>「${wakeName()}」</em>`, connected ? '对话还在，唤醒后可以接着聊' : '或者点麦克风；按住可以直接说'],
    connecting: ['正在连接…', '连上小麦网关后就开始听'],
    listening: ui.ptt ? ['松开<em>发送</em>', '说完松开手指'] : ['我在听', '说完停一下，我就开始回答'],
    thinking: [`<em>${esc(modelName())}</em> 正在思考`, '复杂的问题可能要想一会儿'],
    speaking: ['正在回答', `喊「${(ui.wake && ui.wake.primary) || '小麦小麦'}」或点打断就能停下`],
  }[shown] || ['', ''];
  if (ui.status.recognising && !ui.ptt) text.splice(0, 2, '正在识别', '你说完了，正在把话转成文字');
  const micOff = ui.status.mic === false;
  document.body.classList.toggle('mic-off', micOff);
  const reports = ui.status.reports || 0;
  const sleeping = !!(ui.status.sleep && ui.status.sleep.active);
  document.body.classList.toggle('has-reports', reports > 0);
  document.body.classList.toggle('sleeping', sleeping);
  $('reportText').textContent = reports > 1 ? `有 ${reports} 条待汇报` : '有一条待汇报';
  if (micOff && shown === 'idle') text.splice(0, 2, '麦克风已关', '拨开机身侧面的开关就能说话');
  else if (reports && shown === 'idle') text[1] = `有待汇报：点右上角收听，或叫一声「${(ui.wake && ui.wake.primary) || '小麦小麦'}」`;
  else if (sleeping && shown === 'idle' && !connected) text[1] = '睡眠时段：汇报不会自动念';
  $('title').innerHTML = text[0];
  $('hint').textContent = text[1];
  // recognising, thinking or speaking: the turn can be interrupted (the question is dropped if nothing was said yet)
  $('btnAbort').disabled = !connected || !(state === 'speaking' || state === 'thinking' || (ui.status.recognising && !ui.ptt));
  $('btnEnd').disabled = !connected;
  const link = $('link');
  link.classList.toggle('on', connected);
  link.querySelector('span').textContent = connected ? '对话中' : '待机';
  renderSide();
  renderPending();
  setCorona(shown);
  renderSettings();
  renderBright();
  renderScreenOff();
  renderVol();
  renderUpdate();
}

/* ---- models ---- */
// 模型图标（设计画布第 42 块）：web/logos/ 里的；没有图标的（Magpie、自定义…）用名字第一个字，主题蓝
const letterLogo = label => 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">' +
  `<text x="12" y="18.5" text-anchor="middle" font-family="sans-serif" font-size="19" font-weight="700" fill="#4f6bed">${
  esc(String(label || '?').trim().slice(0, 1).toUpperCase() || '?')}</text></svg>`);
const logoSrc = m => (!m ? '' : m.logo ? `/static/logos/${m.logo}.svg` : letterLogo(m.label));

function renderModels() {
  if ($('agentModel')) renderAgentModel();   // 设置 → 智能体 → 当前模型
  const cur = ui.models.current;
  $('pillLogo').src = logoSrc(cur);
  $('pillLabel').textContent = cur ? cur.label : '选择模型';
  $('pillModel').textContent = cur ? (cur.model || cur.company || '') : '';
  const grid = $('grid');
  grid.textContent = '';
  for (const m of ui.models.options) {
    const on = cur && cur.entry === m.entry;
    const b = document.createElement('button');
    b.className = 'card' + (on ? ' on' : '');
    b.innerHTML = `<img class="tile" src="${esc(logoSrc(m))}" alt="">` + (on ? '<span class="badge ai-fill">在用</span>' : '') +
      `<span><b>${esc(m.label)}</b><small>${esc(m.model || '')}</small><small class="co">${esc(m.company || '')}</small></span>`;
    b.addEventListener('click', () => switchModel(m));
    grid.appendChild(b);
  }
  renderHead();
}

function openSheet(on) {
  $('sheet').classList.toggle('on', on);
}

// The page switches at once and the hub catches up; if it fails, back to what the client last said.
// While a switch is on its way, the client's events about the old model don't flip the page back.
const server = { models: null, thread: null };
const seenThreads = {};   // entry -> the client's messages for that model, shown at once when switching to it
let switching = null;

async function switchModel(m) {
  openSheet(false);
  if (ui.models.current && ui.models.current.entry === m.entry) return;
  if (DEMO) return demo.switchTo(m);
  switching = m.entry;
  ui.models = Object.assign({}, ui.models, { current: m });
  ui.thread = { entry: m.entry, messages: seenThreads[m.entry] || [] };
  renderModels(); renderThread(); renderStatus();
  let error = null;
  try {
    const r = await (await fetch('/api/model', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                 body: JSON.stringify({ kind: m.kind, vendor: m.vendor, entry: m.entry }) })).json();
    if (r.ok === false) error = r.error || '切换失败';
  } catch (e) {
    error = '切换失败：客户端没有响应';
  }
  if (switching !== m.entry) return;   // another switch since
  switching = null;
  if (server.models) ui.models = server.models;
  if (server.thread) ui.thread = server.thread;
  renderModels(); renderThread(); renderStatus();
  toast(error || `已切换到 ${m.label}`, error ? 'error' : '');
}

/* ---- settings: sleep hours ---- */
const sleepEdit = {};   // changes sent but not yet confirmed by a state event
let sleepTimer = null;
function sleepSetting() {
  return Object.assign({ enabled: false, start: '22:00', end: '07:00', active: false }, ui.status.sleep || {}, sleepEdit);
}
function renderSettings() {
  const s = sleepSetting();
  $('sleepSwitch').setAttribute('aria-checked', String(s.enabled));
  $('sleepTimes').classList.toggle('off', !s.enabled);
  $('sleepStart').textContent = s.start;
  $('sleepEnd').textContent = s.end;
  $('sleepSliders').classList.toggle('off', !s.enabled);
  for (const [id, k, d] of [['sleepBright', 'brightness', 10], ['sleepVol', 'volume', 15]]) {
    const v = s[k] === undefined ? d : s[k];
    if (document.activeElement !== $(id)) $(id).value = v;
    $(id + 'V').textContent = v;
  }
  $('sleepNote').textContent = !s.enabled ? '睡眠时段已关闭：补报一到就念，音量和亮度照常'
    : s.active ? `现在是睡眠时段，到 ${s.end} 结束` : `每天 ${s.start} 到 ${s.end} 是睡眠时段，现在不在`;
}
function sendSleep(changes, delay) {
  Object.assign(sleepEdit, changes);
  renderSettings();
  clearTimeout(sleepTimer);
  sleepTimer = setTimeout(async () => {
    const body = Object.assign({}, sleepEdit);
    if (DEMO) { ui.status.sleep = Object.assign(sleepSetting(), body); for (const k in body) delete sleepEdit[k]; return renderStatus(); }
    try {
      const r = await (await fetch('/api/sleep', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                   body: JSON.stringify(body) })).json();
      if (r.ok === false) toast(r.error || '没保存上', 'error');
    } catch (e) {
      toast('没保存上：客户端没有响应', 'error');
    }
    for (const k in body) if (sleepEdit[k] === body[k]) delete sleepEdit[k];
    renderSettings();
  }, delay);
}
function stepTime(hhmm, minutes) {
  const [h, m] = hhmm.split(':').map(Number);
  const t = ((h * 60 + m + minutes) % 1440 + 1440) % 1440;
  return pad(Math.floor(t / 60)) + ':' + pad(t % 60);
}
$('sleepSwitch').addEventListener('click', () => sendSleep({ enabled: !sleepSetting().enabled }, 0));
$('sleepBright').addEventListener('input', e => sendSleep({ brightness: +e.target.value }, 500));
$('sleepVol').addEventListener('input', e => sendSleep({ volume: +e.target.value }, 500));
for (const b of document.querySelectorAll('.stepper button')) {
  b.addEventListener('click', () => sendSleep({ [b.dataset.k]: stepTime(sleepSetting()[b.dataset.k], Number(b.dataset.d)) }, 600));
}
/* ---- settings: screen brightness (the client hints the system's screen blanker) ---- */
let brightEdit = null;   // the slider's value while the finger is on it or the change is on its way
let brightTimer = null, brightSent = 0, brightDrag = false;
function brightSetting() {
  return Object.assign({ level: 100, dimmed: false }, ui.status.brightness || {},
                       brightEdit === null ? {} : { level: brightEdit, dimmed: false });
}
function renderBright() {
  const b = brightSetting();
  if (brightEdit === null) $('brightRange').value = b.level;
  $('brightRange').style.setProperty('--fill', b.level + '%');
  $('brightNum').textContent = b.level + '%';
  $('brightNote').textContent = b.dimmed ? '睡眠时段内屏幕调暗了；拖一下滑条，这次时段就按你调的亮度'
    : `熄屏再亮也保持这个亮度；也可以说「${(ui.wake && ui.wake.primary) || '小麦小麦'}，屏幕亮一点」「调到最亮」`;
}
async function sendBright(body) {
  if (DEMO) { ui.status.brightness = { level: body.level, dimmed: false }; return; }
  try {
    const r = await (await fetch('/api/brightness', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                       body: JSON.stringify(body) })).json();
    if (r.ok === false) toast(r.error || '没保存上', 'error');
  } catch (e) {
    toast('没保存上：客户端没有响应', 'error');
  }
}
// The slider follows the finger itself (pointer events, like the mic button) instead of relying on
// the browser's own range dragging under touch. While dragging: at most one change every 150 ms
// (the blanker looks every 200 ms); the last one on release.
function dragBright(e) {
  const r = $('brightRange').getBoundingClientRect(), thumb = 48;
  brightEdit = Math.round(Math.max(0, Math.min(1, (e.clientX - r.left - thumb / 2) / (r.width - thumb))) * 100);
  $('brightRange').value = brightEdit;
  renderBright();
  clearTimeout(brightTimer);
  const send = () => { brightSent = Date.now(); sendBright({ level: brightEdit }); };
  if (Date.now() - brightSent > 150) send();
  else brightTimer = setTimeout(send, 150);
}
$('brightRange').addEventListener('pointerdown', e => {
  e.preventDefault();
  brightDrag = true;
  try { $('brightRange').setPointerCapture(e.pointerId); } catch (err) { /* keeps following without capture */ }
  dragBright(e);
});
$('brightRange').addEventListener('pointermove', e => {
  if (brightDrag) dragBright(e);
});
function dropBright() {
  if (!brightDrag) return;
  brightDrag = false;
  clearTimeout(brightTimer);
  const level = brightEdit;
  sendBright({ level }).then(() => { if (brightEdit === level) brightEdit = null; renderStatus(); });
}
$('brightRange').addEventListener('pointerup', dropBright);
$('brightRange').addEventListener('pointercancel', dropBright);

/* ---- settings: auto screen-off (the client hints the system's screen blanker) ---- */
const offEdit = {};   // a change on its way
const BLANK_NAMES = ['最暗', '很暗', '暗', '稍暗', '看得清'];   // 熄屏后的亮度（device.BLANK_NAMES）
function offSetting() {
  const e = Object.assign({}, offEdit); delete e.preview;
  return Object.assign({ enabled: true, minutes: 5, proximity: true, blank: 0, dark: false, dark_level: 1 }, ui.status.screen_off || {}, e);
}
// 关灯熄屏（设计画布第 74 块）：三档「多暗算关灯」，和传感器现在的读数放在一起，开着灯时一看就知道选哪档
const DARK_LUX = [0.3, 1, 3], DARK_NAMES = ['全黑', '很暗', '偏暗'];
let darkLux = null, darkTimer = null;
const luxText = v => v === null || v === undefined ? '' : `${v < 10 ? v.toFixed(1) : Math.round(v)} lux`;
function renderDark() {
  const s = offSetting(), lv = s.dark_level ?? 1;
  $('darkSwitch').setAttribute('aria-checked', String(!!s.dark));
  $('darkCard').hidden = !s.dark;
  $('darkLevels').innerHTML = DARK_NAMES.map((n, i) => `<button data-dark="${i}" class="${i === lv ? 'on' : ''}">${n} ≤ ${DARK_LUX[i]} lux</button>`).join('');
  $('darkNow').textContent = darkLux === null ? '' : `现在 ${luxText(darkLux)}`;
  $('darkNote').textContent = darkLux === null ? '读不到光线传感器（系统层 0.2.19 起才有）；读数要等几秒。'
    : darkLux <= DARK_LUX[lv] ? `现在算「关灯」：一分钟没人碰就会熄屏。开着灯时如果也是这样，选暗一档。` : `现在屋里算亮着。关灯以后读数降到 ${DARK_LUX[lv]} lux 以下，一分钟后熄屏。`;
}
async function pollDark() {
  clearTimeout(darkTimer); darkTimer = null;
  if (!$('settings').classList.contains('on') || !offSetting().dark || DEMO) return;
  try { darkLux = (await (await fetch('/api/screen-light')).json()).lux ?? null; } catch (e) { darkLux = null; }
  renderDark();
  darkTimer = setTimeout(pollDark, 2000);
}
$('darkSwitch').addEventListener('click', () => { sendScreenOff({ dark: !offSetting().dark }).then(pollDark); });
$('darkLevels').addEventListener('click', e => { const b = e.target.closest('[data-dark]'); if (b) sendScreenOff({ dark_level: Number(b.dataset.dark) }); });
// 走近亮屏（设计画布第 59 块）：接近传感器上次熄屏时量的「没人时的读数」和门槛
function proxNote(on) {
  if (!on) return '关着：熄屏以后走近不会亮';
  const p = ui.status.proximity;
  if (!p || p.threshold == null) return '熄屏以后会量一次这台传感器没人时的读数';
  const ago = t => { if (!t) return ''; const d = new Date(t * 1000), now = new Date();
    return (d.toDateString() === now.toDateString() ? '' : d.toDateString() === new Date(now - 864e5).toDateString() ? '昨天 ' : `${d.getMonth() + 1}月${d.getDate()}日 `) + `${pad(d.getHours())}:${pad(d.getMinutes())}`; };
  const high = p.baseline != null && p.baseline > 40;
  return `这台没人时读数 ${p.baseline ?? '?'}${high ? '，比一般的高（屏幕前可能有东西挡着或反光），已经自动把门槛调到 ' : '，门槛 '}${p.threshold}` +
    (p.last_wake ? `；上次走近亮屏 ${ago(p.last_wake)}` : '');
}
function renderScreenOff() {
  const s = offSetting();
  $('offSwitch').setAttribute('aria-checked', String(s.enabled));
  $('offMinutes').classList.toggle('off', !s.enabled);
  for (const b of $('offMinutes').children) b.classList.toggle('on', Number(b.dataset.m) === s.minutes);
  $('offNote').textContent = s.enabled ? `${s.minutes} 分钟没碰屏幕、也没在对话，就熄屏` : '屏幕一直亮着，不会自动熄屏';
  $('proxRow').hidden = $('proxNote').hidden = $('blankCard').hidden = !s.enabled;
  const bl = s.blank || 0;
  $('blankLevels').innerHTML = BLANK_NAMES.map((n, i) => `<button data-blank="${i}" class="${i === bl ? 'on' : ''}">${n}</button>`).join('');
  $('blankNow').textContent = BLANK_NAMES[bl];
  $('proxSwitch').setAttribute('aria-checked', String(s.proximity !== false));
  $('proxNote').textContent = proxNote(s.proximity !== false);
  renderDark();
  if (s.dark && !darkTimer) pollDark();
}
async function sendScreenOff(changes) {
  Object.assign(offEdit, changes);
  renderScreenOff();
  if (DEMO) { ui.status.screen_off = offSetting(); for (const k in changes) delete offEdit[k]; return renderStatus(); }
  try {
    const r = await (await fetch('/api/screen-off', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                      body: JSON.stringify(changes) })).json();
    if (r.ok === false) toast(r.error || '没保存上', 'error');
  } catch (e) {
    toast('没保存上：客户端没有响应', 'error');
  }
  for (const k in changes) if (offEdit[k] === changes[k]) delete offEdit[k];
  renderScreenOff();
}
// 熄屏后的亮度（设计画布第 69 块）：点一档就存，屏幕降到那个亮度 3 秒给你看
$('blankLevels').addEventListener('click', e => { const b = e.target.closest('[data-blank]'); if (b) sendScreenOff({ blank: Number(b.dataset.blank), preview: true }); });
$('blankTry').addEventListener('click', () => sendScreenOff({ preview: true }));
$('offSwitch').addEventListener('click', () => sendScreenOff({ enabled: !offSetting().enabled }));
$('proxSwitch').addEventListener('click', () => sendScreenOff({ proximity: offSetting().proximity === false }));
for (const b of $('offMinutes').children) b.addEventListener('click', () => sendScreenOff({ minutes: Number(b.dataset.m) }));

/* ---- settings: volumes (the device's, which the keys and voice change too, and the alarms' own) ---- */
// Same finger-following slider as the brightness: at most one change every 150 ms while dragging, the
// last one on release; what the client says meanwhile doesn't move the thumb under the finger.
function slider(id, numId, get, send) {
  const el = $(id);
  let edit = null, timer = null, sent = 0, drag = false;
  function render() {
    const v = edit === null ? get() : edit;
    if (edit === null && v != null) el.value = v;
    el.style.setProperty('--fill', (v == null ? 0 : v) + '%');
    $(numId).textContent = v == null ? '' : v + '%';
  }
  function move(e) {
    const r = el.getBoundingClientRect(), thumb = 48;
    edit = Math.round(Math.max(0, Math.min(1, (e.clientX - r.left - thumb / 2) / (r.width - thumb))) * 100);
    el.value = edit;
    render();
    clearTimeout(timer);
    const go = () => { sent = Date.now(); send(edit); };
    if (Date.now() - sent > 150) go();
    else timer = setTimeout(go, 150);
  }
  el.addEventListener('pointerdown', e => {
    e.preventDefault();
    drag = true;
    try { el.setPointerCapture(e.pointerId); } catch (err) { /* keeps following without capture */ }
    move(e);
  });
  el.addEventListener('pointermove', e => { if (drag) move(e); });
  function drop() {
    if (!drag) return;
    drag = false;
    clearTimeout(timer);
    const v = edit;
    Promise.resolve(send(v)).then(() => { if (edit === v) edit = null; render(); });
  }
  el.addEventListener('pointerup', drop);
  el.addEventListener('pointercancel', drop);
  return render;
}
async function postJson(path, body) {
  try {
    const r = await (await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                         body: JSON.stringify(body || {}) })).json();
    if (r.ok === false) toast(r.error || '没保存上', 'error');
    return r;
  } catch (e) {
    toast('没保存上：客户端没有响应', 'error');
    return { ok: false };
  }
}
const renderVol = slider('volRange', 'volNum', () => ui.status.volume,
  v => (DEMO ? (ui.status.volume = v) : postJson('/api/volume', { volume: v })));
const renderAlarmVol = slider('alarmVolRange', 'alarmVolNum', () => ui.alarms.volume,
  v => (DEMO ? (ui.alarms.volume = v) : postJson('/api/alarm-volume', { volume: v })));

/* ---- wake words (wake_words.py): hold the button and say a new one; the hub writes it down ---- */
const ww = { holding: false, busy: false, heard: null, picks: [], resetArmed: 0 };
function renderWake() {
  const w = ui.wake;
  for (const el of document.querySelectorAll('.ww-name')) el.textContent = (w && w.primary) || '小麦小麦';
  if (!w) return;
  const one = w.words.length <= 1;
  $('wwCount').textContent = `${w.words.length} 个${w.words.length > 1 ? '，叫哪个都行' : ''}`;
  $('wwList').innerHTML = w.words.map(v => `<div class="al"><div class="al-text"><b>${esc(v.label)}</b><span>${esc(v.pinyin)}</span></div>` +
    (one ? '' : `<button class="al-del" data-ww="${esc(v.label)}">删除</button>`) + '</div>').join('');
  $('wwReset').hidden = !w.custom;
  $('wwReset').classList.toggle('armed', Date.now() - ww.resetArmed < 4000);
  $('wwReset').textContent = $('wwReset').classList.contains('armed') ? '确定恢复默认' : '恢复默认';
  const h = ww.heard;
  $('wwPre').hidden = !h;
  if (h) {
    $('wwPre').classList.toggle('risky', !!(h.error || h.warning));
    $('wwChars').innerHTML = h.chars.map((c, i) => {
      const multi = c.pinyin.length > 1;
      return `<button class="ww-ch${multi ? ' multi' : ''}" data-i="${i}" ${multi ? '' : 'tabindex="-1"'}>` +
        `<b>${esc(c.ch)}</b><span>${esc(c.pinyin[ww.picks[i] || 0] || '?')}</span></button>`;
    }).join('');
    const msg = h.error || h.warning;
    $('wwMsg').className = 'ww-msg' + (msg ? ' warn' : '');
    $('wwMsg').textContent = msg ? '⚠ ' + msg
      : h.chars.some(c => c.pinyin.length > 1) ? '读音不对就点那个字换一个（虚线框的字有几种读法）' : '听到的是这几个字，确认后添加';
    $('wwAdd').hidden = !!h.error;
    $('wwAdd').textContent = h.warning ? '仍然添加' : '添加';
    $('wwAdd').classList.toggle('pri', !h.warning);
    $('wwRetry').classList.toggle('pri', !!(h.error || h.warning));
    $('wwChars').hidden = !h.chars.length;
  }
  const full = w.words.length >= w.max;
  $('wwHold').disabled = full || ww.busy;
  $('wwHold').classList.toggle('on', ww.holding);
  $('wwHoldText').textContent = ww.holding ? '正在听，说完松手' : ww.busy ? '正在识别…'
    : full ? `最多 ${w.max} 个，先删掉一个` : '＋ 按住，说一个新的唤醒词';
}
function wakeMeter(v) {
  const bars = $('wwHold').querySelectorAll('.ww-meter i');
  bars.forEach((b, i) => {
    const shape = [.45, .75, 1, .6, .9, .5, .3][i];
    b.style.transform = `scaleY(${Math.max(.15, Math.min(1, v * shape * (0.8 + Math.random() * 0.4)))})`;
  });
}
async function wakeHoldStart(e) {
  e.preventDefault();
  if (ww.holding || ww.busy || $('wwHold').disabled) return;
  ww.holding = true; ww.heard = null; renderWake();
  if (DEMO !== null) return;
  const r = await postJson('/api/wake-words/record/start');
  if (!r.ok) { ww.holding = false; renderWake(); }
}
async function wakeHoldEnd() {
  if (!ww.holding) return;
  ww.holding = false; ww.busy = true; renderWake();
  if (DEMO !== null) {
    ww.busy = false; ww.picks = [0, 0, 0, 0];
    ww.heard = { label: '小乐同学', error: null, warning: null, chars: [
      { ch: '小', pinyin: ['xiǎo'] }, { ch: '乐', pinyin: ['lè', 'yuè'] }, { ch: '同', pinyin: ['tóng', 'tòng'] }, { ch: '学', pinyin: ['xué'] }] };
    return renderWake();
  }
  const r = await postJson('/api/wake-words/record/stop');
  ww.busy = false;
  if (r.ok) { ww.heard = r.heard; ww.picks = r.heard.chars.map(() => 0); }
  renderWake();
}
$('wwHold').addEventListener('pointerdown', wakeHoldStart);
$('wwHold').addEventListener('pointerup', wakeHoldEnd);
$('wwHold').addEventListener('pointercancel', wakeHoldEnd);
$('wwHold').addEventListener('pointerleave', wakeHoldEnd);
$('wwChars').addEventListener('click', e => {
  const b = e.target.closest('.ww-ch.multi');
  if (!b || !ww.heard) return;
  const i = Number(b.dataset.i);
  ww.picks[i] = ((ww.picks[i] || 0) + 1) % ww.heard.chars[i].pinyin.length;
  renderWake();
});
$('wwRetry').addEventListener('click', () => { ww.heard = null; renderWake(); });
$('wwAdd').addEventListener('click', async () => {
  const h = ww.heard;
  if (!h || h.error) return;
  if (DEMO !== null) { ui.wake.words.push({ label: h.label, pinyin: h.chars.map((c, i) => c.pinyin[ww.picks[i]]).join(' ') }); ww.heard = null; return renderWake(); }
  const r = await postJson('/api/wake-words/add', { label: h.label, picks: ww.picks });
  if (r.ok) { ww.heard = null; ui.wake = r.wake_words; renderWake(); renderStatus(); toast(`已添加「${h.label}」，现在就能叫`); }
});
$('wwList').addEventListener('click', e => {
  const b = e.target.closest('.al-del');
  if (!b) return;
  if (!b.classList.contains('armed')) {
    b.classList.add('armed');
    b.textContent = '确认删除';
    setTimeout(() => { b.classList.remove('armed'); b.textContent = '删除'; }, 4000);
    return;
  }
  if (DEMO !== null) { ui.wake.words = ui.wake.words.filter(v => v.label !== b.dataset.ww); return renderWake(); }
  postJson('/api/wake-words/remove', { label: b.dataset.ww }).then(r => { if (r.ok) toast('已删除'); });
});
$('wwReset').addEventListener('click', () => {
  if (Date.now() - ww.resetArmed >= 4000) {
    ww.resetArmed = Date.now(); renderWake();
    setTimeout(renderWake, 4100);
    return;
  }
  ww.resetArmed = 0;
  postJson('/api/wake-words/reset').then(r => { if (r.ok) toast('已恢复默认的唤醒词'); });
});

/* ---- 家人声音 (设计画布第 13 块): name, then three sentences ---- */
const vc = { holding: false, busy: false, step: null, name: '', child: false, n: 0, msg: '', armed: null };
const vcPost = (act, body) => DEMO === null ? postJson('/api/voices/' + act, body || {}) : Promise.resolve({ ok: true });
function renderVoices() {
  const v = ui.voices || { people: [], sentences: [], available: true };
  $('voicesCount').textContent = v.people.length ? `${v.people.length} 个人` : '';
  $('voicesList').innerHTML = v.people.map(p => `<div class="al"><div class="al-text"><b>${esc(p.name)}${p.child ? '（孩子）' : ''}</b>` +
    `<span>录了 ${p.samples} 段${p.here === false && p.devices && p.devices.length ? ` · 在${esc(p.devices.join('、'))}录的` : ''}</span></div><button class="al-del ${vc.armed === p.name ? 'armed' : ''}" data-vdel="${esc(p.name)}">${vc.armed === p.name ? '确认删除' : '删除'}</button></div>`).join('');
  const on = !!vc.step;
  $('voicesPre').hidden = !on;
  $('voicesDots').innerHTML = on && vc.step !== 'name' ? [0, 1, 2].map(i => `<i class="${i < vc.n ? 'on' : ''}"></i>`).join('') : '';
  $('voicesChild').hidden = vc.step !== 'named';
  for (const b of $('voicesChild').children) b.classList.toggle('on', (b.dataset.c === '1') === vc.child);
  $('voicesNext').hidden = vc.step !== 'named';
  $('voicesMsg').className = 'ww-msg' + (vc.msg.startsWith('⚠') ? ' warn' : '');
  $('voicesMsg').textContent = vc.msg;
  $('voicesSay').textContent = vc.step === 'sample' ? `「${v.sentences[vc.n] || ''}」` : vc.step === 'named' ? vc.name : '';
  $('voicesHold').hidden = vc.step === 'named';
  $('voicesHold').disabled = vc.busy || !v.available;
  $('voicesHold').classList.toggle('on', vc.holding);
  $('voicesHoldText').textContent = !v.available ? '网关上还没有声纹模型' : vc.holding ? '正在听，说完松手' : vc.busy ? '正在处理…'
    : vc.step === 'sample' ? `按住念第 ${vc.n + 1} 句，念完松手` : '＋ 加一个人：按住说名字';
}
$('voicesHold').addEventListener('pointerdown', async e => {
  e.preventDefault();
  if (vc.holding || vc.busy) return;
  vc.holding = true; if (!vc.step) { vc.step = 'name'; vc.msg = '说这个人的称呼，比如「妈妈」「宝宝」'; } renderVoices();
  const r = await vcPost('start');
  if (!r.ok) { vc.holding = false; vc.msg = '⚠ ' + (r.error || '没开始录'); renderVoices(); }
});
async function voicesHoldEnd() {
  if (!vc.holding) return;
  vc.holding = false; vc.busy = true; renderVoices();
  if (vc.step === 'name') {
    const r = await vcPost('name');
    vc.busy = false;
    if (r.ok && r.name) { vc.name = r.name; vc.step = 'named'; vc.msg = '听到的名字是：'; }
    else vc.msg = '⚠ ' + ((r && (r.error)) || '没听清');
  } else {
    const r = await vcPost('sample', { name: vc.name, child: vc.child });
    vc.busy = false;
    if (r.ok && !r.error) { vc.n++; vc.msg = vc.n >= 3 ? '' : `第 ${vc.n} 句录好了`; if (vc.n >= 3) { toast(`录好了，以后能认出${vc.name}`); vc.step = null; vc.n = 0; } }
    else vc.msg = '⚠ ' + ((r && r.error) || '没录上');
  }
  renderVoices();
}
$('voicesHold').addEventListener('pointerup', voicesHoldEnd);
$('voicesHold').addEventListener('pointercancel', voicesHoldEnd);
$('voicesHold').addEventListener('pointerleave', voicesHoldEnd);
$('voicesChild').addEventListener('click', e => { const b = e.target.closest('[data-c]'); if (b) { vc.child = b.dataset.c === '1'; renderVoices(); } });
$('voicesNext').addEventListener('click', () => { vc.step = 'sample'; vc.n = 0; vc.msg = `正常说话的距离，念下面这句：`; renderVoices(); });
$('voicesCancel').addEventListener('click', () => { vc.step = null; vc.n = 0; vc.msg = ''; renderVoices(); });
$('voicesList').addEventListener('click', e => {
  const b = e.target.closest('[data-vdel]');
  if (!b) return;
  if (vc.armed !== b.dataset.vdel) { vc.armed = b.dataset.vdel; renderVoices(); setTimeout(() => { vc.armed = null; renderVoices(); }, 3000); return; }
  vc.armed = null;
  vcPost('remove', { name: b.dataset.vdel }).then(r => { if (r.ok) { ui.voices = r.voices; renderVoices(); } });
});
// the settings sheet asks the hub who is enrolled when it opens
$('btnSettings').addEventListener('click', () => vcPost('list').then(r => { if (r.ok && r.voices) { ui.voices = r.voices; renderVoices(); } }));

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

/* ---- 音乐、电台和助眠声、场景、留言、清单 (media.py, daily.py; 设计画布第 11、58 块) ---- */
let mediaMinutes = 30, nowTimer = null;
const dailyPost = (kind, body) => DEMO === null ? postJson('/api/daily/' + kind, body).then(r => { if (!r.ok && r.error) toast(r.error, 'error'); return r; }) : Promise.resolve({});
const musicPost = body => dailyPost('music', body);
const MU_MODES = { loop: ['⇄', '列表循环'], one: ['↻', '单曲循环'], shuffle: ['⤮', '随机播放'] };
const muTime = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
// 歌的进度：now.at 是 since 那一刻放到的秒数；暂停时不走。仪表盘、设置页、播放条里带 data-mu 的进度条每秒对一次
function muAt(now) { return Math.max(0, now.at + (now.paused ? 0 : Date.now() / 1000 - now.since)); }
function muProgress(now, stable = false) {
  // 仪表盘用播放事件里的起点比较卡片内容，走动的进度交给 muTick。
  const at = stable ? now.at : muAt(now), d = now.duration;
  return `<div class="mu-prog" data-mu="1"><i style="width:${d ? Math.min(100, at / d * 100) : 0}%"></i></div>`;
}
function muCover(now, cls) {
  return now.cover ? `<img class="${cls}" src="/api/music/cover/${encodeURIComponent(now.cover)}" alt="" onerror="this.outerHTML='<span class=&quot;${cls} mu-nocv&quot;>♪</span>'">`
    : `<span class="${cls} mu-nocv">♪</span>`;
}
function muTick() {
  const now = ui.media && ui.media.playing;
  if (!now || now.kind !== 'music') return;
  const at = muAt(now);
  document.querySelectorAll('[data-mu]').forEach(el => { if (now.duration) el.firstElementChild.style.width = Math.min(100, at / now.duration * 100) + '%'; });
  document.querySelectorAll('[data-mu-time]').forEach(el => { el.textContent = muTime(Math.min(at, now.duration || at)) + (now.duration ? ' / ' + muTime(now.duration) : ''); });
}
setInterval(muTick, 1000);
// 音乐的按钮：仪表盘卡片、设置页、播放条共用（data-mact="next|prev|toggle|stop|mode"，data-mtag="kids|bedtime|any"）
function musicClick(t) {
  const now = ui.media && ui.media.playing;
  const tg = t.closest('[data-mtag]');
  if (tg) return musicPost({ action: 'play', tag: tg.dataset.mtag }), true;
  const sc = t.closest('[data-msec]');
  if (sc) return musicPost({ action: 'play', section: sc.dataset.msec }), true;
  const a = t.closest('[data-mact]');
  if (!a) return false;
  const act = a.dataset.mact;
  if (act === 'toggle') musicPost({ action: now && now.paused ? 'resume' : 'pause' });
  else if (act === 'mode') musicPost({ action: 'mode', mode: a.dataset.mode || ({ loop: 'one', one: 'shuffle', shuffle: 'loop' })[now ? now.mode : 'loop'] });
  else if (act === 'timer') musicPost({ action: 'timer', minutes: Number(a.dataset.min) });
  else musicPost({ action: act });
  return true;
}
// 分区按钮（设计画布第 60 块）：儿童区在前；按顺序的写上接着第几个。儿童模式下网关只给儿童区
function muSections(info, cls) {
  const secs = (info && info.sections) || [];
  const btn = x => `<button data-msec="${esc(x.id)}" class="${x.kid ? 'kid' : ''}">${esc(x.name)}${x.lesson ? `<small>第 ${x.lesson} 个</small>` : ''}</button>`;
  const kid = secs.filter(x => x.kid), adult = secs.filter(x => !x.kid);
  return [[kid, '儿童'], [adult, '大人']].filter(([l]) => l.length)
    .map(([l, name]) => `<div class="mu-zone"><span class="mu-zl">${name}</span><div class="${cls}">${l.map(btn).join('')}</div></div>`).join('');
}
window.musicApi = { click: musicClick, cover: muCover, progress: muProgress, modes: MU_MODES, at: muAt, time: muTime, sections: muSections };
function renderMusicBox(m, now) {
  const box = $('musicBox');
  const info = m.music || {};
  const music = now && now.kind === 'music' ? now : null;
  const quick = info.ready ? muSections(info, 'mu-chips') : '';
  if (!music) {
    box.innerHTML = info.ready ? `<div class="bright-head"><b class="sub">媒体</b><span class="bright-num">点一下就放；按顺序的从上次的地方接着</span></div>${quick || '<p class="opt-note mu-none">分区都还是空的：在网关后台「媒体」页把文件夹加进去。</p>'}`
      : '<div class="bright-head"><b class="sub">媒体</b></div><p class="opt-note mu-none">网关后台「媒体」页接好家里 NAS 上的 Navidrome、Jellyfin（或往网关的文件夹传）以后，这里能放儿歌、英语、动画和菜谱视频。</p>';
    return;
  }
  const left = music.ends ? Math.max(0, Math.round((music.ends - Date.now() / 1000) / 60)) : null;
  box.innerHTML = `<div class="mu-now">${muCover(music, 'mu-cover')}
      <div class="mu-tx"><b>${esc(music.name)}</b><span>${esc([music.artist, music.album].filter(Boolean).join(' · '))}</span>
        <span class="mu-time" data-mu-time></span>${muProgress(music)}</div>
      <div class="mu-ctl"><button data-mact="prev" aria-label="上一首">⏮</button><button class="pp" data-mact="toggle" aria-label="${music.paused ? '继续' : '暂停'}">${music.paused ? '▶' : '❚❚'}</button>
        <button data-mact="next" aria-label="下一首">⏭</button><button data-mact="stop" aria-label="停">■</button></div></div>
    <div class="mu-next">${music.next ? `下一${music.media === 'video' ? '集' : '首'} <b>${esc(music.next.name)}</b>` : ''}${music.list ? `<span>${esc(music.list)} · ${music.index}/${music.count}</span>` : `<span>${music.index}/${music.count}</span>`}</div>
    <div class="minutes mu-modes">${Object.entries(MU_MODES).map(([k, [ic, n]]) => `<button data-mact="mode" data-mode="${k}" class="${music.mode === k ? 'on' : ''}">${ic} ${n}</button>`).join('')}</div>
    <div class="minutes mu-timer">${[15, 30, 60].map(x => `<button data-mact="timer" data-min="${x}" class="${left !== null && Math.abs(left - x) < 1 ? 'on' : ''}">${x} 分钟后停</button>`).join('')}<button data-mact="timer" data-min="0" class="${left === null ? 'on' : ''}">${left === null ? '不定时' : `还剩 ${left} 分 · 取消`}</button></div>
    ${quick}`;
  muTick();
}
/* ---- 放视频（设计画布第 60 块）：网关中转的 H.264；位置、放完了报给客户端（它管顺序、进度和定时） ---- */
const vd = { src: '', base: 0, uiTimer: null, posTimer: null, id: '' };
function vidAt() { return vd.base + ($('vid').currentTime || 0); }
function vidReport(event) {
  if (DEMO !== null) return;
  const v = $('vid');
  postJson('/api/daily/music', { action: 'video', event, at: vidAt(), duration: isFinite(v.duration) ? vd.base + v.duration : null }).catch(() => {});
}
function vidShowUi() {
  $('vidUi').classList.add('on');
  clearTimeout(vd.uiTimer);
  vd.uiTimer = setTimeout(() => { if (!$('vid').paused) $('vidUi').classList.remove('on'); }, 4000);
}
function vidVolume() {   // 说话时压低，闹钟响时静音（视频的声音不走后台声道）
  const st = ui.status && ui.status.state, ringing = ui.alarms && ui.alarms.ringing;
  const talking = ['connecting', 'listening', 'thinking', 'speaking'].includes(st);
  const v = $('vid');
  v.volume = ringing ? 0 : talking ? 0.2 : 1;
  $('vidDuck').hidden = !talking || !!ringing;
}
function renderVideo(now) {
  const on = !!(now && now.kind === 'music' && now.media === 'video' && now.video);
  const ov = $('vidOv'), v = $('vid');
  ov.hidden = !on;
  clearInterval(vd.posTimer);
  if (!on) {
    if (vd.src) { v.pause(); v.removeAttribute('src'); v.load(); vd.src = ''; vd.id = ''; }
    return;
  }
  $('vidTitle').textContent = now.name;
  $('vidSub').textContent = [now.list && `${now.list} · ${now.index}/${now.count}`, now.next && `下一集 ${now.next.name}`].filter(Boolean).join('　');
  $('vidPP').textContent = now.paused ? '▶' : '❚❚';
  ov.classList.toggle('seekable', !!now.video.direct);
  if (DEMO !== null) { $('vidUi').classList.add('on'); return; }
  const fresh = vd.id !== now.id || (vd.src !== now.video.src && !now.video.direct);
  if (fresh) {
    vd.src = now.video.src; vd.base = now.video.base || 0; vd.id = now.id;
    v.src = now.video.src;
    if (now.video.seek) v.addEventListener('loadedmetadata', () => { v.currentTime = now.video.seek; }, { once: true });
    vidShowUi();
  }
  vidVolume();
  if (now.paused) { v.pause(); $('vidUi').classList.add('on'); }
  else { v.play().catch(() => {}); vd.posTimer = setInterval(() => vidReport('pos'), 5000); }
}
$('vid').addEventListener('ended', () => vidReport('ended'));
$('vid').addEventListener('error', () => { if (vd.src) vidReport('error'); });
$('vid').addEventListener('timeupdate', () => {
  const v = $('vid'), d = isFinite(v.duration) ? vd.base + v.duration : 0, at = vidAt();
  $('vidBar').firstElementChild.style.width = d ? Math.min(100, at / d * 100) + '%' : '0';
  $('vidTime').textContent = muTime(at) + (d ? ' / ' + muTime(d) : '');
});
$('vidOv').addEventListener('click', e => {
  const b = e.target.closest('[data-vact]');
  if (!b) { if (!e.target.closest('#vidClose')) vidShowUi(); return; }
  vidShowUi();
  const v = $('vid'), act = b.dataset.vact, now = ui.media && ui.media.playing;
  if (act === 'back' || act === 'fwd') { if (now && now.video && now.video.direct) v.currentTime = Math.max(0, v.currentTime + (act === 'back' ? -10 : 10)); }
  else if (act === 'toggle') musicPost({ action: now && now.paused ? 'resume' : 'pause' });
  else musicPost({ action: act });
});
$('vidClose').addEventListener('click', () => { vidReport('pos'); dailyPost('media', { stop: true }); });
function renderMedia() {
  const m = ui.media, now = m && m.playing;
  renderVideo(now);
  $('nowBar').hidden = !now || (now.kind === 'music' && now.media === 'video');
  clearInterval(nowTimer);
  const music = now && now.kind === 'music';
  $('nowPause').hidden = $('nowNext').hidden = !music;
  $('nowBar').classList.toggle('music', !!music);
  if (now) {
    if (music) $('nowIcon').innerHTML = muCover(now, 'now-cover');
    else $('nowIcon').textContent = now.kind === 'radio' ? '📻' : '🌙';
    $('nowName').textContent = now.name;
    if (music) $('nowPause').textContent = now.paused ? '▶' : '❚❚';
    const tick = () => {
      const left = now.ends ? Math.max(0, Math.round((now.ends - Date.now() / 1000) / 60)) : null;
      $('nowSub').textContent = music ? [now.artist, now.next ? `下一首 ${now.next.name}` : '', now.paused ? '暂停了' : ''].filter(Boolean).join(' · ')
        : now.kind === 'radio' ? '正在播放' : left !== null ? `还剩 ${left} 分钟` : '一直放';
    };
    tick(); nowTimer = setInterval(tick, 30000);
  }
  lyricsFor(music ? now : null);
  if (window.dashMedia) window.dashMedia();        // 仪表盘的「音乐和电台」卡片马上跟着变
  if (!m) return;
  $('mediaNow').textContent = now ? `正在放：${now.name}` : '';
  renderMusicBox(m, now);
  $('mediaSounds').innerHTML = m.sounds.map(x => `<button data-sound="${x.id}" class="${now && now.id === x.id ? 'on' : ''}">${esc(x.name)}</button>`).join('');
  $('mediaStations').innerHTML = m.stations.map(x => `<button data-station="${x.id}" class="${now && now.id === x.id ? 'on' : ''}">${esc(x.name)}</button>`).join('');
  for (const b of $('mediaMinutes').children) b.classList.toggle('on', Number(b.dataset.min) === mediaMinutes);
}
$('nowStop').addEventListener('click', () => dailyPost('media', { stop: true }));
$('nowPause').addEventListener('click', () => musicPost({ action: ui.media && ui.media.playing && ui.media.playing.paused ? 'resume' : 'pause' }));
$('nowNext').addEventListener('click', () => musicPost({ action: 'next' }));
$('musicBox').addEventListener('click', e => musicClick(e.target));
$('mediaMinutes').addEventListener('click', e => { const b = e.target.closest('[data-min]'); if (b) { mediaMinutes = Number(b.dataset.min); renderMedia(); } });
$('mediaSounds').addEventListener('click', e => {
  const b = e.target.closest('[data-sound]');
  if (!b) return;
  const now = ui.media && ui.media.playing;
  dailyPost('media', now && now.id === b.dataset.sound ? { stop: true } : { kind: 'sound', name: b.dataset.sound, minutes: mediaMinutes });
});
$('mediaStations').addEventListener('click', e => {
  const b = e.target.closest('[data-station]');
  if (!b) return;
  const now = ui.media && ui.media.playing;
  dailyPost('media', now && now.id === b.dataset.station ? { stop: true } : { kind: 'radio', name: b.dataset.station });
});
let sceneArmed = null;
function renderScenes() {
  const x = ui.scenes;
  if (!x) return;
  $('scenesCount').textContent = x.scenes.length ? `${x.scenes.length} 个` : '';
  $('scenesList').innerHTML = x.scenes.length ? x.scenes.map(sc => `<div class="al"><div class="al-text"><b>${esc(sc.name)}</b><span>${esc(sc.steps)}</span></div>` +
    `<button class="al-del ${sceneArmed === sc.name ? 'armed' : ''}" data-scene="${esc(sc.name)}">${sceneArmed === sc.name ? '确认删除' : '删除'}</button></div>`).join('')
    : '<div class="alarm-empty">还没有场景</div>';
}
$('scenesList').addEventListener('click', e => {
  const b = e.target.closest('[data-scene]');
  if (!b) return;
  if (sceneArmed !== b.dataset.scene) { sceneArmed = b.dataset.scene; renderScenes(); setTimeout(() => { sceneArmed = null; renderScenes(); }, 3000); return; }
  sceneArmed = null;
  dailyPost('scenes', { delete: b.dataset.scene });
});
function renderNotes() {
  const notes = (ui.notes && ui.notes.notes) || [];
  renderNotesCard();
  $('homeNotes').innerHTML = notes.slice(0, 2).map(n => `<div class="sticky" data-read="${esc(n.id)}" role="button"><div class="st-text">` +
    `<b>📝 给${esc(n.to)}的留言</b><p>${esc(n.text)}</p><small>${n.from ? esc(n.from) + ' · ' : ''}${dayText(n.time)} ${hhmm(n.time)} · 点一下念出来</small></div>` +
    `<button class="st-ok" data-done="${esc(n.id)}">知道了</button></div>`).join('');
}
// 设置 → 家人 → 留言（设计画布第 34 块）：全部留言，能念、能删
function renderNotesCard() {
  const notes = (ui.notes && ui.notes.notes) || [];
  $('notesCount').textContent = notes.length ? `${notes.length} 条` : '';
  $('notesList').innerHTML = notes.length ? notes.map(n => `<div class="al"><div class="al-text"><b>${n.from ? esc(n.from) + ' → ' : '→ '}${esc(n.to)}：${esc(n.text)}</b>` +
    `<span>${dayText(n.time)} ${hhmm(n.time)}</span></div><button class="upd-btn" data-read="${esc(n.id)}">念</button><button class="upd-btn" data-done="${esc(n.id)}">删</button></div>`).join('')
    : '<p class="opt-note">还没有留言</p>';
}
$('notesList').addEventListener('click', e => {
  const d = e.target.closest('[data-done]');
  if (d) return dailyPost('notes', { done: d.dataset.done });
  const r = e.target.closest('[data-read]');
  if (r) dailyPost('notes', { read: r.dataset.read });
});
$('homeNotes').addEventListener('click', e => {
  const d = e.target.closest('[data-done]');
  if (d) { e.stopPropagation(); return dailyPost('notes', { done: d.dataset.done }); }
  const r = e.target.closest('[data-read]');
  if (r) dailyPost('notes', { read: r.dataset.read });
});
// 清单（设计画布第 76 块）：全家的（购物清单）和这台的（待办）；有日期的带上日期、重复、🔔
const LWEEK = '一二三四五六日';
function listDue(x) {
  if (!x.due) return '';
  const d = new Date(x.due + 'T00:00'), t0 = new Date(); t0.setHours(0, 0, 0, 0);
  const n = Math.round((d - t0) / 864e5);
  return (n === 0 ? '今天' : n === 1 ? '明天' : n < 0 ? `过期 ${-n} 天` : n < 7 ? `周${LWEEK[(d.getDay() + 6) % 7]}` : `${d.getMonth() + 1}月${d.getDate()}日`) + (x.time ? ' ' + x.time : '');
}
window.listDue = listDue;
function listItemText(x) {
  const bits = [listDue(x), x.repeat_text].filter(Boolean).join(' · ');
  return esc(x.text) + (bits ? `<em class="li-due${x.due && listDue(x).startsWith('过期') ? ' late' : ''}">${esc(bits)}${x.remind && x.remind.mode === 'ring' ? ' 🔔' : ''}</em>` : '');
}
window.listItemText = listItemText;
function renderLists() {
  const l = ui.lists;
  if (!l) { $('homeList').hidden = true; return; }
  const names = Object.keys(l.lists), scopes = l.scopes || {};
  const todo = n => l.lists[n].filter(x => !x.done);
  const shop = names.find(n => n === '购物清单') || names[0];
  const items = shop ? todo(shop) : [];
  $('homeList').hidden = !items.length;
  if (items.length) $('homeList').innerHTML = `🛒 ${esc(shop)} <span>${esc(items.slice(0, 4).map(x => x.text).join('、'))}${items.length > 4 ? '…' : ''} · ${items.length} 项</span>`;
  $('listsCount').textContent = `${names.length} 个清单`;
  $('listsList').innerHTML = names.map(n => `<div class="al"><div class="al-text"><b>${n === '购物清单' ? '🛒' : '✅'} ${esc(n)}` +
    `<em class="li-scope${scopes[n] === 'family' ? ' fam' : ''}">${scopes[n] === 'family' ? '全家' : '只在这台'}</em></b>` +
    `<span>${todo(n).length ? todo(n).slice(0, 6).map(listItemText).join('、') : '空的'}</span></div></div>`).join('');
}
function showQr(kicker, title, note, url) {
  $('qrKicker').textContent = kicker; $('qrTitle').innerHTML = title; $('qrNote').textContent = note;
  if (window.drawQr) window.drawQr($('qrCanvas'), url);
  $('qrOpts').hidden = $('qrReset').hidden = true;
  $('qrOv').hidden = false;
}
// 清单的二维码：手机装了 Tailscale 出门也能开（经网关的 https 地址），没装就只在家里的 Wi‑Fi 下能开
let qrOut = true, qrResetArmed = null;
function showListsQr() {
  const l = ui.lists;
  if (!l || !l.url) return;
  const out = qrOut && l.url_out;
  showQr('清单', out ? '用手机扫码<br>出门也能看' : '用手机扫码<br>看清单',
    out ? '手机要装 Tailscale、登进你的 tailnet；在超市里边买边划掉，这边马上同步。看到的是全家的清单和这台自己的。'
        : '手机连着家里的 Wi‑Fi 就能打开；在超市里要用「出门也能用」那个码。看到的是全家的清单和这台自己的。', out ? l.url_out : l.url);
  if (l.url_out) {
    $('qrOpts').innerHTML = `<button data-qo="1" class="${out ? 'on' : ''}">出门也能用</button><button data-qo="0" class="${out ? '' : 'on'}">只在家里</button>`;
    $('qrOpts').hidden = false;
  }
  $('qrReset').hidden = false;
  $('qrReset').textContent = '换一个链接';
}
$('qrOpts').addEventListener('click', e => { const b = e.target.closest('[data-qo]'); if (b) { qrOut = b.dataset.qo === '1'; showListsQr(); } });
$('qrReset').addEventListener('click', async () => {
  if (!qrResetArmed) {
    $('qrReset').textContent = '旧的码马上失效，确定？';
    qrResetArmed = setTimeout(() => { qrResetArmed = null; $('qrReset').textContent = '换一个链接'; }, 4000);
    return;
  }
  clearTimeout(qrResetArmed); qrResetArmed = null;
  await dailyPost('lists', { op: 'reset_secret', name: '购物清单' });
  showListsQr();
  toast('换好了：以前扫过的码都打不开了');
});
$('qrClose').addEventListener('click', () => { $('qrOv').hidden = true; });
$('listsPhone').addEventListener('click', showListsQr);
$('homeList').addEventListener('click', showListsQr);

/* ---- 做菜模式 (cook.py) ---- */
$('messages').addEventListener('click', e => {
  const b = e.target.closest('[data-cook]');
  if (!b || DEMO !== null) return;
  postJson('/api/cook/start', { card: b.dataset.cook }).then(r => { if (!r.ok) toast(r.error || '没开始', 'error'); });
});
function renderCook() {
  const c = ui.cook;
  $('cookOv').hidden = !(c && c.on);
  if (!c || !c.on) return;
  $('cookTitle').textContent = c.title;
  $('cookCount').textContent = `第 ${c.i + 1} / ${c.steps.length} 步`;
  $('cookDots').innerHTML = c.steps.map((_, i) => `<i class="${i <= c.i ? 'on' : ''}"></i>`).join('');
  $('cookStep').textContent = `第 ${c.i + 1} 步`;
  $('cookText').textContent = c.steps[c.i];
  $('cookPrev').disabled = c.i === 0;
  $('cookNext').textContent = c.i === c.steps.length - 1 ? '做好了' : '下一步';
  $('cookTimer').hidden = !c.minutes;
  $('cookVideo').hidden = !c.video;     // 菜谱分区里有这道菜的视频（设计画布第 60 块）
  if (c.video) {
    $('cookVideoName').textContent = c.video.title;
    $('cookVideoPic').innerHTML = c.video.cover ? `<img src="/api/music/cover/${encodeURIComponent(c.video.cover)}" alt="" onerror="this.remove()">` : '';
  }
  $('cookSay').textContent = `不用叫醒，直接说「下一步」「上一步」「再说一遍」「开始计时」「退出做菜」${c.video ? '「看视频」' : ''}`;
  if (c.minutes) $('cookTimer').textContent = `⏱ 定 ${c.minutes} 分钟`;
}
const cookPost = (path, body) => DEMO === null && postJson(path, body || {}).then(r => { if (!r.ok && r.error) toast(r.error, 'error'); });
$('cookPrev').addEventListener('click', () => cookPost('/api/cook/go', { by: -1 }));
$('cookNext').addEventListener('click', () => ui.cook && ui.cook.i === ui.cook.steps.length - 1 ? cookPost('/api/cook/stop') : cookPost('/api/cook/go', { by: 1 }));
$('cookExit').addEventListener('click', () => cookPost('/api/cook/stop'));
$('cookTimer').addEventListener('click', () => cookPost('/api/cook/timer'));
$('cookVideo').addEventListener('click', () => musicPost({ action: 'cook_video' }));

/* ---- 待机页 and the family album ---- */
// 家庭相册在网关上（设计画布第 66 块）：show 是要轮播的 [{u, id, otd, taken, p（竖照）, a（相册名）}]；
// 样式 corner 照片 + 角落时钟、photo 只放照片、clock 时钟和天气；横屏遇到竖照两张并排；interval 秒换一张
const sb = { last: Date.now(), shown: false, idx: -1, layer: 0, armed: null, timer: null, clock: null, want: 0 };
const SB_SOURCE = [['hub', '家庭相册（网关）'], ['local', '只放这台的照片'], ['none', '不放照片']];
const SB_STYLE = [['corner', '照片 + 角落时钟'], ['photo', '只放照片'], ['clock', '时钟和天气'], ['big', '大时钟'], ['flip', '翻页时钟'], ['black', '纯黑']];
// 时钟屏保（来自 fubin0478/thinksmart-view）：这几种不放照片；待机时左右滑动换一种，「纯黑」把背光关掉
const SB_FACES = ['clock', 'big', 'flip', 'black'];
const SB_FACE_NAME = { clock: '时钟和天气', big: '大时钟', flip: '翻页时钟', black: '纯黑' };
function renderStandbyCard() {
  const st = ui.standby;
  if (!st) return;
  const src = st.source || (st.album ? 'hub' : 'none'), hub = st.hub || { albums: [] };
  $('sbCard').classList.toggle('off', !st.enabled);
  $('sbSwitch').setAttribute('aria-checked', String(!!st.enabled));
  $('sbNow').textContent = st.enabled ? `没人说话 ${st.minutes} 分钟后` : '';
  $('sbMinutes').innerHTML = st.choices.map(m => `<button data-m="${m}" class="${m === st.minutes ? 'on' : ''}">${m} 分钟</button>`).join('');
  $('sbSource').innerHTML = SB_SOURCE.map(([k, n]) => `<button data-src="${k}" class="${src === k ? 'on' : ''}">${n}</button>`).join('');
  $('sbAlbRow').hidden = src !== 'hub' || !hub.albums.length;
  $('sbAlbums').innerHTML = [['', '全部'], ...hub.albums.map(a => [a.id, a.name])].map(([id, n]) =>
    `<button data-alb="${esc(id)}" class="${(id ? (st.albums || []).includes(id) : !st.albums) ? 'on' : ''}">${esc(n)}</button>`).join('');
  $('sbStyleRow').hidden = false;
  $('sbIntRow').hidden = src === 'none' || SB_FACES.includes(st.style);
  const dash = ui.looks && ui.looks.layout === 'dashboard';
  $('sbNear').innerHTML = Object.entries(st.near_choices || { stay: '保持屏保' })
    .filter(([k]) => dash || !['smart', 'plan'].includes(k) || st.near === k)     // 经典首页没有家居、日程两页
    .map(([k, n]) => `<button data-near="${k}" class="${(st.near || 'stay') === k ? 'on' : ''}">${n}</button>`).join('');
  $('sbStyle').innerHTML = SB_STYLE.map(([k, n]) => `<button data-sty="${k}" class="${(st.style || 'corner') === k ? 'on' : ''}">${n}</button>`).join('');
  $('sbInterval').innerHTML = [10, 15, 30, 60].map(v => `<button data-int="${v}" class="${(st.interval || 15) === v ? 'on' : ''}">${v < 60 ? v + ' 秒' : '1 分钟'}</button>`).join('');
  $('sbAlbumSub').textContent = src === 'hub' ? (hub.total ? `网关相册：这台存了 ${hub.count} 张（共 ${hub.total} 张）${st.photos.length ? `；下面是这台自己的 ${st.photos.length} 张，网关后台能收进全家的相册` : ''}`
      : '网关相册还没有照片：在网关后台「家庭相册」里加，或者用下面的按钮先传到这台')
    : src === 'local' ? (st.photos.length ? `这台自己的 ${st.photos.length} 张照片` : '还没有照片，用手机传几张') : '';
  $('sbThumbs').innerHTML = st.photos.map(u => `<button data-del="${esc(u.split('/').pop())}" class="${sb.armed === u.split('/').pop() ? 'armed' : ''}"><img src="${esc(u)}" alt="" loading="lazy"></button>`).join('');
  $('sbAdd').hidden = st.photos.length >= st.max;
  nearWatch();
  if (st.want && st.want !== sb.want) { sb.want = st.want; if (Date.now() - st.want < 120000) sb.pending = Date.now(); }   // 说了「放相册」
}
async function setStandby(body) {
  if (DEMO !== null) return;
  const r = await postJson('/api/standby', body);
  if (r.ok) { ui.standby = r.standby; renderStandbyCard(); } else if (r.error) toast(r.error, 'error');
}
$('sbSwitch').addEventListener('click', () => setStandby({ enabled: !(ui.standby && ui.standby.enabled) }));
$('sbSource').addEventListener('click', e => { const b = e.target.closest('[data-src]'); if (b) setStandby({ source: b.dataset.src }); });
$('sbStyle').addEventListener('click', e => { const b = e.target.closest('[data-sty]'); if (b) setStandby({ style: b.dataset.sty }); });
$('sbInterval').addEventListener('click', e => { const b = e.target.closest('[data-int]'); if (b) setStandby({ interval: Number(b.dataset.int) }); });
$('sbAlbums').addEventListener('click', e => {
  const b = e.target.closest('[data-alb]');
  if (!b) return;
  const id = b.dataset.alb, cur = (ui.standby.albums || []).slice();
  const next = !id ? null : cur.includes(id) ? cur.filter(x => x !== id) : [...cur, id];
  setStandby({ albums: next && next.length ? next : null });
});
$('sbNear').addEventListener('click', e => { const b = e.target.closest('[data-near]'); if (b) setStandby({ near: b.dataset.near }); });
$('sbMinutes').addEventListener('click', e => { const b = e.target.closest('[data-m]'); if (b) setStandby({ minutes: Number(b.dataset.m) }); });
$('sbThumbs').addEventListener('click', e => {
  const b = e.target.closest('[data-del]');
  if (!b) return;
  if (sb.armed !== b.dataset.del) { sb.armed = b.dataset.del; renderStandbyCard(); setTimeout(() => { sb.armed = null; renderStandbyCard(); }, 3000); return; }
  sb.armed = null; setStandby({ delete: b.dataset.del });
});
$('sbAdd').addEventListener('click', () => DEMO === null && postJson('/api/album/start').then(r => { if (!r.ok) toast(r.error || '没开成', 'error'); }));
function standbyBusy() {
  const st = ui.status || {};
  // 设备详情、确认框不是 .sheet：也算在用，待机页不盖上来
  return st.state !== 'idle' || (ui.gentle && ui.gentle.active) || document.querySelector('.sheet.on, .h-detail.on, .h-confirm.on') || ui.photo || (ui.cook && ui.cook.on) || !$('qrOv').hidden
    || (ui.alarms && ui.alarms.ringing) || ww.holding || bc.holding || (typeof slides !== 'undefined' && slides.show);
}
function nearWatch() {
  const want = !!(sb.shown && ui.standby && ui.standby.near && ui.standby.near !== 'stay');
  // 变了就说；看着的时候每分钟再说一次（客户端重启过，屏幕提示里的 watch 就没了）
  if (DEMO !== null || (want === sb.watching && !(want && Date.now() - (sb.watchAt || 0) > 60000))) return;
  sb.watching = want; sb.watchAt = Date.now();
  postJson('/api/near-watch', { on: want }).catch(() => { sb.watching = null; });
}
// 待机时接近传感器看到有人走近（系统层写 near_at，客户端发 near 事件）：去「有人走近时」选的那页
function goNear() {
  const t = ui.standby && ui.standby.near;
  if (!sb.shown || !t || t === 'stay') return;
  showStandby(false);
  sb.last = Date.now();
  if (t === 'work') { if (window.openWork) window.openWork(true); return; }
  if (window.dashTab && window.dashTab(t)) return;
  if (t === 'tools' && window.openTools) window.openTools(true);   // 经典首页：工具箱盖上来；家居、日程就是首页
}
function showStandby(on) {
  if (on === sb.shown) return;
  sb.shown = on;
  $('standby').hidden = !on;
  nearWatch();
  clearInterval(sb.timer); clearInterval(sb.clock);
  if (on) {
    sb.face = null; renderClock(); nextPhoto();
    sb.clock = setInterval(renderClock, 1000);
    sb.timer = setInterval(nextPhoto, Math.max(10, (ui.standby && ui.standby.interval) || 15) * 1000);
  } else { sb.forced = false; sb.face = null; sb.down = null; if (DEMO === null) postJson('/api/album/now', { id: null }).catch(() => {}); }
}
function standbyPhotos() {
  const st = ui.standby || {}, night = (ui.status.sleep || {}).active && st.night !== 'play';
  return st.album !== false && !SB_FACES.includes(st.style) && !night ? st.show || (st.photos || []).map(u => ({ u })) : [];
}
// 用哪种钟面：big / flip / black，或 null（原来的时钟和照片）
function standbyFace() {
  const st = ui.standby || {};
  return ['big', 'flip', 'black'].includes(st.style) ? st.style : null;
}
function renderFace() {
  const face = standbyFace(), el = $('sbFace');
  el.hidden = !face;
  if (!face) { sb.face = null; return; }
  if (!el.firstChild) Saver.mount(el);
  if (face === 'black' && sb.face !== 'black' && DEMO === null) postJson('/api/screen-black').catch(() => {});
  const first = sb.face !== face;
  sb.face = face;
  const now = Date.now() / 1000, items = [], al = ui.alarms || {};
  const timers = (al.items || []).filter(v => v.kind === 'timer' && v.at > now).map(v => v.at);
  if ((al.missed || []).length) items.push({ kind: 'alarm', text: `错过 ${al.missed.length} 个`, hot: true });
  if (timers.length) { const s = Math.round(Math.min(...timers) - now); items.push({ kind: 'timer', text: `${pad(Math.floor(s / 60))}:${pad(s % 60)}`, hot: true }); }
  const next = (al.items || []).find(v => v.kind !== 'timer' && v.at > now && v.at - now <= 86400);
  if (next) items.push({ kind: 'alarm', text: hhmm(next.at) });
  const w = ui.today && ui.today.weather, lunar = (ui.today && ui.today.lunar) || '';
  const d = new Date();
  Saver.render({ face, portrait: innerHeight > innerWidth, night: !!(ui.status.sleep || {}).active, animate: !first && !document.hidden,
    date: `${d.getMonth() + 1}月${d.getDate()}日 ${'日一二三四五六'.split('').map(c => '星期' + c)[d.getDay()]}`,
    lunar: lunar && lunar.text ? `农历${lunar.text}${lunar.term || lunar.festival ? ' ' + (lunar.term || lunar.festival) : ''}` : '', wx: w ? { text: w.text, temp: w.temp } : null, items });
}
function renderClock() {
  if (sb.shown) renderFace();
  const now = new Date();
  // 每秒走一次（翻页时钟要准点翻）：没变的不写，CPU 画的页面不会每秒整块重画
  setText('sbTime', pad(now.getHours()) + ':' + pad(now.getMinutes()));
  if ($('sbDate').innerHTML !== $('bigDate').innerHTML) $('sbDate').innerHTML = $('bigDate').innerHTML;
  const w = ui.today && ui.today.weather, n = v => (v === null || v === undefined ? '?' : Math.round(v));
  const wx = w ? `<span style="font-size:64px">${esc(w.icon || '')}</span><b>${n(w.temp)}°</b><span>${esc(w.text)} · ${n((w.today || {}).min)}~${n((w.today || {}).max)}°</span>` : '';
  if (sb.wx !== wx) { sb.wx = wx; $('sbWx').innerHTML = wx; }
  const next = ui.alarms && ui.alarms.items.find(v => v.kind !== 'timer');
  if ($('sbAlarm').hidden !== !next) $('sbAlarm').hidden = !next;
  if (next) setText('sbAlarm', `⏰ ${dayText(next.at)} ${hhmm(next.at)} ${next.label || ''}`);
}
function photoCaption(x) {
  if (!x || !x.taken) return x && x.a ? esc(x.a) : '';
  const t = new Date(x.taken * 1000), d = `${t.getFullYear()} 年 ${t.getMonth() + 1} 月 ${t.getDate()} 日`;
  return x.otd ? `那年今日 · ${d}${x.a ? '<br>' + esc(x.a) : ''}` : `${x.a ? esc(x.a) + ' · ' : ''}${t.getFullYear()} 年 ${t.getMonth() + 1} 月`;
}
function nextPhoto() {
  const st = ui.standby || {}, photos = standbyPhotos();
  $('standby').classList.toggle('plain', !photos.length);
  $('standby').classList.toggle('photo-only', !!photos.length && st.style === 'photo');
  const layers = [$('sbPhotoA'), $('sbPhotoB')];
  if (!photos.length) { layers.forEach(l => l.classList.remove('on')); $('sbCap').innerHTML = ''; return; }
  sb.idx = (sb.idx + 1) % photos.length;
  const pick = [photos[sb.idx]];
  // 横屏遇到竖照：下一张也是竖照就两张并排
  if (innerWidth > innerHeight && pick[0].p && photos.length > 2 && photos[(sb.idx + 1) % photos.length].p) { sb.idx = (sb.idx + 1) % photos.length; pick.push(photos[sb.idx]); }
  const layer = layers[sb.layer ^ 1];
  let left = pick.length;
  layer.innerHTML = '';
  pick.forEach(x => {
    const img = new Image();
    img.alt = '';
    img.onload = img.onerror = () => { if (--left) return; layer.classList.add('on'); layers[sb.layer].classList.remove('on'); sb.layer ^= 1; };
    img.src = x.u;
    layer.appendChild(img);
  });
  $('sbCap').innerHTML = photoCaption(pick[0]);
  if (DEMO === null) postJson('/api/album/now', { id: pick[0].id || null }).catch(() => {});
}
function albumNext() { if (sb.shown) { nextPhoto(); clearInterval(sb.timer); sb.timer = setInterval(nextPhoto, Math.max(10, (ui.standby && ui.standby.interval) || 15) * 1000); } };
// any touch: back to the home page (the touch that ends the standby page does nothing else)
document.addEventListener('pointerdown', e => {
  sb.last = Date.now(); sb.pending = 0;
  if (sb.shown) { e.preventDefault(); e.stopPropagation(); sb.down = { x: e.clientX, y: e.clientY, at: Date.now() }; sb.eatClick = Date.now(); }
}, true);
// 待机时：左右滑动换一种钟面（照片时换下一张），点一下只退出待机，不落到下面的按钮上
document.addEventListener('pointerup', e => {
  if (!sb.shown || !sb.down) return;
  e.preventDefault(); e.stopPropagation();
  const dx = e.clientX - sb.down.x, dy = e.clientY - sb.down.y;
  sb.down = null; sb.eatClick = Date.now();
  if (Math.abs(dx) > 80 && Math.abs(dx) > Math.abs(dy) * 1.5) {
    const st = ui.standby || {};
    if (SB_FACES.includes(st.style)) {
      const i = SB_FACES.indexOf(st.style), face = SB_FACES[(i + (dx < 0 ? 1 : SB_FACES.length - 1)) % SB_FACES.length];
      ui.standby = { ...st, style: face };
      renderClock(); nextPhoto();
      if (face !== 'black') Saver.pill(SB_FACE_NAME[face]);
      setStandby({ style: face });
    } else albumNext();
    return;
  }
  showStandby(false);
}, true);
document.addEventListener('click', e => {
  if (sb.eatClick && Date.now() - sb.eatClick < 800) { e.preventDefault(); e.stopPropagation(); sb.eatClick = 0; }
}, true);
setInterval(() => {
  const st = ui.standby;
  // 说了「放相册」：对话结束、页面空下来就进（等不过 2 分钟）
  if (sb.pending && Date.now() - sb.pending > 120000) sb.pending = 0;
  if (sb.pending && st && !standbyBusy()) { sb.pending = 0; sb.last = 0; if (!sb.shown) { showStandby(true); sb.forced = true; } return; }
  if (!st || (!st.enabled && !sb.forced) || standbyBusy()) { sb.last = Math.max(sb.last, standbyBusy() ? Date.now() : 0); if (sb.shown) showStandby(false); return; }
  if (!sb.shown && Date.now() - sb.last > st.minutes * 60000) showStandby(true);
  nearWatch();
}, 1000);

/* ---- 温柔叫醒（gentle.py，设计画布第 46 块）：设置卡片、叫醒中的那一条；叫醒中碰屏幕就停 ---- */
let gentleTimer = null;
function renderGentle() {
  const g = ui.gentle;
  if (!g) return;
  $('gentleSwitch').setAttribute('aria-checked', String(!!g.enabled));
  $('gentleMore').classList.toggle('off', !g.enabled);
  $('gentleBirds').setAttribute('aria-checked', String(!!g.birds));
  $('gentleMinutes').innerHTML = (g.minutes_choices || [5, 10, 15, 30]).map(m =>
    `<button data-gm="${m}" class="${m === g.minutes ? 'on' : ''}">${m} 分钟</button>`).join('');
  const a = g.active;
  $('gentleBar').hidden = $('gentleGlow').hidden = !a;
  document.body.classList.toggle('gentle-on', !!a);
  clearInterval(gentleTimer); gentleTimer = null;
  if (a) {
    const tick = () => {
      const left = Math.max(0, Math.round((a.at * 1000 - Date.now()) / 60000));
      $('gentleSub').textContent = `${hhmm(a.at)} ${a.label || '闹钟'} · ${left ? `还有 ${left} 分钟` : '马上响'}`;
    };
    tick(); gentleTimer = setInterval(tick, 15000);
  }
}
async function setGentle(body) {
  const r = await postJson('/api/gentle', body);
  if (r.ok) { ui.gentle = r.gentle; renderGentle(); } else if (r.error) toast(r.error, 'error');
}
$('gentleSwitch').addEventListener('click', () => setGentle({ enabled: !(ui.gentle && ui.gentle.enabled) }));
$('gentleBirds').addEventListener('click', () => setGentle({ birds: !(ui.gentle && ui.gentle.birds) }));
$('gentleMinutes').addEventListener('click', e => { const b = e.target.closest('[data-gm]'); if (b) setGentle({ minutes: +b.dataset.gm }); });
$('gentleStop').addEventListener('click', () => setGentle({ stop: true }));
document.addEventListener('pointerdown', () => { if (ui.gentle && ui.gentle.active) setGentle({ stop: true }); }, true);

/* ---- 儿童模式 (kids.py, 设计画布第 10 块) ---- */
function renderKids() {
  const k = ui.kids;
  if (!k) return;
  $('kidsCard').classList.toggle('off', !k.enabled);
  $('kidsSwitch').setAttribute('aria-checked', String(!!k.enabled));
  $('kidsNow').textContent = k.enabled ? `${k.age} 岁 · 今天聊了 ${k.used_minutes} 分钟${k.blocked === 'limit' ? '（到上限了）' : k.blocked === 'bedtime' ? '（睡觉时间）' : ''}` : '';
  $('kidsAge').textContent = `${k.age} 岁`;
  $('kidsMin').textContent = k.daily_minutes ? `${k.daily_minutes} 分` : '不限';
  $('kidsBed').textContent = k.bedtime || '不限';
  for (const b of $('kidsVoice').children) b.classList.toggle('on', b.dataset.v === k.voice);
  const wk = k.week || [], top = Math.max(30, ...wk.map(d => d.minutes));
  const wd = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
  $('weekToday').textContent = `今天 ${k.used_minutes} 分钟`;
  $('weekBars').innerHTML = wk.map((d, i) => `<div class="wb"><small>${d.minutes || ''}</small><i style="transform:scaleY(${Math.max(.02, d.minutes / top)})"></i>` +
    `<span>${i === wk.length - 1 ? '今天' : wd[new Date(d.date + 'T12:00').getDay()]}</span></div>`).join('');
}
$('learnGrid').addEventListener('click', async e => {
  const b = e.target.closest('[data-learn]');
  if (!b || DEMO !== null) return;
  const r = await postJson('/api/learn', { kind: b.dataset.learn });
  if (r.ok) $('settings').classList.remove('on'); else toast(r.error || '没开始', 'error');
});
async function setKids(body) {
  if (DEMO !== null) return;
  const r = await postJson('/api/kids', body);
  if (r.ok) { ui.kids = r.kids; renderKids(); } else if (r.error) toast(r.error, 'error');
}
$('kidsSwitch').addEventListener('click', () => setKids({ enabled: !(ui.kids && ui.kids.enabled) }));
$('kidsVoice').addEventListener('click', e => { const b = e.target.closest('[data-v]'); if (b) setKids({ voice: b.dataset.v }); });
$('kidsCard').addEventListener('click', e => {
  const b = e.target.closest('.bc-step [data-k]');
  if (!b || !ui.kids) return;
  const d = Number(b.dataset.d);
  if (b.dataset.k === 'age') setKids({ age: Math.max(1, Math.min(14, ui.kids.age + d)) });
  else if (b.dataset.k === 'min') setKids({ minutes_step: d });
  else setKids({ bedtime_shift: d });
});

/* ---- 外观: theme, avatar, home blocks (looks.py, 设计画布第 8 块) ---- */
const AVATAR_DOT = { orb: 'radial-gradient(circle at 34% 28%,#f2f4ff,#b4bde8 20%,#5b65a8 58%,#191d45)' };
const THEME_DOT = { night: 'linear-gradient(135deg,#18245a,#050813)', dawn: 'linear-gradient(135deg,#ffe3c4,#f3ecff)', lavender: 'linear-gradient(135deg,#f3eeff,#a99cff)',
  forest: 'linear-gradient(135deg,#1d4a3a,#06100c)', candy: 'linear-gradient(135deg,#ffd6ec,#c9ecff)', black: '#000',
  auto: 'linear-gradient(90deg,#ffe3c4 50%,#18245a 50%)' };
const BLOCK_ELS = { clock: ['greet', 'bigTime'], date: ['bigDate'], weather: ['homeWeather'], alarms: ['nextAlarms', 'missedBox', 'homeNotes', 'homeList'],
  suggest: ['tryLabel', 'chips'], devices: ['homeDevices'], work: ['homeWork'], lights: ['homeLights'] };
let looksArmed = null;
// 照片形象的几个样子（设计画布第 26 块）：待机、在听、在想、在说；没传的状态用待机那张
let avPoses = null;
const POSE_OF = { idle: 0, connecting: 0, listening: 1, thinking: 2, speaking: 3 };
// 仪表盘的两处形象（设计画布第 43 块）：首页卡片用待机那张，底栏跟着状态；睡觉时都用睡觉那张。光球时不放图
function dashAvSrc(live) {
  if (!avPoses) return '';
  const pose = document.body.classList.contains('sleeping') ? 4 : live ? POSE_OF[document.body.dataset.state] || 0 : 0;
  return avPoses[pose] || avPoses[0];
}
window.dashAvSrc = dashAvSrc;
function showDashAv() {
  document.querySelectorAll('.d-orb img').forEach(img => {
    const url = dashAvSrc(!!img.closest('.dash-ask'));
    if ((img.getAttribute('src') || '') !== url) { if (url) img.src = url; else img.removeAttribute('src'); }
  });
}
function showAvPose() {
  showDashAv();
  if (!avPoses) return;
  const pose = document.body.classList.contains('sleeping') ? 4 : POSE_OF[document.body.dataset.state] || 0;
  const url = avPoses[pose] || avPoses[0];
  document.body.classList.toggle('av-has-sleep', !!avPoses[4]);
  if ($('avPhoto').getAttribute('src') !== url) $('avPhoto').src = url;
}
function renderLooks() {
  const l = ui.looks;
  if (!l) return;
  document.body.dataset.theme = l.theme_now;
  try { localStorage.setItem('bootTheme', l.theme_now); } catch (e) { /* 下次开机先用默认主题铺背景 */ }
  const photo = l.avatar.startsWith('photo:') && l.photos.find(p => p.id === l.avatar);
  const recent = (l.pack && l.pack.recent) || [];
  const pk = l.avatar.startsWith('pack:') && recent.find(p => p.id === l.avatar);   // 形象库（设计画布第 41 块）
  document.body.dataset.avatar = photo ? 'photo' : pk ? 'pack' : l.avatar;
  document.body.classList.toggle('av-photo-on', !!(photo || pk));
  document.body.classList.toggle('av-cutout', !!(pk || (photo && photo.cutout)));   // 透明的全身公仔：不裁圆
  avPoses = pk ? pk.poses : photo ? (photo.poses && photo.poses.length ? photo.poses : [photo.url]) : null;
  showAvPose();
  // home blocks: CSS order inside the welcome column; missed alarms always show with the alarms
  l.blocks.forEach((b, i) => (BLOCK_ELS[b.id] || []).forEach((id, k) => {
    const el = $(id);
    if (!el) return;
    el.style.order = String(i * 10 + k);
    el.classList.toggle('hidden-block', !b.on && id !== 'missedBox' && id !== 'homeNotes');   // missed alarms and notes always show
  }));
  $('looksNow').textContent = `${l.themes[l.theme]} · ${(l.avatars.concat(l.photos, recent).find(a => a.id === l.avatar) || {}).name || ''}`;
  $('looksThemes').innerHTML = Object.entries(l.themes).map(([k, name]) =>
    `<button data-theme="${k}" class="card2 ${k === l.theme ? 'on' : ''}" style="background:var(--card2)"><i style="background:${THEME_DOT[k]}"></i>${esc(name)}</button>`).join('');
  $('looksLayouts').innerHTML = Object.entries(l.layouts || {}).map(([k, name]) =>
    `<button data-layout="${k}" class="${k === l.layout ? 'on' : ''}">${esc(name)}</button>`).join('');
  $('looksDashBox').hidden = l.layout !== 'dashboard';
  $('looksDashTabs').innerHTML = Object.entries(l.dash_tabs || {}).map(([k, name]) =>
    `<button data-dtab="${k}" class="${k === l.dash_default ? 'on' : ''}">${esc(name)}</button>`).join('');
  $('looksDash').innerHTML = (l.dash_cards || []).map((b, i, all) => `<div class="al"><div class="al-text"><b>${esc(b.name)}</b></div>` +
    `<div class="bc-step"><button data-dmove="${b.id}" data-by="-1" ${i ? '' : 'disabled'} aria-label="上移">↑</button>` +
    `<button data-dmove="${b.id}" data-by="1" ${i < all.length - 1 ? '' : 'disabled'} aria-label="下移">↓</button></div>` +
    `<button class="switch" data-dtoggle="${b.id}" role="switch" aria-checked="${b.on}" aria-label="${esc(b.name)}"><i></i></button></div>`).join('');
  if (window.dashRender) window.dashRender();
  // 光球、最近用过的形象库款式（新的在前）、照片形象、用照片生成、更多形象（打开形象库，pack.js）
  $('looksAvatars').innerHTML = l.avatars.map(a =>
    `<button data-avatar="${a.id}" class="${a.id === l.avatar ? 'on' : ''}"><span class="dot" style="background:${AVATAR_DOT[a.id]}"></span>${esc(a.name)}</button>`).join('') +
    recent.map(p => `<button data-avatar="${p.id}" class="${p.id === l.avatar ? 'on' : ''}"><img class="pk" src="${esc(p.thumb)}" alt="">` +
      `<span class="nm">${esc(p.name)}</span></button>`).join('') +
    l.photos.map(p => `<button data-avatar="${p.id}" class="${p.id === l.avatar ? 'on' : ''}"><img src="${esc(p.url)}" alt="">` +
      `${looksArmed === p.id ? '确定删除？' : '照片形象'}<span class="x" data-del="${p.id}">×</span></button>`).join('') +
    `<button class="add" id="looksAdd"><span style="font-size:34px">＋</span>用照片生成</button>`;
  // 「更多形象」放在标题这一行（设计评审：放在格子里时常常一个人占一行）
  $('looksMore').hidden = !(l.pack && l.pack.available);
  $('looksMoreN').textContent = l.pack && l.pack.available ? ` ${l.pack.count} 款` : '';
  if (window.packRender) window.packRender();
  $('looksBlocks').innerHTML = l.blocks.map((b, i) =>
    `<div class="al ${b.on ? '' : 'off'}"><div class="al-text"><b>${esc(b.name)}</b></div>` +
    `<div class="bc-step"><button data-move="${b.id}" data-by="-1" ${i ? '' : 'disabled'} aria-label="上移">↑</button>` +
    `<button data-move="${b.id}" data-by="1" ${i < l.blocks.length - 1 ? '' : 'disabled'} aria-label="下移">↓</button></div>` +
    `<button class="switch" data-toggle="${b.id}" role="switch" aria-checked="${b.on}" aria-label="${esc(b.name)}"><i></i></button></div>`).join('');
}
async function setLooks(body) {
  if (DEMO !== null) return;
  const r = await postJson('/api/looks', body);
  if (r.ok) { ui.looks = r.looks; renderLooks(); } else if (r.error) toast(r.error, 'error');
}
$('looksThemes').addEventListener('click', e => { const b = e.target.closest('[data-theme]'); if (b) setLooks({ theme: b.dataset.theme }); });
$('looksLayouts').addEventListener('click', e => { const b = e.target.closest('[data-layout]'); if (b) setLooks({ layout: b.dataset.layout }); });
$('looksDashTabs').addEventListener('click', e => { const b = e.target.closest('[data-dtab]'); if (b) setLooks({ dash_default: b.dataset.dtab }); });
$('looksDash').addEventListener('click', e => {
  const m = e.target.closest('[data-dmove]');
  if (m) return setLooks({ dash_move: { id: m.dataset.dmove, by: Number(m.dataset.by) } });
  const t = e.target.closest('[data-dtoggle]');
  if (t) setLooks({ dash_toggle: t.dataset.dtoggle });
});
$('looksMore').addEventListener('click', () => window.packOpen && window.packOpen());
$('looksAvatars').addEventListener('click', e => {
  const del = e.target.closest('[data-del]');
  if (del) {
    e.stopPropagation();
    if (looksArmed !== del.dataset.del) { looksArmed = del.dataset.del; renderLooks(); setTimeout(() => { looksArmed = null; renderLooks(); }, 3000); return; }
    looksArmed = null;
    return setLooks({ delete: del.dataset.del });
  }
  if (e.target.closest('#looksAdd')) return startAvatarPhoto();
  const b = e.target.closest('[data-avatar]');
  if (b) setLooks({ avatar: b.dataset.avatar });
});
$('looksBlocks').addEventListener('click', e => {
  const m = e.target.closest('[data-move]');
  if (m) return setLooks({ move: { id: m.dataset.move, by: Number(m.dataset.by) } });
  const t = e.target.closest('[data-toggle]');
  if (t) setLooks({ toggle: t.dataset.toggle });
});
function renderToday() {
  const w = ui.today && ui.today.weather;
  $('homeWeather').hidden = !w;
  if (w) {
    const n = v => (v === null || v === undefined ? '?' : Math.round(v));
    const t = w.today || {};
    $('homeWeather').innerHTML = `<span class="hw-icon">${esc(w.icon || '')}</span><span class="hw-temp">${n(w.temp)}°</span>` +
      `<div class="hw-text"><b>${esc(w.text)}${w.feels !== null && w.feels !== undefined ? ` · 体感 ${n(w.feels)}°` : ''}</b>` +
      `今天 ${n(t.min)}~${n(t.max)}°${t.rain !== null && t.rain !== undefined ? ` · 降水 ${n(t.rain)}%` : ''}${w.air ? ` · 空气${esc(w.air)}` : ''}` +
      `${w.stale_min ? ` · ${w.stale_min < 60 ? w.stale_min + ' 分钟' : Math.floor(w.stale_min / 60) + ' 小时'}前的` : ''}</div>`;
  }
  tick();
}
async function startAvatarPhoto() {
  if (DEMO !== null) return;
  const r = await postJson('/api/avatar/start');
  if (!r.ok) toast(r.error || '没开成', 'error');
}

/* ---- 拍照问答: QR code for the phone, then its photo while the vision model looks (设计画布第 7 块) ---- */
let photoQrShown = null, photoTimer = null;
// 机身摄像头：有摄像头的拍照问先显示实时画面，3 秒后倒数 3、2、1 自动拍（设计画布第 27 块）
const cam = { on: false, timer: null, token: null };
function camStop() {
  clearTimeout(cam.timer); cam.timer = null; cam.on = false; cam.token = null;
  $('camOv').hidden = true; $('camCount').textContent = '';
  $('camView').removeAttribute('src');   // 断开实时画面：没人看了客户端就关摄像头
}
function camCountdown(n) {
  $('camCount').textContent = n || '';
  if (n > 0) { cam.timer = setTimeout(() => camCountdown(n - 1), 1000); return; }
  $('camFlash').classList.add('on'); requestAnimationFrame(() => requestAnimationFrame(() => $('camFlash').classList.remove('on')));
  cam.timer = null;
  postJson('/api/camera/shoot').then(r => {
    if (r && !r.ok && r.error) { toast(r.error, 'error'); if (ui.photo && ui.photo.purpose === 'ask') camArm(); }
  });
}
function camArm() { clearTimeout(cam.timer); $('camCount').textContent = ''; cam.timer = setTimeout(() => camCountdown(3), 3000); }
// 形象、相册也用机身摄像头（设计画布第 33 块）：点圆快门倒数 3、2、1 拍，拍一张下面多一个小图
const CAM_POSES = ['待机', '在听', '在想', '在说', '睡觉'];
function camWanted(p) {
  if (!p || !p.camera) return false;
  const n = (p.shots || []).length;
  if (p.purpose === 'avatar') return ['waiting', 'received'].includes(p.state) && n < CAM_POSES.length;
  return p.state === 'waiting';
}
function renderCamera(p) {
  if (!camWanted(p)) { if (cam.on) camStop(); return false; }
  const multi = p.purpose !== 'ask', shots = p.shots || [], n = shots.length;
  $('camOv').classList.toggle('shooting', !!p.shooting);
  $('camOv').classList.toggle('multi', multi);
  if (p.purpose === 'avatar') {
    $('camQ').textContent = `拍你的公仔 · 第 ${n + 1} 张`;
    $('camHint').textContent = n ? `接着拍「${CAM_POSES[n]}」的样子，拍几张都行；拍好了点「好了，选画风」`
      : '第 1 张是平时的样子，放进框里点圆按钮；接着可以拍在听、在想、在说、睡觉的样子';
    $('camShots').innerHTML = CAM_POSES.map((name, i) => shots[i] ? `<i class="got"><img src="${esc(shots[i])}" alt=""></i>` : `<i>${name}</i>`).join('');
    $('camDone').textContent = '好了，选画风';
  } else if (p.purpose === 'album') {
    $('camQ').textContent = '拍几张放进相册';
    $('camHint').textContent = n ? `已经拍了 ${n} 张，接着拍或者点「完成」` : '对着冲洗的老照片、孩子的画拍都行，放进框里点圆按钮';
    $('camShots').innerHTML = shots.slice(-6).map(u => `<i class="got"><img src="${esc(u)}" alt=""></i>`).join('');
    $('camDone').textContent = '完成';
  } else {
    $('camQ').textContent = `「${p.question}」`;
    $('camHint').textContent = '把东西对着屏幕上方的摄像头，放进框里';
  }
  $('camDone').disabled = !n;
  $('camPhone').textContent = multi ? '用手机' : '用手机拍';
  if (cam.on && cam.token === p.token) return true;
  cam.on = true; cam.token = p.token;
  $('camOv').hidden = false;
  $('camView').src = '/api/camera/preview?t=' + Date.now();
  if (!multi) camArm();     // 拍照问 3 秒后自动倒数；形象、相册等点快门
  return true;
}
$('camShoot').addEventListener('click', () => { clearTimeout(cam.timer); camCountdown(0); });
$('camShutter').addEventListener('click', () => { if (!cam.timer && !$('camOv').classList.contains('shooting')) camCountdown(3); });
$('camDone').addEventListener('click', () => { camStop(); postJson('/api/camera/done').then(r => { if (r && !r.ok && r.error) toast(r.error, 'error'); }); });
$('camPhone').addEventListener('click', () => { camStop(); postJson('/api/camera/phone'); });
$('camCancel').addEventListener('click', () => { camStop(); postJson('/api/photo/cancel'); });

function renderPhoto() {
  const p = ui.photo;
  const onCamera = renderCamera(p);
  $('photoOv').hidden = !p || onCamera;
  clearInterval(photoTimer);
  if (!p) return;
  const failed = ['error', 'expired', 'cancelled'].includes(p.state);
  const avatar = p.purpose === 'avatar';
  $('photoOv').classList.toggle('avatar', avatar);
  $('photoOv').classList.toggle('looking', p.state === 'received' && !avatar || p.state === 'generating');
  $('photoOv').classList.toggle('failed', failed || !!(avatar && p.error));
  if (photoQrShown !== p.url && window.drawQr) { window.drawQr($('photoQr'), p.url); photoQrShown = p.url; }
  const shown = avatar && p.state === 'generated' && p.preview ? p.preview : p.image;
  $('photoQr').hidden = !!shown;
  $('photoImg').hidden = !shown;
  if (shown && $('photoImg').getAttribute('src') !== shown) $('photoImg').src = shown;
  $('photoQ').hidden = avatar;
  $('photoQ').textContent = `「${p.question}」`;
  const pick = avatar && ['received', 'generated'].includes(p.state);
  $('photoStyles').hidden = !pick;
  if (pick) $('photoStyles').innerHTML = (p.styles || []).map(st =>
    `<button data-style="${st.id}" class="${st.id === p.style ? 'on' : ''}">${esc(st.name)}</button>`).join('');
  $('photoUse').hidden = !(avatar && p.state === 'generated' && p.preview);
  if (p.purpose === 'album') {
    $('photoQ').hidden = true;
    $('photoTitle').innerHTML = failed ? '没传成' : '用手机选几张<br>家里的照片';
    $('photoNote').textContent = failed ? (p.error || '出错了') : p.received ? `已经收到 ${p.received} 张，传完点「完成」` : '可以多选，一次最多 30 张；手机和小麦连同一个 Wi‑Fi';
    $('photoCancel').textContent = p.received ? '完成' : '取消';
    $('photoQr').hidden = false; $('photoImg').hidden = true;
    return;
  }
  if (avatar) {
    $('photoTitle').innerHTML = failed ? '没成功' : p.state === 'waiting' ? '拍一张正脸照<br>或者你的公仔' : p.state === 'received' ? '选一个画风'
      : p.state === 'generating' ? '正在画…' : '画好了';
    $('photoNote').textContent = failed || p.error ? (p.error || '出错了') : p.state === 'waiting' ? '脸要清楚、光线亮一点；手机和小麦连同一个 Wi‑Fi'
      : p.state === 'generating' ? '大约 15 秒' : p.state === 'generated' ? '满意就用它，不满意换个画风' : '通义万相会把照片画成卡通形象';
  } else {
    $('photoTitle').innerHTML = failed ? '没看成' : p.state === 'waiting' ? '用手机扫码，<br>拍一张照片' : '收到了，<br>正在看…';
    $('photoNote').textContent = failed ? (p.error || '出错了') : p.state === 'waiting' ? '手机和小麦连同一个 Wi‑Fi 才能打开' : '一般 3～8 秒';
  }
  $('photoCancel').textContent = failed ? '关闭' : '取消';
  const tick = () => {
    const s = Math.max(0, Math.round(p.expires - Date.now() / 1000));
    $('photoTime').textContent = p.state === 'waiting' ? `${Math.floor(s / 60)}:${pad(s % 60)} 后失效` : '';
  };
  tick();
  if (p.state === 'waiting') photoTimer = setInterval(tick, 1000);
}
$('photoCancel').addEventListener('click', () => { ui.photo = null; renderPhoto(); if (DEMO === null) postJson('/api/photo/cancel'); });
$('photoStyles').addEventListener('click', async e => {
  const b = e.target.closest('[data-style]');
  if (!b || DEMO !== null) return;
  const r = await postJson('/api/avatar/style', { style: Number(b.dataset.style) });
  if (!r.ok) toast(r.error || '没开始画', 'error');
});
$('photoUse').addEventListener('click', async () => {
  if (DEMO !== null) return;
  const r = await postJson('/api/avatar/use');
  if (r.ok) toast('换上新形象了'); else toast(r.error || '没换成', 'error');
});
$('btnPhoto').addEventListener('click', async () => {
  if (DEMO !== null) {
    ui.photo = { token: 'demo', url: 'http://10.10.10.224:16688/photo/demo', question: '这是什么', expires: Date.now() / 1000 + 300, state: 'waiting' };
    return renderPhoto();
  }
  const r = await postJson('/api/photo', { question: '这是什么' });
  if (!r.ok) toast(r.error || '没开成', 'error');
  else if (!r.vision_ready) toast('网关还没配置看图模型：在网关后台「大模型 → 看图模型」填 Key', 'error');
});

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
function updateCountdowns(root) {
  for (const el of root.querySelectorAll('[data-left]')) {
    const text = left(Number(el.dataset.left));
    if (el.textContent !== text) el.textContent = text;
  }
}
function tickAlarms() {
  const timer = ui.alarms.items.find(v => v.kind === 'timer');
  if (timer) updateCountdowns(document);
  setText('timerText', timer ? left(timer.at) : '');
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

/* ---- settings: software update (update.py: the root updater installs, the page only asks) ---- */
const UPD_STAGE = { preparing: '正在准备', downloading: '正在下载', installing: '正在安装',
                    testing: '正在重启并自检', rolling_back: '自检没通过，正在退回' };
let updArmed = 0;   // first tap on 更新 arms it, a second one within 5 s installs
let updStarting = 0;   // request sent, the updater hasn't reported yet (it takes a few seconds to start)
const mb = n => (n / 1048576).toFixed(n < 10485760 ? 1 : 0) + ' MB';
function ago(t) {
  const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60));
  return m < 2 ? '刚刚' : m < 60 ? `${m} 分钟前` : m < 1440 ? `${Math.round(m / 60)} 小时前` : `${Math.round(m / 1440)} 天前`;
}
// After an update: the state it left, both versions, whatever this run installed. One tap installs
// the system layer and then the client, and an older updater keeps only the last one's message
// (已更新到 0.1.5); the versions themselves are always right.
function updDoneText(u, job) {
  const sys = (u || {}).system || {};
  if (!sys.current || !ui.version) return job.message || '更新完成';
  return `更新完成：系统层 ${sys.current} · 客户端 ${ui.version}`
    + (/重启设备后生效/.test(job.message || '') ? '，部分改动重启设备后生效' : '');
}
function updParts(u) {
  // what one tap installs, in the updater's order: the system layer (shell, audio...) first
  const parts = [], sys = u.system || {}, sa = sys.available;
  if (sa && !(sa.missing || []).length) parts.push({ key: 'system', name: '系统层', ...sa });
  if (u.available) parts.push({ key: 'client', name: '客户端', ...u.available });
  return parts;
}
function renderUpdate() {
  const u = ui.update || {}, job = u.job || {}, sys = u.system || {};
  const parts = updParts(u), avail = parts.length > 0;
  const busy = job.state in UPD_STAGE;
  // between the confirming tap and the updater's first report: don't show the 更新 button again
  // (it looks like the tap missed). Ends when the updater reports (busy, or a result newer than the
  // tap) or after 30 s of silence.
  if (updStarting && (busy || (job.time || 0) * 1000 > updStarting - 2000 || Date.now() - updStarting > 30000)) updStarting = 0;
  const starting = !!updStarting;
  const recent = !!job.time && Date.now() / 1000 - job.time < 86400;
  const failed = !busy && recent && (job.state === 'failed' || job.state === 'rolled_back');
  const cur = !ui.version ? '' : sys.current ? `客户端 ${ui.version} · 系统层 ${sys.current}` : `当前版本 ${ui.version}`;
  // a system layer this image can't take (it needs packages only a newer image has)
  const blocked = sys.available && (sys.available.missing || []).length
    ? `系统层 ${sys.available.version} 要重刷新镜像才能装` : '';
  let title = '软件更新', text, bad = false, label = '', notes = '';
  if (!u.enabled) text = (cur ? cur + '。' : '') + '这台设备还没装更新服务';
  else if (starting) {
    title = '正在开始更新…';
    text = '正在连接更新服务器，请稍等';
  } else if (busy) {
    const what = job.component === 'system' ? '系统层' : '客户端';
    title = `正在更新${what} ${job.version}`;
    const pct = job.state === 'downloading' && job.progress != null ? ` ${Math.round(job.progress * 100)}%` : '';
    text = `${UPD_STAGE[job.state]}${pct}。` + (job.component === 'system' ? '屏幕可能会闪一下，' : '')
      + '语音助手会暂停一会儿，请不要断电';
  } else if (avail) {
    title = '有新版本 ' + parts.map(p => `${p.name} ${p.version}`).join(' · ');
    text = failed ? job.message + '。可以再试一次'
      : `${cur}，下载约 ${mb(parts.reduce((n, p) => n + (p.size || 0), 0))}` + (blocked ? `。${blocked}` : '');
    bad = failed;
    if (Date.now() - updArmed < 5000) {
      // waiting for the confirming tap: the hint stays on the card for those 5 s
      bad = false;
      text = `更新时语音助手会停一会儿（约 ${parts.length > 1 ? 2 : 1} 分钟）`
        + (parts.some(p => p.key === 'system') ? '，屏幕可能会闪一下' : '') + '。再点一下「确认更新」开始';
    }
    notes = parts.map(p => (parts.length > 1 ? `<li class="h">${p.name} ${esc(p.version)}</li>` : '')
                          + (p.notes || []).map(n => `<li>${esc(n)}</li>`).join('')).join('');
    label = Date.now() - updArmed < 5000 ? '确认更新' : '更新';
  } else {
    text = recent && job.state === 'done' ? `${updDoneText(u, job)}，已是最新`
      : failed ? job.message
      : u.check_error ? `${cur}。${u.check_error}`
      : blocked ? `${cur}。${blocked}`
      : `${cur}，已是最新` + (u.checked ? `（${ago(u.checked)}检查过）` : '');
    bad = failed || (!!u.check_error && !(recent && job.state === 'done'));
    label = '检查更新';
  }
  $('gearDot').classList.toggle('on', avail && !busy && !starting);
  setNavDot('system', avail && !busy && !starting);
  $('updTitle').textContent = title;
  $('updSub').textContent = text;
  $('updSub').classList.toggle('bad', !!bad);   // toggle(x, undefined) would flip it
  $('updNotes').innerHTML = notes;
  const btn = $('updBtn');
  btn.hidden = !label;
  btn.textContent = label;
  btn.disabled = avail && ui.status.state !== 'idle';   // not in the middle of a conversation
  $('upd').classList.toggle('new', avail && !busy && !starting);
  $('updBar').hidden = !busy && !starting;
  $('updBar').classList.toggle('busy', starting || (busy && job.state !== 'downloading'));
  $('updFill').style.transform = job.state === 'downloading' ? `scaleX(${job.progress || 0})` : '';
}
function updateFinished(job) {
  // once per install, also when the page reloaded because the client restarted with the new version
  if (!job || !(job.state === 'done' || job.state === 'rolled_back' || job.state === 'failed')) return;
  if (Date.now() / 1000 - job.time > 300) return;
  try { if (localStorage.getItem('updShown') === String(job.time)) return; localStorage.setItem('updShown', String(job.time)); } catch (e) { /* no storage */ }
  toast(job.state === 'done' ? updDoneText(ui.update, job) : job.message, job.state === 'done' ? '' : 'error');
}
$('updBtn').addEventListener('click', async () => {
  const parts = updParts(ui.update || {});
  if (!parts.length) {
    if (DEMO) return toast('正在检查更新…');
    const r = await (await post('/api/update/check'))?.json?.();
    return toast(r && r.ok ? '正在检查更新…' : '这台设备还没装更新服务', r && r.ok ? '' : 'error');
  }
  const sys = parts.find(p => p.key === 'system'), cli = parts.find(p => p.key === 'client');
  if (Date.now() - updArmed > 5000) {
    updArmed = Date.now();
    renderUpdate();
    return setTimeout(renderUpdate, 5100);
  }
  updArmed = 0;
  updStarting = Date.now();
  renderUpdate();
  setTimeout(renderUpdate, 30100);
  if (DEMO) return;   // ?demo: shows the waiting state (and the button again after 30 s)
  const r = await (await post('/api/update/install', { version: cli ? cli.version : '', system: sys ? sys.version : '' }))?.json?.();
  if (!r || !r.ok) {
    updStarting = 0;
    renderUpdate();
    toast((r && r.error) || '没能开始更新', 'error');
  }
});
if (DEMO !== null) {
  // ?demo&upd=new|sys|both|busy|failed: preview the update card (opens the settings sheet)
  const kind = new URLSearchParams(location.search).get('upd');
  const avail = { version: '0.2.0', size: 9.4 * 1048576, notes: ['聊天页的光球加了表情', '修好了睡眠时段跨午夜时不生效'] };
  const savail = { version: '0.3.0', size: 0.2 * 1048576, notes: ['设置页能切换 WiFi', '可以当蓝牙音箱'], missing: [] };
  const now = Date.now() / 1000;
  ui.version = '0.1.0';
  ui.update = { enabled: true, checked: now - 3600, available: kind && kind !== 'sys' ? avail : null,
                system: { current: '0.2.0', available: kind === 'sys' || kind === 'both' ? savail : null },
                job: kind === 'busy' ? { state: 'downloading', version: '0.3.0', progress: .42, time: now, component: 'system' }
                   : kind === 'failed' ? { state: 'rolled_back', version: '0.3.0', time: now, component: 'system',
                                           message: '系统层 0.3.0 没装成功（屏幕界面没有启动起来），已退回 0.2.0' } : null };
  if (kind) document.addEventListener('DOMContentLoaded', () => { setPane('system'); $('settings').classList.add('on'); });
}

/* ---- settings: chat history (kept on the hub; clearing also clears the hub's copy) ---- */
let clearArmed = 0, memArmed = 0;   // first tap arms a button, a second one within 5 s clears
function renderClear() {
  $('clearBtn').textContent = Date.now() - clearArmed < 5000 ? '确认清除' : '清除';
  $('clearBtn').classList.toggle('armed', Date.now() - clearArmed < 5000);
  $('clearMemBtn').textContent = Date.now() - memArmed < 5000 ? '确认只清除记忆' : '只清除记忆、保留记录';
  $('clearMemBtn').classList.toggle('armed', Date.now() - memArmed < 5000);
}
function agentNote(r) {
  // Claude Code and Grok Bot keep their own context: clearing here doesn't touch it
  return (r.agents || []).length ? `${r.agents.join('和')}自己那边的对话没有动` : '';
}
$('clearBtn').addEventListener('click', async () => {
  if (Date.now() - clearArmed > 5000) {
    clearArmed = Date.now();
    renderClear();
    setTimeout(renderClear, 5100);
    return toast('清除后所有模型的聊天记录都会删掉，再点一下「确认清除」');
  }
  clearArmed = 0;
  renderClear();
  if (DEMO !== null) { handlers.thread({ entry: ui.thread.entry, messages: [] }); return toast('聊天记录已清除'); }
  const r = await (await post('/api/history/clear', {}))?.json?.();
  if (!r || !r.ok) return toast((r && r.error) || '没能清除', 'error');
  const note = agentNote(r);
  toast('聊天记录已清除' + (note ? '。' + note : ''));
});
$('clearMemBtn').addEventListener('click', async () => {
  if (Date.now() - memArmed > 5000) {
    memArmed = Date.now();
    renderClear();
    setTimeout(renderClear, 5100);
    return toast('模型会忘掉以前聊过的，聊天记录留着；再点一下「确认只清除记忆」');
  }
  memArmed = 0;
  renderClear();
  if (DEMO !== null) return toast('记忆已清除，聊天记录还在');
  const r = await (await post('/api/history/clear', { memory_only: true }))?.json?.();
  toast(r && r.ok ? '记忆已清除，聊天记录还在' : (r && r.error) || '没能清除', r && r.ok ? '' : 'error');
});
renderClear();

// The device's address, read each time the sheet opens (it can change with the WiFi)
async function renderIp() {
  let ip = DEMO !== null ? '192.168.1.23' : null, admin = null;
  if (DEMO === null) {
    try { ({ ip, admin } = await (await fetch('/api/network')).json()); } catch (e) { ip = null; }
  }
  $('ipNum').textContent = ip || '未联网';
  // 网关后台在网关那台电脑上（地址由网关告诉设备），不是这台设备的 IP
  $('ipSub').textContent = !ip ? '连上 WiFi 后这里显示设备的地址'
    : admin ? `网关后台：在同一网络的电脑上打开 ${admin}` : '网关后台的地址在网关连上后显示';
}
$('btnSettings').addEventListener('click', () => $('settings').classList.add('on'));
/* ---- settings: WiFi (the kiosk shell scans and joins: thinksmart-kiosk.py, the same code as its welcome page) ---- */
// The shell answers the client's page only on the device's own screen (127.0.0.1); window.thinksmartShell
// says it can. An older shell can't: the card then only says so.
const shell = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.thinksmart;
const shellWifi = !!(shell && window.thinksmartShell && window.thinksmartShell.wifi);
const shellCalls = {};
let shellSeq = 0;
// The shell answers every command (a connect takes at most ~60 s: three short nmcli calls, a
// watched activation of at most 50 s, the cleanup); an older shell (the 20261101 image) doesn't when
// nmcli hangs. Waiting for ever would keep the Wi-Fi panel busy: after this, it counts as failed.
const SHELL_TIMEOUT = 90000;
function shellCall(cmd, args) {
  return new Promise(resolve => {
    const id = ++shellSeq;
    shellCalls[id] = resolve;
    setTimeout(() => window.thinksmartReply({ id, ok: false, reason: 'noreply' }), SHELL_TIMEOUT);
    const msg = Object.assign({ id, cmd }, args || {});
    if (shellWifi) shell.postMessage(JSON.stringify(msg));
    else wifiMock(msg);
  });
}
window.thinksmartReply = function (r) {
  const done = shellCalls[r.id];
  delete shellCalls[r.id];
  if (done) done(r);
};
// outside the kiosk (a desktop browser, ?demo): pretend to be a device; password "wrongpass" fails
function wifiMock(m) {
  const reply = (r, ms) => setTimeout(() => window.thinksmartReply(Object.assign({ id: m.id }, r)), ms);
  if (DEMO === null) return reply({ ok: false, reason: 'noshell' }, 0);
  if (m.cmd === 'wifi_status') reply({ ok: true, ssid: 'Home_5G', signal: 82 }, 100);
  else if (m.cmd === 'scan') reply({ ok: true, networks: [
    { ssid: 'Home_5G', signal: 82, secure: true, active: true, saved: true },
    { ssid: 'Home', signal: 70, secure: true, saved: true },
    { ssid: '客厅的 WiFi', signal: 54, secure: true },
    { ssid: 'Guest', signal: 40, secure: false },
    { ssid: 'TP-LINK_8A2C', signal: 22, secure: true },
  ] }, 700);
  else if (m.cmd === 'connect') {
    ['scan', 'join', 'auth', 'ip'].forEach((s, i) => setTimeout(() => window.thinksmartProgress({ id: m.id, stage: s }), 300 + i * 400));
    reply(m.password === 'wrongpass' ? { ok: false, reason: 'password' } : { ok: true }, 2000);
  } else reply({ ok: true }, 200);
}

const WIFI_REASONS = {
  password: '密码不对，请再试一次',
  notfound: '找不到这个网络，可能离得太远或名称有误',
  timeout: '连接超时，请靠近路由器后再试',
  noreply: '设备没有回应，请过一会儿再看看网络状态',
};
const WIFI_STAGES = { scan: '正在搜索网络…', join: '正在连接路由器…', auth: '正在验证密码…', ip: '密码正确，正在获取网络地址…' };
const wifi = { nets: [], target: null, ssid: '', pw: '', showPw: false, busy: false, connectId: null };
const signalText = s => s > 75 ? '信号很好' : s > 50 ? '信号良好' : s > 25 ? '信号一般' : '信号较弱';

async function renderWifiCard() {
  if (!shellWifi && DEMO === null) {
    $('wifiSub').textContent = '这台设备的系统层版本较旧，不能在这里切换 WiFi。在上面的「软件更新」里更新系统层后就可以。';
    $('wifiBtn').hidden = true;
    return;
  }
  const r = await shellCall('wifi_status');
  $('wifiSub').textContent = !r.ok ? '读不到 WiFi 状态' : r.ssid ? `已连接 ${r.ssid} · ${signalText(r.signal)}` : '没有连接 WiFi';
}
function openWifi() {
  $('wifi').classList.add('on');
  wifiList();
  wifiScan();
}
function closeWifi() {
  if (wifi.busy) return;   // a connection attempt is on: it rolls back by itself if it fails
  if (document.activeElement) document.activeElement.blur();
  $('wifi').classList.remove('on');
  renderWifiCard();
  renderIp();
}
function wifiPane(id) {
  for (const p of document.querySelectorAll('.w-pane')) p.classList.toggle('on', p.id === id);
}
function wifiList() {
  if (document.activeElement) document.activeElement.blur();
  wifiPane('wList');
  renderNets();
}
async function wifiScan() {
  $('wScan').classList.add('spin');
  if (!wifi.nets.length) $('wNets').innerHTML = '<div class="w-empty">正在搜索附近的 WiFi…</div>';
  const r = await shellCall('scan');
  $('wScan').classList.remove('spin');
  wifi.nets = r.ok ? r.networks : [];
  renderNets(r.ok ? '' : '搜索失败，点右上角刷新再试');
}
function bars(signal) {
  const lit = signal > 75 ? 4 : signal > 50 ? 3 : signal > 25 ? 2 : 1;
  return '<span class="bars">' + [1, 2, 3, 4].map(i => `<i class="${i <= lit ? 'lit' : ''}"></i>`).join('') + '</span>';
}
const LOCK = '<svg class="w-lock" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#b6c0e2" stroke-width="2"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>';
function renderNets(error) {
  const box = $('wNets');
  if (error || !wifi.nets.length) {
    box.innerHTML = `<div class="w-empty">${esc(error || '附近没有搜到 WiFi')}</div>`;
    return;
  }
  box.innerHTML = wifi.nets.map((n, i) =>
    `<button class="w-net${n.active ? ' cur' : ''}" data-i="${i}">${bars(n.signal)}<span class="name">${esc(n.ssid)}</span>` +
    (n.active ? '<span class="meta">已连接</span>' : n.saved ? '<span class="meta saved">已保存</span>' : '') +
    (n.secure ? LOCK : '') + '</button>').join('');
}
$('wNets').addEventListener('click', e => {
  const b = e.target.closest('.w-net');
  if (b) wifiJoin(wifi.nets[Number(b.dataset.i)], false);
});

// mode: 'type' (enter a password), 'saved' (a saved network: connect or forget), 'info' (the one
// connected: forget). Saved networks wait for a tap on 连接 so 忘记 stays reachable.
function wifiJoin(net, hidden) {
  wifi.target = { ssid: net ? net.ssid : '', secure: net ? net.secure : true, hidden, saved: !!(net && net.saved),
                  mode: net && net.active ? 'info' : net && net.saved ? 'saved' : 'type' };
  wifi.ssid = wifi.target.ssid;
  wifi.pw = '';
  wifi.showPw = false;
  const t = wifi.target, q = net ? signalText(net.signal) : '';
  $('wJoinTitle').textContent = hidden ? '添加隐藏网络' : t.ssid;
  $('wJoinHint').textContent = hidden ? '输入网络名称和密码（没有密码就留空），然后点键盘上的「连接」'
    : t.mode === 'info' ? '已连接 · ' + q
    : t.mode === 'saved' ? '已保存的网络 · ' + q + '，点「连接」用保存的密码连接'
    : t.secure ? '加密网络 · ' + q + '，输入密码后点键盘上的「连接」' : '开放网络 · ' + q;
  wifiMsg('');
  wifiPane('wJoin');
  renderJoin();
  if (t.mode === 'type' && !t.secure && !hidden) wifiConnect();   // open network: nothing to type
  else wifiFocus();
}
const typing = () => wifi.target.mode === 'type';
// the system keyboard (injected by the kiosk shell) comes up with the focused field
function wifiFocus() {
  if (!typing() || wifi.busy) return;
  const t = wifi.target;
  const el = t.hidden && !wifi.ssid ? $('wSsid') : t.secure ? $('wPw') : $('wSsid');
  setTimeout(() => el.focus(), 50);
}
function canConnect() {
  const t = wifi.target;
  // a hidden network may be open: an empty password is allowed there, 1-7 characters never are
  const pwOk = t.hidden ? (wifi.pw.length === 0 || wifi.pw.length >= 8) : (!t.secure || wifi.pw.length >= 8);
  return !wifi.busy && (!t.hidden || wifi.ssid.length > 0) && pwOk;
}
function renderJoin() {
  const t = wifi.target;
  if ($('wSsid').value !== wifi.ssid) $('wSsid').value = wifi.ssid;
  if ($('wPw').value !== wifi.pw) $('wPw').value = wifi.pw;
  $('wPw').type = wifi.showPw ? 'text' : 'password';
  $('wPw').placeholder = t.hidden ? '没有密码就留空' : '至少 8 位';
  $('wSsid').disabled = $('wPw').disabled = wifi.busy;
  $('wEye').textContent = wifi.showPw ? '隐藏' : '显示';
  $('wFieldSsid').style.display = typing() && t.hidden ? '' : 'none';
  $('wFieldPw').style.display = typing() && t.secure ? '' : 'none';
  $('wForget').hidden = !(t.saved || t.mode === 'info');
  $('wJoinBtn').hidden = t.mode !== 'saved';
  $('wJoinBtn').disabled = $('wForget').disabled = wifi.busy;
}
function wifiMsg(text, kind) {
  $('wMsg').className = 'w-msg' + (kind ? ' ' + kind : '');
  $('wMsg').innerHTML = (kind === 'wait' ? '<span class="w-spin"></span>' : '') + esc(text);
}
async function wifiConnect() {
  const t = wifi.target;
  if (t.mode !== 'saved' && !canConnect()) return;
  wifi.busy = true;
  renderJoin();
  const usingSaved = t.mode === 'saved';
  wifiMsg(usingSaved ? `正在用已保存的密码连接 ${wifi.ssid}…` : `正在连接 ${wifi.ssid}…`, 'wait');
  wifi.connectId = shellSeq + 1;   // the id shellCall() is about to use: progress reports carry it
  const r = await shellCall('connect', { ssid: wifi.ssid, password: usingSaved || !t.secure ? '' : wifi.pw, hidden: !!t.hidden });
  wifi.connectId = null;
  wifi.busy = false;
  if (r.ok) {
    t.mode = 'info';
    t.saved = true;
    wifiMsg(`已连接 ${wifi.ssid}`, 'ok');
    renderJoin();
    setTimeout(() => { if (!wifi.busy && $('wJoin').classList.contains('on')) { wifiList(); wifiScan(); } }, 1500);
    return;
  }
  // whatever went wrong (the shell already went back to the previous network), let the user type a password next
  if (t.secure) t.mode = 'type';
  if (r.reason === 'password') wifi.pw = '';
  wifiMsg(usingSaved && r.reason === 'password' ? '保存的密码已失效，请重新输入'
    : WIFI_REASONS[r.reason] || ('连接失败' + (r.detail ? '：' + r.detail : '')) + '，已连回原来的网络', 'bad');
  renderJoin();
  wifiFocus();
}
window.thinksmartProgress = function (p) {
  if (wifi.busy && p.id === wifi.connectId && WIFI_STAGES[p.stage]) wifiMsg(WIFI_STAGES[p.stage], 'wait');
};
async function wifiForget() {
  if (wifi.busy) return;
  const ssid = wifi.target.ssid;
  wifi.busy = true;
  wifiMsg(`正在忘记 ${ssid}…`, 'wait');
  renderJoin();
  const r = await shellCall('forget', { ssid });
  wifi.busy = false;
  if (!r.ok) {
    wifiMsg(`没能忘记 ${ssid}，请再试一次`, 'bad');
    return renderJoin();
  }
  wifi.target.saved = false;
  wifiMsg(`已忘记 ${ssid}，下次连接需要重新输入密码`, 'ok');
  renderJoin();
  wifi.nets = wifi.nets.map(n => n.ssid === ssid ? Object.assign({}, n, { saved: false }) : n);
  setTimeout(() => { if (!wifi.busy) { wifiList(); wifiScan(); } }, 1400);
}
$('wifiBtn').addEventListener('click', openWifi);
$('wClose').addEventListener('click', closeWifi);
$('wScan').addEventListener('click', wifiScan);
$('wHidden').addEventListener('click', () => wifiJoin(null, true));
$('wBack').addEventListener('click', () => { if (!wifi.busy) wifiList(); });
$('wForget').addEventListener('click', wifiForget);
$('wJoinBtn').addEventListener('click', wifiConnect);
// On pointerdown, not click: cancelling a touch's pointerdown (to keep the field focused and the system
// keyboard up) makes WebKitGTK send no click at all, so a click handler never ran on the device's screen
// (a mouse in a desktop browser still clicks). The on-screen keyboard's keys work the same way.
$('wEye').addEventListener('pointerdown', e => { e.preventDefault(); wifi.showPw = !wifi.showPw; renderJoin(); });
$('wSsid').addEventListener('input', () => { wifi.ssid = $('wSsid').value; });
$('wPw').addEventListener('input', () => { wifi.pw = $('wPw').value; });
$('wSsid').addEventListener('keydown', e => {
  if (e.key !== 'Enter') return;
  e.preventDefault();   // keep the keyboard up: on to the password
  if (wifi.target.secure) $('wPw').focus();
});
$('wPw').addEventListener('keydown', e => {
  if (e.key !== 'Enter') return;
  if (!canConnect()) { e.preventDefault(); return; }   // keep typing
  wifiConnect();
});

/* ---- settings: Bluetooth speaker (bt.py; pairing only in the 3-minute "add a phone" window) ---- */
function btPlaying(d) {
  const song = [d.title, d.artist].filter(Boolean).join(' · ');
  return song || '正在播放';
}
function renderBluetooth() {
  const b = ui.bluetooth;
  const on = !!(b && b.available && b.enabled);
  const live = b && b.enabled && (b.devices || []).find(d => d.streaming);
  document.body.classList.toggle('bt-playing', !!live);
  $('btChipText').textContent = live ? `${live.name} · ${btPlaying(live)}` : '';
  if (!b) return;
  $('btSwitch').setAttribute('aria-checked', String(on));
  $('btSwitch').disabled = !b.available;
  $('btCard').classList.toggle('off', !on);
  $('btName').textContent = on && b.name ? `手机上显示为「${b.name}」` : '';
  let note;
  if (!b.available) note = '找不到蓝牙，或者蓝牙服务没有运行。';
  else if (!b.enabled) note = '打开后，手机可以把这台设备当蓝牙音箱放歌。';
  else if (b.window) note = `正在等手机连接（还剩 ${b.window} 秒）：在手机的蓝牙设置里点「${b.name}」，配对不用输密码。`;
  else note = '连过的手机在蓝牙设置里点一下就能再连上。放歌时说话或闹钟响，歌声会自动变小或暂停。';
  if (on && b.direct) note += ' 注意：系统层版本较旧，手机的声音没经过客户端，放歌时很难唤醒。';
  $('btNote').textContent = note;
  const phones = b.devices || [];
  $('btList').innerHTML = phones.length ? phones.map(d =>
    `<div class="al phone${d.streaming ? ' live' : ''}"><i>手机</i><div class="al-text"><b>${esc(d.name)}</b>` +
    `<span${d.streaming ? ' class="live"' : ''}>${d.streaming ? esc(btPlaying(d)) : d.connected ? '已连接' : '已配对，没连着'}</span></div>` +
    (btIsArmed(d.address) ? `<button class="al-del armed" data-addr="${esc(d.address)}">确认忘记</button></div>`
                          : `<button class="al-del" data-addr="${esc(d.address)}">忘记</button></div>`)).join('')
    : '<div class="alarm-empty">还没有连过的手机</div>';
  $('btAdd').classList.toggle('on', !!b.window);
  $('btAdd').textContent = b.window ? `停止等待（${b.window} 秒）` : '＋ 添加手机';
}
// 「忘记」 needs a second tap within 4 s. Kept by address, not on the button: while 添加手机 waits
// the list is redrawn every second (the countdown), which would drop a state kept on the DOM.
let btArmed = null;   // {addr, until}
const btIsArmed = addr => !!btArmed && btArmed.addr === addr && Date.now() < btArmed.until;
async function btPost(body) {
  if (DEMO !== null) {
    const b = ui.bluetooth;
    if ('enabled' in body) b.enabled = body.enabled;
    if ('window' in body) b.window = body.window ? 180 : 0;
    if (body.remove) b.devices = b.devices.filter(d => d.address !== body.remove);
    renderBluetooth();
    return { ok: true };
  }
  return postJson('/api/bluetooth', body);   // {ok: false} after it has shown the error
}
$('btSwitch').addEventListener('click', () => btPost({ enabled: !(ui.bluetooth && ui.bluetooth.enabled) }));
$('btAdd').addEventListener('click', () => btPost({ window: !(ui.bluetooth && ui.bluetooth.window) }));
$('btList').addEventListener('click', e => {
  const b = e.target.closest('.al-del');
  if (!b) return;
  if (!btIsArmed(b.dataset.addr)) {
    btArmed = { addr: b.dataset.addr, until: Date.now() + 4000 };
    renderBluetooth();
    setTimeout(renderBluetooth, 4100);
    return;
  }
  btArmed = null;
  btPost({ remove: b.dataset.addr }).then(r => { if (r && r.ok !== false) toast('已忘记，这台手机要重新配对才能连'); });
});


// 关机: halts the system (it stays dark with the power cable in), so unplugging can't damage it
let powerArmed = 0;
function renderPower() {
  $('powerBtn').textContent = Date.now() - powerArmed < 5000 ? '确认关机' : '关机';
  $('powerBtn').classList.toggle('armed', Date.now() - powerArmed < 5000);
}
$('powerBtn').addEventListener('click', async () => {
  if (Date.now() - powerArmed > 5000) {
    powerArmed = Date.now();
    renderPower();
    setTimeout(renderPower, 5100);
    return toast('关机后要拔掉电源，等 30 秒再插上才会开机，再点一下「确认关机」');
  }
  powerArmed = 0;
  renderPower();
  if (DEMO !== null) return toast('演示模式不会真的关机');
  const r = await (await post('/api/power-off', {}))?.json?.();
  if (!r || !r.ok) toast((r && r.error) || '没能关机', 'error');
});
$('settingsClose').addEventListener('click', () => {
  $('settings').classList.remove('on');
  if (!DEMO) postJson('/api/alarm-tone', { stop: true });   // a tone being tried stops with the settings
});
$('reportPill').addEventListener('click', () => { post('/api/reports/play'); toast('马上念给你听'); });

/* ---- right side: welcome screen or conversation ---- */
// The welcome screen (clock) when idle with nothing going on: no messages yet, or the conversation
// is over (the hub closed the connection). The hub keeps the history, so the thread is rarely empty;
// it comes back with the chat page on the next wake. While the connection lasts (~2 minutes) the
// chat page stays. A new conversation shows the chat (and its "listening" bubble) from the wake on.
function welcomeShown(messages, state, connected) {
  return ['idle', 'connecting'].includes(state) && (!messages || !connected);
}
function renderSide() {
  document.body.classList.toggle('fresh', welcomeShown(ui.thread.messages.length, shownState(), !!ui.status.connected));
}

function entryModel(entry) {
  return ui.models.options.find(o => o.entry === entry) || ui.models.current;
}

function renderHead() {
  const m = entryModel(ui.thread.entry);
  $('headLogo').src = logoSrc(m);
  $('headTitle').textContent = m ? `与 ${m.label} 的对话` : '对话';
  const n = ui.thread.messages.length;
  $('headMeta').textContent = n ? `${n} 条消息 · ${ui.status.connected ? '对话中' : '记录已保存'}` : '新对话';
}

function fmtTime(t) {
  const d = new Date(t * 1000);
  return pad(d.getHours()) + ':' + pad(d.getMinutes());
}

// A reply grows sentence by sentence; the text just shows as it is (no per-sentence highlight)
// a weather broadcast's request (broadcast.py): shown as a small label, not as something the user said
// (the hub's echo drops the leading 【; the conversation loaded back from the hub keeps it)
const BROADCAST_TAG = /^【?([^【】]{1,20})】/;
const broadcastTag = m => {
  const tag = m.role === 'user' && (BROADCAST_TAG.exec(m.text || '') || [])[1];
  return tag && (tag.includes('播报') || tag.startsWith('拍照问') || tag.startsWith('定时任务')) ? tag : null;
};
function fillMsg(el, m) {
  const tag = broadcastTag(m);
  if (tag) { el.innerHTML = `${tag.startsWith('早安') ? '☀' : tag.startsWith('拍照') ? '📷' : tag.startsWith('定时') ? '⏰' : '⛅'} ${esc(tag)}`; return; }
  if (m.role === 'card') {   // self.screen.show_card: a recipe, a list, a table (markdown rendered by home.js)
    const steps = ((m.card || {}).markdown || '').split('\n').filter(l => /^\s*(\d+[.、)）]|第[一二三四五六七八九十\d]+步)/.test(l)).length;
    el.querySelector('.body').innerHTML = `<h3 class="rich-title">${esc(m.text)}</h3>`
      + (window.cardHtml ? window.cardHtml(m.card || {}) : esc((m.card || {}).markdown || ''))
      + (steps >= 2 ? `<button class="card-cook" data-cook="${esc(m.id)}">开始做菜 · 一步一步来</button>` : '')
      + `<span class="ts">${fmtTime(m.time)}</span>`;
    return;
  }
  const html = esc(m.text) + (m.interrupted ? '<span class="cut">已打断</span>' : '') + `<span class="ts">${fmtTime(m.time)}</span>`;
  if (m.role === 'bot') el.querySelector('.body').innerHTML = html;
  else el.innerHTML = html;
}

function msgEl(m) {
  const el = document.createElement('div');
  el.className = 'msg ' + (m.role === 'card' ? 'bot rich' : broadcastTag(m) ? 'tag' : m.role);
  el.dataset.id = m.id;
  if (m.role === 'bot' || m.role === 'card') {
    el.innerHTML = `<img class="tile" src="${esc(logoSrc(entryModel(m.entry)))}" alt=""><div class="body"></div>`;
  }
  fillMsg(el, m);
  return el;
}

function scrollDown() {
  const box = $('messages');
  box.scrollTop = box.scrollHeight;
}

function renderThread() {
  const box = $('messages');
  box.textContent = '';
  for (const m of ui.thread.messages) {
    const el = msgEl(m);
    el.style.animation = 'none';
    box.appendChild(el);
  }
  markLive();
  renderHead();
  renderSide();
  renderPending();
  scrollDown();
}

function upsertMessage(m) {
  if (m.entry !== ui.thread.entry) return;
  const i = ui.thread.messages.findIndex(x => x.id === m.id);
  const box = $('messages');
  if (i >= 0) {
    ui.thread.messages[i] = m;
    const el = box.querySelector(`[data-id="${m.id}"]`);
    if (el) fillMsg(el, m);
  } else {
    ui.thread.messages.push(m);
    box.insertBefore(msgEl(m), $('pending'));
  }
  markLive();
  renderHead();
  renderSide();
  scrollDown();
}

function markLive() {
  // the reply being spoken right now: its logo gets a ring
  const box = $('messages');
  box.querySelectorAll('.live').forEach(el => el.classList.remove('live'));
  const last = ui.thread.messages[ui.thread.messages.length - 1];
  if (ui.status.state === 'speaking' && last && last.role === 'bot') {
    const el = box.querySelector(`[data-id="${last.id}"]`);
    if (el) el.classList.add('live');
  }
}

// Placeholder at the end of the conversation while the user talks or the model thinks
function renderPending() {
  const shown = shownState();
  // recognising: the user stopped and the hub is turning it into text (it can take a few seconds)
  const kind = ui.status.recognising && !ui.ptt ? 'user recog' : shown === 'listening' ? (ui.ptt ? 'user ptt' : 'user') :
    shown === 'thinking' ? 'bot' : '';
  let el = $('pending');
  if (el && el.dataset.kind === kind) return;
  if (el) el.remove();
  if (!kind) return;
  el = document.createElement('div');
  el.id = 'pending';
  el.dataset.kind = kind;
  el.className = 'msg pending ' + kind;
  if (kind.startsWith('user')) {
    el.innerHTML = `<span class="wave">${'<b></b>'.repeat(5)}</span>${kind === 'user recog' ? '正在识别…' : ui.ptt ? '说完松开' : '正在听…'}`;
  } else {
    el.innerHTML = `<img class="tile" src="${esc(logoSrc(entryModel(ui.thread.entry)))}" alt="">` +
      `<div class="body"><span class="dots"><i></i><i></i><i></i></span><span class="label">正在思考</span></div>`;
  }
  $('messages').appendChild(el);
  scrollDown();
}

/* ---- overlays ---- */
let toastTimer = null;
function toast(text, kind) {
  const t = $('toast');
  t.textContent = text;
  t.className = 'toast on' + (kind === 'error' ? ' error' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.className = 'toast' + (kind === 'error' ? ' error' : ''); }, kind === 'error' ? 4500 : 2500);
}

let hudTimer = null;
function showVolume(v) {
  $('hudFill').style.transform = `scaleX(${Math.max(0, Math.min(100, v)) / 100})`;
  $('hudNum').textContent = v;
  $('hud').classList.add('on');
  clearTimeout(hudTimer);
  hudTimer = setTimeout(() => $('hud').classList.remove('on'), 1600);
}

/* ---- photo slideshow (photos.py: programs on the device post the images; upstream PR #3) ---- */
const slides = { show: null, i: 0, front: 0, timer: null, barTimer: null, down: null };
const slideUrl = n => `/photos/${slides.show.id}/${n}`;

function renderSlides(p) {
  if (p && slides.show && p.id === slides.show.id) return;   // the same show (a snapshot after reconnecting)
  clearTimeout(slides.timer);
  slides.show = p || null;
  document.body.classList.toggle('showing-slides', !!p);
  for (const id of ['slideA', 'slideB']) { $(id).classList.remove('on'); $(id).removeAttribute('src'); }
  if (!p) { $('slides').classList.remove('bar'); return; }
  $('slideTitle').textContent = p.title || '照片';
  showSlide(0);
  showSlideBar();
}

function showSlide(n) {
  const s = slides.show;
  if (!s) return;
  const i = slides.i = ((n % s.count) + s.count) % s.count;
  const next = $(slides.front ? 'slideA' : 'slideB'), cur = $(slides.front ? 'slideB' : 'slideA');
  const advance = () => {
    clearTimeout(slides.timer);
    if (s.count > 1) slides.timer = setTimeout(() => showSlide(slides.i + 1), s.interval * 1000);
  };
  next.onload = () => {
    if (slides.show !== s || slides.i !== i) return;   // moved on while it loaded
    next.classList.add('on'); cur.classList.remove('on');
    slides.front = 1 - slides.front;
    if (s.count > 1) new Image().src = slideUrl((i + 1) % s.count);   // ready for the next turn
    advance();
  };
  next.onerror = () => { if (slides.show === s && slides.i === i) advance(); };   // skip it, keep going
  next.src = slideUrl(i);
  $('slideNum').textContent = s.count > 1 ? `${i + 1} / ${s.count}` : '';
}

function showSlideBar() {
  $('slides').classList.add('bar');
  clearTimeout(slides.barTimer);
  slides.barTimer = setTimeout(() => $('slides').classList.remove('bar'), 4000);
}

// one finger: swipe left/right to turn, tap to show or hide the bar (the close button is on it)
$('slides').addEventListener('pointerdown', e => { slides.down = { x: e.clientX, y: e.clientY }; });
$('slides').addEventListener('pointercancel', () => { slides.down = null; });
$('slides').addEventListener('pointerup', e => {
  const d = slides.down;
  slides.down = null;
  if (!d || !slides.show || e.target.closest('.slide-close')) return;
  const dx = e.clientX - d.x, dy = e.clientY - d.y;
  if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy)) {
    if (slides.show.count > 1) showSlide(slides.i + (dx < 0 ? 1 : -1));
    showSlideBar();
  } else if ($('slides').classList.contains('bar')) {
    clearTimeout(slides.barTimer);
    $('slides').classList.remove('bar');
  } else {
    showSlideBar();
  }
});
$('slideClose').addEventListener('click', () => post('/api/photos/close'));

/* ---- 性能页（perf.py，设计画布第 30 块）：打开时每 2 秒取一次，关上就不取 ---- */
let perfTimer = null;
const pfMb = b => b >= 1e9 ? (b / 1e9).toFixed(1) + ' GB' : Math.round(b / 1e6) + ' MB';
const pfRate = b => b == null ? '—' : b >= 1e6 ? (b / 1e6).toFixed(1) + ' MB/s' : Math.round(b / 1e3) + ' KB/s';
const pfTmp = (c, lvl) => c == null ? '' : `<span class="pf-dot ${lvl || ''}"></span><b>${Math.round(c)}℃</b>`;
const pfLvl = c => c == null ? '' : c < 55 ? 'ok' : c < 70 ? 'warn' : 'hot';
function openPerf(on) {
  $('perf').classList.toggle('on', on);
  clearInterval(perfTimer); perfTimer = null;
  if (on) { loadPerf(); perfTimer = setInterval(loadPerf, 2000); }
}
async function loadPerf() {
  if (DEMO) return;
  let s;
  try { s = await (await fetch('/api/perf', { cache: 'no-store' })).json(); } catch (e) { $('perfHead').textContent = '读不到：客户端没有响应'; return; }
  const up = s.uptime, h = Math.floor(up / 3600), m = Math.floor(up % 3600 / 60);
  $('perfHead').textContent = `运行 ${h ? h + ' 小时 ' : ''}${m} 分 · 负载 ${s.load ? s.load[0].toFixed(1) : '—'}`;
  $('pfCpu').innerHTML = `${Math.round(s.cpu.usage)}<small>%</small>`;
  $('pfCpuSub').textContent = `${s.cpu.cores.length} 核 · 最高 ${s.cpu.max_mhz ? (s.cpu.max_mhz / 1000).toFixed(1) + ' GHz' : '—'}`;
  const hist = s.cpu.history.length ? s.cpu.history : [0];
  const pts = hist.map((v, i) => `${(i / Math.max(1, hist.length - 1)) * 300},${60 - Math.min(100, v) * 0.58}`).join(' ');
  $('pfSparkLine').setAttribute('points', pts);
  $('pfSparkFill').setAttribute('points', `0,60 ${pts} 300,60`);
  $('pfCores').innerHTML = s.cpu.cores.map(c => `<div class="pf-core"><b>${Math.round(c.usage)}%</b>
    <div class="pf-bar"><i style="transform:scaleX(${Math.min(100, c.usage) / 100})"></i></div>
    <span>${c.mhz ? (c.mhz / 1000).toFixed(1) + 'G' : '—'}${c.temp != null ? ' · ' + Math.round(c.temp) + '℃' : ''}</span></div>`).join('');
  $('pfGpu').innerHTML = s.gpu.mhz ? `${s.gpu.mhz}<small> MHz</small>` : '—';
  $('pfGpuT').innerHTML = pfTmp(s.gpu.temp, s.gpu.level);
  $('pfTemps').innerHTML = [['CPU', s.temps.cpu], ['GPU', s.temps.gpu], ['电源', s.temps.pmic]].filter(([, c]) => c != null)
    .map(([n, c]) => `<div class="pf-tl">${pfTmp(c, pfLvl(c))}<span>${n}</span></div>`).join('');
  const mem = s.mem, pct = mem.total ? mem.used / mem.total : 0;
  $('pfMem').innerHTML = `${Math.round(pct * 100)}<small>%</small>`;
  $('pfMemTotal').textContent = pfMb(mem.total);
  $('pfMemBar').style.transform = `scaleX(${pct})`;
  $('pfMemSub').textContent = `可用 ${pfMb(mem.available)} · 压缩交换 ${mem.swap_total ? Math.round(100 * mem.swap_used / mem.swap_total) : 0}%`;
  const d = s.disk.root;
  $('pfDiskBar').style.transform = `scaleX(${d ? d.used / d.total : 0})`;
  $('pfDisk').textContent = d ? `系统 ${pfMb(d.used)} / ${pfMb(d.total)}` : '';
  $('pfNet').textContent = `Wi‑Fi ↓ ${pfRate(s.net.rx)}  ↑ ${pfRate(s.net.tx)}`;
  $('pfProcs').innerHTML = s.top.map(p => `<span>${esc(p.name)}</span><span class="${p.cpu > 150 ? 'hot' : ''}">${p.cpu}%</span><span>${pfMb(p.mem)}</span>`).join('')
    || '<span>正在读取…</span><span></span><span></span>';
}
$('perfBtn').addEventListener('click', () => openPerf(true));

/* ---- 设置页的侧边栏（设计画布第 32 块）：分组 + 分类，按这份配置生成 ----
   加一类：这里加一行 [key, 名字, 竖屏短名, 一句说明, 图标]，index.html 里加 <section class="set-pane" data-pane="key">。
   没写进配置的 section 自动出现在「其他」组。旧版记住的分类按 SET_RENAMED 换成新的。 */
const SET_ICONS = {
  screen: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  looks: '<path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.6-.8 1.3-1.7-.4-1.2.4-2.3 1.7-2.3H17a4 4 0 0 0 4-4c0-5.5-4-10-9-10z"/><circle cx="7.5" cy="11" r="1"/><circle cx="10.5" cy="7" r="1"/><circle cx="15.5" cy="8" r="1"/>',
  net: '<path d="M2.5 9a14 14 0 0 1 19 0M5.5 12.5a9.5 9.5 0 0 1 13 0M8.6 16a5 5 0 0 1 6.8 0"/><circle cx="12" cy="19.5" r="1" fill="currentColor"/>',
  system: '<rect x="4" y="4" width="16" height="16" rx="3"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v2M15 2v2M9 20v2M15 20v2M2 9h2M2 15h2M20 9h2M20 15h2"/>',
  alarms: '<circle cx="12" cy="13" r="7"/><path d="M12 10v3l2 1.5M5 4 2.5 6.5M19 4l2.5 2.5"/>',
  home: '<path d="M3 11 12 4l9 7"/><path d="M5.5 9.5V20h13V9.5"/><path d="M10 20v-5h4v5"/>',
  life: '<path d="M6 7h12l-1 13H7z"/><path d="M9 7a3 3 0 0 1 6 0"/>',
  family: '<circle cx="9" cy="8" r="3.2"/><circle cx="17" cy="9.5" r="2.4"/><path d="M3 20a6 6 0 0 1 12 0M14.5 15.2A4.5 4.5 0 0 1 21 19"/>',
  kids: '<path d="M4 6.5 12 3l8 3.5-8 3.5z"/><path d="M7 8.5v5c0 1.7 2.2 3 5 3s5-1.3 5-3v-5M20 6.5V12"/>',
  voice: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>',
  agent: '<path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M18.5 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>',
  other: '<circle cx="6" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="18" cy="12" r="1.5"/>',
};
const SET_GROUPS = [
  ['设备', [['screen', '屏幕和声音', '屏幕声音', '亮度、音量、熄屏、方向'], ['looks', '外观', '外观', '主题、形象、首页、待机页'],
            ['net', '网络', '网络', 'WiFi、蓝牙音箱、本机 IP'], ['system', '系统', '系统', '性能、更新、关机']]],
  ['日常', [['alarms', '闹钟和作息', '闹钟作息', '闹钟提醒、睡眠时段、天气播报、定时任务'], ['home', '家居', '家居', '米家、场景口令、主动告警'],
            ['life', '生活', '生活', '清单、媒体、电台和助眠声']]],
  ['家人', [['family', '家人', '家人', '家人声音、留言'], ['kids', '孩子和学习', '孩子学习', '儿童模式、学一学、最近 7 天']]],
  ['智能', [['voice', '语音', '语音', '唤醒词、回答的声音'], ['agent', '智能体', '智能体', '当前模型、可以叫的、聊天记录、大模型费用']]],
];
const SET_RENAMED = { sleep: 'alarms', cost: 'agent' };
function setPanes() {
  const known = new Set(SET_GROUPS.flatMap(g => g[1].map(i => i[0])));
  const extra = [...document.querySelectorAll('.set-pane')].map(p => p.dataset.pane).filter(k => !known.has(k));
  return extra.length ? [...SET_GROUPS, ['其他', extra.map(k => [k, k, k, ''])]] : SET_GROUPS;
}
function renderSetNav() {
  const dots = new Set([...document.querySelectorAll('#setNav .set-dot.on')].map(d => d.parentElement.dataset.pane));
  $('setNav').innerHTML = setPanes().map(([g, items]) => `<div class="set-grp"><span>${esc(g)}</span></div>` + items.map(([k, name, short]) =>
    `<button data-pane="${k}" aria-label="${esc(name)}"><span class="set-ico"><svg viewBox="0 0 24 24" aria-hidden="true">${SET_ICONS[k] || SET_ICONS.other}</svg></span>`
    + `<span class="set-name"><b class="long">${esc(name)}</b><b class="short">${esc(short)}</b></span><i class="set-dot${dots.has(k) ? ' on' : ''}"></i></button>`).join('')).join('');
  for (const [, items] of setPanes()) for (const [k, name, , sub] of items) {
    const pane = document.querySelector(`.set-pane[data-pane="${k}"]`);
    if (pane && !pane.querySelector('.set-head')) pane.insertAdjacentHTML('afterbegin', `<div class="set-head"><h3>${esc(name)}</h3><span>${esc(sub)}</span></div>`);
  }
  $('setNav').querySelectorAll('button[data-pane]').forEach(b => b.addEventListener('click', () => setPane(b.dataset.pane)));
}
function setNavDot(key, on) {
  const b = document.querySelector(`#setNav button[data-pane="${key}"] .set-dot`);
  if (b) b.classList.toggle('on', !!on);
}
let perfMiniTimer = null;
function setPane(name) {
  name = SET_RENAMED[name] || name;
  const panes = [...document.querySelectorAll('.set-pane')];
  if (!panes.some(p => p.dataset.pane === name)) name = 'screen';
  panes.forEach(p => p.classList.toggle('on', p.dataset.pane === name));
  document.querySelectorAll('#setNav button[data-pane]').forEach(b => {
    const on = b.dataset.pane === name;
    b.classList.toggle('on', on); b.setAttribute('aria-current', on ? 'page' : 'false');
    if (on) requestAnimationFrame(() => b.scrollIntoView({ block: 'nearest' }));   // 先画出新的一页，再对齐左边的列表
  });
  $('setPanel').scrollTop = 0;
  try { localStorage.setItem('setPane', name); } catch (e) {}
  refreshPane();
}
// 侧栏、搜索、语音跳转都走这里。打开设置和切换分类在同一帧发生时，避免请求两遍。
let visiblePane = '';
function refreshPane() {
  perfMini();
  const name = $('settings').classList.contains('on') ? document.querySelector('.set-pane.on')?.dataset.pane : '';
  if (visiblePane === name) return;
  visiblePane = name;
  if (name === 'voice') loadVoice().catch(() => {});
  if (name === 'system') tzLoad();
  if (name === 'net') { ncLoad(); renderIp(); renderWifiCard(); }
  if (name === 'family' && window.loadCallInfo) window.loadCallInfo();
}
function perfMini() {
  const pane = document.querySelector('.set-pane.on');
  const on = $('settings').classList.contains('on') && pane && pane.dataset.pane === 'system' && $('setResults').hidden;
  if (on && !perfMiniTimer) { loadPerfMini(); perfMiniTimer = setInterval(loadPerfMini, 2000); }
  if (!on && perfMiniTimer) { clearInterval(perfMiniTimer); perfMiniTimer = null; }
  if (on && !usbTimer) { loadUsb(); usbTimer = setInterval(loadUsb, 3000); }   // U 盘插上要一两秒才挂好
  if (!on && usbTimer) { clearInterval(usbTimer); usbTimer = null; }
}

/* ---- USB 接口（usb.py，设计画布第 46 块） ---- */
let usbTimer = null;
async function loadUsb() {
  if (DEMO) return;
  try { ui.usb = await (await fetch('/api/usb', { cache: 'no-store' })).json(); renderUsb(); } catch (e) { /* 下次再问 */ }
}
function renderUsb() {
  const u = ui.usb;
  $('usbCard').hidden = !u || !u.available;
  if (!u || !u.available) return;
  const host = u.role === 'host';
  $('usbModes').querySelectorAll('[data-usb]').forEach(b => b.classList.toggle('on', b.dataset.usb === u.role));
  $('usbSub').textContent = host ? (u.drives.length ? `${u.drives.length} 个 U 盘` : '等 U 盘插上') : '连电脑';
  const imp = u.importing;
  $('usbDrives').innerHTML = host ? u.drives.map(d => `<div class="al"><div class="al-text"><b>U 盘 · ${esc(d.label || d.dev)}</b>` +
    `<span>${esc((d.fs || '').toUpperCase())}，只读 · ${d.images == null ? '正在数照片…' : d.images ? `找到 ${d.images} 张照片` : '没有 jpg、png 照片'}</span></div>` +
    `<button class="upd-btn" data-usb-import="${esc(d.path)}" ${imp || !d.images ? 'disabled' : ''}>${imp ? `导入中 ${imp.done}/${imp.total}` : '导入相册'}</button></div>`).join('') : '';
  $('usbNote').textContent = !host ? '' : u.drives.length ? '最多导入最新的 60 张，缩到长边 1600 像素；相册满 60 张时删最旧的。U 盘按只读挂载，不会改里面的东西。'
    : '插上 U 盘就自动打开；Type-C 转 USB 的转接头要能供电。';
}
async function setUsb(body) {
  const r = await postJson('/api/usb', body);
  if (r.usb) { ui.usb = r.usb; renderUsb(); }
  if (!r.ok) toast(r.error || '没做成', 'error');
  else if (body.import) toast(`导入了 ${r.imported} 张照片，待机页的相册里能看到`);
}
$('usbModes').addEventListener('click', e => { const b = e.target.closest('[data-usb]'); if (b && !(ui.usb && ui.usb.role === b.dataset.usb)) setUsb({ mode: b.dataset.usb }); });
$('usbDrives').addEventListener('click', e => { const b = e.target.closest('[data-usb-import]'); if (b) setUsb({ import: b.dataset.usbImport }); });
async function loadPerfMini() {
  if (DEMO) return;
  let s;
  try { s = await (await fetch('/api/perf', { cache: 'no-store' })).json(); } catch (e) { $('perfSub').textContent = '读不到'; return; }
  $('perfSub').textContent = '每 2 秒刷新';
  $('pmCpu').textContent = `${Math.round(s.cpu.usage)}%`;
  const hot = [s.temps.cpu, s.temps.gpu].filter(x => x != null);
  const t = hot.length ? Math.max(...hot) : null;
  $('pmTemp').textContent = t == null ? '—' : `${Math.round(t)}℃`;
  $('pmTemp').className = pfLvl(t);
  $('pmMem').textContent = s.mem.total ? `${Math.round(100 * s.mem.used / s.mem.total)}%` : '—';
  const top = s.top[0];
  $('pmTop').textContent = top ? `${top.name} ${Math.round(top.cpu)}%` : '—';
}
renderSetNav();
// 智能体：当前模型，「切换」关掉设置、打开选模型
// 语音 → 回答的声音：这台设备用哪个音色（网关 /kiosk/voice）；打开「语音」这一类时读一次
async function loadVoice() {
  if (DEMO !== null) return;
  const v = await (await fetch('/api/voice', { cache: 'no-store' })).json().catch(() => ({ ok: false }));
  if (!v.ok) { $('voiceChips').innerHTML = ''; $('voiceNote').textContent = v.error || '读不到网关的音色'; return; }
  const name = x => (v.voices.find(o => o.value === x) || {}).name || x;
  $('voiceNow').textContent = v.current ? name(v.current) : `跟着网关（${name(v.default)}）`;
  $('voiceChips').innerHTML = `<button data-voice="" class="${v.current ? '' : 'on'}">跟着网关</button>` +
    v.voices.map(o => `<button data-voice="${esc(o.value)}" class="${o.value === v.current ? 'on' : ''}" title="${esc(o.style)}">${esc(o.name)}${o.value.includes('Yunxia') ? '（童声）' : ''}</button>`).join('');
  $('voiceNote').textContent = v.voices.length ? '下一次说话起生效。认出是孩子时照样换成童声。' : `现在的语音合成（${v.label}）没有固定的音色表，在网关后台改`;
  // 复刻的声音（设计画布第 50 块，录音页在 wf.js）
  const clones = v.clones || [], cl = v.clone || {};
  $('cloneHead').hidden = $('cloneChips').hidden = !('clones' in v);
  const cur = clones.find(c => c.value === v.current);
  if (cur) $('voiceNow').textContent = `${cur.name}（复刻）`;
  $('cloneChips').innerHTML = clones.map(c => c.status === 'OK'
    ? `<button data-voice="${esc(c.value)}" class="${c.value === v.current ? 'on' : ''}">${esc(c.name)}</button>`
    : `<button disabled>${esc(c.name)} · ${c.status === 'DEPLOYING' ? '复刻中' : '没通过'}</button>`).join('') +
    (cl.ready ? '<button class="clone-new ai-ring" data-clone-new="1">＋ 复刻我的声音</button>' : '');
  if (!cl.ready && 'clones' in v) $('voiceNote').textContent += `　复刻声音：${cl.reason || '网关还没准备好'}`;
  else if (cur) $('voiceNote').textContent = '选复刻的声音时，这台设备改用阿里百炼说话；下一次说话起生效。';
  clearTimeout(loadVoice.timer);
  if (clones.some(c => c.status === 'DEPLOYING')) loadVoice.timer = setTimeout(() => { if ($('settings').classList.contains('on')) loadVoice(); }, 10000);
}
$('cloneChips').addEventListener('click', e => {
  if (e.target.closest('[data-clone-new]')) return window.openClone && window.openClone(true);
  const b = e.target.closest('[data-voice]');
  if (b) $('voiceChips').dispatchEvent(new CustomEvent('pick', { detail: b.dataset.voice }));
});
$('voiceChips').addEventListener('pick', async e => {
  const r = await postJson('/api/voice', { voice: e.detail });
  if (r.ok === false) toast(r.error || '没改成', 'error'); else { loadVoice(); toast('下一次说话起换成这个声音'); }
});
$('voiceChips').addEventListener('click', async e => {
  const b = e.target.closest('[data-voice]');
  if (!b) return;
  const r = await postJson('/api/voice', { voice: b.dataset.voice || null });
  if (r.ok === false) toast(r.error || '没改成', 'error'); else { loadVoice(); toast('下一次说话起换成这个声音'); }
});
function renderCalls() {
  const opts = (ui.models && ui.models.options) || [], cur = ui.models && ui.models.current;
  $('callsList').innerHTML = opts.map(o => `<div class="al"><img class="tile" src="${esc(logoSrc(o))}" alt=""><div class="al-text"><b>${esc(o.label)}</b>` +
    `<span class="calls">${o.calls && o.calls.length ? o.calls.map(c => `<em class="ai-chip">嗨 ${esc(c)}</em>`).join('') : '还没有称呼'}</span></div>` +
    (cur && cur.entry === o.entry ? '<button class="upd-btn ai-fill" disabled>在用</button>' : `<button class="upd-btn ai-ring" data-use="${esc(o.entry)}"><span class="ai-ink">用它</span></button>`) + '</div>').join('')
    || '<p class="opt-note">还没连上网关</p>';
}
$('callsList').addEventListener('click', e => {
  const b = e.target.closest('[data-use]');
  const m = b && ((ui.models && ui.models.options) || []).find(o => o.entry === b.dataset.use);
  if (m) switchModel(m);
});
function renderAgentModel() {
  renderCalls(); $('agentLogo').src = logoSrc(ui.models && ui.models.current); $('agentModel').textContent = ui.models && ui.models.current ? `${modelName()}（新的提问交给它回答）` : '还没连上网关'; }
$('agentModelBtn').addEventListener('click', () => { $('settings').classList.remove('on'); openSheet(true); });
// 分类栏：标题左边的按钮收起成只剩图标；横屏时按住中间的竖条左右拖调宽度，拖到 150px 以下收成只剩图标。记在这台设备上
const SET_MIN = 200, SET_MAX = 360, SET_SNAP = 150;
const setNav = (() => { try { return JSON.parse(localStorage.getItem('setNav') || '{}'); } catch (e) { return {}; } })();
function applySetNav(save) {
  const body = $('setNav').parentElement;
  body.classList.toggle('mini', !!setNav.mini); $('settings').classList.toggle('settings-mini', !!setNav.mini);
  if (setNav.w && !setNav.mini) body.style.setProperty('--set-w', `${setNav.w}px`); else body.style.removeProperty('--set-w');
  $('setCol').setAttribute('aria-label', setNav.mini ? '展开分类' : '收起分类');
  if (save) try { localStorage.setItem('setNav', JSON.stringify(setNav)); } catch (e) {}
}
$('setCol').addEventListener('click', () => { setNav.mini = !setNav.mini; applySetNav(true); });
$('setResize').addEventListener('pointerdown', e => {
  const bar = e.currentTarget, left = $('setNav').getBoundingClientRect().left;
  bar.setPointerCapture(e.pointerId); bar.classList.add('drag');
  const move = ev => {
    const w = ev.clientX - left - 11;
    if (w < SET_SNAP) setNav.mini = true;
    else { setNav.mini = false; setNav.w = Math.round(Math.min(SET_MAX, Math.max(SET_MIN, w))); }
    applySetNav(false);
  };
  const up = () => { bar.classList.remove('drag'); bar.removeEventListener('pointermove', move); applySetNav(true); };
  bar.addEventListener('pointermove', move);
  bar.addEventListener('pointerup', up, { once: true }); bar.addEventListener('pointercancel', up, { once: true });
});
applySetNav(false);
new MutationObserver(refreshPane).observe($('settings'), { attributes: true, attributeFilter: ['class'] });
setPane((() => { try { return localStorage.getItem('setPane'); } catch (e) { return null; } })() || 'screen');
$('perfClose').addEventListener('click', () => openPerf(false));

/* ---- events from the client ---- */
const handlers = {
  quiet(q) { ui.quiet = q; if (ui.status) ui.status.quiet = q; renderQuiet(); },
  auto_update(d) { ui.autoUpdate = !!(d && d.enabled); $('autoUpdSwitch').setAttribute('aria-checked', String(ui.autoUpdate)); },
  snapshot(s) {
    ui.autoUpdate = !!s.auto_update; $('autoUpdSwitch').setAttribute('aria-checked', String(ui.autoUpdate));
    if (ui.build && s.build && s.build !== ui.build) return location.reload();   // client restarted (deployed)
    if (!ui.build && !DEMO) setTimeout(() => {   // 第一份状态画完后，把屏幕上实际显示的记到设备日志（排查屏幕不动用）
      try {
        fetch('/api/page-log', { method: 'POST', body: JSON.stringify({ kind: 'rendered', model: $('pillLabel').textContent, time: $('time').textContent,
          hidden: document.hidden, visibility: document.visibilityState, size: `${innerWidth}x${innerHeight}`, state: ui.status && ui.status.state }) }).catch(() => {});
      } catch (e) { /* ignore */ }
    }, 1500);
    ui.build = s.build;
    ui.status = s.status; ui.models = server.models = s.models; ui.thread = server.thread = s.thread;
    switching = null;
    for (const k in seenThreads) delete seenThreads[k];
    seenThreads[s.thread.entry] = s.thread.messages;
    if (s.update) { ui.version = s.version; ui.update = s.update; }   // the demo's snapshots have none
    if (s.alarms) ui.alarms = s.alarms;
    if (s.bluetooth) ui.bluetooth = s.bluetooth;
    if (s.wake_words) ui.wake = s.wake_words;
    if (s.broadcast) ui.broadcast = s.broadcast;
    if (s.looks) ui.looks = s.looks;
    if ('slides' in s) renderSlides(s.slides);   // the demo's snapshots have none
    if (s.kids) { ui.kids = s.kids; renderKids(); }
    if (s.standby) { ui.standby = s.standby; renderStandbyCard(); }
    if ('dark' in s) setDark(s.dark);
    if (s.gentle) { ui.gentle = s.gentle; renderGentle(); }
    if (s.focus) { ui.focus = s.focus; if (handlers.focus) handlers.focus(s.focus); }
    if (s.study && handlers.study) handlers.study(s.study);
    if (s.airplay && handlers.airplay) handlers.airplay(s.airplay);
    if (s.intercom && handlers.intercom) handlers.intercom(s.intercom);
    if (s.door && handlers.door) handlers.door(s.door);
    if (s.listen && handlers.listen) handlers.listen(s.listen);
    if (s.cook) { ui.cook = s.cook; renderCook(); }
    if (s.media) { ui.media = s.media; renderMedia(); }
    if (s.scenes) { ui.scenes = s.scenes; renderScenes(); }
    if (s.notes) { ui.notes = s.notes; renderNotes(); }
    ui.lists = s.lists || ui.lists; renderLists();
    if (s.tasks) { ui.tasks = s.tasks; renderTasks(); }
    if (s.alerts) { ui.alerts = s.alerts; renderAlertsUi(); }
    if (s.translate) { ui.translate = s.translate; renderTranslate(); }
    ui.today = s.today || ui.today; renderLooks(); renderToday();
    ui.photo = s.photo || null; renderPhoto();
    renderModels(); renderThread(); renderStatus(); renderAlarms(); renderBluetooth(); renderWake(); renderBroadcast();
    updateFinished((s.update || {}).job);
    bootDone();
  },
  power(p) {
    $('powerOff').classList.toggle('on', p.state === 'off');
  },
  update(u) {
    ui.update = u;
    renderUpdate();
    updateFinished(u.job);
  },
  state(s) {
    ui.status = s; renderStatus(); markLive(); renderHead();
    if (!$('vidOv').hidden) vidVolume();
  },
  model(m) {
    server.models = m;
    if (switching && (!m.current || m.current.entry !== switching)) return;
    ui.models = m; renderModels(); renderStatus();
  },
  thread(t) {
    server.thread = t;
    if (t.reset) for (const k in seenThreads) delete seenThreads[k];   // cleared, or the hub's history loaded
    seenThreads[t.entry] = t.messages;
    if (switching && t.entry !== switching) return;
    ui.thread = t; renderThread();
  },
  message: m => upsertMessage(m),
  toast: t => toast(t.text, t.kind),
  volume(v) {
    // a ring's own volume (keys while it rings) is shown, but isn't the device volume
    if (!v.ring) { ui.status.volume = v.volume; renderVol(); }
    if (v.source !== 'page') showVolume(v.volume);
  },
  alarms(a) {
    ui.alarms = a; renderAlarms();
    if (!$('vidOv').hidden) vidVolume();
  },
  bluetooth(b) {
    ui.bluetooth = b; renderBluetooth();
  },
  wake_words(w) {
    ui.wake = w; renderWake(); renderStatus(); renderBright();
  },
  broadcast(b) {
    ui.broadcast = b; renderBroadcast();
  },
  voices(v) {
    ui.voices = v; renderVoices();
  },
  tasks(t) {
    ui.tasks = t; renderTasks();
  },
  alerts(a) {
    ui.alerts = a; renderAlertsUi();
  },
  translate(t) {
    ui.translate = t; renderTranslate();
  },
  media(m) {
    ui.media = m; renderMedia();
  },
  scenes(x) {
    ui.scenes = x; renderScenes();
  },
  notes(n) {
    ui.notes = n; renderNotes();
  },
  lists(l) {
    ui.lists = l; renderLists();
  },
  standby(st) {
    ui.standby = st; renderStandbyCard();
  },
  album_next() { albumNext(); },   // 「别放这张了」：马上换下一张
  dark(d) { setDark(d.dark); },     // 息屏了：停掉装饰动画省电，时间和内容照常更新
  gentle(g) {
    ui.gentle = g; renderGentle();
  },
  usb(u) {
    ui.usb = u; renderUsb();
  },
  cook(c) {
    ui.cook = c; renderCook();
  },
  kids(k) {
    ui.kids = k; renderKids();
  },
  looks(l) {
    ui.looks = l; renderLooks();
  },
  today(t) {
    ui.today = t; renderToday();
  },
  photo(p) {
    ui.photo = p.state === 'closed' ? null : p; renderPhoto();
  },
  slides: p => renderSlides(p),
  perf_open: () => { $('settings').classList.remove('on'); openPerf(true); },
  level(l) {
    level.target = ui.status.state === 'speaking' ? Math.min(1, l.out * 6) : micLevel(l.mic);
    if (ww.holding) wakeMeter(micLevel(l.mic));
    if (vc.holding) holdMeter($('voicesHold'), micLevel(l.mic));
    if (bc.holding) holdMeter($('bcHold'), micLevel(l.mic));
  },
};

// 没连上网络：连续两次（约 30 秒）读不到地址，首页顶部出提示条，点一下打开选 Wi‑Fi（上游 image issue #5）
const net = { misses: 0 };
async function watchNetwork() {
  if (DEMO !== null) return;
  let ip = null;
  try { ip = (await (await fetch('/api/network')).json()).ip; } catch (e) { return; }   // 客户端自己没响应：不算断网
  net.misses = ip ? 0 : net.misses + 1;
  const show = net.misses >= 2;
  if ($('netBanner').hidden === show) {
    $('netBanner').hidden = !show;
    document.body.classList.toggle('net-off', show);
    if (typeof fitHome === 'function') fitHome();
  }
}
$('netBanner').addEventListener('click', () => { if (shellWifi) openWifi(); else { setPane('net'); $('settings').classList.add('on'); renderWifiCard(); } });
setInterval(watchNetwork, 15000);
setTimeout(watchNetwork, 3000);

// The stream must survive the client restarting (updates, crashes). EventSource reconnects by itself after a
// dropped connection; in case it gives up (readyState CLOSED) or a half-open connection never delivers again,
// reconnect ourselves when it closes, and when nothing (not even the client's 15 s ping) has arrived for 40 s.
let events = null, eventsSeen = 0, eventsRetry = null;
function connectEvents() {
  clearTimeout(eventsRetry); eventsRetry = null;
  if (events) events.close();
  const es = events = new EventSource('/events');
  eventsSeen = Date.now();
  for (const [name, fn] of Object.entries(handlers)) es.addEventListener(name, e => { eventsSeen = Date.now(); fn(JSON.parse(e.data)); });
  es.addEventListener('ping', () => { eventsSeen = Date.now(); });
  es.onerror = () => {
    if (es === events && es.readyState === EventSource.CLOSED && !eventsRetry) eventsRetry = setTimeout(connectEvents, 3000);
  };
}
// 息屏时网页进程被暂停（idle-blanker 的 SIGSTOP）：醒来后这个计时器一下子跳过了很久，期间被丢掉的推送补不回来，
// 重新连一次拿完整的快照
// 息屏时（背光降到最低，这块屏还看得见）：网页照常跑，时间、天气、待机页照常更新，只停掉光球和 CSS 的装饰动画省电。
// 客户端看背光告诉我们；万一网页被暂停过（旧的系统层），醒来时计时器一下子跳过很久：马上刷新、重连拿快照
function setDark(on) {
  on = !!on;
  if (on === document.body.classList.contains('screen-dark')) return;
  document.body.classList.toggle('screen-dark', on);
  if (on) { cancelAnimationFrame(level.raf); level.raf = 0; }
  else {
    if (!STILL && level.state && !level.raf) { level.last = performance.now() - 34; level.raf = requestAnimationFrame(levelLoop); }
    tick(); if (sb.shown) renderClock();
  }
}
let eventsTick = Date.now(), wakeTick = Date.now();
setInterval(() => {
  const now = Date.now(), gap = now - wakeTick;
  wakeTick = now;
  if (gap > 2500) {
    tick(); if (sb.shown) renderClock();
    if (!DEMO && events && gap > 20000) { eventsTick = now; connectEvents(); }
  }
}, 500);
setInterval(() => {
  const now = Date.now(), resumed = now - eventsTick > 30000;
  eventsTick = now;
  if (!DEMO && events && (resumed || now - eventsSeen > 40000)) connectEvents();
}, 10000);
document.addEventListener('pointerdown', () => setDark(false), true);

/* ---- buttons ---- */
function post(path, body) {
  if (DEMO) return demo.action(path, body);
  const opts = { method: 'POST' };
  if (body) Object.assign(opts, { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  return fetch(path, opts).catch(() => toast('客户端没有响应', 'error'));
}

// Mic: a tap wakes (or interrupts a reply and listens); holding it is push-to-talk
let holdTimer = null;
function pttStart() {
  ui.ptt = true;
  $('btnMic').classList.add('hold');
  renderStatus();
}
function pttEnd() {
  ui.ptt = false;
  $('btnMic').classList.remove('hold');
  renderStatus();
}
$('btnMic').addEventListener('pointerdown', e => {
  e.preventDefault();
  holdTimer = setTimeout(() => {
    holdTimer = null;
    pttStart();
    post('/api/ptt/start');
  }, 350);
});
function release() {
  if (holdTimer) {
    clearTimeout(holdTimer);
    holdTimer = null;
    post('/api/wake');
  } else if (ui.ptt) {
    pttEnd();
    post('/api/ptt/stop');
  }
}
$('btnMic').addEventListener('pointerup', release);
$('btnMic').addEventListener('pointercancel', release);
$('btnMic').addEventListener('pointerleave', () => { if (ui.ptt) release(); });
$('btnAbort').addEventListener('click', () => post('/api/abort'));
$('btnEnd').addEventListener('click', () => { post('/api/end'); toast('对话已结束，聊天记录已保存'); });
$('modelPill').addEventListener('click', () => openSheet(true));
$('sheetClose').addEventListener('click', () => openSheet(false));
document.addEventListener('contextmenu', e => e.preventDefault());

for (const [q, bg, fg, icon] of SUGGEST) {
  const b = document.createElement('button');
  b.className = 'chip';
  b.innerHTML = `<i style="background:${bg};color:${fg}"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${icon}</svg></i>${esc(q)}`;
  b.addEventListener('click', () => post('/api/text', { text: q }));
  $('chips').appendChild(b);
}

/* ---- demo: fake client for previewing the page on a desktop browser ---- */
const demo = DEMO === null ? null : (() => {
  const M = (label, model, logo, company, vendor) => ({ kind: 'llm', vendor, label, model, logo, company, entry: 'llm:' + vendor });
  const options = [
    M('Claude', 'claude-sonnet-4-5', 'claude-color', 'Anthropic', 'claude'),
    M('DeepSeek', 'deepseek-chat', 'deepseek-color', 'DeepSeek', 'deepseek'),
    M('通义千问', 'qwen-max', 'qwen-color', '阿里通义', 'qwen'),
    M('豆包', 'doubao-1.5-pro', 'doubao-color', '字节豆包', 'doubao'),
    M('Gemini', 'gemini-2.5-flash', 'gemini-color', 'Google', 'gemini'),
    M('Kimi', 'kimi-k2', 'kimi-color', '月之暗面', 'kimi'),
    M('GPT', 'gpt-4.1', 'openai-color', 'OpenAI', 'openai'),
    M('智谱 GLM', 'glm-4.6', 'zhipu-color', '智谱', 'glm'),
  ];
  let seq = 0, bot = null, timer = null, stopped = false;
  const threads = {};
  const entry = () => ui.models.current.entry;
  const now = () => Date.now() / 1000;
  const state = (s, connected = true) => handlers.state({ state: s, connected, uploading: s === 'listening' });
  const say = (role, text) => {
    const m = { id: ++seq, role, text, time: now(), entry: entry() };
    (threads[m.entry] = threads[m.entry] || []).push(m);
    handlers.message({ ...m });
    return m;
  };
  const sentence = text => {
    if (!bot) { state('speaking'); bot = say('bot', text); return; }
    bot.text += text;
    handlers.message({ ...bot });
  };
  const done = (cut) => {
    if (bot && cut) { bot.interrupted = true; handlers.message({ ...bot }); }
    bot = null;
  };

  // fake microphone / speaker levels: syllable-like bursts
  setInterval(() => {
    const t = performance.now() / 1000;
    const v = Math.max(0, Math.abs(Math.sin(t * 6.3)) * (.55 + .45 * Math.sin(t * 1.7)) + (Math.random() - .5) * .25);
    handlers.level({ mic: v * .07, out: v * .17 });
  }, 100);

  const tones = { coffee: '咖啡时光', morning: '晨曦', bright: '元气早晨', hop: '阳光小跳跃', marimba: '清晨木琴' };
  const alarmsDemo = () => ({
    synced: true, volume: 70, tone: 'coffee', tones, ringing: null,
    items: [
      { id: 3, kind: 'timer', type: '倒计时', label: '煮鸡蛋', at: now() + 271, repeat: '', snoozed: false },
      { id: 1, kind: 'alarm', type: '闹钟', label: '起床', at: now() + 9 * 3600, repeat: '每个工作日（周一到周五）', snoozed: false },
      { id: 2, kind: 'reminder', type: '提醒', label: '晾衣服', at: now() + 26 * 3600, repeat: '', snoozed: false, spoken: true },
    ],
    missed: [{ kind: 'reminder', label: '吃药', at: now() - 3 * 3600, why: 'unanswered', noted: now() - 3 * 3600 },
             { kind: 'alarm', label: '起床', at: now() - 20 * 3600, why: 'off', noted: now() - 20 * 3600 }],
  });
  const steps = [
    ['idle', 4000, () => {
      handlers.snapshot({ status: { state: 'idle', connected: false, uploading: false, volume: 60 }, alarms: alarmsDemo(),
                          wake_words: { primary: '小麦小麦', custom: true, recording: false, max: 6, words: [
                            { label: '小麦小麦', pinyin: 'xiǎo mài xiǎo mài' }, { label: '哈喽小麦', pinyin: 'hā lóu xiǎo mài' },
                            { label: '小麦同学', pinyin: 'xiǎo mài tóng xué' }] },
                          bluetooth: { available: true, enabled: true, powered: true, window: 0, name: 'ThinkSmart View', direct: false,
                                       devices: [{ address: 'AA:BB:CC:DD:EE:01', name: '小张的 iPhone', paired: true, connected: true, streaming: true,
                                                   title: '晴天', artist: '周杰伦' },
                                                 { address: 'AA:BB:CC:DD:EE:02', name: 'Redmi K70', paired: true, connected: false, streaming: false }] },
                          models: { current: options[0], options }, thread: { entry: options[0].entry, messages: [] } });
    }],
    ['settings', 3000, () => $('settings').classList.add('on')],
    [null, 300, () => $('settings').classList.remove('on')],
    ['ring', 4000, () => handlers.alarms(Object.assign(alarmsDemo(), {
      ringing: { items: [alarmsDemo().items[1]], notes: [], started: now() } }))],
    [null, 300, () => handlers.alarms(alarmsDemo())],
    ['connecting', 1600, () => state('connecting', false)],
    ['listening', 3200, () => state('listening')],
    [null, 500, () => say('user', '明天北京天气怎么样？适合去爬山吗？')],
    ['thinking', 2600, () => state('thinking')],
    [null, 1700, () => sentence('明天北京晴转多云，气温 9 到 19 度，')],
    [null, 1700, () => sentence('北风二三级，空气质量良。')],
    ['speaking', 2200, () => sentence('这样的天气很适合去爬山，香山的红叶正是最好看的时候。')],
    [null, 2400, () => sentence('早晚温差比较大，记得带一件薄外套。')],
    [null, 2600, () => { done(); state('listening'); }],
    [null, 500, () => say('user', '那推荐一条人少一点的路线吧')],
    [null, 2000, () => state('thinking')],
    [null, 1800, () => sentence('可以试试从北京植物园进山，走樱桃沟到鬼笑石，')],
    ['chat', 2400, () => sentence('人比东门少很多，沿途还有溪水和水杉林。')],
    ['cut', 1400, () => { done(true); state('idle'); }],
    ['models', 3200, () => openSheet(true)],
    [null, 600, () => switchTo(options[1])],
    ['volume', 2400, () => showVolume(60)],
    ['ptt', 2600, () => { pttStart(); state('listening'); }],
    [null, 400, () => { pttEnd(); say('user', '用一句话介绍一下你自己'); state('thinking'); }],
    [null, 1800, () => sentence('我是小麦，住在这块屏幕里的语音助手，有问题随时叫我。')],
    [null, 3200, () => { done(); state('idle'); }],
    [null, 3000, () => { state('idle', false); toast('对话已结束，聊天记录已保存'); }],
  ];

  function switchTo(m) {
    openSheet(false);
    handlers.model({ current: m, options });
    handlers.thread({ entry: m.entry, messages: (threads[m.entry] || []).slice() });
    toast(`已切换到 ${m.label}`);
  }

  function run(i, jump) {
    if (stopped) return;
    const [name, wait, fn] = steps[i % steps.length];
    if (i % steps.length === 0) { seq = 0; for (const k in threads) delete threads[k]; }
    fn();
    if (jump && name === jump) return;          // ?demo=<scene>: stop on that scene
    if (jump) return run(i + 1, jump);
    timer = setTimeout(() => run(i + 1), wait);
  }

  // tapping around stops the script and lets the buttons do something plausible
  function action(path, body) {
    stopped = true;
    clearTimeout(timer);
    const answer = q => {
      say('user', q);
      state('thinking');
      timer = setTimeout(() => {
        sentence('这是演示模式，');
        timer = setTimeout(() => { sentence('真正的回答要连上客户端才有哦。'); timer = setTimeout(() => { done(); state('idle'); }, 2600); }, 1500);
      }, 1600);
    };
    if (path === '/api/wake') state('listening');
    else if (path === '/api/ptt/start') state('listening');
    else if (path === '/api/ptt/stop') answer('（按住说话的内容）');
    else if (path === '/api/text') answer(body.text);
    else if (path === '/api/abort') { done(true); state('idle'); }
    else if (path === '/api/end') { done(); state('idle', false); }
    else if (path.startsWith('/api/alarms/')) handlers.alarms(Object.assign({}, ui.alarms, { ringing: null }));
    return Promise.resolve();
  }

  return { start: () => run(0, DEMO || null), action, switchTo };
})();

tick();
setInterval(tick, 1000);
renderStatus();
renderThread();
// after the other scripts (home.js) have added their handlers
document.addEventListener('DOMContentLoaded', () => { if (demo) demo.start(); else connectEvents(); });


/* ---- 设置 → 网络 → DNS 和代理（来自 fubin0478/thinksmart-view 的网络助手；/api/net-cfg） ---- */
const nc = { cur: null, dns: 'auto', proxy: 'none', busy: false };
const NC_DNS = [['auto', '自动'], ['223.5.5.5,223.6.6.6', '阿里'], ['119.29.29.29,182.254.116.116', '腾讯'], ['114.114.114.114', '114'], ['custom', '自己填']];
const NC_PROXY = [['none', '不用'], ['http', 'HTTP'], ['socks5', 'SOCKS5'], ['pac', 'PAC']];
function ncRender() {
  const c = nc.cur || {}, d = c.dns || {}, p = c.proxy || {};
  $('ncSub').textContent = !nc.cur ? '正在读取…' : c.ok === false ? (c.error || '读不到') : c.connected === false ? '没连 Wi‑Fi'
    : `${c.ssid || ''} · DNS ${d.mode === 'manual' ? (d.servers || []).join('、') : '自动'}${p.mode && p.mode !== 'none' ? ' · 代理 ' + (p.mode === 'pac' ? 'PAC' : `${p.host}:${p.port}`) : ''}`;
  $('ncDns').innerHTML = NC_DNS.map(([k, n]) => `<button data-ncdns="${k}" class="${nc.dns === k ? 'on' : ''}">${n}</button>`).join('');
  $('ncProxy').innerHTML = NC_PROXY.map(([k, n]) => `<button data-ncproxy="${k}" class="${nc.proxy === k ? 'on' : ''}">${n}</button>`).join('');
  $('ncDnsIn').hidden = nc.dns !== 'custom';
  $('ncProxyIn').hidden = !['http', 'socks5'].includes(nc.proxy);
  $('ncPacIn').hidden = nc.proxy !== 'pac';
  $('ncTest').disabled = $('ncSave').disabled = nc.busy;
}
async function ncLoad() {
  if (DEMO !== null) { nc.cur = { ok: true, ssid: '演示 Wi‑Fi', dns: { mode: 'auto' }, proxy: { mode: 'none' } }; return ncRender(); }
  try { nc.cur = await (await fetch('/api/net-cfg', { cache: 'no-store' })).json(); } catch (e) { nc.cur = { ok: false, error: '读不到' }; }
  const d = (nc.cur && nc.cur.dns) || {}, p = (nc.cur && nc.cur.proxy) || {};
  const servers = (d.servers || []).join(',');
  nc.dns = d.mode === 'manual' ? ((NC_DNS.find(x => x[0] === servers) || ['custom'])[0]) : 'auto';
  if (nc.dns === 'custom') $('ncDnsText').value = (d.servers || []).join(', ');
  nc.proxy = p.mode === 'pac' ? 'pac' : p.mode === 'manual' ? (p.scheme === 'socks5' ? 'socks5' : 'http') : 'none';
  $('ncHost').value = p.host || ''; $('ncPort').value = p.mode === 'manual' ? String(p.port || '') : ''; $('ncPac').value = p.pac_url || '';
  ncRender();
}
function ncBodies() {
  const servers = (nc.dns === 'custom' ? $('ncDnsText').value : nc.dns).split(/[,，\s]+/).filter(Boolean);
  const dns = nc.dns === 'auto' ? { mode: 'auto' } : { mode: 'manual', servers };
  const proxy = nc.proxy === 'none' ? { mode: 'none' } : nc.proxy === 'pac' ? { mode: 'pac', pac_url: $('ncPac').value.trim() }
    : { mode: 'manual', scheme: nc.proxy, host: $('ncHost').value.trim(), port: Number($('ncPort').value) || 0, keep_password: true };
  return { dns, proxy };
}
async function ncRun(test) {
  if (nc.busy || DEMO !== null) return;
  nc.busy = true; ncRender();
  const { dns, proxy } = ncBodies(), notes = [];
  try {
    const steps = test ? [dns.mode === 'manual' && ['test-dns', dns], proxy.mode !== 'none' && ['test-proxy', proxy]].filter(Boolean)
      : [['set-dns', dns], ['set-proxy', proxy]];
    if (!steps.length) notes.push('自动 DNS、不用代理：不用试');
    for (const [action, body] of steps) {
      const r = await postJson('/api/net-cfg', { action, ...body });
      if (!r.ok) throw new Error(r.error || '没成功');
      notes.push(r.summary || r.note || (action.startsWith('test') ? '能用' : '改好了'));
    }
    $('ncNote').textContent = notes.join('；');
    if (!test) toast('网络设置改好了');
  } catch (e) { $('ncNote').textContent = e.message; toast(e.message, 'error'); }
  nc.busy = false;
  if (!test) await ncLoad(); else ncRender();
}
$('ncDns').addEventListener('click', e => { const b = e.target.closest('[data-ncdns]'); if (b) { nc.dns = b.dataset.ncdns; ncRender(); } });
$('ncProxy').addEventListener('click', e => { const b = e.target.closest('[data-ncproxy]'); if (b) { nc.proxy = b.dataset.ncproxy; ncRender(); } });
$('ncTest').addEventListener('click', () => ncRun(true));
$('ncSave').addEventListener('click', () => ncRun(false));

// 凌晨自动更新（来自 fubin0478/thinksmart-view）：客户端在 3:30–4:30 空闲时替你点「更新」
$('autoUpdSwitch').addEventListener('click', async () => {
  const on = !ui.autoUpdate;
  ui.autoUpdate = on; $('autoUpdSwitch').setAttribute('aria-checked', String(on));
  if (DEMO !== null) return;
  const r = await postJson('/api/update/auto', { enabled: on });
  if (!r.ok) { toast(r.error || '没改成', 'error'); ui.autoUpdate = !on; $('autoUpdSwitch').setAttribute('aria-checked', String(!on)); }
  else toast(on ? '好的，凌晨有新版本会自己装上' : '不自动更新了');
});

/* ---- 设置 → 系统 → 后台服务（/api/services） ---- */
const svcMb = n => n >= 1048576 ? `${Math.round(n / 1048576)} MB` : n ? "<1 MB" : "";
async function renderServices() {
  let d;
  try { d = DEMO !== null ? { items: [{ name: '语音客户端', desc: '唤醒、对话', on: true, mem: 9.6e7 }, { name: 'AirPlay', desc: '隔空播放', on: false, mem: 0 }], total: 9.6e7, ram: { total: 2e9, available: 1.2e9 } }
    : await (await fetch('/api/services', { cache: 'no-store' })).json(); } catch (e) { d = null; }
  if (!d || !d.items) { $('sysSvcSub').textContent = '读不到'; return; }
  const ram = d.ram || {};
  $('sysSvcSub').textContent = `共 ${svcMb(d.total)}${ram.total ? ` · 内存剩 ${svcMb(ram.available)}` : ''}`;
  const max = Math.max(1, ...d.items.map(x => x.mem));
  $('sysSvcList').innerHTML = d.items.sort((a, b) => b.mem - a.mem).map(x => `<div class="svc-row${x.on ? '' : ' off'}">
      <span class="svc-tx"><b>${esc(x.name)}</b><small>${esc(x.desc)}</small></span>
      <span class="svc-bar"><i style="transform:scaleX(${(x.mem / max).toFixed(3)})"></i></span>
      <span class="svc-mem">${x.ctl ? `<button class="switch" role="switch" data-svc="${x.ctl}" aria-checked="${x.on}"><i></i></button>` : x.on ? svcMb(x.mem) : esc(x.note || '没开')}</span></div>`).join('');
}
$('sysSvcBtn').addEventListener('click', () => {
  const open = $('sysSvcList').hidden;
  $('sysSvcList').hidden = !open;
  $('sysSvcBtn').textContent = open ? '收起' : '看看';
  if (open) renderServices();
});

/* ---- 歌词（来自 fubin0478/thinksmart-view）：放歌时底栏第二行换成正在唱的那句（Navidrome 的歌词、.lrc、歌曲里带的） ---- */
const ly = { id: '', lines: [], timer: 0, now: null };
async function lyricsFor(now) {
  ly.now = now;
  clearInterval(ly.timer); ly.timer = 0;
  if (!now) { ly.id = ''; ly.lines = []; return; }
  if (now.id !== ly.id) {
    ly.id = now.id; ly.lines = [];
    if (DEMO === null) {
      try { const r = await (await fetch('/api/media/lyrics/' + encodeURIComponent(now.id), { cache: 'no-store' })).json(); if (ly.id === now.id) ly.lines = (r.lines || []).filter(l => l.time < 99999); } catch (e) { /* 没有歌词 */ }
    }
  }
  if (ly.lines.length > 1) { showLyric(); ly.timer = setInterval(showLyric, 500); }
}
function showLyric() {
  const now = ly.now;
  if (!now || !ly.lines.length || document.body.classList.contains('screen-dark')) return;
  const pos = (now.at || 0) + (now.paused ? 0 : Date.now() / 1000 - (now.since || Date.now() / 1000));
  let cur = null;
  for (const l of ly.lines) { if (l.time <= pos + 0.2) cur = l; else break; }
  const text = cur ? cur.text : '';
  if (text && $('nowSub').textContent !== '♪ ' + text) { $('nowSub').textContent = '♪ ' + text; $('nowSub').classList.add('lyric'); }
}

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

/* ---- 手机给屏幕留言的二维码（网关 /msg/<密钥>，和清单「手机看」同一串密钥） ---- */
let msgOut = true;
function showMsgQr() {
  const l = ui.lists;
  if (!l || !l.msg_url) return toast('还没连上网关，等一会儿再试', 'error');
  const out = msgOut && l.msg_url_out;
  showQr('留言', '用手机扫码<br>给屏幕留言', out ? '写字或按住录一段，发到这台的首页；出门在外也能发（手机要装 Tailscale）。'
    : '手机连着家里的 Wi‑Fi 能发文字；要录语音得用「出门也能用」那个码（手机只在 https 里给麦克风）。', out ? l.msg_url_out : l.msg_url);
  if (l.msg_url_out) {
    $('qrOpts').innerHTML = `<button data-mq="1" class="${out ? 'on' : ''}">出门也能用</button><button data-mq="0" class="${out ? '' : 'on'}">只在家里</button>`;
    $('qrOpts').hidden = false;
  }
}
$('msgQrBtn').addEventListener('click', showMsgQr);
$('qrOpts').addEventListener('click', e => { const b = e.target.closest('[data-mq]'); if (b) { msgOut = b.dataset.mq === '1'; showMsgQr(); } });
$('sysSvcList').addEventListener('click', async e => {
  const b = e.target.closest('[data-svc]');
  if (!b || DEMO !== null) return;
  if (b.dataset.svc === 'airplay') {
    const on = b.getAttribute('aria-checked') !== 'true';
    b.setAttribute('aria-checked', String(on));
    const r = await postJson('/api/airplay', { enabled: on });
    if (!r.ok) toast(r.error || '没改成（先在「网络 → AirPlay」里装好）', 'error');
    setTimeout(renderServices, 1500);
  }
});

/* ---- 设置 → 系统 → 时区（来自 fubin0478/thinksmart-view 的 issue #15：海外用的人要改时区） ---- */
const tz = { cur: null, timer: 0 };
async function tzLoad() {
  if (DEMO !== null) tz.cur = { ok: true, timezone: 'Asia/Shanghai', label: '北京 / 上海', country: '中国', offset: 'UTC+08:00' };
  else try { tz.cur = await (await fetch('/api/timezone', { cache: 'no-store' })).json(); } catch (e) { tz.cur = null; }
  const c = tz.cur;
  $('tzCard').hidden = !c || (c.ok === false && /太旧|未知/.test(c.error || ''));
  $('tzNow').textContent = c && c.ok ? `${c.label || c.timezone} · ${c.offset || ''}` : (c && c.error) || '读不到';
}
async function tzSearch() {
  const q = $('tzIn').value.trim();
  let items = [];
  if (DEMO !== null) items = [{ timezone: 'Asia/Shanghai', name: '北京 / 上海', country: '中国', offset: 'UTC+08:00' }, { timezone: 'America/Toronto', name: '多伦多', country: '加拿大', en: 'Toronto', offset: 'UTC-05:00' }];
  else try { items = (await (await fetch('/api/timezone?q=' + encodeURIComponent(q), { cache: 'no-store' })).json()).items || []; } catch (e) { /* 留着上次的 */ }
  const cur = tz.cur && tz.cur.timezone;
  $('tzList').innerHTML = items.map(x => `<button data-tz="${esc(x.timezone)}" class="${x.timezone === cur ? 'on' : ''}"><b>${esc(x.name || x.label || x.timezone)}</b>` +
    `<small>${esc([x.country, x.en].filter(Boolean).join(' · '))}${x.dst ? ' · 夏令时' : ''}</small><i>${esc(x.local_time ? x.local_time.slice(11) + ' · ' : '')}${esc(x.offset || '')}</i></button>`).join('') || '<p class="opt-note">没找到，换个写法试试（英文城市名、UTC+9）</p>';
}
$('tzBtn').addEventListener('click', () => {
  const open = $('tzPick').hidden;
  $('tzPick').hidden = !open; $('tzBtn').textContent = open ? '收起' : '换一个';
  if (open) { $('tzIn').value = ''; tzSearch(); }
});
$('tzIn').addEventListener('input', () => { clearTimeout(tz.timer); tz.timer = setTimeout(tzSearch, 250); });
$('tzList').addEventListener('click', async e => {
  const b = e.target.closest('[data-tz]');
  if (!b || DEMO !== null) return;
  if (tz.cur && b.dataset.tz === tz.cur.timezone) return;
  b.disabled = true;
  const r = await postJson('/api/timezone', { timezone: b.dataset.tz });
  if (r.ok) { toast(r.deferred_reload ? '时区改好了，通话或投屏结束后屏幕重开一下' : '时区改好了，屏幕马上重开一下'); tz.cur = r; $('tzPick').hidden = true; $('tzBtn').textContent = '换一个'; tzLoad(); }
  else { b.disabled = false; toast(r.error || '没改成', 'error'); }
});

/* 设置里那几张要问一下才知道显不显示、长什么样的卡片，页面一打开就先问好：点开设置时它们已经在原位，不会过半秒才冒出来、
   把下面的卡片往下推一大截（2026-12-13 书房逐帧实测：USB 卡片 327 毫秒才出来，整页长了 278 像素）。开着设置时照旧定时刷新 */
// 语音（音色表）、网络（DNS 和代理）、家人（对讲）几页同样：先取一次，点进去时内容已经排好，再刷新也只是原地换字
if (DEMO === null) setTimeout(() => {
  loadUsb(); tzLoad(); loadVoice().catch(() => {}); ncLoad();
  if (typeof loadCallInfo === 'function') loadCallInfo();
}, 1500);
