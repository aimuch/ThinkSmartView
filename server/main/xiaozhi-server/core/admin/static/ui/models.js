"use strict";
// ---------- 大模型 ----------

let llmVendor = null;  // 正在查看的 API 厂商
let agentView = null;   // 本地 CLI 与智能体：正在看 claude 还是 dsh
// 模型图标（设计画布第 42 块）：logo 是 static/logos/ 里的文件名，网关给的；没有就用名字第一个字
function logoTile(logo, label, size = "") {
  if (logo) return `<img class="mlogo ${size} ${logo.startsWith("kimi") ? "dk" : ""}" src="/admin/logos/${esc(logo)}.svg" alt="">`;
  const ch = String(label || "?").trim().replace(/^[（(]/, "").slice(0, 1).toUpperCase() || "?";
  return `<span class="mlogo let ${size}" aria-hidden="true">${esc(ch)}</span>`;
}

async function renderLLM(root) {
  const d = await api("llm");
  const dsh = d.dsh || { exists: false, values: {}, options: { model: [], effort: [], permission: [] } };
  if (!agentView) agentView = d.kind === "dsh" ? "dsh" : d.kind === "cli" ? "claude" : (dsh.install && dsh.install.installed && !(d.claude.install || {}).installed) ? "dsh" : "claude";
  // DSH 的设置（设计画布第 15 块 B）
  const dv = dsh.values;
  const seg = (k, opts, cur) => `<div class="seg" data-dk="${k}">${opts.map((o) => `<button type="button" data-v="${esc(o.value)}" class="${o.value === cur ? "on" : ""}">${esc(o.label)}${o.hint ? `<small>${esc(o.hint)}</small>` : ""}</button>`).join("")}</div>`;
  const dshForm = () => `
    ${d.kind === "dsh" ? "" : `<div class="banner info">DSH 是 DeepSeek 官方的智能体（github.com/deepseek-ai/deepseek-harness），在网关上读文件、搜索、做事。保存后说“嗨 DSH”就能叫它${dsh.exists ? "" : "（第一次保存会建好配置和称呼）"}；想让它当默认模型就点"保存并设为默认"。</div>`}
    ${dsh.install && dsh.install.installed ? "" : '<div class="banner err">网关上没有找到 dsh。在网关上运行：npm i --prefix ~/.local/dsh @deepseek-ai/dsh，再装 Node 24 到 ~/.local/node24。</div>'}
    <div class="cli-row"><div class="cli-k">模型</div><div>${seg("model", dsh.options.model, dv.model)}</div></div>
    <div class="cli-row"><div class="cli-k">思考档位</div><div>${seg("effort", dsh.options.effort, dv.effort)}
      <div class="small muted" style="margin-top:6px">语音对话用「低」最快；高和最高要多等几秒。</div></div></div>
    <div class="cli-row"><div class="cli-k">权限</div><div><div class="levels">${dsh.options.permission.map((o) => `<button type="button" class="level ${o.value === dv.permission ? "on" : ""} ${o.value === "danger-full-access" ? "auto" : ""}" data-dperm="${esc(o.value)}">
      <b>${esc(o.label)}</b><small>${esc(o.desc)}</small></button>`).join("")}</div></div></div>
    <div class="grid2" style="margin-top:6px">
      <label class="f">工作目录<span class="hint">它只在这个目录里干活</span><input class="in mono" id="dsh-workdir" value="${esc(dv.workdir || "")}"></label>
      <label class="f">填充语<span class="hint">回复慢时先说这句</span><input class="in" id="dsh-filler" value="${esc(dv.first_reply_filler || "")}"></label>
      <label class="f full">API Key<span class="hint">${dsh.shared_key ? "留空：用「API Key → DeepSeek」里的" : "还没填 DeepSeek 的 Key，在这里填一个"}</span>
        <input class="in mono" id="dsh-key" type="password" autocomplete="off" placeholder="${dsh.own_key ? `已单独设置 ${esc(dsh.key_hint)}` : dsh.shared_key ? "沿用 DeepSeek 的 Key" : "未设置"}"></label>
    </div>
    <div class="actions"><span class="result muted" id="dsh-result">每句话起一个 dsh 进程（约 2 秒），同一台设备接着上一轮聊。</span>
      <button class="btn ${d.kind === "dsh" ? "primary" : ""}" id="dsh-save">保存</button>
      ${d.kind === "dsh" ? "" : `<button class="btn primary ai" id="dsh-use" ${dsh.install && dsh.install.installed ? "" : "disabled"}>保存并设为默认</button>`}</div>`;
  const bindDshForm = () => {
    const f = $("dsh-form");
    f.querySelectorAll(".seg[data-dk] button").forEach((b) => (b.onclick = () => b.parentElement.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b))));
    f.querySelectorAll("[data-dperm]").forEach((b) => (b.onclick = async () => {
      if (b.dataset.dperm === "danger-full-access" && !(await ask("给 DSH 完全访问？", { text: "DSH 能读写这台电脑上的任何文件、执行任何命令。", ok: "允许完全访问", danger: true }))) return;
      f.querySelectorAll("[data-dperm]").forEach((x) => x.classList.toggle("on", x === b));
    }));
    const vals = () => ({ model: (f.querySelector('[data-dk="model"] .on') || {}).dataset?.v, effort: (f.querySelector('[data-dk="effort"] .on') || {}).dataset?.v,
      permission: (f.querySelector("[data-dperm].on") || {}).dataset?.dperm, workdir: $("dsh-workdir").value.trim(),
      first_reply_filler: $("dsh-filler").value.trim(), api_key: $("dsh-key").value.trim() });
    const bad = (m) => { $("dsh-result").innerHTML = `<span style="color:var(--err)">${esc(m)}</span>`; };
    $("dsh-save").onclick = (e) => busy(e.target, async () => {
      try { const r = await api("llm/dsh", vals()); toast(r.changed.length ? r.note : "没有修改", r.failed); page.dirty = null; await openPage("llm", true); }
      catch (err) { bad(err.message); }
    });
    if ($("dsh-use")) $("dsh-use").onclick = (e) => busy(e.target, async () => {
      try { await api("llm/dsh", vals()); const r = await api("llm/use", { kind: "dsh" }); toast(r.note, r.failed); page.dirty = null; await openPage("llm", true); }
      catch (err) { bad(err.message); }
    });
  };
  const c = d.claude, v = c.values, inst = c.install;
  const usingCli = d.kind === "cli";
  const active = d.vendors.find((x) => x.id === d.vendor);
  if (!llmVendor || !d.vendors.find((x) => x.id === llmVendor)) {
    llmVendor = d.vendor || (d.vendors.find((x) => x.configured) || d.vendors[0]).id;
  }
  const current = d.kind === "dsh" ? `DSH · ${dv.model}` : usingCli ? `Claude Code · ${v.model || "默认模型"}` : d.kind === "grok" && d.grok.selected ? `Grok Bot · ${d.grok.selected.bot_name}` : active ? `${active.label} · ${active.model}` : d.selected;
  const customModel = !!v.model && !c.options.model.find((o) => o.value === v.model);
  const num = (name, label, hint) => `<label class="f">${label}${hint ? `<span class="hint">${hint}</span>` : ""}
    <input class="in" data-k="${name}" value="${esc(v[name] ?? "")}" inputmode="decimal"></label>`;
  // "默认"只是设备刚连上时用的模型；配了称呼的模型随时能叫到，所以每个模型都标出它的称呼
  const callPill = (entry) => d.call_names_enabled && d.callable[entry] ? `<span class="pill ai-soft" title="说“嗨 + 称呼”就换成它">称呼：${esc(d.callable[entry].slice(0, 3).join("、"))}${d.callable[entry].length > 3 ? "…" : ""}</span>` : "";
  const defaultPill = (on) => (on ? '<span class="pill ai">默认模型</span>' : "");
  const grokAliases = d.grok.bots.flatMap((g) => (d.callable[g.entry] || []).slice(0, 1));

  root.innerHTML = `
    <div class="page-head"><div><h1>大模型</h1><p class="sub">设备刚连上时用默认模型。给模型配了称呼后，句子开头说“嗨 + 称呼”就换成它，几个模型可以同时用（称呼在<a href="#calls">称呼</a>页配）。</p></div>
      <span class="pill ${d.kind === "other" ? "warn" : "ai"}">默认：${esc(current)}</span></div>
    ${d.kind === "other" ? `<div class="banner warn">当前默认的 ${esc(d.selected)} 不在后台管理范围内（可能是手动改了配置文件）。在下面选择一种并点"保存并设为默认"即可切换。</div>` : ""}
    ${d.running && d.running !== d.selected ? `<div class="banner warn">配置里的默认模型是 ${esc(d.selected)}，但服务仍在用 ${esc(d.running)}。</div>` : ""}

    <div data-tab="local"><div class="section-title" style="margin-top:0">本地 CLI 与智能体 · 用你自己的账号，不走云端 API 的 Key</div>
    <div class="choices three">
      <div class="choice ${agentView === "claude" ? "on" : ""}" data-agent="claude" style="cursor:pointer">
        ${logoTile(d.logos.claude_cli, "C", "lg")}
        <div><b>Claude Code CLI</b> ${defaultPill(usingCli)} ${callPill("ClaudeCLI")}
          <small>${inst.installed ? esc(`${inst.version} · ${inst.path}`) : '<span style="color:var(--err)">没有找到 Claude Code，请先安装并登录</span>'}</small></div>
      </div>
      <div class="choice ${agentView === "dsh" ? "on" : ""}" data-agent="dsh" style="cursor:pointer">
        ${logoTile(d.logos.dsh, "D", "lg")}
        <div><b>DeepSeek Harness</b> ${defaultPill(d.kind === "dsh")} ${callPill("DshCLI")}
          <small>${dsh.install && dsh.install.installed ? esc(`${dsh.install.version || "已安装"} · 用 DeepSeek 的 Key${dsh.install.node ? "" : " · 没找到 Node 24"}`) : '<span style="color:var(--err)">网关上没有找到 dsh</span>'}</small></div>
      </div>
      <div class="choice off" title="即将支持">
        ${logoTile(d.logos.codex, "X", "lg")}
        <div><b>Codex CLI</b> <span class="pill">即将支持</span><small>OpenAI 的本地编程助手</small></div>
      </div>
      <div class="choice ${d.kind === "grok" ? "on" : ""}" id="grok-choice" style="cursor:pointer" title="打开 Grok Bot 页">
        ${logoTile(d.logos.grok, "G", "lg")}
        <div><b>Grok Bot</b> ${defaultPill(d.kind === "grok")} ${grokAliases.length ? `<span class="pill ai-soft">称呼：${esc(grokAliases.slice(0, 3).join("、"))}${grokAliases.length > 3 ? "…" : ""}</span>` : ""}
          <small>${d.grok.bots.length ? `已勾选 ${d.grok.bots.length} 个 Bot${grokAliases.length < d.grok.bots.length ? "，有的还没配称呼" : ""}，叫名字就能派活` : "xAI 的云端 AI 同事：登录、勾选 Bot，叫名字派活，回复念给你听"}</small></div>
      </div>
    </div>
    <div class="card panel ${agentView === "dsh" ? "" : "hidden"}" id="dsh-form">${dshForm()}</div>
    <div class="card panel ${agentView === "claude" ? "" : "hidden"}" id="cli-form">
      ${c.exists ? `
      ${usingCli ? "" : `<div class="banner info">本地 CLI 不是默认模型${active ? `（默认是 ${esc(active.label)}）` : ""}${d.callable.ClaudeCLI ? "，但配了称呼，说“嗨 Claude”就能用它" : ""}。这里改的设置保存后，设备重新连接时生效；想让它当默认模型就点"保存并设为默认"。</div>`}
      <div class="cli-row"><div class="cli-k">模型</div><div>
        <div class="seg" data-k="model">${c.options.model.map((o) => `<button type="button" data-v="${o.value}" class="${o.value === v.model ? "on" : ""}">${o.label}<small>${esc(o.hint)}</small></button>`).join("")}
          <button type="button" data-v="__custom" class="${customModel ? "on" : ""}">自定义<small>填完整模型名</small></button></div>
        <input class="in mono hidden" id="model-custom" data-k="model_custom" value="${esc(customModel ? v.model : "")}" placeholder="例如 claude-sonnet-5-5" style="max-width:320px">
      </div></div>
      <div class="cli-row"><div class="cli-k">思考级别</div><div>
        <div class="seg" data-k="effort">${c.options.effort.map((o) => `<button type="button" data-v="${o.value}" class="${o.value === (v.effort || "") ? "on" : ""}">${o.label}</button>`).join("")}</div>
        <div class="small muted" style="margin-top:6px">越高想得越久、回复越慢。<span id="effort-note" class="hidden" style="color:var(--warn)">超高和最高可能要等十几秒才开口，语音对话不推荐。</span></div>
      </div></div>
      <div class="cli-row"><div class="cli-k">权限级别</div><div>
        ${c.level === "custom" ? '<div class="banner warn" style="margin:0 0 10px">当前的工具和权限模式是手动配置的，和下面三档都对不上。选一档保存后会按这档重新设置。</div>' : ""}
        <div class="levels">${c.options.level.map((lv) => `<button type="button" class="level ${lv.value === c.level ? "on" : ""} ${lv.value}" data-level="${lv.value}">
          <b>${esc(lv.label)}</b><small>${esc(lv.desc)}</small></button>`).join("")}</div>
        <label class="switch"><input type="checkbox" data-k="web" ${c.web ? "checked" : ""}><span>允许联网搜索</span>
          <small>可以搜索网页、打开网页，回答实时问题会多等几秒</small></label>
      </div></div>
      <div class="grid2" style="margin-top:6px">
        <label class="f">工作目录<span class="hint">读写文件只能在这个目录里</span><input class="in mono" data-k="workdir" value="${esc(v.workdir || "")}"></label>
        <label class="f">填充语<span class="hint">回复慢时先说这句，留空关闭</span><input class="in" data-k="first_reply_filler" value="${esc(v.first_reply_filler || "")}"></label>
      </div>
      <details class="adv"><summary>高级设置（超时、自动接续、当前开放的工具）</summary>
        <div class="grid3">
          ${num("turn_timeout_seconds", "单轮超时（秒）", "一个任务最长做多久，默认 600，填 0 不限制")}
          ${num("stall_timeout_seconds", "无响应超时（秒）", "卡住多久就中断；执行工具时不算，填 0 不检查")}
          ${num("idle_timeout_seconds", "空闲关闭进程（秒）", "填 0 每轮结束就关闭")}
          ${num("background_max_seconds", "后台最长（秒）", "打断、断开、单轮超时时 Claude 还在干活就转后台接着做，做完再汇报；最长做多久，默认 7200，填 0 打断就停")}
          ${num("background_after_seconds", "算作长任务（秒）", "用过工具、或做了这么久才转后台；更短的聊天被打断直接停，默认 30")}
          ${num("resume_window_minutes", "自动接续（分钟）", "这段时间内重连接着聊，填 0 只在说接续指令时接上")}
          ${num("filler_delay_seconds", "填充语等待（秒）")}
          ${num("progress_interval_seconds", "进度提示间隔（秒）", "第一次提示前等多久，之后逐渐拉长到 4 倍；默认 30，填 0 关闭")}
          <label class="f">进度提示<span class="hint">第一次说这句，之后报已用时间；留空用默认的“还在处理，请稍等”</span>
            <input class="in" data-k="progress_reply" value="${esc(v.progress_reply || "")}" placeholder="还在处理，请稍等"></label>
          <label class="f full">接续关键字<span class="hint">超过自动接续时间后，说这些话会接着上次的对话，用逗号分隔</span>
            <input class="in" data-k="resume_keywords" value="${esc((v.resume_keywords || []).join("，"))}"></label>
          <label class="f full">CLI 路径<span class="hint">留空自动查找</span><input class="in mono" data-k="cli_path" value="${esc(v.cli_path || "")}"></label>
          <div class="full"><label class="f">当前开放的工具<span class="hint">由权限级别和联网开关决定，权限模式 ${esc(v.permission_mode || "default")}</span></label>
            <div class="chips">${(v.allowed_tools || []).map((t) => { const info = c.options.tools.find((x) => x.name === t);
              return `<span class="chip on ${info && info.risky ? "risky" : ""}">${esc(t)}${info ? " " + esc(info.label) : ""}</span>`; }).join("")}</div></div>
        </div>
      </details>
      <div class="actions"><span class="result" id="cli-result"></span>
        <button class="btn" id="cli-reset">撤销修改</button>
        <button class="btn ${usingCli ? "primary" : ""}" id="cli-save">保存</button>
        ${usingCli ? "" : `<button class="btn primary ai" id="cli-use" ${inst.installed ? "" : "disabled"}>保存并设为默认</button>`}
      </div>` : '<div class="muted">配置文件里没有 ClaudeCLI 条目，请重新运行安装脚本生成配置。</div>'}
    </div>

    </div><div data-tab="api"><div class="section-title" style="margin-top:0">云端模型 · 填 API Key，统一走 OpenAI 协议</div>
    <div class="vendors">${d.vendors.map((x) => `<button class="vendor ${x.id === llmVendor ? "on" : ""} ${d.vendor === x.id ? "using" : ""}" data-vendor="${x.id}">
      <i class="${x.configured ? "set" : ""}"></i>${logoTile(x.logo, x.label)}<span><b>${esc(x.label)}</b>
      <small>${d.vendor === x.id ? "✓ 默认" : x.configured ? (d.callable[x.entry] ? `称呼：${esc(d.callable[x.entry][0])}` : "已配置") : "未配置"}</small></span></button>`).join("")}</div>
    <div class="card panel" id="api-form"></div></div>`;

  $("grok-choice").onclick = () => openPage("grokbot");
  root.querySelectorAll("[data-agent]").forEach((b) => (b.onclick = () => {
    agentView = b.dataset.agent;
    root.querySelectorAll("[data-agent]").forEach((y) => y.classList.toggle("on", y === b));
    $("dsh-form").classList.toggle("hidden", agentView !== "dsh"); $("cli-form").classList.toggle("hidden", agentView !== "claude");
  }));
  bindDshForm();

  // ----- 本地 CLI -----
  const form = $("cli-form");
  const segValue = (k) => { const on = form.querySelector(`.seg[data-k="${k}"] .on`); return on ? on.dataset.v : ""; };
  const cliValues = () => {
    const out = {};
    form.querySelectorAll("input[data-k], select[data-k]").forEach((el) => (out[el.dataset.k] = el.type === "checkbox" ? el.checked : el.value));
    out.model = segValue("model") === "__custom" ? out.model_custom.trim() : segValue("model");
    delete out.model_custom;
    out.effort = segValue("effort");
    out.level = (form.querySelector("[data-level].on") || {}).dataset?.level || c.level;
    out.resume_keywords = (out.resume_keywords || "").split(/[,，]/).map((s) => s.trim()).filter(Boolean);
    return out;
  };
  let cliDirty = () => false;
  if (c.exists) {
    const result = (html) => ($("cli-result").innerHTML = html);
    const syncModel = () => $("model-custom").classList.toggle("hidden", segValue("model") !== "__custom");
    const syncEffort = () => $("effort-note").classList.toggle("hidden", !(c.options.effort.find((o) => o.value === segValue("effort")) || {}).slow);
    form.querySelectorAll(".seg button").forEach((b) => (b.onclick = () => {
      b.parentElement.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
      syncModel(); syncEffort();
    }));
    form.querySelectorAll("[data-level]").forEach((b) => (b.onclick = async () => {
      const lv = b.dataset.level;
      if (lv !== "read" && !b.classList.contains("on") && !(await (lv === "auto"
          ? ask("开启 Auto？", { text: "Claude 可以在电脑上执行命令，由它自己判断风险，低风险的会自动执行。语音可能被误识别。", ok: "开启", danger: true })
          : ask("允许编辑文件？", { text: "Claude 可以在工作目录里新建和修改文件，不再询问。", ok: "允许" })))) return;
      form.querySelectorAll("[data-level]").forEach((x) => x.classList.toggle("on", x === b));
    }));
    syncModel(); syncEffort();
    cliDirty = snapshot(cliValues);
    $("cli-reset").onclick = () => { page.dirty = null; openPage("llm", true); };
    $("cli-save").onclick = (e) => busy(e.target, async () => {
      try {
        const r = await api("llm/claude", cliValues());
        toast(r.changed.length ? r.note : "没有修改", r.failed); page.dirty = null; await openPage("llm", true);
      } catch (err) { result(`<span style="color:var(--err)">${esc(err.message)}</span>`); }
    });
    if ($("cli-use")) $("cli-use").onclick = (e) => busy(e.target, async () => {
      try {
        await api("llm/claude", cliValues());
        const r = await api("llm/use", { kind: "cli" });
        toast(r.note, r.failed); page.dirty = null; await openPage("llm", true);
      } catch (err) { result(`<span style="color:var(--err)">${esc(err.message)}</span>`); }
    });
  }

  // ----- API Key -----
  let apiDirty = () => false;
  const renderApi = () => {
    const x = d.vendors.find((y) => y.id === llmVendor), using = d.vendor === x.id;
    const box = $("api-form");
    box.innerHTML = `
      ${using ? "" : `<div class="banner info">${esc(x.label)} 不是默认模型${active ? `（默认是 ${esc(active.label)}）` : ""}${d.callable[x.entry] ? `，但配了称呼“${esc(d.callable[x.entry][0])}”，叫名字就能用它` : "。填好保存后到称呼页配上称呼，就能叫名字用它"}；想让它当默认模型就点"保存并设为默认"。</div>`}
      ${x.conflict ? `<div class="banner err">配置里已有一个叫 ${esc(x.entry)} 的条目，但不是 OpenAI 兼容类型，请在配置文件里改名或删掉它。</div>` : ""}
      ${x.hint ? `<div class="banner info">${esc(x.hint)}</div>` : ""}
      <div class="grid2">
        <label class="f">接口地址<input class="in mono" id="api-url" value="${esc(x.base_url)}" placeholder="https://…/v1"></label>
        <label class="f">模型${x.models.length ? '<span class="hint">可从列表选，也可以手填</span>' : ""}
          <input class="in mono" id="api-model" value="${esc(x.model)}" list="api-models" placeholder="模型名称">
          <datalist id="api-models">${x.models.map((m) => `<option value="${esc(m)}">`).join("")}</datalist>
          <button type="button" class="btn sm ai-ring" id="api-fetch" style="margin-top:6px"><span>读取模型列表</span></button></label>
        <div class="full chips" id="api-list" style="margin-top:0"></div>
        <label class="f full">API Key${x.key_optional ? '<span class="hint">本机服务不需要 Key 时可以留空</span>' : ""}
          <input class="in mono" id="api-key" type="password" autocomplete="off"
            placeholder="${x.key_set ? `已设置 ${esc(x.key_hint)}，输入新值可替换` : "未设置，粘贴后保存"}"></label>
      </div>
      <p class="muted small" style="margin:8px 0 0">Key 只保存在这台电脑的配置文件里，页面上只显示首尾 4 位。</p>
      <div class="actions"><span class="result" id="api-result"></span>
        <button class="btn ai-ring" id="api-test"><span>测试连接</span></button>
        <button class="btn ${using ? "primary" : ""}" id="api-save">保存</button>
        ${using ? "" : '<button class="btn primary ai" id="api-use">保存并设为默认</button>'}</div>`;
    const values = () => ({ base_url: $("api-url").value.trim(), model: $("api-model").value.trim(), api_key: $("api-key").value.trim() });
    apiDirty = snapshot(values);
    const result = (html) => ($("api-result").innerHTML = html);
    const bad = (msg) => result(`<span style="color:var(--err)">${esc(msg)}</span>`);
    $("api-fetch").onclick = (e) => busy(e.target, () => fetchModels($("api-url").value, $("api-key").value, x.id, $("api-list"), $("api-model")));
    $("api-test").onclick = (e) => busy(e.target, async () => {
      result('<span class="muted">正在发一句话测试（推理型模型要先想一会儿，最多等一分钟）…</span>');
      try {
        const r = await api(`llm/vendors/${x.id}/test`, values());
        result(`<span style="color:var(--ok)">✓ 连接正常，${r.seconds < 1 ? "不到 1 秒" : r.seconds + " 秒"}收到回复“${esc(r.reply)}”</span>`);
      }
      catch (err) { bad(err.message); }
    });
    $("api-save").onclick = (e) => busy(e.target, async () => {
      try { const r = await api(`llm/vendors/${x.id}`, values()); toast(r.changed.length ? r.note : "没有修改", r.failed); page.dirty = null; await openPage("llm", true); }
      catch (err) { bad(err.message); }
    });
    if ($("api-use")) $("api-use").onclick = (e) => busy(e.target, async () => {
      try {
        await api(`llm/vendors/${x.id}`, values());
        const r = await api("llm/use", { kind: "api", vendor: x.id });
        toast(r.note, r.failed); page.dirty = null; await openPage("llm", true);
      } catch (err) { bad(err.message); }
    });
  };
  root.querySelectorAll("[data-vendor]").forEach((b) => (b.onclick = async () => {
    if (apiDirty() && !(await ask("换一个厂商？", { text: "这个厂商的修改还没保存，切换后会丢掉。", ok: "不保存，切换", danger: true }))) return;
    llmVendor = b.dataset.vendor;
    root.querySelectorAll("[data-vendor]").forEach((y) => y.classList.toggle("on", y === b));
    renderApi();
  }));
  renderApi();
  page.dirty = () => cliDirty() || apiDirty() || visionDirty();
  const box = document.createElement("div");
  box.dataset.tab = "vision";
  root.appendChild(box);
  renderVision(box);
  // 二级标签（设计画布第 64 块）：标签上标出默认模型在哪一类
  const localDef = ["cli", "dsh", "grok"].includes(d.kind);
  tabify(root, [{ id: "local", label: "本地和智能体", short: "本地", icon: "bot", ai: true, badge: localDef ? "默认" : "", kind: "def", def: localDef },
    { id: "api", label: "云端 API", icon: "cloud", ai: true, badge: d.kind === "api" ? "默认" : "", kind: "def", def: !localDef }, { id: "vision", label: "看图模型", short: "看图", icon: "eye", ai: true }]);
}

