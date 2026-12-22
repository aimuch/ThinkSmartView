"use strict";
// ---------- 更新网关 ----------

const fmtTime = (v) => (v ? new Date(typeof v === "number" ? v * 1000 : v).toLocaleString() : "");
// 版本只显示时间和短提交号，不显示提交说明（用户定）
const commitLine = (c) => c && c.short ? `${esc(fmtTime(c.date))} <span class="muted small">（${esc(c.short)}）</span>` : '<span class="muted">未知</span>';
const UPDATE_NOTE = "更新期间网关会重启，一般 1～2 分钟，在线设备会断开一下再自动连上，正在进行的对话会中断。";

async function renderUpdate(root) {
  const d = await api("update");
  if (d.update.state === "running") return renderUpdating(root, d.update);
  const src = d.source || {};
  root.innerHTML = `
    <div class="page-head"><div><h1>更新网关</h1><p class="sub">和下面的「更新来源」比较，有新版本时由你决定什么时候更新，不会自动更新。</p></div>
      ${d.unsupported ? "" : '<button class="btn" id="up-check">检查更新</button>'}</div>
    ${d.unsupported ? `<div class="banner warn">${esc(d.unsupported)}</div>` : ""}
    <div class="card panel"><div class="kv two">
      <div class="k">当前版本</div><div>${commitLine(d.current)}</div>
      ${d.running && d.running.short ? `<div class="k">运行中</div><div>${commitLine(d.running)} <span class="pill warn">和当前版本不一样，重启服务后才换成当前版本</span></div>` : ""}
      ${d.branch ? `<div class="k">分支</div><div><code>${esc(d.branch)}</code></div>` : ""}
      ${src.url ? `<div class="k">更新来源</div><div><code>${esc(src.url)}</code> 的 <code>${esc(src.branch)}</code> 分支</div>` : ""}
    </div></div>
    <div id="up-last"></div>
    ${d.unsupported ? "" : '<div class="section-title">新版本</div><div class="card" id="up-box"></div>'}`;
  renderLastUpdate(d.update);
  if (d.unsupported) return;
  const check = () => busy($("up-check"), async () => {
    $("up-box").innerHTML = '<div class="panel muted">正在和更新来源比较…（网络不好时最多等 30 秒）</div>';
    try { drawCheck(root, (await api("update/check", {})).check); }
    catch (e) { $("up-box").innerHTML = `<div class="panel"><div class="banner err" style="margin:0">${esc(e.message)}</div></div>`; }
  });
  $("up-check").onclick = check;
  // 打开这一页时，十分钟内没检查过就自动查一次（只查不更新）
  if (d.check && Date.now() / 1000 - d.check.checked_at < 600) drawCheck(root, d.check);
  else check();
}

// ---------- 备份（设计画布第 87 块） ----------

const fmtSize = (n) => (n >= 1073741824 ? (n / 1073741824).toFixed(1) + " GB" : n >= 1048576 ? (n / 1048576).toFixed(1) + " MB"
  : Math.max(1, Math.round((n || 0) / 1024)) + " KB");
