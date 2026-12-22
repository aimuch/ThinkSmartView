"use strict";
// ---------- [xiaozhi-hub] 媒体（设计画布第 58、60 块，core/agent/media.py）：Navidrome、Jellyfin、本机文件夹，按用途分区 ----------
async function renderMedia(root) {
  let d = await api("media");
  const hm = (t) => new Date(t * 1000).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  const ms = (v) => (v == null ? "" : v < 1000 ? `${v} 毫秒` : `${(v / 1000).toFixed(1)} 秒`);
  const dur = (s) => (s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "");
  const TYPE_NAME = { folder: "文件夹", playlist: "歌单", album: "专辑", artist: "歌手", item: "单个" };
  const SRC = { n: ["navidrome", "Navidrome", "音频"], j: ["jellyfin", "Jellyfin", "视频和音频"], e: ["emby", "Emby", "视频和音频"], f: ["fnvideos", "飞牛影视", "视频"], s: ["smb", "SMB 共享", "音频"], q: ["qq", "QQ 音乐", "音频"], l: ["local", "网关本机文件夹", "音频和视频"] };
  const nav = { src: null, tab: "folders", q: "", stack: [], data: null, loading: false, playing: "", video: null };
  const tested = {}, open = {};
  const ready = () => ["n", "j", "e", "f", "s", "q", "l"].filter((k) => k === "l" ? d.local.on : k === "q" ? !!(d.qq && d.qq.on) : k === "s" ? !!(d.smb && d.smb.url && d.smb.on) : d[SRC[k][0]].url && d[SRC[k][0]].has_password);
  if (!nav.src) nav.src = ready()[0] || "l";
  const kidName = (s) => (s.kid ? "儿童" : "大人");
  const inSec = (id) => d.sections.filter((s) => s.refs.some((r) => r.id === id));
  function status(which) {
    const x = d[which], t = tested[which], s = x.status || {};
    if (t) return t.ok ? `<span class="sv-st ok">能用 · ${esc(t.server || "")} ${esc(t.version || "")}${t.libraries && t.libraries.length ? " · " + esc(t.libraries.join("、")) : ""}</span>`
      : `<span class="sv-st bad">${esc(t.error || "没连上")}</span>`;
    if (!x.url) return '<span class="sv-st">还没填</span>';
    if (!s.at) return '<span class="sv-st">还没用过</span>';
    return s.ok ? `<span class="sv-st ok">能用 · ${ms(s.ms)} · ${hm(s.at)}</span>` : `<span class="sv-st bad">${esc(s.err || "没连上")} · ${hm(s.at)}</span>`;
  }
  const dotOf = (which) => { const x = d[which], t = tested[which], s = t || x.status || {}; return !x.url ? "none" : t ? (t.ok ? "ok" : "bad") : !s.at ? "none" : s.ok ? "ok" : "bad"; };
  function srcCard(which) {
    const x = d[which], jf = which !== "navidrome", name = { navidrome: "Navidrome", jellyfin: "Jellyfin", emby: "Emby", fnvideos: "飞牛影视" }[which], fn = which === "fnvideos";
    const form = open[which] || !x.url;
    return `<div class="md-src"><div class="sv-head">${rowIco(which === "navidrome" ? "music" : "film", dotOf(which))}<b>${name}</b><span class="muted small">${fn ? "飞牛 NAS 自带的影视" : jf ? "视频和音频" : "音频"}</span>
        <span class="sv-acts">${x.url ? `<button class="btn sm" data-open-form="${which}">${form ? "收起" : "改"}</button><label class="switch" style="margin:0" title="${x.on ? "不用它" : "用它"}"><input type="checkbox" data-src-on="${which}" ${x.on ? "checked" : ""}></label>` : status(which)}</span></div>
      ${x.url ? `<div class="md-line"><span class="mono">${esc(x.url.replace(/^https?:\/\//, ""))}</span> · ${esc(x.user || (x.key ? "API Key" : ""))}${status(which)}</div>` : ""}
      ${form ? `<div class="mu-form ${jf ? "jf" : ""}" data-form="${which}"><label>地址<input class="in mono" data-f="url" value="${esc(x.url)}" placeholder="http://NAS:${fn ? "8005" : jf ? "8096" : "4533"}" autocomplete="off"></label>
        <label>用户名<input class="in" data-f="user" value="${esc(x.user)}" autocomplete="off"></label>
        <label>密码<input class="in" data-f="password" type="password" autocomplete="new-password" placeholder="${x.has_password ? "已存（不显示），要改再填" : fn ? "登录飞牛 NAS 的密码" : `${name} 的登录密码`}"></label>
        ${jf && !fn ? `<label>或者 API Key<input class="in mono" data-f="api_key" type="password" autocomplete="off" placeholder="${name} 控制台 › API 密钥"></label>` : ""}
        <span class="md-btns"><button class="btn" data-test-src="${which}">测试</button><button class="btn primary" data-save-src="${which}">保存</button></span></div>
      <p class="muted small" style="margin:6px 0 0">${fn ? "用登录飞牛 NAS 的账号（影视里要能看到这些视频）。" : ""}${jf ? `密码只用来换 ${name} 的登录令牌，网关存令牌不存密码；也可以填 API Key。H.264、不高于 720p 的视频直接放，别的让 ${name} 转成 720p 再发给设备。`
        : "密码只用来算 Subsonic 的 token（md5(密码 + 随机 salt)），网关存 token 不存密码。"}改了用户名要重新填。</p>` : ""}</div>`;
  }
  // NAS 的 SMB 共享文件夹直接当曲库（来自 fubin0478/thinksmart-view）：不用装 Navidrome，读歌曲里带的封面和歌词、旁边的 .lrc
  function smbCard() {
    const x = d.smb || {}, t = tested.smb, form = open.smb || !x.url;
    const st = t ? (t.ok ? `<span class="sv-st ok">能用 · ${esc((t.libraries || []).join("、") || t.server || "")}</span>` : `<span class="sv-st bad">${esc(t.error || "没连上")}</span>`)
      : x.url ? "" : '<span class="sv-st">还没填</span>';
    return `<div class="md-src"><div class="sv-head">${rowIco("music", t ? (t.ok ? "ok" : "bad") : x.url ? "ok" : "none")}<b>SMB 共享文件夹</b><span class="muted small">NAS 上放歌的共享文件夹，不用装别的</span>
        <span class="sv-acts">${x.url ? `<button class="btn sm" data-open-form="smb">${form ? "收起" : "改"}</button><label class="switch" style="margin:0"><input type="checkbox" data-src-on="smb" ${x.on ? "checked" : ""}></label>` : st}</span></div>
      ${x.url ? `<div class="md-line"><span class="mono">${esc(x.url)}</span> · ${esc(x.user || "访客")} · 叫「${esc(x.name || "SMB 共享")}」${st}</div>` : ""}
      ${form ? `<div class="mu-form" data-form="smb"><label>地址<input class="in mono" data-f="url" value="${esc(x.url || "")}" placeholder="smb://10.10.10.88/music" autocomplete="off"></label>
        <label>用户名<input class="in" data-f="user" value="${esc(x.user || "")}" placeholder="访客可以不填" autocomplete="off"></label>
        <label>密码<input class="in" data-f="password" type="password" autocomplete="new-password" placeholder="${x.has_password ? "已存（不显示），要改再填" : "访客可以不填"}"></label>
        <label>叫它<input class="in" data-f="name" value="${esc(x.name || "SMB 共享")}" maxlength="16"></label>
        <span class="md-btns"><button class="btn" data-test-src="smb">测试</button><button class="btn primary" data-save-smb="1">保存</button></span></div>
      <p class="muted small" style="margin:6px 0 0">第一次会在后台把歌扫一遍（几千首要一两分钟），名单存在网关上，以后换歌不用等。子文件夹当专辑；文件夹里的 cover.jpg、歌曲里带的封面都认；歌词认同名 .lrc 和 FLAC/MP3 里带的。密码存在网关的 data/media.json（只有网关能读）。</p>` : ""}</div>`;
  }
  // QQ 音乐（来自 fubin0478/thinksmart-view）：手机 QQ 扫码登录，绿钻能听会员歌和无损；非官方接口，账号有被限制的风险
  function qqCard() {
    const x = d.qq || {}, st = nav.qqStatus, h = (st && st.health) || {};
    // 登录到期（上游模块的 login_health 算的）：快到期提醒还剩几天，过期了换成「重新扫码」；会员歌和无损要登录有效才能放
    const expired = !!(st && st.nickname) && h.state === "expired", soon = h.state === "soon";
    const who = st ? (!st.nickname ? "没登录：只能放免费的歌"
      : expired ? `<span style="color:var(--err)">${esc(st.nickname)} 的登录过期了：重新扫码才能放会员歌</span>`
      : `已登录：${esc(st.nickname)}${h.deadline_text ? ` · <span${soon ? ' style="color:var(--warn)"' : ""}>${esc(h.deadline_text)}到期${soon && h.days_left != null ? `，还剩 ${h.days_left} 天，到期前重新扫一次` : ""}</span>` : ""}`) : "读取中…";
    return `<div class="md-src"><div class="sv-head">${rowIco("music", !x.on ? "none" : expired ? "bad" : soon ? "warn" : "ok")}<b>QQ 音乐</b><span class="muted small">说歌名就能放</span>
        <span class="sv-acts"><button class="btn sm${expired ? " primary" : ""}" id="qq-login">${expired ? "重新扫码" : st && st.nickname ? "换个账号" : "扫码登录"}</button>${st && st.nickname ? '<button class="btn sm" id="qq-logout">退出</button>' : ""}
        <label class="switch" style="margin:0"><input type="checkbox" data-src-on="qq" ${x.on ? "checked" : ""}></label></span></div>
      <div class="md-line"><span>${who}</span><span class="sv-st">不是官方接口，账号有被限制的风险</span></div>
      <div id="qq-qr"></div></div>`;
  }
  async function qqStatus() { try { nav.qqStatus = await api("media/qq", { action: "status" }); } catch (e) { nav.qqStatus = { nickname: "" }; } draw(); }
  if (!nav.qqStatusAsked) { nav.qqStatusAsked = true; setTimeout(qqStatus, 0); }
  function sectionCard(s) {
    const prog = (s.progress || []).slice(0, 3).map((p) => `${esc(p.who)}：第 ${p.index + 1 + (p.done ? 1 : 0)} 个${p.done ? "" : p.at ? ` · ${dur(Math.round(p.at))}` : ""}`).join("　");
    return `<div class="md-sec"><div class="md-sec-h"><b data-rename="${s.id}" title="点一下改名（说这个名字就能放）">${esc(s.name)}</b>
        ${s.words && s.words.length ? `<small class="muted" title="也认这些说法">${esc(s.words.slice(0, 3).join("、"))}</small>` : ""}
        <select class="in md-play" data-playstyle="${s.id}" title="放法">${Object.entries(d.plays).map(([k, n]) => `<option value="${k}" ${s.play === k ? "selected" : ""}>${n}</option>`).join("")}</select>
        <button class="btn sm" data-kid="${s.id}" title="挪到${s.kid ? "大人区" : "儿童区"}">${s.kid ? "→ 大人区" : "→ 儿童区"}</button>
        ${/^c[0-9a-f]{6}$/.test(s.id) ? `<button class="btn sm danger" data-del-sec="${s.id}">删除</button>` : ""}</div>
      <div class="md-refs">${s.refs.length ? s.refs.map((r) => `<span class="mu-chip ${s.kid ? "" : "bedtime"}">${/^[jef]\./.test(r.id) ? "▶" : r.id.startsWith("n.") ? "♪" : "▤"} ${esc(r.name || r.id)}<small>${esc(TYPE_NAME[r.type] || "")}</small><button data-unref="${s.id}" data-ref='${esc(JSON.stringify(r))}' title="去掉" aria-label="去掉">✕</button></span>`).join("")
        : '<span class="muted small">空的：在下面打开文件夹、媒体库或歌单，点「加到分区」</span>'}</div>
      ${prog ? `<div class="md-prog">${prog}</div>` : ""}</div>`;
  }
  function zone(kid) {
    const secs = d.sections.filter((s) => !!s.kid === kid);
    return `<div class="md-zone ${kid ? "kid" : "adult"}"><div class="sv-head"><b>${kid ? "儿童区" : "大人区"}</b><span class="muted small">${kid ? "设备开着儿童模式、或者认出是孩子在说时，只从这里找；限时和睡觉时间照旧" : "大人说「放音乐」「看红烧肉的视频」时用；也能找儿童区的"}</span>
      <span class="sv-acts"><button class="btn sm" data-add-sec="${kid ? 1 : 0}">＋ 加一个分区</button></span></div>
      <div class="md-secs">${secs.map(sectionCard).join("")}</div></div>`;
  }
  function addSelect(ref) {
    return `<select class="in md-add" data-add='${esc(JSON.stringify(ref))}' aria-label="加到分区"><option value="">加到分区…</option>
      ${[true, false].map((kid) => `<optgroup label="${kid ? "儿童区" : "大人区"}">${d.sections.filter((s) => !!s.kid === kid).map((s) =>
        `<option value="${s.id}" ${s.refs.some((r) => r.id === ref.id) ? "disabled" : ""}>${esc(s.name)}${s.refs.some((r) => r.id === ref.id) ? " ✓" : ""}</option>`).join("")}</optgroup>`).join("")}</select>`;
  }
  const inTags = (id) => { const x = inSec(id); return x.length ? `<span class="md-in">${x.map((s) => esc(s.name)).join("、")}</span>` : ""; };
  function rows() {
    const x = nav.data;
    if (nav.loading) return '<p class="muted small">读取中…</p>';
    if (!x) return "";
    if (x.error) return `<p class="banner err">${esc(x.error)}</p>`;
    const local = nav.src === "l";
    const items = (x.items || []).map((it) => `<div class="mu-row">
        ${it.cover ? `<img class="mu-cv" loading="lazy" onerror="this.outerHTML='<span class=&quot;mu-cv mu-ico&quot;>▤</span>'" src="/admin/api/media/cover/${encodeURIComponent(it.cover)}?size=96" alt="">` : `<span class="mu-cv mu-ico">${it.type === "playlist" ? "≡" : it.type === "artist" ? "☺" : "▤"}</span>`}
        <span class="mu-t"><b>${esc(it.name)}${inTags(it.id)}</b><small>${esc(TYPE_NAME[it.type] || "")}${it.sub ? " · " + esc(it.sub) : ""}</small></span><span></span>
        <span class="sv-acts"><button class="btn sm" data-open="${esc(it.id)}" data-type="${it.type}" data-name="${esc(it.name)}">打开</button>${addSelect({ type: it.type, id: it.id, name: it.name })}${local ? `<button class="btn sm danger" data-del="${esc(it.id)}">删除</button>` : ""}</span></div>`).join("");
    const songs = (x.songs || []).map((s) => `<div class="mu-row ${nav.playing === s.id ? "now" : ""}">
        ${s.cover ? `<img class="mu-cv ${s.media === "video" ? "wide" : ""}" loading="lazy" onerror="this.outerHTML='<span class=&quot;mu-cv mu-ico&quot;>${s.media === "video" ? "▶" : "♪"}</span>'" src="/admin/api/media/cover/${encodeURIComponent(s.cover)}?size=96" alt="">` : `<span class="mu-cv mu-ico">${s.media === "video" ? "▶" : "♪"}</span>`}
        <span class="mu-t"><b>${esc(s.title)}${inTags(s.id)}</b><small>${s.media === "video" ? "视频 · " : ""}${esc([s.artist, s.album].filter(Boolean).join(" · "))}${s.height ? ` · ${s.height}p` : ""}</small></span><span class="mu-d">${dur(s.duration)}</span>
        <span class="sv-acts"><button class="btn sm" data-play="${esc(s.id)}" data-media="${s.media || "audio"}" data-title="${esc(s.title)}">${nav.playing === s.id ? "■ 停" : s.media === "video" ? "▶ 试看" : "▶ 试听"}</button>${addSelect({ type: "item", id: s.id, name: s.title, media: s.media })}${local ? `<button class="btn sm danger" data-del="${esc(s.id)}">删除</button>` : ""}</span></div>`).join("");
    return items + songs || '<p class="muted small">这里没有东西</p>';
  }
  function crumb() {
    const top = { albums: "jef".includes(nav.src) ? "剧集和专辑" : "专辑", playlists: "歌单", folders: "jef".includes(nav.src) ? "媒体库" : "文件夹", random: "随便听听", search: `搜「${nav.q}」` }[nav.tab];
    if (!nav.stack.length) return `<b>${esc(top)}</b>`;
    const cur = nav.stack[nav.stack.length - 1];
    return `<a href="#" data-up="0">${esc(top)}</a>` + nav.stack.map((s, i) => i === nav.stack.length - 1 ? ` › <b>${esc(s.name)}</b>${inTags(s.id)}` : ` › <a href="#" data-up="${i + 1}">${esc(s.name)}</a>`).join("")
      + `<span class="sv-acts mu-here">${addSelect({ type: cur.type, id: cur.id, name: cur.name })}</span>`;
  }
  function tabs() {
    const list = nav.src === "l" ? [["folders", "文件夹"], ["albums", "专辑"]] : "jef".includes(nav.src) ? [["folders", "媒体库"], ["albums", "剧集和专辑"], ["playlists", "播放列表"]]
      : [["folders", "文件夹"], ["albums", "专辑"], ["playlists", "歌单"], ["random", "随便听听"]];
    return list.map(([k, n]) => `<button class="btn sm ${nav.tab === k && !nav.stack.length ? "primary" : ""}" data-mtab="${k}">${n}</button>`).join("");
  }
  function draw() {
    const r = ready();
    root.innerHTML = `
    <div class="page-head"><div><h1>媒体</h1><p class="sub">设备上说「放儿歌」「放英语第三课」「看红烧肉的视频」「下一首」时放这里的。只接自己家里的：NAS 上的 Navidrome、飞牛影视、Jellyfin、Emby，或者网关本机的文件夹；用哪几个就填哪几个。</p></div></div>
    <div class="md-srcs" data-tab="src" data-noico>${srcCard("navidrome")}${srcCard("fnvideos")}${srcCard("jellyfin")}${srcCard("emby")}${smbCard()}${qqCard()}
      <div class="md-src"><div class="sv-head">${rowIco("folder", d.local.on && d.local.count ? "ok" : "none")}<b>网关本机文件夹</b><span class="muted small">没有 NAS 时用</span>
        <span class="sv-acts"><label class="switch" style="margin:0" title="${d.local.on ? "不用它" : "用它"}"><input type="checkbox" data-src-on="local" ${d.local.on ? "checked" : ""}></label></span></div>
        <div class="md-line">${d.local.count} 个 · 网关那台机器${d.local.host ? `（${esc(d.local.host)}）` : ""}上的 <span class="mono">${esc(d.local.dir)}</span></div><p class="muted small" style="margin:6px 0 0">在下面「浏览」切到「本机」上传，音频视频都行。</p></div></div>
    <div class="card panel sv-sec" data-tab="sec"><div class="sv-head"><b>分区</b><span class="muted small">按用途分，不按来源。说分区的名字就放它：随机的打乱放；按顺序的记住每个人（认不出按设备）放到哪，「放英语第三课」数第几个；按名字找的用来找菜谱这类</span></div>
      ${zone(true)}${zone(false)}</div>
    <div class="card panel sv-sec" data-tab="browse"><div class="sv-head"><b>浏览和试听</b>
        ${r.length ? `<span class="mu-seg">${r.map((s) => `<button class="btn sm ${nav.src === s ? "primary" : ""}" data-src="${s}">${s === "l" ? "本机" : SRC[s][1]}</button>`).join("")}</span>` : ""}</div>
      ${!r.length ? '<p class="muted small">先填好 Navidrome 或 Jellyfin，或者打开本机文件夹。</p>' : `
      <div class="mu-tabs">${tabs()}<input class="in" id="mu-q" placeholder="搜名字、专辑、剧集" value="${esc(nav.q)}"><button class="btn sm" id="mu-search">搜</button></div>
      ${nav.src === "l" ? `<div class="mu-local"><label class="btn sm">上传<input type="file" id="mu-files" multiple accept="audio/*,video/*,.mp3,.m4a,.flac,.ogg,.opus,.wav,.aac,.mp4,.mkv,.mov,image/jpeg,image/png" hidden></label>
        <button class="btn sm" id="mu-mkdir">新建文件夹</button><span class="muted small">传到：${esc(nav.stack.length ? nav.stack[nav.stack.length - 1].name : "music")}；文件夹里放一张 cover.jpg 就是封面</span><span id="mu-up" class="muted small"></span></div>` : ""}
      <div class="mu-crumb">${crumb()}</div>
      <div class="mu-list">${rows()}</div>
      <div id="md-player" class="${nav.playing ? "" : "hidden"}"></div>`}</div>`;
    bind();
    const srcBad = ["navidrome", "fnvideos", "jellyfin", "emby"].filter((w) => dotOf(w) === "bad").length;
    tabify(root, [{ id: "src", label: "来源", icon: "server", badge: srcBad || "", bad: !!srcBad }, { id: "sec", label: "分区", icon: "folder", count: d.sections.length },
      { id: "browse", label: "浏览和试听", short: "浏览", icon: "phones" }]);
  }
  async function load() {
    nav.loading = true; draw();
    const cur = nav.stack[nav.stack.length - 1];
    const qs = cur ? `type=${cur.type}&id=${encodeURIComponent(cur.id)}` : `src=${nav.src}&type=${nav.tab}` + (nav.tab === "search" ? `&q=${encodeURIComponent(nav.q)}` : "");
    try { nav.data = await api("media/browse?" + qs); } catch (e) { nav.data = { error: e.message }; }
    nav.loading = false; draw();
  }
  const save = async (body, msg) => { try { d = await api("media", body); draw(); if (msg) toast(msg); return true; } catch (e) { toast(e.message, true); return false; } };
  function stopPreview() { if (audio) { audio.pause(); audio.removeAttribute("src"); audio = null; } nav.playing = ""; }
  function bind() {
    const form = (which) => { const f = root.querySelector(`[data-form="${which}"]`), o = {}; f.querySelectorAll("[data-f]").forEach((i) => (o[i.dataset.f] = i.value.trim())); return o; };
    root.querySelectorAll("[data-open-form]").forEach((b) => (b.onclick = () => { open[b.dataset.openForm] = !open[b.dataset.openForm]; draw(); }));
    root.querySelectorAll("[data-test-src]").forEach((b) => (b.onclick = () => busy(b, async () => {
      const which = b.dataset.testSrc, keep = form(which);
      try { tested[which] = await api("media/test", { source: which, ...keep }); } catch (err) { tested[which] = { ok: false, error: err.message }; }
      open[which] = true; draw();
      const f = root.querySelector(`[data-form="${which}"]`);
      if (f) f.querySelectorAll("[data-f]").forEach((i) => (i.value = keep[i.dataset.f] || ""));
    })));
    root.querySelectorAll("[data-save-src]").forEach((b) => (b.onclick = () => busy(b, async () => {
      const which = b.dataset.saveSrc;
      delete tested[which];
      if (await save({ op: which, ...form(which) }, "保存好了")) {
        open[which] = false; draw();
        const k = { jellyfin: "j", emby: "e", fnvideos: "f" }[which] || "n";
        if (ready().includes(k)) { nav.src = k; nav.tab = "folders"; nav.stack = []; load(); }
      }
    })));
    if ($("qq-login")) $("qq-login").onclick = (e) => busy(e.target, async () => {
      let r;
      try { r = await api("media/qq", { action: "qr" }); } catch (err) { toast(err.message, true); return; }
      if (!r.ok) { toast(r.error || "二维码没生成", true); return; }
      $("qq-qr").innerHTML = `<div style="display:flex;gap:14px;align-items:center;margin-top:10px"><img src="${r.qr_img}" width="150" height="150" alt="二维码"><span class="muted" id="qq-msg">用手机 QQ 扫一扫，在手机上点「同意」</span></div>`;
      const t0 = Date.now();
      const poll = async () => {
        if (!$("qq-msg") || Date.now() - t0 > 180000) return;
        let c;
        try { c = await api("media/qq", { action: "check", qrsig: r.qrsig }); } catch (err) { c = { ok: false, error: err.message }; }
        if (c.ok && c.code === 0) { toast("QQ 音乐登录好了"); d = await api("media"); nav.qqStatusAsked = false; draw(); return; }
        if ($("qq-msg")) $("qq-msg").textContent = c.message || c.error || "等你扫码…";
        setTimeout(poll, 2000);
      };
      setTimeout(poll, 2000);
    });
    if ($("qq-logout")) $("qq-logout").onclick = (e) => busy(e.target, async () => { await api("media/qq", { action: "logout" }); nav.qqStatusAsked = false; draw(); });
    root.querySelectorAll("[data-save-smb]").forEach((b) => (b.onclick = () => busy(b, async () => {
      const f = form("smb");
      delete tested.smb;
      if (await save({ op: "smb", ...f, keep_password: !f.password && !!(d.smb && d.smb.has_password) }, "保存好了，正在后台扫歌")) {
        open.smb = false; draw();
        if (ready().includes("s")) { nav.src = "s"; nav.tab = "folders"; nav.stack = []; load(); }
      }
    })));
    root.querySelectorAll("[data-src-on]").forEach((i) => (i.onchange = () => save({ op: "toggle", source: i.dataset.srcOn, on: i.checked })));
    root.querySelectorAll("[data-unref]").forEach((b) => (b.onclick = () => save({ op: "ref", section: b.dataset.unref, ref: JSON.parse(b.dataset.ref), on: false }, "去掉了")));
    root.querySelectorAll("[data-add]").forEach((s) => (s.onchange = () => {
      if (!s.value) return;
      const sec = d.sections.find((x) => x.id === s.value);
      save({ op: "ref", section: s.value, ref: JSON.parse(s.dataset.add), on: true }, `加好了：说「放${sec ? sec.name : ""}」就放`).then(() => load());
    }));
    root.querySelectorAll("[data-playstyle]").forEach((s) => (s.onchange = () => save({ op: "section", id: s.dataset.playstyle, play: s.value }, "改好了")));
    root.querySelectorAll("[data-kid]").forEach((b) => (b.onclick = () => { const s = d.sections.find((x) => x.id === b.dataset.kid); save({ op: "section", id: s.id, kid: !s.kid }, `挪到${s.kid ? "大人区" : "儿童区"}了`); }));
    root.querySelectorAll("[data-rename]").forEach((b) => (b.onclick = async () => {
      const s = d.sections.find((x) => x.id === b.dataset.rename), name = await ask("给分区改名", { text: "说这个名字就能放。", ok: "保存", input: { value: s.name } });
      if (name && name !== s.name) save({ op: "section", id: s.id, name }, "改好了");
    }));
    root.querySelectorAll("[data-add-sec]").forEach((b) => (b.onclick = async () => {
      const name = await ask(`加一个${b.dataset.addSec === "1" ? "儿童区" : "大人区"}分区`, { text: "说这个名字就能放。", ok: "加上", input: { placeholder: "比如 国学、科普" } });
      if (name) save({ op: "add_section", name, kid: b.dataset.addSec === "1" }, "加好了：把文件夹加进去就能放");
    }));
    root.querySelectorAll("[data-del-sec]").forEach((b) => (b.onclick = async () => { if (await ask("删掉这个分区？", { text: "里面的歌和视频不会删，只是不在这个分区了。", ok: "删掉", danger: true })) save({ op: "delete_section", id: b.dataset.delSec }, "删掉了"); }));
    root.querySelectorAll("[data-src]").forEach((b) => (b.onclick = () => { nav.src = b.dataset.src; nav.tab = "folders"; nav.stack = []; load(); }));
    root.querySelectorAll("[data-mtab]").forEach((b) => (b.onclick = () => { nav.tab = b.dataset.mtab; nav.stack = []; load(); }));
    root.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => { nav.stack.push({ type: b.dataset.type, id: b.dataset.open, name: b.dataset.name }); load(); }));
    root.querySelectorAll("[data-up]").forEach((a) => (a.onclick = (e) => { e.preventDefault(); nav.stack = nav.stack.slice(0, +a.dataset.up); load(); }));
    const search = () => { const q = $("mu-q").value.trim(); if (!q) return; nav.q = q; nav.tab = "search"; nav.stack = []; load(); };
    if ($("mu-search")) { $("mu-search").onclick = search; $("mu-q").onkeydown = (e) => { if (e.key === "Enter") search(); }; }
    const box = $("md-player");
    if (box && audio && nav.playing) box.appendChild(audio);
    root.querySelectorAll("button[data-play]").forEach((b) => (b.onclick = () => {
      const id = b.dataset.play, was = nav.playing;
      stopPreview();
      if (was === id) { draw(); return; }
      nav.playing = id;
      audio = document.createElement(b.dataset.media === "video" ? "video" : "audio");
      audio.src = "/admin/api/media/stream/" + encodeURIComponent(id);
      audio.controls = true; audio.className = "md-preview" + (b.dataset.media === "video" ? " video" : "");
      audio.onended = () => { nav.playing = ""; draw(); };
      audio.onerror = () => { toast(`「${b.dataset.title}」放不了：浏览器不支持这个格式，或者来源连不上`, true); stopPreview(); draw(); };
      audio.play().catch(() => {});
      draw();
    }));
    root.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
      if (!(await ask("从网关本机删掉这一项？", { text: "删了就找不回来了。", ok: "删掉", danger: true }))) return;
      try { await api("media/local", { op: "delete", id: b.dataset.del }); d = await api("media"); load(); toast("删掉了"); } catch (e) { toast(e.message, true); }
    }));
    if ($("mu-mkdir")) $("mu-mkdir").onclick = async () => {
      const name = await ask("新建文件夹", { ok: "新建", input: { placeholder: "比如 儿歌" } }); if (!name) return;
      const cur = nav.stack[nav.stack.length - 1];
      try { await api("media/local", { op: "mkdir", dir: cur ? cur.id : "l.", name }); load(); } catch (e) { toast(e.message, true); }
    };
    if ($("mu-files")) $("mu-files").onchange = async (e) => {
      const files = [...e.target.files], cur = nav.stack[nav.stack.length - 1], dir = cur ? cur.id : "l.";
      let done = 0;
      for (const f of files) {
        $("mu-up").textContent = `正在传 ${done + 1}/${files.length}：${f.name}`;
        try {
          const r = await fetch(`/admin/api/media/upload?dir=${encodeURIComponent(dir)}&name=${encodeURIComponent(f.name)}`, { method: "POST", body: f });
          const j = await r.json().catch(() => ({}));
          if (!r.ok || j.ok === false) throw new Error(j.error || "上传失败：" + r.status);
          done++;
        } catch (err) { toast(`${f.name}：${err.message}`, true); }
      }
      toast(`传好了 ${done} 个`);
      d = await api("media"); load();
    };
  }
  draw();
  if (ready().length) load();
}
