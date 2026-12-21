/* ---- settings: software update (update.py: the root updater installs, the page only asks) ---- */
const UPD_STAGE = { preparing: '正在准备', downloading: '正在下载', installing: '正在安装',
                    testing: '正在重启并自检', rolling_back: '自检没通过，正在退回' };
let updArmed = 0;   // first tap on 更新 arms it, a second one within 5 s installs
let updStarting = 0;   // request sent, the updater hasn't reported yet (it takes a few seconds to start)
const mb = n => (n / 1048576).toFixed(n < 10485760 ? 1 : 0) + ' MB';
function ago(t) {
  const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60));
  return m < 2 ? '刚刚' : m < 60 ? `${m} 分钟前` : m < 1440 ? `${Math.round(m / 60)} 小时前` : `${Math.round(m / 1440)} 天前`;
}
// After an update: the state it left, both versions, whatever this run installed. One tap installs
// the system layer and then the client, and an older updater keeps only the last one's message
// (已更新到 0.1.5); the versions themselves are always right.
function updDoneText(u, job) {
  const sys = (u || {}).system || {};
  if (!sys.current || !ui.version) return job.message || '更新完成';
  return `更新完成：系统层 ${sys.current} · 客户端 ${ui.version}`
    + (/重启设备后生效/.test(job.message || '') ? '，部分改动重启设备后生效' : '');
}
function updParts(u) {
  // what one tap installs, in the updater's order: the system layer (shell, audio...) first
  const parts = [], sys = u.system || {}, sa = sys.available;
  if (sa && !(sa.missing || []).length) parts.push({ key: 'system', name: '系统层', ...sa });
  if (u.available) parts.push({ key: 'client', name: '客户端', ...u.available });
  return parts;
}
function renderUpdate() {
  const u = ui.update || {}, job = u.job || {}, sys = u.system || {};
  const parts = updParts(u), avail = parts.length > 0;
  const busy = job.state in UPD_STAGE;
  // between the confirming tap and the updater's first report: don't show the 更新 button again
  // (it looks like the tap missed). Ends when the updater reports (busy, or a result newer than the
  // tap) or after 30 s of silence.
  if (updStarting && (busy || (job.time || 0) * 1000 > updStarting - 2000 || Date.now() - updStarting > 30000)) updStarting = 0;
  const starting = !!updStarting;
  const recent = !!job.time && Date.now() / 1000 - job.time < 86400;
  const failed = !busy && recent && (job.state === 'failed' || job.state === 'rolled_back');
  const cur = !ui.version ? '' : sys.current ? `客户端 ${ui.version} · 系统层 ${sys.current}` : `当前版本 ${ui.version}`;
  // a system layer this image can't take (it needs packages only a newer image has)
  const blocked = sys.available && (sys.available.missing || []).length
    ? `系统层 ${sys.available.version} 要重刷新镜像才能装` : '';
  let title = '软件更新', text, bad = false, label = '', notes = '';
  if (!u.enabled) text = (cur ? cur + '。' : '') + '这台设备还没装更新服务';
  else if (starting) {
    title = '正在开始更新…';
    text = '正在连接更新服务器，请稍等';
  } else if (busy) {
    const what = job.component === 'system' ? '系统层' : '客户端';
    title = `正在更新${what} ${job.version}`;
    const pct = job.state === 'downloading' && job.progress != null ? ` ${Math.round(job.progress * 100)}%` : '';
    text = `${UPD_STAGE[job.state]}${pct}。` + (job.component === 'system' ? '屏幕可能会闪一下，' : '')
      + '语音助手会暂停一会儿，请不要断电';
  } else if (avail) {
    title = '有新版本 ' + parts.map(p => `${p.name} ${p.version}`).join(' · ');
    text = failed ? job.message + '。可以再试一次'
      : `${cur}，下载约 ${mb(parts.reduce((n, p) => n + (p.size || 0), 0))}` + (blocked ? `。${blocked}` : '');
    bad = failed;
    if (Date.now() - updArmed < 5000) {
      // waiting for the confirming tap: the hint stays on the card for those 5 s
      bad = false;
      text = `更新时语音助手会停一会儿（约 ${parts.length > 1 ? 2 : 1} 分钟）`
        + (parts.some(p => p.key === 'system') ? '，屏幕可能会闪一下' : '') + '。再点一下「确认更新」开始';
    }
    notes = parts.map(p => (parts.length > 1 ? `<li class="h">${p.name} ${esc(p.version)}</li>` : '')
                          + (p.notes || []).map(n => `<li>${esc(n)}</li>`).join('')).join('');
    label = Date.now() - updArmed < 5000 ? '确认更新' : '更新';
  } else {
    text = recent && job.state === 'done' ? `${updDoneText(u, job)}，已是最新`
      : failed ? job.message
      : u.check_error ? `${cur}。${u.check_error}`
      : blocked ? `${cur}。${blocked}`
      : `${cur}，已是最新` + (u.checked ? `（${ago(u.checked)}检查过）` : '');
    bad = failed || (!!u.check_error && !(recent && job.state === 'done'));
    label = '检查更新';
  }
  $('gearDot').classList.toggle('on', avail && !busy && !starting);
  setNavDot('system', avail && !busy && !starting);
  $('updTitle').textContent = title;
  $('updSub').textContent = text;
  $('updSub').classList.toggle('bad', !!bad);   // toggle(x, undefined) would flip it
  $('updNotes').innerHTML = notes;
  const btn = $('updBtn');
  btn.hidden = !label;
  btn.textContent = label;
  btn.disabled = avail && ui.status.state !== 'idle';   // not in the middle of a conversation
  $('upd').classList.toggle('new', avail && !busy && !starting);
  $('updBar').hidden = !busy && !starting;
  $('updBar').classList.toggle('busy', starting || (busy && job.state !== 'downloading'));
  $('updFill').style.transform = job.state === 'downloading' ? `scaleX(${job.progress || 0})` : '';
}
function updateFinished(job) {
  // once per install, also when the page reloaded because the client restarted with the new version
  if (!job || !(job.state === 'done' || job.state === 'rolled_back' || job.state === 'failed')) return;
  if (Date.now() / 1000 - job.time > 300) return;
  try { if (localStorage.getItem('updShown') === String(job.time)) return; localStorage.setItem('updShown', String(job.time)); } catch (e) { /* no storage */ }
  toast(job.state === 'done' ? updDoneText(ui.update, job) : job.message, job.state === 'done' ? '' : 'error');
}
$('updBtn').addEventListener('click', async () => {
  const parts = updParts(ui.update || {});
  if (!parts.length) {
    if (DEMO) return toast('正在检查更新…');
    const r = await (await post('/api/update/check'))?.json?.();
    return toast(r && r.ok ? '正在检查更新…' : (r?.error || '这台设备还没装更新服务'), r && r.ok ? '' : 'error');
  }
  const sys = parts.find(p => p.key === 'system'), cli = parts.find(p => p.key === 'client');
  if (Date.now() - updArmed > 5000) {
    updArmed = Date.now();
    renderUpdate();
    return setTimeout(renderUpdate, 5100);
  }
  updArmed = 0;
  updStarting = Date.now();
  renderUpdate();
  setTimeout(renderUpdate, 30100);
  if (DEMO) return;   // ?demo: shows the waiting state (and the button again after 30 s)
  const r = await (await post('/api/update/install', { version: cli ? cli.version : '', system: sys ? sys.version : '' }))?.json?.();
  if (!r || !r.ok) {
    updStarting = 0;
    renderUpdate();
    toast((r && r.error) || '没能开始更新', 'error');
  }
});
if (DEMO !== null) {
  // ?demo&upd=new|sys|both|busy|failed: preview the update card (opens the settings sheet)
  const kind = new URLSearchParams(location.search).get('upd');
  const avail = { version: '0.2.0', size: 9.4 * 1048576, notes: ['聊天页的光球加了表情', '修好了睡眠时段跨午夜时不生效'] };
  const savail = { version: '0.3.0', size: 0.2 * 1048576, notes: ['设置页能切换 WiFi', '可以当蓝牙音箱'], missing: [] };
  const now = Date.now() / 1000;
  ui.version = '0.1.0';
  ui.update = { enabled: true, checked: now - 3600, available: kind && kind !== 'sys' ? avail : null,
                system: { current: '0.2.0', available: kind === 'sys' || kind === 'both' ? savail : null },
                job: kind === 'busy' ? { state: 'downloading', version: '0.3.0', progress: .42, time: now, component: 'system' }
                   : kind === 'failed' ? { state: 'rolled_back', version: '0.3.0', time: now, component: 'system',
                                           message: '系统层 0.3.0 没装成功（屏幕界面没有启动起来），已退回 0.2.0' } : null };
  if (kind) document.addEventListener('DOMContentLoaded', () => { setPane('system'); $('settings').classList.add('on'); });
}

