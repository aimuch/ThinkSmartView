// 只读预览。下次响铃以设备为准，重复项只在今天到下月底之间展开，绝不创建新的闹钟。
function buildAgenda(ui, now) {
  const items = [], byDay = new Map();
  const monthKey = d => d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0');
  const holiday = d => ui.calendar?.holidays?.[monthKey(d)]?.[d.getDate()];
  const midnight = d => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const start = midnight(now), end = new Date(now.getFullYear(), now.getMonth() + 2, 1);
  const alarms = (ui.alarms?.items || []).filter(v => v.kind !== 'timer');
  const alarmKind = { alarm: '闹钟', reminder: '提醒', broadcast: '播报' };
  function add(at, title, sub, kind) {
    if (at > now) items.push({ at, title: title || kind, sub, kind });
  }
  for (const v of alarms) add(new Date(v.at * 1000), v.label, v.repeat, alarmKind[v.kind] || '提醒');
  const repeats = alarms.filter(v => v.day_keys && v.time);
  const broadcasts = (ui.broadcast?.items || []).filter(it => it.on);
  const tasks = ui.tasks?.tasks || [];
  const sleep = ui.status?.sleep, kids = ui.kids;
  // 每次按本地日期加一天。跨夏令时的一天可能不止或不足 24 小时。
  for (const d = new Date(start); d < end; d.setDate(d.getDate() + 1)) {
    // 设备按调度器的规则生成日期标记。没有日历的演示页只展示每天和一次性安排。
    const keys = ui.calendar?.days?.[monthKey(d)]?.[d.getDate() - 1] || ['daily'];
    const matches = item => (item.day_keys || [item.days]).some(key => keys.includes(key));
    const time = hm => {
      const [h, m] = String(hm).split(':').map(Number);
      const at = new Date(d);
      at.setHours(h, m, 0, 0);
      return at;
    };
    for (const v of repeats) {
      if (!matches(v)) continue;
      const at = time(v.time);
      // 贪睡时先显示再响的那一次，也保留下一次正常响铃。
      if (at.getTime() !== v.at * 1000 && at >= v.scheduled_at * 1000)
        add(at, v.label, v.repeat, alarmKind[v.kind] || '提醒');
    }
    for (const it of broadcasts) if (matches(it)) {
      const at = time(it.time);
      add(at, it.label || '定时播报', (it.text || '').replace(/^\S+\s/, ''), '播报');
    }
    for (const task of tasks) {
      if (task.days === 'once') {
        if (d.getTime() !== start) continue;
        const at = time(task.time);
        if (at <= now) at.setDate(at.getDate() + 1);
        add(at, task.prompt, '只一次', '定时任务');
      } else if (matches(task)) add(time(task.time), task.prompt, DAYS_TEXT[task.days], '定时任务');
    }
    if (sleep?.enabled) add(time(sleep.start), '睡眠时段开始', '到 ' + sleep.end, '作息');
    if (kids?.enabled && kids.bedtime) add(time(kids.bedtime), '孩子该睡觉了', '儿童模式', '作息');
  }
  items.sort((a, b) => a.at - b.at);
  for (const item of items) {
    const key = midnight(item.at);
    if (!byDay.has(key)) byDay.set(key, []);
    byDay.get(key).push(item);
  }
  return { items, byDay, holiday, start, end };
}

// 两个月的索引只在输入变化、最近安排到点、跨日或时钟回拨时失效。
// SSE 消息整批替换对象。时钟使用本地的下一天零点，兼容夏令时。
function createAgendaCache() {
  let keys, data, until, last;
  return (ui, now) => {
    const inputs = [ui.alarms?.items, ui.broadcast, ui.tasks, ui.calendar,
      ui.status?.sleep?.enabled, ui.status?.sleep?.start, ui.status?.sleep?.end,
      ui.kids?.enabled, ui.kids?.bedtime, now.getTimezoneOffset()];
    const at = +now;
    if (!data || at < last || at >= until || inputs.some((x, i) => x !== keys[i])) {
      data = buildAgenda(ui, now);
      const midnight = +new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
      until = Math.min(midnight, data.items[0]?.at ?? Infinity);
      keys = inputs;
    }
    last = at;
    return data;
  };
}
