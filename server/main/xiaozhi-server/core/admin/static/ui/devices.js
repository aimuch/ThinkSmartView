"use strict";
// ---------- [xiaozhi-hub] 设备（设计画布第 19 块）：每台设备分别配置默认模型、音色、人设、插件 ----------

// 设备上报的对话状态（客户端 ui.status.state）
const HEALTH_STATE = { idle: "待机", connecting: "连接中", listening: "在听", thinking: "在想", speaking: "在说" };
const DV_STATE = { talking: '<span class="spill">对话中</span>', idle: '<span class="spill idle">待机</span>', offline: '<span class="spill off">离线</span>' };
let dvData = null;
async function renderDeviceSettings(root) {
  const d = dvData = await api("device-settings");
  const g = d.global;
  const ov = (text) => `<span class="dv-ov">${esc(text)}</span>`, inh = (text) => `<span class="dv-inh">跟着全局${text ? " · " + esc(text) : ""}</span>`;
  const modelText = (x) => x.model ? ov((d.options.models.find((m) => m.entry === x.model) || {}).label || x.model)
    : x.remembered ? `<span class="dv-inh">${esc(x.remembered_label)}（叫名字换的）</span>` : inh(g.model);
  const voiceText = (x) => { if (!x.tts) return inh(g.voice); const e = d.options.tts.find((t) => t.entry === x.tts.entry);
    const v = e && e.voices.find((y) => y.value === x.tts.voice); return ov(`${e ? e.label + " · " : ""}${v ? v.name : x.tts.voice}`); };
  const personaText = (x) => x.prompt ? ov((d.options.personas.find((p) => p.text === x.prompt) || { label: "自己写的" }).label) : inh("");
  const pluginText = (x) => x.plugins ? ov(pdCount(x.plugins)) : inh(`${g.plugins.length} 个`);
  root.innerHTML = `
    <div class="page-head"><div><h1>设备</h1><p class="sub">每台设备可以单独设默认模型、音色、人设、插件，没单独设的跟着全局。设备上的设置（唤醒词、外观、播报……）在设备自己的设置页改。</p></div></div>
    <div class="card u-panel" style="margin-top:0!important">${d.devices.length ? `<table class="u-table dv-table">
      <tr><th>设备</th><th>状态</th><th>默认模型</th><th>音色</th><th>人设</th><th>插件</th><th>版本</th></tr>
      ${d.devices.map((x) => `<tr data-dev="${esc(x.device_id)}"><td>${x.name ? `<b>${esc(x.name)}</b>` : '<span class="muted">没起名字</span>'}<span class="mono sub">${esc(x.device_id)}</span></td>
        <td>${DV_STATE[x.state] || ""}</td><td>${modelText(x)}</td><td>${voiceText(x)}</td><td>${personaText(x)}</td><td>${pluginText(x)}</td>
        <td class="mono">${esc(x.version || "—")}</td></tr>`).join("")}</table>`
      : '<div class="panel muted">还没有设备。设备第一次连上网关就会出现在这里。</div>'}</div>
    <p class="muted small">蓝字是这台单独设的，灰字是跟着全局。改完设备下一次对话就用上（设备每次叫醒都会重连）。全局的在「大模型」「语音合成」「意图识别」页。</p>`;
  root.querySelectorAll("[data-dev]").forEach((tr) => (tr.onclick = () => openDeviceDrawer(tr.dataset.dev, root)));
  renderWakeArbiter(root).then(() => renderGreetings(root));
  renderDeviceHealth(root);
}

