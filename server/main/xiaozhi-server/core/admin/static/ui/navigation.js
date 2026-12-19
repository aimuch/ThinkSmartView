"use strict";
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function toast(msg, isError, ms) {
  toast.count = (toast.count || 0) + 1;
  const t = $("toast");
  t.textContent = msg;
  t.className = "show" + (isError ? " err" : "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.className = isError ? "err" : ""), ms || (isError ? 6000 : 3000));
}

// quiet：后台定时查询用。登录过期时如果页面上有没保存的修改，不跳到登录页（会清掉这些修改），只抛出错误
async function api(path, body, quiet) {
  const opts = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let res;
  try { res = await fetch("/admin/api/" + path, opts); } catch (e) { throw new Error("连不上服务，请确认服务还在运行"); }
  let data = {};
  try { data = await res.json(); } catch (e) {}
  if (res.status === 401 && path !== "login") {
    if (quiet && page.dirty && page.dirty()) { const e = new Error(EXPIRED); e.expired = true; throw e; }
    page.dirty = null; await route(); throw new Error(EXPIRED + "，请重新登录");
  }
  if (!res.ok || data.ok === false) throw new Error(data.error || ("请求失败：" + res.status));
  return data;
}

// 按钮执行期间显示转圈并禁用，避免重复点击；保存超过半秒（写配置、重建模型要几秒）再提示一句
async function busy(btn, fn) {
  if (btn && !btn.matches("button") && btn.closest) btn = btn.closest("button") || btn;   // 点到按钮里的 <span>（AI 渐变字）时
  if (btn.disabled) return;
  btn.disabled = true; btn.classList.add("busy");
  const hint = btn.textContent.includes("保存") ? "正在保存，请稍等…" : "";
  const shown = toast.count;   // the hint never covers the result once it has been shown
  const timer = hint && setTimeout(() => toast.count === shown && toast(hint, false, 60000), 500);
  try { return await fn(); } finally {
    clearTimeout(timer);
    if (hint && $("toast").textContent === hint) $("toast").className = "";   // 结果没另行提示时收起
    btn.disabled = false; btn.classList.remove("busy");
  }
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (e) {  // 局域网 http 页面没有剪贴板权限，退回旧办法
    const ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); ta.remove();
  }
  toast("已复制");
}

// 记录表单初始值，用来判断"有没有改过"
function snapshot(fn) { const first = JSON.stringify(fn()); return () => JSON.stringify(fn()) !== first; }

// ---------- 登录与页面切换 ----------

// ---------- [xiaozhi-hub] 名称和图标（设计画布第 14 块 E、F） ----------
const WHEAT_LEAVES = [[9.6, 9.6, -30], [14.4, 9.6, 30], [9.5, 13.8, -32], [14.5, 13.8, 32], [9.4, 18, -34], [14.6, 18, 34]];
function wheatSvg() {
  return `<svg viewBox="0 0 24 24" fill="#fff" aria-hidden="true"><path d="M12 22.5V8.6" stroke="#fff" stroke-width="1.7" stroke-linecap="round" fill="none"/>`
    + `<path d="M12 1.4Q14.3 4.9 12 8.3Q9.7 4.9 12 1.4Z"/>`
    + WHEAT_LEAVES.map(([x, y, r]) => `<path transform="translate(${x} ${y}) rotate(${r})" d="M0 -3.4Q2.3 0 0 3.4Q-2.3 0 0 -3.4Z"/>`).join("") + "</svg>";
}
function logoHtml(icon) {
  if (icon && icon.kind === "emoji") return esc(icon.value);
  if (icon && icon.kind === "image") return `<img src="${esc(icon.value)}" alt="">`;
  return wheatSvg();
}
let brandInfo = { name: "小麦网关", icon: { kind: "wheat" }, repo_url: "", repo_label: "" };
function applyBrand(b) {
  if (b) brandInfo = b;
  document.querySelectorAll("[data-logo]").forEach((el) => { el.innerHTML = logoHtml(brandInfo.icon); el.classList.toggle("img", brandInfo.icon.kind === "image"); });
  document.querySelectorAll("[data-brand-name]").forEach((el) => (el.textContent = brandInfo.name));
  const title = PAGE_TITLES[page.name];
  document.title = brandInfo.name + (title ? " · " + title : " · 管理后台");
  const value = brandInfo.icon.value || "";
  $("favicon").href = "/admin/favicon?v=" + encodeURIComponent(brandInfo.icon.kind + value.length + value.slice(-12));
}
const PAGE_TITLES = { status: "状态", replay: "运行回看", how: "工作原理", llm: "大模型", calls: "称呼", grokbot: "Grok Bot", agents: "智能体", devices: "设备", memory: "记忆", cost: "费用",
  asr: "语音识别", tts: "语音合成", intent: "意图识别", update: "更新网关", kids: "孩子和学习", album: "家庭相册",
  commands: "口令", services: "外部服务", media: "媒体", backup: "备份" };

