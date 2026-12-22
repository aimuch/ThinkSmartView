"use strict";
// ---------- [xiaozhi-hub] 家庭相册（设计画布第 66 块，core/agent/album.py）：全家一份放在网关上，每台设备的待机页挑着放 ----------
async function renderAlbum(root) {
  let d = await api("album");
  const st = { filter: lsGet("adm-album-filter") || "all", sel: new Set(), shown: 120, up: null, nasKind: null, immich: null };
  const save = async (body, msg) => { try { d = await api("album", body); draw(); if (msg) toast(msg); return true; } catch (e) { toast(e.message, true); return false; } };
  const ymd = (t) => { const x = new Date(t * 1000); return `${x.getFullYear()} 年 ${x.getMonth() + 1} 月 ${x.getDate()} 日`; };
  const albumName = (id) => (d.albums.find((a) => a.id === id) || {}).name || "";
  const SRC = { upload: "后台和手机传的", folder: "网关上的文件夹", nas: "NAS / Immich", device: "设备上收来的" };
  const STYLE = { corner: ["照片 + 角落时钟", "corner"], photo: ["只放照片", "photo"], clock: ["时钟和天气", "clock"], big: ["大时钟", "clock"], flip: ["翻页时钟", "clock"], black: ["纯黑（关背光）", "moon"] };
  const SOURCE = { hub: "家庭相册（网关）", local: "只放这台的照片", none: "不放照片" };
  const shown = () => d.photos.filter((p) => st.filter === "all" || (st.filter === "otd" ? p.otd : p.albums.includes(st.filter)));
  const thumb = (p) => `/admin/api/album/photo/${p.id}?size=t`;
  function photosHtml() {
    const list = shown(), more = list.length > st.shown;
    const chips = [["all", `全部 ${d.photos.length}`, "image"], ...d.albums.map((a) => [a.id, `${a.name} ${a.count}`, "albums"]),
      ...(d.photos.some((p) => p.otd) ? [["otd", `那年今日 ${d.photos.filter((p) => p.otd).length}`, "cal"]] : [])];
    return `<div class="card panel sv-sec" data-tab="photos"><div class="sv-head"><b>照片</b><span class="muted small">按拍摄时间排，没有拍摄时间的按收进来的时间；点照片选中，选好了下面能加到相册、删除</span></div>
      <div class="al-chips">${chips.map(([k, n, ic]) => `<button class="chip ${st.filter === k ? "on" : ""}" data-filter="${esc(k)}">${svgIco(ic)}${esc(n)}</button>`).join("")}</div>
      ${st.sel.size ? `<div class="al-bar"><b>选了 ${st.sel.size} 张</b>
        ${d.albums.length ? `<select class="in" id="al-tag"><option value="">加到相册…</option>${d.albums.map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join("")}</select>` : ""}
        ${st.filter !== "all" && st.filter !== "otd" ? `<button class="btn sm" id="al-untag">移出「${esc(albumName(st.filter))}」</button>` : ""}
        <button class="btn sm danger" id="al-del">删除</button><button class="btn sm" id="al-clear">不选了</button></div>` : ""}
      ${list.length ? `<div class="al-grid">${list.slice(0, st.shown).map((p) => `<button class="al-ph ${st.sel.has(p.id) ? "on" : ""}" data-ph="${p.id}" title="${esc(p.name)}${p.taken ? " · " + ymd(p.taken) : ""}">
          <img loading="lazy" src="${thumb(p)}" alt="">${p.otd ? '<i class="otd">那年今日</i>' : ""}${p.albums.length ? `<i class="tag">${esc(albumName(p.albums[0]))}</i>` : ""}<span class="ck"></span></button>`).join("")}</div>
        ${more ? `<div style="text-align:center;margin-top:12px"><button class="btn sm" id="al-more">再显示 ${Math.min(120, list.length - st.shown)} 张（共 ${list.length}）</button></div>` : ""}`
        : `<p class="muted small">${d.photos.length ? "这个相册还是空的：在「全部」里选几张，加到这个相册。" : "还没有照片：点右上角「加照片」，或者把照片拖到下面；NAS 上的照片在「来源」里填文件夹。"}</p>`}
      <label class="al-drop" id="al-drop">${svgIco("upload")}<span><b>把照片拖到这里</b><small>或者点这里选；手机打开这个后台也能传。JPEG、PNG、WebP，长边存 2560，原图不留。HEIC 先在手机上存成 JPEG。</small></span>
        <input type="file" id="al-file" accept="image/jpeg,image/png,image/webp" multiple hidden></label>
      <div id="al-up" class="muted small"></div></div>`;
  }
  function albumsHtml() {
    return `<div class="card panel sv-sec" data-tab="albums"><div class="sv-head"><b>相册</b><span class="muted small">一张照片能在几个相册里；网关文件夹里的子文件夹名自动成相册</span></div>
      ${d.albums.map((a) => `<div class="sv-row" style="grid-template-columns:28px minmax(0,1fr) auto">${rowIco("albums")}
        <span class="sv-name"><b>${esc(a.name)}</b><small>${a.count} 张</small></span>
        <span class="sv-acts"><button class="btn sm" data-filter-go="${a.id}">看照片</button><button class="btn sm" data-ren="${a.id}">改名</button><button class="btn sm danger" data-adel="${a.id}">删除</button></span></div>`).join("")
        || '<p class="muted small">还没有相册。</p>'}
      <div class="sv-add"><input class="in nm" id="al-new" maxlength="20" placeholder="新相册的名字，比如 孩子、旅行、爸妈"><button class="btn" id="al-add">加一个相册</button></div></div>`;
  }
  function sourcesHtml() {
    const F = d.folder, S = d.sources || {};
    const fdot = !F.path ? "none" : F.error ? "bad" : F.on ? "ok" : "";
    return `<div class="card panel sv-sec" data-tab="sources"><div class="sv-head"><b>来源</b><span class="muted small">新照片自动进「全部」</span></div>
      <div class="sv-row" style="grid-template-columns:28px minmax(0,1fr) auto">${rowIco("upload", S.upload ? "ok" : "none")}
        <span class="sv-name"><b>后台和手机传的</b><small>${S.upload || 0} 张 · 在「照片」里拖进去，或者手机打开这个后台传</small></span>
        <span class="sv-acts"><button class="btn sm" data-go-tab="photos">去传</button></span></div>
      <div class="sv-row" style="grid-template-columns:28px minmax(0,1fr) auto">${rowIco("folder", fdot)}
        <span class="sv-name"><b>网关上的文件夹</b><small>${F.path ? `<span class="mono">${esc(F.path)}</span> · ${F.count || 0} 张 · ${F.scanning ? `正在看 ${F.done}/${F.total}…` : F.scanned ? "每小时看一次有没有新的" : "还没看过"}` : "把 NAS 上放照片的共享文件夹挂到网关那台机器上，填它的路径；子文件夹名当相册名"}</small>
          ${F.error ? `<small style="color:var(--err)">${esc(F.error)}</small>` : ""}
          <span class="al-folder"><input class="in mono" id="al-path" value="${esc(F.path || "")}" placeholder="/mnt/nas/photos"><button class="btn sm" id="al-path-save">保存</button>${F.path ? `<button class="btn sm" id="al-scan" ${F.scanning ? "disabled" : ""}>现在看一遍</button>` : ""}</span></span>
        <span class="sv-acts">${F.path ? `<label class="switch" style="margin:0" title="${F.on ? "不读了" : "读这个文件夹"}"><input type="checkbox" id="al-folder-on" ${F.on ? "checked" : ""}></label>` : ""}</span></div>
      ${nasHtml()}
      ${d.devices.map((x) => `<div class="sv-row" style="grid-template-columns:28px minmax(0,1fr) auto">${rowIco("dev", x.local ? "ok" : "none")}
        <span class="sv-name"><b>${esc(x.name)} 上已有的照片</b><small>${x.local == null ? "这台还没跟网关同步过相册（要客户端 0.1.691 以上）" : `${x.local} 张（以前用手机传、拍的、U 盘导的）`}${x.collecting ? " · 下次同步时传上来" : ""}</small></span>
        <span class="sv-acts">${x.local ? `<button class="btn sm ${x.collecting ? "" : "primary"}" data-collect="${esc(x.id)}" ${x.collecting ? "disabled" : ""}>${x.collecting ? "等设备传" : "收进相册"}</button>` : ""}</span></div>`).join("")}
      <p class="muted small" style="margin:10px 0 0">飞牛相册没有公开接口（和飞牛音乐一样要用网页里的密钥签名），用「NAS / Immich」里的 SMB 或 WebDAV 直接读放照片的共享文件夹就行。照片只在家里的网络里，不做人脸识别。</p></div>`;
  }
  // NAS 的 SMB / WebDAV 文件夹、Immich 的一个相册（album_remote.py；想法来自 fubin0478/thinksmart-view 的电子相框）
  function nasHtml() {
    const N = d.nas || {}, kind = st.nasKind || N.kind || "smb", saved = N.kind === kind;
    const dot = !N.kind ? "none" : N.error ? "bad" : N.on ? "ok" : "";
    const ph = { smb: "smb://192.168.1.10/photo", webdav: "http://192.168.1.10:5005/photo", immich: "http://192.168.1.10:2283" }[kind];
    const keyPh = saved && N.has_password ? "已保存，不改就空着" : kind === "immich" ? "Immich 的 API Key" : "密码（没有就空着）";
    const status = N.kind ? `${{ smb: "SMB", webdav: "WebDAV", immich: "Immich" }[N.kind]} · ${N.count || 0} 张 · ${N.scanning ? `正在同步 ${d.folder.done || 0}/${d.folder.total || 0}…` : N.scanned ? "每小时同步一次" : "还没同步过"}` : "不用挂载：直接读 NAS 的共享文件夹（子文件夹名当相册名，最多看 4 层），或者跟随 Immich 的一个相册";
    const albums = st.immich || (N.album ? [{ id: N.album, name: "已选的相册", count: "" }] : []);
    return `<div class="sv-row" style="grid-template-columns:28px minmax(0,1fr) auto">${rowIco("albums", dot)}
        <span class="sv-name"><b>NAS / Immich</b><small>${esc(status)}</small>
          ${N.error ? `<small style="color:var(--err)">${esc(N.error)}</small>` : N.note ? `<small style="color:var(--warn)">${esc(N.note)}</small>` : ""}
          <span class="seg" style="margin:8px 0 6px">${[["smb", "SMB"], ["webdav", "WebDAV"], ["immich", "Immich"]].map(([v, n]) => `<button type="button" class="${v === kind ? "on" : ""}" data-nas-kind="${v}">${n}</button>`).join("")}</span>
          <span class="al-folder"><input class="in mono" id="al-nas-url" value="${esc(saved ? N.url || "" : "")}" placeholder="${ph}"></span>
          <span class="al-folder" style="margin-top:6px">${kind !== "immich" ? `<input class="in" id="al-nas-user" value="${esc(saved ? N.user || "" : "")}" placeholder="账号（没有就空着）" autocomplete="off">` : ""}
            <input class="in" id="al-nas-key" type="password" placeholder="${keyPh}" autocomplete="new-password"></span>
          ${kind === "immich" ? `<span class="al-folder" style="margin-top:6px"><select class="in" id="al-nas-album"><option value="">选一个相册…</option>${albums.map((a) => `<option value="${esc(a.id)}" ${a.id === N.album ? "selected" : ""}>${esc(a.name)}${a.count !== "" ? ` · ${a.count} 张` : ""}</option>`).join("")}</select><button class="btn sm" id="al-nas-read">读相册</button></span>` : ""}
          <span class="al-folder" style="margin-top:6px"><button class="btn sm primary" id="al-nas-save">保存并同步</button>${N.kind && saved ? `<button class="btn sm" id="al-nas-scan" ${N.scanning ? "disabled" : ""}>现在同步</button>` : ""}</span></span>
        <span class="sv-acts">${N.kind ? `<label class="switch" style="margin:0" title="${N.on ? "不同步了" : "同步"}"><input type="checkbox" id="al-nas-on" ${N.on ? "checked" : ""}></label>` : ""}</span></div>`;
  }
  function saverHtml() {
    if (!d.devices.length) return `<div class="card panel sv-sec" data-tab="saver"><div class="sv-head"><b>屏保</b></div><p class="muted small">还没有设备连过网关。</p></div>`;
    const seg = (dev, key, opts, cur) => `<span class="seg">${opts.map(([v, n, ic]) => `<button type="button" class="${String(v) === String(cur) ? "on" : ""}" data-set="${esc(dev)}" data-k="${key}" data-v="${v}">${ic ? svgIco(ic) : ""}${esc(n)}</button>`).join("")}</span>`;
    return d.devices.map((x) => { const s = x.settings, on = s.source === "hub";
      const albums = `<span class="al-chips" style="margin:0">${[["", "全部"], ...d.albums.map((a) => [a.id, a.name])].map(([id, n]) =>
        `<button class="chip ${(id === "" ? s.albums === null : (s.albums || []).includes(id)) ? "on" : ""}" data-alb="${esc(x.id)}" data-id="${id}">${esc(n)}</button>`).join("")}</span>`;
      return `<div class="card panel sv-sec al-dev" data-tab="saver"><div class="sv-head"><b>${esc(x.name)}</b><span class="muted small">没人说话、没碰屏幕一会儿后显示待机页；设备上「设置 › 待机页」改了也写回这里，谁新听谁的</span></div>
        <div class="al-set"><span class="k">背景放</span>${seg(x.id, "source", Object.entries(SOURCE).map(([k, n]) => [k, n]), s.source)}
          <span class="k">样式</span><span class="al-styles">${Object.entries(STYLE).map(([k, [n]]) => `<button class="al-style ${s.style === k ? "on" : ""}" data-set="${esc(x.id)}" data-k="style" data-v="${k}"><span class="pv ${k}"><i>08:42</i></span>${esc(n)}</button>`).join("")}</span>
          ${on ? `<span class="k">放哪些相册</span>${albums}` : ""}
          <span class="k">多久换一张</span>${seg(x.id, "interval", d.choices.interval.map((n) => [n, n < 60 ? `${n} 秒` : "1 分钟"]), s.interval)}
          <span class="k">顺序</span>${seg(x.id, "order", [["shuffle", "随机，那年今日优先", "shuffle"], ["time", "按拍摄时间"]], s.order)}
          <span class="k">睡眠时段</span>${seg(x.id, "night", [["clock", "只留暗的时钟", "moon"], ["play", "照常放"]], s.night)}
          ${x.hidden ? `<span class="k">不放的</span><span class="muted small">说过「别放这张了」的 ${x.hidden} 张 <button class="btn sm" data-unhide="${esc(x.id)}">都恢复</button></span>` : ""}</div></div>`; }).join("");
  }
  function draw() {
    root.innerHTML = `
    <div class="page-head"><div><h1>家庭相册</h1><p class="sub">全家一份，放在网关上；每台设备的待机页从这里挑着放。点一下屏幕或叫它就回首页；说「放相册」马上进待机页。</p></div>
      <label class="btn primary">＋ 加照片<input type="file" id="al-file2" accept="image/jpeg,image/png,image/webp" multiple hidden></label></div>
    ${photosHtml()}${albumsHtml()}${sourcesHtml()}${saverHtml()}`;
    bind();
    tabify(root, [{ id: "photos", label: "照片", icon: "image", count: d.photos.length || "", def: true }, { id: "albums", label: "相册", icon: "albums", count: d.albums.length || "" },
      { id: "sources", label: "来源", icon: "upload", badge: d.folder.error || (d.nas && d.nas.error) ? 1 : "", bad: !!(d.folder.error || (d.nas && d.nas.error)) }, { id: "saver", label: "屏保", icon: "monitor", count: d.devices.length || "" }]);
  }
  async function upload(files) {
    files = [...files].filter((f) => /^image\//.test(f.type) || /\.(jpe?g|png|webp)$/i.test(f.name));
    if (!files.length) return;
    let done = 0;
    for (const [i, f] of files.entries()) {
      if ($("al-up")) $("al-up").textContent = `正在传 ${i + 1}/${files.length}：${f.name}`;
      try {
        const r = await fetch(`/admin/api/album/upload?name=${encodeURIComponent(f.name)}`, { method: "POST", body: f });
        const j = await r.json().catch(() => ({}));
        if (!r.ok || j.ok === false) throw new Error(j.error || "上传失败：" + r.status);
        done++;
      } catch (err) { toast(`${f.name}：${err.message}`, true); }
    }
    d = await api("album"); draw(); toast(`传好了 ${done} 张`);
  }
  function bind() {
    [$("al-file"), $("al-file2")].forEach((i) => i && (i.onchange = () => upload(i.files)));
    const drop = $("al-drop");
    if (drop) {
      drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
      drop.ondragleave = () => drop.classList.remove("over");
      drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); upload(e.dataTransfer.files); };
    }
    root.querySelectorAll("[data-filter]").forEach((b) => (b.onclick = () => { st.filter = b.dataset.filter; lsSet("adm-album-filter", st.filter); st.shown = 120; draw(); }));
    root.querySelectorAll("[data-filter-go]").forEach((b) => (b.onclick = () => { st.filter = b.dataset.filterGo; st.shown = 120; draw(); page.tab && page.tab("photos"); history.replaceState(null, "", "#album/photos"); }));
    root.querySelectorAll("[data-go-tab]").forEach((b) => (b.onclick = () => { page.tab && page.tab(b.dataset.goTab); history.replaceState(null, "", "#album/" + b.dataset.goTab); }));
    root.querySelectorAll("[data-ph]").forEach((b) => (b.onclick = () => { const id = b.dataset.ph; st.sel.has(id) ? st.sel.delete(id) : st.sel.add(id); draw(); }));
    if ($("al-more")) $("al-more").onclick = () => { st.shown += 120; draw(); };
    if ($("al-clear")) $("al-clear").onclick = () => { st.sel.clear(); draw(); };
    if ($("al-tag")) $("al-tag").onchange = (e) => { const a = e.target.value; if (a) save({ op: "tag", album: a, ids: [...st.sel], on: true }, `加到「${albumName(a)}」了`).then((ok) => { if (ok) { st.sel.clear(); draw(); } }); };
    if ($("al-untag")) $("al-untag").onclick = () => save({ op: "tag", album: st.filter, ids: [...st.sel], on: false }, "移出来了").then((ok) => { if (ok) { st.sel.clear(); draw(); } });
    if ($("al-del")) $("al-del").onclick = async () => { if (await ask(`删掉这 ${st.sel.size} 张？`, { text: "网关上存的这几张就没了。文件夹里的原图不动，以后也不再收。", ok: "删掉", danger: true })) save({ op: "delete", ids: [...st.sel] }, "删掉了").then((ok) => { if (ok) { st.sel.clear(); draw(); } }); };
    if ($("al-add")) $("al-add").onclick = () => { const n = $("al-new").value.trim(); if (n) save({ op: "add_album", name: n }, "加好了"); };
    root.querySelectorAll("[data-ren]").forEach((b) => (b.onclick = async () => { const n = await ask("给相册改名", { ok: "保存", input: { value: albumName(b.dataset.ren) } }); if (n) save({ op: "rename_album", id: b.dataset.ren, name: n }, "改好了"); }));
    root.querySelectorAll("[data-adel]").forEach((b) => (b.onclick = async () => { if (await ask(`删掉相册「${albumName(b.dataset.adel)}」？`, { text: "照片不会删，只是不在这个相册了。", ok: "删掉", danger: true })) save({ op: "delete_album", id: b.dataset.adel }, "删掉了"); }));
    if ($("al-path-save")) $("al-path-save").onclick = (e) => busy(e.target, () => save({ op: "folder", path: $("al-path").value.trim(), on: true }, "保存好了：马上去看一遍"));
    if ($("al-folder-on")) $("al-folder-on").onchange = (e) => save({ op: "folder", on: e.target.checked }, e.target.checked ? "打开了" : "不读这个文件夹了");
    if ($("al-scan")) $("al-scan").onclick = () => save({ op: "scan" }, "开始看了");
    root.querySelectorAll("[data-nas-kind]").forEach((b) => (b.onclick = () => { st.nasKind = b.dataset.nasKind; st.immich = null; draw(); }));
    const nasForm = () => {
      const kind = st.nasKind || (d.nas || {}).kind || "smb";
      return { kind, url: $("al-nas-url").value.trim(), user: $("al-nas-user") ? $("al-nas-user").value.trim() : "",
               password: $("al-nas-key").value, album: $("al-nas-album") ? $("al-nas-album").value : "" };
    };
    if ($("al-nas-read")) $("al-nas-read").onclick = (e) => busy(e.target, async () => {
      try { const f = nasForm(); const r = await api("album/immich-albums", { url: f.url, password: f.password }); st.immich = r.albums; draw(); toast(r.albums.length ? `有 ${r.albums.length} 个相册：挑一个` : "Immich 里还没有相册"); }
      catch (err) { toast(err.message, true); }
    });
    if ($("al-nas-save")) $("al-nas-save").onclick = (e) => busy(e.target, async () => { if (await save({ op: "nas", ...nasForm(), on: true }, "保存好了：开始同步")) st.nasKind = null; });
    if ($("al-nas-scan")) $("al-nas-scan").onclick = () => save({ op: "scan" }, "开始同步了");
    if ($("al-nas-on")) $("al-nas-on").onchange = (e) => save({ op: "nas", on: e.target.checked }, e.target.checked ? "打开了" : "不同步了");
    root.querySelectorAll("[data-collect]").forEach((b) => (b.onclick = () => save({ op: "collect", device: b.dataset.collect }, "好：设备下次同步时（10 分钟内）传上来")));
    root.querySelectorAll("[data-unhide]").forEach((b) => (b.onclick = () => save({ op: "unhide", device: b.dataset.unhide }, "都恢复了")));
    root.querySelectorAll("[data-set]").forEach((b) => (b.onclick = () => {
      const v = b.dataset.k === "interval" ? +b.dataset.v : b.dataset.v;
      save({ op: "device", device: b.dataset.set, [b.dataset.k]: v }, "改好了：设备 10 分钟内跟上");
    }));
    root.querySelectorAll("[data-alb]").forEach((b) => (b.onclick = () => {
      const x = d.devices.find((y) => y.id === b.dataset.alb), id = b.dataset.id;
      let cur = x.settings.albums ? x.settings.albums.slice() : [];
      if (!id) cur = null; else cur = cur.includes(id) ? cur.filter((y) => y !== id) : [...cur, id];
      save({ op: "device", device: x.id, albums: cur && cur.length ? cur : null }, "改好了");
    }));
    if (d.folder.scanning || (d.nas && d.nas.scanning)) { clearTimeout(page.timer); page.timer = setTimeout(async () => { if (page.name !== "album") return; d = await api("album"); draw(); }, 3000); }
  }
  draw();
}

