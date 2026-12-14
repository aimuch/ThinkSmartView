"use strict";
// Display only the selected screen. Never embed raw device strings as markup.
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
      ${button("check","检查更新","update",unavailable)}</div>
    ${job?`<div role="status" class="fm-result ${["failed","expired","unknown"].includes(job.state)?"bad":pending?"wait":"ok"}">
      ${esc(actionLabels[job.action])} · ${esc(job.message)} <time>${fleetTime(job.at)}</time></div>`:""}
    <section><div class="fm-heading">${glyph("status")}设备健康<small>${h.waiting?"等待重启后的首次上报":h.at?(stale?"上次上报 ":"更新于 ")+fleetTime(h.at):"暂无上报"}</small></div>
      <div class="fm-meters">${metric("chip","CPU",h.cpu,"%",85,60)}${metric("server","内存",h.mem,"%",92,80)}${metric("temp","温度",h.temp,"°C",70,55)}</div>
      <dl>${line("网络",wifi)}${line("运行时间",uptime(h.uptime))}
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
