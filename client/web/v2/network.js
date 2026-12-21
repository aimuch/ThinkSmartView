// The device's address, read each time the sheet opens (it can change with the WiFi)
async function renderIp() {
  let ip = DEMO !== null ? '192.168.1.23' : null, admin = null;
  if (DEMO === null) {
    try { ({ ip, admin } = await (await fetch('/api/network')).json()); } catch (e) { ip = null; }
  }
  $('ipNum').textContent = ip || '未联网';
  // 网关后台在网关那台电脑上（地址由网关告诉设备），不是这台设备的 IP
  $('ipSub').textContent = !ip ? '连上 WiFi 后这里显示设备的地址'
    : admin ? `网关后台：在同一网络的电脑上打开 ${admin}` : '网关后台的地址在网关连上后显示';
}

/* ---- settings: WiFi (the kiosk shell scans and joins: thinksmart-kiosk.py, the same code as its welcome page) ---- */
// The shell answers the client's page only on the device's own screen (127.0.0.1); window.thinksmartShell
// says it can. An older shell can't: the card then only says so.
const shell = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.thinksmart;
const shellWifi = !!(shell && window.thinksmartShell && window.thinksmartShell.wifi);
const shellCalls = {};
let shellSeq = 0;
// The shell answers every command (a connect takes at most ~60 s: three short nmcli calls, a
// watched activation of at most 50 s, the cleanup); an older shell (the 20261101 image) doesn't when
// nmcli hangs. Waiting for ever would keep the Wi-Fi panel busy: after this, it counts as failed.
const SHELL_TIMEOUT = 90000;
function shellCall(cmd, args) {
  return new Promise(resolve => {
    const id = ++shellSeq;
    shellCalls[id] = resolve;
    setTimeout(() => window.thinksmartReply({ id, ok: false, reason: 'noreply' }), SHELL_TIMEOUT);
    const msg = Object.assign({ id, cmd }, args || {});
    if (shellWifi) shell.postMessage(JSON.stringify(msg));
    else wifiMock(msg);
  });
}
window.thinksmartReply = function (r) {
  const done = shellCalls[r.id];
  delete shellCalls[r.id];
  if (done) done(r);
};
// outside the kiosk (a desktop browser, ?demo): pretend to be a device; password "wrongpass" fails
function wifiMock(m) {
  const reply = (r, ms) => setTimeout(() => window.thinksmartReply(Object.assign({ id: m.id }, r)), ms);
  if (DEMO === null) return reply({ ok: false, reason: 'noshell' }, 0);
  if (m.cmd === 'wifi_status') reply({ ok: true, ssid: 'Home_5G', signal: 82 }, 100);
  else if (m.cmd === 'scan') reply({ ok: true, networks: [
    { ssid: 'Home_5G', signal: 82, secure: true, active: true, saved: true },
    { ssid: 'Home', signal: 70, secure: true, saved: true },
    { ssid: '客厅的 WiFi', signal: 54, secure: true },
    { ssid: 'Guest', signal: 40, secure: false },
    { ssid: 'TP-LINK_8A2C', signal: 22, secure: true },
  ] }, 700);
  else if (m.cmd === 'connect') {
    ['scan', 'join', 'auth', 'ip'].forEach((s, i) => setTimeout(() => window.thinksmartProgress({ id: m.id, stage: s }), 300 + i * 400));
    reply(m.password === 'wrongpass' ? { ok: false, reason: 'password' } : { ok: true }, 2000);
  } else reply({ ok: true }, 200);
}

const WIFI_REASONS = {
  password: '密码不对，请再试一次',
  notfound: '找不到这个网络，可能离得太远或名称有误',
  timeout: '连接超时，请靠近路由器后再试',
  noreply: '设备没有回应，请过一会儿再看看网络状态',
};
const WIFI_STAGES = { scan: '正在搜索网络…', join: '正在连接路由器…', auth: '正在验证密码…', ip: '密码正确，正在获取网络地址…' };
const wifi = { nets: [], target: null, ssid: '', pw: '', showPw: false, busy: false, connectId: null };
const signalText = s => s > 75 ? '信号很好' : s > 50 ? '信号良好' : s > 25 ? '信号一般' : '信号较弱';