let authMode = "login";
async function route() {
  let st;
  try { st = await (await fetch("/admin/api/state")).json(); } catch (e) { return; }
  if (st.brand) applyBrand(st.brand);
  $("auth-foot").textContent = `${st.host || location.host} · ${st.online ? st.online + " 台设备在线" : "没有设备在线"}`;
  if (st.session_expires) $("acct-sub").textContent = st.session_expires - Date.now() / 1000 > 86400
    ? `保持到 ${new Date(st.session_expires * 1000).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" })}` : "关掉浏览器要重新登录";
  if (st.needs_setup || !st.logged_in) {
    if ($("page-search").open) $("page-search").close();
    authMode = st.needs_setup ? "setup" : "login";
    clearInterval(page.timer); page.name = ""; applyBrand();
    clearInterval(onlineTimer); onlineTimer = null;
    $("app").classList.add("hidden"); $("auth").classList.remove("hidden");
    $("auth-setup").classList.toggle("hidden", authMode !== "setup");
    $("auth-login").classList.toggle("hidden", authMode !== "login");
    $("auth-btn").textContent = authMode === "setup" ? "设置并进入" : "登录";
    $("auth-sub").textContent = authMode === "setup" ? "第一次使用，先设置一个后台密码" : "输入管理后台密码";
    $("auth-error").classList.add("hidden");
    $(authMode === "setup" ? "setup-pw" : "login-pw").focus();
    return;
  }
  $("auth").classList.add("hidden"); $("app").classList.remove("hidden");
  expiredWarned = false;
  watchOnline();
  await openPage(currentPage(), true);
}

$("auth-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const fail = (msg) => { $("auth-error").textContent = msg; $("auth-error").classList.remove("hidden"); };
  await busy($("auth-btn"), async () => {
    try {
      if (authMode === "setup") {
        if ($("setup-pw").value.length < 6) return fail("密码至少 6 位");
        if ($("setup-pw").value !== $("setup-pw2").value) return fail("两次输入的密码不一致");
        await api("setup", { password: $("setup-pw").value, remember: $("auth-remember").checked });
      } else {
        await api("login", { password: $("login-pw").value, remember: $("auth-remember").checked });
        $("login-pw").value = "";
      }
      await route();
    } catch (e) { fail(e.message); }
  });
});
document.querySelectorAll("[data-eye]").forEach((b) => (b.onclick = () => {
  const el = $(b.dataset.eye), show = el.type === "password";
  el.type = show ? "text" : "password"; b.textContent = show ? "隐藏" : "显示"; el.focus();
}));
$("setup-pw").addEventListener("input", () => {   // 粗略的强度：长度、字母数字混合、符号
  const v = $("setup-pw").value;
  const score = (v.length >= 6) + (v.length >= 10) + (/[a-z]/i.test(v) && /\d/.test(v)) + /[^a-z0-9]/i.test(v);
  $("pw-meter").querySelectorAll("i").forEach((i, n) => i.classList.toggle("on", n < score));
});

// 账号菜单（侧栏底部）：界面、名称和图标、修改密码、仓库链接、退出登录
function openAcctMenu() {
  closeAcctMenu();
  const r = $("acct-btn").getBoundingClientRect(), box = ($("acct-btn").closest(".sf-box") || $("acct-btn")).getBoundingClientRect();   // 和底部卡片左边对齐
  const m = document.createElement("div");
  m.className = "acct-menu"; m.id = "acct-menu"; m.setAttribute("role", "menu");
  m.innerHTML = `<div class="acct-head"><b>管理员</b><small>${esc($("acct-sub").textContent)}</small></div><hr>
    <button data-m="ui">界面<span>主题、布局、菜单</span></button>
    <button data-m="brand">名称和图标<span>${esc(brandInfo.name)}</span></button>
    <button data-m="pw">修改密码</button>
    ${brandInfo.repo_url ? `<a href="${esc(brandInfo.repo_url)}" target="_blank" rel="noopener">${esc(brandInfo.repo_label || "仓库")} ↗<span>仓库</span></a>` : ""}
    <hr><button data-m="out" class="out">退出登录</button>`;
  decorateConsole(m);
  document.body.appendChild(m);
  const top = Math.max(8, r.top - m.offsetHeight - 6);
  m.style.left = Math.max(8, Math.min(box.left, innerWidth - m.offsetWidth - 8)) + "px";
  m.style.top = (r.top > m.offsetHeight + 12 ? top : r.bottom + 6) + "px";
  m.querySelector('[data-m="ui"]').onclick = () => { closeAcctMenu(); $("ui-btn").click(); };
  m.querySelector('[data-m="brand"]').onclick = () => { closeAcctMenu(); openDrawer("名称和图标", "", renderBrandDrawer); };
  m.querySelector('[data-m="pw"]').onclick = () => { closeAcctMenu(); openDrawer("修改密码", "", renderPasswordDrawer); };
  m.querySelector('[data-m="out"]').onclick = () => { closeAcctMenu(); $("logout").click(); };
  $("acct-btn").setAttribute("aria-expanded", "true");
  setTimeout(() => document.addEventListener("click", closeAcctMenuOutside), 0);
}
function closeAcctMenu() { const m = $("acct-menu"); if (m) m.remove(); $("acct-btn").setAttribute("aria-expanded", "false"); document.removeEventListener("click", closeAcctMenuOutside); }
function closeAcctMenuOutside(e) { if (!e.target.closest("#acct-menu")) closeAcctMenu(); }
$("acct-btn").onclick = (e) => { e.stopPropagation(); $("acct-menu") ? closeAcctMenu() : openAcctMenu(); };
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeAcctMenu(); });

