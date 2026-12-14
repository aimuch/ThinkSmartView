// 只索引设置里的静态标题，不把留言、Wi-Fi 名称等动态内容放进搜索。
(() => {
  const input = $('setQuery'), results = $('setResults'), matches = $('setMatches');
  const normalize = s => s.normalize('NFKC').toLowerCase().replace(/[\s‐‑-]/g, '');
  const entries = [];
  for (const pane of document.querySelectorAll('.set-pane')) {
    const name = pane.querySelector('.set-head h3').textContent;
    for (const card of pane.children) {
      if (!card.matches('.bright, .opt, .alarms-card, .blank-card, .upd')) continue;
      const titles = card.querySelectorAll(':scope > .bright-head > b, :scope > .mh-head > b, :scope > .opt-text > b, :scope > .opt > .opt-text > b');
      for (const title of titles) {
        const label = title.textContent.trim();
        const target = title === titles[0] ? card : title.parentElement;
        const terms = [label, ...(SET_ALIASES[label] || '').split(' ')].map(normalize);
        entries.push({ index: entries.length, target, label, name, pane: pane.dataset.pane, terms });
      }
    }
  }

  let selected, timer;
  function clearMark() {
    clearTimeout(timer);
    if (selected) selected.classList.remove('set-found');
    selected = null;
  }
  function close() {
    if (results.hidden) return;
    input.blur();
    input.value = '';
    results.hidden = $('setCancel').hidden = true;
    matches.replaceChildren();
  }
  function jump(el) {
    const pane = el.closest('.set-pane');
    const card = el.closest('.set-pane > div');
    const target = el.matches('.bright-head, .opt-text') ? el : card;
    if (!pane || !target || target.closest('[hidden]')) return toast('这项设置暂时不可用');
    close();
    clearMark();
    $('settings').classList.add('on');
    setPane(pane.dataset.pane, true);
    selected = target;
    target.classList.add('set-found');
    timer = setTimeout(clearMark, 2200);
    const panel = $('setPanel');
    const offset = target.getBoundingClientRect().top - panel.getBoundingClientRect().top;
    if (offset < 0 || offset > 12) panel.scrollTop += offset - 12;
  }
  window.openSettingCard = jump;

  function search() {
    if (!$('settings').classList.contains('on')) return;
    clearMark();
    const q = normalize(input.value);
    const hits = entries.filter(x => !x.target.closest('[hidden]') &&
      (!q || normalize(x.name) === q || x.terms.some(term => term.includes(q))));
    if (q) hits.sort((a, b) => Number(b.terms[0].includes(q)) - Number(a.terms[0].includes(q)));
    results.hidden = $('setCancel').hidden = false;
    $('setCount').textContent = !q ? '全部设置' : hits.length ? '找到 ' + hits.length + ' 项设置' : '没找到相关设置，试试「音量」「网络」或「唤醒词」';
    matches.innerHTML = hits.map(x => `<button data-match="${x.index}"><span class="set-ico"><svg viewBox="0 0 24 24" aria-hidden="true">${SET_ICONS[x.pane] || SET_ICONS.other}</svg></span>` +
      `<span><b>${esc(x.label)}</b><small>${esc(x.name)}</small></span><i aria-hidden="true">›</i></button>`).join('');
    results.scrollTop = 0;
  }
  input.addEventListener('focus', search);
  input.addEventListener('input', search);
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.isComposing && matches.children.length === 1) matches.firstElementChild.click();
  });
  $('settings').addEventListener('keydown', e => {
    if (e.key === 'Escape' && !results.hidden) { e.preventDefault(); close(); }
  });
  $('setCancel').addEventListener('click', () => close());
  $('settings').addEventListener('click', e => {
    const quick = e.target.closest('[data-jump]'), hit = e.target.closest('[data-match]');
    if (quick) jump($(quick.dataset.jump));
    if (hit) jump(entries[hit.dataset.match].target);
    if (e.target.closest('#setNav button')) clearMark();
  });
  $('nextAlarms').addEventListener('click', e => { if (e.target.closest('[data-schedule]')) jump($('alarmList')); });
  window.dismissSettingSearch = () => { close(); clearMark(); };
  new MutationObserver(() => {
    if (!$('settings').classList.contains('on')) { close(); clearMark(); }
  }).observe($('settings'), { attributes: true, attributeFilter: ['class'] });
})();
