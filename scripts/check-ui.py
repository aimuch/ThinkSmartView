"""设备和后台的离线 UI 回归。开发机安装 Playwright 后运行 python scripts/check-ui.py。"""
import argparse
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'client/web'
ADMIN = ROOT / 'server/main/xiaozhi-server/core/admin/static/index.html'
ORIGIN = 'http://offline.test'


def respond(route):
    path = urlsplit(route.request.url).path
    if path == '/':
        return route.fulfill(path=WEB / 'v2/index.html')
    if path == '/admin':
        return route.fulfill(path=ADMIN)
    if path.startswith('/admin/ui/'):
        file = (ADMIN.parent / path[len('/admin/'):]).resolve()
        if file.parent == ADMIN.parent / 'ui' and file.is_file():
            return route.fulfill(path=file)
    if path.startswith('/static/'):
        file = (WEB / path[8:]).resolve()
        if file.is_relative_to(WEB) and file.is_file():
            return route.fulfill(path=file)
    if path == '/admin/api/replay':
        return route.fulfill(json=replay_fixture())
    # 所有请求都在这里终止，不连接真实设备或网关。
    return route.fulfill(json={
        '/admin/api/state': {'logged_in': True},
        '/admin/api/status': {'checks': [], 'addresses': {'ip': 'localhost', 'ota': '/ota', 'admin': '/admin'}},
        '/admin/api/devices': {'devices': [], 'seen': []},
        '/admin/api/memory': {'settings': {'enabled': False}, 'devices': []},
    }.get(path, {}))


def capture(page, name, folder):
    if folder:
        folder.mkdir(exist_ok=True, parents=True)
        page.screenshot(path=folder / (name + '.png'))


