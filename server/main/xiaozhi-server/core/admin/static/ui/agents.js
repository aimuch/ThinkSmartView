"use strict";
// ---------- [xiaozhi-hub] 智能体（设计画布第 18 块）：叫名字派活，做完回来汇报 ----------

let agentEdit = null;   // 正在编辑的自己加的智能体：条目名，"new:<类型>" 是新建
async function renderAgents(root) {
  const d = await api("agents");
  const ST = { ready: ["", "就绪"], setup: ["w", "没设置"], missing: ["x", "没装"] };
  const pill = (state) => { const [c, t] = ST[state] || ["x", state]; return `<span class="ag-st ${c}"><i></i>${t}</span>`; };
  const aliases = (a) => (a && a.length ? "称呼 " + a.slice(0, 2).join("、") : "还没配称呼");
  const isDefault = (entry) => (entry === d.default ? '<span class="pill ai" style="margin-left:6px">默认</span>' : "");
  const MARK = { dsh: ["D", "#1f3a8a", "#cfe0ff"], claude: ["C", "#fef3c7", "#b45309"] };
  const grok = d.cloud;
  root.innerHTML = `
    <div class="page-head"><div><h1>智能体</h1><p class="sub">叫名字把事交给它：回答慢的转到后台接着做，做完在设备上汇报。「大模型」页管平时聊天用哪个模型，这一页管能派活的。</p></div></div>
    <div class="ag-grp">本机<span>跑在网关这台电脑上</span></div>
    <div class="ag-cards">
      ${d.local.map((a) => `<button class="ag-card" data-go-llm="${a.id}"><div class="ag-top">${logoTile(a.logo, MARK[a.id][0], "md")}
        <div><b>${esc(a.name)}${isDefault(a.entry)}</b><small>${esc(a.sub)} · ${esc(aliases(a.aliases))}</small></div>${pill(a.state)}</div>
        <div class="ag-tags">${a.id === "dsh" ? '<span class="b">读写工作目录</span><span>联网搜索</span><span>用 DeepSeek 的 Key</span>' : '<span class="b">读写工作目录</span><span>要 Claude 账号</span>'}${a.version ? `<span>${esc(a.version)}</span>` : ""}</div></button>`).join("")}
      <div class="ag-card off"><div class="ag-top">${logoTile(d.logos.codex, "X", "md")}<div><b>Codex CLI</b><small>即将支持</small></div></div></div>
    </div>
    <div class="ag-grp">云端同事</div>
    <div class="ag-cards">
      <button class="ag-card" id="ag-grok"><div class="ag-top">${logoTile(d.logos.grok, "G", "md")}
        <div><b>Grok Bot</b><small>xAI · ${grok.bots.length ? `${grok.bots.length} 个 Bot：${esc(grok.bots.slice(0, 2).map((b) => b.bot_name).join("、"))}` : "叫 Bot 的名字派活"}</small></div>
        ${pill(grok.logged_in ? (grok.bots.length ? "ready" : "setup") : "setup").replace("没设置", grok.logged_in ? "没勾选 Bot" : "没登录")}</div>
        <div class="ag-tags"><span class="b">云端电脑</span><span>网关关机也在做</span><span>有浏览器</span></div></button>
    </div>
    <div class="ag-grp">自己加的<span>OpenAI 兼容接口（Hermes Agent 等）、Dify、Coze</span></div>
    <div class="ag-cards">
      ${d.custom.map((a) => { const k = d.kinds.find((x) => x.id === a.kind); return `<button class="ag-card ${agentEdit === a.entry ? "on" : ""}" data-agent-edit="${esc(a.entry)}">
        <div class="ag-top">${logoTile(a.logo, a.name, "md")}
        <div><b>${esc(a.name)}${isDefault(a.entry)}</b><small>${esc(k ? k.label : a.kind)} · ${esc(aliases(a.aliases))}</small></div>${pill(a.ready ? "ready" : "setup")}</div>
        <div class="ag-tags">${a.kind === "dify" ? `<span class="b">${a.mode === "workflows/run" ? "流水线（工作流）" : "Dify 应用"}</span>` : a.kind === "coze" ? '<span class="b">Coze</span>' : `<span class="b">${a.background ? "慢了转后台" : "一直等着"}</span>`}
          ${a.base_url ? `<span class="mono">${esc(a.base_url.replace(/^https?:\/\//, "").slice(0, 28))}</span>` : ""}</div></button>`; }).join("")}
      <button class="ag-add ai-ring" data-agent-edit="new"><span>＋ 加一个智能体</span></button>
    </div>
    <div class="card panel ag-form ${agentEdit ? "" : "hidden"}" id="ag-form"></div>
    <div class="section-title">智能体和流水线</div>
    <div class="card panel small muted" style="line-height:1.8">
      <b style="color:var(--text)">智能体</b>（DSH、Hermes、Grok Bot、Claude Code）：给它目标，它自己决定用哪些工具、做几步。<b style="color:var(--text)">流水线</b>（Dify 工作流）：步骤是你在 Dify 里事先连好的。两种都是「叫名字派活、等结果」，所以放在一起；称呼在<a href="#calls">称呼</a>页也能改。
    </div>`;
  root.querySelectorAll("[data-go-llm]").forEach((b) => (b.onclick = () => { agentView = b.dataset.goLlm; openPage("llm"); }));
  $("ag-grok").onclick = () => openPage("grokbot");
  root.querySelectorAll("[data-agent-edit]").forEach((b) => (b.onclick = () => {
    agentEdit = b.dataset.agentEdit === "new" ? "new:openai" : b.dataset.agentEdit; renderAgents(root);
  }));
  if (agentEdit) renderAgentForm($("ag-form"), d, root);
}