const bkWhen = (t) => { if (!t) return ""; const d = new Date(t * 1000); return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };
async function renderBackup(root) {
  const d = await api("backup");
  const s = d.settings;
  const form = { keep: s.keep, target: s.target };
  const last = d.last;
  const lastLine = !last ? "还没备份过" : last.ok
    ? `上次 ${bkWhen(last.at)} · ${last.reason === "恢复" ? "恢复了一次" : "成功"}${last.size ? " · " + fmtSize(last.size) : ""}${last.where ? " · 放在" + esc(last.where) : ""}`
    : `上次 ${bkWhen(last.at)} · <span style="color:var(--err)">没成功：${esc(last.error || "")}</span>`;
  const failed = (d.history || []).filter((e) => !e.ok && e.name && !d.backups.some((b) => b.name === e.name));
  const keepSeg = [3, 7, 14, 30].map((n) => `<button data-keep="${n}" class="${s.keep === n ? "on" : ""}">${n} 份</button>`).join("");
  root.innerHTML = `
    <div class="page-head"><div><h1>备份</h1><p class="sub">网关的设置和记录：各家的 Key、聊天记忆、家人声音、设备设置、孩子的进度、相册。每天自己备份一份，也可以现在下载；恢复前会先备份一份现在的。</p></div>
      <div style="display:flex;gap:8px;flex:none"><a class="btn" href="/admin/api/backup/download">下载一份</a><button class="btn primary" id="bk-run">现在备份</button></div></div>
    <div class="card panel">
      <div class="st-h" style="margin-bottom:12px"><label class="switch" style="margin:0"><input type="checkbox" id="bk-on" ${s.enabled ? "checked" : ""}><b>定期备份</b></label>
        <span class="muted small">${lastLine}</span></div>
      <div class="bk-rows">
        <div class="bk-row"><span class="k">每天</span><input class="in mono" id="bk-time" value="${esc(s.time)}" style="width:90px">
          <span class="k">留最近</span><div class="seg" id="bk-keep" style="margin:0">${keepSeg}</div></div>
        <div class="bk-row"><span class="k">放在</span><div class="seg" id="bk-target" style="margin:0">
          <button data-t="local" class="${s.target === "local" ? "on" : ""}">网关本机</button><button data-t="webdav" class="${s.target === "webdav" ? "on" : ""}">NAS（WebDAV）</button></div></div>
        <div class="bk-row" data-for="local"><span class="k">文件夹</span><input class="in mono" id="bk-dir" value="${esc(s.local_dir)}" style="flex:1;min-width:220px"></div>
        <div class="bk-row" data-for="webdav"><input class="in mono" id="bk-url" placeholder="http://NAS的地址:5005/backup/xiaozhi" value="${esc(s.webdav_url)}" style="flex:2;min-width:240px">
          <input class="in" id="bk-user" placeholder="用户名" value="${esc(s.webdav_user)}" style="flex:1;min-width:110px" autocomplete="off">
          <input class="in" id="bk-pw" type="password" placeholder="${s.webdav_password_set ? "已保存，留空不改" : "密码"}" style="flex:1;min-width:110px" autocomplete="new-password"></div>
      </div>
      <p class="muted small" data-for="webdav" style="margin:10px 0 0">飞牛、群晖、威联通都能开 WebDAV（共享文件夹 › WebDAV）。传不上去时先放在网关本机，状态页「要处理」里会说。</p>
      <p class="muted small" data-for="local" style="margin:10px 0 0">放在网关本机：网关的盘坏了会一起没，只适合临时用；能放 NAS 就放 NAS。</p>
      <p class="muted small" style="margin:6px 0 0">备份里有各家的 Key 和后台密码的哈希：放在只有自己能看的文件夹。</p>
      <div class="actions"><span class="result" id="bk-result"></span><button class="btn" id="bk-test">测试</button><button class="btn primary" id="bk-save">保存设置</button></div>
    </div>
    <div class="card panel">
      <div class="st-h" style="margin-bottom:8px"><b>已有的备份</b><span class="muted small">${s.target === "webdav" ? "NAS 和网关本机上的都列出来" : "在 " + esc(s.local_dir)}</span></div>
      ${d.list_error ? `<div class="banner warn" style="margin:0 0 10px">${esc(d.list_error)}</div>` : ""}
      ${d.backups.length || failed.length ? `<table class="u-table bk-table"><tr><th>时间</th><th class="n">大小</th><th>在哪</th><th></th></tr>
        ${d.backups.map((b) => `<tr><td>${bkWhen(b.at)}</td><td class="n">${fmtSize(b.size)}</td><td><span class="muted small">${b.where === "webdav" ? "NAS" : "网关本机"} · </span><code class="small">${esc(b.name)}</code></td>
          <td class="bk-acts"><a class="btn sm" href="/admin/api/backup/download?name=${encodeURIComponent(b.name)}">下载</a><button class="btn sm" data-restore="${esc(b.name)}" data-at="${b.at}">恢复</button></td></tr>`).join("")}
        ${failed.slice(0, 3).map((e) => `<tr><td>${bkWhen(e.at)}</td><td class="n">—</td><td><span class="pill err">失败</span> <span class="muted small">${esc(e.error || "")}</span></td><td></td></tr>`).join("")}
      </table>` : '<p class="muted small" style="margin:0">还没有备份。点右上角「现在备份」做第一份。</p>'}
      <div class="bk-row" style="margin-top:12px"><label class="btn sm" style="cursor:pointer" id="bk-file-btn">从文件恢复…<input type="file" id="bk-file" accept=".gz,.tgz,application/gzip" hidden></label>
        <span class="muted small">选一个 .tar.gz（别的网关备份的也行）</span></div>
    </div>
    <div class="card panel">
      <div class="st-h" style="margin-bottom:8px"><b>备份里有什么</b><span class="muted small">现在 ${d.included.files} 个文件，${fmtSize(d.included.size)}（压缩前）</span></div>
      <div class="bk-inc"><span>设置和各家的 Key</span><span>聊天记录和记忆</span><span>家人声音</span><span>设备各自的设置、清单</span>
        <span>孩子和学习、媒体分区</span><span>家庭相册</span><span>费用记录</span><span>口令、称呼、智能体</span></div>
      <p class="muted small" style="margin:10px 0 0">不备份：模型（能重新下载）、设备截图、临时文件、改配置前自动留的 .bak。</p>
    </div>`;
  const show = () => root.querySelectorAll("[data-for]").forEach((el) => (el.hidden = el.dataset.for !== form.target));
  show();
  const values = () => ({ enabled: $("bk-on").checked, time: $("bk-time").value.trim(), keep: form.keep, target: form.target,
    local_dir: $("bk-dir").value.trim(), webdav_url: $("bk-url").value.trim(), webdav_user: $("bk-user").value.trim(), webdav_password: $("bk-pw").value });
  const dirty = snapshot(values);
  page.dirty = dirty;
  const result = (html) => ($("bk-result").innerHTML = html);
  $("bk-keep").onclick = (e) => { const b = e.target.closest("[data-keep]"); if (!b) return; form.keep = +b.dataset.keep;
    $("bk-keep").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); };
  $("bk-target").onclick = (e) => { const b = e.target.closest("[data-t]"); if (!b) return; form.target = b.dataset.t;
    $("bk-target").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); show(); };
  $("bk-test").onclick = (e) => busy(e.target, async () => {
    result('<span class="muted">正在试…</span>');
    try { result(`<span style="color:var(--ok)">✓ ${esc((await api("backup/test", values())).message)}</span>`); }
    catch (err) { result(`<span style="color:var(--err)">${esc(err.message)}</span>`); }
  });
  $("bk-save").onclick = (e) => busy(e.target, async () => {
    try { await api("backup/settings", values()); page.dirty = null; toast("已保存"); openPage("backup", true); }
    catch (err) { result(`<span style="color:var(--err)">${esc(err.message)}</span>`); }
  });
  // 设备自己的设置（来自 fubin0478/thinksmart-view 的「完整迁移备份」）：设备每天交一份；能下载，能恢复到任一台（换机）
  const devBox = document.createElement("div");
  devBox.className = "card panel";
  devBox.style.marginTop = "16px";
  root.appendChild(devBox);
  const drawDev = async () => {
    let dv;
    try { dv = await api("device-backups"); } catch (err) { devBox.innerHTML = `<p class="muted">${esc(err.message)}</p>`; return; }
    const devs = dv.devices || [], names = dv.names || {};
    const targets = [...new Set([...Object.keys(names), ...devs.map((x) => x.device)])];
    const label = (id) => names[id] || id;
    devBox.innerHTML = `<div class="st-h" style="margin-bottom:4px"><b>设备自己的设置</b><span class="muted small">每台每天交一份，留 7 份</span></div>
      <p class="muted small" style="margin:0 0 10px">设置、闹钟、本机照片、生词本、课程表、吃药提醒、倒数日、米家登录。换了新设备或重刷以后，选一份「恢复到」那台，它十分钟内取走，重启后就是原来的样子。</p>
      ${devs.length ? devs.map((x) => `<div class="bk-dev" style="display:flex;flex-wrap:wrap;align-items:center;gap:10px;padding:10px 0;border-top:1px solid var(--line)">
        <b style="min-width:120px">${esc(label(x.device))}</b>
        <span class="muted small">${x.backups.length ? `最新 ${bkWhen(x.backups[0].at)} · ${fmtSize(x.backups[0].size)} · 共 ${x.backups.length} 份` : "还没有"}</span>
        ${x.pending ? `<span class="chip">等它来取：${esc(label(x.pending.source))} ${esc(x.pending.name.slice(0, 8))}</span><button class="btn sm" data-dbcancel="${esc(x.device)}">取消</button>` : ""}
        <span style="flex:1"></span>
        ${x.backups.length ? `<select class="in" data-dbpick="${esc(x.device)}">${x.backups.map((b) => `<option value="${esc(b.name)}">${bkWhen(b.at)} · ${fmtSize(b.size)}</option>`).join("")}</select>
          <a class="btn sm" data-dbdl="${esc(x.device)}" href="#">下载</a>
          <select class="in" data-dbto="${esc(x.device)}">${targets.map((t) => `<option value="${esc(t)}" ${t === x.device ? "selected" : ""}>恢复到 ${esc(label(t))}</option>`).join("")}</select>
          <button class="btn sm" data-dbrestore="${esc(x.device)}">恢复</button>` : ""}
      </div>`).join("") : `<p class="muted small">还没有设备交过备份（客户端 0.1.727 以上每天交一次）</p>`}`;
    const pick = (dev) => devBox.querySelector(`[data-dbpick="${CSS.escape(dev)}"]`).value;
    devBox.querySelectorAll("[data-dbdl]").forEach((a) => (a.onclick = (e) => {
      e.preventDefault();
      location.href = `/admin/api/device-backups/download?device=${encodeURIComponent(a.dataset.dbdl)}&name=${encodeURIComponent(pick(a.dataset.dbdl))}`;
    }));
    devBox.querySelectorAll("[data-dbrestore]").forEach((b) => (b.onclick = () => busy(b, async () => {
      const src = b.dataset.dbrestore, to = devBox.querySelector(`[data-dbto="${CSS.escape(src)}"]`).value;
      if (!(await ask(`把「${label(src)}」${pick(src).slice(0, 8)} 的设置恢复到「${label(to)}」？`, { text: "那台设备现在的设置会换成备份里的，十分钟内它会取走并重启客户端。", ok: "恢复", danger: true }))) return;
      try { await api("device-backups/restore", { target: to, source: src, name: pick(src) }); toast("记下了，等那台设备来取"); drawDev(); }
      catch (err) { toast(err.message, true); }
    })));
    devBox.querySelectorAll("[data-dbcancel]").forEach((b) => (b.onclick = () => busy(b, async () => {
      try { await api("device-backups/restore", { target: b.dataset.dbcancel, cancel: true }); drawDev(); } catch (err) { toast(err.message, true); }
    })));
  };
  drawDev();
  $("bk-run").onclick = (e) => busy(e.target, async () => {
    if (dirty()) { toast("先保存上面的设置", true); return; }
    try { const r = await api("backup/run", {}); toast(`备份好了：${fmtSize(r.entry.size)}，放在${r.entry.where}`); }
    catch (err) { toast(err.message, true); }
    page.dirty = null;
    openPage("backup", true);
  });
  const restore = async (btn, what, send) => {
    if (!(await ask(`恢复到${what}？`, { text: "现在的设置、聊天记录、家人声音等会换成那时候的。换之前先自动备份一份现在的，在列表里能找回来。\n网关会重启，1～2 分钟，设备会断开一下再连上。", ok: "恢复并重启", danger: true }))) return;
    await busy(btn, async () => {
      try {
        const r = await send();
        toast(`恢复好了（${r.files} 个文件），网关正在重启…`, false, 20000);
        page.dirty = null;
        setTimeout(() => location.reload(), 15000);
      } catch (err) { toast(err.message, true); }
    });
  };
  root.querySelectorAll("[data-restore]").forEach((b) => (b.onclick = () =>
    restore(b, ` ${bkWhen(+b.dataset.at)} 的备份`, () => api("backup/restore?name=" + encodeURIComponent(b.dataset.restore), {}))));
  $("bk-file").onchange = (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    restore($("bk-file-btn"), `文件「${f.name}」里的备份`, async () => {
      const res = await fetch("/admin/api/backup/restore", { method: "POST", headers: { "Content-Type": "application/gzip" }, body: f });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) throw new Error(data.error || "请求失败：" + res.status);
      return data;
    });
  };
}