/* ---- settings: chat history (kept on the hub; clearing also clears the hub's copy) ---- */
let clearArmed = 0, memArmed = 0;   // first tap arms a button, a second one within 5 s clears
function renderClear() {
  $('clearBtn').textContent = Date.now() - clearArmed < 5000 ? '确认清除' : '清除';
  $('clearBtn').classList.toggle('armed', Date.now() - clearArmed < 5000);
  $('clearMemBtn').textContent = Date.now() - memArmed < 5000 ? '确认只清除记忆' : '只清除记忆、保留记录';
  $('clearMemBtn').classList.toggle('armed', Date.now() - memArmed < 5000);
}
function agentNote(r) {
  // Claude Code and Grok Bot keep their own context: clearing here doesn't touch it
  return (r.agents || []).length ? `${r.agents.join('和')}自己那边的对话没有动` : '';
}
$('clearBtn').addEventListener('click', async () => {
  if (Date.now() - clearArmed > 5000) {
    clearArmed = Date.now();
    renderClear();
    setTimeout(renderClear, 5100);
    return toast('清除后所有模型的聊天记录都会删掉，再点一下「确认清除」');
  }
  clearArmed = 0;
  renderClear();
  if (DEMO !== null) { handlers.thread({ entry: ui.thread.entry, messages: [] }); return toast('聊天记录已清除'); }
  const r = await (await post('/api/history/clear', {}))?.json?.();
  if (!r || !r.ok) return toast((r && r.error) || '没能清除', 'error');
  const note = agentNote(r);
  toast('聊天记录已清除' + (note ? '。' + note : ''));
});
$('clearMemBtn').addEventListener('click', async () => {
  if (Date.now() - memArmed > 5000) {
    memArmed = Date.now();
    renderClear();
    setTimeout(renderClear, 5100);
    return toast('模型会忘掉以前聊过的，聊天记录留着；再点一下「确认只清除记忆」');
  }
  memArmed = 0;
  renderClear();
  if (DEMO !== null) return toast('记忆已清除，聊天记录还在');
  const r = await (await post('/api/history/clear', { memory_only: true }))?.json?.();
  toast(r && r.ok ? '记忆已清除，聊天记录还在' : (r && r.error) || '没能清除', r && r.ok ? '' : 'error');
});
renderClear();