const BRAND_EMOJI = ["🏠", "🤖", "🌾", "🐱", "🐻", "⭐", "🎧", "🍀", "🦊", "☀️"];
function renderBrandDrawer(body) {
  let icon = { ...brandInfo.icon };
  const draw = () => {
    body.innerHTML = `
      <label class="f">名称<span class="hint">侧栏、登录页、浏览器标签</span><input class="in" id="br-name" maxlength="20" value="${esc(fields["br-name"] ?? brandInfo.name)}"></label>
      <div class="f" style="margin-top:16px"><b style="font-weight:500">图标</b>
        <div class="icon-pick"><button data-k="wheat" class="${icon.kind === "wheat" ? "on" : ""}" title="麦穗"><span class="logo">${wheatSvg()}</span></button>
          ${BRAND_EMOJI.map((e) => `<button data-k="emoji" data-v="${e}" class="${icon.kind === "emoji" && icon.value === e ? "on" : ""}">${e}</button>`).join("")}
          <button data-k="image" class="${icon.kind === "image" ? "on" : ""}" title="上传图片">${icon.kind === "image" ? `<span class="logo img"><img src="${esc(icon.value)}" alt=""></span>` : '<small style="font-size:11px">上传</small>'}</button></div>
        <input type="file" id="br-file" accept="image/*" class="hidden"></div>
      <label class="f" style="margin-top:16px">仓库链接<span class="hint">留空不显示</span><input class="in mono" id="br-url" placeholder="https://github.com/你的名字/仓库" value="${esc(fields["br-url"] ?? brandInfo.repo_url)}"></label>
      <label class="f" style="margin-top:12px">链接上显示的名字<span class="hint">留空用仓库名</span><input class="in" id="br-label" maxlength="40" value="${esc(fields["br-label"] ?? brandInfo.repo_label)}"></label>
      <div class="actions"><button class="btn" id="br-reset">恢复默认</button><button class="btn primary" id="br-save">保存</button></div>`;
    body.querySelectorAll(".icon-pick button").forEach((b) => (b.onclick = () => {
      if (b.dataset.k === "image") { $("br-file").click(); return; }
      icon = { kind: b.dataset.k, value: b.dataset.v || "" }; keep(); draw();
    }));
    $("br-file").onchange = () => {
      const f = $("br-file").files[0]; if (!f) return;
      const img = new Image();
      img.onload = () => {   // 网关没有图像库：在这里裁成正方形、缩到 128×128 的 PNG 再传
        const c = document.createElement("canvas"); c.width = c.height = 128;
        const side = Math.min(img.width, img.height);
        c.getContext("2d").drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, 128, 128);
        icon = { kind: "image", value: c.toDataURL("image/png") }; URL.revokeObjectURL(img.src); keep(); draw();
      };
      img.onerror = () => toast("这个文件打不开，换一张图片试试", true);
      img.src = URL.createObjectURL(f);
    };
    const save = (payload) => busy($("br-save"), async () => {
      try { applyBrand(await api("brand", payload)); toast("已保存"); closeDrawer(); } catch (err) { toast(err.message, true); }
    });
    $("br-save").onclick = () => save({ name: $("br-name").value, icon, repo_url: $("br-url").value, repo_label: $("br-label").value });
    $("br-reset").onclick = () => save({ name: "", icon: { kind: "wheat" }, repo_url: "", repo_label: "" });
  };
  const fields = {};
  const keep = () => ["br-name", "br-url", "br-label"].forEach((id) => { if ($(id)) fields[id] = $(id).value; });
  draw();
}
function renderPasswordDrawer(body) {
  body.innerHTML = `<label class="f">原密码<input class="in" id="pw-old" type="password" autocomplete="current-password"></label>
    <label class="f" style="margin-top:12px">新密码<span class="hint">至少 6 位</span><input class="in" id="pw-new" type="password" autocomplete="new-password"></label>
    <label class="f" style="margin-top:12px">再输入一次<input class="in" id="pw-new2" type="password" autocomplete="new-password"></label>
    <p class="muted small">改完后，其他浏览器上的登录都会失效，这里保持登录。</p>
    <div class="actions"><button class="btn primary" id="pw-save">修改</button></div>`;
  $("pw-save").onclick = (ev) => busy(ev.target, async () => {
    if ($("pw-new").value !== $("pw-new2").value) return toast("两次输入的新密码不一致", true);
    try { await api("password", { old: $("pw-old").value, new: $("pw-new").value }); toast("密码已修改"); closeDrawer(); }
    catch (err) { toast(err.message, true); }
  });
}

