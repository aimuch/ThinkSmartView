/* 工具箱「吃药提醒」：今天要吃的每一次（到点的排前面，点一下打卡）、加一种药（谁吃、饭前饭后、几点、每天 / 吃几天 / 隔几天）。
   后端是 toolbox.py 里来自 fubin0478/thinksmart-view 的 /api/home/checkins：建好的提醒同时是客户端的闹钟，到点像闹钟一样响、念出来。 */
(() => {
  'use strict';
  const WHO = ['大宝', '二宝', '爸爸', '妈妈', '爷爷', '奶奶'];
  const MEALS = ['饭后', '饭前', '空腹', '睡前', '不限'];
  const PRESET = ['07:30', '08:00', '12:30', '18:30', '19:00', '21:00'];
  const CYC = [['daily', '每天'], ['course', '吃几天'], ['every', '隔几天一次']];
  const st = { data: null, form: null, busy: false, armed: '' };
  const q = id => document.getElementById(id);
  const e = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const newForm = () => ({ id: '', title: '', who: WHO[0], meal: '饭后', times: ['08:00'], cyc: 'daily', days: 7 });

  async function call(body) {
    const r = await fetch('/api/home/checkins', { method: body ? 'POST' : 'GET', cache: 'no-store',
      headers: body ? { 'Content-Type': 'application/json' } : undefined, body: body ? JSON.stringify(body) : undefined });
    const j = await r.json().catch(() => null);
    if (!r.ok || !j || j.ok === false) throw new Error((j && j.error) || '吃药提醒暂时用不了');
    return j;
  }
  async function load() {
    try { st.data = await call(); } catch (err) { st.data = st.data || { items: [], today_log: {}, due_map: {} }; toast(err.message); }
    render();
  }
  async function act(body, ok) {
    if (st.busy) return;
    st.busy = true;
    try { st.data = await call(body); if (ok) toast(ok); } catch (err) { toast(err.message); }
    st.busy = false;
    render();
  }

  // 今天的每一次：[{item, hm, done, due}]，到点还没吃的在前，然后按时间
  function slots() {
    const d = st.data || {}, log = d.today_log || {}, due = d.due_map || {};
    const now = new Date(), nowHm = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
    const out = [];
    for (const it of d.items || []) {
      if (!it.enabled || it.active_today === false) continue;
      for (const hm of it.times || []) {
        const k = `${it.id}|${hm}`;
        if (!log[k] && due[k] === false && hm < nowHm && hm >= '04:00') continue;   // 今天加的时候已经过了这个点：从明天算
        out.push({ it, hm, done: log[k] || '', due: !!due[k] });
      }
    }
    return out.sort((a, b) => (!!a.done - !!b.done) || (b.due - a.due) || a.hm.localeCompare(b.hm));
  }

  function todayHtml() {
    const list = slots();
    if (!list.length) return `<div class="md-empty"><b>今天没有要吃的药</b><span>在右边加一种，到点会像闹钟一样响</span></div>`;
    return list.map(s => `<div class="md-slot${s.done ? ' done' : s.due ? ' due' : ''}">
        <span class="md-hm num">${e(s.hm)}</span>
        <span class="md-tx"><b>${e(s.it.title)}</b><small>${e(s.it.who)} · ${e(s.it.meal)}${s.done ? ` · ${e(s.done)} 吃过了` : s.due ? ' · 到点了' : ''}</small></span>
        <button class="md-btn${s.done ? '' : ' pri'}" data-punch="${e(s.it.id)}" data-slot="${e(s.hm)}" data-undo="${s.done ? 1 : ''}" type="button">${s.done ? '撤销' : '吃了'}</button>
      </div>`).join('');
  }

  function itemsHtml() {
    const items = (st.data && st.data.items) || [];
    if (!items.length) return '';
    return `<div class="md-h">全部 ${items.length} 种</div>` + items.map(it => {
      const cyc = it.cyc === 'course' ? `吃 ${it.days} 天` : it.cyc === 'every' ? `每 ${it.days} 天一次` : '每天';
      return `<div class="md-item${it.enabled ? '' : ' off'}">
          <span class="md-tx"><b>${e(it.title)}</b><small>${e(it.who)} · ${e(it.meal)} · ${e((it.times || []).join('、'))} · ${cyc}${it.course_done ? ' · 疗程结束了' : ''}${it.day_badge && it.day_badge !== cyc ? ' · ' + e(it.day_badge) : ''}</small></span>
          <button class="md-btn" data-edit="${e(it.id)}" type="button">改</button>
          <button class="md-btn" data-toggle="${e(it.id)}" type="button">${it.enabled ? '停' : '开'}</button>
          <button class="md-btn${st.armed === it.id ? ' danger' : ''}" data-del="${e(it.id)}" type="button">${st.armed === it.id ? '确定删' : '删'}</button>
        </div>`;
    }).join('');
  }

  function formHtml() {
    const f = st.form || (st.form = newForm());
    const chip = (attr, v, on, label) => `<button class="md-chip${on ? ' on' : ''}" ${attr}="${e(v)}" type="button">${e(label || v)}</button>`;
    return `<div class="md-h">${f.id ? '改这种药' : '加一种药'}</div>
      <input class="md-in" id="mdTitle" type="text" maxlength="20" placeholder="药名，比如：阿莫西林、维生素 D" data-kb-lang="zh" enterkeyhint="done" data-kb-enter="好了" autocomplete="off" spellcheck="false" value="${e(f.title)}">
      <div class="md-row"><span class="md-k">谁吃</span><div class="md-chips">${WHO.map(w => chip('data-who', w, f.who === w)).join('')}</div></div>
      <div class="md-row"><span class="md-k">怎么吃</span><div class="md-chips">${MEALS.map(m => chip('data-meal', m, f.meal === m)).join('')}</div></div>
      <div class="md-row"><span class="md-k">几点</span><div class="md-chips">${[...new Set([...PRESET, ...f.times])].sort().map(t => chip('data-time', t, f.times.includes(t))).join('')}
        <span class="md-step"><button class="md-chip" data-tstep="-30" type="button">−</button><span class="num">${e(f.times[f.times.length - 1] || '08:00')}</span><button class="md-chip" data-tstep="30" type="button">＋</button></span></div></div>
      <div class="md-row"><span class="md-k">多久</span><div class="md-chips">${CYC.map(([k, n]) => chip('data-cyc', k, f.cyc === k, n)).join('')}
        ${f.cyc === 'daily' ? '' : `<span class="md-step"><button class="md-chip" data-dstep="-1" type="button">−</button><span class="num">${f.days} 天</span><button class="md-chip" data-dstep="1" type="button">＋</button></span>`}</div></div>
      <div class="md-actions">${f.id ? '<button class="md-btn" data-cancel="1" type="button">不改了</button>' : ''}<button class="md-btn pri big" data-save="1" type="button">${f.id ? '保存' : '加上'}</button></div>`;
  }

  function render() {
    const pane = q('tlMedPane');
    if (!pane) return;
    const kb = document.activeElement && document.activeElement.id === 'mdTitle';
    if (kb && st.form) st.form.title = document.activeElement.value;
    const d = st.data || {};
    pane.innerHTML = `<section class="tp-card md-today"><div class="md-head"><b>今天</b><small>${e(d.total ? `吃了 ${d.done || 0} / ${d.total} 次` : '')}${d.due_now ? ` · ${d.due_now} 次到点了` : ''}</small></div>
        <div class="md-list">${todayHtml()}</div></section>
      <section class="tp-card md-side">${formHtml()}<div class="md-items">${itemsHtml()}</div></section>`;
    if (kb) { const i = q('mdTitle'); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }
  }

  function shiftTime(hm, dm) {
    const [h, m] = hm.split(':').map(Number), t = ((h * 60 + m + dm) % 1440 + 1440) % 1440;
    return `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`;
  }

  document.addEventListener('click', ev => {
    const pane = q('tlMedPane');
    if (!pane || !pane.contains(ev.target)) return;
    const b = ev.target.closest('button');
    if (!b) return;
    const f = st.form || (st.form = newForm());
    const ti = q('mdTitle'); if (ti) f.title = ti.value;
    const d = b.dataset;
    if (d.punch) return act({ action: d.undo ? 'unpunch' : 'punch', id: d.punch, slot: d.slot }, d.undo ? '' : '记下了');
    if (d.toggle) return act({ action: 'toggle', id: d.toggle });
    if (d.del) {
      if (st.armed !== d.del) { st.armed = d.del; render(); setTimeout(() => { if (st.armed === d.del) { st.armed = ''; render(); } }, 3000); return; }
      st.armed = ''; return act({ action: 'delete', id: d.del }, '删掉了');
    }
    if (d.edit) {
      const it = (st.data.items || []).find(x => x.id === d.edit);
      if (it) st.form = { id: it.id, title: it.title, who: it.who, meal: it.meal, times: [...(it.times || ['08:00'])], cyc: it.cyc || 'daily', days: it.days || 7 };
      return render();
    }
    if (d.cancel) { st.form = newForm(); return render(); }
    if (d.who) f.who = d.who;
    if (d.meal) f.meal = d.meal;
    if (d.time) { f.times = f.times.includes(d.time) ? f.times.filter(t => t !== d.time) : [...f.times, d.time].sort(); if (!f.times.length) f.times = [d.time]; }
    if (d.tstep) { const last = f.times[f.times.length - 1] || '08:00', n = shiftTime(last, +d.tstep); f.times = [...f.times.filter(t => t !== last), n].sort(); }
    if (d.cyc) f.cyc = d.cyc;
    if (d.dstep) f.days = Math.max(2, Math.min(90, f.days + +d.dstep));
    if (d.save) {
      if (!f.title.trim()) { toast('先写药名'); return; }
      const body = { action: f.id ? 'update' : 'create', id: f.id || undefined, title: f.title.trim(), who: f.who, meal: f.meal, times: f.times,
        cyc: f.cyc, days: f.cyc === 'daily' ? 0 : f.days };
      st.form = newForm();
      return act(body, body.action === 'create' ? '加上了，到点会响' : '改好了');
    }
    render();
  });

  let timer = 0;
  window.renderMeds = () => { load(); clearInterval(timer); timer = setInterval(() => { if (document.getElementById('toolPage').dataset.tool === 'meds' && !(document.activeElement && document.activeElement.id === 'mdTitle')) load(); }, 60000); };
  window.stopMeds = () => { clearInterval(timer); timer = 0; };
})();
