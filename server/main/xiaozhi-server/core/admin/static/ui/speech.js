"use strict";
// ---------- 语音识别 ----------

let asrView = null;  // 正在查看的识别方式：local / doubao
async function renderASR(root) {
  const d = await api("asr");
  const b = d.doubao, lm = d.local.model;
  const prov = Object.fromEntries((d.providers || []).map((x) => [x.id, x]));
  if (!asrView || !(asrView === "local" || asrView === "doubao" || prov[asrView])) asrView = d.choice === "other" ? "local" : d.choice;
  const tag = (using, ok) => using ? '<span class="pill ok">使用中</span>' : ok ? '<span class="pill">已配置</span>' : '<span class="pill">未配置</span>';
  const provChoice = (x) => `<button class="choice ${asrView === x.id ? "on" : ""}" data-asr="${esc(x.id)}">
        <div class="mark" style="background:${x.group === "local" ? "var(--accent-soft);color:var(--accent)" : "#f1f5f9;color:#334155"}">${esc(x.mark)}</div>
        <div><b>${esc(x.label)}</b> ${tag(d.choice === x.id, x.configured)}<small>${esc(x.desc)}</small></div></button>`;
  const mb = (n) => (n / 1048576).toFixed(0);
  const dlLine = (dl) => !dl || dl.state === "idle" ? "" : dl.state === "running"
    ? `<div class="dl"><div class="dl-bar"><i style="width:${dl.total ? (dl.done / dl.total * 100).toFixed(1) : 0}%"></i></div><span class="muted small">正在下载 ${mb(dl.done)} / ${mb(dl.total)} MB ${esc(dl.file || "")}</span></div>`
    : dl.state === "failed" ? `<div class="banner err" style="margin:8px 0 0">下载失败：${esc(dl.error || "")}，可以再试一次（已下载的文件会跳过）</div>`
    : '<div class="muted small" style="margin-top:8px;color:var(--ok)">下载完成</div>';
  const downloading = (d.providers || []).some((x) => x.download && x.download.state === "running")
    || (d.local.variants || []).some((v) => v.download.state === "running");
  if (downloading) page.timer = setInterval(() => { if (!(page.dirty && page.dirty())) openPage("asr", true); }, 2500);
  root.innerHTML = `
    <div class="page-head"><div><h1>语音识别</h1><p class="sub">把设备说的话转成文字。一次只用一种：本地模型在这台电脑上识别、不联网；云端服务要开通、按用量付费。</p></div>
      <span class="pill ok">当前：${esc(d.selected_label || d.selected)}</span></div>
    ${d.choice === "other" ? `<div class="banner warn">当前使用的 ${esc(d.selected)} 不在后台管理范围内（可能是手动改了配置文件）。在下面选择一种并使用即可切换。</div>` : ""}
    ${d.running && d.running !== d.selected ? `<div class="banner warn">配置里选的是 ${esc(d.selected)}，但服务仍在使用 ${esc(d.running)}，重启服务后生效。</div>` : ""}
    <div data-tab="engine"><h3 class="asr-group" style="margin-top:0">本地模型</h3>
    <div class="choices">
      <button class="choice ${asrView === "local" ? "on" : ""}" data-asr="local">
        <div class="mark" style="background:var(--accent-soft);color:var(--accent)">X</div>
        <div><b>X-ASR 中英混合</b> ${tag(d.choice === "local", d.local.exists && lm && lm.ok)}
          <small>默认模型，快；中英夹杂也能认</small></div></button>
      ${(d.providers || []).filter((x) => x.group === "local").map(provChoice).join("")}
    </div>
    <h3 class="asr-group">云端服务</h3>
    <div class="choices">
      <button class="choice ${asrView === "doubao" ? "on" : ""}" data-asr="doubao">
        <div class="mark" style="background:#e0f2fe;color:#0369a1">豆</div>
        <div><b>豆包流式语音识别</b> ${tag(d.choice === "doubao", b.configured)}
          <small>火山引擎，边说边识别</small></div></button>
      ${(d.providers || []).filter((x) => x.group === "cloud").map(provChoice).join("")}
    </div>
    ${(d.providers || []).some((x) => x.group === "lan") ? `<h3 class="asr-group">局域网服务 <span class="muted small" style="font-weight:400">家里另一台电脑上的识别服务（OpenAI 兼容）</span></h3>
    <div class="choices">${(d.providers || []).filter((x) => x.group === "lan").map(provChoice).join("")}</div>` : ""}
    <div class="card panel" id="asr-form"></div></div>
    <div data-tab="words">${vadCard(d.vad)}${hotwordsCard(d.hotwords)}</div>
    <div data-tab="fix"><div class="card" id="cor-card"></div></div>
    <div data-tab="recent">${recentCard(d.recent)}</div>
    `;
  let formDirty = () => false;
  const use = (btn, choice, before) => busy(btn, async () => {
    try {
      if (before) await before();
      const r = await api("asr/use", { choice });
      toast(r.note, r.failed); page.dirty = null; await openPage("asr", true);
    } catch (err) { toast(err.message, true); }
  });
  const wireDownloads = (box) => box.querySelectorAll("[data-dl]").forEach((btn) => (btn.onclick = () => busy(btn, async () => {
    try { await api("asr/download", { id: btn.dataset.dl }); toast("开始下载，可以离开这个页面"); await openPage("asr", true); }
    catch (err) { toast(err.message, true); }
  })));
  const renderProvider = (box, x) => {
    const using = d.choice === x.id;
    box.innerHTML = `
      ${x.conflict ? `<div class="banner err">配置里已有一个叫 ${esc(x.entry)} 的条目，但类型不对，请在配置文件里改名或删掉它。</div>` : ""}
      ${x.missing.length ? `<div class="banner warn">还缺 Python 包：${x.missing.map(esc).join("、")}。在服务器上运行 <code>bash scripts/update.sh</code>（或部署新版网关）会自动补装。</div>` : ""}
      <p style="margin:0 0 14px">${esc(x.desc)}${x.link ? `，在<a href="${esc(x.link)}" target="_blank" rel="noopener">控制台</a>开通后把密钥填在这里` : ""}。</p>
      ${x.model ? `<div class="kv" style="grid-template-columns:max-content minmax(0,1fr)"><div class="k">模型文件</div>
        <div style="color:${x.model.ok ? "var(--ok)" : "var(--err)"}">${esc(x.model.detail)}</div></div>
        ${x.model.ok ? "" : `<div style="margin-top:8px"><button class="btn" data-dl="${esc(x.id)}" ${x.download && x.download.state === "running" ? "disabled" : ""}>下载模型（${esc(x.download_size)}）</button>${dlLine(x.download)}</div>`}` : ""}
      ${x.fields.length ? `<div class="grid2" style="margin-top:6px">${x.fields.map((f) => `<label class="f">${esc(f.label)}
        <input class="in mono" data-k="${esc(f.key)}" ${f.secret ? 'type="password" autocomplete="off"' : ""}
          ${f.secret ? `placeholder="${f.optional ? (f.hint && f.hint !== "未设置" ? `已设置 ${esc(f.hint)}` : "不用就留空") : f.set ? `已设置 ${esc(f.hint)}，输入新值可替换` : "未设置，粘贴后保存"}"` : `value="${esc(f.value)}"`}></label>`).join("")}</div>
        <p class="muted small" style="margin:8px 0 0">密钥只保存在这台电脑的配置文件里，页面上只显示首尾 4 位。</p>` : ""}
      <div class="actions"><span class="result muted">切换后新连接马上生效，在线设备重新连接后生效。</span>
        ${x.fields.length ? `<button class="btn ${using ? "primary" : ""}" id="pv-save">保存</button>` : ""}
        ${using ? "" : `<button class="btn primary" id="pv-use">${x.fields.length ? "保存并使用" : "使用"}</button>`}</div>`;
    const values = () => Object.fromEntries([...box.querySelectorAll("[data-k]")].map((i) => [i.dataset.k, i.value.trim()]));
    const initial = JSON.stringify(values());
    formDirty = () => JSON.stringify(values()) !== initial;
    page.dirty = () => formDirty();
    const save = async () => api("asr/provider", { id: x.id, values: values() });
    if ($("pv-save")) $("pv-save").onclick = (e) => busy(e.target, async () => {
      try { const r = await save(); toast(r.note || "已保存", r.failed); page.dirty = null; await openPage("asr", true); }
      catch (err) { toast(err.message, true); }
    });
    if ($("pv-use")) $("pv-use").onclick = (e) => use(e.target, x.id, x.fields.length ? save : null);
    wireDownloads(box);
  };
  const renderForm = () => {
    const box = $("asr-form");
    if (asrView === "local") {
      const using = d.choice === "local";
      box.innerHTML = !d.local.exists ? '<div class="muted">配置文件里没有 SherpaXASR 条目，请重新运行安装脚本生成配置。</div>' : `
        <p style="margin:0 0 14px">${esc(d.local.label)}</p>
        <div class="kv" style="grid-template-columns:max-content minmax(0,1fr)">
          ${using ? d.info.map((i) => `<div class="k">${esc(i.label)}</div><code>${esc(i.value)}</code>`).join("") : ""}
          ${lm ? `<div class="k">模型文件</div><div style="color:${lm.ok ? "var(--ok)" : "var(--err)"}">${esc(lm.detail)}</div>` : ""}
        </div>
        <div class="cli-row" style="margin-top:10px"><div class="cli-k">模型文件</div><div>
          <div class="seg" id="xasr-var">${(d.local.variants || []).map((v) => `<button type="button" data-v="${esc(v.value)}" class="${v.current ? "on" : ""}">${esc(v.label)}<small>${esc(v.hint)}${v.ready ? "" : "，未下载"}</small></button>`).join("")}</div>
          ${(d.local.variants || []).map((v) => v.ready ? "" : `<div style="margin-top:6px"><button class="btn" data-dl="xasr:${esc(v.value)}" ${v.download.state === "running" ? "disabled" : ""}>下载${esc(v.label)}</button>${dlLine(v.download)}</div>`).join("")}
          <div class="small muted" style="margin-top:6px">两种是同一个模型：精度版远场略好，每句多约 0.03 秒。</div></div></div>
        ${using ? "" : `<div class="actions"><span class="result muted">切换后新连接马上生效，在线设备重新连接后生效。</span>
          <button class="btn primary" id="local-use" ${lm && lm.ok ? "" : "disabled"}>使用本地 X-ASR</button></div>`}`;
      formDirty = () => false;
      if ($("local-use")) $("local-use").onclick = (e) => use(e.target, "local");
      box.querySelectorAll("#xasr-var button").forEach((btn) => (btn.onclick = () => busy(btn, async () => {
        if (btn.classList.contains("on")) return;
        try { const r = await api("asr/xasr", { variant: btn.dataset.v }); toast(r.note || "已切换"); await openPage("asr", true); }
        catch (err) { toast(err.message, true); }
      })));
      wireDownloads(box);
      return;
    }
    if (prov[asrView]) { renderProvider(box, prov[asrView]); return; }
    const using = d.choice === "doubao";
    box.innerHTML = `
      ${b.conflict ? `<div class="banner err">配置里已有一个叫 ${esc(b.entry)} 的条目，但不是豆包流式识别，请在配置文件里改名或删掉它。</div>` : ""}
      <p style="margin:0 0 14px">在<a href="https://console.volcengine.com/speech/service/10038" target="_blank" rel="noopener">火山引擎控制台</a>开通“豆包流式语音识别模型 2.0”后，把密钥填在这里。
        新版控制台只有一个 API Key；旧版控制台是 APP ID 加 Access Token。</p>
      <div class="cli-row"><div class="cli-k">控制台版本</div><div>
        <div class="seg" id="db-auth"><button type="button" data-v="key" class="${b.auth === "key" ? "on" : ""}">新版 · API Key</button>
          <button type="button" data-v="app" class="${b.auth === "app" ? "on" : ""}">旧版 · APP ID + Access Token</button></div></div></div>
      <div class="grid2" style="margin-top:6px">
        <label class="f full" data-auth="key">API Key
          <input class="in mono" id="db-key" type="password" autocomplete="off"
            placeholder="${b.key_set ? `已设置 ${esc(b.key_hint)}，输入新值可替换` : "未设置，粘贴后保存"}"></label>
        <label class="f" data-auth="app">APP ID<input class="in mono" id="db-appid" value="${esc(b.appid)}" placeholder="一串数字"></label>
        <label class="f" data-auth="app">Access Token
          <input class="in mono" id="db-token" type="password" autocomplete="off"
            placeholder="${b.token_set ? `已设置 ${esc(b.token_hint)}，输入新值可替换` : "未设置，粘贴后保存"}"></label>
      </div>
      <div class="cli-row" style="margin-top:6px"><div class="cli-k">计费方式</div><div>
        <div class="seg" id="db-res">${b.resources.map((r) => `<button type="button" data-v="${esc(r.value)}" class="${r.value === b.resource_id ? "on" : ""}">${esc(r.label)}<small>${esc(r.hint)}</small></button>`).join("")}</div>
        <div class="small muted" style="margin-top:6px">要和控制台里开通的一致，不一致会提示鉴权失败。</div></div></div>
      <p class="muted small" style="margin:8px 0 0">密钥只保存在这台电脑的配置文件里，页面上只显示首尾 4 位。下面的热词会直接带给豆包；识别后纠错照常生效。</p>
      <div class="actions"><span class="result" id="db-result"></span>
        <button class="btn" id="db-test">测试连接</button>
        <button class="btn ${using ? "primary" : ""}" id="db-save">保存</button>
        ${using ? "" : '<button class="btn primary" id="db-use">保存并使用</button>'}</div>`;
    const seg = (id) => ($(id).querySelector(".on") || {}).dataset?.v || "";
    const syncAuth = () => box.querySelectorAll("[data-auth]").forEach((el) => el.classList.toggle("hidden", el.dataset.auth !== seg("db-auth")));
    box.querySelectorAll(".seg button").forEach((x) => (x.onclick = () => {
      x.parentElement.querySelectorAll("button").forEach((y) => y.classList.toggle("on", y === x));
      syncAuth();
    }));
    syncAuth();
    const values = () => ({ auth: seg("db-auth"), api_key: $("db-key").value.trim(), appid: $("db-appid").value.trim(),
      access_token: $("db-token").value.trim(), resource_id: seg("db-res") });
    formDirty = snapshot(values);
    const result = (html) => ($("db-result").innerHTML = html);
    const bad = (msg) => result(`<span style="color:var(--err)">${esc(msg)}</span>`);
    $("db-test").onclick = (e) => busy(e.target, async () => {
      result('<span class="muted">正在连接豆包识别服务…</span>');
      try {
        const r = await api("asr/doubao/test", values());
        result(`<span style="color:var(--ok)">✓ 连接正常，${r.seconds < 1 ? "不到 1 秒" : r.seconds + " 秒"}收到回应</span>`);
      } catch (err) { bad(err.message); }
    });
    $("db-save").onclick = (e) => busy(e.target, async () => {
      try { const r = await api("asr/doubao", values()); toast(r.changed.length ? r.note : "没有修改", r.failed); page.dirty = null; await openPage("asr", true); }
      catch (err) { bad(err.message); }
    });
    if ($("db-use")) $("db-use").onclick = (e) => use(e.target, "doubao", () => api("asr/doubao", values()));
  };
  root.querySelectorAll("[data-asr]").forEach((x) => (x.onclick = async () => {
    if (x.dataset.asr === asrView) return;
    if (formDirty() && !(await ask("换一个识别引擎？", { text: "这里的修改还没保存，切换后会丢掉。", ok: "不保存，切换", danger: true }))) return;
    asrView = x.dataset.asr;
    root.querySelectorAll("[data-asr]").forEach((y) => y.classList.toggle("on", y === x));
    renderForm();
  }));
  renderForm();
  asrChecks = [() => formDirty(), bindVad(d.vad), bindHotwords(d.hotwords), bindCorrections(d.corrections)];
  page.dirty = () => asrChecks.some((f) => f && f());
  bindRecent(root);
  tabify(root, [{ id: "engine", label: "识别引擎", short: "引擎", icon: "mic" }, { id: "words", label: "断句和热词", short: "断句", icon: "cut" }, { id: "fix", label: "纠错", icon: "fix" },
    { id: "recent", label: "最近识别", short: "最近", icon: "history", count: (d.recent || []).length || "" }]);
}