// 看图模型（拍照问答，core/agent/photo_ask.py；设计画布第 15 块 A）。「大模型」里填过 Key 的同一家直接沿用
let visionPick = null;
const visionDirty = () => !!($("vision-key") && $("vision-key").value.trim());
const VISION_MARK = { deepseek: "D", zhipu: "智", qwen: "千", doubao: "豆", kimi: "K", stepfun: "阶", siliconflow: "硅", openai: "O",
  gemini: "G", claude: "C", ollama: "🦙", custom: "⋯" };
async function renderVision(box) {
  const d = await api("vision");
  if (!visionPick || !d.providers.find((p) => p.id === visionPick)) visionPick = d.selected || (d.providers.find((x) => x.shared_key) || d.providers[0]).id;
  const p = d.providers.find((x) => x.id === visionPick);
  const state = (x) => x.id === d.selected ? (x.configured ? '<span class="pill ok">使用中</span>' : '<span class="pill warn">已选，缺 Key</span>')
    : x.own_key ? '<span class="pill">已配置</span>' : x.shared_key ? '<span class="pill ok">已有 Key</span>' : x.local ? '<span class="pill">本机/局域网</span>' : "";
  const customModel = p.model && !p.models.includes(p.model);
  box.innerHTML = `
    <div class="card panel">
      <h2 style="margin:0 0 6px">看图模型 ${d.ready ? '<span class="pill ok">可以用</span>' : '<span class="pill warn">还没配好</span>'}</h2>
      <p class="muted small" style="margin:0 0 14px">设备上说“帮我看下这是什么”，手机扫码拍照，照片交给这里选的模型。「大模型」里填过 Key 的同一家直接沿用（标「已有 Key」）。DeepSeek 只有 V4.1 Flash 能看图。</p>
      <div class="choices three vgrid">${d.providers.map((x) => `
        <button class="choice ${x.id === visionPick ? "on" : ""}" data-vision="${esc(x.id)}">
          ${logoTile(x.logo, VISION_MARK[x.id] || x.label, "lg")}
          <div><b>${esc(x.label)}</b> ${state(x)}<small>${esc(x.note)}</small></div></button>`).join("")}</div>
      <div class="grid2" style="margin-top:14px">
        <label class="f">模型<span class="hint">可以选，也可以手填</span>
          <input class="in mono" id="vision-model" value="${esc(p.model)}" list="vision-models" placeholder="模型名">
          <datalist id="vision-models">${p.models.map((m) => `<option value="${esc(m)}">`).join("")}</datalist></label>
        <label class="f">接口地址${p.local ? '<span class="hint">本机或局域网的地址</span>' : '<span class="hint">一般不用改</span>'}
          <input class="in mono" id="vision-url" value="${esc(p.url)}" placeholder="http://…/v1"></label>
        <label class="f full">API Key${p.shared_key && !p.own_key ? '<span class="hint">留空：沿用「大模型 → ' + esc(p.label) + '」的 Key</span>' : p.local ? '<span class="hint">不需要就留空</span>' : ""}
          <input class="in mono" id="vision-key" type="password" autocomplete="off" placeholder="${p.own_key ? "已设置，输入新值可替换" : p.shared_key ? "沿用大模型页的 Key" : p.local ? "留空" : "未设置，粘贴后保存"}"></label>
      </div>
      ${p.local ? '<div class="chips" id="vision-list"></div>' : ""}
      <p class="muted small" style="margin:8px 0 14px">${p.key_url ? `<a href="${esc(p.key_url)}" target="_blank" rel="noopener">去这里创建 API Key</a>。` : ""}Key 只保存在这台电脑的配置文件里。「试一下」用已保存的设置发一张测试图。</p>
      <div class="actions"><span class="result muted" id="vision-result"></span>
        ${p.local ? '<button class="btn ai-ring" id="vision-fetch"><span>读取模型列表</span></button>' : ""}
        <button class="btn ai-ring" id="vision-test"><span>试一下</span></button>
        <button class="btn primary ai" id="vision-save">${p.id === d.selected ? "保存" : "保存并使用"}</button></div>
    </div>`;
  void customModel;
  box.querySelectorAll("[data-vision]").forEach((b) => (b.onclick = () => { visionPick = b.dataset.vision; renderVision(box); }));
  $("vision-save").onclick = (ev) => busy(ev.target, async () => {
    try {
      await api("vision", { provider: p.id, api_key: $("vision-key").value.trim(), model: $("vision-model").value.trim(), url: $("vision-url").value.trim() });
      toast("看图模型已保存"); renderVision(box);
    } catch (err) { toast(err.message, true); }
  });
  if ($("vision-fetch")) $("vision-fetch").onclick = (ev) => busy(ev.target, () => fetchModels($("vision-url").value, $("vision-key").value, p.id === "ollama" ? "ollama" : "", $("vision-list"), $("vision-model"), true));
  $("vision-test").onclick = (ev) => busy(ev.target, async () => {
    const out = $("vision-result"), t0 = performance.now();
    out.textContent = "正在问看图模型…"; out.className = "result muted";
    try {
      const r = await api("vision/test", {});
      const sec = ((performance.now() - t0) / 1000).toFixed(1);
      out.textContent = r.ok ? `✓ ${r.message}（${sec} 秒）` : "✗ " + r.error;
      out.className = "result"; out.style.color = r.ok ? "var(--ok)" : "var(--err)";
    } catch (err) { out.textContent = "✗ " + err.message; out.style.color = "var(--err)"; }
  });
}

