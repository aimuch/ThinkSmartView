"use strict";
// Reuse the same strokes for navigation, headings and controls. Decorative icons never change labels.
const consoleIcons = { ...SUB_ICONS, ...NAV_ICONS,
  width:'<path d="M3 4v16M21 4v16M6 12h12m-9-3-3 3 3 3m6-6 3 3-3 3"/>',
  locate:'<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3"/>',
  search:'<circle cx="10" cy="10" r="6.5"/><path d="m15 15 6 6"/>',
  refresh:'<path d="M20 4v6h-6M4 20v-6h6M20 10a8 8 0 0 0-14-4M4 14a8 8 0 0 0 14 4"/>',
  reboot:'<path d="M4 5v6h6M4 11a8 8 0 1 1 2 7"/>',
  shutdown:'<path d="M12 3v9M7 5a8.5 8.5 0 1 0 10 0"/>',
  camera:'<path d="M3 7h4l2-3h6l2 3h4v13H3Z"/><circle cx="12" cy="13" r="4"/>',
  settings:'<path d="M3 6h4m4 0h10M3 12h10m4 0h4M3 18h5m4 0h9"/><circle cx="9" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="10" cy="18" r="2"/>',
  tag:'<path d="M3 4h9l9 9-8 8-10-10Z"/><circle cx="8" cy="9" r="1"/>',
  warn:'<path d="M12 3 2 21h20L12 3Zm0 6v5m0 3v.1"/>',
  wifi:'<path d="M2 8q10-9 20 0M5 12q7-6 14 0m-11 4q4-4 8 0m-4 3h.1"/>',
  exit:'<path d="M10 4H4v16h6m-1-8h12m-4-4 4 4-4 4"/>',
  chip:'<rect x="5" y="5" width="14" height="14" rx="2"/><path d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3M9 9h6v6H9Z"/>',
  temp:'<path d="M9 14V5a3 3 0 0 1 6 0v9a5 5 0 1 1-6 0Zm3-6v10"/>',
  next:'<path d="m9 5 7 7-7 7"/>',
  check:'<path d="m4 12 5 5 11-11"/>',
  volume:'<path d="M4 9h4l5-4v14l-5-4H4Z"/><path d="M16.5 9a4 4 0 0 1 0 6M19 6.5a7.5 7.5 0 0 1 0 11"/>',
  sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>'
};
function glyph(k) {
  return `<svg class="gx" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">${consoleIcons[k] || consoleIcons.grid}</svg>`;
}
$("width-btn").innerHTML = glyph("width");
$("width-btn").onclick = () => {
  openDrawer("内容宽度", `<p class="muted small">应用到后台所有页面，窄屏自动收紧。偏好保存在当前浏览器。</p>
    <div id="width-choices">${CONTENT_WIDTHS.map(([k,v]) =>
      `<button data-w="${k}" aria-pressed="${k===ui.width}"><i style="--sample:${k==="fluid"?100:+v/16}%"></i>
      ${k==="fluid"?"自适应铺满":"固定 "+v+" px"}${glyph("check")}</button>`).join("")}</div>`);
  const choices = $("width-choices");
  choices.querySelector('[aria-pressed=true]').focus();
  choices.onclick = e => {
    const b = e.target.closest("button");
    if (!b) return;
    saveUi({width:b.dataset.w});
    closeDrawer();
    $("width-btn").focus();
  };
};
const iconTerms = [
  [/音色|合成|发音|声音|tts|voice/i,"tts"], [/识别|唤醒|听写|录音|asr|mic/i,"asr"],
  [/模型|model|llm|推理/i,"llm"], [/设备|终端|device|focus/i,"devices"], [/服务|网关|server|service/i,"server"],
  [/热力图|总览|布局|界面|主题|width/i,"grid"], [/统计|排行|用量|分析|耗时|性能|趋势|响应|调用|mode/i,"bars"],
  [/单价|费用|额度|价格|计费|cost/i,"cost"], [/错误|异常|风险|警告/,"warn"], [/历史|最近|版本|时间|小时|天$|记录|日志|history/i,"history"],
  [/日期|周期|时段|日历|date/i,"cal"], [/记忆|对话|聊天|人设|问候/,"chat"], [/密码|密钥|授权|令牌/,"key"],
  [/插件|工具|意图|口令|plugin/i,"puzzle"], [/媒体|播放|音乐|视频/,"media"], [/图片|照片|相册|图标/,"image"],
  [/备份|恢复|存储/,"backup"], [/更新|升级|下载/,"update"], [/设置|选项|配置|偏好|绑定/,"settings"],
  [/家人|人物|孩子|成员|称呼/,"who"], [/在线|状态|连接|健康/,"status"]
];
// Native selects keep keyboard, IME and OS pickers. Icons use CSS masks so event targets remain unchanged.
const iconTargets = [
  "h1,h2,h3,.u-panel>.h,.dv-sec>.t,.card-head>b,.card-head>strong,.wa-head>b,.gr-head>b",
  ".st-card>.t,.st-kpi>small,.mu-tabs button,.c-tabs button,.tm-tabs button,[role=tab],.seg button",
  ".acct-menu [data-m],.chip,.pill.ok,.pill.warn,.pill.ai,.pill.ai-soft,select"
].join(",");
const iconURLs = new Map();
function decorateConsole(root) {
  const apply = el => {
    if (el.hasAttribute("data-symbol") || el.closest(".no-icons") || el.querySelector(":scope>svg,:scope>.ico")) return;
    const select = el.tagName==="SELECT";
    const heading = el.tagName==="H1";
    const tag = el.matches(".chip");
    const text = select ? [el.getAttribute("aria-label"), el.id, el.name, el.previousElementSibling?.firstChild?.nodeValue].join(" ") :
      (el.firstChild?.textContent || "").trim().slice(0,32);
    if (!select && !heading && (!text || /^\d+$/.test(text) || /^\p{Extended_Pictographic}/u.test(text))) return;
    if (el.closest(".seg") && !el.closest("[data-ui]") && (text.length>9 || /^(开|关|是|否|跟着全局|单独设)$/.test(text))) return;
    // 一组分段选择里，每个都认得出、又互不相同时才配图标；「3 份 / 7 份」「今天 / 昨天」配了反而看不清
    const segment = el.closest(".seg:not([data-ui])");
    if (segment) {
      const keys = [...segment.querySelectorAll("button")].map((b) => iconTerms.find(([test]) => test.test(b.textContent.trim()))?.[1]);
      if (keys.includes(undefined) || new Set(keys).size < keys.length) return;
    }
    const key = heading ? page.name : tag ? "tag" : el.matches(".pill.ok")?"check":el.matches(".pill.warn")?"warn":
      el.matches(".pill.ai,.pill.ai-soft")?"llm":({ui:"settings",brand:"image",pw:"key",out:"exit"})[el.dataset.m] ||
      iconTerms.find(([test])=>test.test(text))?.[1] || (select?"list":el.matches("button")?"grid":page.name);
    if (!iconURLs.has(key)) {
      const svg = glyph(key).replace('<svg ', '<svg xmlns="http://www.w3.org/2000/svg" ').replace("currentColor","#8192aa");
      iconURLs.set(key, `url("data:image/svg+xml,${encodeURIComponent(svg)}")`);
    }
    el.dataset.symbol = key;
    el.style.setProperty("--symbol",iconURLs.get(key));
  };
  if (root.matches(iconTargets)) apply(root);
  root.querySelectorAll(iconTargets).forEach(apply);
}
const iconObserver = new MutationObserver(changes => {
  for (const change of changes) for (const node of change.addedNodes) {
    if (node.nodeType === 1 && node.isConnected && !node.matches("svg,option,path")) decorateConsole(node);
  }
});
for (const root of [$("page"),$("drawer")]) iconObserver.observe(root,{childList:true,subtree:true});
