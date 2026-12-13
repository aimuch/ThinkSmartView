"""tapguard.js（屏幕程序注入每个本机页面）：一次触摸只算一次，抬手就点。用 node 跑，模拟 WebKitGTK 的事件顺序：
手指 pointerdown/pointerup，过一会儿补来鼠标 pointerdown、mousedown、mouseup、click。"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

GUARD = Path(__file__).with_name('tapguard.js')

HARNESS = r"""
const listeners = {};
let clock = 0;
const timers = [];
global.performance = { now: () => clock };
global.addEventListener = (t, f) => (listeners[t] = listeners[t] || []).push(f);
global.setTimeout = (f) => timers.push(f);
global.window = global;
class MouseEvent { constructor(type, init) { Object.assign(this, init); this.type = type; this.isTrusted = false; } }
global.MouseEvent = MouseEvent;
function el(name, nativeTap) {
  return { name, isConnected: true, clicks: 0, closest: () => (nativeTap ? {} : null),
           dispatchEvent(e) { if (e.type === 'click') this.clicks++; return true; } };
}
function fire(type, init) {
  const e = Object.assign({ type, isTrusted: true, cancelable: true, defaultPrevented: false, killed: false,
    preventDefault() { this.defaultPrevented = true; }, stopImmediatePropagation() { this.killed = true; } }, init);
  for (const f of listeners[type] || []) f(e);
  return e;
}
function run() { while (timers.length) timers.shift()(); }
// 一次触摸：按下、挪 drift 像素、按 hold 毫秒后抬起；然后 WebKit 补来的那组鼠标事件（过 100 毫秒）
function tap(target, { drift = 0, hold = 80, pagePrevents = false } = {}) {
  const down = fire('pointerdown', { pointerType: 'touch', isPrimary: true, clientX: 100, clientY: 100, target });
  if (pagePrevents) down.defaultPrevented = true;
  clock += hold;
  fire('pointerup', { pointerType: 'touch', clientX: 100 + drift, clientY: 100, target });
  run();
  clock += 100;
  const emulated = ['pointerdown', 'mousedown', 'mouseup', 'click'].map(t => fire(t, { pointerType: 'mouse', clientX: 100 + drift, clientY: 100, target }));
  clock += 2000;
  return emulated.every(e => e.killed);
}
require(process.argv[2]);
const out = {};
let b = el('button'); out.plain = { clicks: b.clicks, killed: tap(b) }; out.plain.clicks = b.clicks;
b = el('button'); out.drift = { killed: tap(b, { drift: 12 }) }; out.drift.clicks = b.clicks;
b = el('button'); out.far = { killed: tap(b, { drift: 40 }) }; out.far.clicks = b.clicks;
b = el('button'); out.long = { killed: tap(b, { hold: 900 }) }; out.long.clicks = b.clicks;
b = el('input', true); out.input = { killed: tap(b) }; out.input.clicks = b.clicks;
b = el('slider'); out.prevented = { killed: tap(b, { pagePrevents: true }) }; out.prevented.clicks = b.clicks;
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(not shutil.which('node'), reason='没有 node')
def test_tap_on_lift_and_drop_the_late_mouse_events(tmp_path):
    h = tmp_path / 'h.js'
    h.write_text(HARNESS)
    r = subprocess.run(['node', str(h), str(GUARD)], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out['plain'] == {'clicks': 1, 'killed': True}       # 抬手就点一次，补来的那组丢掉（不会再点一次）
    assert out['drift'] == {'clicks': 1, 'killed': True}       # 手指挪了 12 像素：还算点（以前 WebKit 就不点了）
    assert out['far']['clicks'] == 0                            # 挪了 40 像素：是在滑，不点
    assert out['long']['clicks'] == 0                           # 按了快一秒：长按，不点
    assert out['input']['clicks'] == 0 and not out['input']['killed']   # 输入框：交给 WebKit 自己的鼠标按下（聚焦、弹键盘）
    assert out['prevented'] == {'clicks': 0, 'killed': True}   # 页面自己接管了（滑块、待机页）：不另发，补来的照旧丢