async function renderWifiCard() {
  if (!shellWifi && DEMO === null) {
    $('wifiSub').textContent = '这台设备的系统层版本较旧，不能在这里切换 WiFi。在上面的「软件更新」里更新系统层后就可以。';
    $('wifiBtn').hidden = true;
    return;
  }
  const r = await shellCall('wifi_status');
  $('wifiSub').textContent = !r.ok ? '读不到 WiFi 状态' : r.ssid ? `已连接 ${r.ssid} · ${signalText(r.signal)}` : '没有连接 WiFi';
}
function openWifi() {
  $('wifi').classList.add('on');
  wifiList();
  wifiScan();
}
function closeWifi() {
  if (wifi.busy) return;   // a connection attempt is on: it rolls back by itself if it fails
  if (document.activeElement) document.activeElement.blur();
  $('wifi').classList.remove('on');
  renderWifiCard();
  renderIp();
}
function wifiPane(id) {
  for (const p of document.querySelectorAll('.w-pane')) p.classList.toggle('on', p.id === id);
}
function wifiList() {
  if (document.activeElement) document.activeElement.blur();
  wifiPane('wList');
  renderNets();
}
async function wifiScan() {
  $('wScan').classList.add('spin');
  if (!wifi.nets.length) $('wNets').innerHTML = '<div class="w-empty">正在搜索附近的 WiFi…</div>';
  const r = await shellCall('scan');
  $('wScan').classList.remove('spin');
  wifi.nets = r.ok ? r.networks : [];
  renderNets(r.ok ? '' : '搜索失败，点右上角刷新再试');
}
function bars(signal) {
  const lit = signal > 75 ? 4 : signal > 50 ? 3 : signal > 25 ? 2 : 1;
  return '<span class="bars">' + [1, 2, 3, 4].map(i => `<i class="${i <= lit ? 'lit' : ''}"></i>`).join('') + '</span>';
}
const LOCK = '<svg class="w-lock" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#b6c0e2" stroke-width="2"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>';
function renderNets(error) {
  const box = $('wNets');
  if (error || !wifi.nets.length) {
    box.innerHTML = `<div class="w-empty">${esc(error || '附近没有搜到 WiFi')}</div>`;
    return;
  }
  box.innerHTML = wifi.nets.map((n, i) =>
    `<button class="w-net${n.active ? ' cur' : ''}" data-i="${i}">${bars(n.signal)}<span class="name">${esc(n.ssid)}</span>` +
    (n.active ? '<span class="meta">已连接</span>' : n.saved ? '<span class="meta saved">已保存</span>' : '') +
    (n.secure ? LOCK : '') + '</button>').join('');
}
$('wNets').addEventListener('click', e => {
  const b = e.target.closest('.w-net');
  if (b) wifiJoin(wifi.nets[Number(b.dataset.i)], false);
});