function renderLastUpdate(u) {
  const box = $("up-last");
  if (!box || !u || u.state === "idle" || u.state === "running") return;
  const when = fmtTime(u.finished || u.started);
  let html = "";
  if (u.state === "done") {
    html = u.changed
      ? `<div class="banner info">${esc(when)} 更新成功${u.to.short ? `：${esc(u.from.short || "")} → ${esc(u.to.short)}` : u.from.short ? `（从 ${esc(u.from.short)} 更新）` : ""}。</div>`
      : `<div class="banner info">${esc(when)} 检查过，已经是最新版本，没有改动。</div>`;
    if (u.restart_needed) html += '<div class="banner warn">代码已更新，但服务是手动启动的，没有自动重启：请在运行网关的终端按 Ctrl+C 停止，再运行 scripts/start.sh。</div>';
  } else {
    html = `<div class="banner ${u.state === "failed" ? "err" : "warn"}">${esc(when)} 更新没有完成：${esc(u.error || "")}${u.changed ? "" : "。网关仍是原来的版本"}</div>`;
  }
  // 没成功时展开输出：原因（如"按上面的提示处理"）就在里面
  if (u.log && u.log.length) html += `<details class="adv" style="margin:0 0 14px;padding:0;border:0" ${u.state === "done" ? "" : "open"}><summary>更新输出</summary><pre class="update-log">${esc(u.log.join("\n"))}</pre></details>`;
  box.style.marginTop = "14px";
  box.innerHTML = html;
}