// 各卡片分别保存；保存后重新打开本页，显示服务端整理后的结果。own 是这张卡片的“有没有修改”检查
let asrChecks = [];
const saveAndReload = async (target, path, body, own) => {
  if (asrChecks.some((f) => f && f !== own && f())
      && !(await ask("只保存这一张卡片？", { text: "其他卡片还有没保存的修改，保存这里后页面会刷新，那些修改会丢掉。", ok: "只保存这张", danger: true }))) return;
  return busy(target, async () => {
    try { const r = await api(path, body); toast(r.note, r.failed); page.dirty = null; await openPage("asr", true); }
    catch (err) { toast(err.message, true); }
  });
};

function bindVad(v) {
  if (!v.supported) return null;
  const input = $("vad-silence");
  const dirty = () => input.value.trim() !== String(v.silence_ms);
  $("vad-save").onclick = (e) => saveAndReload(e.target, "vad", { silence_ms: input.value.trim() }, dirty);
  return dirty;
}

// ---------- 热词 ----------

function hotwordsCard(h) {
  return `
    <div class="card" style="margin-top:16px">
      <div class="card-head"><h2>热词</h2><span class="pill">${h.words.length + h.auto.length} 个</span></div>
      <div class="panel ${h.supported ? "" : "disabled-area"}">
        <p style="margin:0">容易认错的专有名词，识别时优先考虑，比如 GitHub、StackChan。只能把发音接近的词救回来；发音完全一样的（Claude 总被听成 cloud），用下面的“识别后纠错”。
          写原本的大小写，一个词一项，不要太多（几十个以内），太多反而容易误认。</p>
        <div class="chips" id="hw-chips"></div>
        ${h.auto.length ? `<p class="muted small" style="margin:10px 0 0">虚线的来自<a href="#calls">称呼</a>里的模型名字，自动带上，在称呼页修改。</p>` : ""}
        ${h.dropped.length ? `<div class="banner warn" style="margin:10px 0 0">豆包一次最多带约 100 个 token 的热词，超出了，这 ${h.dropped.length} 个不会带上：${esc(h.dropped.join("、"))}。称呼页里的模型名字会优先带上。</div>` : ""}
        <div style="display:flex;gap:8px;margin-top:12px;max-width:440px">
          <input class="in" id="hw-new" placeholder="添加热词，回车确认" ${h.supported ? "" : "disabled"}><button class="btn sm" id="hw-add" ${h.supported ? "" : "disabled"}>添加</button></div>
        <div class="actions"><span class="result muted">${h.supported ? "保存后重新加载语音识别：新连接马上生效，在线设备重新连接后生效。" : "当前语音识别不支持热词，支持的有本地 X-ASR、豆包。"}</span>
          <button class="btn primary" id="hw-save" ${h.supported ? "" : "disabled"}>保存热词</button></div>
      </div>
    </div>`;
}

