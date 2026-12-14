// 只索引设置里的静态标题，不把留言、Wi-Fi 名称等动态内容放进搜索。
(() => {
  const input = $('setQuery'), results = $('setResults'), matches = $('setMatches');
  const aliases = {
    屏幕亮度: '背光 调亮 自动亮度', 设备音量: '音量键 声音 喇叭 扬声器', 闹钟音量: '声音', 静音: '锁住 声音', 勿扰: '免打扰',
    自动熄屏: '息屏 关屏 常亮 走近亮屏', 屏幕方向: '旋转 横屏 竖屏 倒置',
    首页布局: '仪表盘 对话', 对话形象: '头像 照片 光球 形象库', 待机页: '屏保 相册 照片 时钟',
    WiFi: '无线网络 换网 密码', 'DNS 和代理': '域名 proxy', 蓝牙音箱: 'bluetooth 配对 声音',
    性能: 'CPU GPU 温度 存储 内存 网速', 学习陪伴: '坐姿 摄像头 学习记录', 'USB 接口': 'U盘',
    软件更新: '升级 版本 自动更新', 温柔叫醒: '鸟叫', 睡眠时段: '作息 晚安',
    闹钟和提醒: '倒计时 定时器', 定时播报: '天气播报 新闻 住宅地址 早安', 米家账号: '小米 登录 扫码',
    清单: '待办 购物', 家人声音: '声纹 认人', 视频对讲: '通话 自动接听', 儿童模式: '限时 睡觉',
    学一学: '认字 古诗 口算 十万个为什么', 回答的声音: '音色 复刻 TTS', 说完以后: '连续对话 接着听 追问',
    当前模型: '切换 大模型 LLM', 可以叫的: '称呼 别名', 接入的服务: '工作台 机柜 蓝牙灯 插件',
    聊天记录: '历史 清除 删除 记忆', 大模型费用: '账单 用量 token',
  };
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
        const terms = [label, ...(aliases[label] || '').split(' ')].map(normalize);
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
  function close(resume = true) {
    if (results.hidden) return;
    input.blur();
    input.value = '';
    results.hidden = $('setCancel').hidden = true;
    matches.replaceChildren();
    if (resume) perfMini();
  }
  function jump(el) {
    const pane = el.closest('.set-pane');
    const card = el.closest('.set-pane > div');
    const target = el.matches('.bright-head, .opt-text') ? el : card;
    if (!pane || !target || target.closest('[hidden]')) return toast('这项设置暂时不可用');
    close(false);
    clearMark();
    $('settings').classList.add('on');
    setPane(pane.dataset.pane);
    selected = target;
    target.classList.add('set-found');
    timer = setTimeout(clearMark, 2200);
    const panel = $('setPanel');
    panel.scrollTop += target.getBoundingClientRect().top - panel.getBoundingClientRect().top - 12;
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
    perfMini();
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
  new MutationObserver(() => {
    if (!$('settings').classList.contains('on')) { close(); clearMark(); }
  }).observe($('settings'), { attributes: true, attributeFilter: ['class'] });
})();
