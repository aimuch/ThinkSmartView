"""国家放假安排：哪天放假、哪天调休上班（「工作日」按它算，日历上标「休」「班」）。

数据来自 lunar_python（6tail，MIT，随 fubin0478/thinksmart-view 一起搬来，在 ./lunar_python/）的 HolidayUtil，
目前到 2027 年；表里没有的年份按周一到周五算。
"""
import datetime

try:
    from .lunar_python.util.HolidayUtil import HolidayUtil
except Exception:          # 缺了就退回周一到周五
    HolidayUtil = None


def holiday(date):
    """(名字, 放假吗)，或 None（普通的一天）。例如 (国庆节, True)、(国庆节, False) = 国庆调休上班。"""
    if HolidayUtil is None:
        return None
    try:
        h = HolidayUtil.getHoliday(date.year, date.month, date.day)
    except Exception:
        return None
    return (h.getName(), not h.isWork()) if h else None


def is_workday(date):
    """要上班上学的日子：法定假日不算，调休上班的周末算。"""
    h = holiday(date)
    if h:
        return not h[1]
    return date.isoweekday() <= 5


def known(year):
    """这一年的放假安排表里有没有（没有就只能按周一到周五算）。"""
    if HolidayUtil is None:
        return False
    try:
        return bool(HolidayUtil.getHolidays(year))
    except Exception:
        return False


def month(year, mon):
    """这个月里放假、调休上班的日子：{日: {'name', 'off'}}。"""
    out = {}
    d = datetime.date(year, mon, 1)
    while d.month == mon:
        h = holiday(d)
        if h:
            out[d.day] = {'name': h[0], 'off': h[1]}
        d += datetime.timedelta(days=1)
    return out