function bindHotwords(h) {
  if (!h.supported) return null;
  const words = [...h.words];
  const draw = () => {
    $("hw-chips").innerHTML = words.map((w, i) => `<span class="chip on">${esc(w)}
        <button class="chip-x" data-del="${i}" title="删除" aria-label="删除 ${esc(w)}">×</button></span>`).join("")
      + h.auto.map((w) => `<span class="chip risky" title="来自称呼页">${esc(w)}</span>`).join("")
      || '<span class="muted small">还没有热词</span>';
    $("hw-chips").querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => { words.splice(+b.dataset.del, 1); draw(); }));
  };
  const add = () => {
    const input = $("hw-new"), w = input.value.replace(/\s+/g, " ").trim();
    if (!w) return;
    if (/[,，]/.test(w)) { toast("一个词一项，不要用逗号", true); return; }
    if (![...words, ...h.auto].some((x) => x.toLowerCase() === w.toLowerCase())) words.push(w);
    input.value = ""; draw();
  };
  $("hw-add").onclick = add;
  $("hw-new").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } };
  const dirty = () => JSON.stringify(words) !== JSON.stringify(h.words) || !!$("hw-new").value.trim();
  $("hw-save").onclick = (e) => saveAndReload(e.target, "asr/hotwords", { words }, dirty);
  draw();
  return dirty;
}