$("logout").onclick = async () => { if (!confirmLeave()) return; page.dirty = null; await api("logout", {}); await route(); };

const page = { name: "", dirty: null, timer: null };
function currentPage() { const p = location.hash.slice(1).split("/")[0]; return PAGES[p] ? p : "status"; }
function confirmLeave() { return !(page.dirty && page.dirty()) || confirm("当前页面有修改还没保存，确定离开吗？"); }

// ---- 二级菜单、可折叠的段（设计画布第 64、65 块） ----
// 页面里的段标 data-tab="id"（几个用空格隔开）；tabify 把页头以下的内容放进右边，左边一列是二级菜单：
// 第一项「显示全部」（all），点哪项只显示那一段。地址带上这一项（#services/radio），也记在这个浏览器里。
// 每项 { id, label, short（窄屏用）, icon（SUB_ICONS 的名字）, ai, badge（数字或字）, bad, kind: "def", count, def }；"hr" 是分隔线。
const SUB_ICONS = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  weather: '<path d="M12 2.5V4M5.3 5.3l1 1M2.5 11H4M18.7 5.3l-1 1"/><path d="M8.2 10.5a3.8 3.8 0 0 1 7.2-1.4"/><path d="M8 20h9a3.5 3.5 0 0 0 0-7 5 5 0 0 0-9.6 1.5A3 3 0 0 0 8 20z"/>',
  radio: '<rect x="3" y="8" width="18" height="12" rx="2"/><path d="M7 8l10-5"/><circle cx="15.5" cy="14" r="2.5"/><path d="M6.5 12h4M6.5 16h4"/>',
  news: '<path d="M4 5h13v14H6a2 2 0 0 1-2-2z"/><path d="M17 9h3v8a2 2 0 0 1-2 2"/><path d="M8 9h5M8 13h5M8 16h3"/>',
  pin: '<path d="M12 21s-6-5.3-6-10a6 6 0 0 1 12 0c0 4.7-6 10-6 10z"/><circle cx="12" cy="11" r="2"/>',
  home: '<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/><path d="M10 20v-5h4v5"/>',
  media: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M10 9.5v5l4.5-2.5z"/>',
  spark: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/>',
  bot: '<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V4M9 13v1M15 13v1"/><circle cx="12" cy="3.5" r="1"/>',
  cloud: '<path d="M7 19h10a4 4 0 0 0 .5-8 6 6 0 0 0-11.6 1.5A3.5 3.5 0 0 0 7 19z"/>',
  eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  cut: '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M8.1 8.1L20 20M8.1 15.9L20 4"/>',
  fix: '<path d="M4 7h10M4 12h7M4 17h5"/><path d="M14 16l3 3 5-6"/>',
  history: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>',
  vol: '<path d="M11 5L6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/>',
  clone: '<path d="M3 10v4M6.5 7v10M10 4v16"/><rect x="13" y="7" width="9" height="10" rx="2"/><path d="M16 12h3"/>',
  list: '<path d="M9 6h12M9 12h12M9 18h12"/><circle cx="4" cy="6" r="1"/><circle cx="4" cy="12" r="1"/><circle cx="4" cy="18" r="1"/>',
  plus: '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="M12 8v8M8 12h8"/>',
  chat: '<path d="M4 5h16v11H9l-5 4z"/><path d="M9 10h6"/>',
  bars: '<path d="M5 20V11M11 20V4M17 20v-6M2 20h20"/>',
  server: '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  phones: '<path d="M3 18v-6a9 9 0 0 1 18 0v6"/><rect x="3" y="14" width="4" height="7" rx="1.5"/><rect x="17" y="14" width="4" height="7" rx="1.5"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/>',
  upload: '<path d="M12 15V4M7 9l5-5 5 5"/><path d="M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/>',
  monitor: '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>',
  albums: '<rect x="3" y="7" width="14" height="14" rx="2"/><path d="M7 3h12a2 2 0 0 1 2 2v12"/>',
  hub: '<circle cx="12" cy="13.5" r="3"/><circle cx="12" cy="4.5" r="2"/><circle cx="4.3" cy="18" r="2"/><circle cx="19.7" cy="18" r="2"/><path d="M12 10.5v-4M9.4 15l-3.3 1.9M14.6 15l3.3 1.9"/>',   // 智能中枢：中枢连三台（设计画布第 88 块）
  rack: '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M4 9h16M4 15h16M8 6h.01M8 12h.01M8 18h.01"/>',
  git: '<circle cx="6" cy="6" r="2"/><circle cx="6" cy="18" r="2"/><circle cx="18" cy="8" r="2"/><path d="M6 8v8M18 10a6 6 0 0 1-6 6H8"/>',
  desk: '<rect x="3" y="3" width="8" height="8" rx="1.5"/><rect x="13" y="3" width="8" height="5" rx="1.5"/><rect x="13" y="10" width="8" height="11" rx="1.5"/><rect x="3" y="13" width="8" height="8" rx="1.5"/>',
  music: '<path d="M9 18V5l11-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/>',
  film: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M7 3v18M17 3v18M3 8h4M3 12h4M3 16h4M17 8h4M17 12h4M17 16h4"/>',
  kid: '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c.6-3.6 3.3-5.5 7-5.5s6.4 1.9 7 5.5"/><path d="M9.5 7.5c1-1.6 4-1.6 5 0"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
  book: '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 19V5M9 7h6"/>',
  qr: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M14 14h3v3h-3zM20 14v.01M14 20h.01M17 20h4v-3"/>',
  moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
  cal: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  dev: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M10 18h4"/>',
  ear: '<path d="M6 9a6 6 0 0 1 12 0c0 3-2 4-3 6s-1 4-3.5 4A2.5 2.5 0 0 1 9 16.5"/><path d="M9 9.5a3 3 0 0 1 6 0"/>',
  who: '<circle cx="9" cy="8" r="4"/><path d="M2 21c.7-3.8 3.4-6 7-6s6.3 2.2 7 6"/><path d="M18 8a3 3 0 0 1 0 6M20.5 5.5a6.5 6.5 0 0 1 0 11"/>',
  text: '<path d="M4 6h16M4 12h11M4 18h7"/>',
  bolt: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
  lan: '<rect x="9" y="3" width="6" height="5" rx="1"/><rect x="3" y="16" width="6" height="5" rx="1"/><rect x="15" y="16" width="6" height="5" rx="1"/><path d="M12 8v4M6 16v-4h12v4"/>',
  update: '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
  tool: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/>',
  mem: '<path d="M4 19V6a2 2 0 0 1 2-2h12v15H6a2 2 0 0 0-2 2z"/><path d="M8 8h6"/>',
  calls: '<circle cx="12" cy="12" r="4"/><path d="M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-4 8"/>',
  cost: '<rect x="3" y="6" width="18" height="13" rx="2"/><path d="M3 10h18M16 15h2"/>',
  play: '<path d="M5 9v6M9 6v12M13 9v6"/><path d="M17 7.5a6 6 0 0 1 0 9M20 5a9.5 9.5 0 0 1 0 14"/>',
  puzzle: '<path d="M10 3h4v3a2 2 0 1 0 4 0V5h1a2 2 0 0 1 2 2v3h-1a2 2 0 1 0 0 4h1v3a2 2 0 0 1-2 2h-3v-1a2 2 0 1 0-4 0v1H6a2 2 0 0 1-2-2v-3h1a2 2 0 1 0 0-4H4V7a2 2 0 0 1 2-2h4z"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 6l3 3M15 8l2 2"/>',
};
const svgIco = (k) => SUB_ICONS[k] ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${SUB_ICONS[k]}</svg>` : "";
// 行前面的小图标，状态点挂在右上角
const rowIco = (k, dotCls) => `<span class="row-ib">${svgIco(k)}${dotCls != null ? `<span class="sv-dot ${dotCls}"></span>` : ""}</span>`;
// 段标题前面的图标：找这一段的第一个标题（.sv-head > b、.section-title、h3、.clone-head > h3），放一个带底色的图标
function secIcon(el, icon, ai) {
  if (!icon || el.hasAttribute("data-noico") || el.querySelector(".sec-ib")) return;
  const h = el.querySelector(":scope > .sv-head > b, :scope > .section-title, :scope > h3, :scope > .clone-head > h3, :scope > .h")
    || el.querySelector(".sv-head > b, .section-title, h3");
  if (!h) return;
  const ib = `<span class="sec-ib ${ai ? "ai" : ""}">${svgIco(icon)}</span>`;
  if (h.matches(".sv-head > b")) h.insertAdjacentHTML("beforebegin", ib); else h.insertAdjacentHTML("afterbegin", ib);
}
// 侧栏按用途分组（组内的顺序还是在「界面」里拖）
const NAV_GROUPS = [["概览", ["status", "replay", "devices", "how"]], ["家人", ["kids", "album"]], ["模型", ["llm", "calls", "agents", "memory", "cost"]],
  ["语音", ["asr", "tts", "commands"]], ["服务", ["services", "media", "intent"]], ["系统", ["update", "backup"]]];
const navGroup = (p) => { const i = NAV_GROUPS.findIndex((g) => g[1].includes(p)); return i < 0 ? NAV_GROUPS.length : i; };
const lsGet = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
function hashTab() { const h = location.hash.slice(1), i = h.indexOf("/"); return i < 0 ? "" : decodeURIComponent(h.slice(i + 1)); }
function tabify(root, tabs) {
  const name = page.name;
  tabs = tabs.filter(Boolean);
  if (!tabs.some((t) => t.all)) tabs.unshift({ id: "all", label: "显示全部", all: true });
  const real = tabs.filter((t) => t !== "hr"), has = (id) => real.some((t) => t.id === id);
  const cur = [hashTab(), lsGet("adm-tab:" + name)].find(has) || (real.find((t) => t.def) || real.find((t) => !t.all) || real[0]).id;
  let lay = root.querySelector(":scope > .sublay"), nav, body;
  const head = root.querySelector(":scope > .page-head");
  if (!lay) {
    lay = document.createElement("div"); lay.className = "sublay";
    nav = document.createElement("nav"); nav.className = "subnav"; nav.setAttribute("aria-label", "这一页的分类");
    body = document.createElement("div"); body.className = "subbody";
    lay.append(nav, body);
    if (head) head.after(lay); else root.prepend(lay);
  } else { nav = lay.querySelector(":scope > .subnav"); body = lay.querySelector(":scope > .subbody"); }
  [...root.children].filter((el) => el !== head && el !== lay).forEach((el) => body.appendChild(el));
  nav.innerHTML = tabs.map((t) => {
    if (t === "hr") return '<span class="shr"></span>';
    const label = t.all ? `<span class="long">${esc(t.label)}</span><span class="short">全部</span>` : t.short ? `<span class="long">${esc(t.label)}</span><span class="short">${esc(t.short)}</span>` : esc(t.label);
    const n = t.badge !== undefined && t.badge !== "" && t.badge !== 0 ? `<i class="sn ${t.bad ? "bad" : t.kind || ""}">${esc(t.badge)}</i>`
      : t.count ? `<i class="sn">${esc(t.count)}</i>` : "";
    return `<button type="button" data-subtab="${esc(t.id)}" class="${t.all ? "all" : ""} ${t.ai ? "ai" : ""}" title="${esc(t.label)}">${svgIco(t.icon || (t.all ? "grid" : ""))}<span class="sl">${label}</span>${n}</button>`;
  }).join("");
  real.forEach((t) => { if (!t.all && t.icon) body.querySelectorAll("[data-tab]").forEach((el) => { if (el.dataset.tab.split(" ")[0] === t.id) secIcon(el, el.dataset.ico || t.icon, t.ai); }); });
  const show = (id) => {
    if (!has(id)) id = real[0].id;
    const t = real.find((x) => x.id === id);
    nav.querySelectorAll("[data-subtab]").forEach((b) => { const on = b.dataset.subtab === id; b.classList.toggle("on", on); b.setAttribute("aria-current", on ? "true" : "false"); });
    root.querySelectorAll("[data-tab]").forEach((el) => { el.hidden = !(t.all ? !el.dataset.tab.split(" ").includes("only") : el.dataset.tab.split(" ").includes(id)); });
    root.dataset.subtab = id;
    initFolds(root, !t.all);
    const b = nav.querySelector(".on"); if (b && nav.scrollWidth > nav.clientWidth) nav.scrollLeft = b.offsetLeft - 16;
  };
  nav.querySelectorAll("[data-subtab]").forEach((b) => (b.onclick = () => {
    const id = b.dataset.subtab;
    history.replaceState(null, "", `#${name}/${encodeURIComponent(id)}`); lsSet("adm-tab:" + name, id);
    show(id);
    if (lay.getBoundingClientRect().top < 0) window.scrollTo({ top: window.scrollY + lay.getBoundingClientRect().top - 12 });
  }));
  page.tab = (id) => show(id);
  show(cur);
}
// 可折叠的段：带 data-fold="key" 的元素，第一层的 .fold-h 是标题行，.fold-sum 是收起时的摘要。
// 收起状态记在这个浏览器里；data-bad 的（有红点）总是展开；一个标签里只有一段时不能折叠（solo）。
function initFolds(root, solo) {
  const all = [...root.querySelectorAll("[data-fold]")].filter((x) => !x.closest("[hidden]"));
  const single = solo || all.length === 1;
  all.forEach((sec) => {
    const h = sec.querySelector(":scope > .fold-h");
    if (!h) return;
    const key = `adm-fold:${page.name}:${sec.dataset.fold}`, saved = lsGet(key);
    const closed = !single && !sec.dataset.bad && (saved != null ? saved === "1" : sec.dataset.foldDefault === "closed" || root.dataset.subtab === (sec.dataset.foldIn || "all"));
    sec.classList.add("fold"); sec.classList.toggle("fold-solo", single); sec.classList.toggle("folded", closed);
    if (!h.querySelector(":scope > .fold-cv")) h.insertAdjacentHTML("afterbegin", '<span class="fold-cv" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg></span>');
    h.setAttribute("aria-expanded", String(!closed));
    if (single) { h.removeAttribute("role"); h.removeAttribute("tabindex"); h.onclick = h.onkeydown = null; return; }
    h.setAttribute("role", "button"); h.tabIndex = 0;
    const toggle = () => { const c = !sec.classList.contains("folded"); sec.classList.toggle("folded", c); h.setAttribute("aria-expanded", String(!c)); lsSet(key, c ? "1" : "0"); };
    h.onclick = (e) => { if (!e.target.closest("button, a, input, select, label, textarea")) toggle(); };
    h.onkeydown = (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === h) { e.preventDefault(); toggle(); } };
  });
  // 「全部展开」「全部收起」：有红点的不收
  root.querySelectorAll("[data-folds]").forEach((x) => (x.onclick = () => {
    const c = x.dataset.folds === "1";
    all.forEach((sec) => {
      if (!sec.classList.contains("fold") || sec.classList.contains("fold-solo") || (c && sec.dataset.bad)) return;
      sec.classList.toggle("folded", c); lsSet(`adm-fold:${page.name}:${sec.dataset.fold}`, c ? "1" : "0");
      const h = sec.querySelector(":scope > .fold-h"); if (h) h.setAttribute("aria-expanded", String(!c));
    });
  }));
}