// 问 OpenAI 兼容服务（Ollama、LM Studio 等）有哪些模型，点一个填进 input（设计画布第 15 块 C）
async function fetchModels(url, key, vendor, listBox, input, visionFirst) {
  listBox.innerHTML = '<span class="muted small">正在读取…</span>';
  try {
    const r = await api("models/list", { url: url.trim(), api_key: (key || "").trim(), vendor });
    const models = visionFirst ? [...r.models].sort((a, b) => (b.vision ? 1 : 0) - (a.vision ? 1 : 0)) : r.models;
    listBox.innerHTML = models.map((m) => `<button type="button" class="chip ${m.id === input.value ? "on" : ""}" data-m="${esc(m.id)}">${esc(m.id)}${m.size ? ` <span class="muted small">${esc(m.size)}</span>` : ""}${m.vision ? ' <span class="muted small">能看图</span>' : ""}</button>`).join("");
    listBox.querySelectorAll("[data-m]").forEach((b) => (b.onclick = () => {
      input.value = b.dataset.m; listBox.querySelectorAll(".chip").forEach((c) => c.classList.toggle("on", c === b));
      input.dispatchEvent(new Event("input"));
    }));
  } catch (err) { listBox.innerHTML = `<span class="small" style="color:var(--err)">${esc(err.message)}</span>`; }
}