// ---------- 识别后纠错 ----------

function bindCorrections(list) {
  const items = list.map((x) => ({ target: x.target, aliases: [...x.aliases] }));
  const original = JSON.stringify(items);
  const card = $("cor-card");
  const draw = () => {
    card.innerHTML = `
      <div class="card-head"><h2>识别后纠错</h2><span class="pill">${items.length} 条</span></div>
      <div class="panel">
        <p style="margin:0">识别出文字后，把认错的写法换成正确的，再交给大模型和设备显示。不区分大小写，中英文之间有没有空格都算；英文按整词替换，“cloud code” 不会改到 “cloud coder” 里。
          认错的写法至少 2 个字，太短容易误改普通的话。</p>
        ${items.map((it, i) => `
          <div class="cor-row" data-row="${i}" style="border-top:1px solid var(--line);margin-top:14px;padding-top:12px">
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
              <span class="muted small">改成</span><input class="in" data-target value="${esc(it.target)}" style="max-width:220px">
              <button class="btn sm" data-del-row title="删除这一条">删除</button></div>
            <div class="chips">${it.aliases.map((a, j) => `<span class="chip on">${esc(a)}
              <button class="chip-x" data-del="${j}" title="删除" aria-label="删除 ${esc(a)}">×</button></span>`).join("")}</div>
            <div style="display:flex;gap:8px;margin-top:10px;max-width:440px">
              <input class="in" data-new placeholder="再加一种认错的写法"><button class="btn sm" data-add>添加</button></div>
          </div>`).join("")}
        <div style="border-top:1px solid var(--line);margin-top:14px;padding-top:12px">
          <div class="section-title" style="margin-top:0">新增一条</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
            <input class="in" id="cor-alias" placeholder="认错的写法，如 cloud code" style="max-width:240px">
            <span class="muted small">改成</span>
            <input class="in" id="cor-target" placeholder="正确写法，如 Claude Code" style="max-width:240px">
            <button class="btn sm" id="cor-add">添加</button></div>
        </div>
        <div class="actions"><span class="result muted">保存后马上生效，在线设备不用重新连接。</span>
          <button class="btn primary" id="cor-save">保存纠错表</button></div>
      </div>`;
    card.querySelectorAll("[data-row]").forEach((row) => {
      const it = items[+row.dataset.row];
      row.querySelector("[data-target]").oninput = (e) => { it.target = e.target.value; };
      row.querySelector("[data-del-row]").onclick = () => { items.splice(+row.dataset.row, 1); draw(); };
      row.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => { it.aliases.splice(+b.dataset.del, 1); draw(); }));
      const input = row.querySelector("[data-new]");
      const add = () => { const a = input.value.trim(); if (a && !it.aliases.some((x) => x.toLowerCase() === a.toLowerCase())) it.aliases.push(a); draw(); };
      row.querySelector("[data-add]").onclick = add;
      input.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } };
    });
    $("cor-add").onclick = () => {
      const alias = $("cor-alias").value.trim(), target = $("cor-target").value.trim();
      if (!alias || !target) { toast("认错的写法和正确写法都要填", true); return; }
      const same = items.find((x) => x.target.toLowerCase() === target.toLowerCase());
      if (same) { if (!same.aliases.some((x) => x.toLowerCase() === alias.toLowerCase())) same.aliases.push(alias); }
      else items.push({ target, aliases: [alias] });
      draw();
    };
    $("cor-save").onclick = (e) => saveAndReload(e.target, "asr/corrections", { items }, dirty);
  };
  const dirty = () => JSON.stringify(items) !== original || !!($("cor-alias").value.trim() || $("cor-target").value.trim());
  draw();
  return dirty;
}

