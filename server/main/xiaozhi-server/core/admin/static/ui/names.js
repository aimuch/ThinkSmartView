"use strict";
async function renderCallNames(root) {
  const d = await api("call-names");
  let models = d.models.map((m) => ({ ...m, aliases: [...m.aliases] }));
  let learning = d.learning, devices = d.devices;
  const labelOf = (entry) => (d.targets.find((t) => t.entry === entry) || models.find((m) => m.entry === entry) || { label: entry }).label;
  setOnline(devices);
  root.innerHTML = `
    <div class="page-head"><div><h1>称呼</h1><p class="sub">设备醒了以后，句子开头说“嗨 + 称呼”，就换成对应的模型或智能体回答；之后直接说话也交给它，直到叫别的称呼。每个模型只记得跟自己的对话。
      只说称呼时只切换、回一声“${esc(d.reply)}”，不启动模型；说出第一句话时才启动。完整经过见<a href="#how">工作原理</a>。</p></div>
      <span class="pill ${d.enabled ? "ok" : ""}">${d.enabled ? "已开启" : "已关闭"}</span></div>
    <div class="card panel cn-say">
      <div class="seg ww"><span class="tag">唤醒词 · 在设备上改</span><b>小麦小麦</b><small>叫醒设备、开始听；设备本地识别。在设备屏幕「设置 → 唤醒词」改，每台设备各自的</small></div>
      <i aria-hidden="true">→</i>
      <div class="seg cn"><span class="tag">称呼 · 在这页改</span><b>嗨 ${esc((d.models.find((m) => m.ready && m.aliases.length) || { aliases: ["DSH"] }).aliases[0])}，</b><small>点名谁来回答，可以不说；网关识别后去掉。所有设备共用这张称呼表</small></div>
      <i aria-hidden="true">→</i>
      <div class="seg rest"><span class="tag">要说的话</span><b>帮我看看明天要不要带伞</b><small>交给叫到的模型回答</small></div>
    </div>
    <div class="card panel">
      <label class="switch" style="margin-top:0"><input type="checkbox" id="cn-enabled" ${d.enabled ? "checked" : ""}><span>开启称呼</span>
        <small>关闭后，“嗨 + 称呼”会当作普通的话交给当前模型</small></label>
      <label class="f" style="margin-top:16px">只说称呼时的回复<span class="hint">只说“嗨 + 称呼”时，服务端切换模型后直接回这句，不启动模型。越短越快，中间的标点会去掉、一次播完</span>
        <input class="in" id="cn-reply" value="${esc(d.reply)}" maxlength="40"></label>
      <p class="muted small" style="margin:12px 0 0">语音识别常把称呼听成别的写法（比如 Claude 会听成 cloud），每种写法都要列出来。开头的“${esc(d.prefixes.join(" / "))}”不用写。设备第一次连上时用后台默认的模型（${esc(labelOf(d.default) || d.default || "未设置")}），之后记住每台设备上次叫的模型。</p>
    </div>
    <div id="cn-models"></div>
    <div class="card panel" id="cn-add-box" style="margin-top:16px"></div>
    <div class="actions"><span class="result muted">保存后马上生效，不用重启服务。</span><button class="btn primary ai" id="cn-save">保存</button></div>`;

  const allAliases = () => models.flatMap((m) => m.aliases);
  // 没装的本机 CLI：称呼可以挪给默认模型（默认模型配好了才行）
  const moveTo = (m) => { const t = d.targets.find((x) => x.entry === d.default); return t && t.entry !== m.entry ? t : null; };
  const findModel = (entry) => models.find((m) => m.entry === entry);
  const addAlias = (m, a) => {
    a = String(a || "").trim().toLowerCase();
    if (!a) return;
    const owner = models.find((x) => x.aliases.includes(a));
    if (owner && owner !== m) { toast(`“${a}”已经是 ${owner.label} 的称呼`, true); return; }
    if (!m.aliases.includes(a)) m.aliases.push(a);
  };

  const learnHtml = (m) => {
    const mine = learning.target === m.entry;
    const samples = mine ? learning.samples || [] : [];
    const say = esc(m.aliases[0] || m.label);
    let html = "";
    if (mine && learning.active) {
      html = `<div class="banner info" style="margin:12px 0">正在录入：先唤醒设备，再说“嗨 ${say}”，每说一遍等设备回答“收到”再说下一遍。
        已录 ${samples.length}/${learning.count} 遍，还剩 ${learning.seconds_left} 秒。</div>
        <button class="btn sm" data-stop>停止录入</button>`;
    } else if (learning.active) {
      html = '<p class="muted small" style="margin:12px 0 0">正在给别的模型录入，录完再来。</p>';
    } else if (!devices.length) {
      html = '<p class="muted small" style="margin:12px 0 0">用设备录入：没有设备在线。先唤醒设备，再刷新本页。</p>';
    } else {
      html = `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px">
          ${devices.length > 1 ? `<select class="in" data-device style="max-width:280px">${devices.map((x) => `<option value="${esc(x.session_id)}">${esc(x.device_id || x.session_id)}（${esc(x.ip || "")}）</option>`).join("")}</select>` : ""}
          <button class="btn sm" data-learn>用设备录入</button>
          <span class="muted small">对着设备说 3 遍“嗨 + 称呼”，按你的发音记下语音识别听到的写法；录入期间的话不会交给模型</span></div>`;
    }
    if (samples.length) {
      html += `<div class="section-title" style="margin-top:16px">录到的结果</div>
        ${samples.map((x, i) => {
          const ok = x.alias && x.alias.length >= 2;
          const dup = allAliases().includes(x.alias);
          return `<label class="switch" style="margin-top:6px"><input type="checkbox" data-sample="${i}" ${ok && !dup ? "checked" : ""} ${ok ? "" : "disabled"}>
            <span>第 ${i + 1} 遍：识别为“${esc(x.text)}”→ 称呼 <b>${esc(x.alias || "（没听出称呼）")}</b></span>${dup ? "<small>已在列表里</small>" : ""}</label>`;
        }).join("")}
        <div class="actions" style="justify-content:flex-start"><button class="btn sm" data-take>把勾选的加入称呼</button></div>`;
    }
    return html;
  };

  const draw = () => {
    $("cn-models").innerHTML = models.map((m, mi) => `
      <div class="card" data-model="${mi}" style="margin-top:16px">
        <div class="card-head"><h2 class="with-logo">${logoTile(m.logo, m.label, "md")}${esc(m.label)}</h2><span>
          ${m.entry === d.default ? '<span class="pill ai">默认模型</span>' : ""}
          ${m.missing ? `<span class="pill err">网关上没装 ${esc(m.missing)}</span>` : m.ready ? "" : '<span class="pill err">还没配置好</span>'}</span></div>
        <div class="panel" style="padding-top:12px">
          <div class="chips">${m.aliases.length ? m.aliases.map((a, i) => `<span class="chip on">${esc(a)}
            <button class="chip-x" data-del="${i}" title="删除" aria-label="删除 ${esc(a)}">×</button></span>`).join("")
            : '<span class="muted small">还没有称呼</span>'}</div>
          <div style="display:flex;gap:8px;margin-top:12px;max-width:440px">
            <input class="in" data-new placeholder="手动添加一种写法"><button class="btn sm" data-add>添加</button></div>
          ${m.missing ? `<div class="banner err" style="margin:12px 0 0">网关上找不到 ${esc(m.missing)} 的命令：说“嗨 ${esc(m.aliases[0] || "")}”时设备会回“网关上没装 ${esc(m.missing)}”，不切换。${moveTo(m) ? `想用 ${esc(moveTo(m).label)} 回答，把称呼挪过去；` : ""}想用 ${esc(m.missing)}，先在网关上装好。</div>` : ""}
          <div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap">
            ${m.missing && moveTo(m) && m.aliases.length ? `<button class="btn sm" data-move>挪给 ${esc(moveTo(m).label)}</button>` : ""}
            <button class="btn sm" data-remove>不再呼叫这个模型</button></div>
          <div data-learnbox>${learnHtml(m)}</div>
        </div>
      </div>`).join("") || '<div class="card panel" style="margin-top:16px"><p class="muted" style="margin:0">还没有给任何模型配称呼。</p></div>';

    $("cn-models").querySelectorAll("[data-model]").forEach((card) => {
      const m = models[+card.dataset.model];
      const q = (sel) => card.querySelector(sel);
      card.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => { m.aliases.splice(+b.dataset.del, 1); draw(); }));
      q("[data-add]").onclick = () => { addAlias(m, q("[data-new]").value); draw(); };
      q("[data-new]").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); q("[data-add]").click(); } };
      q("[data-remove]").onclick = () => { models = models.filter((x) => x !== m); draw(); };
      if (q("[data-move]")) q("[data-move]").onclick = () => {
        const t = moveTo(m);
        let target = findModel(t.entry);
        if (!target) { target = { entry: t.entry, label: t.label, aliases: [], ready: true, missing: "" }; models.push(target); }
        target.aliases.push(...m.aliases.filter((a) => !target.aliases.includes(a)));
        models = models.filter((x) => x !== m); draw(); toast(`已挪给 ${t.label}，记得点保存`);
      };
      if (q("[data-learn]")) q("[data-learn]").onclick = (e) => busy(e.target, async () => {
        try {
          learning = (await api("call-names/learn", { session_id: q("[data-device]") ? q("[data-device]").value : "", target: m.entry })).learning;
          draw(); poll();
        } catch (err) { toast(err.message, true); }
      });
      if (q("[data-stop]")) q("[data-stop]").onclick = async () => { learning = (await api("call-names/learn/stop", {})).learning; draw(); };
      if (q("[data-take]")) q("[data-take]").onclick = () => {
        card.querySelectorAll("[data-sample]:checked").forEach((c) => addAlias(m, learning.samples[+c.dataset.sample].alias));
        draw(); toast("已加入列表，记得点保存");
      };
    });

    const left = d.targets.filter((t) => !findModel(t.entry));
    $("cn-add-box").innerHTML = left.length
      ? `<div class="section-title" style="margin-top:0">再呼叫一个模型</div>
         <div style="display:flex;gap:8px;max-width:440px"><select class="in" id="cn-pick">${left.map((t) => `<option value="${esc(t.entry)}">${esc(t.label)}</option>`).join("")}</select>
         <button class="btn sm" id="cn-add-model">添加</button></div>
         <p class="muted small" style="margin:8px 0 0">只能选已经配置好的模型。要加别的厂商，先到“大模型”页填好接口地址、模型和 API Key。</p>`
      : `<p class="muted small" style="margin:0">已配置好的模型都加上了。要加别的厂商，先到“大模型”页填好接口地址、模型和 API Key。</p>`;
    if ($("cn-add-model")) $("cn-add-model").onclick = () => {
      const t = d.targets.find((x) => x.entry === $("cn-pick").value);
      const m = { entry: t.entry, label: t.label, aliases: [], ready: true };
      models.push(m);
      t.defaults.filter((a) => !allAliases().includes(a)).forEach((a) => addAlias(m, a));  // 已被别的模型占用的跳过
      draw();
    };
  };
  const poll = () => {
    clearInterval(page.timer);
    page.timer = setInterval(async () => {
      try { const r = await api("call-names", undefined, true); learning = r.learning; devices = r.devices; setOnline(devices); } catch (e) { onDevicesError(e); return; }
      draw();
      if (!learning.active) { clearInterval(page.timer); page.timer = null; }
    }, 1500);
  };

  draw();
  if (learning.active) poll();
  const values = () => ({ enabled: $("cn-enabled").checked, reply: $("cn-reply").value.trim(),
    models: models.map((m) => ({ entry: m.entry, aliases: m.aliases })) });
  page.dirty = snapshot(values);
  $("cn-save").onclick = (e) => busy(e.target, async () => {
    try { const r = await api("call-names", values()); toast(r.note); page.dirty = null; await openPage("calls", true); }
    catch (err) { toast(err.message, true); }
  });
}
