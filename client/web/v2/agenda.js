// 只读预览。下次响铃以设备为准，重复项只在今天到下月底之间展开，绝不创建新的闹钟。
function buildAgenda(ui, now) {
  const items = [], byDay = new Map();
  const monthKey = d => d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0');
  const holiday = d => ui.today?.holidays?.[monthKey(d)]?.[d.getDate()];
  const midnight = d => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const start = midnight(now), end = new Date(now.getFullYear(), now.getMonth() + 2, 1);
  const alarms = (ui.alarms?.items || []).filter(v => v.kind !== 'timer');
  const alarmKind = { alarm: '闹钟', reminder: '提醒', broadcast: '播报' };
  function add(at, title, sub, kind) {
    if (at > now) items.push({ at, title: title || kind, sub, kind });
  }
  for (const v of alarms) add(new Date(v.at * 1000), v.label, v.repeat, alarmKind[v.kind] || '提醒');
  const repeats = alarms.filter(v => v.rule && v.time);
  const broadcasts = (ui.broadcast?.items || []).filter(it => it.on);
  const tasks = ui.tasks?.tasks || [];
  const sleep = ui.status?.sleep, kids = ui.kids;
  // 每次按本地日期加一天。跨夏令时的一天可能不止或不足 24 小时。
  for (const d = new Date(start); d < end; d.setDate(d.getDate() + 1)) {
    const hd = holiday(d), weekday = d.getDay() || 7;
    const work = hd ? !hd.off : weekday <= 5;
    const matches = days => Array.isArray(days) ? days.includes(weekday)
      : days === 'workdays' ? work : days === 'weekend' ? !work : days === 'daily';
    const time = hm => {
      const [h, m] = String(hm).split(':').map(Number);
      const at = new Date(d);
      at.setHours(h, m, 0, 0);
      return at;
    };
    for (const v of repeats) {
      const r = v.rule;
      if (r.type === 'monthly') {
        if (d.getDate() !== Math.min(r.day, new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate())) continue;
      } else if (!matches(r.type === 'weekly' ? r.days : r.type)) continue;
      const at = time(v.time);
      // 贪睡时先显示再响的那一次，也保留下一次正常响铃。
      if (at.getTime() !== v.at * 1000 && at >= v.scheduled_at * 1000)
        add(at, v.label, v.repeat, alarmKind[v.kind] || '提醒');
    }
    for (const it of broadcasts) if (matches(it.days)) {
      const at = time(it.time), h = at.getHours();
      add(at, h < 12 ? '早安播报' : h >= 17 ? '晚间播报' : '定时播报', (it.text || '').replace(/^\S+\s/, ''), '播报');
    }
    for (const task of tasks) {
      if (task.days === 'once') {
        if (d.getTime() !== start) continue;
        const at = time(task.time);
        if (at <= now) at.setDate(at.getDate() + 1);
        add(at, task.prompt, '只一次', '定时任务');
      } else if (matches(task.days)) add(time(task.time), task.prompt, DAYS_TEXT[task.days], '定时任务');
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
