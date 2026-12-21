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
  remote: null,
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
  refreshClocks();
}

// 只更新屏幕上看得见的部分，切回页面时立即按播放起点和倒计时截止时间校准。
function activePanel() {
  const screen = window.screenNow?.();
  if (!screen?.visible) return '';
  if (screen.view.startsWith('settings/')) return screen.view;
  if (!screen.view.startsWith('main/')) return '';
  return document.body.dataset.dash || 'chat';
}
function refreshClocks() {
  const panel = activePanel();
  tickAlarms(panel);
  muTick(panel);
}
document.addEventListener('screenchange', refreshClocks);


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
    if (s.screen_stream) window.reportScreen(s.screen_stream);
    ui.status = s.status; ui.models = server.models = s.models; ui.thread = server.thread = s.thread;
    switching = null;
    for (const k in seenThreads) delete seenThreads[k];
    seenThreads[s.thread.entry] = s.thread.messages;
    if (s.update) { ui.version = s.version; ui.update = s.update; }   // the demo's snapshots have none
    if (s.calendar) ui.calendar = s.calendar;
    if (s.alarms) ui.alarms = s.alarms;
    if (s.bluetooth) ui.bluetooth = s.bluetooth;
    if (s.remote) setRemote(s.remote);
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
    const reboot = p.state === 'reboot', cover = $('powerOff');
    cover.querySelector('b').textContent = reboot ? '正在重启' : '正在关机';
    cover.querySelector('span').textContent = reboot ? '请保持电源连接，等待首页重新出现' : '屏幕变黑后等 10 秒再拔掉电源';
    cover.classList.toggle('on', p.state === 'off' || reboot);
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
  calendar(data) { ui.calendar = data; },
  alarms(a) {
    ui.alarms = a; renderAlarms();
    if (!$('vidOv').hidden) vidVolume();
  },
  bluetooth(b) {
    ui.bluetooth = b; renderBluetooth();
  },
  remote(r) { setRemote(r); },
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


// 浏览器会自己重连 CONNECTING 的流。只有彻底关闭、半开超时或长时间暂停才替换实例。
// 旧连接可能仍有已排队的事件。它们不能更新视图、重置新连接的看门狗或再次重连。
const streamState = { phase: 'idle', source: null, seen: 0, retry: null };
function connectEvents() {
  const s = streamState;
  clearTimeout(s.retry);
  s.retry = null;
  const old = s.source;
  s.source = null;
  old?.close();
  s.phase = 'connecting';
  s.seen = Date.now();
  const es = s.source = new EventSource('/events?screen=v2');
  const current = () => s.source === es && s.phase !== 'backoff';
  const seen = () => { s.seen = Date.now(); s.phase = 'open'; };
  for (const [name, fn] of Object.entries(handlers)) {
    es.addEventListener(name, e => {
      if (!current()) return;
      seen();
      fn(JSON.parse(e.data));
    });
  }
  es.addEventListener('ping', () => { if (current()) seen(); });
  es.onerror = () => {
    if (!current()) return;
    if (es.readyState !== EventSource.CLOSED) {
      s.phase = 'connecting';
      return;
    }
    s.phase = 'backoff';
    s.retry = setTimeout(() => { if (s.source === es) connectEvents(); }, 3000);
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
    if (streamState.source && gap > 20000) { eventsTick = now; connectEvents(); }
  }
}, 500);
setInterval(() => {
  const now = Date.now(), resumed = now - eventsTick > 30000;
  eventsTick = now;
  if (streamState.source && (resumed || (streamState.phase !== 'backoff' && now - streamState.seen > 40000))) connectEvents();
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

// 各功能脚本注册完成，再启动时钟和事件流。
document.addEventListener('DOMContentLoaded', () => {
  tick();
  setInterval(tick, 1000);
  renderStatus();
  renderThread();
  if (demo) demo.start(); else connectEvents();
});
