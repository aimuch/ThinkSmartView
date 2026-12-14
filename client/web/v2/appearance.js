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
  const view = window.screenNow?.().view;
  if (view && !view.startsWith('main/') && view !== 'standby') return true;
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
  const busy = standbyBusy();
  if (sb.pending && st && !busy) { sb.pending = 0; sb.last = 0; if (!sb.shown) { showStandby(true); sb.forced = true; } return; }
  if (!st || (!st.enabled && !sb.forced) || busy) { sb.last = Math.max(sb.last, busy ? Date.now() : 0); if (sb.shown) showStandby(false); return; }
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
