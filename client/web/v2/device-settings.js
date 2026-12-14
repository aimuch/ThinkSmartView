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