def device(page, folder):
    page.goto(ORIGIN + '/?demo=idle&still')
    page.wait_for_selector('body:not(.booting)')
    page.add_script_tag(path=ROOT / 'system/kiosk/keyboard.js')
    page.add_script_tag(path=ROOT / 'system/kiosk/tapguard.js')
    page.tap('#nextAlarms button')
    page.wait_for_selector('#settings.on [data-pane="alarms"].on')
    page.tap('#setQuery')
    page.wait_for_selector('html.tskb-open')
    page.fill('#setQuery', 'Wi-Fi')
    page.tap('#setMatches button')
    page.wait_for_selector('[data-pane="net"] .set-found')
    page.tap('#setQuery')
    page.fill('#setQuery', '没有这样的功能')
    assert page.locator('#setMatches button').count() == 0
    page.fill('#setQuery', '声音')
    assert '设备音量' in page.locator('#setMatches').inner_text()
    assert '屏幕亮度' not in page.locator('#setMatches').inner_text()
    capture(page, 'settings', folder)
    page.tap('#setCancel')
    page.tap('[data-jump="quietCard"]')
    page.wait_for_selector('#quietCard.set-found')
    page.tap('#settingsClose')
    page.evaluate("""() => {
        ui.looks = {layout:'dashboard', dash_cards:['wx','brief','dev','todo','alarm','scene','media','nums'].map(id=>({id,on:true}))};
        ui.today = {weather:{temp:14,icon:'⛅',text:'多云',place:'上海',air:'良',today:{max:18,min:9,rain:30}}};
        ui.lists = {lists:{购物清单:[{text:'牛奶'},{text:'全麦面包'},{text:'鸡蛋',done:true}],生活:[{text:'给绿萝浇水'}]}};
        ui.media = {playing:{kind:'music', name:'午后小调', artist:'钢琴曲', mode:'loop', index:1, count:8, at:10,
            duration:240, since:Date.now()/1000}};
        ui.broadcast = {items:[{time:'07:30',on:true,days:'workdays',text:'07:30 工作日：天气、闹钟和提醒'}]};
        ui.tasks = {tasks:[{days:'once',time:'18:30',prompt:'提醒我取快递'}]};
        ui.status.sleep = {enabled:true,start:'22:00',end:'07:00'};
        ui.alarms.items.find(v=>v.kind==='alarm').label = '散步';
        dashRender();
    }""")
    capture(page, 'home', folder)
    assert page.evaluate("""() => {
        const el = $('dMedia').querySelector('[data-mact]');
        ui.media.playing.since -= 5;
        dashRender();
        return el && el.isConnected;
    }""")
    page.tap('#dAlarm [data-missed]')
    page.wait_for_selector('#missedSettings.set-found')
    page.tap('#ackMissed')
    page.wait_for_selector('#missedSettings', state='hidden')
    page.tap('#settingsClose')
    page.tap('[data-brief="plan"]')
    page.wait_for_selector('#dCal [data-day]')
    capture(page, 'plan', folder)
    assert page.evaluate("""() => {
        const el = $('dTimers').querySelector('[data-timer]'), other = $('dMedia').firstElementChild;
        $('dTimers').querySelector('[data-left]').textContent = '0:00';
        const date = $('dCal').querySelector('[data-day]:not(:disabled)');
        const progress = $('dMedia').querySelector('[data-mu] i'), last = progress.style.transform;
        ui.media.playing.since -= 15;
        refreshClocks();
        if (!last || progress.style.transform !== last) return false;
        date.click();
        return date.isConnected && date.getAttribute('aria-pressed') === 'true' &&
          el.isConnected && other.isConnected && $('dTimers').querySelector('[data-left]').textContent !== '0:00';
    }""")
    assert page.evaluate('''() => {
        const bar = document.querySelector('#dMedia [data-mu] i'), old = bar.style.transform;
        dashTab('home');
        const changed = bar.style.transform !== old;
        dashTab('plan');
        const timer = document.querySelector('#dTimers [data-left]');
        setCountdown(timer, '1234:56:00');
        const fits = timer.scrollWidth <= timer.clientWidth;
        refreshClocks();
        return changed && fits;
    }''')
    # 同一日程跨分钟只改文字。保留日期、焦点、滚动位置，跨过到期点才换列表。
    assert page.evaluate("""() => {
      const Real = Date, base = +new Real(2026,11,31,10,5,55);
      const saved = {...ui};
      let now = base;
      try {
        window.Date = class extends Real {
          constructor(...args) { super(...(args.length ? args : [now])); }
          static now() { return now; }
        };
        ui.alarms = {synced:true,items:[]};
        ui.tasks = {tasks:[{days:'daily', time:'10:30', prompt:'测试日程'}]};
        ui.broadcast = {}; ui.kids = null; ui.status = {};
        dashRender();
        const row = document.querySelector('#dNext .dp-event');
        const link = document.querySelector('#dNext [data-schedule]');
        link.focus();
        if (!row.textContent.includes('25 分钟')) return false;
        now += 10000; dashRender();
        if (!row.isConnected || !row.textContent.includes('24 分钟') || document.activeElement !== link) return false;
        now = +new Real(2026,11,31,10,30); dashRender();
        return !row.isConnected && $('dNext').textContent.includes('明天');
      } finally {
        window.Date = Real; Object.assign(ui, saved); dashRender();
      }
    }""")
    page.tap('#dCal [data-month="1"]')
    page.wait_for_selector('#dCal [data-month="0"]')
    page.tap('#dNext [data-month="0"]')
    page.tap('#dNext [data-schedule]')
    page.wait_for_selector('#settings.on [data-pane="alarms"].on')
    page.tap('#settingsClose')
    page.set_viewport_size({'width': 800, 'height': 1280})
    page.evaluate("document.body.dataset.theme='lavender'")
    page.wait_for_selector('#dNext .dc-h')
    assert page.evaluate("$('dCal').scrollWidth <= $('dCal').clientWidth")
    capture(page, 'portrait', folder)
    # 语音跳转、弹层优先级和轮询撤销都走真实事件。用未完成的请求模拟慢网。
    page.evaluate("""() => {
      window.loads = [];
      pollPanel('settings/system', 10, signal => new Promise(() => loads.push(signal)));
      handlers.open_page({page:'settings.system'});
    }""")
    page.wait_for_function("loads.length === 1")
    page.tap('#setQuery')
    page.fill('#setQuery', '声音')
    page.wait_for_function("screenNow().view === 'settings/search' && loads[0].aborted")
    page.evaluate("handlers.open_page({page:'settings.system'})")
    page.wait_for_function("screenNow().view === 'settings/system' && loads.length === 2")
    assert not page.input_value('#setQuery')
    page.evaluate("openPerf(true)")
    page.wait_for_function("screenNow().view === 'perf' && loads[1].aborted")
    page.evaluate("openPerf(false)")
    page.wait_for_function("loads.length === 3")
    page.evaluate("document.body.classList.add('screen-dark')")
    page.wait_for_function("!screenNow().visible && loads[2].aborted")
    page.evaluate("document.body.classList.remove('screen-dark')")
    page.wait_for_function("loads.length === 4")
    page.evaluate("handlers.open_page({page:'home'})")
    page.wait_for_function("screenNow().view === 'main/home' && loads[3].aborted")
    page.evaluate("$('vidOv').hidden = false")
    page.wait_for_function("screenNow().view === 'vidOv' && !!standbyBusy() && !activePanel()")
    page.evaluate("document.body.classList.add('ringing')")
    page.wait_for_function("screenNow().view === 'ring' && !!document.elementFromPoint(350,350).closest('#ring')")
    page.evaluate("document.body.classList.remove('ringing')")
    page.wait_for_function("screenNow().view === 'vidOv'")
    page.goto(ORIGIN + '/?demo=idle&upd=both&still')
    page.wait_for_selector('#settings.on .set-pane.on[data-pane="system"]')
    # 仅演示页，切换关机/重启必须分别确认，收到失败事件释放遮罩。
    assert page.evaluate("DEMO !== null")
    page.tap('#powerBtn')
    page.wait_for_selector('#powerBtn.armed')
    page.tap('#rebootBtn')
    page.wait_for_selector('#rebootBtn.armed')
    assert page.locator('#powerBtn').inner_text() == '关机'
    page.evaluate("handlers.power({state:'reboot'})")
    page.wait_for_function("screenNow().view === 'powerOff' && !$('rebootBtn').classList.contains('armed')")
    assert '正在重启' in page.locator('#powerOff').inner_text()
    page.evaluate("handlers.power({state:'failed'})")
    page.wait_for_function("screenNow().view === 'settings/system'")
    # 已关闭或已替换的 SSE 消息、心跳、错误不能修改新页面。
    assert page.evaluate("""() => {
      const original = window.EventSource;
      let received = [];
      handlers.check_stream = x => received.push(x);
      window.EventSource = class extends EventTarget {
        static CLOSED = 2;
        close() { this.readyState = 2; }
        send(value) { this.dispatchEvent(new MessageEvent('check_stream',{data:JSON.stringify(value)})); }
      };
      try {
        connectEvents();
        const old = streamState.source;
        old.send(1);
        old.onerror();
        if (streamState.phase !== 'connecting' || streamState.retry) return false;
        old.close(); old.onerror(); old.send(2);
        const timer = streamState.retry;
        old.onerror();
        if (!timer || streamState.retry !== timer || streamState.phase !== 'backoff') return false;
        connectEvents();
        old.send(3); old.dispatchEvent(new Event('ping')); old.onerror();
        if (streamState.retry || streamState.phase !== 'connecting') return false;
        streamState.source.send(4);
        return streamState.phase === 'open' && received.join() === '1,4';
      } finally {
        clearTimeout(streamState.retry);
        streamState.source = null;
        window.EventSource = original;
        delete handlers.check_stream;
      }
    }""")


