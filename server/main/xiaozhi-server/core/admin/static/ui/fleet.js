"use strict";
// Device selection is local to the page. Only the gateway owns action state.
let dvData = null;
const actionLabels = {locate:"识别设备", check:"检查更新", reboot:"重启", shutdown:"关机", install:"更新"};
// 设备自己检查到、可以装的新版本。只有客户端更新时就写版本号
const updateTarget = x => [x.update?.client && "客户端 "+x.update.client, x.update?.system && "系统层 "+x.update.system].filter(Boolean).join("、");
const activeJob = job => ["queued","sent","accepted"].includes(job?.state);
const displayName = x => x.name || "小麦 " + x.device_id.slice(-5);
const fleetTime = s => s ? new Date(s*1000).toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit",second:"2-digit"}) : "—";
function uptime(s) {
  if (s == null) return "—";
  const h = Math.floor(s/3600), m = Math.floor(s%3600/60);
  return h>=24 ? `${Math.floor(h/24)} 天 ${h%24} 小时` : h ? `${h} 小时 ${m} 分` : `${m} 分钟`;
}
async function confirmPower(x, action, current) {
  const d = document.createElement("dialog"), reboot = action==="reboot", label=actionLabels[action], install=action==="install", target=updateTarget(x);
  d.className="power-dialog"+(install?" go":"");
  d.setAttribute("aria-labelledby","power-heading");
  d.innerHTML=`<div class="power-symbol">${glyph(install?"update":action)}</div>
    <h2 id="power-heading">${label}「${esc(displayName(x))}」？</h2><code>${esc(x.device_id)}</code>
    <p>${install?`装上${esc(target)}。设备会重启客户端，几分钟内不能对话；自检没过会自动退回原来的版本。`:reboot?"整机会短暂离线，重新开机后会自动连接网关。":"关机后无法从后台开机。需要在设备旁断开电源，等 30 秒再接通。"}</p>
    <div class="muted small">对话、播放、响铃、通话或更新中会拒绝执行。</div>
    <form method="dialog"><button type="button" class="btn" autofocus>取消</button>
    <button class="btn" value="yes" disabled>确认${label}</button></form>`;
  const ok=d.querySelector("[value=yes]");
  const closed = new Promise(resolve => d.onclose=()=>resolve(d.returnValue==="yes"));
  const close=()=>d.close();
  d.querySelector("[autofocus]").onclick=close;
  document.body.append(d);
  window.addEventListener("hashchange",close);
  d.showModal();
  let timer, unlock;
  try {
    const r=await api("device-actions",{device:x.device_id,action,prepare:true});
    if(!current() || !d.open) return null;
    unlock=setTimeout(()=>{ ok.disabled=false; },450);
    timer=setTimeout(()=>{ close(); toast("本次确认已超时，请重新选择操作"); }, r.expires*1000);
    return await closed && current() ? r.token : null;
  } finally {
    clearTimeout(timer); clearTimeout(unlock);
    window.removeEventListener("hashchange",close);
    if(d.open) close();
    d.remove();
  }
}

