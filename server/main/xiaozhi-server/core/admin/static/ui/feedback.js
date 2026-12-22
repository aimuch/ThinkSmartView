"use strict";
// 后台公共的反馈：提示、确认框、加载骨架。样子和交互照 shadcn/ui 的 sonner、alert-dialog、skeleton，
// 用浏览器自带的 <dialog> 和 popover 写，不引 React。
const FEEDBACK_ICONS = {
  ok: '<circle cx="12" cy="12" r="9"/><path d="m8.5 12 2.5 2.5 4.5-5"/>',
  err: '<path d="M8 3h8l5 5v8l-5 5H8l-5-5V8zM12 8v5m0 3v.1"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
};
const fbIcon = (k) => `<svg viewBox="0 0 24 24" aria-hidden="true">${FEEDBACK_ICONS[k]}</svg>`;

// 提示：最多叠三条，鼠标停在上面不消失，能点 ✕ 关。返回 { close }。
const TOAST_MAX = 3;
function toast(msg, isError, ms) { return toastShow(msg, isError ? "err" : "ok", ms || (isError ? 6000 : 3000)); }
toast.loading = (msg) => toastShow(msg, "wait", 0);
function toastShow(msg, kind, ms) {
  const box = $("toast");
  for (const old of box.children) if (old._text === msg && old._kind === kind) old._close(true);   // 同一句不叠
  const el = document.createElement("div");
  el.className = "toast " + kind; el._text = msg; el._kind = kind;
  el.setAttribute("role", kind === "err" ? "alert" : "status");
  el.innerHTML = `<i>${kind === "wait" ? '<span class="spin"></span>' : fbIcon(kind)}</i><span></span>
    <button type="button" aria-label="关闭提示">${fbIcon("close")}</button>`;
  el.querySelector("span:not(.spin)").textContent = msg;
  let timer = null, gone = false;
  const close = el._close = (now) => {
    if (gone) return;
    gone = true; clearTimeout(timer); el.classList.add("out");
    if (now === true) el.remove(); else setTimeout(() => el.remove(), 180);
  };
  const arm = () => { if (ms && !gone) { clearTimeout(timer); timer = setTimeout(close, ms); } };
  el.onpointerenter = () => clearTimeout(timer);
  el.onpointerleave = arm;
  el.querySelector("button").onclick = close;
  box.append(el);
  while (box.children.length > TOAST_MAX) box.firstElementChild._close(true);
  // 有确认框开着时，后弹的提示也要在它上面
  try { if (box.matches(":popover-open")) box.hidePopover(); box.showPopover(); } catch (e) {}
  arm();
  return { close };
}

// 确认：await ask("删掉这个分区？", { text, ok, danger }) → true / false。带 input 时是输入框，返回去掉空格的字，取消是 null。
// 危险操作先选中「取消」；要输入的先选中输入框。Esc 等于取消；点外面不关，免得误触。
let askOpen = false;
function ask(title, { text = "", ok = "确定", danger = false, input = null } = {}) {
  const none = input ? null : false;
  if (askOpen) return Promise.resolve(none);
  askOpen = true;
  const d = document.createElement("dialog");
  d.className = "ask"; d.setAttribute("role", "alertdialog");
  d.setAttribute("aria-labelledby", "ask-title"); d.setAttribute("aria-describedby", "ask-text");
  d.innerHTML = `<form method="dialog"><h2 id="ask-title"></h2><p id="ask-text"></p>
    ${input ? '<input class="in" autocomplete="off" aria-labelledby="ask-title">' : ""}
    <div class="ask-foot"><button type="button" class="btn" data-no>取消</button><button class="btn ${danger ? "danger" : "primary"}" value="yes"></button></div></form>`;
  d.querySelector("h2").textContent = title;
  d.querySelector("p").textContent = text; d.querySelector("p").hidden = !text;
  const yes = d.querySelector("[value=yes]"), field = d.querySelector("input");
  yes.textContent = ok;
  if (field) {
    field.type = input.type || "text"; field.value = input.value ?? ""; field.placeholder = input.placeholder || "";
    if (input.type === "number") { field.min = input.min ?? 1; field.step = 1; }
    const check = () => { yes.disabled = !field.value.trim() || !field.checkValidity(); };
    field.oninput = check; check();
  }
  d.querySelector("[data-no]").onclick = () => d.close();
  document.body.append(d);
  d.showModal();
  if (field) { field.focus(); field.select(); } else (danger ? d.querySelector("[data-no]") : yes).focus();
  return new Promise((resolve) => {
    d.onclose = () => {
      askOpen = false;
      const sure = d.returnValue === "yes";
      resolve(field ? (sure ? field.value.trim() : null) : sure);
      setTimeout(() => d.remove(), 200);
    };
  });
}

// 骨架：读得快（0.15 秒内）就不闪这一下
const skeletonRows = (n = 3) => `<div class="skel" role="status"><span class="sr">加载中…</span>${'<i style="height:44px"></i>'.repeat(n)}</div>`;
const skeletonPage = () => `<div class="skel" role="status"><span class="sr">加载中…</span><i style="width:180px;height:28px"></i><i style="width:min(420px,80%);height:16px;margin-bottom:12px"></i>
  <div class="skel-row">${'<i style="height:92px"></i>'.repeat(3)}</div><i style="height:220px"></i><i style="height:140px"></i></div>`;
