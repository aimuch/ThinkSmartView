/* 时钟屏保的钟面：大时钟、翻页时钟（待机页的「大时钟」「翻页时钟」样式；「纯黑」不画，背光关掉）。
   数字是自己画的 SVG（等粗线条），翻页时上半页翻下、下半页落定。
   钟面数字、图标、翻页动画的代码来自 fubin0478/thinksmart-view（GPL-3.0，monitor/web/home_overlay.js），
   外面这层接我们的待机页（app.js 的 standby）。
   Saver.mount(el)：在 el 里放钟面；Saver.render({face, portrait, date, lunar, wx, items, animate})。 */
window.Saver = (() => {
  const nEsc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  // 钟面数字自己画（等粗线条，像路牌字），不靠设备字体。svGlyph(字, 宽, 高, 笔画粗) 返回 SVG 内容
  const svGlyph = (() => {
    const n = v => Math.round(v * 10) / 10, K = .6;      // K：转角比正圆（.5523）略方
    const q = (ax, ay, cx, cy, bx, by) => `C${n(ax + (cx - ax) * K)} ${n(ay + (cy - ay) * K)} ${n(bx + (cx - bx) * K)} ${n(by + (cy - by) * K)} ${n(bx)} ${n(by)}`;
    const oval = (l, t, r, b) => { const mx = (l + r) / 2, my = (t + b) / 2; return `M${n(l)} ${n(my)}${q(l, my, l, t, mx, t)}${q(mx, t, r, t, r, my)}${q(r, my, r, b, mx, b)}${q(mx, b, l, b, l, my)}Z`; };
    const rect = (x0, y0, x1, y1) => `M${n(x0)} ${n(y0)}H${n(x1)}V${n(y1)}H${n(x0)}Z`;
    return (ch, W, H, S) => {
      const h = S / 2, L = h, R = W - h, T = h, B = H - h, M = W / 2, o = H * .011, rx = (R - L) / 2;
      let st = '', fl = '';                              // st：按中心线描边的部分；fl：直接填的部分
      const six = turn => {                              // 9 就是 6 转 180 度
        const f = turn ? (x, y) => [W - x, H - y] : (x, y) => [x, y];
        const Q = (a, c, b) => q(...f(...a), ...f(...c), ...f(...b)), P = (c, a) => { const [x, y] = f(...a); return `${c}${n(x)} ${n(y)}`; };
        const t6 = H * .392, my = (t6 + B) / 2, d = W * .03;
        const ry = rx * 1.06;
        return P('M', [L, my]) + Q([L, my], [L, t6], [M, t6]) + Q([M, t6], [R, t6], [R, my]) + Q([R, my], [R, B], [M, B]) + Q([M, B], [L, B], [L, my]) + 'Z'
          + P('M', [R - d, T + ry * .93]) + Q([R - d, T + ry * .93], [R - d, T], [M + W * .012, T]) + Q([M + W * .012, T], [L, T], [L, T + ry * 1.12]) + P('L', [L, my]);
      };
      if (ch === '0') {
        const ry = rx * 1.14;
        st = `M${n(L)} ${n(T + ry)}${q(L, T + ry, L, T, M, T)}${q(M, T, R, T, R, T + ry)}V${n(B - ry)}${q(R, B - ry, R, B, M, B)}${q(M, B, L, B, L, B - ry)}Z`;
      } else if (ch === '1') {
        const xs = W * .575, x0 = W * .2, y0 = H * .205;
        fl = rect(xs - h, o, xs + h, H - o) + `M${n(xs - h)} ${n(o)}H${n(xs)}V${n(o + S * 1.24)}L${n(x0)} ${n(y0 + S * 1.02)}V${n(y0)}Z`;
      } else if (ch === '2') {
        const d = W * .012, r = R - d, y = T + rx, x0 = W * .035, yb = H - o, fx = W * .355, fy = H * .735;
        const u0 = x0 + h * .55 - fx, v0 = yb - fy, ul = Math.hypot(u0, v0), ux = u0 / ul, uy = v0 / ul, nx = uy * h, ny = -ux * h;   // 斜腿的方向和半个笔画宽
        const lx = fx - nx, ly = fy - ny, gx = fx + nx, gy = fy + ny;
        st = `M${n(L + d)} ${n(T + rx * .96)}${q(L + d, T + rx * .96, L + d, T, M, T)}${q(M, T, r, T, r, y)}C${n(r)} ${n(y + H * .165)} ${n(fx - ux * H * .2)} ${n(fy - uy * H * .2)} ${n(fx)} ${n(fy)}`;
        fl = `M${n(lx - ux)} ${n(ly - uy)}L${n(x0)} ${n(ly + (x0 - lx) / ux * uy)}V${n(yb)}H${n(W * .985)}V${n(yb - S)}H${n(gx + (yb - S - gy) / uy * ux)}L${n(gx - ux)} ${n(gy - uy)}Z`;
      } else if (ch === '3') {
        const ym = H * .474, d = W * .035, m2 = M * .98, a = (ym - T) / 2, b = (B - ym) / 2, xb = W * .34;
        st = `M${n(L + d)} ${n(T + a * 1.02)}${q(L + d, T + a * 1.02, L + d, T, m2, T)}${q(m2, T, R - d, T, R - d, T + a)}${q(R - d, T + a, R - d, ym, m2, ym)}H${n(xb)}`
          + `M${n(xb)} ${n(ym)}H${n(m2)}${q(m2, ym, R, ym, R, ym + b)}${q(R, ym + b, R, B, M, B)}${q(M, B, L, B, L, B - b)}`;
      } else if (ch === '4') {
        const xs = W * .715, yb = H * .742, y0 = yb - h, y1 = yb + h, xl = W * .012, ox = xs - h * .55, oy = y0 + S * .12;
        const dx = xl - ox, dy = oy - o, len = Math.hypot(dx, dy), m = dy / dx, px = ox + dy / len * S, py = o - dx / len * S, xi = xs - h;   // 斜边内侧
        fl = `M${n(xs + h)} ${n(o)}V${n(y0)}H${n(W * .99)}V${n(y1)}H${n(xs + h)}V${n(H - o)}H${n(xi)}V${n(y1)}H${n(xl)}V${n(oy)}L${n(ox)} ${n(o)}Z`
          + `M${n(xi)} ${n(py + (xi - px) * m)}L${n(px + (y0 - py) / m)} ${n(y0)}H${n(xi)}Z`;
      } else if (ch === '5') {
        const xs = W * .062 + h, t5 = H * .405, my = (t5 + B) / 2, fat = S / W > .22, sag = S * (fat ? .18 : .46);
        const y0 = t5 + sag, cx = W * .12, cy = -sag * .8, cl = Math.hypot(cx, cy);
        const sx = xs + h + cy / cl * h;                 // 下面的弯从竖笔的右下角接出来
        st = `M${n(sx)} ${n(y0)}C${n(sx + cx)} ${n(y0 + cy)} ${n(M - W * .11)} ${n(t5)} ${n(M + W * .02)} ${n(t5)}${q(M + W * .02, t5, R, t5, R, my)}${q(R, my, R, B, M, B)}${q(M, B, L, B, L, B - (B - my) * .98)}`;
        const ye = fat ? H * .535 : y0 + cx / cl * h, e = xs + h, g = M + W * .02, i5 = t5 + h;   // 竖笔末端 ye：粗体落在翻页中缝下面一点，不和缝重合
        fl = rect(xs - h, o, W * .925, o + S) + rect(xs - h, o, e, ye)
          + `M${n(e - 1)} ${n(t5)}H${n(g)}V${n(i5)}C${n(g - (g - e) * .5)} ${n(i5)} ${n(e + (g - e) * .36)} ${n(i5 + (ye - i5) * .42)} ${n(e)} ${n(ye)}H${n(e - 1)}Z`;   // 内侧圆顺地接上弯
      } else if (ch === '6') st = six(false);
      else if (ch === '9') st = six(true);
      else if (ch === '7') {
        const x1 = W * .975, y0 = o + h, y1 = H - o;
        const lx = W * .24;
        let w = S; for (let i = 0; i < 4; i++) w = S * 1.03 / Math.sin(Math.atan2(y1 - y0, x1 - lx - w));   // 斜腿在底边上的宽度
        fl = `M${n(W * .03)} ${n(o)}H${n(x1)}V${n(y0)}L${n(lx + w)} ${n(y1)}H${n(lx)}L${n(x1 - w - (x1 - lx - w) / (y1 - y0) * h)} ${n(o + S)}H${n(W * .03)}Z`;
      } else if (ch === '8') st = oval(L + W * .04, T, R - W * .04, H * .474) + oval(L, H * .474, R, B);
      return (fl ? `<path d="${fl}" fill="currentColor"/>` : '') + (st ? `<path d="${st}" fill="none" stroke="currentColor" stroke-width="${n(S)}" stroke-linejoin="round"/>` : '');
    };
  })();
  // 样式 + 方向 → 数字的画布宽、高、笔画粗（显示时高度压到 .94，横笔比竖笔略细，看着才一样粗）
  const SV_GEO = { cl: [236, 421.3, 44], cp: [302, 491.5, 54], fl: [224, 400, 60], fp: [236, 393.6, 62] };
  const svGlyphs = new Map();
  const svPut = (el, val, geo) => {
    const sig = geo + val;
    if (!el || el.dataset.sig === sig) return;
    el.dataset.sig = sig;
    el.innerHTML = [...val].map(ch => {
      const k = geo + ch;
      if (!svGlyphs.has(k)) {
        const [W, H, S] = SV_GEO[geo], one = ch === '1';   // 「1」收窄，两个数字靠得匀
        svGlyphs.set(k, `<svg${one ? ' class="n1"' : ''} viewBox="${one ? W * .1 : 0} 0 ${one ? W * .66 : W} ${H}" preserveAspectRatio="none" aria-hidden="true">${svGlyph(ch, W, H, S)}</svg>`);
      }
      return svGlyphs.get(k);
    }).join('');
  };

  const svIcon = d => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
  const SV_CL = '<path d="M7 14.6h9.7a3.7 3.7 0 0 0 .5-7.37 5.4 5.4 0 0 0-10.35.9A3.25 3.25 0 0 0 7 14.6z"/>';
  const SV_WX = {
    sun: svIcon('<circle cx="12" cy="12" r="4.3"/><path d="M12 2.7v2.1M12 19.2v2.1M2.7 12h2.1M19.2 12h2.1M5.42 5.42l1.5 1.5M17.08 17.08l1.5 1.5M5.42 18.58l1.5-1.5M17.08 6.92l1.5-1.5"/>'),
    moon: svIcon('<path d="M20 14.3A8.3 8.3 0 1 1 9.7 4 6.7 6.7 0 0 0 20 14.3z"/>'),
    partly: svIcon('<path d="M12.6 7.5a3.7 3.7 0 1 1 5.6 3.9M16 1.9v1.3M22.2 7.6h-1.3M20.3 3.3l-.9.9M11.7 3.3l.9.9"/><path d="M6.4 20.3h8.9a3.4 3.4 0 0 0 .45-6.77 4.95 4.95 0 0 0-9.5.83 2.98 2.98 0 0 0 .15 5.94z"/>'),
    partlyN: svIcon('<path d="M20.9 9.5a4.7 4.7 0 0 1-2.8 2M12.4 6.7a4.8 4.8 0 0 1 4-3.8 3.9 3.9 0 0 0 4.5 6.6"/><path d="M6.4 20.3h8.9a3.4 3.4 0 0 0 .45-6.77 4.95 4.95 0 0 0-9.5.83 2.98 2.98 0 0 0 .15 5.94z"/>'),
    cloud: svIcon('<path d="M6.9 18.3h10.3a4 4 0 0 0 .53-7.96 5.85 5.85 0 0 0-11.2.98A3.5 3.5 0 0 0 6.9 18.3z"/>'),
    rain: svIcon(SV_CL + '<path d="M8.4 17.6l-1 2.7M12.4 17.6l-1 2.7M16.4 17.6l-1 2.7"/>'),
    thunder: svIcon(SV_CL + '<path d="M12.9 13.2l-2.5 4.1h3.4l-2 3.9"/>'),
    snow: svIcon(SV_CL + '<path stroke-width="2.5" d="M8 18.2h.01M12 20.2h.01M16 18.2h.01"/>'),
    fog: svIcon('<path d="M6.5 6.6h9M3.6 10.4h14.8M6 14.2h14.4M4.4 18h11.2"/>'),
    dust: svIcon('<path d="M3.4 9.4h10.4a2.6 2.6 0 1 0-2.5-3.3M3.4 13.1h14.8a2.6 2.6 0 1 1-2.5 3.3M3.4 16.8h7.4a2.1 2.1 0 1 1-2 2.7"/>'),
  };
  const SV_ALARM = svIcon('<circle cx="12" cy="13" r="7.3"/><path d="M12 9.2V13l2.7 1.7M4.1 5.7l2.6-2.2M19.9 5.7l-2.6-2.2"/>');
  const SV_MAIL = svIcon('<rect x="3.6" y="5.6" width="16.8" height="12.8" rx="2.6"/><path d="M4.7 7.5l7.3 5.7 7.3-5.7"/>');
  const SV_TIMER = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="13.5" r="7.5"/><path d="M12 10v3.5l2.5 1.5M9.5 3h5"/></svg>';

  const svCardHtml = id => `<div class="ts-sv-card" id="${id}">${['top', 'bot', 'ft', 'fb'].map(k => `<div class="ts-sv-half ts-sv-${k}"><span class="ts-sv-d"></span></div>`).join('')}<i class="ts-sv-pin-l" aria-hidden="true"></i><i class="ts-sv-pin-r" aria-hidden="true"></i></div>`;
  let svEl = null, svCH, svCM, svCardH, svCardM, svF1, svF2, svF3, svF4, svStage, svPill, svPillT = 0;
  const $ = id => document.getElementById(id);
  function mount(el) {
    svEl = el;
    el.innerHTML = `<div class="ts-sv-stage" id="tsSvStage">`
      + `<div class="ts-sv-classic"><span class="ts-sv-d ts-sv-hh" id="tsSvCH"></span><span class="ts-sv-col" aria-hidden="true"><i></i><i></i></span><span class="ts-sv-d ts-sv-mm" id="tsSvCM"></span></div>`
      + `<div class="ts-sv-flip">${svCardHtml('tsSvCardH')}${svCardHtml('tsSvCardM')}</div>`
      + `<div class="ts-sv-foot"><div class="ts-sv-fl"><div class="ts-sv-f1" id="tsSvF1"></div><div class="ts-sv-f2" id="tsSvF2"></div></div>`
      + `<div class="ts-sv-fr"><div class="ts-sv-f3" id="tsSvF3"></div><div class="ts-sv-f4" id="tsSvF4"></div></div></div>`
      + `</div><div class="ts-sv-pill" id="tsSvPill"></div>`;
    svStage = $('tsSvStage'); svCH = $('tsSvCH'); svCM = $('tsSvCM'); svCardH = $('tsSvCardH'); svCardM = $('tsSvCardM');
    svF1 = $('tsSvF1'); svF2 = $('tsSvF2'); svF3 = $('tsSvF3'); svF4 = $('tsSvF4'); svPill = $('tsSvPill');
  }
  function svSettleCards() {
    for (const c of [svCardH, svCardM]) {
      if (!c) continue;
      clearTimeout(c._ft); c._ft = 0;
      c.classList.remove('flipping');
      if (c.dataset.val && c.dataset.geo) {
        const botEl = c.querySelectorAll('.ts-sv-d')[1];
        if (botEl) svPut(botEl, c.dataset.val, c.dataset.geo);
      }
    }
  }
  function svFlipCard(card, val, geo, anim) {
    if (!card) return;
    const prev = card.dataset.val || '', same = card.dataset.geo === geo;
    if (prev === val && same) return;
    clearTimeout(card._ft); card._ft = 0;
    card.dataset.val = val; card.dataset.geo = geo;
    const els = [...card.querySelectorAll('.ts-sv-d')], [top, bot, ft, fb] = els;
    card.classList.remove('flipping');
    if (!prev || !same || !anim) { for (const el of els) svPut(el, val, geo); return; }
    svPut(top, val, geo); svPut(bot, prev, geo); svPut(ft, prev, geo); svPut(fb, val, geo);
    void card.offsetWidth;
    card.classList.add('flipping');
    card._ft = setTimeout(() => { card._ft = 0; svPut(bot, val, geo); card.classList.remove('flipping'); }, 700);
  }
  const svHtml = (el, html) => { if (el && el._h !== html) { el._h = html; el.innerHTML = html; } };
  const svItem = (ico, txt, hot = false) => `<span class="ts-sv-it${hot ? ' hot' : ''}">${ico}${nEsc(txt)}</span>`;
  // 天气名最多留 4 个字左右，竖屏的日期和天气才不会挤到一起
  const svWxName = t => (t.length > 4 ? t.replace('雷阵雨伴有冰雹', '雷雨冰雹').replace(/^.+到(?=.{2,})/, '').slice(0, 5) : t);
  // 我们的天气给的是中文天气名：认成钟面的线条图标
  function wxKind(text, night) {
    const t = String(text || '');
    if (/雷/.test(t)) return 'thunder';
    if (/雪|冰雹|雨夹雪/.test(t)) return 'snow';
    if (/雨/.test(t)) return 'rain';
    if (/雾|霾/.test(t)) return 'fog';
    if (/沙|尘/.test(t)) return 'dust';
    if (/阴/.test(t)) return 'cloud';
    if (/多云|少云|晴间/.test(t)) return night ? 'partlyN' : 'partly';
    if (/晴/.test(t)) return night ? 'moon' : 'sun';
    return t ? 'cloud' : '';
  }
  let lastShift = '';
  // face: big | flip | black；wx: {text, temp}；items: [{kind:'mail'|'timer'|'alarm', text, hot}]（最多两件）
  function render(o) {
    if (!svEl) return;
    const sty = o.face === 'big' ? 'classic' : o.face === 'flip' ? 'flip' : 'black';
    if (svEl.dataset.style !== sty) svEl.dataset.style = sty;
    svEl.classList.toggle('ts-portrait', !!o.portrait);
    svEl.classList.toggle('night', !!o.night);
    if (sty === 'black') { svSettleCards(); return; }
    const d = new Date(), pad = n => String(n).padStart(2, '0'), hh = pad(d.getHours()), mm = pad(d.getMinutes());
    const geo = (sty === 'flip' ? 'f' : 'c') + (o.portrait ? 'p' : 'l');
    if (sty === 'classic') { svPut(svCH, hh, geo); svPut(svCM, mm, geo); }
    else { svFlipCard(svCardH, hh, geo, !!o.animate); svFlipCard(svCardM, mm, geo, !!o.animate); }
    svHtml(svF1, nEsc(o.date || ''));
    svHtml(svF2, nEsc(o.lunar || ''));
    const w = o.wx, t = w && w.temp != null && w.temp !== '' ? String(Math.round(w.temp)) : '';
    svHtml(svF3, w && (w.text || t) ? (SV_WX[wxKind(w.text, d.getHours() >= 19 || d.getHours() < 6)] || '') + `<span>${nEsc(svWxName(String(w.text || '')))}</span>${t ? `<span>${t[0] === '-' ? '<i class="ts-sv-neg"></i>' : ''}${nEsc(t.replace(/^-/, ''))}°</span>` : ''}` : '');
    const ICON = { mail: SV_MAIL, timer: SV_TIMER, alarm: SV_ALARM };
    svHtml(svF4, (o.items || []).slice(0, 2).map(x => svItem(ICON[x.kind] || '', x.text, !!x.hot)).join(''));
    // 每 3 分钟整体挪几个像素，免得一直亮着的笔画在屏上留印
    const slot = Math.floor(d.getTime() / 180000), key = String(slot);
    if (svStage && key !== lastShift) {
      lastShift = key;
      svStage.style.setProperty('--sv-dx', ((slot * 5) % 13) - 6 + 'px');
      svStage.style.setProperty('--sv-dy', ((slot * 3) % 9) - 4 + 'px');
    }
  }
  function pill(msg) {
    if (!svPill) return;
    svPill.textContent = msg;
    svPill.classList.add('show');
    clearTimeout(svPillT);
    svPillT = setTimeout(() => { svPillT = 0; svPill.classList.remove('show'); }, 1500);
  }
  return { mount, render, pill, settle: svSettleCards };
})();