// 设备健康上报、后台看屏幕（设计画布第 83 块，core/agent/device_health.py）：每台设备一张卡片，放在设备表下面
async function renderDeviceHealth(root) {
  let d;
  try { d = await api("device-health"); } catch (e) { return; }
  const box = document.createElement("div");
  box.className = "dh-grid";
  const table = root.querySelector(".dv-table") ? root.querySelector(".dv-table").closest(".card") : null;
  if (table) table.after(box); else root.append(box);
  const t = (s) => s ? new Date(s * 1000).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" }) : "—";
  const dur = (s) => { if (s == null) return "—"; const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return h >= 24 ? `${Math.floor(h / 24)} 天 ${h % 24} 小时` : h ? `${h} 小时 ${m} 分` : `${m} 分钟`; };
  const pct = (v, warn, bad) => v == null ? "—" : `<span class="${v >= bad ? "dh-bad" : v >= warn ? "dh-warn" : ""}">${v}%</span>`;
  const draw = () => {
    box.innerHTML = d.devices.length ? d.devices.map((x) => {
      const old = x.at && Date.now() / 1000 - x.at > 180;
      const restarts = Object.entries(x.restarts || {}).filter(([, n]) => n);
      const errs = (x.errors || []).slice().reverse();
      const view = x.view && x.view.view;
      const shot = x.screenshot_at ? `<img alt="屏幕截图" src="/admin/api/device-health/screenshot/${encodeURIComponent(x.device_id)}?t=${x.screenshot_at}">`
        : x.pending ? "正在等设备截图（最多 10 秒）…" : "还没有截图：点右上角「截一张」";
      return `<div class="card panel dh-card" data-dh="${esc(x.device_id)}">
        <div class="dh-top"><b>${esc(x.name || x.device_id)}</b>
          <span class="muted small">${x.version ? "客户端 " + esc(x.version) : ""}${x.system ? " · 系统层 " + esc(x.system) : ""}${x.at ? " · " + (old ? `<span class="dh-warn">上次报 ${t(x.at)}</span>` : `${t(x.at)} 报的`) : " · 还没报过（客户端 0.1.709 起）"}</span>
          <button class="btn sm" data-shot="${esc(x.device_id)}" style="margin-left:auto" ${x.pending ? "disabled" : ""}>${x.pending ? "正在截…" : "📷 截一张"}</button></div>
        <div class="dh-shot">${shot}</div>
        <div class="muted small">${x.screenshot_at ? `截于 ${t(x.screenshot_at)}` : ""}${view ? ` · 屏幕上是 ${esc(view)}` : ""}${x.screenshot_error ? ` · <span class="dh-bad">没截成：${esc(x.screenshot_error.text)}</span>` : ""}</div>
        ${x.at ? `<div class="dh-kv">
          <span>开机</span><span>${dur(x.uptime)} · 客户端 ${dur(x.client_uptime)}</span>
          <span>CPU</span><span>${pct(x.cpu, 60, 85)}${(x.top || []).length ? " · " + x.top.map((p) => `${esc(p.name)} ${p.cpu}%`).join(" · ") : ""}</span>
          <span>内存</span><span>${pct(x.mem, 80, 92)}</span>
          <span>温度</span><span>${x.temp != null ? `<span class="${x.temp >= 70 ? "dh-bad" : x.temp >= 55 ? "dh-warn" : ""}">${x.temp} ℃</span>` : "—"}</span>
          <span>网络</span><span>${x.wifi ? `Wi‑Fi${x.wifi.ssid ? "「" + esc(x.wifi.ssid) + "」" : ""} ${x.wifi.signal != null ? x.wifi.signal + " dBm" : ""}` : "—"}${x.hub_ms != null ? ` · 到网关 ${x.hub_ms} ms` : ""}</span>
          <span>状态</span><span>${esc(HEALTH_STATE[x.state] || x.state || "—")}${x.quiet && x.quiet.mute ? " · 静音中" : ""}${x.quiet && x.quiet.dnd ? " · 勿扰" + esc(x.quiet.dnd_text || "") : ""}</span>
          <span>出过错</span><span>${restarts.length ? '<span class="dh-warn">常驻循环重启：' + restarts.map(([k, n]) => `${esc(k)} ${n} 次`).join("、") + "</span>" : "常驻循环没重启过"}${errs.length ? ` · <span class="dh-warn">最近 ${errs.length} 条警告和错误</span>` : ""}</span>
        </div>` : ""}
        ${errs.length ? `<details><summary class="small">最近的警告和错误</summary><div class="dh-errs">${errs.map((e) =>
          `<div><span class="muted">${t(e.t)}</span><span class="${e.level === "error" ? "dh-bad" : "dh-warn"}">${esc(e.name)}</span><span>${esc(e.msg)}</span></div>`).join("")}</div></details>` : ""}
      </div>`;
    }).join("") : '<div class="card panel muted">设备升级到客户端 0.1.709 以后，每分钟会把健康状况报到这里。</div>';
    box.querySelectorAll("[data-shot]").forEach((b) => (b.onclick = () => shoot(b.dataset.shot)));
    box.querySelectorAll(".dh-shot img").forEach((img) => (img.onload = () => img.closest(".dh-shot").classList.toggle("tall", img.naturalHeight > img.naturalWidth)));
  };
  const shoot = async (device) => {
    const before = (d.devices.find((x) => x.device_id === device) || {}).screenshot_at;
    try { await api("device-health/screenshot", { device }); } catch (e) { return toast(e.message, true); }
    for (let i = 0; i < 20; i++) {
      try { d = await api("device-health"); } catch (e) { break; }
      draw();
      const x = d.devices.find((y) => y.device_id === device) || {};
      if (x.screenshot_at !== before || (x.screenshot_error && !x.pending)) break;
      await new Promise((r) => setTimeout(r, 1500));
    }
  };
  draw();
}