async function renderDeviceSettings(root) {
  const ticket=page.ticket;
  const [settings, health, live] = await Promise.all([
    api("device-settings"), api("device-health").catch(()=>null), api("device-actions").catch(()=>null)
  ]);
  if(page.name!=="devices" || page.ticket!==ticket) return;
  dvData=settings;
  const rows=settings.devices, byId=new Map(rows.map(x=>[x.device_id,x]));
  let selected=byId.has(root.dataset.device) ? root.dataset.device : rows[0]?.device_id;
  let mode="all", query="", tab="fleet", sending=false, updating=false, tick=0, revision=0;
  let stats = new Map(), snapshots = new Set(), healthy=false, reachable=false, activity;
  const current=()=>page.name==="devices" && ticket===page.ticket && dvData===settings;
  const title=x=>esc(displayName(x));
  // A new OS heartbeat can precede its first health report by a minute.
  const healthFor=x=>{
    const h=stats.get(x.device_id)||{};
    if(x.restarted && (!h.at || h.at<x.restarted)) return {waiting:true,pending:h.pending};
    return h;
  };
  const issues=x=>{
    const h=healthFor(x);
    return x.state==="offline" || (!h.waiting && x.trouble) || h.temp>=70 || h.mem>=92 || h.cpu>=85 ||
      h.errors?.some(e=>["error","critical"].includes(e.level) && Date.now()/1000-e.t<3600) ||
      ["failed","expired","unknown"].includes(x.job?.state);
  };
  function merge(ctl,health) {
    if(health!==undefined) {
      healthy=!!health?.devices;
      if(healthy) {
        stats=new Map(health.devices.map(r=>[r.device_id,r]));
        activity=health.activity;
      }
    }
    reachable=!!ctl?.devices;
    const latest=new Map((ctl?.devices||[]).map(r=>[r.device_id,r]));
    setOnline(reachable ? {now:ctl.now, seen:ctl.devices.map(v=>({...v,name:byId.get(v.device_id)?.name}))} : null);
    for(const x of rows) {
      const item=latest.get(x.device_id);
      if(item) Object.assign(x,item,{version:item.version||x.version});
      else { x.ready=false; if(reachable) x.state="offline"; }
    }
  }
  merge(live,health);
  root.innerHTML=`<div class="fleet">
    <div class="page-head"><div><h1>设备管理</h1><p id="fm-summary" class="sub"></p></div>
    <div class="fm-tools"><a class="btn" href="#replay">${glyph("replay")}运行回看</a>
    <button class="btn" id="fm-refresh" aria-label="刷新设备" title="刷新设备">${glyph("refresh")}</button></div></div>
    <div class="fm-tabs">${[["fleet","devices","设备列表"],["wake","asr","就近唤醒"],["greet","who","认人打招呼"]].map(([id,k,t])=>
      `<button data-view="${id}" aria-pressed="${tab===id}">${glyph(k)}${t}</button>`).join("")}</div>
    <section id="fm-fleet">
      <div class="fm-bar"><label>${glyph("search")}<input type="search" aria-label="搜索设备" placeholder="搜索名称、设备 ID 或版本" id="fm-search"></label>
      <div id="fm-modes">${[["all","全部"],["online","在线"],["offline","离线"],["issue","需关注"]].map(([k,l])=>
        `<button data-filter="${k}" aria-pressed="${mode===k}">${l} <small></small></button>`).join("")}</div></div>
      <div id="fm-notice" role="status"></div>
      <div class="fm-columns"><div class="fm-main"><div class="card fm-list">
        <div class="fm-row fm-header"><span>设备名称</span><span>状态</span><span>网关延迟</span><span>客户端</span></div>
        <div id="fm-rows"></div><div class="fm-foot" id="fm-count"></div>
      </div><section class="card fm-activity" id="fm-activity"></section></div>
      <section class="card fm-detail" id="fm-detail" aria-label="设备详情"></section></div>
    </section><section id="fm-wake" hidden></section><section id="fm-greet" hidden></section></div>`;

  const knobs=fleetLive(()=>current() && tab==="fleet");      // 音量和亮度（常驻节点，见 device-detail.js）
  const visible=x=>!query || [displayName(x),x.device_id,x.version].some(v=>v?.toLowerCase().includes(query));
  const matches=(x,k)=>k==="all" || (k==="issue" ? issues(x) : (x.state==="offline")===(k==="offline"));
  const status=x=>`<span class="fm-status ${x.state==="offline"?"off":x.state==="talking"?"talk":""}">${!reachable?"未知":({idle:"待机",talking:"对话中",offline:"离线"})[x.state]||"未知"}</span>`;
  function draw() {
    if(!current()) return;
    const filtered=rows.filter(visible), list=filtered.filter(x=>matches(x,mode));
    $("fm-summary").textContent=reachable ? `${rows.length} 台设备 · ${rows.filter(x=>x.state!=="offline").length} 台在线 · ${rows.filter(issues).length} 台需关注` : "连接状态暂不可用";
    $("fm-notice").textContent=!reachable?"连接状态不可用，远程操作已暂停。":!healthy?"健康数据暂时无法刷新。":"";
    root.querySelectorAll("[data-filter]").forEach(b=>{
      b.setAttribute("aria-pressed",mode===b.dataset.filter);
      b.querySelector("small").textContent=filtered.filter(x=>matches(x,b.dataset.filter)).length;
    });
    if(!list.some(x=>x.device_id===selected)) selected=list[0]?.device_id;
    if(selected) root.dataset.device=selected;
    const box=$("fm-rows"), focus=document.activeElement?.closest("[data-dev]")?.dataset.dev;
    const html=list.map(x=>{
      const h=healthFor(x);
      return `<button class="fm-row" data-dev="${esc(x.device_id)}" aria-pressed="${selected===x.device_id}">
        <span class="fm-name"><i>${glyph("monitor")}</i><span><b>${title(x)}</b><small>${esc(x.device_id)}</small></span></span>
        ${status(x)}<span class="fm-ping">${x.state==="offline" || h.hub_ms==null?"—":esc(h.hub_ms)+" ms"}</span>
        <span>${esc(x.version||"—")}${updateTarget(x) && x.state!=="offline"?`<em title="可以装 ${esc(updateTarget(x))}">可更新</em>`:""}</span>${glyph("next")}</button>`;
    }).join("") || `<p class="muted">${rows.length?"没有匹配的设备":"设备首次连接后会显示在这里"}</p>`;
    if(box._last!==html) {
      box._last=html; box.innerHTML=html;
      if(focus) box.querySelector(`[data-dev="${CSS.escape(focus)}"]`)?.focus({preventScroll:true});
    }
    $("fm-count").textContent=`显示 ${list.length} / ${rows.length} 台`;
    const graph=$("fm-activity");
    graph.hidden=!activity || !list.length;
    if(!graph.hidden) {
      const timeline=activityHtml(list,activity);
      if(graph._last!==timeline) {graph.innerHTML=timeline;graph._last=timeline;}
    }
    const x=byId.get(selected), detail=$("fm-detail");
    detail.hidden=!x;
    if(!x) return;
    const h=healthFor(x);
    const content=fleetDetail(x,h,settings,reachable,sending,snapshots.has(selected));
    if(content!==detail._last && !knobs.busy()) {
      const same=detail.dataset.device===selected;
      const open=same ? [...detail.querySelectorAll("details[open]")].map(n=>n.id) : [];
      const focused=detail.contains(document.activeElement) && document.activeElement.dataset.act;
      detail._last=content; detail.dataset.device=selected; detail.innerHTML=content;
      for(const id of open) if($(id)) $(id).open=true;
      $("fm-live-slot")?.replaceWith(knobs.el);
      if(focused && same) detail.querySelector(`[data-act="${focused}"]`)?.focus({preventScroll:true});
    }
    knobs.show(selected);
  }
  async function refresh(full=false) {
    if(!current() || updating || sending) return;
    updating=true;
    const id=revision;
    const [ctl,h]=await Promise.all([api("device-actions",undefined,true).catch(()=>null),
      full?api("device-health",undefined,true).catch(()=>null):undefined]);
    updating=false;
    if(!current() || revision!==id) return;
    merge(ctl,h); draw();
  }
  $("fm-refresh").onclick=e=>busy(e.currentTarget,async ()=>{
    try {
      const data=await api("device-settings");
      if(!current()) return;
      Object.assign(settings,data,{devices:rows});
      rows.splice(0,rows.length,...data.devices);
      byId.clear();
      for(const item of rows) byId.set(item.device_id,item);
      await refresh(true);
    } catch(err) { if(current()) toast(err.message,true); }
  });
  $("fm-search").oninput=e=>{ query=e.target.value.trim().toLowerCase(); draw(); };
  $("fm-modes").onclick=e=>{
    const b=e.target.closest("[data-filter]");
    if(b) {mode=b.dataset.filter;draw();}
  };
  $("fm-rows").onclick=e=>{
    const b=e.target.closest("[data-dev]");
    if(!b) return;
    selected=b.dataset.dev; draw();
    if($("fm-fleet").clientWidth<790) $("fm-detail").scrollIntoView({block:"nearest"});
  };
  root.querySelector(".fm-tabs").onclick=async e=>{
    const b=e.target.closest("[data-view]");
    if(!b || b.dataset.view===tab) return;
    tab=b.dataset.view;
    for(const t of root.querySelectorAll("[data-view]")){
      const on=t===b, pane=$("fm-"+t.dataset.view);
      pane.hidden=!on;
      t.setAttribute("aria-pressed",on);
    }
    $("fm-refresh").hidden=tab!=="fleet";
    const pane=$("fm-"+tab);
    if(tab==="fleet") return refresh(true);
    if(pane.childElementCount) return;
    pane.innerHTML=skeletonRows(4);
    try {
      await (tab==="wake"?renderWakeArbiter:renderGreetings)(pane);
      if(!pane.querySelector(".card")) throw Error();
      pane.querySelector(":scope>.skel")?.remove();
    } catch { pane.innerHTML='<p class="muted">读取失败，请刷新页面后重试。</p>'; }
  };
  $("fm-detail").onclick=async e=>{
    const b=e.target.closest("[data-act]"), x=byId.get(selected);
    if(!b || b.disabled || !x || sending) return;
    const action=b.dataset.act, device=x.device_id;
    if(action==="settings") return openDeviceDrawer(device,root);
    if(action==="shot") {
      snapshots.add(device); draw();
      try {
        const before=stats.get(device)?.screenshot_at;
        await api("device-health/screenshot",{device});
        for(let i=0;i<20 && current();i++){
          await new Promise(r=>setTimeout(r,1500));
          if(!current()) break;
          await refresh(true);
          const h=stats.get(device);
          if(h?.screenshot_at!==before || (h?.screenshot_error && !h.pending)) break;
        }
      } catch(err) {toast(err.message,true);}
      finally {snapshots.delete(device);draw();}
      return;
    }
    if(!Object.hasOwn(actionLabels,action)) return;
    sending=true; revision++;
    try {
      const body={device,action};
      if(["reboot","shutdown","install"].includes(action)) {
        body.token=await confirmPower(x,action,()=>current() && selected===device && tab==="fleet");
        if(!body.token) return;
      }
      const result=await api("device-actions",body);
      if(!current()) return;
      x.job=result.job;
      tick=0;
    } catch(err) { if(current()) toast(err.message,true); }
    finally { sending=false;draw(); }
  };
  draw();
  clearInterval(page.timer);
  page.timer=setInterval(()=>{
    if(!current() || document.hidden) return;
    tick++;
    const waiting=tick%6===0 && rows.some(x=>healthFor(x).waiting);
    if(tick%3===0 || rows.some(x=>activeJob(x.job))) refresh((waiting || tick%30===0) && tab==="fleet");
  },2000);
}

function activityHtml(rows,{start,seen}) {
  const hour=i=>new Date((start+i*3600)*1000).getHours().toString().padStart(2,"0")+":00";
  return `<div class="fm-heading">${glyph("history")}连接记录<small>最近 24 小时</small></div>
    ${rows.map(x=>{
      const times=seen[x.device_id]||[];
      return `<div class="fm-history"><b>${esc(displayName(x))}</b><div>${Array.from({length:24},(_,i)=>{
        const t=start+i*3600, label=esc(displayName(x))+" · "+hour(i)+(times.includes(i)?" 有活动":" 无记录");
        return `<a class="${times.includes(i)?"seen":""}" href="#replay/${x.history_key?"device-"+encodeURIComponent(x.history_key)+"/":""}${t}"
          aria-label="${label}" title="${label}"></a>`;
      }).join("")}</div></div>`;
    }).join("")}
    <div class="fm-axis"><span>${hour(0)}</span><span>${hour(8)}</span><span>${hour(16)}</span><span>现在</span></div>
    <footer><i></i>有活动<i></i>无记录<span>选择小时回看</span></footer>`;
}