function drawCheck(root, c) {
  const box = $("up-box");
  if (!box) return;
  const when = c.checked_at ? `<span class="muted small">检查于 ${esc(fmtTime(c.checked_at))}</span>` : "";
  if (c.state === "latest") {
    box.innerHTML = `<div class="card-head"><h2><span class="pill ok">已经是最新版本</span></h2>${when}</div><div class="panel muted">远端最新：${commitLine(c.latest)}</div>`;
  } else if (c.state === "available" || c.state === "dirty") {
    box.innerHTML = `<div class="card-head"><h2>有新版本</h2>${when}</div><div class="panel">最新版本：${commitLine(c.latest)}</div>
      <div class="panel" style="border-top:1px solid var(--line)">
        ${c.state === "dirty" ? `<div class="banner warn">${esc(c.message)}<br><code>${esc((c.files || []).join("  "))}</code></div>`
          : `<p class="muted small" style="margin:0 0 4px">${UPDATE_NOTE}依赖有变化时会自动补装；补装失败或新版本起不来时自动退回现在的版本。</p>`}
        <div class="actions" style="margin-top:10px"><button class="btn primary" id="up-start" ${c.state === "dirty" ? "disabled" : ""}>立即更新</button></div></div>`;
    if (c.state === "available") $("up-start").onclick = async (e) => {
      const btn = e.currentTarget;
      if (!(await ask("现在更新网关？", { text: UPDATE_NOTE, ok: "更新" }))) return;
      busy(btn, async () => {
        try { renderUpdating(root, (await api("update/start", {})).update); }
        catch (err) { toast(err.message, true); }
      });
    };
  } else {
    const cls = c.state === "error" ? "err" : "warn";
    box.innerHTML = `<div class="panel"><div class="banner ${cls}" style="margin:0">${esc(c.message)}</div>${when ? `<p style="margin:8px 0 0">${when}</p>` : ""}</div>`;
  }
}