// 就近唤醒（设计画布第 55 块，core/agent/wake_arbiter.py）：卡片放在设备列表上面
async function renderWakeArbiter(root) {
  let d;
  try { d = await api("wake-arbiter"); } catch (e) { return; }
  const card = document.createElement("div");
  card.className = "card panel wa-card";
  const head = root.querySelector(".page-head");
  if (head) head.after(card); else root.prepend(card);
  const when = (t) => new Date(t * 1000).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  const draw = () => {
    card.innerHTML = `<div class="wa-head"><b>就近唤醒</b><span class="muted small">几台小麦同时听到唤醒词时，只让离你最近（听到的声音最大）的那台回答</span>
      <label class="switch" style="margin:0 0 0 auto"><input type="checkbox" id="wa-on" ${d.enabled ? "checked" : ""}><b>${d.enabled ? "开" : "关"}</b></label></div>
      <div class="wa-row ${d.enabled ? "" : "off"}">等多久 ${d.windows.map((w) => `<button class="btn sm ${w === d.window ? "primary" : ""}" data-wa="${w}">${w} 秒</button>`).join("")}
        <span class="muted small">越长越不容易两台一起响，唤醒后的「叮」也晚一点</span></div>
      ${d.history.length ? `<div class="wa-hist"><span class="muted small">最近</span><span></span>${d.history.map((h) => `<span class="small">${when(h.t)}</span><span class="small">${h.claims.map((c) =>
        `<span class="${c.win ? "wa-win" : "muted"}">${esc(c.name)} ${c.score} dB${c.win ? " ✓" : ""}</span>`).join("　")}${h.claims.length === 1 ? '　<span class="muted">（只有一台听到）</span>' : ""}</span>`).join("")}</div>`
        : '<p class="muted small" style="margin:6px 0 0">还没有记录：设备升级到 0.1.681 以后，喊一声「小麦小麦」这里就会列出每台听到的音量和选了谁。</p>'}`;
    card.querySelector("#wa-on").onchange = async (e) => { try { Object.assign(d, await api("wake-arbiter", { enabled: e.target.checked })); draw(); toast(d.enabled ? "就近唤醒打开了" : "就近唤醒关了：每台听到都会回答"); } catch (err) { toast(err.message, true); } };
    card.querySelectorAll("[data-wa]").forEach((b) => (b.onclick = async () => { try { Object.assign(d, await api("wake-arbiter", { window: +b.dataset.wa })); draw(); } catch (err) { toast(err.message, true); } }));
  };
  draw();
}

