"use strict";
// ---------- 意图识别 ----------

// 常用口令不走大模型（设计画布第 53 块，core/agent/commands.py）
const CMD_ACTIONS = { page: "打开设备页面", tool: "设备工具", say: "只回一句话", llm: "交给大模型" };
async function renderCommands(root) {
  const d = await api("commands");
  let cfg = JSON.parse(JSON.stringify(d.config));
  let dirty = false;
  page.dirty = () => dirty;
  const mark = () => { dirty = true; root.querySelector("#cmd-save").classList.add("primary"); };
  const pageOpts = (sel) => d.pages.map((p) => `<option value="${esc(p.id)}" ${p.id === sel ? "selected" : ""}>${esc(p.label)}</option>`).join("");
  const toolOpts = (sel) => `<option value="">选一个工具…</option>` + d.tools.map((t) => `<option value="${esc(t.name)}" ${t.name === sel ? "selected" : ""} title="${esc(t.description)}">${esc(t.name)}</option>`).join("")
    + (sel && !d.tools.some((t) => t.name === sel) ? `<option value="${esc(sel)}" selected>${esc(sel)}（设备不在线）</option>` : "");
  const devSel = (id) => { const v = (cfg.devices || {})[id]; return v === true ? "on" : v === false ? "off" : ""; };
  function ruleHtml(r, i) {
    const a = r.action || {};
    const tool = d.tools.find((t) => t.name === a.tool);
    return `<div class="cmd-rule" data-i="${i}">
      <div class="cmd-rule-top"><label class="switch" style="margin:0"><input type="checkbox" data-f="enabled" ${r.enabled !== false ? "checked" : ""}></label>
        <input class="in" data-f="phrases" value="${esc((r.phrases || []).join("、"))}" placeholder="说法，用顿号隔开；空位：{数字} {时长} {时间} {日期} {文字}">
        <button class="btn danger sm" data-del="${i}">删除</button></div>
      <div class="cmd-rule-row"><select class="in" data-f="type">${Object.entries(CMD_ACTIONS).map(([k, v]) => `<option value="${k}" ${k === a.type ? "selected" : ""}>${v}</option>`).join("")}</select>
        ${a.type === "page" ? `<select class="in" data-f="page">${pageOpts(a.page)}</select>` : ""}
        ${a.type === "tool" ? `<select class="in" data-f="tool">${toolOpts(a.tool)}</select><input class="in mono" data-f="args" value="${esc(JSON.stringify(a.args || {}))}" placeholder='参数 JSON，例如 {"volume": "{数字}"}'>` : ""}
        ${a.type === "say" ? `<input class="in" data-f="text" value="${esc(a.text || "")}" placeholder="要说的话">` : ""}
        ${a.type === "llm" ? `<input class="in" data-f="hint" value="${esc(a.hint || "")}" placeholder="附给大模型的提示（可以不填）">` : ""}
        ${a.type !== "llm" ? `<input class="in" data-f="reply" value="${esc(r.reply || "")}" placeholder="回复（可用 {数字} {结果} 等；留空就说「好的」）">` : ""}</div>
      ${tool ? `<small class="muted">${esc(tool.description)}${tool.params.length ? ` · 参数：${tool.params.map(esc).join("、")}` : ""}</small>` : ""}</div>`;
  }
  function draw() {
    const s = d.stats || {};
    root.innerHTML = `
    <div class="page-head"><div><h1>口令</h1><p class="sub">定闹钟、倒计时、音量、打开机柜这类常用指令，认准了直接执行，不走大模型；认不准照常交给大模型。</p></div>
      <div class="cmd-head-acts"><label class="switch" style="margin:0"><input type="checkbox" id="cmd-on" ${cfg.enabled ? "checked" : ""}><b>常用口令不走大模型</b></label>
        <button class="btn" id="cmd-save">保存</button></div></div>
    ${cfg.enabled ? "" : '<div class="banner info">总开关关着：所有句子都交给大模型，和以前一样（下面单独设成「开」的设备除外）。</div>'}
    <div class="card panel" data-tab="builtin"><div class="section-title" style="margin-top:0">设备</div>
      <div class="cmd-devs">${(d.devices || []).map((x) => `<label class="cmd-dev"><span>${esc(x.name || x.id)}</span><select class="in" data-dev="${esc(x.id)}">
        <option value="" ${devSel(x.id) === "" ? "selected" : ""}>跟着总开关（${cfg.enabled ? "开" : "关"}）</option><option value="on" ${devSel(x.id) === "on" ? "selected" : ""}>开</option>
        <option value="off" ${devSel(x.id) === "off" ? "selected" : ""}>关（全走大模型）</option></select></label>`).join("") || '<p class="muted small">还没有设备。</p>'}</div></div>
    <div class="card panel" data-tab="builtin"><div class="section-title" style="margin-top:0">内置口令<span class="muted small" style="font-weight:400">每类可以单独关；回复里能用 {时长} {when} {音量} {结果}</span></div>
      ${d.categories.map((c) => { const b = cfg.builtin[c.id] || {}; return `<div class="cmd-cat">
        <label class="switch" style="margin:0"><input type="checkbox" data-cat="${c.id}" ${b.enabled !== false ? "checked" : ""}><b>${esc(c.label)}</b></label>
        <span class="muted small">${esc(c.examples)}</span>
        <input class="in" data-reply="${c.id}" value="${esc(b.reply || "")}" placeholder="${esc(c.reply)}"></div>`; }).join("")}
      <div class="section-title">别名<span class="muted small" style="font-weight:400">给内置口令加说法：整句换成另一句再认，例如「安静会儿」当「静音」</span></div>
      ${(cfg.aliases || []).map((a, i) => `<div class="cmd-alias"><input class="in" data-al="${i}" data-k="say" value="${esc(a.say)}" placeholder="新说法"><span>当作</span>
        <input class="in" data-al="${i}" data-k="means" value="${esc(a.means)}" placeholder="已有说法，例如 静音"><button class="btn danger sm" data-aldel="${i}">删除</button></div>`).join("")}
      <button class="btn sm" id="cmd-alias-add">＋ 别名</button></div>
    <div class="card panel" data-tab="custom"><div class="section-title" style="margin-top:0">自定义口令<button class="btn primary sm" id="cmd-add" style="margin-left:auto">＋ 新口令</button></div>
      ${(cfg.custom || []).map(ruleHtml).join("") || '<p class="muted small">还没有自定义口令。</p>'}
      ${d.tools.length ? "" : '<p class="muted small">「设备工具」的清单从在线设备读，现在没有设备在线。</p>'}</div>
    <div class="card panel" data-tab="try"><div class="section-title" style="margin-top:0">试一试<span class="muted small" style="font-weight:400">按还没保存的设置试</span></div>
      <div class="cmd-try"><input class="in" id="cmd-text" placeholder="例如：明天早上七点半叫我"><button class="btn primary" id="cmd-test">试</button></div>
      <div id="cmd-result"></div></div>
    <div class="card panel" data-tab="stats"><div class="section-title" style="margin-top:0">最近 7 天</div>
      <div class="cmd-stats"><div><small class="muted">不走大模型</small><b>${s.fast || 0} 句</b></div><div class="ai"><small>交给大模型</small><b>${s.llm || 0} 句</b></div></div>
      ${(s.misses || []).length ? `<div class="section-title">常没认出来的短句<span class="muted small" style="font-weight:400">点「加成口令」做成自定义口令</span></div>
        ${s.misses.map((m) => `<div class="cmd-miss"><span>${esc(m.text)}</span><span class="muted small">× ${m.count}</span><button class="btn sm" data-miss="${esc(m.text)}">加成口令</button></div>`).join("")}` : ""}
      ${(s.recent || []).length ? `<div class="section-title">最近<span class="muted small" style="font-weight:400">网关重启后从头记</span></div>
        ${s.recent.slice(0, 12).map((r) => `<div class="cmd-recent"><span class="pill ${r.outcome === "fast" ? "ok" : "ai-soft"}">${r.outcome === "fast" ? "口令" : "大模型"}</span><span>${esc(r.text)}</span><small class="muted">${esc(r.rule || "")}</small></div>`).join("")}` : ""}</div>`;
    wire();
    tabify(root, [{ id: "builtin", label: "内置和别名", short: "内置", icon: "list" }, { id: "custom", label: "自定义", icon: "plus", count: (cfg.custom || []).length || "" },
      { id: "try", label: "试一试", icon: "chat" }, { id: "stats", label: "最近 7 天", short: "7 天", icon: "bars", badge: (s.misses || []).length || "", bad: !!(s.misses || []).length }]);
  }
  function wire() {
    root.querySelector("#cmd-on").onchange = (e) => { cfg.enabled = e.target.checked; mark(); draw(); mark(); };
    root.querySelectorAll("[data-dev]").forEach((s) => (s.onchange = () => { cfg.devices = cfg.devices || {};
      if (s.value === "") delete cfg.devices[s.dataset.dev]; else cfg.devices[s.dataset.dev] = s.value === "on"; mark(); }));
    root.querySelectorAll("[data-cat]").forEach((c) => (c.onchange = () => { cfg.builtin[c.dataset.cat].enabled = c.checked; mark(); }));
    root.querySelectorAll("[data-reply]").forEach((c) => (c.oninput = () => { cfg.builtin[c.dataset.reply].reply = c.value; mark(); }));
    root.querySelectorAll("[data-al]").forEach((c) => (c.oninput = () => { cfg.aliases[+c.dataset.al][c.dataset.k] = c.value; mark(); }));
    root.querySelectorAll("[data-aldel]").forEach((b) => (b.onclick = () => { cfg.aliases.splice(+b.dataset.aldel, 1); mark(); draw(); mark(); }));
    root.querySelector("#cmd-alias-add").onclick = () => { (cfg.aliases = cfg.aliases || []).push({ say: "", means: "" }); mark(); draw(); mark(); };
    root.querySelector("#cmd-add").onclick = () => { cfg.custom.push({ id: "", enabled: true, phrases: [], action: { type: "page", page: "work.rack" }, reply: "好的" }); mark(); draw(); mark(); };
    root.querySelectorAll("[data-miss]").forEach((b) => (b.onclick = () => { cfg.custom.push({ id: "", enabled: true, phrases: [b.dataset.miss], action: { type: "say", text: "" }, reply: "" }); mark(); draw(); mark(); }));
    root.querySelectorAll(".cmd-rule").forEach((el) => {
      const r = cfg.custom[+el.dataset.i];
      el.querySelectorAll("[data-f]").forEach((f) => (f[f.type === "checkbox" ? "onchange" : f.tagName === "SELECT" ? "onchange" : "oninput"] = () => {
        const k = f.dataset.f;
        if (k === "enabled") r.enabled = f.checked;
        else if (k === "phrases") r.phrases = f.value.split(/[、,，\n]/).map((x) => x.trim()).filter(Boolean);
        else if (k === "reply") r.reply = f.value;
        else if (k === "type") { r.action = { type: f.value }; if (f.value === "page") r.action.page = "work.rack"; draw(); }
        else if (k === "args") { try { r.action.args = JSON.parse(f.value || "{}"); f.classList.remove("bad"); } catch (e) { f.classList.add("bad"); } }
        else { r.action[k] = f.value; if (k === "tool") draw(); }
        mark();
      }));
    });
    root.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => { cfg.custom.splice(+b.dataset.del, 1); mark(); draw(); mark(); }));
    const test = async () => {
      const text = root.querySelector("#cmd-text").value.trim();
      if (!text) return;
      try {
        const r = await api("commands/test", { text, config: cfg });
        const what = r.matched ? (r.kind === "answer" ? "网关直接答" : r.tool ? `${esc(r.tool)} ${esc(JSON.stringify(r.args))}` : r.kind === "steps" ? esc(r.note) : "只回一句话")
          : "";
        root.querySelector("#cmd-result").innerHTML = r.matched
          ? `<div class="cmd-res ok">命中「${esc(r.rule)}」→ ${what}${r.reply ? `<br>回复：${esc(r.reply)}` : ""}${r.note && r.kind !== "steps" ? `<br><span class="muted small">${esc(r.note)}</span>` : ""}</div>`
          : `<div class="cmd-res llm">「${esc(text)}」→ 交给大模型（${esc(r.why)}）</div>`;
      } catch (e) { toast(e.message, true); }
    };
    root.querySelector("#cmd-test").onclick = test;
    root.querySelector("#cmd-text").onkeydown = (e) => { if (e.key === "Enter") test(); };
    root.querySelector("#cmd-save").onclick = (e) => busy(e.currentTarget, async () => {
      try {
        const r = await api("commands", { config: cfg });
        cfg = JSON.parse(JSON.stringify(r.config)); dirty = false; toast("保存了，下一句话起生效"); draw();
      } catch (err) { toast(err.message, true); }
    });
  }
  draw();
}

