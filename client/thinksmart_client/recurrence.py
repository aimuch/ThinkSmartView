"""设备本地日历。调度器和屏幕都用同一套日期标记，不依赖网关天气服务。"""
import calendar
import datetime as dt
from functools import lru_cache

from . import cn_workday


def keys_on(day):
    """一天能匹配的规则。周六调休仍是周六，但在「工作日」响。"""
    last = calendar.monthrange(day.year, day.month)[1]
    through = 31 if day.day == last else day.day
    return ('daily', 'workdays' if cn_workday.is_workday(day) else 'weekend',
            f'w{day.isoweekday()}', *(f'm{n}' for n in range(day.day, through + 1)))


def keys_for(rule):
    """闹钟用字典，播报和定时任务用字符串或星期列表。"""
    if isinstance(rule, dict):
        if rule['type'] == 'monthly':
            return (f"m{rule['day']}",)
        rule = rule['days'] if rule['type'] == 'weekly' else rule['type']
    if isinstance(rule, list):
        return tuple(f'w{n}' for n in rule)
    return (rule,)


def on_day(rule, day):
    if rule == 'daily':
        return True
    keys = keys_on(day)
    return any(key in keys for key in keys_for(rule))


@lru_cache(maxsize=2)
def calendar_view(first):
    """本月和下月每一天的标记。每月只生成一次，按月份缓存，不按闹钟数量增长。"""
    days, holidays = {}, {}
    for _ in range(2):
        month = first.strftime('%Y-%m')
        size = calendar.monthrange(first.year, first.month)[1]
        days[month] = [keys_on(first.replace(day=n)) for n in range(1, size + 1)]
        holidays[month] = cn_workday.month(first.year, first.month)
        first += dt.timedelta(days=size)
    return {'days': days, 'holidays': holidays}
