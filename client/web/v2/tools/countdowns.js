/* 工具箱「倒数日」：考试、生日（可按农历）、纪念日、已经过了多少天。左边一张张卡片（还有几天、哪天、星期几、农历），右边加一条。
   后端是 toolbox.py 里来自 fubin0478/thinksmart-view 的 CountdownStore（/api/home/countdowns），农历换算用 lunar_python。 */
(() => {
  'use strict';
  const KINDS = [['once', '某一天'], ['yearly_solar', '每年（公历）'], ['yearly_lunar', '每年（农历）'], ['countup', '已经过了几天']];
  const CATS = [['exam', '考试'], ['birthday', '生日'], ['anniv', '纪念日'], ['life', '生活']];
  const LM = ['正', '二', '三', '四', '五', '六', '七', '八', '九', '十', '冬', '腊'];
  const LD = d => (d <= 10 ? '初' + '一二三四五六七八九十'[d - 1] : d < 20 ? '十' + '一二三四五六七八九'[d - 11] : d === 20 ? '二十' : d < 30 ? '廿' + '一二三四五六七八九'[d - 21] : '三十');
  const st = { data: null, form: null, busy: false, armed: '' };
  const q = id => document.getElementById(id);
  const e = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const today = () => { const d = new Date(); return { y: d.getFullYear(), m: d.getMonth() + 1, d: d.getDate() }; };
  const newForm = () => { const t = today(); return { title: '', kind: 'once', category: 'exam', who: '', y: t.y, m: t.m, d: t.d, lm: 1, ld: 1 }; };
  const dim = (y, m) => new Date(y, m, 0).getDate();

  async function call(path, body) {
    const r = await fetch(path, { method: body ? 'POST' : 'GET', cache: 'no-store',
      headers: body ? { 'Content-Type': 'application/json' } : undefined, body: body ? JSON.stringify(body) : undefined });
    const j = await r.json().catch(() => null);
    if (!r.ok || !j || j.ok === false) throw new Error((j && j.error) || '倒数日暂时用不了');
    return j;
  }
  async function load() {
    try { st.data = await call('/api/home/countdowns'); } catch (err) { toast(err.message); st.data = st.data || { items: [] }; }
    render();
  }
  async function act(path, body, ok) {
    if (st.busy) return;
    st.busy = true;
    try { await call(path, body); if (ok) toast(ok); st.data = await call('/api/home/countdowns'); } catch (err) { toast(err.message); }
    st.busy = false;
    render();
  }

  function cardHtml(it) {
    const up = it.kind === 'countup', n = Math.abs(it.days || 0);
    const big = up ? `第 <b class="num">${n + 1}</b> 天` : it.days === 0 ? '<b>就是今天</b>' : it.days < 0 ? `已过 <b class="num">${n}</b> 天` : `还有 <b class="num">${n}</b> 天`;
    const cat = (CATS.find(c => c[0] === it.category) || ['', ''])[1];
    return `<div class="cd-card cat-${e(it.category)}${it.pinned ? ' pinned' : ''}${it.days === 0 ? ' today' : ''}">
        <div class="cd-top"><span class="cd-cat">${e(cat)}${it.who ? ' · ' + e(it.who) : ''}</span>${it.pinned ? '<span class="cd-pin">置顶</span>' : ''}</div>
        <div class="cd-title">${e(it.title)}${it.anniv_label ? ` <small>${e(it.anniv_label)}</small>` : ''}</div>
        <div class="cd-big">${big}</div>
        <div class="cd-sub">${e(it.target_date || it.date || '')} ${e(it.weekday || '')}${it.lunar_str ? ' · ' + e(it.lunar_str) : ''}${it.rule_label ? ' · ' + e(it.rule_label) : ''}</div>
        <div class="cd-btns"><button class="md-btn" data-cpin="${e(it.id)}" data-on="${it.pinned ? '' : 1}" type="button">${it.pinned ? '取消置顶' : '置顶'}</button>
          <button class="md-btn${st.armed === it.id ? ' danger' : ''}" data-cdel="${e(it.id)}" type="button">${st.armed === it.id ? '确定删' : '删'}</button></div>
      </div>`;
  }

  function formHtml() {
    const f = st.form || (st.form = newForm());
    const chip = (attr, v, on, label) => `<button class="md-chip${on ? ' on' : ''}" ${attr}="${e(v)}" type="button">${e(label || v)}</button>`;
    const step = (key, label) => `<span class="md-step"><button class="md-chip" data-cstep="${key}" data-dv="-1" type="button">−</button><span class="num">${label}</span><button class="md-chip" data-cstep="${key}" data-dv="1" type="button">＋</button></span>`;
    const fam = (st.data && st.data.family) || [];
    let date = '';
    if (f.kind === 'once' || f.kind === 'countup') date = step('y', f.y + ' 年') + step('m', f.m + ' 月') + step('d', f.d + ' 日');
    else if (f.kind === 'yearly_solar') date = step('m', f.m + ' 月') + step('d', f.d + ' 日');
    else date = step('lm', '农历' + LM[f.lm - 1] + '月') + step('ld', LD(f.ld));
    return `<div class="md-h">加一个倒数日</div>
      <input class="md-in" id="cdTitle" type="text" maxlength="16" placeholder="名字，比如：中考、妈妈生日、结婚纪念日" data-kb-lang="zh" enterkeyhint="done" data-kb-enter="好了" autocomplete="off" spellcheck="false" value="${e(f.title)}">
      <div class="md-row"><span class="md-k">哪种</span><div class="md-chips">${KINDS.map(([k, n]) => chip('data-ckind', k, f.kind === k, n)).join('')}</div></div>
      <div class="md-row"><span class="md-k">日子</span><div class="md-chips">${date}</div></div>
      <div class="md-row"><span class="md-k">分类</span><div class="md-chips">${CATS.map(([k, n]) => chip('data-ccat', k, f.category === k, n)).join('')}</div></div>
      ${fam.length ? `<div class="md-row"><span class="md-k">谁的</span><div class="md-chips">${chip('data-cwho', '', !f.who, '不写')}${fam.map(w => chip('data-cwho', w, f.who === w)).join('')}</div></div>` : ''}
      <div class="md-actions"><button class="md-btn pri big" data-csave="1" type="button">加上</button></div>`;
  }

  function render() {
    const pane = q('tlCdPane');
    if (!pane) return;
    const kb = document.activeElement && document.activeElement.id === 'cdTitle';
    if (kb && st.form) st.form.title = document.activeElement.value;
    const items = (st.data && st.data.items) || [];
    pane.innerHTML = `<section class="tp-card cd-list">${items.length ? items.map(cardHtml).join('')
        : '<div class="md-empty"><b>还没有倒数日</b><span>考试、生日（可以按农历）、纪念日，加上以后这里倒着数</span></div>'}</section>
      <section class="tp-card md-side">${formHtml()}</section>`;
    if (kb) { const i = q('cdTitle'); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }
  }

  document.addEventListener('click', ev => {
    const pane = q('tlCdPane');
    if (!pane || !pane.contains(ev.target)) return;
    const b = ev.target.closest('button');
    if (!b) return;
    const f = st.form || (st.form = newForm()), d = b.dataset;
    const ti = q('cdTitle'); if (ti) f.title = ti.value;
    if (d.cpin) return act('/api/home/countdowns/pin', { id: d.cpin, pinned: !!d.on });
    if (d.cdel) {
      if (st.armed !== d.cdel) { st.armed = d.cdel; render(); setTimeout(() => { if (st.armed === d.cdel) { st.armed = ''; render(); } }, 3000); return; }
      st.armed = ''; return act('/api/home/countdowns/delete', { id: d.cdel }, '删掉了');
    }
    if (d.ckind) f.kind = d.ckind;
    if (d.ccat) f.category = d.ccat;
    if (d.cwho !== undefined) f.who = d.cwho;
    if (d.cstep) {
      const k = d.cstep, dv = +d.dv;
      if (k === 'y') f.y = Math.max(1950, Math.min(2099, f.y + dv));
      if (k === 'm') f.m = (f.m + dv + 11) % 12 + 1;
      if (k === 'lm') f.lm = (f.lm + dv + 11) % 12 + 1;
      if (k === 'ld') f.ld = (f.ld + dv + 29) % 30 + 1;
      const max = f.kind === 'yearly_solar' ? dim(2024, f.m) : dim(f.y, f.m);
      if (k === 'd') f.d = (f.d + dv + max - 1) % max + 1;
      f.d = Math.min(f.d, max);
    }
    if (d.csave) {
      if (!f.title.trim()) { toast('先写名字'); return; }
      const pad = n => String(n).padStart(2, '0');
      const body = { title: f.title.trim(), kind: f.kind, category: f.category, who: f.who };
      if (f.kind === 'once' || f.kind === 'countup') body.date = `${f.y}-${pad(f.m)}-${pad(f.d)}`;
      else if (f.kind === 'yearly_solar') { body.month = f.m; body.day = f.d; }
      else { body.lunar_month = f.lm; body.lunar_day = f.ld; }
      st.form = newForm();
      return act('/api/home/countdowns', body, '加上了');
    }
    render();
  });

  window.renderCountdowns = load;
})();