function renderAgentForm(box, d, root) {
  const isNew = agentEdit.startsWith("new:");
  const a = isNew ? { kind: agentEdit.slice(4), name: "", base_url: "", model: "", mode: "chat-messages", bot_id: "", background: true, aliases: [], key_set: false }
    : d.custom.find((x) => x.entry === agentEdit);
  if (!a) { agentEdit = null; box.classList.add("hidden"); return; }
  const kind = d.kinds.find((k) => k.id === a.kind);
  const seg = (items, cur, attr) => `<div class="seg">${items.map((x) => `<button type="button" data-${attr}="${esc(x.value)}" class="${x.value === cur ? "on" : ""}">${esc(x.label)}</button>`).join("")}</div>`;
  box.innerHTML = `
    <h2 style="margin:0 0 4px;font-size:15px">${isNew ? "加一个智能体" : esc(a.name)}</h2>
    ${isNew ? `<div class="cli-row"><div class="cli-k">类型</div><div>${seg(d.kinds.map((k) => ({ value: k.id, label: k.label })), a.kind, "kind")}
      <div class="small muted" style="margin-top:6px">${esc(kind.hint)}</div></div></div>` : ""}
    <div class="grid2" style="margin-top:8px">
      <label class="f">名字<span class="hint">播报和设备上显示</span><input class="in" id="ag-name" maxlength="20" value="${esc(a.name)}" placeholder="${a.kind === "openai" ? "Hermes" : a.kind === "dify" ? "菜谱助手" : "我的扣子"}"></label>
      <label class="f">称呼<span class="hint">逗号分隔，说「嗨 + 称呼」叫它；留空用名字</span><input class="in" id="ag-aliases" value="${esc((a.aliases || []).join("，"))}" placeholder="${a.kind === "openai" ? "hermes，赫尔墨斯" : a.kind === "dify" ? "菜谱助手" : "扣子"}"></label>
      ${a.kind !== "coze" ? `<label class="f full">接口地址<span class="hint">${a.kind === "openai" ? "Hermes：在它的 ~/.hermes/.env 里开 API_SERVER_ENABLED=true，默认 http://127.0.0.1:8642/v1；在别的电脑上要把 API_SERVER_HOST 设成 0.0.0.0" : "自己部署的 Dify 填它的 /v1 地址"}</span>
        <input class="in mono" id="ag-url" value="${esc(a.base_url || kind.base_url)}"></label>` : ""}
      ${a.kind === "openai" ? `<label class="f">模型<span class="hint">Hermes 不看这个，留空就行</span><input class="in mono" id="ag-model" value="${esc(a.model)}"></label>` : ""}
      ${a.kind === "coze" ? `<label class="f">bot_id<span class="hint">智能体网址里 /bot/ 后面那串数字</span><input class="in mono" id="ag-bot" value="${esc(a.bot_id)}"></label>` : ""}
      <label class="f ${a.kind === "openai" ? "" : "full"}">${a.kind === "coze" ? "个人令牌" : a.kind === "dify" ? "应用的 API Key" : "API Key"}<span class="hint">${a.kind === "openai" ? "Hermes 填 API_SERVER_KEY；不用就留空" : ""}</span>
        <input class="in mono" id="ag-key" type="password" autocomplete="off" placeholder="${a.key_set ? `已设置 ${esc(a.key_hint || "")}，输入新值可替换` : a.kind === "openai" ? "不用就留空" : "未设置"}"></label>
    </div>
    ${a.kind === "dify" ? `<div class="cli-row" style="margin-top:8px"><div class="cli-k">Dify 类型</div><div>${seg(d.dify_modes, a.mode, "mode")}
      <div class="small muted" style="margin-top:6px">工作流的输入变量要叫 query，输出变量要叫 answer。</div></div></div>` : ""}
    ${a.kind === "openai" ? `<div class="cli-row" style="margin-top:8px"><div class="cli-k">慢了怎么办</div><div>${seg([{ value: "bg", label: "转后台，做完汇报" }, { value: "wait", label: "一直等着" }], a.background ? "bg" : "wait", "bg")}</div></div>` : ""}
    <div class="actions"><span class="result muted" id="ag-result">${a.kind === "openai" ? "智能体自己有工具和记忆；小麦只把这台设备的对话发过去，念它的回答。" : ""}</span>
      ${isNew ? "" : '<button class="btn danger" id="ag-del">删除</button><button class="btn ai-ring" id="ag-test"><span>测试</span></button>'}
      <button class="btn" id="ag-cancel">取消</button><button class="btn primary ai" id="ag-save">保存</button></div>`;
  const segVal = (attr) => (box.querySelector(`[data-${attr}].on`) || {}).dataset?.[attr];
  box.querySelectorAll(".seg button").forEach((b) => (b.onclick = () => {
    if (b.dataset.kind) { agentEdit = "new:" + b.dataset.kind; return renderAgentForm(box, d, root); }
    b.parentElement.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
  }));
  const out = (html) => ($("ag-result").innerHTML = html);
  $("ag-cancel").onclick = () => { agentEdit = null; renderAgents(root); };
  $("ag-save").onclick = (e) => busy(e.target, async () => {
    const raw = $("ag-aliases").value.trim();
    const body = { kind: a.kind, entry: isNew ? "" : a.entry, name: $("ag-name").value, api_key: $("ag-key").value.trim(),
      aliases: raw ? raw.split(/[,，、\s]+/).filter(Boolean) : null };
    if ($("ag-url")) body.base_url = $("ag-url").value.trim();
    if ($("ag-model")) body.model = $("ag-model").value.trim();
    if ($("ag-bot")) body.bot_id = $("ag-bot").value.trim();
    if (a.kind === "dify") body.mode = segVal("mode");
    if (a.kind === "openai") body.background = segVal("bg") !== "wait";
    try { const r = await api("agents", body); agentEdit = r.entry; toast("已保存，说「嗨 + 称呼」就能叫它"); await renderAgents(root); }
    catch (err) { out(`<span style="color:var(--err)">${esc(err.message)}</span>`); }
  });
  if ($("ag-test")) $("ag-test").onclick = (e) => busy(e.target, async () => {
    out('<span class="muted">正在问它「你好」…（智能体可能要想一会儿，最多等 60 秒）</span>');
    try { const r = await api("agents/test", { entry: a.entry });
      out(r.ok ? `<span style="color:var(--ok)">✓ ${r.seconds} 秒：${esc(r.reply)}</span>` : `<span style="color:var(--err)">✗ ${esc(r.error)}</span>`); }
    catch (err) { out(`<span style="color:var(--err)">${esc(err.message)}</span>`); }
  });
  if ($("ag-del")) $("ag-del").onclick = async (e) => {
    const btn = e.currentTarget;
    if (!(await ask(`删掉「${a.name}」？`, { text: "它的称呼也一起删掉。", ok: "删掉", danger: true }))) return;
    busy(btn, async () => {
      try { await api("agents/delete", { entry: a.entry }); agentEdit = null; toast("已删除"); await renderAgents(root); }
      catch (err) { out(`<span style="color:var(--err)">${esc(err.message)}</span>`); }
    });
  };
}