$('btnSettings').addEventListener('click', () => $('settings').classList.add('on'));

// 关机和重启分别确认。换动作、离开系统设置或超时都撤销上次确认。
let powerChoice = null, powerTimer, powerBusy = false;
const powerActions = [
  {button: $('rebootBtn'), label: '重启', path: '/api/reboot', hint: '设备将重新启动，请保持电源连接'},
  {button: $('powerBtn'), label: '关机', path: '/api/power-off', hint: '关机后需要拔掉电源，等 30 秒再插上才能开机'}
];
function renderPower() {
  for (const action of powerActions) {
    const armed = action === powerChoice?.action;
    action.button.disabled = powerBusy;
    action.button.textContent = (armed ? '确认' : '') + action.label;
    action.button.classList.toggle('armed', armed);
  }
}
function disarmPower() {
  clearTimeout(powerTimer);
  powerChoice = null;
  renderPower();
}
for (const action of powerActions) action.button.addEventListener('click', async () => {
  if (powerBusy) return;
  const now = performance.now();
  if (powerChoice?.action !== action || now - powerChoice.at >= 5000) {
    disarmPower();
    powerChoice = {action, at:now};
    renderPower();
    powerTimer = setTimeout(disarmPower, 5000);
    return toast(action.hint + '。再点一次「确认' + action.label + '」');
  }
  if (now - powerChoice.at < 350) return; // ignore a double tap
  disarmPower();
  if (DEMO !== null) return toast('演示模式不会真的' + action.label);
  powerBusy = true;
  renderPower();
  try {
    const r = await (await post(action.path, {}))?.json?.();
    if (!r?.ok) toast(r?.error || '没能' + action.label, 'error');
  } catch (e) {
    toast('未收到设备确认，请查看屏幕状态', 'error');
  } finally {
    powerBusy = false;
    renderPower();
  }
});
document.addEventListener('screenchange', e => {
  if (powerChoice && (!e.detail.visible || e.detail.view !== 'settings/system')) disarmPower();
});
$('settingsClose').addEventListener('click', () => {
  $('settings').classList.remove('on');
  if (!DEMO) postJson('/api/alarm-tone', { stop: true });   // a tone being tried stops with the settings
});
$('reportPill').addEventListener('click', () => { post('/api/reports/play'); toast('马上念给你听'); });

/* ---- 性能页（perf.py，设计画布第 30 块）：打开时每 2 秒取一次，关上就不取 ---- */
const pfMb = b => b >= 1e9 ? (b / 1e9).toFixed(1) + ' GB' : Math.round(b / 1e6) + ' MB';
const pfRate = b => b == null ? '—' : b >= 1e6 ? (b / 1e6).toFixed(1) + ' MB/s' : Math.round(b / 1e3) + ' KB/s';
const pfTmp = (c, lvl) => c == null ? '' : `<span class="pf-dot ${lvl || ''}"></span><b>${Math.round(c)}℃</b>`;
const pfLvl = c => c == null ? '' : c < 55 ? 'ok' : c < 70 ? 'warn' : 'hot';
function openPerf(on) {
  $('perf').classList.toggle('on', on);
}
async function loadPerf(signal) {
  if (DEMO !== null) return;
  let s;
  try { s = await (await fetch('/api/perf', { cache: 'no-store', signal })).json(); } catch (e) { if (!signal.aborted) $('perfHead').textContent = '读不到：客户端没有响应'; return; }
  if (signal.aborted) return;
  const up = s.uptime, h = Math.floor(up / 3600), m = Math.floor(up % 3600 / 60);
  $('perfHead').textContent = `运行 ${h ? h + ' 小时 ' : ''}${m} 分 · 负载 ${s.load ? s.load[0].toFixed(1) : '—'}`;
  $('pfCpu').innerHTML = `${Math.round(s.cpu.usage)}<small>%</small>`;
  $('pfCpuSub').textContent = `${s.cpu.cores.length} 核 · 最高 ${s.cpu.max_mhz ? (s.cpu.max_mhz / 1000).toFixed(1) + ' GHz' : '—'}`;
  const hist = s.cpu.history.length ? s.cpu.history : [0];
  const pts = hist.map((v, i) => `${(i / Math.max(1, hist.length - 1)) * 300},${60 - Math.min(100, v) * 0.58}`).join(' ');
  $('pfSparkLine').setAttribute('points', pts);
  $('pfSparkFill').setAttribute('points', `0,60 ${pts} 300,60`);
  $('pfCores').innerHTML = s.cpu.cores.map(c => `<div class="pf-core"><b>${Math.round(c.usage)}%</b>
    <div class="pf-bar"><i style="transform:scaleX(${Math.min(100, c.usage) / 100})"></i></div>
    <span>${c.mhz ? (c.mhz / 1000).toFixed(1) + 'G' : '—'}${c.temp != null ? ' · ' + Math.round(c.temp) + '℃' : ''}</span></div>`).join('');
  $('pfGpu').innerHTML = s.gpu.mhz ? `${s.gpu.mhz}<small> MHz</small>` : '—';
  $('pfGpuT').innerHTML = pfTmp(s.gpu.temp, s.gpu.level);
  $('pfTemps').innerHTML = [['CPU', s.temps.cpu], ['GPU', s.temps.gpu], ['电源', s.temps.pmic]].filter(([, c]) => c != null)
    .map(([n, c]) => `<div class="pf-tl">${pfTmp(c, pfLvl(c))}<span>${n}</span></div>`).join('');
  const mem = s.mem, pct = mem.total ? mem.used / mem.total : 0;
  $('pfMem').innerHTML = `${Math.round(pct * 100)}<small>%</small>`;
  $('pfMemTotal').textContent = pfMb(mem.total);
  $('pfMemBar').style.transform = `scaleX(${pct})`;
  $('pfMemSub').textContent = `可用 ${pfMb(mem.available)} · 压缩交换 ${mem.swap_total ? Math.round(100 * mem.swap_used / mem.swap_total) : 0}%`;
  const d = s.disk.root;
  $('pfDiskBar').style.transform = `scaleX(${d ? d.used / d.total : 0})`;
  $('pfDisk').textContent = d ? `系统 ${pfMb(d.used)} / ${pfMb(d.total)}` : '';
  $('pfNet').textContent = `Wi‑Fi ↓ ${pfRate(s.net.rx)}  ↑ ${pfRate(s.net.tx)}`;
  $('pfProcs').innerHTML = s.top.map(p => `<span>${esc(p.name)}</span><span class="${p.cpu > 150 ? 'hot' : ''}">${p.cpu}%</span><span>${pfMb(p.mem)}</span>`).join('')
    || '<span>正在读取…</span><span></span><span></span>';
}
$('perfBtn').addEventListener('click', () => openPerf(true));

