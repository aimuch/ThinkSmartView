"""在空闲设备的 Weston 会话里短暂打开独立测试窗口。用法见 docs/ui-review.md。"""
import json
import os
from pathlib import Path
import shlex
import time
from urllib.request import urlopen

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('WebKit2', '4.1')
from gi.repository import GLib, Gtk, WebKit2

ORIGIN = 'http://127.0.0.1:8090'
SHARE = Path('/usr/local/share/thinksmart-kiosk')
TEST = r"""
window.testErrors = [];
addEventListener('pointerdown', e => {
  if (e.isTrusted) window.webkit.messageHandlers.measure.postMessage(JSON.stringify({done:true,error:'有人操作，停止检查'}));
}, true);
addEventListener('error', e => testErrors.push(e.message));
addEventListener('unhandledrejection', e => testErrors.push(String(e.reason)));
addEventListener('load', async () => {
  const report = data => window.webkit.messageHandlers.measure.postMessage(JSON.stringify(data));
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
  const assert = (ok, label) => { if (!ok) throw new Error(label); };
  const node = selector => document.querySelector(selector);
  const results = {};
  async function tap(selector, expected) {
    const el = node(selector);
    assert(el, selector);
    el.scrollIntoView({block:'nearest'});
    await wait(150);
    const r = el.getBoundingClientRect(), x = r.x+r.width/2, y = r.y+r.height/2;
    const target = document.elementFromPoint(x, y);
    assert(r.width && r.height && el.contains(target), selector + ' covered by ' + target?.tagName + '#' + target?.id);
    const pointer = type => target.dispatchEvent(new PointerEvent(type, {pointerType:'touch', isPrimary:true,
      clientX:x, clientY:y, bubbles:true, cancelable:true, pointerId:1}));
    pointer('pointerdown');
    await wait(55);
    const start = performance.now();
    pointer('pointerup');
    while (!node(expected) && performance.now()-start < 2200) await frame();
    assert(node(expected), 'missing ' + expected);
    await frame();
    await frame();
    (results[selector] ||= []).push(Math.round(performance.now()-start));
    await wait(180);
  }
  try {
    await wait(800);
    assert(DEMO === 'idle', 'demo only');
    ui.looks = {layout:'dashboard',dash_default:'home',dash_cards:['wx','brief','dev','todo','alarm','scene','media','nums'].map(id=>({id,on:true}))};
    ui.media = {playing:{kind:'music',name:'测试',mode:'loop',at:10,since:Date.now()/1000,duration:240}};
    ui.tasks = {tasks:Array.from({length:10},(_,i)=>({days:'daily',time:(10+i)+':30',prompt:'日程 '+i}))};
    dashRender();
    await wait(1000);
    report({start:true, viewport:[innerWidth,innerHeight]});
    if (window.profileAgenda) {
      await window.profileAgenda({report,wait,assert,node});
      return;
    }
    for (let i=0; i<3; i++) {
      await tap('[data-dt="plan"]','body[data-dash="plan"] #dCal [data-day]');
      await tap('#dCal [data-day]:not(:disabled)', '#dCal [aria-pressed="true"]');
      await tap('#dNext [data-month="0"]','#dNext [data-schedule]');
      await tap('[data-dt="home"]','body[data-dash="home"]');
    }
    await tap('#btnSettings','#settings.on');
    const input = node('#setQuery');
    input.focus();
    await wait(350);
    assert(document.documentElement.classList.contains('tskb-open'), 'keyboard');
    input.value = '换网';
    input.dispatchEvent(new Event('input',{bubbles:true}));
    await tap('#setMatches button','.set-pane.on[data-pane="net"] .set-found');
    await tap('#settingsClose','#settings:not(.on)');
    await tap('[data-brief="plan"]','body[data-dash="plan"]');
    await tap('#dCal [data-month="1"]','#dCal [data-month="0"]');
    await tap('#dNext [data-month="0"]','#dNext [data-schedule]');
    assert(node('#dCal').scrollWidth <= node('#dCal').clientWidth,'calendar overflow');
    const timer = node('#dTimers [data-left]'), before = timer.textContent;
    const music = node('#dMedia [data-mu] i'), progress = music.style.transform;
    let rewrites=0;
    new MutationObserver(ms=>rewrites+=ms.length).observe(node('#dTimers'),{childList:true});
    await wait(7500);
    report({sample:true});
    await wait(8000);
    assert(timer.isConnected && before !== timer.textContent && !rewrites,'timer');
    assert(timer.scrollWidth <= timer.clientWidth, 'countdown clipped');
    assert(progress && progress === music.style.transform, 'hidden player updated');
    report({sampleEnd:true});
    handlers.open_page({page:'settings.system'});
    await frame();
    // Demo only. Arm each choice once, never confirm either action.
    if (node('#rebootBtn')) {
      assert(DEMO === 'idle' && !node('#powerBtn.armed') && !node('#rebootBtn.armed'), 'power state');
      await tap('#powerBtn', '#powerBtn.armed');
      await tap('#rebootBtn', '#rebootBtn.armed');
      assert(!node('#powerBtn.armed'), 'shared power confirmation');
      handlers.power({state:'reboot'});
      await frame();
      assert(screenNow().view === 'powerOff' && !node('#rebootBtn.armed'), 'restart cover');
      handlers.power({state:'failed'});
      await frame();
      assert(screenNow().view === 'settings/system', 'restart recovery');
    }
    openPerf(true);
    await frame();
    assert(screenNow().view === 'perf', 'covered settings');
    handlers.open_page({page:'home'});
    await frame();
    assert(screenNow().view === 'main/home', 'voice home');
    node('#vidOv').hidden = false;
    document.body.classList.add('ringing');
    await frame();
    assert(screenNow().view === 'ring' && document.elementFromPoint(350,350).closest('#ring'), 'alarm behind video');
    document.body.classList.remove('ringing');
    await frame();
    assert(screenNow().view === 'vidOv' && !activePanel(), 'resume video');
    report({done:true, results, rewrites, errors:testErrors});
  } catch(e) { report({done:true, error:String(e), results, errors:testErrors}); }
}, {once:true});
"""


