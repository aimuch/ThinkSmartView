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
  return `<div class="mu-prog" data-mu="1"><i style="transform:scaleX(${d ? Math.min(1, at / d) : 0})"></i></div>`;
}
function muCover(now, cls) {
  return now.cover ? `<img class="${cls}" src="/api/music/cover/${encodeURIComponent(now.cover)}" alt="" onerror="this.outerHTML='<span class=&quot;${cls} mu-nocv&quot;>♪</span>'">`
    : `<span class="${cls} mu-nocv">♪</span>`;
}
function muTick(panel = activePanel()) {
  const now = ui.media?.playing;
  if (now?.kind !== 'music') return;
  const box = panel === 'home' ? $('dMedia') : panel === 'settings/life' ? $('musicBox') : null;
  if (!box || box.hidden) return;
  const at = muAt(now), bar = box.querySelector('[data-mu] i'), label = box.querySelector('[data-mu-time]');
  if (bar && now.duration) {
    const progress = 'scaleX(' + Math.min(1, at / now.duration).toFixed(5) + ')';
    if (bar.dataset.progress !== progress) { bar.dataset.progress = progress; bar.style.transform = progress; }
  }
  if (label) {
    const text = muTime(Math.min(at, now.duration || at)) + (now.duration ? ' / ' + muTime(now.duration) : '');
    if (label.textContent !== text) label.textContent = text;
  }
}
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