// mode: 'type' (enter a password), 'saved' (a saved network: connect or forget), 'info' (the one
// connected: forget). Saved networks wait for a tap on 连接 so 忘记 stays reachable.
function wifiJoin(net, hidden) {
  wifi.target = { ssid: net ? net.ssid : '', secure: net ? net.secure : true, hidden, saved: !!(net && net.saved),
                  mode: net && net.active ? 'info' : net && net.saved ? 'saved' : 'type' };
  wifi.ssid = wifi.target.ssid;
  wifi.pw = '';
  wifi.showPw = false;
  const t = wifi.target, q = net ? signalText(net.signal) : '';
  $('wJoinTitle').textContent = hidden ? '添加隐藏网络' : t.ssid;
  $('wJoinHint').textContent = hidden ? '输入网络名称和密码（没有密码就留空），然后点键盘上的「连接」'
    : t.mode === 'info' ? '已连接 · ' + q
    : t.mode === 'saved' ? '已保存的网络 · ' + q + '，点「连接」用保存的密码连接'
    : t.secure ? '加密网络 · ' + q + '，输入密码后点键盘上的「连接」' : '开放网络 · ' + q;
  wifiMsg('');
  wifiPane('wJoin');
  renderJoin();
  if (t.mode === 'type' && !t.secure && !hidden) wifiConnect();   // open network: nothing to type
  else wifiFocus();
}
const typing = () => wifi.target.mode === 'type';
// the system keyboard (injected by the kiosk shell) comes up with the focused field
function wifiFocus() {
  if (!typing() || wifi.busy) return;
  const t = wifi.target;
  const el = t.hidden && !wifi.ssid ? $('wSsid') : t.secure ? $('wPw') : $('wSsid');
  setTimeout(() => el.focus(), 50);
}
function canConnect() {
  const t = wifi.target;
  // a hidden network may be open: an empty password is allowed there, 1-7 characters never are
  const pwOk = t.hidden ? (wifi.pw.length === 0 || wifi.pw.length >= 8) : (!t.secure || wifi.pw.length >= 8);
  return !wifi.busy && (!t.hidden || wifi.ssid.length > 0) && pwOk;
}
function renderJoin() {
  const t = wifi.target;
  if ($('wSsid').value !== wifi.ssid) $('wSsid').value = wifi.ssid;
  if ($('wPw').value !== wifi.pw) $('wPw').value = wifi.pw;
  $('wPw').type = wifi.showPw ? 'text' : 'password';
  $('wPw').placeholder = t.hidden ? '没有密码就留空' : '至少 8 位';
  $('wSsid').disabled = $('wPw').disabled = wifi.busy;
  $('wEye').textContent = wifi.showPw ? '隐藏' : '显示';
  $('wFieldSsid').style.display = typing() && t.hidden ? '' : 'none';
  $('wFieldPw').style.display = typing() && t.secure ? '' : 'none';
  $('wForget').hidden = !(t.saved || t.mode === 'info');
  $('wJoinBtn').hidden = t.mode !== 'saved';
  $('wJoinBtn').disabled = $('wForget').disabled = wifi.busy;
}
function wifiMsg(text, kind) {
  $('wMsg').className = 'w-msg' + (kind ? ' ' + kind : '');
  $('wMsg').innerHTML = (kind === 'wait' ? '<span class="w-spin"></span>' : '') + esc(text);
}
async function wifiConnect() {
  const t = wifi.target;
  if (t.mode !== 'saved' && !canConnect()) return;
  wifi.busy = true;
  renderJoin();
  const usingSaved = t.mode === 'saved';
  wifiMsg(usingSaved ? `正在用已保存的密码连接 ${wifi.ssid}…` : `正在连接 ${wifi.ssid}…`, 'wait');
  wifi.connectId = shellSeq + 1;   // the id shellCall() is about to use: progress reports carry it
  const r = await shellCall('connect', { ssid: wifi.ssid, password: usingSaved || !t.secure ? '' : wifi.pw, hidden: !!t.hidden });
  wifi.connectId = null;
  wifi.busy = false;
  if (r.ok) {
    t.mode = 'info';
    t.saved = true;
    wifiMsg(`已连接 ${wifi.ssid}`, 'ok');
    renderJoin();
    setTimeout(() => { if (!wifi.busy && $('wJoin').classList.contains('on')) { wifiList(); wifiScan(); } }, 1500);
    return;
  }
  // whatever went wrong (the shell already went back to the previous network), let the user type a password next
  if (t.secure) t.mode = 'type';
  if (r.reason === 'password') wifi.pw = '';
  wifiMsg(usingSaved && r.reason === 'password' ? '保存的密码已失效，请重新输入'
    : WIFI_REASONS[r.reason] || ('连接失败' + (r.detail ? '：' + r.detail : '')) + '，已连回原来的网络', 'bad');
  renderJoin();
  wifiFocus();
}
window.thinksmartProgress = function (p) {
  if (wifi.busy && p.id === wifi.connectId && WIFI_STAGES[p.stage]) wifiMsg(WIFI_STAGES[p.stage], 'wait');
};
async function wifiForget() {
  if (wifi.busy) return;
  const ssid = wifi.target.ssid;
  wifi.busy = true;
  wifiMsg(`正在忘记 ${ssid}…`, 'wait');
  renderJoin();
  const r = await shellCall('forget', { ssid });
  wifi.busy = false;
  if (!r.ok) {
    wifiMsg(`没能忘记 ${ssid}，请再试一次`, 'bad');
    return renderJoin();
  }
  wifi.target.saved = false;
  wifiMsg(`已忘记 ${ssid}，下次连接需要重新输入密码`, 'ok');
  renderJoin();
  wifi.nets = wifi.nets.map(n => n.ssid === ssid ? Object.assign({}, n, { saved: false }) : n);
  setTimeout(() => { if (!wifi.busy) { wifiList(); wifiScan(); } }, 1400);
}
$('wifiBtn').addEventListener('click', openWifi);
$('wClose').addEventListener('click', closeWifi);
$('wScan').addEventListener('click', wifiScan);
$('wHidden').addEventListener('click', () => wifiJoin(null, true));
$('wBack').addEventListener('click', () => { if (!wifi.busy) wifiList(); });
$('wForget').addEventListener('click', wifiForget);
$('wJoinBtn').addEventListener('click', wifiConnect);
// On pointerdown, not click: cancelling a touch's pointerdown (to keep the field focused and the system
// keyboard up) makes WebKitGTK send no click at all, so a click handler never ran on the device's screen
// (a mouse in a desktop browser still clicks). The on-screen keyboard's keys work the same way.
$('wEye').addEventListener('pointerdown', e => { e.preventDefault(); wifi.showPw = !wifi.showPw; renderJoin(); });
$('wSsid').addEventListener('input', () => { wifi.ssid = $('wSsid').value; });
$('wPw').addEventListener('input', () => { wifi.pw = $('wPw').value; });
$('wSsid').addEventListener('keydown', e => {
  if (e.key !== 'Enter') return;
  e.preventDefault();   // keep the keyboard up: on to the password
  if (wifi.target.secure) $('wPw').focus();
});
$('wPw').addEventListener('keydown', e => {
  if (e.key !== 'Enter') return;
  if (!canConnect()) { e.preventDefault(); return; }   // keep typing
  wifiConnect();
});