async function renderIntent(root) {
  const d = await api("intent");
  let mode = d.mode === "other" ? "nointent" : d.mode;
  root.innerHTML = `
    <div class="page-head"><div><h1>意图识别</h1><p class="sub">决定大模型能不能调用插件（查天气、听新闻、放音乐等）。</p></div>
      <span class="pill ok">当前：${esc(INTENT_LABEL[d.mode] || d.selected)}</span></div>
    ${d.locked ? '<div class="banner info">正在使用 Claude Code，只能选“不用插件”。Claude Code 有自己的工具（读文件、搜索等），不走这里的插件。切换到 API 模型后，这里会自动恢复上次的选择。</div>' : ""}
    ${d.mode === "other" ? `<div class="banner warn">当前的 ${esc(d.selected)} 后台不再支持，请在下面选一种并保存。</div>` : ""}
    <div class="choices">
      <button class="choice" data-mode="nointent"><div class="mark" style="background:var(--soft)">${svgIco("chat")}</div>
        <div><b>不用插件</b><small>每句话直接交给大模型，只能聊天，查不了实时信息</small></div></button>
      <button class="choice" data-mode="function_call"><div class="mark" style="background:var(--accent-soft);color:var(--accent)">${svgIco("puzzle")}</div>
        <div><b>用插件</b><small>大模型需要时自己调用插件，例如问天气时先查天气再回答。需要模型支持工具调用</small></div></button>
    </div>
    <div class="section-title">插件<span class="muted small" style="font-weight:400">选“用插件”时生效</span></div>
    <div class="card panel" id="plugins-box">
      <div class="plugins">
        ${d.plugins.map((p) => `<label class="plugin ${p.enabled ? "on" : ""}"><input type="checkbox" data-fn="${esc(p.name)}" ${p.enabled ? "checked" : ""}>
          <div style="flex:1"><b>${esc(p.label)}</b>${p.needs_config ? ' <span class="pill warn">还没配置</span>' : ""}<small>${esc(p.desc)}</small>
            ${(d.devices || []).length > 1 ? `<div class="pd-chips" data-pd="${esc(p.name)}"></div>` : ""}</div>
          ${p.settings ? `<button type="button" class="btn sm" data-settings="${esc(p.settings)}" data-label="${esc(p.label)}">设置</button>` : ""}</label>`).join("")}
        ${d.always_on.map((p) => `<div class="plugin fixed"><input type="checkbox" checked disabled>
          <div><b>${esc(p.label)}</b> <span class="pill">始终开启</span><small>${esc(p.desc)}</small></div></div>`).join("")}
      </div>
      ${(d.home || []).length ? `<p class="muted small" style="margin:12px 0 0">${esc(d.home.join("、"))}在<a href="#services">「外部服务 → 家里的系统」</a>里设置和开关 ›</p>` : ""}
      ${d.extra.length ? `<p class="muted small" style="margin:12px 0 0">另外保留了配置文件里手动添加的：${esc(d.extra.join("、"))}</p>` : ""}
    </div>
    <div class="actions"><button class="btn primary" id="intent-save">保存</button></div>`;
  const values = () => ({ mode, functions: [...root.querySelectorAll("[data-fn]:checked")].map((i) => i.dataset.fn) });
  root.querySelectorAll("[data-pd]").forEach((box) => renderDeviceChips(box, d));
  root.querySelectorAll("[data-settings]").forEach((b) => (b.onclick = (e) => {
    e.preventDefault();   // 按钮在 label 里，不要顺带勾选插件
    const id = b.dataset.settings;
    const onSaved = (ok) => d.plugins.forEach((p) => { if (p.settings === id) p.needs_config = !ok; });
    openPluginSettings(id, b.dataset.label, onSaved).catch((err) => toast(err.message, true));
  }));
  const sync = () => {
    root.querySelectorAll("[data-mode]").forEach((b) => {
      b.classList.toggle("on", b.dataset.mode === mode);
      b.classList.toggle("off", d.locked && b.dataset.mode !== "nointent");
    });
    $("plugins-box").classList.toggle("disabled-area", mode !== "function_call");
    root.querySelectorAll("[data-fn]").forEach((i) => i.closest(".plugin").classList.toggle("on", i.checked));
  };
  root.querySelectorAll("[data-mode]").forEach((b) => (b.onclick = () => {
    if (d.locked && b.dataset.mode !== "nointent") return toast("使用 Claude Code 时只能选“不用插件”", true);
    mode = b.dataset.mode; sync();
  }));
  root.querySelectorAll("[data-fn]").forEach((i) => (i.onchange = () => {
    const p = d.plugins.find((x) => x.name === i.dataset.fn);
    if (i.checked && p && p.needs_config) toast(`${p.label}还没配置，${p.settings ? "点旁边的「设置」填写" : "需要在配置文件里填写"}，否则用不了`, true);
    sync();
  }));
  sync();
  const intentDirty = snapshot(values);
  pluginSettingsDirty = () => false;
  page.dirty = () => intentDirty() || pluginSettingsDirty();
  $("intent-save").onclick = (e) => busy(e.target, async () => {
    try { const r = await api("intent", values()); toast(r.note, r.failed); page.dirty = null; await openPage("intent", true); }
    catch (err) { toast(err.message, true); }
  });
}