def screen_reports(page, folder):
    # 精确推进上报和重试，模拟上一次 HTTP 失败与下一次页面变化交错。
    page.set_content('<body data-dash="home"><div id="wkTabs"></div><div id="ring"></div></body>')
    page.evaluate("""() => {
      window.$ = id => document.getElementById(id);
      window.DEMO = null;
      const timers = new Map();
      let id = 0;
      window.setTimeout = (fn, delay) => { timers.set(++id, {fn,delay}); return id; };
      window.clearTimeout = key => timers.delete(key);
      window.fire = delay => {
        const matches = [...timers].filter(([,t]) => t.delay === delay);
        if (matches.length !== 1) throw Error('expected a single ' + delay + ' ms timeout');
        const [key, t] = matches[0];
        timers.delete(key);
        return t.fn();
      };
      window.hasRetry = () => [...timers.values()].some(t => t.delay === 1000);
      window.reports = [];
      window.fetch = (url, opts) => new Promise(resolve => {
        if (url !== '/api/page-state') throw Error(url);
        reports.push({...JSON.parse(opts.body), fail: () => resolve({status:503})});
      });
    }""")
    page.add_script_tag(path=str(WEB / 'v2/screen.js'))
    assert page.evaluate("""async () => {
      reportScreen('A');
      const first = fire(60);
      document.body.classList.add('ringing');
      await Promise.resolve();
      reports[0].fail();
      await first;
      if (hasRetry()) return false;
      const second = fire(60);
      if (reports[1].view !== 'ring' || reports[1].seq !== 2) return false;
      reportScreen('B');
      reports[1].fail();
      await second;
      if (hasRetry()) return false;
      const current = fire(60);
      reports[2].fail();
      await current;
      const retry = fire(1000);
      reports[3].fail();
      await retry;
      return !hasRetry() && reports.map(r => r.stream + r.seq).join() === 'A1,A2,B1,B2';
    }""")