/* ---- settings: Bluetooth speaker (bt.py; pairing only in the 3-minute "add a phone" window) ---- */
function btPlaying(d) {
  const song = [d.title, d.artist].filter(Boolean).join(' · ');
  return song || '正在播放';
}
function renderBluetooth() {
  const b = ui.bluetooth;
  const on = !!(b && b.available && b.enabled);
  const live = b && b.enabled && (b.devices || []).find(d => d.streaming);
  document.body.classList.toggle('bt-playing', !!live);
  $('btChipText').textContent = live ? `${live.name} · ${btPlaying(live)}` : '';
  if (!b) return;
  $('btSwitch').setAttribute('aria-checked', String(on));
  $('btSwitch').disabled = !b.available;
  $('btCard').classList.toggle('off', !on);
  $('btName').textContent = on && b.name ? `手机上显示为「${b.name}」` : '';
  let note;
  if (!b.available) note = '找不到蓝牙，或者蓝牙服务没有运行。';
  else if (!b.enabled) note = '打开后，手机可以把这台设备当蓝牙音箱放歌。';
  else if (b.window) note = `正在等手机连接（还剩 ${b.window} 秒）：在手机的蓝牙设置里点「${b.name}」，配对不用输密码。`;
  else note = '连过的手机在蓝牙设置里点一下就能再连上。放歌时说话或闹钟响，歌声会自动变小或暂停。';
  if (on && b.direct) note += ' 注意：系统层版本较旧，手机的声音没经过客户端，放歌时很难唤醒。';
  $('btNote').textContent = note;
  const phones = b.devices || [];
  $('btList').innerHTML = phones.length ? phones.map(d =>
    `<div class="al phone${d.streaming ? ' live' : ''}"><i>手机</i><div class="al-text"><b>${esc(d.name)}</b>` +
    `<span${d.streaming ? ' class="live"' : ''}>${d.streaming ? esc(btPlaying(d)) : d.connected ? '已连接' : '已配对，没连着'}</span></div>` +
    (btIsArmed(d.address) ? `<button class="al-del armed" data-addr="${esc(d.address)}">确认忘记</button></div>`
                          : `<button class="al-del" data-addr="${esc(d.address)}">忘记</button></div>`)).join('')
    : '<div class="alarm-empty">还没有连过的手机</div>';
  $('btAdd').classList.toggle('on', !!b.window);
  $('btAdd').textContent = b.window ? `停止等待（${b.window} 秒）` : '＋ 添加手机';
}
// 「忘记」 needs a second tap within 4 s. Kept by address, not on the button: while 添加手机 waits
// the list is redrawn every second (the countdown), which would drop a state kept on the DOM.
let btArmed = null;   // {addr, until}
const btIsArmed = addr => !!btArmed && btArmed.addr === addr && Date.now() < btArmed.until;
async function btPost(body) {
  if (DEMO !== null) {
    const b = ui.bluetooth;
    if ('enabled' in body) b.enabled = body.enabled;
    if ('window' in body) b.window = body.window ? 180 : 0;
    if (body.remove) b.devices = b.devices.filter(d => d.address !== body.remove);
    renderBluetooth();
    return { ok: true };
  }
  return postJson('/api/bluetooth', body);   // {ok: false} after it has shown the error
}
$('btSwitch').addEventListener('click', () => btPost({ enabled: !(ui.bluetooth && ui.bluetooth.enabled) }));
$('btAdd').addEventListener('click', () => btPost({ window: !(ui.bluetooth && ui.bluetooth.window) }));
$('btList').addEventListener('click', e => {
  const b = e.target.closest('.al-del');
  if (!b) return;
  if (!btIsArmed(b.dataset.addr)) {
    btArmed = { addr: b.dataset.addr, until: Date.now() + 4000 };
    renderBluetooth();
    setTimeout(renderBluetooth, 4100);
    return;
  }
  btArmed = null;
  btPost({ remove: b.dataset.addr }).then(r => { if (r && r.ok !== false) toast('已忘记，这台手机要重新配对才能连'); });
});