/* ---- 设置页的侧边栏（设计画布第 32 块）：分组 + 分类，按这份配置生成 ----
   加一类：这里加一行 [key, 名字, 竖屏短名, 一句说明, 图标]，index.html 里加 <section class="set-pane" data-pane="key">。
   没写进配置的 section 自动出现在「其他」组。旧版记住的分类按 SET_RENAMED 换成新的。 */
const SET_ICONS = {
  screen: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  looks: '<path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.6-.8 1.3-1.7-.4-1.2.4-2.3 1.7-2.3H17a4 4 0 0 0 4-4c0-5.5-4-10-9-10z"/><circle cx="7.5" cy="11" r="1"/><circle cx="10.5" cy="7" r="1"/><circle cx="15.5" cy="8" r="1"/>',
  net: '<path d="M2.5 9a14 14 0 0 1 19 0M5.5 12.5a9.5 9.5 0 0 1 13 0M8.6 16a5 5 0 0 1 6.8 0"/><circle cx="12" cy="19.5" r="1" fill="currentColor"/>',
  system: '<rect x="4" y="4" width="16" height="16" rx="3"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v2M15 2v2M9 20v2M15 20v2M2 9h2M2 15h2M20 9h2M20 15h2"/>',
  alarms: '<circle cx="12" cy="13" r="7"/><path d="M12 10v3l2 1.5M5 4 2.5 6.5M19 4l2.5 2.5"/>',
  home: '<path d="M3 11 12 4l9 7"/><path d="M5.5 9.5V20h13V9.5"/><path d="M10 20v-5h4v5"/>',
  life: '<path d="M6 7h12l-1 13H7z"/><path d="M9 7a3 3 0 0 1 6 0"/>',
  family: '<circle cx="9" cy="8" r="3.2"/><circle cx="17" cy="9.5" r="2.4"/><path d="M3 20a6 6 0 0 1 12 0M14.5 15.2A4.5 4.5 0 0 1 21 19"/>',
  kids: '<path d="M4 6.5 12 3l8 3.5-8 3.5z"/><path d="M7 8.5v5c0 1.7 2.2 3 5 3s5-1.3 5-3v-5M20 6.5V12"/>',
  voice: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>',
  agent: '<path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M18.5 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>',
  other: '<circle cx="6" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="18" cy="12" r="1.5"/>',
};
const SET_GROUPS = [
  ['设备', [['screen', '屏幕和声音', '屏幕声音', '亮度、音量、熄屏、方向'], ['looks', '外观', '外观', '主题、形象、首页、待机页'],
            ['net', '网络', '网络', 'WiFi、蓝牙音箱、遥控器、本机 IP'], ['system', '系统', '系统', '性能、更新、重启和关机']]],
  ['日常', [['alarms', '闹钟和作息', '闹钟作息', '闹钟提醒、睡眠时段、天气播报、定时任务'], ['home', '家居', '家居', '米家、场景口令、主动告警'],
            ['life', '生活', '生活', '清单、媒体、电台和助眠声']]],
  ['家人', [['family', '家人', '家人', '家人声音、留言'], ['kids', '孩子和学习', '孩子学习', '儿童模式、学一学、最近 7 天']]],
  ['智能', [['voice', '语音', '语音', '唤醒词、回答的声音'], ['agent', '智能体', '智能体', '当前模型、可以叫的、聊天记录、大模型费用']]],
];
// 搜索从静态卡片标题读取名称，补充常用说法。
const SET_ALIASES = {
  屏幕亮度: '背光 调亮 自动亮度', 设备音量: '音量键 声音 喇叭 扬声器', 闹钟音量: '声音', 静音: '锁住 声音', 勿扰: '免打扰',
  自动熄屏: '息屏 关屏 常亮 走近亮屏', 屏幕方向: '旋转 横屏 竖屏 倒置',
  首页布局: '仪表盘 对话', 对话形象: '头像 照片 光球 形象库', 待机页: '屏保 相册 照片 时钟',
  WiFi: '无线网络 换网 密码', 'DNS 和代理': '域名 proxy', 蓝牙音箱: 'bluetooth 配对 声音', 遥控器无线麦: '小米遥控器 Chromecast 语音键 按键 麦克风',
  性能: 'CPU GPU 温度 存储 内存 网速', 学习陪伴: '坐姿 摄像头 学习记录', 'USB 接口': 'U盘',
  软件更新: '升级 版本 自动更新', 温柔叫醒: '鸟叫', 睡眠时段: '作息 晚安',
  闹钟和提醒: '倒计时 定时器', 定时播报: '天气播报 新闻 住宅地址 早安', 米家账号: '小米 登录 扫码',
  清单: '待办 购物', 家人声音: '声纹 认人', 视频对讲: '通话 自动接听', 儿童模式: '限时 睡觉',
  学一学: '认字 古诗 口算 十万个为什么', 回答的声音: '音色 复刻 TTS', 说完以后: '连续对话 接着听 追问',
  当前模型: '切换 大模型 LLM', 可以叫的: '称呼 别名', 接入的服务: '工作台 机柜 蓝牙灯 插件',
  聊天记录: '历史 清除 删除 记忆', 大模型费用: '账单 用量 token',
};
const SET_RENAMED = { sleep: 'alarms', cost: 'agent' };
function setPanes() {
  const known = new Set(SET_GROUPS.flatMap(g => g[1].map(i => i[0])));
  const extra = [...document.querySelectorAll('.set-pane')].map(p => p.dataset.pane).filter(k => !known.has(k));
  return extra.length ? [...SET_GROUPS, ['其他', extra.map(k => [k, k, k, ''])]] : SET_GROUPS;
}
function renderSetNav() {
  const dots = new Set([...document.querySelectorAll('#setNav .set-dot.on')].map(d => d.parentElement.dataset.pane));
  $('setNav').innerHTML = setPanes().map(([g, items]) => `<div class="set-grp"><span>${esc(g)}</span></div>` + items.map(([k, name, short]) =>
    `<button data-pane="${k}" aria-label="${esc(name)}"><span class="set-ico"><svg viewBox="0 0 24 24" aria-hidden="true">${SET_ICONS[k] || SET_ICONS.other}</svg></span>`
    + `<span class="set-name"><b class="long">${esc(name)}</b><b class="short">${esc(short)}</b></span><i class="set-dot${dots.has(k) ? ' on' : ''}"></i></button>`).join('')).join('');
  for (const [, items] of setPanes()) for (const [k, name, , sub] of items) {
    const pane = document.querySelector(`.set-pane[data-pane="${k}"]`);
    if (pane && !pane.querySelector('.set-head')) pane.insertAdjacentHTML('afterbegin', `<div class="set-head"><h3>${esc(name)}</h3><span>${esc(sub)}</span></div>`);
  }
  $('setNav').querySelectorAll('button[data-pane]').forEach(b => b.addEventListener('click', () => setPane(b.dataset.pane)));
}
function setNavDot(key, on) {
  const b = document.querySelector(`#setNav button[data-pane="${key}"] .set-dot`);
  if (b) b.classList.toggle('on', !!on);
}
function setPane(name, locating = false) {
  name = SET_RENAMED[name] || name;
  const panes = [...document.querySelectorAll('.set-pane')];
  if (!panes.some(p => p.dataset.pane === name)) name = 'screen';
  panes.forEach(p => p.classList.toggle('on', p.dataset.pane === name));
  document.querySelectorAll('#setNav button[data-pane]').forEach(b => {
    const on = b.dataset.pane === name;
    b.classList.toggle('on', on); b.setAttribute('aria-current', on ? 'page' : 'false');
    if (on) requestAnimationFrame(() => b.scrollIntoView({ block: 'nearest' }));   // 先画出新的一页，再对齐左边的列表
  });
  if (!locating) $('setPanel').scrollTop = 0;
  try { localStorage.setItem('setPane', name); } catch (e) {}
  refreshPane();
}
// 侧栏、搜索、语音跳转都走这里。打开设置和切换分类在同一帧发生时，避免请求两遍。
let visiblePane = '';
function refreshPane() {
  const name = $('settings').classList.contains('on') ? document.querySelector('.set-pane.on')?.dataset.pane : '';
  if (visiblePane === name) return;
  visiblePane = name;
  if (name === 'life' || name === 'alarms') refreshClocks();
  if (name === 'voice') loadVoice().catch(() => {});
  if (name === 'system') tzLoad();
  if (name === 'net') { ncLoad(); renderIp(); renderWifiCard(); }
  if (name === 'family' && window.loadCallInfo) window.loadCallInfo();
}
// 每个可见面板拥有自己的请求。退到后台立即取消，慢请求不重叠，回到前台马上刷新。
function pollPanel(view, delay, load) {
  let controller, timer;
  document.addEventListener('screenchange', ({detail}) => {
    if (!detail.visible || detail.view !== view) {
      controller?.abort();
      controller = null;
      clearTimeout(timer);
      return;
    }
    if (controller) return;
    controller = new AbortController();
    const {signal} = controller;
    async function run() {
      try { await load(signal); }
      finally { if (!signal.aborted) timer = setTimeout(run, delay); }
    }
    run();
  });
}
pollPanel('perf', 2000, loadPerf);
pollPanel('settings/system', 2000, loadPerfMini);
pollPanel('settings/system', 3000, loadUsb);

