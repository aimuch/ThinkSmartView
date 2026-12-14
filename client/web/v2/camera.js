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