// 更新中：每 2 秒查一次进度。网关重启期间连不上是正常的，等它回来；结束后成功就刷新整页（页面本身也可能更新了）
function renderUpdating(root, u) {
  root.innerHTML = `
    <div class="page-head"><div><h1>更新网关</h1><p class="sub">正在更新，请不要关闭网关或断电。</p></div></div>
    <div class="card panel">
      <div class="banner info">正在更新，网关会重启，一般 1～2 分钟。在线设备会断开一下再自动连上，这个页面会自动恢复。</div>
      <p style="margin:0">当前步骤：<b id="up-step">准备中</b> <span class="muted small" id="up-elapsed"></span></p>
      <details class="adv"><summary>更新输出</summary><pre class="update-log" id="up-log"></pre></details>
    </div>`;
  const started = (u.started || Date.now() / 1000) * 1000;
  let down = false;
  const show = (st) => {
    $("up-step").textContent = down ? "网关正在重启，等它回来…" : (st && st.step) || "准备中";
    const sec = Math.round((Date.now() - started) / 1000);
    $("up-elapsed").textContent = `已用 ${sec} 秒` + (sec > 150 ? "。新版本启动得比较慢，5 分钟内起不来会自动退回原来的版本" : "");
    if (st && st.log) $("up-log").textContent = st.log.join("\n");
  };
  show(u);
  clearInterval(page.timer);
  page.timer = setInterval(async () => {
    if (!$("up-step")) return;
    let d;
    try { d = await api("update", undefined, true); down = false; }
    catch (e) { if (isOffline(e)) { down = true; show(null); } return; }
    if (d.update.state === "running") return show(d.update);
    clearInterval(page.timer); page.timer = null;
    if (d.update.state === "done" && d.update.changed && !d.update.restart_needed) {
      toast(`已更新到 ${d.update.to.short}，页面马上刷新`);
      setTimeout(() => location.reload(), 1500);
    } else {
      await openPage("update", true);
    }
  }, 2000);
}
