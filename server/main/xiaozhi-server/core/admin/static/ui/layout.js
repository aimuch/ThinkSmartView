"use strict";
// ---------- [xiaozhi-hub] 界面（设计画布第 9 块）：主题、强调色、宽度、侧栏、密度、菜单顺序；抽屉；可调表格 ----------
// 都是这台浏览器自己的偏好，存在 localStorage；读写失败（隐私模式）时用默认值，页面照常能用。
const UI_KEY = "xhub-ui", TABLE_KEY = "xhub-tables";
const UI_DEFAULT = { theme: "auto", accent: "blue", width: "fluid", side: "full", density: "comfy", nav: [], hidden: [] };
const CONTENT_WIDTHS = [["fluid", "自适应"], ["fixed", "1080"], ["wide", "1280"], ["xl", "1440"]];
const store = {
  get(k, d) { try { return Object.assign(Array.isArray(d) ? [] : {}, d, JSON.parse(localStorage.getItem(k) || "null") || {}); } catch (e) { return { ...d }; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} },
};
let ui = store.get(UI_KEY, UI_DEFAULT);
// 侧栏的「Grok Bot」改成了「智能体」（设计画布第 18 块）：存过的菜单顺序、隐藏项跟着换
ui.nav = (ui.nav || []).map((p) => (p === "grokbot" ? "agents" : p));
ui.hidden = (ui.hidden || []).map((p) => (p === "grokbot" ? "agents" : p));
const THEMES = { auto: ["跟随系统", "light"], light: ["浅色", "dark"], dark: ["深色", "auto"] };   // 名字、下一种
function applyUi() {
  const r = document.documentElement;
  if (!CONTENT_WIDTHS.some(([k]) => k === ui.width)) ui.width = "fluid";
  $("width-btn").title = "内容宽度 · " + CONTENT_WIDTHS.find(([k]) => k === ui.width)[1];
  if (ui.theme === "auto") delete r.dataset.theme; else r.dataset.theme = ui.theme;
  r.dataset.accent = ui.accent; r.dataset.width = ui.width; r.dataset.side = ui.side; r.dataset.density = ui.density;
  r.style.setProperty("--side-w", `${Math.min(SIDE_MAX, Math.max(SIDE_MIN, +ui.sideW || 232))}px`);
  const th = THEMES[ui.theme] ? ui.theme : "auto", tb = $("theme-btn");   // 搜索框右边的主题按钮：图标是现在的主题，点一下换下一种
  if (tb) { tb.dataset.th = th; tb.title = `主题：${THEMES[th][0]}（点一下换${THEMES[THEMES[th][1]][0]}）`; tb.setAttribute("aria-label", tb.title); }
  const col = $("side-col"); if (col) { const rail = ui.side === "rail"; col.textContent = rail ? "››" : "‹‹"; col.title = rail ? "展开侧栏" : "收起侧栏"; }
  const nav = $("nav"), buttons = [...nav.querySelectorAll("button[data-page]")];
  const order = ui.nav.filter((p) => buttons.some((b) => b.dataset.page === p));
  const all = buttons.map((b) => b.dataset.page);   // 新加的页面（比如「音乐」）插在默认顺序里它前一项的后面，不是排到最后
  all.forEach((p, i) => { if (!order.includes(p)) { const prev = all.slice(0, i).reverse().find((x) => order.includes(x)); order.splice(prev ? order.indexOf(prev) + 1 : order.length, 0, p); } });
  order.sort((a, b) => navGroup(a) - navGroup(b));   // 稳定排序：组内保持拖出来的顺序
  nav.querySelectorAll(".nav-g").forEach((x) => x.remove());
  let last = -1, head = null, shown = false;
  const close = () => { if (head) head.hidden = !shown; };
  order.forEach((p) => {
    const g = navGroup(p);
    if (g !== last) {
      close(); last = g; shown = false;
      head = g < NAV_GROUPS.length ? Object.assign(document.createElement("div"), { className: "nav-g", textContent: NAV_GROUPS[g][0] }) : null;
      if (head) { head.setAttribute("aria-hidden", "true"); nav.appendChild(head); }
    }
    const b = buttons.find((x) => x.dataset.page === p); nav.appendChild(b);
    b.hidden = ui.hidden.includes(p) && page.name !== p; b.title = b.textContent.trim();
    if (!b.hidden) shown = true;
  });
  close();
}
function saveUi(change) { Object.assign(ui, change); store.set(UI_KEY, ui); applyUi(); }