def replay_fixture():
    now = 1797220800
    start = now // 3600 * 3600 - 167 * 3600
    data = {'now': now + 1800, 'devices': {'a': {'name': '书房', 'state': 'idle', 'version': '0.1.742'},
                                           'b': {'name': '客厅', 'state': 'talking', 'version': '0.1.742'}},
            'events': [], 'hours': [], 'turns': [], 'billing': True}
    for i in range(168):
        t = start + i * 3600
        n = [4, 2, 0, 0, 1, 0, 4, 7, 12, 8, 3, 6, 9, 12, 3, 4, 5, 9, 14, 7, 5, 8, 12, 7][i % 24]
        data['hours'].append(dict(t=t, asr=[n, 0], tts=[n, 0], llm=[n, int(i == 161)], ext=[0, 0], seen=['a','b']))
        for j in range(n):
            data['turns'].append([t + 63 + j*211,'a' if j%2 else 'b', 320+40*j, 110+j*8,
                                  1740-j*154 if j%5 else None, 420-j*16, j==3])
    for i, kind in enumerate(('start','online','update','offline','error','ok','online')):
        data['events'].append({'kind':kind,'device':'b' if i in (1,2,3,6) else '',
                               't':start+(157+i)*3600+75*(i+1)})
    return data


def replay(page, folder):
    fixture = replay_fixture()
    page.route('**/admin/api/devices', lambda r: r.fulfill(json={
        'now':fixture['now'], 'seen':[dict(d, device_id=k, last_seen=fixture['now']-4) for k,d in fixture['devices'].items()],
        'devices':[]}))
    page.goto(ORIGIN + '/admin#replay')
    page.wait_for_selector('.rp-turn')
    assert page.locator('#rp-focus[data-symbol=devices]').count() == 1
    assert page.locator('#rp-mode[data-symbol=bars]').count() == 1
    assert page.locator('#rp-bars i').count() == 24
    page.set_viewport_size({'width': 1280, 'height': 1120})
    capture(page, 'replay', folder)
    page.hover('#rp-range')
    page.wait_for_selector('#rp-hint:visible')
    page.click('#rp-range')
    page.wait_for_selector('#rp-bars .chosen')
    assert page.locator('#rp-range').input_value() in ('11', '12')
    page.click('#rp-all')
    page.click('[data-span="168"]')
    assert page.locator('#rp-bars i').count() == 168
    page.click('#rp-issue')
    page.wait_for_selector('#rp-bars .chosen')
    assert page.locator('#rp-range').input_value() == '161'
    page.focus('#rp-range')
    page.keyboard.press('ArrowLeft')
    page.wait_for_function("document.querySelector('#rp-range').value==='160' && document.querySelector('#rp-bars').children[160].classList.contains('chosen')")
    page.click('#rp-all')
    page.click('[data-device="a"]')
    assert page.locator('.rp-node[data-device]').count() == 1
    page.select_option('#rp-mode','slow')
    page.locator('.rp-turn').first.click()
    page.wait_for_selector('.rp-detail')
    assert '书房' in page.locator('.rp-detail').inner_text()
    page.click('[data-service="llm"]')
    assert page.locator('.rp-top footer a').get_attribute('href') == '#llm'
    page.evaluate("saveUi({theme:'dark'})")
    page.set_viewport_size({'width': 390, 'height': 1340})
    page.evaluate("scrollTo(0,0)")
    capture(page, 'replay-mobile', folder)
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.click('#rp-refresh')
    page.wait_for_selector('#rp-refresh:enabled')
    assert page.locator('#rp-focus').input_value() == 'a'
    page.route('**/admin/api/replay', lambda route: route.fulfill(json={'ok':False,'error':'读取失败'},status=503))
    page.click('#rp-refresh')
    page.wait_for_function("document.querySelector('#rp-message').textContent.includes('保留')")
    assert page.locator('.rp-turn').count() > 0