// ---------- 最近识别 ----------

function recentCard(list) {
  const time = (t) => new Date(t * 1000).toLocaleTimeString("zh-CN", { hour12: false });
  return `
    <div class="card" style="margin-top:16px">
      <div class="card-head"><h2>最近识别</h2><span><span class="pill">${list.length} 句</span>
        <button class="btn sm" id="recent-refresh" style="margin-left:6px">刷新</button></span></div>
      <div class="panel">
        <p class="muted small" style="margin:0">最近 30 句识别结果，只保存在内存里，重启服务后清空。看到认错的词，先用鼠标选中那几个字，再点“加热词”或“加纠错”；不选就带上整句（加纠错时带纠错前的原文），再自己删改。</p>
        ${list.length ? list.map((x, i) => `
          <div data-recent="${i}" data-raw="${esc(x.raw)}" style="display:flex;gap:10px;align-items:flex-start;border-top:1px solid var(--line);margin-top:10px;padding-top:10px">
            <span class="muted small" style="flex:none;width:64px">${esc(time(x.time))}</span>
            <div style="flex:1;min-width:0"><div data-text>${esc(x.text)}</div>
              ${x.raw !== x.text ? `<div class="muted small">纠错前：${esc(x.raw)}</div>` : ""}</div>
            <span style="flex:none;display:flex;gap:6px"><button class="btn sm" data-to="hw">加热词</button><button class="btn sm" data-to="cor">加纠错</button></span>
          </div>`).join("") : '<p class="muted small" style="margin:12px 0 0">还没有识别记录。跟设备说几句话后刷新本页。</p>'}
      </div>
    </div>`;
}

function bindRecent(root) {
  $("recent-refresh").onclick = async () => { if (await confirmDiscard("刷新这一页？", "这里的修改还没保存，刷新后会丢掉。", "不保存，刷新")) openPage("asr", true); };
  root.querySelectorAll("[data-recent]").forEach((row) => {
    row.querySelectorAll("[data-to]").forEach((b) => {
      // 先记下选中的文字：点按钮时浏览器会清掉选区
      b.onmousedown = () => {
        const sel = window.getSelection();
        b.dataset.picked = sel && row.contains(sel.anchorNode) ? sel.toString().trim() : "";
      };
      b.onclick = () => {
        const whole = b.dataset.to === "cor" ? row.dataset.raw : row.querySelector("[data-text]").textContent.trim();
        const text = b.dataset.picked || whole;
        const input = $(b.dataset.to === "hw" ? "hw-new" : "cor-alias");
        if (!input || input.disabled) { toast("当前语音识别不支持热词", true); return; }
        input.value = text;
        input.scrollIntoView({ behavior: "smooth", block: "center" });
        input.focus();
        toast(b.dataset.to === "hw" ? "改成要加的词，再点“添加”" : "改成认错的那部分，填上正确写法，再点“添加”");
      };
    });
  });
}