// ---- 侧栏：线条图标、拖动调宽度、一键折叠（设计画布第 28 块） ----
const SIDE_MIN = 190, SIDE_MAX = 380;
const NAV_ICONS = {
  status: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
  replay: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8m0-5v5h5M12 7v5l3 2"/>',
  devices: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M10 18h4"/>',
  how: '<circle cx="6" cy="18" r="2"/><circle cx="18" cy="6" r="2"/><path d="M8 18h4a4 4 0 0 0 4-4V8"/>',
  llm: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/>',
  calls: '<circle cx="12" cy="12" r="4"/><path d="M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-4 8"/>',
  agents: '<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V4M9 13v1M15 13v1"/><circle cx="12" cy="3.5" r="1"/>',
  grokbot: '<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V4M9 13v1M15 13v1"/>',
  memory: '<path d="M4 19V6a2 2 0 0 1 2-2h12v15H6a2 2 0 0 0-2 2z"/><path d="M8 8h6"/>',
  cost: '<rect x="3" y="6" width="18" height="13" rx="2"/><path d="M3 10h18M16 15h2"/>',
  asr: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  tts: '<path d="M11 5L6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/>',
  intent: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  update: '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
  media: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M10 9.5v5l4.5-2.5z"/>',
  album: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/>',
  kids: '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c.6-3.6 3.3-5.5 7-5.5s6.4 1.9 7 5.5"/><path d="M9.5 7.5c1-1.6 4-1.6 5 0"/>',
  commands: '<path d="M13 3 5 14h6l-1 7 8-11h-6z"/>',
  services: '<path d="M7 18a4 4 0 0 1-.6-7.9A6 6 0 0 1 18 9.6 4.2 4.2 0 0 1 17.5 18z"/>',
  backup: '<path d="M4 7c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z"/><path d="M4 7v10c0 1.7 3.6 3 8 3s8-1.3 8-3V7"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
};
document.querySelectorAll("#nav button[data-page] .ico").forEach((el) => {
  const d = NAV_ICONS[el.parentElement.dataset.page];
  if (d) el.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
});
// 手机上的菜单：从左边滑出来（shadcn 的 sheet）。开着时后面的内容不能点，Esc、点空白处、选了一页都关。
const navSheet = (open) => {
  const side = document.querySelector("aside"), was = side.classList.contains("nav-open");
  if (was === open) return;
  side.classList.toggle("nav-open", open);
  $("menu-btn").setAttribute("aria-expanded", String(open));
  $("page").inert = open;
  document.documentElement.style.overflow = open ? "hidden" : "";
  if (open) { const on = $("nav").querySelector("button.active") || $("nav").querySelector("button"); on.scrollIntoView({ block: "center" }); on.focus({ preventScroll: true }); }
  else if ($("nav").contains(document.activeElement)) $("menu-btn").focus();
};
$("menu-btn").onclick = () => navSheet(true);
document.querySelector("aside").addEventListener("click", (e) => { if (e.target === e.currentTarget) navSheet(false); });
$("nav").addEventListener("click", (e) => { if (e.target.closest("button[data-page]")) navSheet(false); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") navSheet(false); });
matchMedia("(max-width: 900px)").addEventListener("change", () => navSheet(false));

// 命令面板（shadcn 的 command）：页面、页面里的小节、常用操作。
// 搜索只使用页面名和预设关键词，不读取配置、设备名或聊天内容。
(() => {
  const hints = {
    replay: "时间机器、回放、拓扑图、流水线、响应耗时、慢请求、故障、异常、设备掉线",
    status: "在线设备、心跳、最近事件、OTA 地址", devices: "设备配置、音色、人设、健康、截图、远程关机、重启、定位设备、识别、唤醒、打招呼",
    kids: "儿童模式、时间限制、学习记录", album: "照片、待机页、NAS 文件夹", how: "语音流程、耗时、提示词",
    llm: "LLM、API Key、看图、Ollama", calls: "模型别名、呼名", agents: "Claude Code、DSH、Grok Bot、Dify",
    memory: "聊天记录、对话总结", cost: "账单、Token、价格、额度", asr: "ASR、转文字、热词",
    tts: "TTS、音色、声音复刻", intent: "插件、工具调用", commands: "快捷指令、自定义口令",
    services: "天气、新闻、Home Assistant、机柜", media: "音乐、视频、Jellyfin、QQ 音乐",
    update: "版本、升级、更新来源", backup: "恢复、下载、WebDAV、换机",
  };
  const dialog = $("page-search"), input = $("ps-query"), list = $("ps-list"), trigger = $("find-page");
  const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘ K" : "Ctrl K";
  trigger.querySelector("kbd").textContent = shortcut;
  trigger.title = "搜索页面和操作 (" + shortcut + ")";
  let matches = [], active = 0;
  // 小节：只列名字里看不出来在哪一页的。[页面, 小节, 名字, 关键词]
  const sections = [
    ["tts", "clone", "声音复刻", "复刻 克隆"], ["asr", "words", "断句和热词", "热词 停顿"], ["asr", "fix", "识别纠错", "纠错 替换"],
    ["llm", "vision", "看图模型", "拍照 看图 视觉"], ["commands", "custom", "自定义口令", "快捷指令"], ["commands", "try", "试一试口令", "测试口令"],
    ["kids", "rules", "儿童模式", "时间限制 睡觉"], ["album", "sources", "相册来源", "NAS SMB WebDAV Immich"], ["media", "sec", "媒体分区", "儿歌 分区"],
  ];
  // 操作：不改配置的直接做，会改东西的去到那一页，由原来的按钮来问
  const themeTo = (t, name) => ({ name, terms: "主题 外观 颜色 theme", icon: "grid", run: () => { saveUi({ theme: t }); toast(`换成${name.slice(2)}了`); } });
  const actions = [
    themeTo("light", "换成浅色"), themeTo("dark", "换成深色"), themeTo("auto", "换成跟随系统"),
    { name: "复制 OTA 地址", terms: "配网 设备连接 地址", icon: "tag", run: async () => { try { await copyText((await api("status")).addresses.ota); } catch (e) { toast(e.message, true); } } },
    { name: "调内容宽度", terms: "布局 宽屏 width", icon: "width", wide: true, run: () => $("width-btn").click() },
    { name: "界面设置", terms: "侧栏 密度 强调色 菜单顺序 隐藏", icon: "settings", run: () => $("ui-btn").click() },
    { name: "退出登录", terms: "注销 logout", icon: "exit", run: () => $("logout").click() },
  ];
  const options = () => list.querySelectorAll("[role=option]");
  function select(i) {
    input.removeAttribute("aria-activedescendant");
    if (!matches.length) return;
    active = (i + matches.length) % matches.length;
    const all = options(), option = all[active];
    for (const el of all) el.setAttribute("aria-selected", String(el === option));
    input.setAttribute("aria-activedescendant", option.id);
    option.scrollIntoView({ block: "nearest" });
  }
  const norm = (s) => s.normalize("NFKC").toLowerCase().replace(/[\s-]/g, "");
  function search() {
    const q = norm(input.value);
    const pages = [...$("nav").querySelectorAll("button[data-page]:not([hidden])")].filter((b) => {
      const k = b.dataset.page;
      return [PAGE_TITLES[k], k, hints[k] || "", NAV_GROUPS[navGroup(k)]?.[0] || ""].some((x) => norm(x).includes(q));
    });
    if (q) pages.sort((a, b) => Number(norm(PAGE_TITLES[b.dataset.page]).includes(q)) - Number(norm(PAGE_TITLES[a.dataset.page]).includes(q)));
    const hit = (...xs) => xs.some((x) => norm(x).includes(q)), shown = (k) => !$("nav").querySelector(`button[data-page="${k}"]`)?.hidden;
    const subs = q ? sections.filter(([k, , name, terms]) => shown(k) && hit(name, terms)) : [];
    const acts = actions.filter((a) => (!a.wide || innerWidth > 900) && hit(a.name, a.terms));
    matches = [...pages, ...subs, ...acts];
    let i = 0;
    const option = (icon, name, sub, tail) => `<div role="option" id="ps-${i}" data-index="${i++}">${icon}<div><b>${esc(name)}</b>${sub ? `<small>${esc(sub)}</small>` : ""}</div>
        <small class="ps-group">${esc(tail)}</small></div>`;
    const group = (name, html) => html && `<div class="ps-h" role="presentation">${name}</div>${html}`;
    list.innerHTML = group("页面", pages.map((b) => {
      const k = b.dataset.page;
      return option(b.querySelector(".ico").outerHTML, PAGE_TITLES[k], hints[k], k === page.name ? "当前页" : NAV_GROUPS[navGroup(k)]?.[0] || "");
    }).join("")) + group("页面里的", subs.map(([k, , name]) => option(`<span class="ico">${glyph(k)}</span>`, name, "", PAGE_TITLES[k])).join(""))
      + group("操作", acts.map((a) => option(`<span class="ico">${glyph(a.icon)}</span>`, a.name, "", "")).join(""))
      || '<p class="muted">没有匹配的，试试「音色」「备份」或「深色」</p>';
    list.scrollTop = 0;
    select(0);
  }
  function choose(i) {
    const m = matches[i];
    if (!m || m.hidden) return;
    dialog.close();
    if (Array.isArray(m)) location.hash = `#${m[0]}/${m[1]}`;
    else if (m.run) m.run();
    else m.click();  // 保留原有的未保存确认、抽屉关闭和路由逻辑
  }
  trigger.onclick = () => {
    if (dialog.open || $("app").classList.contains("hidden") || drawerOpen() || document.querySelector(".ddlg, .pd-pop")) return;
    input.value = "";
    dialog.showModal();
    search();
    input.focus();
  };
  $("ps-close").onclick = () => dialog.close();
  dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
  list.onclick = (e) => { const hit = e.target.closest("[data-index]"); if (hit) choose(+hit.dataset.index); };
  input.oninput = search;
  input.onkeydown = (e) => {
    if (e.isComposing) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); select(active + (e.key === "ArrowDown" ? 1 : -1)); }
    if (e.key === "Enter") { e.preventDefault(); choose(active); }
    if (e.key === "Escape") { e.preventDefault(); dialog.close(); }
  };
  document.addEventListener("keydown", (e) => {
    if (!e.isComposing && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && !$("app").classList.contains("hidden")) {
      e.preventDefault(); trigger.click();
    }
  });
})();