def fleet(page, folder):
    import time
    rows = [dict(device_id='view-12345', name='客厅', state='idle', version='0.1.743', ready=True, history_key='a'*16),
            dict(device_id='view-67890', name='书房', state='idle', version='0.1.743', ready=True,
                 update=dict(client='0.1.745', system='')),
            dict(device_id='view-10001', name='卧室', state='offline', version='0.1.735', ready=False)]
    for x in rows:
        x['last_seen'] = int(time.time()) - (10800 if x['state']=='offline' else 4)
    settings = {'devices': rows, 'global': dict(model='小麦', voice='晓晓', plugins=[]),
                'options': dict(models=[], tts=[], personas=[], plugins=[])}
    health = [dict(device_id=r['device_id'], at=int(time.time()), cpu=21+i*3, mem=58-i*8, temp=48+i*2,
                   hub_ms=8+i*4, system='0.2.32', wifi=dict(ssid='家庭网络', signal=-56), state='idle',
                   view=dict(view='main/home'), uptime=94860, client_uptime=600) for i,r in enumerate(rows[:2])]
    requests = []

    def control(route):
        if route.request.method == 'GET':
            return route.fulfill(json={'devices':rows})
        body = route.request.post_data_json
        requests.append(body)
        if body.get('prepare'):
            return route.fulfill(json={'token':'short-lived', 'expires':25})
        return route.fulfill(json={'job':dict(action=body['action'],state='queued',message='等待设备领取')})

    page.route('**/admin/api/device-settings', lambda r: r.fulfill(json=settings))
    page.route('**/admin/api/device-actions', control)
    activity = {'start':int(time.time()//3600-23)*3600,'seen':{'view-12345':list(range(24)),
        'view-67890':[i for i in range(24) if i!=8], 'view-10001':list(range(13))}}
    page.route('**/admin/api/device-health', lambda r: r.fulfill(json={'devices':health,'activity':activity}))
    page.route('**/admin/api/wake-arbiter', lambda r:r.fulfill(json=dict(enabled=True, windows=[1,2], window=1, history=[])))
    page.goto(ORIGIN + '/admin#devices')
    page.wait_for_selector('#fm-detail [data-act="reboot"]')
    page.set_viewport_size({'width': 1340,'height':975})
    capture(page,'devices',folder)
    assert page.locator('#page h1[data-symbol=devices]').count()==1
    assert page.locator('.fm-history a').count()==72
    assert page.locator('.fm-history a').first.get_attribute('href').startswith('#replay/device-'+'a'*16+'/')
    page.click('#width-btn')
    page.click('[data-w=fixed]')
    page.set_viewport_size({'width': 1750,'height':950})
    assert page.locator('#page').bounding_box()['width']==1080
    page.reload()
    page.wait_for_selector('#fm-detail [data-act]')
    assert page.locator('#page').bounding_box()['width']==1080
    page.click('#width-btn')
    page.click('[data-w=fluid]')
    assert page.locator('#page').bounding_box()['width']>1440
    page.click('[data-filter=offline]')
    assert page.locator('[data-act=shutdown]').is_disabled()
    page.click('[data-filter=all]')
    rows[0]['restarted'] = health[0]['at']+1
    page.click('#fm-refresh')
    page.click('[data-dev="view-12345"]')
    page.get_by_text('等待重启后的首次上报').wait_for()
    assert '48°C' not in page.locator('#fm-detail').inner_text()
    health[0]['at'] += 2
    page.click('#fm-refresh')
    page.get_by_text('48°C').wait_for()
    page.fill('#fm-search','书房')
    assert page.locator('[data-dev]').count()==1
    page.click('[data-act=shutdown]')
    page.wait_for_selector('.power-dialog[open]')
    assert '书房' in page.locator('#power-heading').inner_text()
    page.keyboard.press('Escape')
    assert all(x.get('prepare') for x in requests)
    page.fill('#fm-search','')
    page.click('[data-dev="view-12345"]')
    page.click('[data-view=wake]')
    page.wait_for_selector('#wa-on')
    page.click('[data-view=fleet]')
    page.set_viewport_size({'width':390,'height':844})
    page.evaluate("saveUi({theme:'dark'})")
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    assert page.locator('#top-title').inner_text() == '设备'
    if folder:
        page.screenshot(path=folder/'devices-mobile.png', full_page=True)
    page.tap('[data-act=reboot]')
    page.wait_for_selector('.power-dialog [value=yes]:enabled')
    capture(page,'confirm-reboot',folder)
    page.tap('.power-dialog [value=yes]')
    page.wait_for_selector('.fm-result.wait')
    assert requests[-1]=={'device':'view-12345','action':'reboot','token':'short-lived'}
    assert page.locator('[data-act=shutdown]').is_disabled()
    page.tap('[data-dev="view-67890"]')
    assert page.locator('.fm-result').count()==0
    page.tap('[data-act=install]')                            # 设备报了可装的版本才有这个按钮
    page.wait_for_selector('.power-dialog.go [value=yes]:enabled')
    assert '客户端 0.1.745' in page.locator('.power-dialog').inner_text()
    capture(page,'confirm-install',folder)
    page.keyboard.press('Escape')
    page.wait_for_selector('.power-dialog', state='detached')
    assert requests[-1]=={'device':'view-67890','action':'install','prepare':True}
    page.tap('[data-act=locate]')
    page.wait_for_selector('.fm-result.wait')
    assert requests[-1]=={'device':'view-67890','action':'locate'}