function vadCard(v) {
  const [low, high] = v.range;
  return `
    <div class="card" style="margin-top:16px">
      <div class="card-head"><h2>说完停顿多久算一句</h2><span class="pill ok">${esc(v.selected)} · ${v.silence_ms}ms</span></div>
      ${v.asr_stream ? `<div class="banner warn">当前是流式识别，由识别服务自己断句，这里的设置不起作用。</div>` : ""}
      ${v.asr_doubao ? `<div class="banner info">豆包由识别服务断句，也按这个时长判断一句话说完。</div>` : ""}
      <div class="panel ${v.supported ? "" : "disabled-area"}">
        <p style="margin:0 0 14px">说话中间停顿超过这个时长，就当这句话说完了，发给大模型。经常话没说完就被打断，就调大一些；调大后每句话说完要多等这么久才回复。</p>
        <label class="f">停顿时长（毫秒）<span class="hint">${low}～${high}，一般 800～1200 比较合适</span>
          <input class="in" id="vad-silence" value="${esc(v.silence_ms)}" inputmode="numeric" ${v.supported ? "" : "disabled"}></label>
        <div class="actions"><span class="result muted">${v.supported ? "保存后马上生效，在线设备不用重新连接。本地识别和豆包都按这个时长判断。" : "后台只支持设置 SileroVAD 的停顿时长。"}</span>
          <button class="btn primary" id="vad-save" ${v.supported ? "" : "disabled"}>保存</button></div>
      </div>
    </div>`;
}

// ---------- 语音合成 ----------