function revealActiveNav() {
  const nav=$("nav"), active=nav.querySelector(".active");
  if (!active || innerWidth>900) return;
  const item=active.getBoundingClientRect(), box=nav.getBoundingClientRect();
  if (item.right>box.right || item.left<box.left) nav.scrollLeft+=item.left-box.left-8;
}
if (typeof ResizeObserver !== "undefined") new ResizeObserver(revealActiveNav).observe($("nav"));

async function openPage(name, force) {
  if (!force && name === page.name) return;
  if (!force && !confirmLeave()) { history.replaceState(null, "", "#" + page.name); return; }
  const ticket = page.ticket = (page.ticket || 0) + 1;
  clearInterval(page.timer); page.timer = null; page.dirty = null; page.name = name; page.tab = null;
  closeDevicePop();
  applyBrand();   // 浏览器标签上的标题跟着页面变
  if (audio) { audio.pause(); audio = null; }
  if (location.hash.slice(1).split("/")[0] !== name) history.replaceState(null, "", "#" + name);
  const navName = name === "grokbot" ? "agents" : name;   // Grok Bot 页从「智能体」进去
  document.querySelectorAll("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.page === navName));
  applyUi();  // 隐藏了的菜单项，正在看的那一页照样显示
  revealActiveNav();
  const root = $("page");
  if (!force) root.innerHTML = '<p class="muted">加载中…</p>';
  try { await PAGES[name](root); }
  catch (e) { if (ticket !== page.ticket) return; root.innerHTML = `<div class="banner err">加载失败：${esc(e.message)}</div>`; }
  if (!force && ticket === page.ticket) window.scrollTo(0, 0);
}
document.querySelectorAll("#nav button").forEach((b) => (b.onclick = () => openPage(b.dataset.page)));
window.addEventListener("hashchange", () => { const p = currentPage(); if (p === page.name && page.tab) page.tab(hashTab()); else openPage(p); });
window.addEventListener("beforeunload", (e) => { if (page.dirty && page.dirty()) { e.preventDefault(); e.returnValue = ""; } });

// devices 为 null 表示查不到（连不上服务、登录过期）：不能停在上一次的结果上，否则服务停了还显示"1 台设备在线"
// [xiaozhi-hub] dev 是 /devices 的结果（带 seen：心跳算出的 对话中/待机/离线），或只有在连接的设备数组（呼名页）。
// 设备只在对话时连着网关，所以「在线」按心跳算：对话中是绿点，待机是琥珀点（设计画布第 14 块 B）
let lastSeen = [];
// [xiaozhi-hub] 侧栏底部的心跳（设计画布第 22 块）。dev 是 /devices 的结果（seen 带 last_seen，now 是网关的时间），
// 或只有在连接的设备数组（呼名页）；null 是连不上服务或登录过期。
const hb = { latest: 0, skew: 0, okAt: 0, st: "none", name: "", lastOff: null };
function hbName(d) { return (d && (d.name || d.device_id)) || ""; }
function hbTick() {
  const sub = $("hb-sub"); if (!sub) return;
  const now = Date.now() / 1000 + hb.skew, age = Math.max(0, Math.round(now - hb.latest));
  const hm = (t, sec) => new Date(t * 1000).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", ...(sec ? { second: "2-digit" } : {}), hour12: false });
  if (hb.st === "idle" || hb.st === "slow") {
    const st = age > 30 ? "slow" : "idle";
    if (st !== $("hb").dataset.st) $("hb").dataset.st = st;
    sub.textContent = `待机 · 心跳 ${age < 2 ? "刚刚" : age + " 秒前"}`;
  } else if (hb.st === "talk") sub.textContent = `${hb.name ? hb.name + " · " : ""}对话中`;
  else if (hb.st === "none") sub.textContent = hb.lastOff ? `最近：${hb.lastOff.name} · ${hm(hb.lastOff.t)}` : "设备待机时每 10 秒心跳";
  else sub.textContent = hb.okAt ? `上次 ${hm(hb.okAt / 1000, true)}` : "";
}
setInterval(hbTick, 1000);
document.addEventListener("click", (e) => { const h = e.target.closest("#hb.trouble"); if (h) location.hash = "#devices"; });
function hbBeat() {
  const el = $("hb"); el.classList.remove("beat"); void el.getBoundingClientRect(); el.classList.add("beat");
}
function setOnline(dev, reason = OFFLINE) {
  let talking = 0, idle = 0, seen = [];
  if (dev) {
    hb.okAt = Date.now();
    if (Array.isArray(dev)) {
      const ids = new Set(dev.map((d) => d.device_id));
      talking = dev.length; seen = lastSeen; idle = lastSeen.filter((d) => d.state === "idle" && !ids.has(d.device_id)).length;
      hb.name = hbName(dev[0]);
    } else {
      lastSeen = seen = dev.seen || (dev.devices || []).map((d) => ({ device_id: d.device_id, state: "talking" }));
      talking = seen.filter((d) => d.state === "talking").length; idle = seen.filter((d) => d.state === "idle").length;
      if (dev.now) hb.skew = dev.now - Date.now() / 1000;
      hb.name = hbName(seen.find((d) => d.state === "talking"));
    }
    const live = seen.filter((d) => d.state !== "offline" && d.last_seen);
    const latest = live.length ? Math.max(...live.map((d) => d.last_seen)) : 0;
    if (latest > hb.latest && hb.latest) hbBeat();          // 来了一次新心跳：跳一下
    if (!hb.latest && latest) hbBeat();
    hb.latest = latest || hb.latest;
    const off = seen.filter((d) => d.state === "offline").sort((a, b) => b.last_seen - a.last_seen)[0];
    hb.lastOff = off ? { name: hbName(off), t: off.last_seen } : null;
  }
  hb.st = !dev ? (reason === EXPIRED ? "expired" : "off") : talking ? "talk" : idle ? "idle" : "none";
  $("hb").dataset.st = hb.st;
  $("online-text").textContent = !dev ? reason : talking ? `${talking} 台在对话${idle ? ` · ${idle} 台待机` : ""}`
    : idle ? `${idle} 台在线` : "没有设备在线";
  $("online-short").textContent = !dev ? (reason === OFFLINE ? "已断开" : "需登录") : talking + idle ? `${talking + idle} 台` : "无设备";  // 窄屏用
  const trouble = dev ? seen.filter((d) => d.state !== "offline" && d.trouble) : [];
  $("hb").classList.toggle("trouble", trouble.length > 0);
  $("hb").title = !dev ? reason : seen.length ? seen.map((d) => `${hbName(d)}：${{ talking: "对话中", idle: "待机", offline: "离线" }[d.state]}${d.version ? " · " + d.version : ""}${d.trouble ? "\n  ⚠ " + d.trouble : ""}`).join("\n")
      + (trouble.length ? "\n点一下去「设备」页看" : "")
    : "设备只在对话时连着网关；待机时每 10 秒有一次心跳（客户端 0.1.625 起）。1 分钟没有心跳算离线";
  hbTick();
}
const OFFLINE = "连不上服务";  // api() 连不上服务时抛出的错误以这几个字开头
const EXPIRED = "登录已过期";
const isOffline = (e) => String(e && e.message).startsWith(OFFLINE);
let expiredWarned = false;
// 后台定时查询出错时：连不上服务、登录过期（页面上有没保存的修改）都要在侧边栏如实显示
function onDevicesError(e) {
  if (isOffline(e)) return setOnline(null);
  if (!e || !e.expired) return;
  setOnline(null, EXPIRED);
  if (!expiredWarned) {
    expiredWarned = true;
    toast("登录已过期（服务可能重启过）。页面上还有没保存的修改，保存会失败，请先把它们记下来，再刷新页面重新登录", true);
  }
}

// 侧边栏的在线设备数不管在哪一页都要跟着变：登录后每 5 秒查一次。
// 页面在后台时跳过；状态页、正在录入称呼的呼名页自己会查，这里也跳过，免得重复请求
let onlineTimer = null;
function watchOnline() {
  const refresh = async () => {
    if (document.hidden || page.name === "status" || (["calls","devices"].includes(page.name) && page.timer)) return;
    try { setOnline(await api("devices", undefined, true)); } catch (e) { onDevicesError(e); }
  };
  clearInterval(onlineTimer);
  refresh();
  onlineTimer = setInterval(refresh, 5000);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && onlineTimer) watchOnline(); });