// ---------- Grok Bot ----------

async function renderGrokBot(root) {
  const d = await api("grokbot");
  const acc = d.account, login = d.login, entries = d.entries, bots = d.bots;
  const fmt = (t) => (t ? new Date(t * 1000).toLocaleString() : "");
  const days = acc.expires_at ? Math.floor((acc.expires_at * 1000 - Date.now()) / 86400000) : 0;
  const stillHere = () => page.name === "grokbot";  // 读取 Bot 列表可能要等几分钟，用户离开了就别把页面拉回来
  const checked = new Set(entries.map((e) => e.bot_id));
  const aliasesOf = (id) => ((entries.find((e) => e.bot_id === id) || {}).aliases || []);
  // 还没从云端读过列表时，先列出已勾选的
  const list = bots || entries.map((e) => ({ id: e.bot_id, name: e.bot_name, preview: "", busy: false }));
  root.innerHTML = `
    <p class="small" style="margin:0 0 6px"><a href="#agents">‹ 智能体</a></p>
    <div class="page-head"><div><h1>Grok Bot</h1><p class="sub">xAI 的云端 AI 同事。用 Cursor 账号登录后勾选 Bot，它的名字会自动成为称呼，对设备说“嗨 孙悟空，帮我……”就能派活，它的回复会念出来；长任务做完后在 Grok Bot App 里也能看到。</p></div>
      <span class="pill ${acc.logged_in ? "ok" : "warn"}">${acc.logged_in ? "已登录" : acc.needs_login ? "登录已失效" : "未登录"}</span></div>
    <div class="banner warn">走的是 Grok Bot 桌面 App 用的内部接口，不是官方公开的 API：App 升级后可能失效，使用频率请和手动聊天相当。凭证只保存在本机，不会显示在页面上。</div>
    <div class="section-title">账号</div>
    <div class="card panel">
      ${login.pending ? `<div class="banner info">正在等待你在浏览器里批准登录。页面没有自动打开的话，复制下面的地址在浏览器里打开，登录 Cursor 账号后点“批准”（不是“打开 Grok Bot”）。</div>
        <div class="kv"><div class="k">登录地址</div><code style="word-break:break-all">${esc(login.url)}</code><button class="btn sm copy" data-copy="${esc(login.url)}">复制</button></div>
        <div class="actions"><a class="btn" href="${esc(login.url)}" target="_blank" rel="noopener">打开登录页</a><button class="btn" id="gb-cancel">取消</button></div>`
      : `${login.result && !login.result.ok ? `<div class="banner err">${esc(login.result.note)}</div>` : ""}
        ${acc.logged_in ? `<p style="margin:0 0 12px">${days >= 0 ? `已登录，登录有效期还有 ${days} 天（到 ${esc(fmt(acc.expires_at))}）。快到期时会自动续期` : "已登录，下次使用时会自动续期"}；续期失败这里会提示重新登录。</p>`
          : acc.needs_login ? '<p style="margin:0 0 12px">登录已失效（服务端要求重新登录），请重新登录。</p>'
          : '<p style="margin:0 0 12px">还没登录。点“登录”会给出一个 Cursor 的登录地址，在浏览器里批准即可，不需要在这里输入密码。</p>'}
        <div class="actions" style="justify-content:flex-start"><button class="btn primary" id="gb-login">${acc.logged_in ? "重新登录" : "登录"}</button>
          ${acc.logged_in || acc.needs_login ? '<button class="btn" id="gb-logout">退出登录</button>' : ""}</div>`}
    </div>
    <div class="section-title">Bot</div>
    <div class="card panel">
      ${!acc.logged_in ? '<p class="muted" style="margin:0">登录后再读取 Bot 列表。</p>' : `
      ${d.bots_error ? `<div class="banner err">读取 Bot 列表失败：${esc(d.bots_error)}</div>` : ""}
      <p class="muted small" style="margin:0 0 4px">${bots ? `列表读取于 ${esc(fmt(d.bots_at))}。` : "还没从云端读取 Bot 列表（会唤醒休眠的云端电脑，要几秒）。"}勾选保存后自动用 Bot 的名字做称呼；想改写法、或按你的发音录入，到<a href="#calls">称呼</a>页。名字含空格标点、或已被别的模型占用时不会自动配，要到称呼页手动加。</p>
      ${list.length ? list.map((b) => `<label class="switch" style="margin-top:8px"><input type="checkbox" data-bot="${esc(b.id)}" data-name="${esc(b.name)}" ${checked.has(b.id) ? "checked" : ""}>
          <span>${esc(b.name)}${b.busy ? ' <span class="pill">忙</span>' : ""}${checked.has(b.id) ? (aliasesOf(b.id).length ? ` <span class="pill ok">称呼：${esc(aliasesOf(b.id).join("、"))}</span>` : ' <span class="pill warn">还没配称呼</span>') : ""}</span>
          <small>${esc(b.preview || "")}</small></label>`).join("") : '<p class="muted" style="margin:8px 0 0">没有 Bot。先在 Grok Bot App 里创建，再点“重新读取”。</p>'}
      <div class="actions"><span class="result muted">保存后马上生效，不用重启服务。</span>
        <button class="btn" id="gb-refresh">${bots ? "重新读取" : "读取 Bot 列表"}</button><button class="btn primary" id="gb-save">保存</button></div>`}
    </div>`;
  root.querySelectorAll("[data-copy]").forEach((b) => (b.onclick = () => copyText(b.dataset.copy)));
  if ($("gb-login")) $("gb-login").onclick = (e) => busy(e.target, async () => {
    try { const r = await api("grokbot/login", {}); window.open(r.url, "_blank", "noopener"); if (stillHere()) await openPage("grokbot", true); }
    catch (err) { toast(err.message, true); }
  });
  if ($("gb-cancel")) $("gb-cancel").onclick = async () => { await api("grokbot/login/cancel", {}); await openPage("grokbot", true); };
  if ($("gb-logout")) $("gb-logout").onclick = async () => {
    if (!(await ask("退出 Grok Bot 登录？", { text: "会删除本机保存的凭证，之后设备叫不到 Grok Bot。正在进行的对话会做完。", ok: "退出登录", danger: true }))) return;
    await api("grokbot/logout", {}); await openPage("grokbot", true);
  };
  if ($("gb-refresh")) $("gb-refresh").onclick = (e) => busy(e.target, async () => {
    try { await api("grokbot/bots/refresh", {}); if (stillHere()) await openPage("grokbot", true); } catch (err) { toast(err.message, true); }
  });
  if ($("gb-save")) $("gb-save").onclick = (e) => busy(e.target, async () => {
    const picked = [...root.querySelectorAll("[data-bot]:checked")].map((c) => ({ id: c.dataset.bot, name: c.dataset.name }));
    try { const r = await api("grokbot/bots", { bots: picked }); toast(r.changed.length ? r.note : "没有修改"); await openPage("grokbot", true); }
    catch (err) { toast(err.message, true); }
  });
  if (login.pending) {
    // 等批准期间每 3 秒看一次，登录成功后自动刷新本页
    page.timer = setInterval(async () => {
      if (document.hidden) return;
      try { const s = await api("grokbot", undefined, true); if (!s.login.pending) { clearInterval(page.timer); page.timer = null; await openPage("grokbot", true); } }
      catch (e) { onDevicesError(e); }
    }, 3000);
  }
}