/* ---- USB 接口（usb.py，设计画布第 46 块） ---- */
async function loadUsb(signal) {
  if (DEMO !== null) return;
  try {
    const usb = await (await fetch('/api/usb', { cache: 'no-store', signal })).json();
    if (!signal?.aborted) { ui.usb = usb; renderUsb(); }
  } catch (e) { /* 下次再问 */ }
}
function renderUsb() {
  const u = ui.usb;
  $('usbCard').hidden = !u || !u.available;
  if (!u || !u.available) return;
  const host = u.role === 'host';
  $('usbModes').querySelectorAll('[data-usb]').forEach(b => b.classList.toggle('on', b.dataset.usb === u.role));
  $('usbSub').textContent = host ? (u.drives.length ? `${u.drives.length} 个 U 盘` : '等 U 盘插上') : '连电脑';
  const imp = u.importing;
  $('usbDrives').innerHTML = host ? u.drives.map(d => `<div class="al"><div class="al-text"><b>U 盘 · ${esc(d.label || d.dev)}</b>` +
    `<span>${esc((d.fs || '').toUpperCase())}，只读 · ${d.images == null ? '正在数照片…' : d.images ? `找到 ${d.images} 张照片` : '没有 jpg、png 照片'}</span></div>` +
    `<button class="upd-btn" data-usb-import="${esc(d.path)}" ${imp || !d.images ? 'disabled' : ''}>${imp ? `导入中 ${imp.done}/${imp.total}` : '导入相册'}</button></div>`).join('') : '';
  $('usbNote').textContent = !host ? '' : u.drives.length ? '最多导入最新的 60 张，缩到长边 1600 像素；相册满 60 张时删最旧的。U 盘按只读挂载，不会改里面的东西。'
    : '插上 U 盘就自动打开；Type-C 转 USB 的转接头要能供电。';
}
async function setUsb(body) {
  const r = await postJson('/api/usb', body);
  if (r.usb) { ui.usb = r.usb; renderUsb(); }
  if (!r.ok) toast(r.error || '没做成', 'error');
  else if (body.import) toast(`导入了 ${r.imported} 张照片，待机页的相册里能看到`);
}
$('usbModes').addEventListener('click', e => { const b = e.target.closest('[data-usb]'); if (b && !(ui.usb && ui.usb.role === b.dataset.usb)) setUsb({ mode: b.dataset.usb }); });
$('usbDrives').addEventListener('click', e => { const b = e.target.closest('[data-usb-import]'); if (b) setUsb({ import: b.dataset.usbImport }); });
async function loadPerfMini(signal) {
  if (DEMO !== null) return;
  let s;
  try { s = await (await fetch('/api/perf', { cache: 'no-store', signal })).json(); } catch (e) { if (!signal.aborted) $('perfSub').textContent = '读不到'; return; }
  if (signal.aborted) return;
  $('perfSub').textContent = '每 2 秒刷新';
  $('pmCpu').textContent = `${Math.round(s.cpu.usage)}%`;
  const hot = [s.temps.cpu, s.temps.gpu].filter(x => x != null);
  const t = hot.length ? Math.max(...hot) : null;
  $('pmTemp').textContent = t == null ? '—' : `${Math.round(t)}℃`;
  $('pmTemp').className = pfLvl(t);
  $('pmMem').textContent = s.mem.total ? `${Math.round(100 * s.mem.used / s.mem.total)}%` : '—';
  const top = s.top[0];
  $('pmTop').textContent = top ? `${top.name} ${Math.round(top.cpu)}%` : '—';
}
renderSetNav();
// 智能体：当前模型，「切换」关掉设置、打开选模型
// 语音 → 回答的声音：这台设备用哪个音色（网关 /kiosk/voice）；打开「语音」这一类时读一次
async function loadVoice() {
  if (DEMO !== null) return;
  const v = await (await fetch('/api/voice', { cache: 'no-store' })).json().catch(() => ({ ok: false }));
  if (!v.ok) { $('voiceChips').innerHTML = ''; $('voiceNote').textContent = v.error || '读不到网关的音色'; return; }
  const name = x => (v.voices.find(o => o.value === x) || {}).name || x;
  $('voiceNow').textContent = v.current ? name(v.current) : `跟着网关（${name(v.default)}）`;
  $('voiceChips').innerHTML = `<button data-voice="" class="${v.current ? '' : 'on'}">跟着网关</button>` +
    v.voices.map(o => `<button data-voice="${esc(o.value)}" class="${o.value === v.current ? 'on' : ''}" title="${esc(o.style)}">${esc(o.name)}${o.value.includes('Yunxia') ? '（童声）' : ''}</button>`).join('');
  $('voiceNote').textContent = v.voices.length ? '下一次说话起生效。认出是孩子时照样换成童声。' : `现在的语音合成（${v.label}）没有固定的音色表，在网关后台改`;
  // 复刻的声音（设计画布第 50 块，录音页在 wf.js）
  const clones = v.clones || [], cl = v.clone || {};
  $('cloneHead').hidden = $('cloneChips').hidden = !('clones' in v);
  const cur = clones.find(c => c.value === v.current);
  if (cur) $('voiceNow').textContent = `${cur.name}（复刻）`;
  $('cloneChips').innerHTML = clones.map(c => c.status === 'OK'
    ? `<button data-voice="${esc(c.value)}" class="${c.value === v.current ? 'on' : ''}">${esc(c.name)}</button>`
    : `<button disabled>${esc(c.name)} · ${c.status === 'DEPLOYING' ? '复刻中' : '没通过'}</button>`).join('') +
    (cl.ready ? '<button class="clone-new ai-ring" data-clone-new="1">＋ 复刻我的声音</button>' : '');
  if (!cl.ready && 'clones' in v) $('voiceNote').textContent += `　复刻声音：${cl.reason || '网关还没准备好'}`;
  else if (cur) $('voiceNote').textContent = '选复刻的声音时，这台设备改用阿里百炼说话；下一次说话起生效。';
  clearTimeout(loadVoice.timer);
  if (clones.some(c => c.status === 'DEPLOYING')) loadVoice.timer = setTimeout(() => { if ($('settings').classList.contains('on')) loadVoice(); }, 10000);
}
$('cloneChips').addEventListener('click', e => {
  if (e.target.closest('[data-clone-new]')) return window.openClone && window.openClone(true);
  const b = e.target.closest('[data-voice]');
  if (b) $('voiceChips').dispatchEvent(new CustomEvent('pick', { detail: b.dataset.voice }));
});
$('voiceChips').addEventListener('pick', async e => {
  const r = await postJson('/api/voice', { voice: e.detail });
  if (r.ok === false) toast(r.error || '没改成', 'error'); else { loadVoice(); toast('下一次说话起换成这个声音'); }
});
$('voiceChips').addEventListener('click', async e => {
  const b = e.target.closest('[data-voice]');
  if (!b) return;
  const r = await postJson('/api/voice', { voice: b.dataset.voice || null });
  if (r.ok === false) toast(r.error || '没改成', 'error'); else { loadVoice(); toast('下一次说话起换成这个声音'); }
});
function renderCalls() {
  const opts = (ui.models && ui.models.options) || [], cur = ui.models && ui.models.current;
  $('callsList').innerHTML = opts.map(o => `<div class="al"><img class="tile" src="${esc(logoSrc(o))}" alt=""><div class="al-text"><b>${esc(o.label)}</b>` +
    `<span class="calls">${o.calls && o.calls.length ? o.calls.map(c => `<em class="ai-chip">嗨 ${esc(c)}</em>`).join('') : '还没有称呼'}</span></div>` +
    (cur && cur.entry === o.entry ? '<button class="upd-btn ai-fill" disabled>在用</button>' : `<button class="upd-btn ai-ring" data-use="${esc(o.entry)}"><span class="ai-ink">用它</span></button>`) + '</div>').join('')
    || '<p class="opt-note">还没连上网关</p>';
}
$('callsList').addEventListener('click', e => {
  const b = e.target.closest('[data-use]');
  const m = b && ((ui.models && ui.models.options) || []).find(o => o.entry === b.dataset.use);
  if (m) switchModel(m);
});
function renderAgentModel() {
  renderCalls(); $('agentLogo').src = logoSrc(ui.models && ui.models.current); $('agentModel').textContent = ui.models && ui.models.current ? `${modelName()}（新的提问交给它回答）` : '还没连上网关'; }