let audio = null;
let ttsView = null;
async function renderTTS(root) {
  const d = await api("tts");
  const engines = Object.fromEntries((d.engines || []).map((e) => [e.id, e]));
  if (!ttsView || !engines[ttsView]) ttsView = engines[d.engine] ? d.engine : "edge";
  const e = engines[ttsView];
  const isQwen = e.id === "qwen3", isLan = !!e.custom;
  let chosen = e.voice || (e.voices[0] && e.voices[0].value);
  const groups = [];
  e.voices.forEach((v) => { let g = groups.find((x) => x.name === v.group); if (!g) groups.push(g = { name: v.group, items: [] }); g.items.push(v); });
  const curEngine = engines[d.engine];
  const cur = d.voices.find((v) => v.value === d.voice);
  const tag = (x) => x.using ? '<span class="pill ok">使用中</span>' : x.configured ? '<span class="pill">已配置</span>' : '<span class="pill">未配置</span>';
  root.innerHTML = `
    <div class="page-head"><div><h1>语音合成</h1><p class="sub">把回复转成语音。一次只用一种，选好引擎和音色后保存即可切换。</p></div>
      <span class="pill ok">当前：${esc(curEngine ? curEngine.label : d.selected)}${cur ? ` · ${esc(cur.name)}` : ""}</span></div>
    ${d.engine === "other" ? `<div class="banner warn">当前使用的 ${esc(d.selected)} 不在后台管理范围内（可能是手动改了配置文件）。在下面选一种并保存即可切换。</div>` : ""}
    <div class="choices" data-tab="voice">${(d.engines || []).map((x) => `
      <button class="choice ${ttsView === x.id ? "on" : ""}" data-engine="${esc(x.id)}">
        <div class="mark" style="background:${x.id === "edge" ? "var(--accent-soft);color:var(--accent)" : "#fff7ed;color:#c2410c"}">${x.id === "edge" ? "E" : x.custom ? "LAN" : "千"}</div>
        <div><b>${esc(x.label)}</b> ${tag(x)}<small>${esc(x.mark)} · ${esc(x.desc)}</small></div></button>`).join("")}</div>
    <div class="card panel" data-tab="voice">
      ${e.conflict ? `<div class="banner err">配置里已有一个叫 ${esc(e.entry)} 的条目，但类型不对，请在配置文件里改名或删掉它。</div>` : ""}
      ${isQwen ? `<div class="grid2"><label class="f">百炼 API Key
          <input class="in mono" id="tts-key" type="password" autocomplete="off"
            placeholder="${e.key_set ? `已设置 ${esc(e.key_hint)}，输入新值可替换` : "未设置，粘贴后保存"}"></label></div>
        <p class="muted small" style="margin:8px 0 14px">在<a href="${esc(e.link)}" target="_blank" rel="noopener">百炼控制台</a>创建 API Key（sk- 开头）。Key 只保存在这台电脑的配置文件里，页面上只显示首尾 4 位。保存 Key 之后才能试听。</p>` : ""}
      ${isLan ? `<div class="grid2">
          <label class="f full">接口地址<span class="hint">OpenAI 兼容的 /v1/audio/speech</span><input class="in mono" id="lan-url" value="${esc(e.fields.api_url)}"></label>
          <label class="f">模型<input class="in mono" id="lan-model" value="${esc(e.fields.model)}"></label>
          <label class="f">音色<span class="hint">例如 Kokoro 的 zf_xiaobei、zm_yunxi</span><input class="in mono" id="lan-voice" value="${esc(e.fields.voice)}"></label>
          <label class="f">格式<input class="in mono" id="lan-format" value="${esc(e.fields.format)}" list="lan-formats"><datalist id="lan-formats"><option value="wav"><option value="mp3"></datalist></label>
          <label class="f">API Key<span class="hint">不用就留空</span><input class="in mono" id="tts-key" type="password" autocomplete="off" placeholder="${e.key_set ? `已设置 ${esc(e.key_hint)}` : "留空"}"></label></div>
        <p class="muted small" style="margin:8px 0 0">例如 <a href="${esc(e.link)}" target="_blank" rel="noopener">Kokoro-FastAPI</a>（默认 8880 端口）、Speaches。保存之后点「试听」用保存的设置合成一句。</p>` : ""}
      ${groups.map((g) => `<div class="voice-group"><h3>${esc(g.name)}</h3><div class="voices">${g.items.map((v) => `
        <div class="voice ${v.value === chosen ? "on" : ""}" data-voice="${esc(v.value)}" role="button" tabindex="0">
          <div class="meta"><b>${esc(v.name)}</b> <span class="muted small">${esc(v.gender)}</span><small>${esc(v.style)}</small></div>
          <button class="play" data-play="${esc(v.value)}" title="试听">▶</button></div>`).join("")}</div></div>`).join("")}
      <div class="actions"><span class="result muted">保存后，设备重新连接时生效。</span>
        ${isLan && e.exists ? '<button class="btn" id="lan-play">试听</button>' : ""}
        <button class="btn primary" id="tts-save">${e.using ? (isLan ? "保存" : "保存音色") : "保存并使用"}</button></div>
    </div>`;
  const keyValue = () => (isQwen || isLan ? $("tts-key").value.trim() : "");
  if ($("lan-play")) $("lan-play").onclick = () => {
    if (audio) { audio.pause(); audio = null; }
    const a = audio = new Audio("/admin/api/tts/preview?engine=lan&t=" + Date.now());
    a.onerror = async () => { let msg = "试听失败"; try { const r = await fetch(a.src); if (!r.ok) msg = (await r.json()).error || msg; } catch (_) {} toast(msg, true); };
    a.play().catch(() => {});
  };
  page.dirty = () => chosen !== (e.voice || chosen) || !!keyValue();
  root.querySelectorAll("[data-engine]").forEach((b) => (b.onclick = async () => {
    if (b.dataset.engine === ttsView) return;
    if (!(await confirmDiscard("换一种语音合成？", "这里的修改还没保存，切换后会丢掉。", "不保存，切换"))) return;
    ttsView = b.dataset.engine; page.dirty = null; await openPage("tts", true);
  }));
  const pick = (el) => { chosen = el.dataset.voice; root.querySelectorAll(".voice").forEach((x) => x.classList.toggle("on", x === el)); };
  root.querySelectorAll(".voice").forEach((el) => {
    el.onclick = (ev) => { if (!ev.target.closest(".play")) pick(el); };
    el.onkeydown = (ev) => { if (ev.target === el && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); pick(el); } };
  });
  const resetPlay = () => root.querySelectorAll(".play").forEach((x) => { x.classList.remove("playing"); x.textContent = "▶"; });
  root.querySelectorAll(".play").forEach((b) => (b.onclick = async () => {
    const wasPlaying = b.classList.contains("playing");
    if (audio) { audio.pause(); audio = null; }
    resetPlay();
    if (wasPlaying) return;
    if (isQwen && !e.key_set) { toast("先填写百炼的 API Key 并保存，才能试听", true); return; }
    b.classList.add("playing"); b.textContent = "…";  // 第一次试听要先在线合成，约 1～2 秒
    const url = "/admin/api/tts/preview?voice=" + encodeURIComponent(b.dataset.play) + (isQwen ? "&engine=qwen3" : "");
    const a = audio = new Audio(url);
    a.onplaying = () => { if (audio === a) b.textContent = "■"; };
    a.onended = resetPlay;
    a.onerror = async () => {
      resetPlay();
      let msg = isQwen ? "试听失败，请检查百炼 API Key 和网络" : "试听失败，请检查电脑能否访问微软的语音服务";
      if (isQwen) { try { const r = await fetch(url); if (!r.ok) msg = (await r.json()).error || msg; } catch (_) {} }
      toast(msg, true);
    };
    a.play().catch(() => {});
  }));
  $("tts-save").onclick = (ev) => busy(ev.target, async () => {
    try {
      const body = { engine: e.id, voice: chosen };
      if (isQwen) body.api_key = keyValue();
      if (isLan) Object.assign(body, { api_key: keyValue(), api_url: $("lan-url").value.trim(), model: $("lan-model").value.trim(),
        voice: $("lan-voice").value.trim(), format: $("lan-format").value.trim() });
      const r = await api("tts", body);
      toast(r.changed && r.changed.length || !e.using ? r.note : "没有修改", r.failed);
      page.dirty = null; await openPage("tts", true);
    } catch (err) { toast(err.message, true); }
  });
  renderClones(root);
  tabify(root, [{ id: "voice", label: "声音", icon: "vol" }, { id: "clone", label: "声音复刻", short: "复刻", icon: "clone", ai: true }]);
}