$("side-col").onclick = () => saveUi({ side: ui.side === "rail" ? "full" : "rail" });
(() => {
  const h = $("side-resize");
  let start = null;
  h.addEventListener("pointerdown", (e) => { start = { x: e.clientX, w: +ui.sideW || 232 }; h.setPointerCapture(e.pointerId); h.classList.add("drag"); e.preventDefault(); });
  h.addEventListener("pointermove", (e) => {
    if (!start) return;
    const w = Math.min(SIDE_MAX, Math.max(SIDE_MIN, start.w + e.clientX - start.x));
    document.documentElement.style.setProperty("--side-w", `${w}px`); start.now = w;
  });
  const end = () => { if (!start) return; h.classList.remove("drag"); if (start.now) saveUi({ sideW: start.now }); start = null; };
  h.addEventListener("pointerup", end); h.addEventListener("pointercancel", end);
  h.addEventListener("dblclick", () => saveUi({ sideW: 232 }));
})();

function openDrawer(title, html, mount) {
  $("drawer-title").textContent = title;
  $("drawer-body").innerHTML = html;
  $("drawer").classList.add("open"); $("drawer").setAttribute("aria-hidden", "false");
  $("scrim").classList.add("on");
  openDrawer.onclose = null;
  if (mount) mount($("drawer-body"));
}
function closeDrawer() {
  $("drawer").classList.remove("open"); $("drawer").setAttribute("aria-hidden", "true");
  $("scrim").classList.toggle("on", document.querySelector("aside").classList.contains("open"));
  if (openDrawer.onclose) openDrawer.onclose();
  openDrawer.onclose = null;
}
const drawerOpen = () => $("drawer").classList.contains("open");
$("drawer-x").onclick = closeDrawer;
$("scrim").onclick = () => { closeDrawer(); document.querySelector("aside").classList.remove("open"); $("scrim").classList.remove("on"); };
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && drawerOpen()) closeDrawer(); });
$("nav-toggle").onclick = () => { const a = document.querySelector("aside"); a.classList.toggle("open"); $("scrim").classList.toggle("on", a.classList.contains("open")); };
$("nav").addEventListener("click", () => { if (ui.side === "drawer") { document.querySelector("aside").classList.remove("open"); if (!drawerOpen()) $("scrim").classList.remove("on"); } });