// ---------- 呼名 ----------

// ---------- 记忆：聊天记录里被截掉的旧对话总结成的"关于用户"的要点，每台设备一份，所有 API 模型共用 ----------
async function renderMemory(root) {
  const d = await api("memory");
  const st = d.settings;
  const SOURCE = { summary: "自动总结", manual: "后台修改", cleared: "已清空" };
  const fmt = (t) => (t ? new Date(t * 1000).toLocaleString("zh-CN", { hour12: false }) : "");
  const edits = {};  // device -> 编辑框里的内容（改过才有）
  page.dirty = () => d.devices.some((x) => edits[x.device] !== undefined && edits[x.device] !== x.memory.summary);
  const status = !st.enabled ? '<span class="pill">聊天记录未开启</span>'
    : st.summary ? '<span class="pill ok">自动总结已开启</span>' : '<span class="pill">自动总结已关闭</span>';
  root.innerHTML = `
    <div class="page-head"><div><h1>记忆</h1><p class="sub">聊天记录按设备和模型存在本机（data/chat.db），每次只把最近 ${st.max_messages} 条（约 ${st.max_tokens} token 以内）发给模型；
      更早的部分自动总结成这里的记忆，放进系统提示。同一台设备的所有 API 模型共用一份记忆，Claude Code 和 Grok Bot 不用它（它们的上下文在自己的会话里）。
      在这里修改或清空后，下一次提问就按新的来。</p></div>${status}</div>
    <div id="mem-list"></div>`;
  const list = $("mem-list");
  const draw = () => {
    if (!d.devices.length) { list.innerHTML = '<div class="card panel muted">还没有聊天记录。设备聊过几轮、旧对话被截掉后，这里会出现总结出来的记忆。</div>'; return; }
    list.innerHTML = d.devices.map((x) => {
      const m = x.memory, value = edits[x.device] ?? m.summary;
      const models = x.models.map((o) => `${esc(o.label)} ${o.count} 条${o.agent ? "（不总结）" : ""}`).join("、") || "没有聊天记录";
      return `<div class="card panel" data-device="${esc(x.device)}">
        <div class="device-top"><span class="dot ${x.online ? "on" : ""}"></span><b class="mono">${esc(x.device)}</b>
          ${m.updated ? `<span class="pill">${esc(SOURCE[m.source] || "")} · ${esc(fmt(m.updated))}</span>` : '<span class="pill">还没有记忆</span>'}
          <button class="btn sm" data-history style="margin-left:auto">最近对话 ›</button></div>
        <p class="muted small" style="margin:8px 0 0">存着的记录：${models}</p>
        <label class="f" style="margin-top:14px">记忆全文<span class="hint">要点式，每条一行；自动总结时会在这份基础上合并新的内容（约 ${st.summary_chars} 字以内）</span>
          <textarea class="in" rows="8" data-edit maxlength="5000" placeholder="（空）">${esc(value)}</textarea></label>
        <div class="actions"><span class="result muted small">${value.length} 字</span>
          <button class="btn" data-clear ${m.summary || value ? "" : "disabled"}>清空</button>
          <button class="btn primary" data-save>保存</button></div></div>`;
    }).join("");
    list.querySelectorAll("[data-device]").forEach((card) => {
      const dev = card.dataset.device, x = d.devices.find((y) => y.device === dev);
      const ta = card.querySelector("[data-edit]");
      ta.oninput = () => { edits[dev] = ta.value; card.querySelector(".result").textContent = `${ta.value.length} 字`; };
      const save = (btn, text) => busy(btn, async () => {
        const res = await fetch("/admin/api/memory/save", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ device: dev, summary: text, version: x.memory.version }) });
        const r = await res.json().catch(() => ({}));
        if (res.status === 401) return toast(EXPIRED + "。请先复制改好的内容，再刷新页面重新登录", true);
        if (res.status === 409) { x.memory = r.memory; toast(r.error, true); draw(); return; }
        if (!res.ok || r.ok === false) return toast(r.error || "保存失败", true);
        x.memory = r.memory; delete edits[dev];
        toast(text ? "已保存，下一次提问就用新的记忆" : "记忆已清空"); draw();
      });
      card.querySelector("[data-history]").onclick = () => openDrawer(`最近对话 · ${dev}`, skeletonRows(5), async (body) => {
        try {
          const h = await api("memory/history?device=" + encodeURIComponent(dev));
          const ROLE = { user: "问", bot: "答" };
          body.innerHTML = Object.entries(h.models).map(([entry, msgs]) => `<div><b>${esc(entry)}</b>${msgs.slice().reverse().map((m) =>
            `<div style="border-top:1px solid var(--line);padding:8px 0;font-size:13px"><span class="pill ${m.role === "user" ? "" : "ok"}">${ROLE[m.role] || esc(m.role)}</span>
              <span class="muted small">${esc(fmt(m.time))}</span><div style="margin-top:4px;white-space:pre-wrap">${esc(m.text)}</div></div>`).join("")}</div>`).join("")
            || '<p class="muted">还没有对话。</p>';
        } catch (err) { body.innerHTML = `<div class="banner err">${esc(err.message)}</div>`; }
      });
      card.querySelector("[data-save]").onclick = (e) => save(e.currentTarget, ta.value);
      card.querySelector("[data-clear]").onclick = async (e) => { const btn = e.currentTarget; if (await ask(`清空 ${dev} 的记忆？`, { text: "聊天记录不受影响。", ok: "清空", danger: true })) save(btn, ""); };
    });
  };
  draw();
}

// [xiaozhi-hub] 费用：core/billing（data/usage.db）