// ---------- [xiaozhi-hub] 外部服务（设计画布第 56 块，core/agent/services.py）：天气、电台、新闻、定位 ----------
async function renderServices(root) {
  let d = await api("services");
  const hm = (t) => new Date(t * 1000).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  const ms = (v) => (v == null ? "" : v < 1000 ? `${v} 毫秒` : `${(v / 1000).toFixed(1)} 秒`);
  const qwSkip = (w) => w.kind === "qweather" && !d.qweather_ready;
  const dotc = (s, on, skip) => on === false ? "" : skip ? "skip" : !s || !s.at ? "none" : s.ok ? "ok" : "bad";
  const dot = (s, on, skip, ico) => ico ? rowIco(ico, dotc(s, on, skip)) : `<span class="sv-dot ${dotc(s, on, skip)}"></span>`;
  const st = (s, on, skip) => on === false ? '<span class="sv-st">关着</span>' : skip ? '<span class="sv-st">没填 Key，跳过</span>'
    : !s || !s.at ? '<span class="sv-st">还没用过</span>'
    : s.ok ? `<span class="sv-st ok">${ms(s.ms)} · ${hm(s.at)}</span>`
    : `<span class="sv-st bad" title="${esc(s.err || "")}">${esc((s.err || "没连上").slice(0, 24))} · ${hm(s.at)}</span>`;
  const sw = (group, id, on) => `<label class="switch" style="margin:0" title="${on ? "关掉" : "打开"}"><input type="checkbox" data-tog="${group}" data-id="${esc(id)}" ${on ? "checked" : ""}></label>`;
  const tag = (custom) => `<span class="sv-tag ${custom ? "me" : "pre"}">${custom ? "自己加的" : "预设"}</span>`;
  let lineEdit = false;
  function counts() {
    const all = [...d.weather.filter((w) => !qwSkip(w)), ...d.radio, ...d.news.map((n) => ({ ...n, on: true })), { ...d.geoip },
                 ...(d.media || []).filter((m) => m.configured)];
    const on = all.filter((x) => x.on !== false);
    return { ok: on.filter((x) => x.status && x.status.ok).length, bad: on.filter((x) => x.status && x.status.at && !x.status.ok).length,
             off: all.length - on.length };
  }
  function weatherRows() {
    const n = d.weather.length, L = d.line;
    return d.weather.map((w, i) => `<div class="sv-row">
        <span class="sv-ord"><button data-mv="${i}" data-dir="-1" ${i === 0 ? "disabled" : ""} title="往前">▲</button><button data-mv="${i}" data-dir="1" ${i === n - 1 ? "disabled" : ""} title="往后">▼</button></span>
        ${dot(w.status, w.on, qwSkip(w), "weather")}
        <span class="sv-name"><b>${esc(w.name)}</b>${tag(w.custom)}<small class="${w.url ? "mono" : ""}">${w.url ? esc(w.url.replace(/^https?:\/\//, "")) + (w.note ? " · " + esc(w.note) : "") : esc(w.note)}</small></span>
        ${st(w.status, w.on, qwSkip(w))}
        <span class="sv-acts">${w.kind === "qweather"
          ? `<button class="btn sm" data-plugin="get_weather" data-label="查天气">${d.qweather_ready ? "改 Key" : "去填 Key"}</button>${d.qweather_ready ? `<button class="btn sm" data-test="weather" data-id="${esc(w.id)}">测试</button>` : ""}${sw("weather", w.id, w.on)}`
          : `<button class="btn sm" data-test="weather" data-id="${esc(w.id)}">测试</button>${w.custom ? `<button class="btn sm danger" data-del="weather" data-id="${esc(w.id)}">删除</button>` : ""}${sw("weather", w.id, w.on)}`}</span></div>
      ${w.id === "open-meteo" ? `<div class="sv-line">线路
        <button class="btn sm ${!L.manual && !lineEdit ? "primary" : ""}" data-line="auto">自动</button><button class="btn sm ${L.manual || lineEdit ? "primary" : ""}" data-line="edit">指定地址</button>
        ${lineEdit ? `<input class="in mono" id="sv-line-ip" value="${esc(L.manual || L.ip || "")}" placeholder="比如 188.40.99.226"><button class="btn sm" id="sv-line-save">保存</button>`
          : L.ip ? `现在用 <b>${esc(L.ip)}</b>（${esc(L.source)}）` : "现在直接连，没换过线路"}
        ${!lineEdit && L.skipped && L.skipped.length ? `；${L.skipped.map((x) => `<b>${esc(x.ip)}</b> ${esc(x.why)}`).join("、")}，已跳过` : ""}</div>` : ""}`).join("");
  }
  function radioRows() {
    return d.radio.map((r) => `<div class="sv-row"><span></span>${dot(r.status, r.on, false, "radio")}
        <span class="sv-name"><b>${esc(r.name)}</b>${tag(r.custom)}<small class="mono">${esc(r.url)}</small></span>${st(r.status, r.on)}
        <span class="sv-acts"><button class="btn sm" data-test="radio" data-id="${esc(r.id)}">测试</button>${r.custom ? `<button class="btn sm danger" data-del="radio" data-id="${esc(r.id)}">删除</button>` : ""}${sw("radio", r.id, r.on)}</span></div>`).join("");
  }
  // 家里的系统（设计画布第 63 块）：智能中枢、机柜、仓库同步、智能桌面。还是大模型能调的插件，总开关改的是意图识别的插件列表
  // 每段收起时的一行摘要（设计画布第 64 块）
  const tally = (xs) => { const on = xs.filter((x) => x.on !== false), bad = on.filter((x) => x.status && x.status.at && !x.status.ok).length;
    return { n: xs.length, off: xs.length - on.length, bad, ok: on.filter((x) => x.status && x.status.ok).length }; };
  const sumHtml = (t, extra) => `<span class="fold-sum"><span class="sv-dot ${t.bad ? "bad" : t.ok ? "ok" : "none"}"></span>${t.bad ? `${t.bad} 个上次没连上`
    : t.ok && t.ok === t.n - t.off ? (t.n - t.off > 1 ? `${t.ok} 个 · 都能用` : "能用") : t.ok ? `${t.ok} 个能用` : "还没用过"}${t.off ? ` · ${t.off} 个关着` : ""}${extra || ""}</span>`;
  const homeSum = () => { const P = d.home.plugins, on = P.filter((p) => p.enabled && !p.needs_config).length, todo = P.filter((p) => p.needs_config).length;
    return `<span class="fold-sum"><span class="sv-dot ${on ? "ok" : "none"}"></span>${on} 个开着${todo ? ` · ${todo} 个还没填` : ""}</span>`; };
  const media = () => (d.media || []).filter((m) => m.configured);
  const newsT = () => tally([...d.news.map((n) => ({ ...n, on: true })), d.geoip]);
  function tabs() {
    const bad = (xs) => tally(xs).bad || "";
    const T = [{ id: "all", label: "显示全部", all: true, def: true }, { id: "weather", label: "天气", icon: "weather", badge: bad(d.weather.filter((w) => !qwSkip(w))), count: d.weather.length },
      { id: "radio", label: "电台", icon: "radio", badge: bad(d.radio), count: d.radio.length },
      { id: "news", label: "新闻和定位", short: "新闻", icon: "news", badge: bad([...d.news.map((n) => ({ ...n, on: true })), d.geoip]), count: d.news.length + 1 }];
    if (d.home && d.home.plugins.length) T.push({ id: "home", label: "家里的系统", short: "家里", icon: "home", badge: d.home.plugins.filter((p) => p.enabled && p.needs_config).length || "", count: d.home.plugins.length });
    if (d.media) T.push({ id: "media", label: "媒体", icon: "media", badge: bad(media()), count: d.media.length });
    T.forEach((t) => { if (t.badge) t.bad = true; });
    T.push("hr", { id: "ai", label: "AI 服务", icon: "spark", ai: true });
    return T;
  }
  const HOME_ICO = { smart_hub: "hub", rack_status: "rack", repo_status: "git", desk_hub: "desk" };
  function homeHtml() {
    const H = d.home;
    if (!H || !H.plugins.length) return "";
    return `<div class="card panel sv-sec" id="sv-home" data-tab="home" data-fold="home"><div class="sv-head fold-h"><b>家里的系统</b>${homeSum()}<span class="muted small">大模型能直接用（开灯、查机柜、看仓库同步），设备屏幕上的工作台和蓝牙灯也用${H.intent === "function_call" ? "" : "；<b>意图识别现在是「不用插件」，选了「用插件」才生效</b>"}</span></div>
      ${H.plugins.map((p) => `<div class="sv-row" style="grid-template-columns:28px minmax(0,1fr) auto">
        ${rowIco(HOME_ICO[p.name] || "home", p.needs_config ? "none" : p.enabled ? "ok" : "")}
        <span class="sv-name"><b>${esc(p.label)}</b>${p.needs_config ? ' <span class="pill warn">还没填</span>' : ""}<small>${esc(p.desc)}</small>
          ${H.devices.length > 1 ? `<div class="pd-chips" data-pd="${esc(p.name)}"></div>` : ""}</span>
        <span class="sv-acts"><button class="btn sm" data-plugin="${esc(p.settings)}" data-label="${esc(p.label)}">设置</button>
          <label class="switch" style="margin:0" title="${p.enabled ? "关掉（所有设备）" : "打开（所有设备）"}"><input type="checkbox" data-home="${esc(p.name)}" ${p.enabled ? "checked" : ""}></label></span></div>`).join("")}</div>`;
  }
  function draw() {
    const c = counts();
    root.innerHTML = `
    <div class="page-head"><div><h1>外部服务</h1><p class="sub">网关和设备要连的外网服务。绿点能用、红点上次没连上；真用的时候会顺便记下，点「测试」马上试一次。</p></div>
      <button class="btn primary" id="sv-all">全部测一遍</button></div>
    <div class="sub-stat" data-tab="all"><span><span class="sv-dot ok"></span>${c.ok} 个能用</span>${c.bad ? `<span style="color:var(--err)"><span class="sv-dot bad"></span>${c.bad} 个上次没连上</span>` : ""}
      ${c.off ? `<span><span class="sv-dot"></span>${c.off} 个关着</span>` : ""}<span>上次全部测试 ${d.checked_at ? hm(d.checked_at) : "还没测过"}</span>
      <span class="ln"><a data-folds="0">全部展开</a><a data-folds="1">全部收起</a></span></div>
    <div class="card panel sv-sec" data-tab="weather" data-fold="weather" ${tally(d.weather.filter((w) => !qwSkip(w))).bad ? "data-bad" : ""}><div class="sv-head fold-h"><b>天气</b>${sumHtml(tally(d.weather.filter((w) => !qwSkip(w))), d.weather.some(qwSkip) ? " · 和风天气没填 Key，跳过" : "")}<span class="muted small">从上往下试，连不上换下一个；设备上的天气卡片、详情页和语音问天气都用这个顺序</span></div>
      ${weatherRows()}
      <div class="sv-add"><input class="in nm" id="sv-w-name" maxlength="20" placeholder="名字（比如 家里 NAS）"><input class="in mono" id="sv-w-url" placeholder="Open-Meteo 兼容的预报地址：https://…/v1/forecast"><button class="btn" id="sv-w-add">添加</button></div></div>
    <div class="card panel sv-sec" data-tab="radio" data-fold="radio" ${tally(d.radio).bad ? "data-bad" : ""}><div class="sv-head fold-h"><b>电台</b>${sumHtml(tally(d.radio))}<span class="muted small">设备连上网关时取这个清单（要客户端 0.1.682 以上）；关掉的不出现在设备上</span>
      <span class="sv-acts"><button class="btn sm" id="sv-r-all">测全部电台</button></span></div>
      ${radioRows()}
      <div class="sv-add"><input class="in nm" id="sv-r-name" maxlength="20" placeholder="台名，比如 上海交通广播"><input class="in mono" id="sv-r-url" placeholder="直播流地址：http://…/playlist.m3u8（也可以是 mp3、aac）"><button class="btn" id="sv-r-add">添加</button></div></div>
    <div class="card panel sv-sec" data-tab="news" data-fold="news" ${newsT().bad ? "data-bad" : ""}><div class="sv-head fold-h"><b>新闻和定位</b>${sumHtml(newsT())}<span class="muted small">新闻地址在插件设置里改；定位只在设备没设住宅地址时用</span></div>
      ${d.news.map((n) => `<div class="sv-row" style="grid-template-columns:28px minmax(0,1fr) auto">${dot(n.status, undefined, false, "news")}
        <span class="sv-name"><b>${esc(n.name)}</b><small class="mono">${esc(n.url.replace(/^https?:\/\//, ""))}</small>${st(n.status)}</span>
        <span class="sv-acts"><button class="btn sm" data-test="news" data-id="${n.id}">测试</button><button class="btn sm" data-plugin="${esc(n.plugin)}" data-label="${esc(n.label)}">改地址</button></span></div>`).join("")}
      <div class="sv-row" style="grid-template-columns:28px minmax(0,1fr) auto">${dot(d.geoip.status, d.geoip.on, false, "pin")}
        <span class="sv-name"><b>${esc(d.geoip.name)}</b><small>设备没设住宅地址时，查天气用它猜在哪个城市；设了就用不到</small>${st(d.geoip.status, d.geoip.on)}</span>
        <span class="sv-acts"><button class="btn sm" data-test="geoip" data-id="geoip">测试</button>${sw("geoip", "geoip", d.geoip.on)}</span></div></div>
    ${homeHtml()}
    ${d.media ? `<div class="card panel sv-sec" data-tab="media" data-fold="media" ${tally(media()).bad ? "data-bad" : ""}><div class="sv-head fold-h"><b>媒体</b>${sumHtml(tally(media()), d.media.length > media().length ? ` · ${d.media.length - media().length} 个没填` : "")}<span class="muted small">放歌、儿歌、英语、动画、菜谱视频用的家里 NAS，在「媒体」页填和分区</span>
        <span class="sv-acts"><a class="btn sm" href="#media" style="text-decoration:none">去「媒体」页</a></span></div>
      ${d.media.map((m) => `<div class="sv-row" style="grid-template-columns:28px minmax(0,1fr) auto">${rowIco(m.id === "navidrome" ? "music" : "film", m.configured ? dotc(m.status, m.on) : "none")}
        <span class="sv-name"><b>${esc(m.name)}</b><small class="${m.url ? "mono" : ""}">${m.url ? esc(m.url.replace(/^https?:\/\//, "")) : "还没填地址"}${m.local ? ` · 网关本机文件夹 ${m.local} 个` : ""}</small>${m.configured ? st(m.status, m.on) : ""}</span>
        <span class="sv-acts">${m.configured ? `<button class="btn sm" data-test="${m.id}" data-id="${m.id}">测试</button>` : ""}</span></div>`).join("")}</div>` : ""}
    <div class="card panel sv-sec" data-tab="ai"><div class="sv-head"><b>AI 服务</b><span class="muted small">在各自的页面里选和改</span></div>
      <div class="sv-ai"><a href="#llm"><span>大模型</span> <b>${esc(d.ai.llm || "没选")}</b> ›</a><a href="#asr"><span>语音识别</span> <b>${esc(d.ai.asr || "没选")}</b> ›</a>
        <a href="#tts"><span>语音合成</span> <b>${esc(d.ai.tts || "没选")}</b> ›</a><a href="#tts/clone"><span>声音复刻</span> <b>百炼</b> ›</a></div></div>`;
    bind();
    tabify(root, tabs());
  }
  const op = async (body, msg) => { try { d = await api("services", body); draw(); if (msg) toast(msg); } catch (err) { toast(err.message, true); } };
  const test = (btn, body) => busy(btn, async () => { try { d = await api("services/test", body); draw(); } catch (err) { toast(err.message, true); } });
  function bind() {
    $("sv-all").onclick = (e) => test(e.target, { all: true });
    $("sv-r-all").onclick = (e) => test(e.target, { all: true, group: "radio" });
    root.querySelectorAll("[data-test]").forEach((b) => (b.onclick = () => test(b, { group: b.dataset.test, id: b.dataset.id })));
    root.querySelectorAll("[data-tog]").forEach((i) => (i.onchange = () => op({ op: "toggle", group: i.dataset.tog, id: i.dataset.id, on: i.checked })));
    root.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => { if (confirm("删掉这一个？")) op({ op: "delete", group: b.dataset.del, id: b.dataset.id }, "删掉了"); }));
    root.querySelectorAll("[data-mv]").forEach((b) => (b.onclick = () => {
      const ids = d.weather.map((w) => w.id), i = +b.dataset.mv, j = i + +b.dataset.dir;
      [ids[i], ids[j]] = [ids[j], ids[i]];
      op({ op: "order", ids });
    }));
    root.querySelectorAll("[data-plugin]").forEach((b) => (b.onclick = () => openPluginSettings(b.dataset.plugin, b.dataset.label, async () => { d = await api("services"); draw(); })
      .catch((err) => toast(err.message, true))));
    if (d.home) root.querySelectorAll("#sv-home [data-pd]").forEach((box) => renderDeviceChips(box, d.home));
    root.querySelectorAll("[data-home]").forEach((i) => (i.onchange = () => {
      const p = d.home.plugins.find((x) => x.name === i.dataset.home);
      op({ op: "home", name: i.dataset.home, on: i.checked }, i.checked ? (p && p.needs_config ? `${p.label}打开了，还要点「设置」填好才用得了` : `${p ? p.label : ""}打开了`) : "关掉了");
    }));
    root.querySelectorAll("[data-line]").forEach((b) => (b.onclick = () => {
      if (b.dataset.line === "auto") { lineEdit = false; if (d.line.manual) op({ op: "line", ip: "" }, "线路改回自动"); else draw(); }
      else { lineEdit = true; draw(); $("sv-line-ip").focus(); }
    }));
    if ($("sv-line-save")) $("sv-line-save").onclick = async () => { lineEdit = false; await op({ op: "line", ip: $("sv-line-ip").value.trim() }, "线路改好了"); };
    $("sv-w-add").onclick = () => op({ op: "add", group: "weather", name: $("sv-w-name").value, url: $("sv-w-url").value.trim() }, "加好了，排在最后；可以用 ▲ 往前挪");
    $("sv-r-add").onclick = () => op({ op: "add", group: "radio", name: $("sv-r-name").value, url: $("sv-r-url").value.trim() }, "加好了：设备下次连网关时就能放");
  }
  draw();
}