$('agentModelBtn').addEventListener('click', () => { $('settings').classList.remove('on'); openSheet(true); });
// 分类栏：标题左边的按钮收起成只剩图标；横屏时按住中间的竖条左右拖调宽度，拖到 150px 以下收成只剩图标。记在这台设备上
const SET_MIN = 200, SET_MAX = 360, SET_SNAP = 150;
const setNav = (() => { try { return JSON.parse(localStorage.getItem('setNav') || '{}'); } catch (e) { return {}; } })();
function applySetNav(save) {
  const body = $('setNav').parentElement;
  body.classList.toggle('mini', !!setNav.mini); $('settings').classList.toggle('settings-mini', !!setNav.mini);
  if (setNav.w && !setNav.mini) body.style.setProperty('--set-w', `${setNav.w}px`); else body.style.removeProperty('--set-w');
  $('setCol').setAttribute('aria-label', setNav.mini ? '展开分类' : '收起分类');
  if (save) try { localStorage.setItem('setNav', JSON.stringify(setNav)); } catch (e) {}
}
$('setCol').addEventListener('click', () => { setNav.mini = !setNav.mini; applySetNav(true); });
$('setResize').addEventListener('pointerdown', e => {
  const bar = e.currentTarget, left = $('setNav').getBoundingClientRect().left;
  bar.setPointerCapture(e.pointerId); bar.classList.add('drag');
  const move = ev => {
    const w = ev.clientX - left - 11;
    if (w < SET_SNAP) setNav.mini = true;
    else { setNav.mini = false; setNav.w = Math.round(Math.min(SET_MAX, Math.max(SET_MIN, w))); }
    applySetNav(false);
  };
  const up = () => { bar.classList.remove('drag'); bar.removeEventListener('pointermove', move); applySetNav(true); };
  bar.addEventListener('pointermove', move);
  bar.addEventListener('pointerup', up, { once: true }); bar.addEventListener('pointercancel', up, { once: true });
});
applySetNav(false);
new MutationObserver(refreshPane).observe($('settings'), { attributes: true, attributeFilter: ['class'] });
setPane((() => { try { return localStorage.getItem('setPane'); } catch (e) { return null; } })() || 'screen');
$('perfClose').addEventListener('click', () => openPerf(false));