/* ---- 遥控器无线麦（remote_mic.py，来自 fubin0478/thinksmart-view） ---- */
const rm = { key: null, gesture: 'keys', learnUntil: 0, armedUntil: 0 };
const rmLearning = () => Date.now() < rm.learnUntil;
const rmName = k => (ui.remote.labels[k] || `按键 ${k.slice(4)}`);
function renderRemote() {
  const r = ui.remote;
  $('rmCard').hidden = !r || !r.available;
  if (!r) return;
  const p = r.profile, on = r.enabled;
  $('rmSwitch').setAttribute('aria-checked', String(on));
  $('rmCard').classList.toggle('off', !on);
  $('rmSub').textContent = on && r.paired ? (r.battery != null && r.ready ? `电量 ${r.battery}% · ` : '') + r.models[r.model] : '';
  let note;
  if (!on) note = '用小米蓝牙遥控器 2、2 Pro 或 Chromecast 遥控器的语音键和小麦说话，别的键能放歌、翻页、调音量。';
  else if (!r.bt_on) note = '蓝牙关着，打开上面的「蓝牙音箱」才能用。';
  else if (r.pairing) note = '正在配对，别松开遥控器…';
  else if (r.scanning) note = '遥控器靠近设备，同时按住：小米按「主页」和「菜单」，Chromecast 按「主页」和「返回」，直到下面出现它。';
  else if (!r.paired) note = '遥控器先和电视、盒子断开，再点「添加遥控器」。';
  else if (rmLearning()) note = '按一下遥控器的任意键，下面对应的那个会亮。这时按键只试、不做事。';
  else if (r.recording) note = '在听你说…';
  else if (!r.ready) note = '遥控器没连着，按一下它的任意键就会连上。';
  else note = (p.mode === 'toggle' ? '按一下语音键开始说，再按一下结束。' : '按住语音键说话，松开就发出去。') + '点下面的键可以改它做什么。';
  if (on && r.error) note = `${r.error}。${note}`;
  $('rmNote').textContent = note;
  $('rmFound').innerHTML = on && r.scanning ? r.found.map(f =>
    `<div class="al phone"><i>遥控</i><div class="al-text"><b>${esc(f.name)}</b><span>搜到了</span></div><button class="al-del" data-id="${esc(f.id)}">配对</button></div>`).join('') : '';
  $('rmScan').hidden = r.paired;
  const busy = r.scanning || r.pairing;
  $('rmScan').classList.toggle('on', busy);
  $('rmScan').textContent = busy ? '停止' : '＋ 添加遥控器';
  $('rmBound').hidden = !r.paired;
  if (!r.paired) { rm.key = null; return; }
  $('rmModeRow').hidden = r.model !== 'chromecast';
  $('rmMode').querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.mode === p.mode));
  const keys = Object.keys(p.keys);
  if (rmLearning() && r.key && !keys.includes(r.key)) keys.push(r.key);   // 没见过的键：试出来就能给它安排
  if (rm.key && !keys.includes(rm.key)) keys.push(rm.key);
  $('rmKeys').innerHTML = keys.map(k => {
    const more = [p.double[k] && `两下 ${r.actions[p.double[k]]}`, p.long[k] && `长按 ${r.actions[p.long[k]]}`].filter(Boolean);
    return `<button data-key="${esc(k)}" class="${k === rm.key ? 'on' : ''}${rmLearning() && k === r.key ? ' hit' : ''}"><b>${esc(rmName(k))}</b>` +
           `${[r.actions[p.keys[k] || 'none'], ...more].map(x => `<span>${esc(x)}</span>`).join('')}</button>`;
  }).join('');
  $('rmPick').hidden = !rm.key;
  if (rm.key) {
    const voice = rm.key === 'voice';
    if (voice) rm.gesture = 'keys';
    $('rmGesture').hidden = voice;
    $('rmGesture').querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.g === rm.gesture));
    const now = p[rm.gesture][rm.key] || 'none';
    $('rmActs').innerHTML = Object.entries(r.actions).filter(([a]) => a !== 'talk' || voice)
      .map(([a, name]) => `<button data-act="${a}" class="${a === now ? 'on' : ''}">${esc(name)}</button>`).join('');
  }
  $('rmTry').textContent = rmLearning() ? '不试了' : '试按键';
  $('rmForget').textContent = Date.now() < rm.armedUntil ? '再点一次解除' : '解除绑定';
}
function setRemote(r) {
  ui.remote = r;
  rm.learnUntil = r && r.learning ? Date.now() + r.learning * 1000 : 0;
  if (rm.learnUntil) setTimeout(renderRemote, r.learning * 1000 + 100);
  renderRemote();
}
async function rmPost(body) {
  if (DEMO !== null) {
    const r = ui.remote;
    if (body.action === 'enable') r.enabled = body.on;
    if (body.action === 'save') Object.assign(r.profile, body.profile);
    if (body.action === 'learn') r.learning = body.on ? 15 : 0;
    if (body.action === 'forget') r.paired = false;
    if (body.action === 'scan') r.scanning = true;
    if (body.action === 'cancel') r.scanning = false;
    if (body.action === 'pair') Object.assign(r, { paired: true, scanning: false });
    setRemote(r);
    return { ok: true };
  }
  const res = await postJson('/api/remote-mic', body);
  if (res && res.remote) setRemote(res.remote);
  return res;
}
$('rmSwitch').addEventListener('click', () => rmPost({ action: 'enable', on: !ui.remote.enabled }));
$('rmScan').addEventListener('click', () => rmPost({ action: ui.remote.scanning || ui.remote.pairing ? 'cancel' : 'scan' }));
$('rmFound').addEventListener('click', e => {
  const b = e.target.closest('[data-id]');
  if (b) rmPost({ action: 'pair', id: b.dataset.id });
});
$('rmMode').addEventListener('click', e => {
  const b = e.target.closest('[data-mode]');
  if (b) rmPost({ action: 'save', profile: { mode: b.dataset.mode } });
});
$('rmKeys').addEventListener('click', e => {
  const b = e.target.closest('[data-key]');
  if (!b) return;
  rm.key = rm.key === b.dataset.key ? null : b.dataset.key;
  rm.gesture = 'keys';
  renderRemote();
});
$('rmGesture').addEventListener('click', e => {
  const b = e.target.closest('[data-g]');
  if (b) { rm.gesture = b.dataset.g; renderRemote(); }
});
$('rmActs').addEventListener('click', e => {
  const b = e.target.closest('[data-act]');
  if (!b || !rm.key) return;
  const p = ui.remote.profile, set = { [rm.gesture]: { ...p[rm.gesture], [rm.key]: b.dataset.act } };
  if (rm.gesture !== 'keys' && !(rm.key in p.keys)) set.keys = { ...p.keys, [rm.key]: 'none' };   // 先有单击才能有双击、长按
  rmPost({ action: 'save', profile: set });
});
$('rmTry').addEventListener('click', () => rmPost({ action: 'learn', on: !rmLearning() }));
$('rmForget').addEventListener('click', () => {
  if (Date.now() >= rm.armedUntil) {
    rm.armedUntil = Date.now() + 4000;
    renderRemote();
    setTimeout(renderRemote, 4100);
    return;
  }
  rm.armedUntil = 0;
  rmPost({ action: 'forget' });
});

