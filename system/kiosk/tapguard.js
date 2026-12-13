/* 一次触摸只算一次，抬手就算点（来自 fubin0478/thinksmart-view，2026-12-11；2026-12-13 加上「抬手就点」）。
   WebKitGTK 在触摸屏上：手指按下时先交给页面（pointerdown/touchstart），手指抬起后过 100 毫秒左右，才在原来的位置
   补一组「鼠标」按下、松开、点击。这带来三件事：
   1. 点下去慢半拍（书房实测抬手到 click 107 毫秒）；
   2. 手指按着稍微挪一点（10 像素上下），WebKit 当成拖动，那组鼠标事件干脆不补，这一下就白点了；
   3. 补来的鼠标「按下」会落在手指下面现在的东西上：点开设置以后，右上角的 ✕ 正在手指下面，被它又按一下，
      ✕ 缩一下、弹回、再缩一下（「设置、工作台点开时晃一下」就是这个，2026-12-13 真手指逐帧记录查到的）。
   所以这里：手指抬起时，移动不超过 SLOP、按着不超过 LONG、页面没自己接管这次触摸，就马上在按下的那个东西上发
   click；接下来补来的那组鼠标事件全部丢掉。输入框、标签这些要靠真的鼠标按下来聚焦、勾选的，照旧交给 WebKit。
   手指按下时已经被页面接管的（preventDefault：滑块、拖动条、待机页），补来的那组也照旧丢掉，不另发 click。
   thinksmart-kiosk.py 把它放在每个本机页面（包括里面的框架）的最前面，各页面不用自己处理。 */
(function () {
  'use strict';
  var GAP = 1000;      // 补来的那一组紧跟在抬手之后（真屏上量到 5～110 毫秒），给页面忙的时候留足余量
  var SLOP = 16;       // 手指按着挪动不超过这么多像素，还算点
  var LONG = 600;      // 按着超过这么久是长按（米家设备卡片长按看详情），不算点
  var press = null, taken = false, at = -1e9, drop = false, down = null;
  function now() { return performance.now(); }
  function kill(e) { if (e.cancelable) e.preventDefault(); e.stopImmediatePropagation(); }
  // 这些要 WebKit 自己的鼠标按下：聚焦输入框（弹键盘）、点标签勾选、选下拉、拖滑块
  function native(el) {
    return !el || !el.closest || !!el.closest('input, textarea, select, label, [contenteditable=""], [contenteditable="true"], [data-native-tap]');
  }
  function lift(e) {
    if (e.pointerType === 'mouse') { if (drop) kill(e); return; }
    if (press) { taken = press.defaultPrevented; press = null; }
    at = now();
    var d = down;
    down = null;
    if (e.type !== 'pointerup' || !d || taken || d.scrolled) return;
    var dx = e.clientX - d.x, dy = e.clientY - d.y;
    if (dx * dx + dy * dy > SLOP * SLOP || at - d.t > LONG || native(d.target)) return;
    taken = true;        // 自己发了 click：补来的那组鼠标事件丢掉
    var x = e.clientX, y = e.clientY;
    setTimeout(function () {      // 等页面自己的 pointerup 都跑完，顺序和平时一样（pointerup 在 click 前）
      if (e.defaultPrevented || !d.target.isConnected) return;
      d.target.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, composed: true, view: window,
        detail: 1, clientX: x, clientY: y, screenX: e.screenX, screenY: e.screenY }));
    }, 0);
  }
  addEventListener('pointerdown', function (e) {
    if (e.pointerType !== 'mouse') {
      press = e; taken = drop = false; at = now();
      down = e.isPrimary === false ? null : { x: e.clientX, y: e.clientY, t: at, target: e.target, scrolled: false };
      return;
    }
    if (press) { taken = press.defaultPrevented; press = null; }
    drop = taken && now() - at < GAP;
    taken = false;
    if (drop) kill(e);
  }, true);
  addEventListener('pointerup', lift, true);
  addEventListener('pointercancel', lift, true);
  // 手指按着时有东西滚了（列表、设置页）：那是在滑，不是点
  addEventListener('scroll', function () { if (down) down.scrolled = true; }, true);
  ['mousedown', 'mouseup', 'click'].forEach(function (type) {
    addEventListener(type, function (e) {
      if (drop && e.isTrusted && now() - at < 2 * GAP) kill(e);
      if (type === 'click' && e.isTrusted) drop = false;
    }, true);
  });
})();