// 声音复刻（设计画布第 50 块）：家里人的声音交给阿里云百炼复刻，设备在「回答的声音」里选；这里也能直接给设备用
const CLONE_STATUS = { OK: ["ok", "可以用了"], DEPLOYING: ["warn", "正在复刻…"], UNDEPLOYED: ["err", "没通过审核"] };
async function renderClones(root) {
  const card = document.createElement("div");
  card.className = "card panel clone-card";
  card.dataset.tab = "clone";
  root.appendChild(card);
  let d;
  try { d = await api("voice-clones"); } catch (err) { card.innerHTML = `<p class="muted">${esc(err.message)}</p>`; return; }
  const when = (t) => t ? new Date(t * 1000).toLocaleDateString("zh-CN", { month: "long", day: "numeric" }) : "";
  card.innerHTML = `
    <div class="clone-head"><h3>声音复刻</h3><span class="pill ai-soft">AI · 阿里云百炼 CosyVoice</span><span class="muted small">用「千问 TTS」那里填的百炼 API Key · 创建免费，合成按字数计费</span></div>
    ${d.ready ? "" : `<div class="banner warn">${esc(d.reason)}</div>`}
    ${(d.clones || []).map((c) => { const [k, t] = CLONE_STATUS[c.status] || ["warn", c.status]; return `
      <div class="clone-row" data-vid="${esc(c.voice_id)}"><span class="clone-av">${esc(c.name.slice(0, 1))}</span>
        <div><b>${esc(c.name)}</b> <span class="pill ${k}">${t}</span>
          <small class="muted">${esc([when(c.created), c.source && (c.source === "上传" ? "上传的录音" : `在${c.source}上录的`), c.seconds && c.seconds + " 秒",
            c.devices.length ? "在用：" + c.devices.join("、") : ""].filter(Boolean).join(" · "))}${c.status === "UNDEPLOYED" ? " · 录音太吵或太短，重新录一段 10–20 秒的" : ""}</small></div>
        <div class="clone-acts">${c.status === "OK" ? `<button class="btn" data-ctest="${esc(c.voice_id)}">▶ 试听</button>
          <select class="in clone-apply" data-capply="${esc(c.voice_id)}"><option value="">给设备用…</option>${(d.device_list || []).map((x) => `<option value="${esc(x.id)}">${esc(x.name || x.id)}</option>`).join("")}<option value="*">所有设备</option></select>` : ""}
          <button class="btn danger" data-cdel="${esc(c.voice_id)}">删除</button></div></div>`; }).join("") || '<p class="muted small">还没有复刻的声音。</p>'}
    <div class="clone-add"><span class="clone-mic">${svgIco("mic")}</span>
      <label class="f">名字<input class="in" id="clone-name" maxlength="12" placeholder="妈妈"></label>
      <label class="f">录音文件<span class="hint">10–20 秒，wav / mp3 / m4a，手机录音机录的就行；安静、只有一个人说话</span><input class="in" id="clone-file" type="file" accept="audio/*,.m4a,.wav,.mp3"></label>
      <button class="btn primary ai" id="clone-go" ${d.ready ? "" : "disabled"}>上传并复刻</button></div>
    <p class="muted small" style="margin:10px 0 0">也可以在设备上录：设备的设置 → 语音 → 回答的声音 →「＋ 复刻我的声音」。录音只发给百炼做复刻，网关不留；复刻出的声音在你的百炼账号里。</p>`;
  card.querySelector("#clone-go").onclick = (ev) => busy(ev.currentTarget, async () => {
    const f = card.querySelector("#clone-file").files[0], name = card.querySelector("#clone-name").value.trim();
    if (!name || !f) return toast("填名字、选一段录音", true);
    const form = new FormData(); form.append("name", name); form.append("audio", f, f.name);
    const res = await fetch("/admin/api/voice-clones", { method: "POST", body: form });
    const r = await res.json().catch(() => ({}));
    if (!res.ok || r.ok === false) return toast(r.error || "没复刻成", true);
    toast(`「${r.clone.name}」交给百炼了，一般 1 分钟内复刻好`); openPage("tts", true);
  });
  card.querySelectorAll("[data-cdel]").forEach((b) => (b.onclick = async () => {
    if (!(await ask("删掉这个声音？", { text: "用着它的设备会回到跟着网关的声音。", ok: "删掉", danger: true }))) return;
    busy(b, async () => {
      try { await api("voice-clones/delete", { voice_id: b.dataset.cdel }); openPage("tts", true); } catch (err) { toast(err.message, true); }
    });
  }));
  card.querySelectorAll("[data-ctest]").forEach((b) => (b.onclick = () => busy(b, async () => {
    const res = await fetch("/admin/api/voice-clones/test", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ voice_id: b.dataset.ctest }) });
    if (!res.ok) { const r = await res.json().catch(() => ({})); return toast(r.error || "试听失败", true); }
    const a = new Audio(URL.createObjectURL(await res.blob())); a.play();
  })));
  card.querySelectorAll("[data-capply]").forEach((s) => (s.onchange = async () => {
    if (!s.value) return;
    const devices = s.value === "*" ? (d.device_list || []).map((x) => x.id) : [s.value];
    try { await api("voice-clones/apply", { voice_id: s.dataset.capply, devices }); toast("设好了，设备下一次说话起换成这个声音"); openPage("tts", true); }
    catch (err) { toast(err.message, true); s.value = ""; }
  }));
  if ((d.clones || []).some((c) => c.status === "DEPLOYING")) setTimeout(() => { if (card.isConnected) { card.remove(); renderClones(root); } }, 10000);
}