// 没连上网络：连续两次（约 30 秒）读不到地址，首页顶部出提示条，点一下打开选 Wi‑Fi（上游 image issue #5）
const net = { misses: 0 };
async function watchNetwork() {
  if (DEMO !== null) return;
  let ip = null;
  try { ip = (await (await fetch('/api/network')).json()).ip; } catch (e) { return; }   // 客户端自己没响应：不算断网
  net.misses = ip ? 0 : net.misses + 1;
  const show = net.misses >= 2;
  if ($('netBanner').hidden === show) {
    $('netBanner').hidden = !show;
    document.body.classList.toggle('net-off', show);
    if (typeof fitHome === 'function') fitHome();
  }
}
$('netBanner').addEventListener('click', () => { if (shellWifi) openWifi(); else { setPane('net'); $('settings').classList.add('on'); renderWifiCard(); } });
setInterval(watchNetwork, 15000);
setTimeout(watchNetwork, 3000);

/* ---- 设置 → 网络 → DNS 和代理（来自 fubin0478/thinksmart-view 的网络助手；/api/net-cfg） ---- */
const nc = { cur: null, dns: 'auto', proxy: 'none', busy: false };
const NC_DNS = [['auto', '自动'], ['223.5.5.5,223.6.6.6', '阿里'], ['119.29.29.29,182.254.116.116', '腾讯'], ['114.114.114.114', '114'], ['custom', '自己填']];
const NC_PROXY = [['none', '不用'], ['http', 'HTTP'], ['socks5', 'SOCKS5'], ['pac', 'PAC']];
function ncRender() {
  const c = nc.cur || {}, d = c.dns || {}, p = c.proxy || {};
  $('ncSub').textContent = !nc.cur ? '正在读取…' : c.ok === false ? (c.error || '读不到') : c.connected === false ? '没连 Wi‑Fi'
    : `${c.ssid || ''} · DNS ${d.mode === 'manual' ? (d.servers || []).join('、') : '自动'}${p.mode && p.mode !== 'none' ? ' · 代理 ' + (p.mode === 'pac' ? 'PAC' : `${p.host}:${p.port}`) : ''}`;
  $('ncDns').innerHTML = NC_DNS.map(([k, n]) => `<button data-ncdns="${k}" class="${nc.dns === k ? 'on' : ''}">${n}</button>`).join('');
  $('ncProxy').innerHTML = NC_PROXY.map(([k, n]) => `<button data-ncproxy="${k}" class="${nc.proxy === k ? 'on' : ''}">${n}</button>`).join('');
  $('ncDnsIn').hidden = nc.dns !== 'custom';
  $('ncProxyIn').hidden = !['http', 'socks5'].includes(nc.proxy);
  $('ncPacIn').hidden = nc.proxy !== 'pac';
  $('ncTest').disabled = $('ncSave').disabled = nc.busy;
}
async function ncLoad() {
  if (DEMO !== null) { nc.cur = { ok: true, ssid: '演示 Wi‑Fi', dns: { mode: 'auto' }, proxy: { mode: 'none' } }; return ncRender(); }
  try { nc.cur = await (await fetch('/api/net-cfg', { cache: 'no-store' })).json(); } catch (e) { nc.cur = { ok: false, error: '读不到' }; }
  const d = (nc.cur && nc.cur.dns) || {}, p = (nc.cur && nc.cur.proxy) || {};
  const servers = (d.servers || []).join(',');
  nc.dns = d.mode === 'manual' ? ((NC_DNS.find(x => x[0] === servers) || ['custom'])[0]) : 'auto';
  if (nc.dns === 'custom') $('ncDnsText').value = (d.servers || []).join(', ');
  nc.proxy = p.mode === 'pac' ? 'pac' : p.mode === 'manual' ? (p.scheme === 'socks5' ? 'socks5' : 'http') : 'none';
  $('ncHost').value = p.host || ''; $('ncPort').value = p.mode === 'manual' ? String(p.port || '') : ''; $('ncPac').value = p.pac_url || '';
  ncRender();
}
function ncBodies() {
  const servers = (nc.dns === 'custom' ? $('ncDnsText').value : nc.dns).split(/[,，\s]+/).filter(Boolean);
  const dns = nc.dns === 'auto' ? { mode: 'auto' } : { mode: 'manual', servers };
  const proxy = nc.proxy === 'none' ? { mode: 'none' } : nc.proxy === 'pac' ? { mode: 'pac', pac_url: $('ncPac').value.trim() }
    : { mode: 'manual', scheme: nc.proxy, host: $('ncHost').value.trim(), port: Number($('ncPort').value) || 0, keep_password: true };
  return { dns, proxy };
}
async function ncRun(test) {
  if (nc.busy || DEMO !== null) return;
  nc.busy = true; ncRender();
  const { dns, proxy } = ncBodies(), notes = [];
  try {
    const steps = test ? [dns.mode === 'manual' && ['test-dns', dns], proxy.mode !== 'none' && ['test-proxy', proxy]].filter(Boolean)
      : [['set-dns', dns], ['set-proxy', proxy]];
    if (!steps.length) notes.push('自动 DNS、不用代理：不用试');
    for (const [action, body] of steps) {
      const r = await postJson('/api/net-cfg', { action, ...body });
      if (!r.ok) throw new Error(r.error || '没成功');
      notes.push(r.summary || r.note || (action.startsWith('test') ? '能用' : '改好了'));
    }
    $('ncNote').textContent = notes.join('；');
    if (!test) toast('网络设置改好了');
  } catch (e) { $('ncNote').textContent = e.message; toast(e.message, 'error'); }
  nc.busy = false;
  if (!test) await ncLoad(); else ncRender();
}
$('ncDns').addEventListener('click', e => { const b = e.target.closest('[data-ncdns]'); if (b) { nc.dns = b.dataset.ncdns; ncRender(); } });
$('ncProxy').addEventListener('click', e => { const b = e.target.closest('[data-ncproxy]'); if (b) { nc.proxy = b.dataset.ncproxy; ncRender(); } });
$('ncTest').addEventListener('click', () => ncRun(true));
$('ncSave').addEventListener('click', () => ncRun(false));

// 凌晨自动更新（来自 fubin0478/thinksmart-view）：客户端在 3:30–4:30 空闲时替你点「更新」
$('autoUpdSwitch').addEventListener('click', async () => {
  const on = !ui.autoUpdate;
  ui.autoUpdate = on; $('autoUpdSwitch').setAttribute('aria-checked', String(on));
  if (DEMO !== null) return;
  const r = await postJson('/api/update/auto', { enabled: on });
  if (!r.ok) { toast(r.error || '没改成', 'error'); ui.autoUpdate = !on; $('autoUpdSwitch').setAttribute('aria-checked', String(!on)); }
  else toast(on ? '好的，凌晨有新版本会自己装上' : '不自动更新了');
});