def admin(page, folder):
    page.goto(ORIGIN + '/admin')
    page.wait_for_selector('#devices')
    page.keyboard.press('Control+k')
    page.fill('#ps-query', '音色')
    assert page.locator('#ps-list [role=option]').count() == 2
    page.keyboard.press('ArrowDown')
    assert page.locator('#ps-list [aria-selected=true] b').inner_text() == '语音合成'
    page.keyboard.press('Escape')
    page.evaluate("saveUi({hidden:['backup']})")
    page.click('#find-page')
    page.fill('#ps-query', '备份')
    assert page.locator('#ps-list [role=option]').count() == 0
    page.fill('#ps-query', '')
    capture(page, 'admin', folder)
    page.fill('#ps-query', '聊天记录')
    page.evaluate('page.dirty = () => true')
    page.keyboard.press('Enter')
    page.wait_for_selector('.ask[open]')                       # 没保存就离开：先问，光标在「取消」上
    assert page.evaluate("document.activeElement.hasAttribute('data-no')")
    page.keyboard.press('Enter')
    page.wait_for_selector('.ask[open]', state='detached')
    assert page.evaluate('page.name') == 'status'
    page.evaluate('page.dirty = null')
    # 命令面板里的操作；提示叠着放，能关
    page.keyboard.press('Control+k')
    page.fill('#ps-query', '深色')
    page.keyboard.press('Enter')
    page.wait_for_selector('#toast .toast')
    assert page.evaluate("document.documentElement.dataset.theme") == 'dark'
    page.evaluate("toast('连不上', true)")
    assert page.locator('#toast .toast:not(.out)').count() == 2
    page.click('#toast .toast.err button')
    page.wait_for_selector('#toast .toast.err', state='detached')
    page.set_viewport_size({'width': 390, 'height': 844})
    page.evaluate("saveUi({theme:'dark'})")
    # 手机菜单：侧滑出来，Esc 收起，焦点回到按钮
    page.locator('#nav [data-page=media]').wait_for(state='hidden')
    page.tap('#menu-btn')
    page.locator('#nav [data-page=status]').wait_for()
    assert page.get_attribute('#menu-btn', 'aria-expanded') == 'true'
    page.keyboard.press('Escape')
    page.locator('#nav [data-page=status]').wait_for(state='hidden')
    assert page.evaluate("document.activeElement.id") == 'menu-btn'
    page.tap('#find-page')
    page.fill('#ps-query', '聊天记录')
    page.tap('#ps-list [role=option]')
    page.wait_for_url('**/admin#memory')
    page.wait_for_selector('#mem-list')
    assert page.locator('#page .banner.err').count() == 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', choices=['chromium', 'webkit'], default='chromium')
    parser.add_argument('--executable')
    parser.add_argument('--screenshots', type=Path)
    args = parser.parse_args()
    with sync_playwright() as pw:
        browser = getattr(pw, args.engine).launch(executable_path=args.executable)
        for scenario in (device, screen_reports, admin, replay, fleet):
            page = browser.new_page(viewport={'width': 1280, 'height': 800}, has_touch=True, timezone_id='Asia/Shanghai')
            page.set_default_timeout(5000)
            errors = []
            page.on('pageerror', lambda err: errors.append(str(err)))
            page.route('**/*', respond)
            scenario(page, args.screenshots)
            assert not errors, errors
            page.close()
            print(args.engine, scenario.__name__, 'OK')
        browser.close()
