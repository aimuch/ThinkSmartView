"use strict";
// 运行回看。只读一份有界快照，时间和设备选择在浏览器里联动，不随心跳漂移。
const renderReplay = (() => {
  const labels = { online:"设备上线", offline:"设备离线", start:"网关启动", update:"版本变更", error:"服务连接失败", ok:"服务恢复" };
  const services = { asr:"语音识别", llm:"大模型", tts:"语音合成", ext:"外部服务" };
  const stages = ["识别", "理解", "大模型", "合成"];
  const fmt = n => n == null ? "—" : n < 1000 ? n + " ms" : (n / 1000).toFixed(2) + " s";
  const pad = n => String(n).padStart(2, "0");
  function stamp(t, date = true) {
    const d = new Date(t * 1000);
    return (date ? (d.getMonth()+1) + "/" + d.getDate() + " " : "") + pad(d.getHours()) + ":" + pad(d.getMinutes());
  }
  function aggregate(hours, key) {
    if (!hours.length || !hours[0][key]) return null;
    return hours.reduce((r,h) => [r[0]+h[key][0], r[1]+h[key][1]], [0,0]);
  }
  const errors = h => Object.keys(services).reduce((n,k) => n + (h[k]?.[1] || 0), 0);
  const icons = {
    gateway:'<rect x="2" y="4" width="20" height="7" rx="2"/><rect x="2" y="13" width="20" height="7" rx="2"/><path d="M6 7.5h.5M6 16.5h.5M14 7.5h4m-4 9h4"/>',
    screen:'<rect x="2" y="4" width="20" height="14" rx="3"/><path d="M8 21h8M7 11h1m3-3v6m3-5v4m3-2h1"/>',
    asr:'<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 11a7 7 0 0 0 14 0m-7 7v4"/>',
    llm:'<path d="M10 4c1 7 2 8 9 9-7 1-8 2-9 9-1-7-2-8-9-9 7-1 8-2 9-9Zm9-2v6m-3-3h6"/>',
    tts:'<path d="M3 9h4l5-5v16l-5-5H3Zm13-1a6 6 0 0 1 0 8m3-11a10 10 0 0 1 0 14"/>',
    ext:'<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
    prev:'<path d="m15 6-6 6 6 6"/>', next:'<path d="m9 6 6 6-6 6"/>',
    refresh:'<path d="M20 11a8 8 0 1 0-2 7M20 4v7h-7"/>',
    clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l4 2"/>'
  };
  const ico = key => `<svg aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round">${icons[key]}</svg>`;
  function options(items, value) {
    return items.map(([v,t]) => `<option value="${esc(v)}" ${v === value ? "selected" : ""}>${esc(t)}</option>`).join("");
  }
  function branch(n, reverse) {
    if (!n) return "";
    const paths = Array.from({length:n}, (_,i) => {
      const y = (i + .5) * 100 / n;
      return `<path d="M0 ${y} H18 C60 ${y} 40 50 82 50 H100" vector-effect="non-scaling-stroke"/>`;
    }).join("");
    return `<svg class="rp-wire" aria-hidden="true" viewBox="0 0 100 100" preserveAspectRatio="none">${reverse ? '<g transform="translate(100 0) scale(-1 1)">' + paths + '</g>' : paths}</svg>`;
  }

  return async function renderReplay(root) {
    const ticket = page.ticket;
    let data, turns, bins, cursor = 0, span = 24, focus = "", mode = "all", selected = null, limit = 8;
    let service = "", frame = 0, loading = false;
    const current = () => page.name === "replay" && page.ticket === ticket;
    const name = k => data.devices[k]?.name || "来源未确认";
    const hour = t => Math.floor(t / 3600) * 3600;
    const deviceEntry = /^device-([a-f0-9]{16})(?:\/(\d+))?$/.exec(hashTab() || "");
    const entry = +(deviceEntry?.[2] || hashTab()) || 0;
    root.innerHTML = `<div class="rp">
      <div class="page-head"><div><h1>运行回看</h1><p class="sub" id="rp-stamp">正在读取网关记录…</p></div>
        <div class="rp-controls"><select id="rp-focus" aria-label="聚焦设备"><option value="">全部设备</option></select>
        <button class="btn" id="rp-refresh" aria-label="刷新记录" title="刷新记录">${ico("refresh")}</button></div></div>
      <div role="status" id="rp-message"></div>
      <section class="card rp-time" hidden>
        <div class="rp-head"><h2>${ico("clock")}时间机器</h2>
          <div class="rp-switch"><button data-span="24">24 小时</button><button data-span="168">7 天</button></div>
          <button class="rp-reset" id="rp-all">全部时段</button></div>
        <div class="rp-chart"><div id="rp-bars" aria-hidden="true"></div><span id="rp-hint" hidden></span><input id="rp-range" type="range" min="0" aria-label="回看小时"></div>
        <div id="rp-axis"></div>
        <div class="rp-foot"><button id="rp-prev" aria-label="上一小时">${ico("prev")}</button>
          <output id="rp-hour" for="rp-range"></output><button id="rp-next" aria-label="下一小时">${ico("next")}</button>
          <span class="rp-key"><i></i>响应样本</span><button id="rp-issue" title="跳到上一个有服务失败或离线记录的时段"></button></div>
      </section>
      <div id="rp-body"></div>
    </div>`;
    const range = $("rp-range");
    async function refresh(initial) {
      if (loading || !current()) return;
      loading = true;
      $("rp-refresh").disabled = true;
      try {
        const response = await api("replay");
        if (!current()) return;
        if (!response.hours?.length || !response.devices || !Array.isArray(response.turns)) throw Error("没有可用的运行记录");
        data = response;
        turns = data.turns.map(([t,device,...parts],id) => {
          const tool = parts.pop(), total = parts.reduce((a,b) => a + (b || 0),0);
          return {t, device, parts, total, tool, id};
        }).reverse().sort((a,b) => b.t-a.t);
        selected = null;
        if (initial && entry) { cursor = hour(entry); if (cursor < data.hours.at(-24)?.t) span = 168; }
        if (initial && deviceEntry) focus = deviceEntry[1];
        if (!data.devices[focus]) focus = "";
        $("rp-focus").innerHTML = options([["","全部设备"],...Object.entries(data.devices).map(([k,v]) => [k,v.name])], focus);
        $("rp-stamp").textContent = "记录截至 " + stamp(data.now) + " · 按本地时间显示" + (data.capped ? " · 仅保留最近 2,000 条响应" : "");
        $("rp-message").textContent = data.billing ? "" : "暂时无法读取大模型调用统计，其他记录仍可查看。";
        root.querySelector(".rp-time").hidden = false;
        prepare();
      } catch (e) {
        if (current()) $("rp-message").textContent = (data ? "暂时保留上次结果。" : "读取失败。") + e.message;
        if (current() && !data) $("rp-stamp").textContent = "请刷新重试";
      } finally {
        loading = false;
        if (current()) $("rp-refresh").disabled = false;
      }
    }
    // The transparent range keeps native keyboard and touch handling. Hover only previews.
    function hint(i) {
      const h = bins[i], tip = $("rp-hint");
      if (!h) return;
      tip.hidden = false;
      tip.textContent = stamp(h.t) + " · " + h.samples + " 条响应" + (h.issue ? " · 有异常" : "");
      tip.style.left = "clamp(88px," + ((i + .5) * 100 / bins.length) + "%,calc(100% - 88px))";
    }
    range.onpointermove = e => {
      const box = range.getBoundingClientRect();
      hint(Math.max(0,Math.min(bins.length-1,Math.floor((e.clientX-box.left) * bins.length / box.width))));
    };
    range.onpointerleave = range.onpointercancel = range.onblur = () => { $("rp-hint").hidden = true; };
    range.onpointerup = e => { if (e.pointerType !== "mouse") $("rp-hint").hidden = true; };
    function prepare() {
      $("rp-hint").hidden = true;
      bins = data.hours.slice(-span);
      if (cursor && !bins.some(h => h.t === cursor)) {
        cursor = 0;
        history.replaceState(null,"","#replay");
        $("rp-message").textContent = "所选时间已超出记录范围，已显示全部时段。";
      }
      const counts = new Map(), marked = new Set(data.events.filter(e=>e.kind==="offline" || e.kind==="error").map(e=>hour(e.t)));
      for (const r of turns) if (!focus || r.device === focus) counts.set(hour(r.t), (counts.get(hour(r.t)) || 0) + 1);
      const peak = Math.max(1, ...bins.map(h => counts.get(h.t) || 0));
      for (const h of bins) h.issue = !!errors(h) || marked.has(h.t);
      $("rp-bars").innerHTML = bins.map(h => {
        const n = h.samples = counts.get(h.t) || 0;
        return `<i class="${(h.issue ? "issue " : "") + (!n ? "empty" : "")}" style="--level:${n ? 12 + n / peak * 86 : 0}%"></i>`;
      }).join("");
      range.max = bins.length-1;
      range.parentElement.style.setProperty("--step",100/bins.length + "%");
      $("rp-axis").innerHTML = [0,.25,.5,.75,1].map(v => {
        const ts = stamp(bins[Math.round(v*(bins.length-1))].t);
        return `<span>${ts.split(" ")[span===24?1:0]}</span>`;
      }).join("");
      root.querySelectorAll("[data-span]").forEach(b=>b.setAttribute("aria-pressed", +b.dataset.span===span));
      draw();
    }
    function choose(t) {
      cursor=t; selected=null; limit=8;
      history.replaceState(null,"", "#replay" + (cursor ? "/"+cursor : ""));
      draw();
    }
    range.oninput = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(()=>{ if(current() && bins[+range.value].t !== cursor) choose(bins[+range.value].t); });
    };
    range.onclick = () => { if(!cursor || cursor!==bins[+range.value].t) choose(bins[+range.value].t); };
    $("rp-all").onclick = () => choose(0);
    $("rp-prev").onclick = () => choose(bins[cursor ? Math.max(0,+range.value-1) : bins.length-1].t);
    $("rp-next").onclick = () => choose(bins[Math.min(bins.length-1,+range.value+1)].t);
    $("rp-issue").onclick = () => {
      const problems = bins.filter(h=>h.issue);
      choose((problems.filter(h=>h.t<cursor).at(-1) || problems.at(-1)).t);
    };
    $("rp-focus").onchange = e => {focus=e.target.value; selected=null; limit=8; prepare();};
    $("rp-refresh").onclick = () => refresh(false);
    root.querySelectorAll("[data-span]").forEach(b=> b.onclick=()=>{
      span=+b.dataset.span; cursor=0; selected=null; limit=8; history.replaceState(null,"","#replay"); prepare();
    });
    function topology(slice, all) {
      const stats = new Map();
      for (const h of slice) for (const k of h.seen) stats.set(k, stats.get(k)||0);
      for (const r of all) if (r.device) stats.set(r.device, (stats.get(r.device)||0)+1);
      const ids = Object.keys(data.devices).sort((a,b)=>(stats.get(b)??-1) - (stats.get(a)??-1));
      const visible = focus ? [focus] : ids.slice(0,4);
      const devices = visible.map(k => {
        const d = data.devices[k], n = stats.get(k), active = d.state==="talking" || d.state==="idle";
        const info = cursor ? (n!=null ? "有记录" : "无记录") :
          ({talking:"对话中", idle:"待机", offline:"离线", unknown:"未确认"}[d.state] || "未确认");
        return `<button class="rp-node" data-device="${esc(k)}" aria-pressed="${focus===k}" title="${esc(d.name)}">
          ${ico("screen")}<span><b>${esc(d.name)}</b><small><i class="rp-dot ${(cursor?n!=null:active)?"on":""}"></i>${info} · ${n||0} 条响应</small></span></button>`;
      }).join("");
      const counters = Object.keys(services).map(k => {
        const v = aggregate(slice,k), bad = v?.[1] || 0, n = v ? v[0]+bad : null;
        return `<button class="rp-node rp-service" data-service="${k}" aria-pressed="${service===k}">
          ${ico(k)}<span><b>${services[k]}</b><small class="${bad ? "rp-error":""}">${n==null?"统计不可用":bad?bad+" 次失败":n?n+" 次成功":"无调用"}</small></span></button>`;
      }).join("");
      const v = service ? aggregate(slice, service) : null;
      const links = {asr:"asr",llm:"llm",tts:"tts",ext:"how"};
      const detail = service ? `<strong>${services[service]}</strong> ${v?"成功 "+v[0]+" 次 · 失败 "+v[1]+" 次":"统计不可用"}
        <a href="#${links[service]}">${service==="ext"?"工作原理":"检查设置"} ›</a>` :
        focus ? `<strong>${esc(name(focus))}</strong> ${data.devices[focus].version ? "当前版本 "+esc(data.devices[focus].version) : "版本未知"} · 服务统计为全网关合计` :
        (ids.length>4?"显示前 4 台，可用顶部菜单聚焦其他设备":"选择设备聚焦响应，选择服务查看调用结果");
      return `<section class="card rp-top"><div class="rp-head"><h2>服务拓扑</h2>
          <span>${cursor?"该小时的活动记录":"设备当前状态"} · 网关调用汇总</span>
          ${focus?'<button class="rp-reset" data-device="">取消聚焦</button>':""}</div>
        <div class="rp-map"><div class="rp-stack" style="--count:${visible.length||1}">${devices||'<span class="rp-blank">暂无设备</span>'}</div>
          ${branch(visible.length||1,false)}
          <div class="rp-hub">${ico("gateway")}<b>小麦网关</b><small>${slice.reduce((n,h)=>n+errors(h),0)} 次失败</small></div>
          ${branch(4,true)}<div class="rp-stack" style="--count:4">${counters}</div></div>
        <footer>${detail}</footer></section>`;
    }

    function eventsHtml() {
      const evs = data.events.filter(e=>e.t>=bins[0].t && (!cursor||hour(e.t)===cursor) && (!focus || !e.device || e.device===focus))
        .sort((a,b)=>b.t-a.t);
      return `<section class="card rp-events"><div class="rp-head"><h2>事件记录</h2><span>${evs.length} 条</span></div>
        <div class="rp-log">${evs.map(e=>`<button data-time="${hour(e.t)}"><i class="rp-dot ${["error","offline"].includes(e.kind)?"bad":e.kind==="update"?"blue":"on"}"></i>
          <span><b>${esc(labels[e.kind])}</b><small>${e.device?esc(name(e.device)):"网关"}</small></span><time>${stamp(e.t,!cursor)}</time></button>`).join("")||
          '<p class="rp-blank">这个时段没有事件</p>'}</div></section>`;
    }

    function waterfall(rows) {
      const times = rows.map(r=>r.total).sort((a,b)=>a-b);
      const med = times.length ? (times[(times.length-1)>>1]+times[times.length>>1])/2 : null;
      const p90 = times[Math.floor(times.length*.9)];
      const list = rows.filter(r=>mode==="local"?r.parts[2]==null:mode==="tool"?r.tool:mode==="slow"?r.total>=p90:true);
      if (mode==="slow") list.sort((a,b)=>b.total-a.total);
      const shown=list.slice(0,limit), peak=Math.max(1,...shown.map(r=>r.total));
      const parts = r => r.parts.map((v,i)=> v ? `<i class="seg${i}" style="width:${100*v/peak}%" title="${stages[i]} ${fmt(v)}"></i>` : "").join("");
      const detail = r => {
        const slowest=r.parts.indexOf(Math.max(...r.parts));
        return `<div class="rp-detail"><strong>${esc(name(r.device))} · ${stamp(r.t)}:${pad(r.t%60)}</strong>
          <span>${r.tool?"调用工具":r.parts[2]==null?"本地口令":"模型响应"} · ${stages[slowest]}耗时最长</span><div>
          ${r.parts.map((v,i)=>`<span><i class="seg${i}"></i>${stages[i]} <b>${v==null?"未调用":fmt(v)}</b></span>`).join("")}</div>
          <button data-time="${hour(r.t)}">查看所在小时</button> <a href="#how">了解处理流程 ›</a></div>`;
      };
      return `<section class="card rp-flow"><div class="rp-head"><h2>响应流水线</h2>
          <span>说完到首段语音 · ${rows.length} 条${times.length?" · 中位数 "+fmt(Math.round(med))+" · P90 "+fmt(p90):""}</span>
          <select id="rp-mode" aria-label="筛选响应">${options([["all","全部响应"],["slow","最慢 10%"],["tool","调用工具"],["local","本地口令"]],mode)}</select></div>
        <div class="rp-legend">${stages.map((s,i)=>`<span><i class="seg${i}"></i>${s}</span>`).join("")}<small>${shown.length?"统一刻度 · "+fmt(peak):""}</small></div>
        ${shown.map(r=>`<button class="rp-turn" aria-expanded="${selected===r.id}" data-turn="${r.id}">
          <time>${stamp(r.t,!cursor)}${cursor?":"+pad(r.t%60):""}</time><span>${esc(name(r.device))}</span>
          <span class="rp-track">${parts(r)}</span><b>${fmt(r.total)}</b>${ico("next")}</button>
          ${selected===r.id?detail(r):""}`).join("") || '<p class="rp-blank">没有符合条件的响应样本</p>'}
        ${shown.length<list.length?`<button class="rp-more" id="rp-more">再显示 ${Math.min(20,list.length-shown.length)} 条</button>`:""}
        <footer>只记录已发出语音的响应。缺少完整分段的口令耗时计入理解，未记录对话内容。</footer></section>`;
    }

    function draw() {
      const i = cursor ? bins.findIndex(h=>h.t===cursor) : bins.length-1;
      const slice = cursor ? [bins[i]] : bins;
      const message = cursor ? stamp(cursor)+" – "+stamp(Math.min(data.now, cursor+3600),false) :
                         span===24?"最近 24 小时":"最近 7 天";
      $("rp-hour").textContent = message;
      range.value=i;
      range.setAttribute("aria-valuetext",message);
      $("rp-prev").disabled=i===0;
      $("rp-next").disabled=i===bins.length-1;
      $("rp-all").disabled=!cursor;
      const n=bins.filter(h=>h.issue).length;
      $("rp-issue").disabled=!n;
      $("rp-issue").textContent=n ? "定位异常 · "+n+" 个时段" : "无异常记录";
      const bars=$("rp-bars");
      bars.querySelector(".chosen")?.classList.remove("chosen");
      if (cursor) bars.children[i].classList.add("chosen");
      range.classList.toggle("rp-pinned",!!cursor);
      const all = turns.filter(r=>r.t>=slice[0].t && (!cursor||hour(r.t)===cursor));
      const rows = focus ? all.filter(r=>r.device===focus) : all;
      const body = $("rp-body");
      const active = body.contains(document.activeElement) ? document.activeElement : null;
      const keep = active && ["device","service","turn","time"].find(k=>k in active.dataset);
      const scroll = body.querySelector(".rp-log")?.scrollTop;
      body.innerHTML = `<div class="rp-split">${topology(slice,all)}${eventsHtml()}</div>${waterfall(rows)}`;
      if (scroll && active?.closest(".rp-log")) body.querySelector(".rp-log").scrollTop = scroll;
      if (keep) body.querySelector(`[data-${keep}="${CSS.escape(active.dataset[keep])}"]`)?.focus({preventScroll:true});
      else if (active?.id) $(active.id)?.focus({preventScroll:true});
    }
    $("rp-body").onchange = e => {
      if (e.target.id==="rp-mode") { mode=e.target.value; limit=8; selected=null; draw(); }
    };
    $("rp-body").onclick = e => {
      const b=e.target.closest("button");
      if (!b) return;
      const d=b.dataset;
      if ("device" in d) {
        focus=focus===d.device?"":d.device; service=""; selected=null; limit=8;
        $("rp-focus").value=focus; prepare();
      } else if (d.service) { service=service===d.service?"":d.service; draw(); }
      else if (d.time) choose(+d.time);
      else if (d.turn) { selected=selected===+d.turn?null:+d.turn; draw(); }
      else if (b.id==="rp-more") {limit+=20; draw();}
    };
    page.tab = v => { if (bins) choose(bins.some(h=>h.t===+v)?+v:0); };
    await refresh(true);
  };
})();