/* ---- 设置 → 系统 → 后台服务（/api/services） ---- */
const svcMb = n => n >= 1048576 ? `${Math.round(n / 1048576)} MB` : n ? "<1 MB" : "";
async function renderServices() {
  let d;
  try { d = DEMO !== null ? { items: [{ name: '语音客户端', desc: '唤醒、对话', on: true, mem: 9.6e7 }, { name: 'AirPlay', desc: '隔空播放', on: false, mem: 0 }], total: 9.6e7, ram: { total: 2e9, available: 1.2e9 } }
    : await (await fetch('/api/services', { cache: 'no-store' })).json(); } catch (e) { d = null; }
  if (!d || !d.items) { $('sysSvcSub').textContent = '读不到'; return; }
  const ram = d.ram || {};
  $('sysSvcSub').textContent = `共 ${svcMb(d.total)}${ram.total ? ` · 内存剩 ${svcMb(ram.available)}` : ''}`;
  const max = Math.max(1, ...d.items.map(x => x.mem));
  $('sysSvcList').innerHTML = d.items.sort((a, b) => b.mem - a.mem).map(x => `<div class="svc-row${x.on ? '' : ' off'}">
      <span class="svc-tx"><b>${esc(x.name)}</b><small>${esc(x.desc)}</small></span>
      <span class="svc-bar"><i style="transform:scaleX(${(x.mem / max).toFixed(3)})"></i></span>
      <span class="svc-mem">${x.ctl ? `<button class="switch" role="switch" data-svc="${x.ctl}" aria-checked="${x.on}"><i></i></button>` : x.on ? svcMb(x.mem) : esc(x.note || '没开')}</span></div>`).join('');
}
$('sysSvcBtn').addEventListener('click', () => {
  const open = $('sysSvcList').hidden;
  $('sysSvcList').hidden = !open;
  $('sysSvcBtn').textContent = open ? '收起' : '看看';
  if (open) renderServices();
});