// ---------- [xiaozhi-hub] 孩子和学习（设计画布第 61 块，core/agent/family.py）：孩子、全家的儿童模式、学一学的内容、这周 ----------
async function renderKids(root) {
  let d = await api("kids");
  const LEARN = { chars: "认字卡", poem: "背古诗", math: "口算", why: "十万个为什么" };
  const save = async (body, msg) => { try { d = await api("kids", body); draw(); if (msg) toast(msg); return true; } catch (e) { toast(e.message, true); return false; } };
  const kidSecs = () => d.sections.filter((s) => s.kid);
  function kidCard(c) {
    const allowed = c.sections;   // null：儿童区全部
    const on = (id) => allowed === null || allowed.includes(id);
    const prog = kidSecs().filter((s) => s.play === "course" && on(s.id)).map((s) => {
      const p = (c.progress || []).find((x) => x.section === s.id);
      const n = p ? p.index + 1 + (p.done ? 1 : 0) : 1;
      return `<span class="kd-pn">${esc(s.name)}</span><span class="kd-pv">${p ? `第 ${n} 个${p.title ? " · " + esc(p.title) : ""}` : "还没开始"}</span>
        <button class="btn sm" data-lesson="${esc(c.name)}" data-sec="${s.id}" data-n="${n}">调</button>`;
    }).join("");
    return `<div class="kd-kid"><div class="kd-h"><span class="kd-av">${esc(c.name.slice(0, 1))}</span>
        <span class="kd-name"><b>${esc(c.name)}</b><small>${c.voice ? `${c.samples} 段声音` : "还没录声音（认不出来，进度按设备记）"}</small></span>
        ${c.manual ? `<button class="btn sm danger" data-rm="${esc(c.name)}">删除</button>` : ""}</div>
      <div class="kd-row"><label>称呼<input class="in" data-call="${esc(c.name)}" value="${esc(c.call)}" placeholder="${esc(c.name)}" maxlength="12"></label>
        <label>年龄<input class="in" data-age="${esc(c.name)}" type="number" min="1" max="14" value="${c.age || ""}" placeholder="岁"></label></div>
      <div class="kd-chips"><span class="muted small">能用</span>${kidSecs().map((s) => `<button class="kd-chip ${on(s.id) ? "on" : ""}" data-kidsec="${esc(c.name)}" data-sec="${s.id}" title="${s.count ? "" : "这个分区还是空的"}">${esc(s.name)}${s.count ? "" : " · 空"}</button>`).join("")}</div>
      ${prog ? `<div class="kd-prog">${prog}</div>` : ""}</div>`;
  }
  function weekHtml() {
    const w = d.week, max = Math.max(10, ...w.days.map((x) => Math.max(x.talk, x.study)));
    return `<p class="kd-sum">${esc(w.summary)}</p>
      <div class="kd-week">${w.days.map((x) => `<div class="kd-day" title="${esc(Object.entries(x.devices).map(([k, v]) => `${k} ${v} 分`).join("、"))}">
        <span class="kd-bars"><i style="height:${Math.round(x.talk / max * 70)}px" title="聊了 ${x.talk} 分"></i><i class="s" style="height:${Math.round(x.study / max * 70)}px" title="学习陪伴 ${x.study} 分"></i></span>
        <small>${"日一二三四五六"[new Date(x.date + "T00:00").getDay()]}</small></div>`).join("")}</div>
      <div class="muted small kd-legend"><i></i>聊天　<i class="s"></i>学习陪伴　（${esc(w.from.slice(5))} – ${esc(w.to.slice(5))}，所有设备）</div>`;
  }
  function draw() {
    const r = d.rules, L = d.learn;
    root.innerHTML = `
    <div class="page-head"><div><h1>孩子和学习</h1><p class="sub">每个孩子能用哪些媒体分区、学到哪；全家的儿童模式；学一学的内容；这周的记录。设备上的「孩子和学习」和这里是同一份。</p></div></div>
    <div class="card panel sv-sec" data-tab="children" data-fold="children" data-fold-in="-"><div class="sv-head fold-h"><b>孩子</b><span class="fold-sum">${d.children.length ? d.children.map((c) => esc(c.call || c.name)).join("、") : "还没有"}</span><span class="muted small">「家人声音」里标了孩子的人自动出现；认出是他在说时用他的称呼、只放他能用的分区、按他记进度</span>
      <span class="sv-acts"><button class="btn sm" id="kd-add">＋ 手动加一个</button></span></div>
      ${d.children.length ? `<div class="kd-kids">${d.children.map(kidCard).join("")}</div>` : '<p class="muted small">还没有孩子：在设备的「设置 → 家人声音」录孩子的声音时勾上「孩子」，或者在这里手动加。</p>'}</div>
    <div class="card panel sv-sec" data-tab="rules" data-fold="rules" data-fold-in="-"><div class="sv-head fold-h"><b>儿童模式</b><span class="fold-sum">${d.devices.filter((x) => x.enabled).length} 台开着 · ${r.daily_minutes ? `每天 ${r.daily_minutes} 分钟` : "不限时"}${r.bedtime ? ` · ${esc(r.bedtime)} 后不陪聊` : ""}</span><span class="muted small">全家一份，每台设备取；设备上改了也写回这里，谁新听谁的</span></div>
      <div class="kd-rules"><label>每天最多聊<select class="in" id="kd-min">${[0, 15, 20, 30, 45, 60, 90, 120].map((m) => `<option value="${m}" ${r.daily_minutes === m ? "selected" : ""}>${m ? m + " 分钟" : "不限"}</option>`).join("")}
          ${[0, 15, 20, 30, 45, 60, 90, 120].includes(r.daily_minutes) ? "" : `<option value="${r.daily_minutes}" selected>${r.daily_minutes} 分钟</option>`}</select></label>
        <label>几点后不陪聊<input class="in" id="kd-bed" type="time" value="${esc(r.bedtime)}"></label>
        <label>声音<select class="in" id="kd-voice"><option value="child" ${r.voice === "child" ? "selected" : ""}>童声</option><option value="adult" ${r.voice === "adult" ? "selected" : ""}>大人的声音</option></select></label></div>
      <p class="muted small" style="margin:6px 0 10px">看视频也算在每天的时间里；到了睡觉时间歌和视频会停下（助眠声照放）。</p>
      ${d.devices.map((x) => `<div class="kd-dev"><b>${esc(x.name)}</b><span class="muted small">${x.enabled ? `${x.age} 岁 · 今天聊了 ${x.today} 分` : "没开"}</span>
        ${x.enabled ? `<input class="in kd-devage" type="number" min="1" max="14" value="${x.age}" data-devage="${esc(x.id)}" title="几岁">` : ""}
        <label class="switch" style="margin:0 0 0 auto"><input type="checkbox" data-dev="${esc(x.id)}" ${x.enabled ? "checked" : ""}></label></div>`).join("") || '<p class="muted small">还没有设备连过网关。</p>'}</div>
    <div class="card panel sv-sec" data-tab="learn" data-fold="learn" data-fold-in="-"><div class="sv-head fold-h"><b>学一学的内容</b><span class="pill ai-soft">AI 出题</span><span class="fold-sum">认字卡出到第 ${(L.char_pos || 0) + 1} 个 · 古诗 ${L.poems.length} 首</span><span class="muted small">设备点「学一学」时用；网关连不上时用设备自带的</span></div>
      <label class="kd-lab">认字卡（按顺序出，现在出到第 ${(L.char_pos || 0) + 1} 个）<textarea class="in kd-ta" id="kd-chars" rows="3">${esc(L.chars)}</textarea></label>
      <label class="kd-lab">古诗（一行一首，一轮里不重复）<textarea class="in kd-ta" id="kd-poems" rows="3">${esc(L.poems.join("\n"))}</textarea></label>
      <label class="kd-lab">口算<select class="in" id="kd-math">${Object.entries(d.math).map(([k, n]) => `<option value="${k}" ${L.math === k ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <label class="kd-lab">十万个为什么（一行一个，随机挑）<textarea class="in kd-ta" id="kd-why" rows="3">${esc(L.why.join("\n"))}</textarea></label>
      <div style="display:flex;justify-content:flex-end;margin-top:8px"><button class="btn primary" id="kd-learn-save">保存</button></div></div>
    <div class="card panel sv-sec" data-tab="week" data-fold="week" data-fold-in="-"><div class="sv-head fold-h"><b>这周</b><span class="fold-sum">聊了 ${d.week.talk} 分钟${d.week.study ? ` · 学习陪伴 ${d.week.study} 分钟` : ""}</span><span class="muted small">设备报上来的：聊了多久、学一学、学习陪伴、看了听了什么（只有分钟数、次数和名字，没有照片和聊天内容）</span></div>
      ${weekHtml()}</div>`;
    bind();
    tabify(root, [{ id: "all", label: "显示全部", all: true, def: true }, { id: "children", label: "孩子", icon: "kid", count: d.children.length || "" },
      { id: "rules", label: "儿童模式", icon: "shield", count: d.devices.filter((x) => x.enabled).length || "" },
      { id: "learn", label: "学一学", icon: "book" }, { id: "week", label: "这周", icon: "bars" }]);
  }
  function bind() {
    $("kd-add").onclick = async () => { const name = await ask("加一个孩子", { text: "还没录声音的也行。", ok: "加上", input: { placeholder: "名字" } }); if (name) save({ op: "add_child", name }, "加好了"); };
    root.querySelectorAll("[data-rm]").forEach((b) => (b.onclick = async () => { if (await ask(`删掉「${b.dataset.rm}」？`, { ok: "删掉", danger: true })) save({ op: "remove_child", name: b.dataset.rm }, "删掉了"); }));
    root.querySelectorAll("[data-call]").forEach((i) => (i.onchange = () => save({ op: "child", name: i.dataset.call, call: i.value.trim() }, "改好了")));
    root.querySelectorAll("[data-age]").forEach((i) => (i.onchange = () => save({ op: "child", name: i.dataset.age, age: +i.value || 0 }, "改好了")));
    root.querySelectorAll("[data-kidsec]").forEach((b) => (b.onclick = () => {
      const c = d.children.find((x) => x.name === b.dataset.kidsec), all = kidSecs().map((s) => s.id);
      let cur = c.sections === null ? all.slice() : c.sections.slice();
      cur = cur.includes(b.dataset.sec) ? cur.filter((x) => x !== b.dataset.sec) : [...cur, b.dataset.sec];
      save({ op: "child", name: c.name, sections: all.every((x) => cur.includes(x)) ? null : cur });
    }));
    root.querySelectorAll("[data-lesson]").forEach((b) => (b.onclick = async () => {
      const n = await ask("从第几个开始？", { ok: "保存", input: { type: "number", value: b.dataset.n } });
      if (n && +n > 0) save({ op: "progress", name: b.dataset.lesson, section: b.dataset.sec, lesson: +n }, `好，下次从第 ${+n} 个开始`);
    }));
    const rules = () => save({ op: "rules", daily_minutes: +$("kd-min").value, bedtime: $("kd-bed").value, voice: $("kd-voice").value }, "改好了：设备 20 分钟内跟上");
    $("kd-min").onchange = rules; $("kd-bed").onchange = rules; $("kd-voice").onchange = rules;
    root.querySelectorAll("[data-dev]").forEach((i) => (i.onchange = () => save({ op: "device", id: i.dataset.dev, enabled: i.checked }, i.checked ? "儿童模式打开了" : "儿童模式关了")));
    root.querySelectorAll("[data-devage]").forEach((i) => (i.onchange = () => save({ op: "device", id: i.dataset.devage, age: +i.value })));
    $("kd-learn-save").onclick = (e) => busy(e.target, () => save({ op: "learn", chars: $("kd-chars").value, math: $("kd-math").value,
      poems: $("kd-poems").value.split("\n"), why: $("kd-why").value.split("\n") }, "保存好了：下次学一学就用"));
  }
  draw();
}

// ---------- [xiaozhi-hub] 认人打招呼（设计画布第 57 块，core/agent/greetings.py） ----------
async function renderGreetings(root) {
  let d;
  try { d = await api("greetings"); } catch (e) { return; }
  const card = document.createElement("div");
  card.className = "card panel gr-card";
  const after = root.querySelector(".wa-card") || root.querySelector(".page-head");
  if (after) after.after(card); else root.prepend(card);
  const when = (t) => new Date(t * 1000).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  let cfg = { enabled: d.enabled, level: d.level, child: d.child.slice(), adult: d.adult.slice(), people: JSON.parse(JSON.stringify(d.people || {})) };
  const LEVEL_NAMES = { loose: "宽松", normal: "适中", strict: "严格" };
  const own = new Set(Object.keys(cfg.people).filter((n) => (cfg.people[n].lines || []).length));
  let dirty = false;
  const person = (n) => (cfg.people[n] = cfg.people[n] || { call: "", lines: [], off: false });
  const linesOf = (v) => v.split("\n").map((x) => x.trim()).filter(Boolean);
  const sample = (v) => {
    const p = cfg.people[v.name] || {}, call = (p.call || v.name).trim();
    const raw = (p.lines && p.lines.length) ? p.lines : cfg[v.child ? "child" : "adult"];
    return (raw[0] || "").replaceAll("{称呼}", call);
  };
  async function preview(btn, text) {
    if (!text) return toast("这个人设成只「叮」，没有要念的", true);
    await busy(btn, async () => {
      try {
        const r = await fetch("/admin/api/greetings/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
        if (!r.ok) { let m = "试听失败"; try { m = (await r.json()).error || m; } catch (e) {} throw new Error(m); }
        const a = new Audio(URL.createObjectURL(await r.blob()));
        await a.play();
      } catch (err) { toast(err.message, true); }
    });
  }
  function histRow(h) {
    const who = h.speaker ? `<b class="wa-win">${esc(h.speaker)} ${h.score}</b>`
      : `<span class="muted">${esc(h.why || "没认出")}${h.best ? `（最像 ${esc(h.best)} ${h.score}${h.second != null ? `，第二 ${h.second}` : ""}）` : ""}</span>`;
    const what = h.text ? (h.said === false ? '<span class="muted">接着就问了，没念</span>' : h.said ? `「${esc(h.text)}」`
        : `<span class="muted">「${esc(h.text)}」没念：复核下来不是唤醒词</span>`) : (h.speaker ? `<span class="muted">${esc(h.why)} → 叮</span>` : "→ 叮");
    return `<span class="small">${when(h.t)}</span><span class="small">${esc(h.device)}</span><span class="small">${who} → ${what}</span>`;
  }
  function draw() {
    const voices = d.voices || [];
    card.innerHTML = `<div class="wa-head"><b>认人打招呼</b><span class="muted small">喊「小麦小麦」时听出是家里的谁，用他的称呼打招呼；认不出、没把握或接着就问了，照旧只「叮」</span>
        <label class="switch" style="margin:0 0 0 auto"><input type="checkbox" id="gr-on" ${cfg.enabled ? "checked" : ""}><b>${cfg.enabled ? "开" : "关"}</b></label></div>
      ${d.available ? "" : '<div class="banner warn" style="margin-top:10px">网关上还没有声纹模型（models/voiceprint/），认不了人。</div>'}
      <div class="gr-body ${cfg.enabled ? "" : "off"}">
      <div class="gr-def"><label class="f">孩子的说法 <span class="sv-tag me">孩子</span><textarea class="in" id="gr-child" rows="3">${esc(cfg.child.join("\n"))}</textarea></label>
        <label class="f">大人的说法<textarea class="in" id="gr-adult" rows="3">${esc(cfg.adult.join("\n"))}</textarea></label></div>
      <p class="muted small" style="margin:4px 0 0">一行一句（最多 5 句、每句 30 字），随机念一句；{称呼} 换成下面每个人的称呼。每个人也可以单独写。</p>
      ${voices.length ? voices.map((v, i) => {
        const p = cfg.people[v.name] || {}, mine = own.has(v.name);
        return `<div class="gr-row" data-i="${i}"><span class="gr-av ${v.child ? "kid" : ""}">${esc(v.name.slice(0, 1))}</span>
          <span class="gr-who"><b>${esc(v.name)}</b>${v.child ? '<span class="sv-tag me">孩子</span>' : ""}<small>${v.samples} 段声音 · 在${esc(v.devices.join("、"))}录的</small></span>
          <label class="gr-call">称呼<input class="in" data-call value="${esc(p.call || "")}" placeholder="${esc(v.name)}" maxlength="12"></label>
          <span class="gr-lines">${p.off ? '<span class="muted small">不打招呼，只「叮」</span>' : mine
            ? `<textarea class="in" data-lines rows="2" placeholder="一行一句">${esc((p.lines || []).join("\n"))}</textarea>`
            : `<span class="muted small">用${v.child ? "孩子" : "大人"}的说法：「${esc(sample(v))}」</span>`}</span>
          <span class="sv-acts"><button class="btn sm" data-try>试听</button>${p.off ? "" : `<button class="btn sm" data-own>${mine ? "用默认的" : "自己写"}</button>`}
            <button class="btn sm danger" data-forget title="删掉这个人的声音（全家所有设备）">删除声音</button>
            <label class="switch" style="margin:0" title="${p.off ? "打开" : "关掉"}打招呼"><input type="checkbox" data-on ${p.off ? "" : "checked"}></label></span></div>`;
      }).join("") : '<p class="muted small" style="margin:10px 0 0">还没录家人声音：在设备的「设置 → 家人声音」里录（先说名字，再念三句，可以标孩子）。录一次，家里每台小麦都认得。</p>'}
      ${d.history.length ? `<div class="gr-hist"><span class="muted small">最近</span><span></span><span></span>${d.history.map(histRow).join("")}</div>` : ""}
      </div>
      <div class="wa-row">多像才叫名字 ${Object.keys(d.levels).map((k) => `<button class="btn sm ${k === cfg.level ? "primary" : ""}" data-level="${k}">${LEVEL_NAMES[k]} ${d.levels[k]}</button>`).join("")}
        <span class="muted small">最像的人要到这个分数、且比第二像的高 ${d.margin} 以上。常有别的孩子来家里玩就选「严格」（别的孩子的声音容易被认成自家孩子）；自家人老是只「叮」就选「宽松」或多录几段</span></div>
      <div class="actions" style="margin-top:10px"><span class="muted small">「最近」里能看到每次的分数。</span>
        <button class="btn ${dirty ? "primary" : ""}" id="gr-save">保存</button></div>`;
    bind();
  }
  const mark = () => { dirty = true; card.querySelector("#gr-save").classList.add("primary"); };
  function collect() {
    cfg.child = linesOf(card.querySelector("#gr-child").value);
    cfg.adult = linesOf(card.querySelector("#gr-adult").value);
    card.querySelectorAll(".gr-row").forEach((row) => {
      const v = d.voices[+row.dataset.i], p = person(v.name);
      p.call = row.querySelector("[data-call]").value.trim();
      const ta = row.querySelector("[data-lines]");
      if (ta) p.lines = linesOf(ta.value);
    });
  }
  function bind() {
    card.querySelector("#gr-on").onchange = (e) => { cfg.enabled = e.target.checked; collect(); draw(); mark(); };
    card.querySelectorAll("[data-level]").forEach((b) => (b.onclick = () => { collect(); cfg.level = b.dataset.level; draw(); mark(); }));
    card.querySelectorAll("textarea, input[data-call]").forEach((el) => (el.oninput = mark));
    card.querySelectorAll(".gr-row").forEach((row) => {
      const v = d.voices[+row.dataset.i];
      row.querySelector("[data-try]").onclick = (e) => { collect(); preview(e.target, (cfg.people[v.name] || {}).off ? "" : sample(v)); };
      const ownBtn = row.querySelector("[data-own]");
      if (ownBtn) ownBtn.onclick = () => { collect(); const p = person(v.name);
        if (own.has(v.name)) { own.delete(v.name); p.lines = []; } else { own.add(v.name); p.lines = (cfg[v.child ? "child" : "adult"]).slice(); }
        draw(); mark(); };
      row.querySelector("[data-on]").onchange = (e) => { collect(); person(v.name).off = !e.target.checked; draw(); mark(); };
      row.querySelector("[data-forget]").onclick = async () => {
        if (!(await ask(`删掉「${v.name}」的声音？`, { text: "家里每台小麦都不再认得这个人，要重新在设备上录。", ok: "删掉", danger: true }))) return;
        try { d = await api("greetings/forget-voice", { name: v.name }); draw(); toast(`删掉了「${v.name}」的声音`); } catch (err) { toast(err.message, true); }
      };
    });
    card.querySelector("#gr-save").onclick = (e) => busy(e.target, async () => {
      collect();
      try { d = await api("greetings", cfg); dirty = false; draw(); toast("保存好了：要念的话会先合成好，喊的时候不用等"); } catch (err) { toast(err.message, true); }
    });
  }
  draw();
}

// 「开 4 个 · 关 1 个」
const pdCount = (ov) => { const v = Object.values(ov || {}), on = v.filter(Boolean).length, off = v.length - on;
  return [on ? `开 ${on} 个` : "", off ? `关 ${off} 个` : ""].filter(Boolean).join(" · "); };

function openDeviceDrawer(id, root) {
  const d = dvData, x = d.devices.find((y) => y.device_id === id);
  if (!x) return;
  openDrawer(x.name || "没起名字的设备", "", (body) => {
    const tog = (key, on) => `<div class="seg" data-tog="${key}"><button type="button" data-v="inherit" class="${on ? "" : "on"}">跟着全局</button><button type="button" data-v="own" class="${on ? "on" : ""}">单独设</button></div>`;
    const ttsSel = x.tts || { entry: (d.options.tts[0] || {}).entry, voice: "" };
    const engineOf = (entry) => d.options.tts.find((t) => t.entry === entry) || d.options.tts[0];
    const voiceOptions = (e, cur) => e && e.voices.length ? e.voices.map((v) => `<option value="${esc(v.value)}" ${v.value === cur ? "selected" : ""}>${esc(v.name)}${v.group ? " · " + esc(v.group) : ""}</option>`).join("") : "";
    const pl = { ...(x.plugins || {}) };
    body.innerHTML = `
      <div class="dkv"><span>设备 ID</span><b class="mono" style="font-weight:400">${esc(x.device_id)}</b>
        <span>状态</span><b style="font-weight:400">${{ talking: "对话中", idle: "待机", offline: "离线" }[x.state]}${x.version ? " · 客户端 " + esc(x.version) : ""}</b></div>
      <div class="dv-sec"><div class="t">名字</div><div class="body"><input class="in" id="dv-name" maxlength="16" value="${esc(x.name)}" placeholder="比如 客厅小麦、儿童房"></div></div>
      <div class="dv-sec"><div class="t">默认模型 ${tog("model", !!x.model)}</div>
        <div class="body ${x.model ? "" : "hidden"}" data-body="model"><select class="in" id="dv-model">${d.options.models.map((m) => `<option value="${esc(m.entry)}" ${m.entry === x.model ? "selected" : ""}>${esc(m.label)}</option>`).join("")}</select>
          <p class="muted small" style="margin:6px 0 0">保存时这台设备立刻换过去；之后说「嗨 + 称呼」换走了照常记住。</p></div>
        <p class="muted small ${x.model ? "hidden" : ""}" data-inh="model" style="margin:6px 0 0">全局：${esc(d.global.model)}${x.remembered ? `；这台现在用 ${esc(x.remembered_label)}（叫名字换的）` : ""}</p></div>
      <div class="dv-sec"><div class="t">音色 ${tog("tts", !!x.tts)}</div>
        <div class="body ${x.tts ? "" : "hidden"}" data-body="tts">
          <div class="grid2" style="gap:8px"><select class="in" id="dv-engine">${d.options.tts.map((t) => `<option value="${esc(t.entry)}" ${t.entry === ttsSel.entry ? "selected" : ""}>${esc(t.label)}</option>`).join("")}</select>
          <span id="dv-voice-box"></span></div></div>
        <p class="muted small ${x.tts ? "hidden" : ""}" data-inh="tts" style="margin:6px 0 0">全局：${esc(d.global.tts_label)} · ${esc(d.global.voice)}</p></div>
      <div class="dv-sec"><div class="t">人设 ${tog("prompt", !!x.prompt)}</div>
        <div class="body ${x.prompt ? "" : "hidden"}" data-body="prompt"><div class="chips">${d.options.personas.map((p, i) => `<span class="chip" data-persona="${i}">${esc(p.label)}</span>`).join("")}</div>
          <textarea class="in" id="dv-prompt" maxlength="2000" placeholder="写这台设备的人设，比如：你叫小麦，是一个耐心的小老师……">${esc(x.prompt || "")}</textarea></div>
        <p class="muted small ${x.prompt ? "hidden" : ""}" data-inh="prompt" style="margin:6px 0 0">全局人设：${esc(d.global.prompt.slice(0, 60))}${d.global.prompt.length > 60 ? "…" : ""}</p></div>
      <div class="dv-sec"><div class="t">插件<span class="muted small" id="dv-pl-sum" style="font-weight:400;margin-left:auto"></span></div>
        <div class="body pd-list" id="dv-plugins"></div>
        <div style="display:flex;justify-content:flex-end;margin-top:4px"><button type="button" class="btn sm" id="dv-pl-reset">全部跟着全局</button></div></div>
      <div class="dv-sec"><div class="t">这台设备的数据</div><div class="body dkv">
        <span>住宅地址</span><b style="font-weight:400">${esc(x.data.home || "没设")}</b><span>儿童模式</span><b style="font-weight:400">${esc(x.data.kids)}</b>
        <span>家人声音</span><b style="font-weight:400">${x.data.voices} 人</b><span>聊天记录</span><b style="font-weight:400">${x.data.messages} 条 · 记忆 ${x.data.memory_chars} 字 <a href="#memory">去看 ›</a></b></div></div>
      <div class="actions"><span class="result" id="dv-result"></span><button class="btn danger" id="dv-forget">删除设备</button><button class="btn primary" id="dv-save">保存</button></div>`;
    const voiceBox = () => {
      const e = engineOf($("dv-engine").value), cur = $("dv-engine").value === ttsSel.entry ? ttsSel.voice : "";
      $("dv-voice-box").innerHTML = e && e.voices.length ? `<select class="in" id="dv-voice">${voiceOptions(e, cur)}</select>`
        : `<input class="in mono" id="dv-voice" value="${esc(cur)}" placeholder="音色名">`;
    };
    if (d.options.tts.length) { voiceBox(); $("dv-engine").onchange = voiceBox; }
    body.querySelectorAll("[data-tog]").forEach((sg) => sg.querySelectorAll("button").forEach((b) => (b.onclick = () => {
      sg.querySelectorAll("button").forEach((y) => y.classList.toggle("on", y === b));
      const own = b.dataset.v === "own", k = sg.dataset.tog;
      body.querySelector(`[data-body="${k}"]`).classList.toggle("hidden", !own);
      body.querySelector(`[data-inh="${k}"]`).classList.toggle("hidden", own);
    })));
    body.querySelectorAll("[data-persona]").forEach((c) => (c.onclick = () => { $("dv-prompt").value = d.options.personas[+c.dataset.persona].text; }));
    const drawPlugins = () => {
      $("dv-plugins").innerHTML = d.options.plugins.map((p) => {
        const g = d.global.plugins.includes(p.name), st = p.name in pl ? (pl[p.name] ? "on" : "off") : "inherit";
        return `<div class="pd-row ${st === "inherit" ? "" : "ch"}"><span><b>${esc(p.label)}</b><small>全局${g ? "开" : "关"}${p.needs_config ? " · 还没配置" : ""}</small></span>
          <div class="seg pd-seg" data-pl="${esc(p.name)}">${[["inherit", "跟着全局"], ["on", "开"], ["off", "关"]].map(([v, t]) =>
            `<button type="button" data-v="${v}" class="${st === v ? "on" : ""} ${v === "inherit" ? "inh" : ""}">${t}</button>`).join("")}</div></div>`;
      }).join("");
      $("dv-pl-sum").textContent = `全局开着 ${d.global.plugins.length} 个` + (Object.keys(pl).length ? ` · 这台${pdCount(pl)}` : "");
      $("dv-plugins").querySelectorAll(".pd-seg button").forEach((b) => (b.onclick = () => {
        const n = b.closest(".pd-seg").dataset.pl;
        if (b.dataset.v === "inherit") delete pl[n]; else pl[n] = b.dataset.v === "on";
        drawPlugins();
      }));
    };
    drawPlugins();
    $("dv-pl-reset").onclick = () => { Object.keys(pl).forEach((k) => delete pl[k]); drawPlugins(); };
    const own = (k) => body.querySelector(`[data-tog="${k}"] .on`).dataset.v === "own";
    $("dv-save").onclick = (e) => busy(e.target, async () => {
      const payload = { device: x.device_id, name: $("dv-name").value,
        model: own("model") ? $("dv-model").value : null,
        tts: own("tts") && $("dv-voice") ? { entry: $("dv-engine").value, voice: $("dv-voice").value.trim() } : null,
        prompt: own("prompt") ? $("dv-prompt").value : null,
        plugins: { ...pl } };
      try { const r = await api("device-settings", payload); toast(r.note); closeDrawer(); await renderDeviceSettings(root); }
      catch (err) { $("dv-result").innerHTML = `<span style="color:var(--err)">${esc(err.message)}</span>`; }
    });
    $("dv-forget").onclick = () => askDeleteDevice(x, async () => { closeDrawer(); await renderDeviceSettings(root); });
  });
}

// 删除设备确认框（设计画布第 37 块）：逐项列出删什么；在线的要输管理员密码（后端也校验）
function askDeleteDevice(x, done) {
  const online = x.state !== "offline", dt = x.data || {};
  const name = x.name ? `「${x.name}」` : "「没起名字」的设备";
  const trash = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6"/></svg>';
  const wrap = document.createElement("div");
  wrap.className = "ddlg-wrap";
  wrap.innerHTML = `<div class="ddlg" role="dialog" aria-modal="true" aria-label="删除设备">
    <div class="hd"><span class="ic">${trash}</span><b>删除${esc(name)}？</b></div>
    <div class="did">${esc(x.device_id)} · ${{ talking: "对话中", idle: "待机", offline: "离线" }[x.state] || ""}${x.version ? " · 客户端 " + esc(x.version) : ""}</div>
    <div class="list">
      <div class="row"><input type="checkbox" checked disabled><div><div>名字、单独设置、记住的模型</div><div class="s">一定会删</div></div></div>
      <label class="row"><input type="checkbox" id="dd-chat" checked><div><div>聊天记录和记忆</div><div class="s">${dt.messages || 0} 条记录 · 记忆 ${dt.memory_chars || 0} 字 · 拍照问答的照片</div></div></label>
      <label class="row"><input type="checkbox" id="dd-data" ${online ? "" : "checked"}><div><div>这台设备的其它数据</div><div class="s">住宅地址 ${esc(dt.home || "没设")} · 儿童模式 ${esc(dt.kids || "关")} · 家人声音 ${dt.voices || 0} 人 · 清单 ${dt.lists || 0} 项</div></div></label>
    </div>
    <div class="keep" id="dd-keep"></div>
    ${online ? `<div class="warn"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="flex:none;margin-top:2px"><path d="M12 3l9 16H3z"/><path d="M12 10v4M12 17h.01"/></svg><span>这台设备正连着网关。删除后它下一次对话起没有名字，所有设置都跟着全局。</span></div>
      <div class="pw"><label for="dd-pw">输入管理员密码确认</label><input class="in" id="dd-pw" type="password" autocomplete="current-password"><div class="em" id="dd-err"></div></div>`
      : '<div class="em" id="dd-err"></div>'}
    <div class="ft"><button class="btn" id="dd-no">取消</button><button class="btn go" id="dd-go">删除</button></div></div>`;
  document.body.appendChild(wrap);
  const q = (id) => wrap.querySelector("#" + id), close = () => { wrap.remove(); document.removeEventListener("keydown", onKey, true); };
  const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
  document.addEventListener("keydown", onKey, true);
  const sync = () => {
    q("dd-keep").textContent = (q("dd-chat").checked ? "" : "不删聊天记录的话，它还会留在设备列表里。") + "费用统计保留。设备以后再连上，会作为新设备出现。";
    if (online) q("dd-go").disabled = !q("dd-pw").value;
  };
  q("dd-chat").onchange = sync; if (online) { q("dd-pw").oninput = () => { q("dd-pw").classList.remove("bad"); q("dd-err").textContent = ""; sync(); }; }
  sync();
  wrap.onclick = (e) => { if (e.target === wrap) close(); };
  q("dd-no").onclick = close;
  q("dd-go").onclick = (e) => busy(e.target, async () => {
    try {
      const r = await api("device-settings/forget", { device: x.device_id, chat: q("dd-chat").checked, data: q("dd-data").checked,
                                                       ...(online ? { password: q("dd-pw").value } : {}) });
      close(); toast(r.deleted ? `已删除设备和 ${r.deleted} 条聊天记录` : "已删除设备"); await done();
    } catch (err) {
      q("dd-err").textContent = err.message;
      if (online) { q("dd-pw").classList.add("bad"); q("dd-pw").select(); }
    }
  });
  if (online) q("dd-pw").onkeydown = (e) => { if (e.key === "Enter" && q("dd-pw").value) q("dd-go").click(); };
  (online ? q("dd-pw") : q("dd-go")).focus();
}