// 插件按设备（设计画布第 40 块）：插件下面列出单独开、关的设备，点开小框每台三选一，点了马上保存
const pdName = (x) => x.name || x.device_id;
function renderDeviceChips(box, d) {
  const name = box.dataset.pd;
  box.innerHTML = d.devices.filter((x) => name in x.plugins).map((x) =>
    `<button type="button" class="pd-chip ${x.plugins[name] ? "on" : "off"}">${esc(pdName(x))} ${x.plugins[name] ? "开" : "关"}</button>`).join("")
    + '<button type="button" class="pd-chip add">＋ 按设备</button>';
  box.querySelectorAll("button").forEach((b) => (b.onclick = (e) => { e.preventDefault(); e.stopPropagation(); openDevicePop(b, box, d); }));
}
function closeDevicePop() { const old = document.querySelector(".pd-pop"); if (old) { old.remove(); document.removeEventListener("pointerdown", closeDevicePop.outside, true); } }
function openDevicePop(anchor, box, d) {
  closeDevicePop();
  const name = box.dataset.pd, p = d.plugins.find((x) => x.name === name);
  const pop = document.createElement("div");
  pop.className = "pd-pop"; pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", `${p.label} 按设备`);
  const state = (x) => name in x.plugins ? (x.plugins[name] ? "on" : "off") : "inherit";
  const draw = () => {
    pop.innerHTML = `<div class="h">${esc(p.label)}<small>按设备</small></div>`
      + d.devices.map((x, i) => `<div class="pd-row"><span>${esc(pdName(x))}<small>${{ talking: "对话中", idle: "待机", offline: "离线" }[x.state] || ""}${x.version ? " · " + esc(x.version) : ""}</small></span>
        <div class="seg pd-seg" data-i="${i}">${[["inherit", "跟着全局"], ["on", "开"], ["off", "关"]].map(([v, t]) =>
          `<button type="button" data-v="${v}" class="${state(x) === v ? "on" : ""} ${v === "inherit" ? "inh" : ""}">${t}</button>`).join("")}</div></div>`).join("")
      + `<p class="muted small" style="margin:0">全局现在是「${p.enabled ? "开" : "关"}」。点了马上保存，设备下一次对话就用上${p.needs_config ? "；这个插件还没配置，先点「设置」填好，设备上才用得了" : ""}。</p>`;
    pop.querySelectorAll(".pd-seg button").forEach((b) => (b.onclick = async () => {
      const x = d.devices[+b.closest(".pd-seg").dataset.i], v = b.dataset.v;
      if (v === state(x)) return;
      try {
        const r = await api("device-settings", { device: x.device_id, plugin: { name, state: v === "inherit" ? null : v } });
        x.plugins = (r.settings && r.settings.plugins) || {};
        draw(); renderDeviceChips(box, d);
        toast(`已保存：${pdName(x)}的${p.label}${v === "inherit" ? "跟着全局" : v === "on" ? "单独开" : "单独关"}`);
      } catch (err) { toast(err.message, true); }
    }));
  };
  draw();
  document.body.appendChild(pop);
  const r = anchor.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight;
  pop.style.left = Math.max(12, Math.min(r.left, innerWidth - w - 12)) + "px";
  pop.style.top = (r.bottom + 6 + h > innerHeight - 12 ? Math.max(12, r.top - h - 6) : r.bottom + 6) + "px";
  closeDevicePop.outside = (e) => { if (!pop.contains(e.target)) closeDevicePop(); };
  setTimeout(() => document.addEventListener("pointerdown", closeDevicePop.outside, true));
  const esc_ = (e) => { if (e.key === "Escape") { closeDevicePop(); document.removeEventListener("keydown", esc_); } };
  document.addEventListener("keydown", esc_);
}