$('sysSvcList').addEventListener('click', async e => {
  const b = e.target.closest('[data-svc]');
  if (!b || DEMO !== null) return;
  if (b.dataset.svc === 'airplay') {
    const on = b.getAttribute('aria-checked') !== 'true';
    b.setAttribute('aria-checked', String(on));
    const r = await postJson('/api/airplay', { enabled: on });
    if (!r.ok) toast(r.error || '没改成（先在「网络 → AirPlay」里装好）', 'error');
    setTimeout(renderServices, 1500);
  }
});

/* ---- 设置 → 系统 → 时区（来自 fubin0478/thinksmart-view 的 issue #15：海外用的人要改时区） ---- */
const tz = { cur: null, timer: 0 };
async function tzLoad() {
  if (DEMO !== null) tz.cur = { ok: true, timezone: 'Asia/Shanghai', label: '北京 / 上海', country: '中国', offset: 'UTC+08:00' };
  else try { tz.cur = await (await fetch('/api/timezone', { cache: 'no-store' })).json(); } catch (e) { tz.cur = null; }
  const c = tz.cur;
  $('tzCard').hidden = !c || (c.ok === false && /太旧|未知/.test(c.error || ''));
  $('tzNow').textContent = c && c.ok ? `${c.label || c.timezone} · ${c.offset || ''}` : (c && c.error) || '读不到';
}
async function tzSearch() {
  const q = $('tzIn').value.trim();
  let items = [];
  if (DEMO !== null) items = [{ timezone: 'Asia/Shanghai', name: '北京 / 上海', country: '中国', offset: 'UTC+08:00' }, { timezone: 'America/Toronto', name: '多伦多', country: '加拿大', en: 'Toronto', offset: 'UTC-05:00' }];
  else try { items = (await (await fetch('/api/timezone?q=' + encodeURIComponent(q), { cache: 'no-store' })).json()).items || []; } catch (e) { /* 留着上次的 */ }
  const cur = tz.cur && tz.cur.timezone;
  $('tzList').innerHTML = items.map(x => `<button data-tz="${esc(x.timezone)}" class="${x.timezone === cur ? 'on' : ''}"><b>${esc(x.name || x.label || x.timezone)}</b>` +
    `<small>${esc([x.country, x.en].filter(Boolean).join(' · '))}${x.dst ? ' · 夏令时' : ''}</small><i>${esc(x.local_time ? x.local_time.slice(11) + ' · ' : '')}${esc(x.offset || '')}</i></button>`).join('') || '<p class="opt-note">没找到，换个写法试试（英文城市名、UTC+9）</p>';
}
$('tzBtn').addEventListener('click', () => {
  const open = $('tzPick').hidden;
  $('tzPick').hidden = !open; $('tzBtn').textContent = open ? '收起' : '换一个';
  if (open) { $('tzIn').value = ''; tzSearch(); }
});
$('tzIn').addEventListener('input', () => { clearTimeout(tz.timer); tz.timer = setTimeout(tzSearch, 250); });
$('tzList').addEventListener('click', async e => {
  const b = e.target.closest('[data-tz]');
  if (!b || DEMO !== null) return;
  if (tz.cur && b.dataset.tz === tz.cur.timezone) return;
  b.disabled = true;
  const r = await postJson('/api/timezone', { timezone: b.dataset.tz });
  if (r.ok) { toast(r.deferred_reload ? '时区改好了，通话或投屏结束后屏幕重开一下' : '时区改好了，屏幕马上重开一下'); tz.cur = r; $('tzPick').hidden = true; $('tzBtn').textContent = '换一个'; tzLoad(); }
  else { b.disabled = false; toast(r.error || '没改成', 'error'); }
});

/* 设置里那几张要问一下才知道显不显示、长什么样的卡片，页面一打开就先问好：点开设置时它们已经在原位，不会过半秒才冒出来、
   把下面的卡片往下推一大截（2026-12-13 书房逐帧实测：USB 卡片 327 毫秒才出来，整页长了 278 像素）。开着设置时照旧定时刷新 */
// 语音（音色表）、网络（DNS 和代理）、家人（对讲）几页同样：先取一次，点进去时内容已经排好，再刷新也只是原地换字
if (DEMO === null) setTimeout(() => {
  if (activePanel() !== 'settings/system') loadUsb();
  tzLoad(); loadVoice().catch(() => {}); ncLoad();
  if (typeof loadCallInfo === 'function') loadCallInfo();
}, 1500);