PROFILE = r"""
window.profileAgenda = async ({report, wait, assert, node}) => {
  // 控制页面本地时间，固定在当日 10:05，保持系统时钟和正式进程不变。
  const Clock = window.Date;
  const origin = +new Clock(new Clock().setHours(10, 5, 36, 0));
  const offset = origin - Clock.now();
  window.Date = class extends Clock {
    constructor(...args) { super(...(args.length ? args : [Clock.now() + offset])); }
    static now() { return Clock.now() + offset; }
  };
  sb.last = Date.now();
  ui.alarms = {...ui.alarms, items:[{kind:'timer', at:Date.now()/1000+271, label:'倒计时'}]};
  dashTab('plan');
  await wait(7500);
  const panel = node('#dNext'), timer = node('#dTimers [data-left]');
  let replaced=0, digits=0;
  new MutationObserver(ms=>replaced+=ms.length).observe(panel,{childList:true});
  new MutationObserver(ms=>digits+=ms.length).observe(timer,{characterData:true,subtree:true});
  for(const phase of ['steady','minute']){
    await wait(1100);
    replaced=digits=0;
    const before=panel.querySelector('.dp-event small').textContent;
    report({sample:true,phase,second:new Date().getSeconds(),view:screenNow().view});
    await wait(10000);
    const after=panel.querySelector('.dp-event small').textContent;
    report({sampleEnd:true,phase,replaced,digits,before,after,second:new Date().getSeconds(),view:screenNow().view});
    assert(digits>=9 && (phase!=='minute'||before!==after),'stale timer or timeline');
  }
  report({done:true, errors:testErrors});
};
"""


def processes():
    stats = {}
    for path in Path('/proc').glob('[0-9]*/stat'):
        try:
            fields = path.read_text().split()
            if fields[1].startswith('(WebKitWeb') and int(fields[3]) == os.getpid():
                stats[fields[0]] = (int(fields[13]) + int(fields[14]), int(fields[23]))
        except OSError:
            pass
    return stats


def main():
    with urlopen(ORIGIN + '/events', timeout=4) as res:
        res.readline()
        data = json.loads(res.readline()[6:])
    if (data['status']['state'] != 'idle' or data['status'].get('uploading')
            or (data.get('intercom') or {}).get('state') not in (None, 'idle', 'ended')
            or (data.get('door') or {}).get('open') or (data.get('media') or {}).get('playing')
            or data['alarms'].get('ringing') or any(0 < it['at'] - time.time() < 60 for it in data['alarms']['items'])):
        raise SystemExit('设备忙，跳过测试')
    print('installed:', data['version'], flush=True)
    conf = {}
    for line in Path('/etc/thinksmart-kiosk.conf').read_text().splitlines():
        if line.startswith(('GPU=', 'WEBKIT_ENV=')):
            k, v = shlex.split(line)[0].split('=', 1)
            conf[k] = v
    for pair in shlex.split(conf.get('WEBKIT_ENV', '')):
        k, v = pair.split('=', 1)
        os.environ[k] = v
    os.environ.setdefault('WEBKIT_SKIA_CPU_PAINTING_THREADS', '6')
    success, initial, start = False, {}, 0

    def measure(manager, msg):
        nonlocal success, initial, start
        value = json.loads(msg.get_js_value().to_string())
        print(json.dumps(value, ensure_ascii=False), flush=True)
        if value.get('sample'):
            initial, start = processes(), time.monotonic()
        if value.get('sampleEnd'):
            for pid, (ticks, pages) in processes().items():
                if pid in initial:
                    dt = time.monotonic() - start
                    cpu = (ticks - initial[pid][0]) * 100 / os.sysconf('SC_CLK_TCK') / dt
                    print(f'{dt:.1f}s WebKit CPU {cpu:.1f}% RSS {pages * os.sysconf("SC_PAGE_SIZE") / 2**20:.1f} MiB')
        if value.get('done'):
            success = not value.get('error') and not value.get('errors')
            Gtk.main_quit()

    manager = WebKit2.UserContentManager()
    manager.register_script_message_handler('measure')
    manager.connect('script-message-received::measure', measure)
    scripts = [(SHARE / name).read_text() for name in ('keyboard.js', 'tapguard.js')]
    if os.environ.get('TSV_PROFILE') == '1':
        scripts.append(PROFILE)
    for script in scripts + [TEST]:
        manager.add_script(WebKit2.UserScript.new(script, WebKit2.UserContentInjectedFrames.TOP_FRAME,
                                                    WebKit2.UserScriptInjectionTime.START, None, None))
    view = WebKit2.WebView(web_context=WebKit2.WebContext.new_ephemeral(), user_content_manager=manager)
    policy = getattr(WebKit2.HardwareAccelerationPolicy, conf.get('GPU', 'never').upper().replace('-', '_'))
    view.get_settings().set_hardware_acceleration_policy(policy)
    win = Gtk.Window(title='ThinkSmart UI test')
    win.add(view)
    win.fullscreen()
    win.show_all()
    view.load_uri(ORIGIN + '/?demo=idle&still')
    GLib.timeout_add_seconds(42, Gtk.main_quit)
    Gtk.main()
    win.destroy()
    if not success:
        raise SystemExit('界面检查失败或超时')


if __name__ == '__main__':
    main()