const ACCENTS = { blue: "#3f5fe0", purple: "#7c5cf0", green: "#0f9f6e", orange: "#d9730d", pink: "#d63f8c" };
function seg(key, options) {
  return `<div class="seg" data-ui="${key}">${options.map(([v, label]) => `<button data-v="${v}" class="${ui[key] === v ? "on" : ""}">${label}</button>`).join("")}</div>`;
}
function renderUiDrawer(body) {
  const labels = Object.fromEntries([...$("nav").querySelectorAll("button[data-page]")].map((b) => [b.dataset.page, b.textContent.trim()]));
  const order = [...$("nav").querySelectorAll("button[data-page]")].map((b) => b.dataset.page);
  body.innerHTML = `
    <label class="ui-field">主题${seg("theme", [["auto", "跟随系统"], ["light", "浅色"], ["dark", "深色"]])}</label>
    <div class="ui-field">强调色<div class="swatches">${Object.entries(ACCENTS).map(([k, c]) => `<button data-accent="${k}" class="${ui.accent === k ? "on" : ""}" style="background:${c}" aria-label="${k}"></button>`).join("")}</div></div>
    <div class="ui-field">内容宽度（像素）${seg("width", CONTENT_WIDTHS)}</div>
    <label class="ui-field">侧栏${seg("side", [["full", "展开"], ["rail", "图标"], ["drawer", "抽屉"]])}<span class="small">窗口窄于 900px 时侧栏变成顶部的一排。</span></label>
    <label class="ui-field">密度${seg("density", [["comfy", "舒适"], ["compact", "紧凑"]])}</label>
    <div class="ui-field">菜单顺序（拖动排序，只在组内排；点 ⊘ 隐藏，当前页总会显示）<div class="nav-order" id="nav-order">${order.map((p) =>
      `<div draggable="true" data-p="${p}" class="${ui.hidden.includes(p) ? "off" : ""}">⋮⋮ ${esc(labels[p])}<button data-hide="${p}" title="${ui.hidden.includes(p) ? "显示" : "隐藏"}">${ui.hidden.includes(p) ? "◎" : "⊘"}</button></div>`).join("")}</div></div>
    <div class="actions" style="justify-content:flex-start;gap:8px"><button class="btn sm" id="ui-reset">界面恢复默认</button><button class="btn sm" id="tables-reset">表格恢复默认</button></div>`;
  body.querySelectorAll(".seg[data-ui] button").forEach((b) => (b.onclick = () => { saveUi({ [b.closest(".seg").dataset.ui]: b.dataset.v }); renderUiDrawer(body); }));
  body.querySelectorAll("[data-accent]").forEach((b) => (b.onclick = () => { saveUi({ accent: b.dataset.accent }); renderUiDrawer(body); }));
  body.querySelectorAll("[data-hide]").forEach((b) => (b.onclick = (e) => {
    e.stopPropagation();
    const p = b.dataset.hide;
    saveUi({ hidden: ui.hidden.includes(p) ? ui.hidden.filter((x) => x !== p) : ui.hidden.concat(p) });
    renderUiDrawer(body);
  }));
  dragList($("nav-order"), "div[data-p]", (keys) => { saveUi({ nav: keys }); renderUiDrawer(body); });
  $("ui-reset").onclick = () => { ui = { ...UI_DEFAULT }; store.set(UI_KEY, ui); applyUi(); renderUiDrawer(body); toast("界面已恢复默认"); };
  $("tables-reset").onclick = () => { store.set(TABLE_KEY, {}); toast("表格的列宽、顺序已恢复默认"); openPage(page.name, true); };
}
$("ui-btn").onclick = () => openDrawer("界面", "", renderUiDrawer);
$("theme-btn").onclick = () => saveUi({ theme: THEMES[THEMES[ui.theme] ? ui.theme : "auto"][1] });

