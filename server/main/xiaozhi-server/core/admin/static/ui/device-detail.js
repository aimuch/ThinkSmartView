"use strict";
// Display only the selected screen. Never embed raw device strings as markup.

// 音量和亮度（想法来自 fubin0478/thinksmart-view 后台的即时滑块）：一块常驻的节点，详情面板重画时挪回 #fm-live-slot，
// 拖着的时候面板不重画（busy）。读 device-live 时网关让设备一分钟内每秒查一次，拖完一秒内生效。
function fleetLive(alive) {
  const el=document.createElement("section");
  el.className="fm-live";
  el.innerHTML=`<div class="fm-heading">${glyph("volume")}音量和亮度<small></small></div>
    ${[["volume","音量","volume"],["brightness","亮度","sun"]].map(([k,label,icon])=>`<label class="fl-row">
      <span>${glyph(icon)}${label}</span><input type="range" min="0" max="100" step="1" data-k="${k}" aria-label="${label}" disabled><output>—</output></label>`).join("")}`;
  const note=el.querySelector("small"), inputs=[...el.querySelectorAll("input")];
  let device=null, data={}, dragging=false, sentAt=0, pend={}, timer=null, poller=null;
  const paint=()=>{
    const ok=data.supported && data.online;
    note.textContent=!device?"":!data.supported?"需客户端 0.1.744 以上":!data.online?"设备离线":data.dark?"屏幕熄着：亮屏后用这个亮度":"拖动后一秒内生效";
    for(const i of inputs){
      i.disabled=!ok;
      if(dragging || Date.now()-sentAt<2500) continue;       // 刚拖完：等设备报上新的值，不跳回去
      const v=data[i.dataset.k];
      if(Number.isFinite(v)) i.value=v;
      i.nextElementSibling.textContent=Number.isFinite(v)?v:"—";
    }
  };
  const send=()=>{
    timer=null;
    if(!device || !Object.keys(pend).length) return;
    const body={device,...pend}; pend={}; sentAt=Date.now();
    api("device-live",body).catch(err=>toast(err.message,true));
  };
  async function read(){
    if(!device || !alive()) { clearInterval(poller); poller=null; return; }
    try { const r=await api("device-live?device="+encodeURIComponent(device),undefined,true); if(r && r.ok) data=r; }
    catch { data={}; }
    paint();
  }
  for(const i of inputs){
    i.addEventListener("pointerdown",()=>{dragging=true;});
    for(const ev of ["pointerup","pointercancel","blur"]) i.addEventListener(ev,()=>{dragging=false;});
    i.addEventListener("input",()=>{
      i.nextElementSibling.textContent=i.value;
      pend[i.dataset.k]=+i.value; sentAt=Date.now();
      if(!timer) timer=setTimeout(send,200);                 // 拖动中每 0.2 秒送一次
    });
    i.addEventListener("change",()=>{dragging=false; clearTimeout(timer); send();});
  }
  return {el, busy:()=>dragging,
    show(id){
      if(id!==device){ device=id; data={}; paint(); read(); }
      if(!poller) poller=setInterval(read,3000);              // 开着就一直盯着：设备保持每秒查
    }};
}
function fleetDetail(x,h,d,connected,sending,shooting) {
  const id=x.device_id, offline=x.state==="offline" || !connected;
  const job=x.job, pending=activeJob(job), unavailable=offline || !x.ready || pending || sending;
  const stale=offline || (h.at && Date.now()/1000-h.at>180);
  const model=x.model ? d.options.models.find(m=>m.entry===x.model)?.label||x.model : x.remembered_label||d.global.model;
  const v=x.tts, engine=v && d.options.tts.find(t=>t.entry===v.entry);
  const voice=v ? engine?.voices.find(y=>y.value===v.voice)?.name||v.voice : d.global.voice;
  const persona=x.prompt ? d.options.personas.find(p=>p.text===x.prompt)?.label||"自定义" : "跟随全局";
  const plugins=x.plugins ? pdCount(x.plugins) : `跟随全局 · ${d.global.plugins.length} 个`;
  const errors=(h.errors||[]).slice().reverse(), restarts=Object.entries(h.restarts||{}).filter(([,n])=>n);
  const metric=(k,label,n,unit,bad,warn)=>{
    const value=Number.isFinite(n);
    return `<div class="fm-metric"><span>${glyph(k)}${label}</span><strong>${value?n+unit:"—"}</strong>
      <div><i style="width:${value?Math.min(100,Math.max(0,n)):0}%;background:var(--${n>=bad?"err":n>=warn?"warn":"accent"})"></i></div></div>`;
  };
  const line=(k,v)=>`<dt>${k}</dt><dd>${esc(v||"—")}</dd>`;
  const wifi=h.wifi?[h.wifi.ssid,h.wifi.signal!=null?h.wifi.signal+" dBm":null].filter(Boolean).join(" · "):"";
  const screen = ({"main/home":"首页","main/plan":"日程","main/tools":"工具","main/smart":"家居","main/welcome":"欢迎页",
    "main/chat":"聊天","main/convo":"对话","settings/system":"系统设置",standby:"待机屏",perf:"设备性能",
    settings:"设置",callView:"通话",ring:"响铃",doorView:"门口画面",slides:"相册"})[h.view?.view] || h.view?.view;
  const button=(key,label,icon,blocked)=>`<button class="btn" data-act="${key}" ${blocked?"disabled":""}>${glyph(icon||key)}${label}</button>`;
  const shot=h.screenshot_at ? `<a target="_blank" rel="noopener" href="/admin/api/device-health/screenshot/${encodeURIComponent(id)}?t=${Number(h.screenshot_at)}">
      <img loading="lazy" alt="${esc(displayName(x))}最近的截图" src="/admin/api/device-health/screenshot/${encodeURIComponent(id)}?t=${Number(h.screenshot_at)}"></a>`:"";
  const note=offline?"设备离线或心跳不可用，远程操作已暂停。":!x.ready?"需客户端 0.1.743 及本机网关隧道。":x.state==="talking"?"对话结束后可执行电源操作。":"";
  return `<div class="fm-title"><i>${glyph("monitor")}</i><div><b>${esc(displayName(x))}</b><code>${esc(id)}</code></div>
    ${button("settings","配置","settings",false)}</div>
    <div class="fm-actions">${button("locate","识别设备","locate",unavailable)}
      ${button("shot",shooting||h.pending?"截图中…":"截屏","camera",offline||shooting||h.pending)}
      ${updateTarget(x)
        ? `<button class="btn primary" data-act="install" title="${esc(updateTarget(x))}" ${unavailable||x.state==="talking"?"disabled":""}>${glyph("update")}更新到 ${esc(x.update.client||x.update.system)}</button>`
        : button("check","检查更新","update",unavailable)}</div>
    <div id="fm-live-slot"></div>
    ${job?`<div role="status" class="fm-result ${["failed","expired","unknown"].includes(job.state)?"bad":pending?"wait":"ok"}">
      ${esc(actionLabels[job.action])} · ${esc(job.message)} <time>${fleetTime(job.at)}</time></div>`:""}
    <section><div class="fm-heading">${glyph("status")}设备健康<small>${h.waiting?"等待重启后的首次上报":h.at?(stale?"上次上报 ":"更新于 ")+fleetTime(h.at):"暂无上报"}</small></div>
      <div class="fm-meters">${metric("chip","CPU",h.cpu,"%",85,60)}${metric("server","内存",h.mem,"%",92,80)}${metric("temp","温度",h.temp,"°C",70,55)}</div>
      <dl>${line("网络",wifi)}${line("运行时间",uptime(h.uptime))}
      ${h.reply?.n?line("说完到出声",`${(h.reply.median/1000).toFixed(1)} 秒（最近 ${h.reply.n} 次的中位数）`):""}
      ${line("版本",[x.version && "客户端 "+x.version,h.system && "系统 "+h.system].filter(Boolean).join(" · "))}
      ${line("上报时界面",[screen,h.quiet?.mute?"静音":"",h.quiet?.dnd?"勿扰":"",HEALTH_STATE[h.state]].filter(Boolean).join(" · "))}</dl>
      <a class="fm-link" href="#replay${x.history_key?"/device-"+encodeURIComponent(x.history_key):""}">${glyph("replay")}${x.history_key?"回看这台设备":"查看运行记录"}${glyph("next")}</a></section>
    ${shot||h.screenshot_error?`<details id="fm-shot" ${shooting?"open":""}><summary>${glyph("camera")}最近截图 · ${fleetTime(h.screenshot_at)}</summary>
      ${h.screenshot_error?`<p class="dh-warn">${esc(h.screenshot_error.text)}</p>`:""}${shot}</details>`:""}
    <details id="fm-config"><summary>${glyph("llm")}语音与智能体</summary><dl>${line("默认模型",model)}
      ${line("音色",voice)}${line("人设",persona)}${line("插件",plugins)}</dl></details>
    <details id="fm-diagnostics"><summary>${glyph("list")}进程与诊断${errors.length?" · "+errors.length+" 条记录":""}</summary>
      <dl>${line("客户端运行",uptime(h.client_uptime))}${line("占用较高",h.top?.map(p=>p.name+" "+p.cpu+"%").join(" · "))}
      ${line("循环重启",restarts.map(([k,n])=>k+" "+n+" 次").join("、")||(h.at?"无":""))}</dl>
      ${errors.map(e=>`<p class="small">${fleetTime(e.t)} · ${esc(e.level)} · ${esc(e.name)}<br>${esc(e.msg)}</p>`).join("")}</details>
    <section class="fm-power"><div class="fm-heading">${glyph("shutdown")}电源管理</div>
      ${note?`<p class="muted small">${note}</p>`:""}
      <div>${button("reboot","重启","reboot",unavailable||x.state==="talking")}${button("shutdown","关机","shutdown",unavailable||x.state==="talking")}</div>
    </section>`;
}