// 插件设置：按接口给的字段列表生成表单，在右边的抽屉里（设计画布第 64 块；手机上从下面升起）
let pluginSettingsDirty = () => false;
async function openPluginSettings(id, label, onSaved) {
  const d = await api("plugin-settings/" + encodeURIComponent(id));
  if (!drawerOpen() || $("drawer-title").textContent !== `${label} · 设置`) openDrawer(`${label} · 设置`, "");
  const box = $("drawer-body");
  const input = (f) => f.type === "secret"
    ? `<input class="in mono" data-k="${esc(f.key)}" type="password" autocomplete="off" placeholder="${f.set ? `已配置 ${esc(f.hint_set)}，留空表示不改` : "未配置，粘贴后保存"}">`
    : f.type === "select"
    ? `<select class="in" data-k="${esc(f.key)}">${(f.options || []).map(([v, label]) => `<option value="${esc(v)}" ${String(f.value || f.default || "") === String(v) ? "selected" : ""}>${esc(label)}</option>`).join("")}</select>`
    : `<input class="in ${f.type === "number" ? "" : "mono"}" data-k="${esc(f.key)}" ${f.type === "number" ? `type="number" min="${f.min ?? ""}" max="${f.max ?? ""}"` : ""}
        value="${esc(f.value ?? "")}" placeholder="${f.default !== undefined ? "留空用默认：" + esc(f.default) : ""}">`;
  box.innerHTML = `
    <div>${d.configured ? '<span class="pill ok">已配置</span>' : '<span class="pill warn">还没配置</span>'}</div>
    ${d.note ? `<div class="banner info">${esc(d.note)}</div>` : ""}
    ${d.legacy_note ? `<div class="banner warn">${esc(d.legacy_note)}</div>` : ""}
    <div class="ps-fields">
      ${d.fields.map((f) => `<label class="f ${f.type === "text" ? "full" : ""}">${esc(f.label)}${f.hint ? `<span class="hint">${esc(f.hint)}</span>` : ""}${input(f)}</label>`).join("")}
    </div>
    <p class="muted small" style="margin:8px 0 0">${d.fields.some((f) => f.type === "secret") ? "密钥只保存在网关的配置文件里，页面上只显示首尾 4 位。" : ""}保存后马上生效，不用重启。</p>
    <div class="actions"><span class="result" id="ps-result"></span>
      <button class="btn" id="ps-close">关闭</button>
      ${d.testable ? '<button class="btn" id="ps-test">测试</button>' : ""}
      <button class="btn primary" id="ps-save">保存设置</button></div>`;
  const values = () => Object.fromEntries([...box.querySelectorAll("[data-k]")].map((i) => [i.dataset.k, i.value.trim()]));
  const dirty = snapshot(values);
  const result = (html) => ($("ps-result").innerHTML = html);
  const bad = (msg) => result(`<span style="color:var(--err)">${esc(msg)}</span>`);
  pluginSettingsDirty = () => drawerOpen() && !!box.querySelector("[data-k]") && dirty();
  openDrawer.onclose = () => { pluginSettingsDirty = () => false; };
  $("ps-close").onclick = () => closeDrawer();
  if ($("ps-test")) $("ps-test").onclick = (e) => busy(e.target, async () => {
    result(`<span class="muted">${id === "web_search" ? "正在真搜一次" : "正在试"}，最多等 30 秒…</span>`);
    try {
      const r = await api(`plugin-settings/${encodeURIComponent(id)}/test`, values());
      result(`<span style="color:var(--ok)">✓ ${r.message ? esc(r.message) : `搜到 ${r.count} 条，用时 ${r.seconds} 秒。第一条：${esc(r.first)}`}</span>`);
    } catch (err) { bad(err.message); }
  });
  $("ps-save").onclick = (e) => busy(e.target, async () => {
    try {
      const r = await api("plugin-settings/" + encodeURIComponent(id), values());
      toast(r.note);
      // 不整页刷新，免得丢掉还没保存的插件勾选；只更新这个插件的"还没配置"标记
      document.querySelectorAll(`[data-settings="${CSS.escape(id)}"]`).forEach((b) => {
        const pill = b.closest(".plugin") && b.closest(".plugin").querySelector(".pill.warn");
        if (r.configured && pill) pill.remove();
      });
      if (onSaved) onSaved(r.configured);
      await openPluginSettings(id, label, onSaved);
    } catch (err) { bad(err.message); }
  });
}
