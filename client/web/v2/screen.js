// 屏幕只有一个前台。用 DOM 的开关和实际层级推导，按次变更，不在每秒的时钟里查布局。
// 同一次操作引发的 DOM 改动合并处理。只有稳定的最终视图发给设备。
(() => {
const S = { view: '', visible: false, since: 0, timer: null, still: null, active: Date.now() };

// 形象和光球的待机动画（上下晃、呼吸）看不见、熄屏、或者 30 秒没事干时停下（body.calm，设计画布第 80 块）。
// 这台机器的页面是 CPU 画的：一个一直在动的小动画就让浏览器每秒合成 60 帧，空闲时白占一个核三成多
// （2026-11-19 实测：客厅待机页 34%，停了以后接近 0）。碰一下、叫它、换了状态就接着动
const CALM_AFTER = 30000;
const SEEN = /^main\//;   // 没被全屏层盖着（仪表盘别的页签上，首页的形象本来就 display: none，不出帧）
function applyCalm() {
  const b = document.body, idle = (b.dataset.state || 'idle') === 'idle' && Date.now() - S.active > CALM_AFTER;
  b.classList.toggle('calm', !S.visible || !SEEN.test(S.view) || idle);
}
function stir() {
  S.active = Date.now();
  applyCalm();
  clearTimeout(S.still);
  S.still = setTimeout(applyCalm, CALM_AFTER + 50);
}

function sheetName(el) {
  const id = el.id;
  if (id === 'settings') {
    if (!$('setResults').hidden) return 'settings/search';
    const p = document.querySelector('.set-pane.on');
    return 'settings' + (p && p.dataset.pane ? '/' + p.dataset.pane : '');
  }
  if (id === 'work') {
    const t = document.querySelector('#wkTabs [data-wtab].on');
    return 'work' + (t ? '/' + t.dataset.wtab : '');
  }
  return id || 'sheet';
}

const layers = document.querySelectorAll('.sheet, #hDetail, #hConfirm, #powerOff, #ring, #slides, #standby, #apPop, #photoOv, #toolsOv, #tutorOv, #callView, #doorView, #cookOv, #vidOv, #camOv, #qrOv');
function opened(el) {
  if (el.hidden) return false;
  if (el.id === 'ring') return document.body.classList.contains('ringing');
  if (el.id === 'slides') return document.body.classList.contains('showing-slides');
  return !el.matches('.sheet, #hDetail, #hConfirm, #powerOff') || el.classList.contains('on');
}
function compute() {
  let front;
  for (const el of layers) {
    if (!opened(el)) continue;
    // 同一层级时后面的元素盖住前面的。只在叠层时读取样式。
    if (!front || Number(getComputedStyle(el).zIndex) >= Number(getComputedStyle(front).zIndex)) front = el;
  }
  if (front) return sheetName(front);
  const b = document.body;
  return 'main/' + (b.dataset.dash || (b.classList.contains('fresh') ? 'welcome' : 'convo'));
}
function update() {
  const view = compute(), from = S.view;
  const visible = !document.hidden && !document.body.classList.contains('screen-dark');
  if (view === from && visible === S.visible) return;
  if (view !== from) S.since = Date.now();
  S.view = view;
  S.visible = visible;
  if (visible && SEEN.test(view)) stir();
  else applyCalm();
  if (view === 'ring' || view === 'powerOff') document.activeElement?.blur();
  document.dispatchEvent(new CustomEvent('screenchange', { detail: { view, from, visible } }));
  report();
}
// 断线重连后即使页面没变，也需要向新的事件流确认。旧连接或晚到的请求不能倒退状态。
let stream, seq = 0;
function report(retry = false) {
  if (DEMO !== null || !stream) return;
  clearTimeout(S.timer);
  const ticket = ++seq;
  S.timer = setTimeout(async () => {
    const data = {view:S.view, visible:S.visible, stream, seq:ticket};
    try {
      const r = await fetch('/api/page-state', {method:'POST', body:JSON.stringify(data)});
      if (r.status < 500) return;
    } catch (e) { /* 重试一次 */ }
    if (!retry && data.stream === stream && data.seq === seq) report(true);
  }, retry ? 1000 : 60);
}
window.reportScreen = id => { stream = id; seq = 0; report(); };
const mo = new MutationObserver(records => {
  if (records.some(r => r.attributeName === 'data-state')) stir();
  update();
});
mo.observe(document.body, { attributes: true, attributeFilter: ['class', 'data-dash', 'data-state'] });
addEventListener('pointerdown', stir, { passive: true });
document.addEventListener('visibilitychange', update);
for (const el of [...layers, ...document.querySelectorAll('.set-pane, #setResults')]) {
  mo.observe(el, { attributes: true, attributeFilter: ['class', 'hidden'] });
}
mo.observe($('wkTabs'), { subtree: true, childList: true, attributes: true, attributeFilter: ['class'] });
window.screenNow = () => ({ view: S.view, visible: S.visible, since: S.since });
update();
})();
