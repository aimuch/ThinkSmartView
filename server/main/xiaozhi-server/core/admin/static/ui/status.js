"use strict";
// ---------- 状态 ----------

const MODULE_PAGES = { LLM: "llm", ASR: "asr", TTS: "tts", Intent: "intent" };
const MODULE_TITLES = { LLM: "大模型", ASR: "语音识别", TTS: "语音合成", Intent: "意图识别" };
const INTENT_LABEL = { nointent: "不用插件", function_call: "用插件" };

function duration(sec) {
  if (sec < 60) return "刚刚连接";
  if (sec < 3600) return `已连接 ${Math.floor(sec / 60)} 分钟`;
  return `已连接 ${Math.floor(sec / 3600)} 小时 ${Math.floor((sec % 3600) / 60)} 分`;
}

const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
// 数字从 0 数上去（Arc 的 count-up）：480ms，ease-enter；减少动效时直接显示
function countUp(el) {
  const target = Number(el.dataset.count), fmt = (v) => (el.dataset.dec ? v.toFixed(+el.dataset.dec) : Math.round(v)) + (el.dataset.unit || "");
  if (REDUCED || !isFinite(target) || target === 0) { el.textContent = (el.dataset.pre || "") + fmt(target || 0); return; }
  const t0 = performance.now(), ease = (x) => 1 - Math.pow(1 - x, 4);
  const step = (t) => { const x = Math.min(1, (t - t0) / 480); el.textContent = (el.dataset.pre || "") + fmt(target * ease(x)); if (x < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}
function uptimeText(sec) {
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  return d ? `${d} 天 ${h} 小时` : h ? `${h} 小时 ${m} 分` : `${m} 分钟`;
}
function ago(now, ts) {
  const s = Math.max(0, now - ts);
  return s < 60 ? `${s} 秒前` : s < 3600 ? `${Math.floor(s / 60)} 分钟前` : s < 86400 ? `${Math.floor(s / 3600)} 小时前` : `${Math.floor(s / 86400)} 天前`;
}

// 状态页（设计画布第 68 块）：先回答「有没有事要我管」（横幅、要处理），再看四个数字和小折线、设备、最近 24 小时、最近发生的
let statusExtra = { latest: "", turns: {}, names: {} };
// 小折线：每小时一个点。外面包一层 .spark-wrap，鼠标或手指停上去看那一小时的数字（竖线、圆点和提示，bindSpark）。
// kind：dev 几台在线、turn 几句、ms 几秒、money 钱；since：第一格是几点（秒）
function sparkSvg(vals, color, kind = "turn", since = 0, sym = "") {
  const xs = vals.map((v) => (v == null ? null : +v)), nums = xs.filter((v) => v != null);
  if (nums.length < 2) return '<svg class="spark" viewBox="0 0 100 30" preserveAspectRatio="none"></svg>';
  const mx = Math.max(...nums) || 1, mn = Math.min(0, ...nums), n = xs.length - 1;
  const yv = (v) => 28 - ((v - mn) / (mx - mn || 1)) * 24, y = (v) => yv(v).toFixed(1);
  let d = "", area = "", pen = false, first = null, last = null;
  xs.forEach((v, i) => {
    const x = ((i / n) * 100).toFixed(1);
    if (v == null) { pen = false; return; }
    d += `${pen ? "L" : "M"}${x} ${y(v)} `; pen = true;
    if (first == null) first = x; last = x;
  });
  area = `${d.replace(/M/g, "L").replace(/^L/, "M")}L${last} 30 L${first} 30 Z`;
  const data = JSON.stringify({ v: xs, y: xs.map((v) => (v == null ? null : +yv(v).toFixed(1))), k: kind, t: since, s: sym });
  return `<div class="spark-wrap" style="--spark:${color}" data-spark="${esc(data)}">`
    + `<svg class="spark" viewBox="0 0 100 30" preserveAspectRatio="none" aria-hidden="true"><path d="${area}" fill="${color}" opacity=".14"/><path d="${d}" fill="none" stroke="${color}" stroke-width="1.6" vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-linecap="round"/></svg>`
    + '<i class="spark-guide"></i><i class="spark-dot"></i><span class="spark-tip" role="status"></span></div>';
}
const SPARK_FMT = { dev: (v) => `${v} 台在线`, turn: (v) => `${v} 句`, ms: (v) => `${(v / 1000).toFixed(1)} 秒`, money: (v, sym) => `${sym}${v.toFixed(2)}` };
function bindSpark(w) {
  const d = JSON.parse(w.dataset.spark), n = d.v.length - 1, guide = w.querySelector(".spark-guide"), dot = w.querySelector(".spark-dot"), tip = w.querySelector(".spark-tip");
  const show = (e) => {
    const r = w.getBoundingClientRect(), i = Math.max(0, Math.min(n, Math.round(((e.clientX - r.left) / r.width) * n))), v = d.v[i], x = (i / n) * 100;
    const h = new Date((d.t + i * 3600) * 1000).getHours();
    tip.textContent = `${String(h).padStart(2, "0")}:00 · ${v == null ? "没有记录" : SPARK_FMT[d.k](v, d.s)}`;
    guide.style.left = `${x}%`;
    dot.hidden = v == null;
    if (v != null) { dot.style.left = `${x}%`; dot.style.top = `${(d.y[i] / 30) * 100}%`; }
    const half = tip.offsetWidth / 2, px = (x / 100) * r.width;   // 提示框贴到卡片边上时往里收，不出卡片
    tip.style.left = `${Math.max(half - 8, Math.min(r.width - half + 8, px))}px`;
    w.classList.add("on");
    clearTimeout(w._hide);   // 手指点的：抬手时浏览器马上发 pointerleave，所以提示留 2.5 秒；手指在线上左右滑能一格格看
    if (e.pointerType !== "mouse") w._hide = setTimeout(() => w.classList.remove("on"), 2500);
  };
  w.addEventListener("pointermove", show);
  w.addEventListener("pointerdown", show);
  w.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") w.classList.remove("on"); });
}
const verLess = (a, b) => { const p = (v) => String(v || "").split(".").map((x) => parseInt(x, 10) || 0); const x = p(a), y = p(b);
  for (let i = 0; i < Math.max(x.length, y.length); i++) { if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) < (y[i] || 0); } return false; };
async function renderStatus(root) {
  const ticket = page.ticket;
  const [s, dev] = await Promise.all([api("status"), api("devices")]);
  if (page.name !== "status" || ticket !== page.ticket) return;
  setOnline(dev);
  const H = s.health || { rows: {}, latency: { hours: [] }, online: [], events: [] };
  const cost = s.cost || {}, cur = Object.keys(cost.today || {})[0] || "CNY", sym = (cost.currencies || {})[cur] || "¥";
  const today = (cost.today || {})[cur] || 0, month = (cost.month || {})[cur] || 0;
  const seen = dev.seen || [], live = seen.filter((d) => d.state !== "offline");
  const names = Object.fromEntries(seen.map((d) => [d.device_id, d.name || d.device_id]));
  statusExtra = { latest: s.latest_client || "", turns: s.device_turns || {}, names };
  const stage = Object.fromEntries((s.stages || []).map((x) => [x.id, x]));
  // 要处理：网关给的（离线设备、连不上的服务、开着没填的）+ 没过的环境自检
  const att = [...(s.attention || []), ...s.checks.filter((c) => c.level !== "ok").map((c) => ({ level: c.level === "error" ? "bad" : "warn", text: c.name, sub: c.detail, page: "", action: "" }))];
  const okChecks = s.checks.filter((c) => c.level === "ok").length;
  const sec = (v) => (v == null ? "—" : `${(v / 1000).toFixed(1)} 秒`);
  const lat = H.latency || {};
  const hourText = (i) => new Date(((H.since || s.hours_since || 0) + i * 3600) * 1000).getHours() + " 时";
  const rowLabel = { asr: ["语音识别", "mic", stage.asr], llm: ["大模型", "spark", stage.llm], tts: ["语音合成", "vol", stage.tts], ext: ["外部服务", "grid", { value: "天气 · 电台 · 新闻 · 家里的系统 · 媒体" }] };
  const upRow = (k) => {
    const cells = (H.rows || {})[k] || [], [label, icon, st] = rowLabel[k];
    const ok = cells.reduce((a, c) => a + c[0], 0), bad = cells.reduce((a, c) => a + c[1], 0);
    return `<div class="st-up"><span class="row-ib ${k === "llm" ? "ai" : ""}">${svgIco(icon)}</span><span class="st-up-n"><b>${label}</b><small>${esc((st || {}).value || "")}</small></span>
      <span class="st-bars">${cells.map((c, i) => `<a href="#replay/${(H.since || s.hours_since || 0) + i * 3600}" aria-label="${label} ${hourText(i)} 运行回看" class="${c[1] ? (c[1] > c[0] ? "bad" : "half") : c[0] ? "ok" : ""}" title="${hourText(i)}：${c[0] + c[1] ? `成功 ${c[0]} 次${c[1] ? `、失败 ${c[1]} 次` : ""}` : "没用到"}"></a>`).join("")}</span>
      <span class="st-pct ${bad ? "bad" : ""}">${ok + bad ? `${Math.floor((ok / (ok + bad)) * 1000) / 10}%` : "—"}</span></div>`;
  };
  const evIcon = { start: "update", online: "dev", offline: "dev", update: "update", error: "bolt", ok: "shield", album: "image" };
  const when = (t) => { const d = new Date(t * 1000), n = new Date(); const hm = d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
    return d.toDateString() === n.toDateString() ? hm : `${d.getMonth() + 1}/${d.getDate()} ${hm}`; };
  const addr = [["OTA", s.addresses.ota], ["后台", s.addresses.admin]];
  root.innerHTML = `
    <div class="page-head"><div><h1>状态</h1><p class="sub"><span data-brand-name>小麦网关</span> · ${esc(s.addresses.ip)} · 已运行 ${uptimeText(s.uptime || 0)}</p></div>
      <div class="r" style="display:flex;gap:8px"><a class="btn" href="#replay">运行回看</a><button class="btn" id="copy-ota">复制 OTA 地址</button><button class="btn" id="refresh">刷新</button></div></div>
    <div class="st-banner ${att.some((a) => a.level === "bad") ? "bad" : att.length ? "warn" : "ok"}">
      <span class="sec-ib">${svgIco(att.length ? "bolt" : "shield")}</span>
      <div class="st-banner-t"><b>${att.length ? `${att.length} 件事要处理` : "一切正常"}</b>
        <small>${live.length} / ${seen.length || 0} 台设备在线 · 环境自检 ${okChecks}/${s.checks.length} 项正常${s.turns_today ? ` · 今天说了 ${s.turns_today} 句` : ""}</small></div>
      <span class="st-chips">${att.slice(0, 4).map((a, i) => `<button class="st-chip ${a.level}" data-att="${i}">${esc(a.text.length > 14 ? a.text.slice(0, 13) + "…" : a.text)}</button>`).join("")}</span></div>
    <div class="st-kpis">
      <div class="card st-kpi"><small>在线设备</small><b>${live.length}<i> / ${seen.length}</i></b><em>${live.some((d) => d.state === "talking") ? "有设备在对话" : live.length ? "待机中" : seen.length ? "都不在线" : "设备开机后 10 秒内出现"}</em>${sparkSvg(H.online || [], "var(--ok)", "dev", H.since || s.hours_since || 0)}</div>
      <div class="card st-kpi"><small>今天说了</small><b data-count="${s.turns_today || 0}" data-unit=" 句"></b><em>所有设备、所有模型</em>${sparkSvg(s.hours || [], "var(--accent)", "turn", H.since || s.hours_since || 0)}</div>
      <div class="card st-kpi"><small>说完到开始回话</small><b>${sec(lat.today)}</b><em>${lat.n ? `今天 ${lat.n} 句的中位数${lat.yesterday ? ` · 昨天 ${sec(lat.yesterday)}` : ""}` : "今天还没有记录"}</em>${sparkSvg(lat.hours || [], "#8b5cf6", "ms", H.since || s.hours_since || 0)}</div>
      <div class="card st-kpi"><small>今天的费用</small><b data-count="${today}" data-pre="${esc(sym)}" data-dec="2"></b><em>本月 ${esc(sym)}${month.toFixed(2)}</em>${sparkSvg(s.spend_hours || [], "var(--warn)", "money", H.since || s.hours_since || 0, sym)}</div>
    </div>
    <div class="st-two">
      <div class="card st-card"><div class="st-h"><span class="sec-ib">${svgIco("dev")}</span><b>设备</b><span class="muted small">待机时每 10 秒一次心跳</span><a class="st-more" href="#devices">设备设置 ›</a></div><div id="devices"></div></div>
      <div class="card st-card"><div class="st-h"><span class="sec-ib st-warn-ib">${svgIco("fix")}</span><b>要处理</b><span class="muted small">处理完就不在这里了</span></div>
        ${att.length ? att.map((a, i) => `<div class="st-att"><span class="sv-dot ${a.level === "bad" ? "bad" : "warn"}"></span><span class="st-att-t"><b>${esc(a.text)}</b>${a.sub ? `<small>${esc(a.sub)}</small>` : ""}</span>
          ${a.page ? `<button class="btn sm" data-att="${i}">${esc(a.action || "去看看")} ›</button>` : ""}</div>`).join("") : '<p class="muted small" style="margin:8px 0 0">没有要处理的事。</p>'}
        <details class="st-checks"><summary>环境自检 ${okChecks}/${s.checks.length} 项正常</summary>
          ${s.checks.map((c) => `<div title="${esc(c.detail)}"><span class="dot ${esc(c.level)}"></span>${esc(c.name)}<span class="d">${esc(c.detail)}</span></div>`).join("")}</details></div>
    </div>
    <div class="card st-card"><div class="st-h"><span class="sec-ib">${svgIco("bars")}</span><b>最近 24 小时</b><span class="muted small">每小时一根：绿的都成功，红的那一小时失败多，黄的有失败；灰的没用到</span></div>
      ${["asr", "llm", "tts", "ext"].map(upRow).join("")}
      <div class="st-axis"><span>24 小时前</span><span>现在</span></div></div>
    <div class="st-two even">
      <div class="card st-card"><div class="st-h"><span class="sec-ib">${svgIco("history")}</span><b>最近发生的</b><span class="muted small">留 7 天</span></div>
        ${(H.events || []).length ? H.events.slice(0, 12).map((e) => `<div class="st-ev"><span class="t">${when(e.t)}</span><span class="row-ib sm">${svgIco(evIcon[e.kind] || "history")}</span>
          <span>${e.device ? `<b>${esc(names[e.device] || e.device)}</b> ` : ""}${esc(e.text)}</span></div>`).join("") : '<p class="muted small" style="margin:8px 0 0">还没有记录。设备上线下线、更新、服务连不上和恢复都会记在这里。</p>'}</div>
      <div class="card st-card"><div class="st-h"><span class="sec-ib">${svgIco("lan")}</span><b>连接地址</b><span class="muted small">设备配网时填 OTA 地址</span></div>
        <div class="u-addr st-addr">${addr.map(([k, v]) => `<span class="k">${k}</span><code>${esc(v)}</code><button class="btn sm copy" data-copy="${esc(v)}">复制</button>`).join("")}</div></div>
    </div>`;
  applyBrand();
  root.querySelectorAll("[data-count]").forEach(countUp);
  root.querySelectorAll(".spark-wrap").forEach(bindSpark);
  root.querySelectorAll("[data-att]").forEach((b) => (b.onclick = () => { const a = att[+b.dataset.att]; if (a && a.page) location.hash = "#" + a.page; }));
  root.querySelectorAll("[data-copy]").forEach((b) => (b.onclick = () => copyText(b.dataset.copy)));
  $("copy-ota").onclick = () => copyText(s.addresses.ota);
  $("refresh").onclick = (e) => busy(e.target, () => openPage("status", true));
  renderDevices(dev);
  // 平时每 5 秒查一次；有设备在做表情测试时每 1.5 秒查一次，让进度跟上设备屏幕
  let last = Date.now();
  page.timer = setInterval(async () => {
    const testing = (lastDevices?.devices || []).some((d) => d.emotion_test && d.emotion_test.running);
    if (document.hidden || (!testing && Date.now() - last < 5000)) return;
    last = Date.now();
    try { const d = await api("devices", undefined, true); if (page.ticket !== ticket) return; setOnline(d); renderDevices(d); }
    catch (e) { if (page.ticket !== ticket) return; onDevicesError(e); if (isOffline(e)) devicesOffline(); }
  }, 1500);
}

let lastDevices = null;  // 最近一次查到的设备，状态页据此决定多久再查
// 连不上服务时不能继续显示上一次的列表，否则侧边栏说"连不上服务"，这里还列着设备
function devicesOffline() {
  const box = $("devices");
  if (!box || box.dataset.key === "offline") return;
  box.dataset.key = "offline";
  box.innerHTML = '<div class="panel muted">连不上服务，设备列表暂停更新。服务恢复后会自动刷新。</div>';
}
const STATE_PILL = { talking: '<span class="spill">对话中</span>', idle: '<span class="spill idle">待机</span>', offline: '<span class="spill off">离线</span>' };
function renderDevices(dev) {
  lastDevices = dev;
  const box = $("devices");
  if (!box) return;
  const conn = Object.fromEntries((dev.devices || []).map((d) => [d.device_id, d]));
  const rows = (dev.seen || []).length ? dev.seen : (dev.devices || []).map((d) => ({ device_id: d.device_id, state: "talking", last_seen: dev.now }));
  if (deviceDrawer) renderDeviceDrawer(dev);
  if (!rows.length) {
    box.dataset.key = "";
    box.innerHTML = '<div class="panel muted">还没有设备。设备开机后 10 秒内出现在这里（客户端 0.1.625 起；更早的版本只在对话时出现）。</div>';
    return;
  }
  const key = JSON.stringify(rows.map((r) => [r.device_id, r.name, r.state, r.version, (conn[r.device_id] || {}).model_label, (conn[r.device_id] || {}).session_id]));
  if (box.dataset.key === key) {  // 只更新时间，避免重绘打断点击
    box.querySelectorAll("[data-ago]").forEach((el) => (el.textContent = ago(dev.now, +el.dataset.ago)));
    box.querySelectorAll("[data-since]").forEach((el) => (el.textContent = duration(dev.now - +el.dataset.since)));
    return;
  }
  box.dataset.key = key;
  const X = statusExtra;
  box.innerHTML = rows.map((r) => { const c = conn[r.device_id], old = X.latest && r.version && verLess(r.version, X.latest), n = X.turns[r.device_id] || 0;
    return `<div class="st-dev"><span class="row-ib">${svgIco("dev")}<span class="sv-dot ${r.state === "offline" ? "" : "ok"}"></span></span>
      <span class="st-dev-n" title="${esc(r.device_id)}"><b>${esc(r.name || r.device_id || "未知设备")}</b><small>${c && c.home ? esc(c.home) + " · " : ""}${c ? `连着 <span data-since="${c.connected_at}">${duration(dev.now - c.connected_at)}</span>${c.model_label ? " · " + esc(c.model_label) : ""}` : `<span data-ago="${r.last_seen}">${ago(dev.now, r.last_seen)}</span>`}</small></span>
      ${STATE_PILL[r.state] || ""}<span class="mono st-ver">${esc(r.version || "—")}${old ? ' <span class="pill st-upd" title="网关上发布了 ' + esc(X.latest) + '">能更新</span>' : ""}</span>
      <span class="muted small st-n">${n ? `今天 ${n} 句` : ""}</span>
      <span>${c ? `<button class="btn sm" data-sid="${esc(c.session_id)}">详情 ›</button>` : ""}</span></div>`; }).join("");
  box.querySelectorAll("[data-sid]").forEach((b) => (b.onclick = () => {
    deviceDrawer = b.dataset.sid;
    openDrawer("", "");
    openDrawer.onclose = () => { deviceDrawer = null; };
    renderDeviceDrawer(lastDevices);
  }));
}

// 在线设备的详情（设计画布第 9 块 C）：模型、住宅地址、连接时长、表情测试
let deviceDrawer = null;
function renderDeviceDrawer(dev) {
  const d = (dev.devices || []).find((x) => x.session_id === deviceDrawer);
  if (!d) { $("drawer-title").textContent = "设备已断开"; $("drawer-body").innerHTML = '<p class="muted">这台设备已经断开连接。</p>'; return; }
  const t = d.emotion_test, running = t && t.running, url = `devices/${encodeURIComponent(d.session_id)}/`;
  const progress = !t ? "点一个表情单独发送，或者依次播放全部，对照设备屏幕看哪些有变化。"
    : running ? `正在依次播放：第 ${t.index}/${t.total} 个 ${t.emoji} ${esc(t.emotion)}`
    : t.stopped ? `已停止（播放到第 ${t.index}/${t.total} 个）。` : "依次播放已结束。";
  const sig = JSON.stringify([d.session_id, d.model_label, d.home, t]);
  $("drawer-title").textContent = d.device_id || "未知设备";
  if ($("drawer-body").dataset.sig === sig) {
    $("drawer-body").querySelectorAll("[data-since]").forEach((el) => (el.textContent = duration(dev.now - +el.dataset.since)));
    return;
  }
  $("drawer-body").dataset.sig = sig;
  $("drawer-body").innerHTML = `
    <div class="dkv"><span>当前模型</span><b>${esc(d.model_label || "默认")}</b><span>住宅地址</span><b>${esc(d.home || "没设（用「查天气」里的设备所在地）")}</b>
      <span>IP</span><b class="mono">${esc(d.ip || "")}</b><span>连接时长</span><b data-since="${d.connected_at}">${duration(dev.now - d.connected_at)}</b></div>
    <div><b>表情测试</b><p class="muted small" style="margin:6px 0 0">${progress}</p>
      <div class="emogrid">${dev.emotions.map((e) => `<button class="emo ${running && t.emotion === e.emotion ? "now" : ""}" data-emo="${e.emotion}">
        <span>${e.emoji}</span><small>${esc(e.label)}</small></button>`).join("")}</div>
      <div class="actions" style="justify-content:flex-start">
        <button class="btn sm primary" data-act="all" ${running ? "disabled" : ""}>依次播放全部（每个 2 秒）</button>
        <button class="btn sm" data-act="stop" ${running ? "" : "disabled"}>停止</button></div></div>`;
  const body = $("drawer-body"), refresh = async () => { body.dataset.sig = ""; renderDevices(await api("devices")); };
  body.querySelector('[data-act="all"]').onclick = (e) => busy(e.target, async () => {
    try { await api(url + "emotion-test", {}); await refresh(); } catch (err) { toast(err.message, true); } });
  body.querySelector('[data-act="stop"]').onclick = (e) => busy(e.target, async () => {
    try { await api(url + "emotion-test/stop", {}); await refresh(); } catch (err) { toast(err.message, true); } });
  body.querySelectorAll("[data-emo]").forEach((b) => (b.onclick = async () => {
    try { await api(url + "emotion", { emotion: b.dataset.emo }); toast(`已发送 ${b.querySelector("span").textContent} ${b.dataset.emo}`); await refresh(); }
    catch (err) { toast(err.message, true); }
  }));
}

// ---------- 工作原理 ----------

const SOURCE_PILL = { "服务端": "ok", "Claude Code": "warn" };
let selStage = "llm";   // 默认选中「大模型」
// 工作原理：说完到开始回话每段花了多久（设计画布第 78 块）
const STAGE_META = [["asr", "识别", "#38bdf8", "asr"], ["prep", "理解", "#a78bfa", "commands"], ["llm", "大模型", "#f59e0b", "llm"], ["tts", "合成", "#34d399", "tts"]];
let timingWin = "day";
const secs = (ms) => (ms == null ? "—" : ms < 1000 ? `${ms} 毫秒` : `${(ms / 1000).toFixed(1)}s`);
function stageChip(timing, id) {
  const k = { asr: "asr", llm: "llm", tts: "tts", q: "prep", cmd: "prep" }[id];
  const s = k && timing && timing[timingWin] && timing[timingWin].stages[k];
  if (!s || s.median == null) return "";
  const m = STAGE_META.find((x) => x[0] === k);
  return `<em class="st-chip" style="--c:${m[2]}">${(s.median / 1000).toFixed(1)}s</em>`;
}
function timingHtml(timing, by) {
  const w = timing && timing[timingWin];
  const tabs = `<span class="tm-tabs">${[["day", "24 小时"], ["week", "7 天"]].map(([k, n]) => `<button class="pill ${k === timingWin ? "on" : ""}" data-twin="${k}">${n}</button>`).join("")}</span>`;
  if (!w || !w.n) return `<div class="card u-panel tm"><div class="h">说完到开始回话<span>每段花了多久</span>${tabs}</div>
    <p class="muted small" style="margin:0">${timingWin === "day" ? "最近 24 小时" : "最近 7 天"}还没有对话记录（升级网关以后的对话才分段记）。说几句话再来看。</p></div>`;
  const S = w.stages, med = STAGE_META.map(([k]) => S[k].median || 0), sum = med.reduce((a, b) => a + b, 0) || 1;
  const slow = STAGE_META.reduce((a, m, i) => (med[i] > med[a] ? i : a), 0);
  const bar = `<div class="tm-bar">${STAGE_META.map(([k, n, c], i) => med[i] ? `<i style="flex:${med[i]};background:${c}">${med[i] / sum > 0.12 ? `${n} ${secs(med[i])}` : ""}</i>` : "").join("")}</div>`;
  const sub = { asr: (by.asr && by.asr.value) || "", prep: "口令、意图、记忆", llm: ((by.llm && by.llm.value) || "") + (w.tool ? " · 含工具" : ""), tts: (by.tts && by.tts.value) || "" };
  const cards = STAGE_META.map(([k, n, c, page], i) => `<button class="tm-card ${i === slow ? "slow" : ""}" data-goto="${page}" title="去${n}的设置">
      <span class="tm-k"><u style="background:${c}"></u>${n}${i === slow ? "<em>最慢</em>" : ""}</span><b>${secs(S[k].median)}</b>
      <small>${esc(sub[k])}${S[k].p90 != null ? ` · 慢的时候 ${secs(S[k].p90)}` : ""}</small></button>`).join("");
  const maxT = Math.max(...w.recent.map((r) => (r.asr || 0) + (r.prep || 0) + (r.llm || 0) + (r.tts || 0)), 1);
  const recent = w.recent.map((r) => {
    const tot = (r.asr || 0) + (r.prep || 0) + (r.llm || 0) + (r.tts || 0), d = new Date(r.t * 1000);
    return `<div class="tm-row"><span>${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}${r.llm == null ? " · 口令" : r.tool ? " · 工具" : ""}</span>
      <div class="tm-mini" style="width:${Math.max(4, (tot / maxT) * 100)}%">${STAGE_META.map(([k, , c]) => r[k] ? `<i style="flex:${r[k]};background:${c}"></i>` : "").join("")}</div><b>${secs(tot)}</b></div>`;
  }).join("");
  // 细分（health.py 的 DETAILS）：升级网关以后的对话才有
  const D = w.details || {}, detail = [["quiet", "判断说完之前等的静音"], ["gather", "大模型开口到凑齐第一句"], ["synth", "第一句开始合成到出声"]]
    .filter(([k]) => D[k] && D[k].n).map(([k, n]) => `${n} <b>${secs(D[k].median)}</b>（慢的时候 ${secs(D[k].p90)}）`).join(" · ");
  return `<div class="card u-panel tm"><div class="h">说完到开始回话 <b class="tm-total">${secs(w.total.median)}</b>
      <span>${timingWin === "day" ? "最近 24 小时" : "最近 7 天"}的中位数 · ${w.n} 次对话${w.local ? `（${w.local} 次是口令，没问大模型）` : ""} · 慢的时候 ${secs(w.total.p90)}</span>${tabs}</div>
    ${bar}<div class="tm-cards">${cards}</div>${detail ? `<p class="muted small" style="margin:10px 16px 0">细分：${detail}</p>` : ""}
    <div class="tm-recent"><div class="muted small">最近几次 · 一格一段，颜色同上；只记时间，不记说了什么。判断「说完」等的静音、设备放出来的延迟不在里面；连这些一起算的「说完到出声」看设备页每台的设备健康。</div>${recent}</div></div>`;
}
async function renderHow(root) {
  const d = await api("pipeline");
  const f = d.flow, p = d.prompt, m = p.marks;
  const markRe = new RegExp(`${m.start}(\\w+)${m.sep}([\\s\\S]*?)${m.end}`, "g");
  const highlight = (text) => esc(text).replace(markRe, (_, name, value) => {
    const label = p.var_labels[name] || name;
    if (name === "base_prompt") return `<mark class="persona"><i>${esc(label)}</i>${value}</mark>`;
    return value.trim() ? `<mark title="${esc(name)}"><i>${esc(label)}</i>${value}</mark>` : `<mark title="${esc(name)}"><i>${esc(label)}</i>（空）</mark>`;
  });
  const plain = (text) => text.replace(markRe, (_, name, value) => value);
  // 泳道图（设计画布第 67 块）：设备、网关、云端（或局域网）三条道；每一步放在它发生的那条道上，岔路也画出来
  const by = Object.fromEntries(f.stages.map((x) => [x.id, x]));
  const cloud = (x) => x && /需要联网|云端/.test(x.hint || "");
  const lan = (x) => x && /Ollama|LM Studio|Magpie|局域网/.test((x.value || "") + (x.hint || ""));
  const agent = (x) => x && /DSH|Claude|Grok Bot/.test(x.value || "");
  const rt = f.route || {}, C = rt.commands, T = rt.tools;
  const vp = (f.branches || []).find((x) => x.id === "voiceprint"), calls = (f.branches || []).find((x) => x.id === "calls");
  const cmdOn = !!(C && C.enabled), toolsOn = !!(T && T.mode === "function_call" && T.plugins.length && !T.locked);
  const LANES = [{ name: "设备", icon: "dev", c: "var(--ok)" }, { name: "网关", icon: "server", c: "var(--accent)" },
    { name: lan(by.llm) || lan(by.asr) || lan(by.tts) ? "云端 / 局域网" : "云端", icon: "cloud", c: "#a78bfa" }];
  const laneOf = (x) => (x && (cloud(x) || lan(x)) ? 2 : 1);
  const N = [];   // { id, lane, col, icon, title, value, hint, page, opt, ai, dia }
  N.push({ id: "wake", lane: 0, col: 1, icon: "ear", title: "唤醒", value: "「小麦小麦」", hint: "设备上的唤醒词，网关再听一遍确认；唤醒词在设备的设置里改", page: null });
  if (by.listen) N.push({ ...by.listen, lane: 0, col: 1, icon: "mic" });
  let col = 2;
  if (vp) N.push({ id: "who", lane: 1, col: col++, icon: "who", title: "认出是谁", value: vp.text, hint: "用声纹认出是家里谁在说；认出是孩子时用他的称呼、只放他能用的分区", page: "kids", opt: true });
  if (by.asr) N.push({ ...by.asr, lane: laneOf(by.asr), col: col++, icon: "text" });
  if (cmdOn) N.push({ id: "q", lane: 1, col: col++, dia: true, title: "口令？", value: "听懂了吗", hint: "网关先看是不是口令：是就直接做，不是才交给大模型", page: "commands" });
  if (cmdOn) N.push({ id: "cmd", lane: 1, col, icon: "bolt", title: "口令", value: `直接做 · ${C.builtin} 类${C.custom ? ` + ${C.custom} 条自己加的` : ""}`,
    hint: "开灯、几点了、定闹钟、放儿歌这类说法网关自己就懂，不经过大模型，最快", page: "commands" });
  if (by.llm) N.push({ ...by.llm, lane: agent(by.llm) ? 1 : 2, col, icon: "spark", ai: true,
    hint: (by.llm.hint ? by.llm.hint + "。" : "") + "听不懂的话交给它" + (toolsOn ? "；要查天气、放媒体、开家里的系统时调「工具」，拿到结果再回话" : "") + (calls ? `。句首叫名字换模型：${calls.text}` : "") });
  if (toolsOn) N.push({ id: "tools", lane: 1, col, icon: "tool", title: "工具", value: T.plugins.slice(0, 3).join("、") + (T.plugins.length > 3 ? ` 等 ${T.plugins.length} 个` : ""),
    hint: `大模型要用时调：${T.plugins.join("、")}`, page: "intent", opt: true });
  col++;
  if (by.tts) N.push({ ...by.tts, lane: laneOf(by.tts), col, icon: "vol" });
  if (by.play) N.push({ ...by.play, lane: 0, col, icon: "play" });
  col++;
  const cols = col - 1;
  N.forEach((x) => { x.where = LANES[x.lane].name; x.c = x.ai ? "#8b5cf6" : LANES[x.lane].c; });
  if (!N.some((x) => x.id === selStage)) selStage = by.llm ? "llm" : N[0].id;
  const nodeHtml = (x, list) => x.dia ? `<button class="sdia ${x.id === selStage ? "sel" : ""}" data-stage="${x.id}" data-node="${x.id}" style="--c:${x.c}"><span>${esc(x.title)}<small>${esc(x.value)}</small></span></button>`
    : `<button class="snode ${x.opt ? "opt" : ""} ${x.ai ? "ai" : ""} ${x.id === selStage ? "sel" : ""}" data-stage="${x.id}" ${list ? "" : `data-node="${x.id}"`} style="--c:${x.c}">
      <span class="ib">${svgIco(x.icon)}</span><span class="t"><b>${esc(x.title)}${stageChip(d.timing, x.id)}</b><span class="v" title="${esc(x.value || "")}">${esc(x.value || "")}</span></span>
      ${list ? `<span class="lt" style="--c:${LANES[x.lane].c}">${esc(LANES[x.lane].name.split(" ")[0])}</span>` : ""}</button>`;
  const cells = [];
  for (let l = 0; l < 3; l++) for (let c = 1; c <= cols; c++) {
    const xs = N.filter((x) => x.lane === l && x.col === c);
    if (xs.length) cells.push(`<div class="cell" style="grid-row:${l + 1};grid-column:${c + 1}">${xs.map((x) => nodeHtml(x)).join("")}</div>`);
  }
  // 线：主路灰色；口令那条绿色；经过大模型的紫色；大模型和工具之间来回是虚线
  const has = (id) => N.some((x) => x.id === id);
  const afterAsr = cmdOn ? "q" : "llm";
  const W = [["wake", "listen"], ["listen", has("who") ? "who" : "asr", "", "声音"], ...(has("who") ? [["who", "asr"]] : []), ["asr", afterAsr],
    ...(cmdOn ? [["q", "cmd", "var(--ok)", "是"], ["q", "llm", "#8b5cf6", "不是"], ["cmd", "tts", "var(--ok)", "要回话的"]] : []),
    ...(toolsOn ? [["llm", "tools", "#8b5cf6", "要用工具时", true]] : []), ["llm", "tts", "#8b5cf6"], ["tts", "play"]].filter((w) => has(w[0]) && has(w[1]));
  root.innerHTML = `
    <div class="page-head"><div><h1>工作原理</h1><p class="sub">说一句话之后会发生什么、可以怎么跟它说话。内容按当前配置生成，修改设置后会跟着变。</p></div></div>
    ${timingHtml(d.timing, by)}
    <div class="card u-panel" style="margin-top:0!important"><div class="h">一句话怎么走<span>点一步看说明，再点「去设置」</span></div>
      <div class="swim" id="swim" style="--cols:${cols}">
        ${LANES.map((L, i) => `<div class="lane l${i}" style="grid-row:${i + 1}"></div><div class="ln" style="grid-row:${i + 1};color:${L.c}">${svgIco(L.icon)}${esc(L.name)}</div>`).join("")}
        ${cells.join("")}<svg class="wires" id="wires" aria-hidden="true"></svg></div>
      <div class="slist">${N.filter((x) => !x.dia).map((x) => nodeHtml(x, true)).join("")}</div>
      <div class="hdetail" id="hdetail"></div></div>

    <div class="section-title">怎么跟它说话</div>
    <div class="tips">${f.tips.map((t) => `<div class="card tip"><b>${esc(t.title)}</b>
      <div class="say">${esc(t.say)}</div><div class="res">${esc(t.result)}</div></div>`).join("")}</div>

    <div class="section-title">发给大模型的提示词 <span class="muted small" style="font-weight:400">调人设、排查回答不对劲时用得上</span></div>
    <details class="prompt-all">
      <summary class="card"><b>发给 ${esc(p.llm)} 的内容</b><span class="pill">${p.segments.length} 段，按顺序拼在一起</span>
        <span class="toggle">展开 / 收起</span></summary>
      ${p.warnings.map((w) => `<div class="banner warn">${esc(w)}</div>`).join("")}
      ${p.segments.map((s, i) => `<details class="card seg-card pseg" ${s.collapsed ? "" : "open"}>
        <summary class="seg-head"><span class="no">${i + 1}</span><b>${esc(s.title)}</b>
          <span class="pill ${SOURCE_PILL[s.source] ?? ""}">来源：${esc(s.source)}</span><span class="pill">${esc(s.when)}</span>
          <span class="toggle">展开 / 收起</span></summary>
        <p class="seg-note">${esc(s.note)}</p>
        ${s.text ? `<pre class="prompt-text">${highlight(s.text)}</pre>
          <div class="actions" style="margin:0;padding:0 22px 14px"><button class="btn sm" data-copyseg="${i}">复制这段</button></div>` : ""}
      </details>`).join("")}
      ${p.actual ? `<details class="card seg-card pseg"><summary class="seg-head"><b>在线设备 ${esc(p.actual.device_id || "")} 实际使用的系统提示词</b>
          <span class="toggle">展开 / 收起</span></summary>
        <p class="seg-note">这是这台设备连接时真正生成的版本（第 ${p.segments.findIndex((s) => s.id === "base") + 1} 段），可以和上面的预览对照。</p>
        <pre class="prompt-text">${esc(p.actual.text)}</pre></details>` : ""}
    </details>

    <p class="how-foot">每一步为什么这样设计、连接和 Claude Code 进程什么时候启动和关闭、哪些记录会保存，见 GitHub 上的
      <a href="${esc(d.design_url)}" target="_blank" rel="noopener">设计细节 ↗</a>。</p>`;
  root.querySelectorAll("[data-twin]").forEach((b) => b.addEventListener("click", () => { timingWin = b.dataset.twin; renderHow(root); }));
  root.querySelectorAll(".tm-card[data-goto]").forEach((b) => b.addEventListener("click", () => { location.hash = "#" + b.dataset.goto; }));
  const wires = () => {
    const box = $("swim"), svg = $("wires");
    if (!box || !svg || !box.offsetWidth) return;
    box.querySelectorAll(".wl").forEach((x) => x.remove());
    const o = box.getBoundingClientRect(), r = (id) => { const e = box.querySelector(`[data-node="${id}"]`); if (!e) return null; const q = e.getBoundingClientRect();
      return { l: q.left - o.left, r: q.right - o.left, t: q.top - o.top, b: q.bottom - o.top, cx: (q.left + q.right) / 2 - o.left, cy: (q.top + q.bottom) / 2 - o.top }; };
    const out = [], labels = [];
    W.forEach(([from, to, color, label, both], i) => {
      const A = r(from), B = r(to);
      if (!A || !B) return;
      let d, lx, ly;
      if (Math.abs(A.cx - B.cx) < 30) { d = `M${A.cx} ${B.cy > A.cy ? A.b : A.t} V${B.cy > A.cy ? B.t - 2 : B.b + 2}`; lx = A.cx + 8; ly = (A.cy + B.cy) / 2 - 7; }
      else if (Math.abs(A.cy - B.cy) < 4) { d = `M${A.r} ${A.cy} H${B.l - 2}`; lx = (A.r + B.l) / 2 - 10; ly = A.cy - 18; }
      else if (B.l > A.r + 8) { const mx = Math.round((A.r + B.l) / 2); d = `M${A.r} ${A.cy} H${mx} V${B.cy} H${B.l - 2}`; lx = mx + 6; ly = (A.cy + B.cy) / 2 - 7; }
      else if (B.cx > A.r) { d = `M${A.r} ${A.cy} H${B.cx} V${B.cy > A.cy ? B.t - 2 : B.b + 2}`; lx = B.cx + 6; ly = (A.cy + B.cy) / 2 - 7; }
      else { const sx = Math.round((A.l + A.r) / 2); d = `M${sx} ${A.cy > B.cy ? A.t : A.b} V${B.cy} H${B.r + 2}`; lx = sx + 6; ly = (A.cy + B.cy) / 2 - 7; }
      const c = color || "color-mix(in srgb, var(--muted) 80%, transparent)";
      out.push(`<path d="${d}" fill="none" style="stroke:${c};color:${c}" stroke-width="1.8" ${both ? 'stroke-dasharray="5 5" marker-start="url(#wa)"' : ""} marker-end="url(#wa)"/>`);
      if (label) labels.push(`<span class="wl" style="left:${lx}px;top:${ly}px;color:${c}">${esc(label)}</span>`);
    });
    svg.innerHTML = `<defs><marker id="wa" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5 0 10z" style="fill:context-stroke"/></marker></defs>${out.join("")}`;
    box.insertAdjacentHTML("beforeend", labels.join(""));
  };
  const detail = () => {
    const x = N.find((y) => y.id === selStage) || N[0];
    $("hdetail").innerHTML = `<b>${esc(x.title)}</b><span>${esc(x.where)}${x.value ? " · " + esc(x.value) : ""}${x.hint ? " · " + esc(x.hint) : ""}</span>
      ${x.page ? `<button class="btn sm" data-go="${esc(x.page)}">去设置 ›</button>` : ""}`;
    $("hdetail").querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => openPage(b.dataset.go)));
  };
  root.querySelectorAll("[data-stage]").forEach((b) => (b.onclick = () => {
    selStage = b.dataset.stage; root.querySelectorAll("[data-stage]").forEach((y) => y.classList.toggle("sel", y.dataset.stage === selStage)); detail();
  }));
  detail();
  requestAnimationFrame(wires);
  if (window.ResizeObserver && $("swim")) { const ro = new ResizeObserver(() => { if (!document.body.contains($("swim"))) return ro.disconnect(); wires(); }); ro.observe($("swim")); }
  root.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => openPage(b.dataset.go)));
  root.querySelectorAll("[data-copyseg]").forEach((b) => (b.onclick = () => copyText(plain(p.segments[+b.dataset.copyseg].text))));
}