// 拖动排序一组元素（菜单顺序、表格的行）：放下后按新顺序回调 data-p / data-row 的值
function dragList(box, selector, done) {
  let dragged = null;
  box.querySelectorAll(selector).forEach((el) => {
    el.draggable = true;
    el.ondragstart = (e) => { dragged = el; el.classList.add("drag"); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", ""); };
    el.ondragend = () => { el.classList.remove("drag"); box.querySelectorAll(".over").forEach((x) => x.classList.remove("over")); };
    el.ondragover = (e) => { if (dragged && dragged !== el) { e.preventDefault(); box.querySelectorAll(".over").forEach((x) => x.classList.remove("over")); el.classList.add("over"); } };
    el.ondrop = (e) => {
      e.preventDefault();
      if (!dragged || dragged === el) return;
      el.parentNode.insertBefore(dragged, el);
      done([...box.querySelectorAll(selector)].map((x) => x.dataset.p ?? x.dataset.row));
    };
  });
}

// 可调表格：点表头排序（降序 → 升序 → 原样），拖表头换列位置，拖表头右边缘调列宽，拖行首 ⋮⋮ 调行序。
// 每个表格按「页面 + 表头文字」各存一份。表格重绘（保存、刷新）后再套一次。
function cellValue(td) {
  const t = (td ? td.textContent : "").trim();
  const n = parseFloat(t.replace(/[¥$€£,\s]/g, ""));
  return isNaN(n) || !/^[¥$€£]?[-\d,.\s]+%?$/.test(t.split(" ")[0]) ? t : n;
}
function enhanceTable(table, key) {
  if (table.dataset.dt) return;
  const head = table.querySelector("tr");
  if (!head || !head.querySelector("th")) return;
  table.dataset.dt = key;
  table.classList.add("dt");
  const all = store.get(TABLE_KEY, {}), st = all[key] || {};
  const save = () => { const a = store.get(TABLE_KEY, {}); a[key] = st; store.set(TABLE_KEY, a); };
  const rows = () => [...table.querySelectorAll("tr")].slice(1);
  const labelOf = (th) => th.dataset.label || (th.dataset.label = th.textContent.trim());
  // 行首的拖动把手
  const h = document.createElement("th"); h.className = "h"; head.insertBefore(h, head.firstChild);
  rows().forEach((tr) => {
    tr.dataset.row = (tr.children[0] ? tr.children[0].textContent.trim() : "");
    const td = document.createElement("td"); td.className = "h"; td.textContent = "⋮⋮"; td.title = "拖动调整顺序"; tr.insertBefore(td, tr.firstChild);
  });
  const ths = () => [...head.children].slice(1);
  // 列顺序
  if (st.order) {
    const want = st.order.filter((l) => ths().some((th) => labelOf(th) === l));
    want.forEach((l, i) => {
      const from = ths().findIndex((th) => labelOf(th) === l) + 1;
      [head, ...rows()].forEach((tr) => { const c = tr.children[from]; if (c) tr.insertBefore(c, tr.children[i + 1] || null); });
    });
  }
  // 行顺序（手动）
  const body = head.parentNode;
  if (st.rows && !st.sort) {
    st.rows.forEach((k) => { const tr = rows().find((r) => r.dataset.row === k); if (tr) body.appendChild(tr); });
  }
  // 排序
  const original = rows();
  const sortNow = () => {
    table.classList.toggle("sorted", !!st.sort);
    ths().forEach((th) => { th.querySelector(".so")?.remove(); });
    if (!st.sort) { original.forEach((tr) => body.appendChild(tr)); if (st.rows) st.rows.forEach((k) => { const tr = rows().find((r) => r.dataset.row === k); if (tr) body.appendChild(tr); }); return; }
    const idx = ths().findIndex((th) => labelOf(th) === st.sort.col) + 1;
    if (idx < 1) { st.sort = null; return sortNow(); }
    const th = ths()[idx - 1];
    th.insertAdjacentHTML("beforeend", `<span class="so">${st.sort.dir > 0 ? "▲" : "▼"}</span>`);
    rows().sort((a, b) => {
      const x = cellValue(a.children[idx]), y = cellValue(b.children[idx]);
      return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "zh")) * st.sort.dir;
    }).forEach((tr) => body.appendChild(tr));
  };
  // 列宽：先按现在的样子量好，固定下来
  const widths = ths().map((th) => th.getBoundingClientRect().width);
  const cg = document.createElement("colgroup");
  cg.innerHTML = '<col style="width:24px">' + ths().map((th, i) => `<col data-l="${esc(labelOf(th))}" style="width:${(st.widths && st.widths[labelOf(th)]) || Math.max(60, Math.round(widths[i]))}px">`).join("");
  table.insertBefore(cg, table.firstChild);
  if (!st.widths) { cg.querySelectorAll("col[data-l]").forEach((c) => (c.style.width = "")); table.style.tableLayout = "auto"; }
  ths().forEach((th) => {
    const rz = document.createElement("span"); rz.className = "rz"; th.appendChild(rz);
    rz.onmousedown = (e) => {
      e.preventDefault(); e.stopPropagation();
      // 第一次调宽：把所有列定成现在的像素宽度
      if (!st.widths) { st.widths = {}; ths().forEach((x) => (st.widths[labelOf(x)] = Math.round(x.getBoundingClientRect().width))); table.style.tableLayout = "";
        cg.querySelectorAll("col[data-l]").forEach((c) => (c.style.width = st.widths[c.dataset.l] + "px")); }
      const col = cg.querySelector(`col[data-l="${CSS.escape(labelOf(th))}"]`), x0 = e.clientX, w0 = st.widths[labelOf(th)];
      const move = (ev) => { const w = Math.max(48, w0 + ev.clientX - x0); col.style.width = w + "px"; st.widths[labelOf(th)] = w; };
      const up = () => { document.removeEventListener("mousemove", move); document.removeEventListener("mouseup", up); save(); };
      document.addEventListener("mousemove", move); document.addEventListener("mouseup", up);
    };
    th.onclick = (e) => {
      if (e.target.classList.contains("rz")) return;
      const l = labelOf(th);
      st.sort = !st.sort || st.sort.col !== l ? { col: l, dir: -1 } : st.sort.dir < 0 ? { col: l, dir: 1 } : null;
      save(); sortNow();
    };
    // 拖表头换列
    th.draggable = true;
    th.ondragstart = (e) => { table._dragCol = th; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", ""); };
    th.ondragover = (e) => { if (table._dragCol && table._dragCol !== th) { e.preventDefault(); th.classList.add("over"); } };
    th.ondragleave = () => th.classList.remove("over");
    th.ondrop = (e) => {
      e.preventDefault(); th.classList.remove("over");
      const from = [...head.children].indexOf(table._dragCol), to = [...head.children].indexOf(th);
      table._dragCol = null;
      if (from < 1 || to < 1 || from === to) return;
      [head, ...rows()].forEach((tr) => { const c = tr.children[from]; if (c) tr.insertBefore(c, tr.children[to]); });
      const c = cg.children[from]; cg.insertBefore(c, cg.children[to]);
      st.order = ths().map(labelOf); save();
    };
  });
  // 拖行
  const rowDrag = () => dragList(body, "tr[data-row]", (keys) => { st.rows = keys; st.sort = null; save(); sortNow(); });
  rows().forEach((tr) => { tr.draggable = false; tr.children[0].onmousedown = () => { if (!st.sort) { rowDrag(); } }; });
  if (!st.sort) rowDrag();
  sortNow();
  if (!table.parentNode.classList.contains("dt-wrap")) { const w = document.createElement("div"); w.className = "dt-wrap"; table.parentNode.insertBefore(w, table); w.appendChild(table); }
}
function enhanceTables(root) {
  root.querySelectorAll("table.cost-table, table.enh").forEach((t) => {
    const head = t.querySelector("tr");
    if (head) enhanceTable(t, `${page.name}:${[...head.querySelectorAll("th")].map((x) => x.textContent.trim()).join("|")}`);
  });
}
new MutationObserver(() => { clearTimeout(enhanceTables.t); enhanceTables.t = setTimeout(() => enhanceTables($("page")), 30); })
  .observe($("page"), { childList: true, subtree: true });
