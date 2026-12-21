"""工具箱的后端：英语词典（有道在线查词、发音）、48 个音标点读、生词本、两个孩子的课程表、汇率换算、
世界时钟（城市和各地天气）、吃药提醒（到点像闹钟一样响，点一下打卡）。

代码来自 fubin0478/thinksmart-view（GPL-3.0，device/home/thinksmart-home.py 的「学习工具箱」那一段和
它用到的几个小函数），接口路径不变（/api/home/...），前端 web/v2/tools/ 原样用它的 study_tools.js。
改动：放进客户端自己的 aiohttp 服务（register(app, client)）；状态存在 ~/.local/share/thinksmart-client/toolbox/；
插件开关都算开着；世界时钟的天气改经网关 /kiosk/weather?ll=（Open-Meteo，不用和风天气的 Key）；
吃药提醒建的闹钟走客户端自己的 /api/alarms。
"""
import asyncio
import collections
import concurrent.futures
import contextlib
import datetime as dt
import functools
import hashlib
import html
import json
import logging
import math
import os
import re
import secrets
import stat
import struct
import threading
import time
import zoneinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp
from aiohttp import web

LOG = logging.getLogger('toolbox')
_IO_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix='toolbox-io')
SHARE = Path(__file__).resolve().parent.parent / 'web' / 'v2' / 'tools'   # ipa/*.mp3
STATE = Path(os.environ.get('TOOLBOX_STATE', os.path.expanduser('~/.local/share/thinksmart-client/toolbox')))
CLIENT_API = os.environ.get('TOOLBOX_CLIENT_URL', 'http://127.0.0.1:8090')
SESSION = web.AppKey('toolbox_session', aiohttp.ClientSession)
_HUB = web.AppKey('toolbox_hub', object)


def _local_tz():
    try:
        return ZoneInfo(Path('/etc/timezone').read_text().strip() or 'Asia/Shanghai')
    except Exception:
        return ZoneInfo('Asia/Shanghai')


LOCAL_TZ = _local_tz()


_ENTITY_TAG = re.compile(r'(?:^|,)\s*(?:W/)?("[\x21\x23-\x7e\x80-\xff]*")\s*(?=,|$)')


def etag_matches(value: str | None, current: str) -> bool:
    """Weak comparison for If-None-Match against the selected representation."""
    if not value or not current:
        return False
    cur = current[2:] if current.startswith('W/') else current
    if value == current or value == cur:
        return True
    value = value.strip()
    if value == '*':
        return True
    return any(tag[1] == cur for tag in _ENTITY_TAG.finditer(value))



def _trim_idle_heap() -> bool:
    """上游在自己的进程里整理内存；这里和语音客户端同一个进程，不去打扰它。"""
    return False


def _read_regular_bytes(path, max_bytes, private=False):
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            raise OSError('not a bounded regular file')
        if private and (st.st_mode & 0o077) != 0 and st.st_uid == os.getuid():
            with contextlib.suppress(OSError):
                os.fchmod(fd, 0o600)
        chunks, rem = [], max_bytes + 1
        while rem > 0:
            b = os.read(fd, min(65536, rem))
            if not b:
                break
            chunks.append(b)
            rem -= len(b)
        raw = b''.join(chunks)
        if len(raw) > max_bytes:
            raise OSError('file too large')
        return raw
    finally:
        os.close(fd)


def _harden_private_dir(d):
    with contextlib.suppress(OSError):
        st = os.lstat(d)
        # 带粘滞位的是公用目录（/tmp）：以 root 跑测试时也不能把它收成 0700（2026-11-25 真发生过）
        if stat.S_ISDIR(st.st_mode) and not st.st_mode & stat.S_ISVTX and (st.st_mode & 0o077) != 0 and st.st_uid == os.getuid():
            os.chmod(d, 0o700)



def _write_private_json(path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _harden_private_dir(path.parent)
    tmp = path.parent / f'.{path.name}.{os.getpid()}.{threading.get_ident()}.tmp'
    created = False
    try:
        if path.is_symlink():
            raise OSError('refusing symlink')
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        created = True
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(json.dumps(obj, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        if path.is_symlink():
            raise OSError('refusing symlink')
        os.replace(tmp, path)
        created = False
    finally:
        if created:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)


def _reg_file_sig(path: Path):
    try:
        st = os.lstat(path)
        if stat.S_ISREG(st.st_mode):
            return (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        pass
    return None


async def _read_bounded(stream, max_bytes: int) -> bytes:
    if hasattr(stream, 'iter_chunked'):
        buf = bytearray()
        async for chunk in stream.iter_chunked(min(65536, max_bytes + 1)):
            buf.extend(chunk)
            if len(buf) > max_bytes:
                break
        return bytes(buf)
    return await stream.read(max_bytes + 1)


async def _get_json(session, url, timeout=2.0, max_bytes=262144, etag_box=None):
    hdrs = {'If-None-Match': etag_box['etag']} if etag_box and etag_box.get('etag') else None
    try:
        async with session.get(url, headers=hdrs, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            if r.status == 304 and etag_box and isinstance(etag_box.get('data'), dict):
                return etag_box['data']
            raw = await _read_bounded(r.content, max_bytes)
            if r.status != 200 or len(raw) > max_bytes:
                if etag_box is not None:
                    etag_box['etag'], etag_box['data'] = '', None
                return None
            data = json.loads(raw.decode('utf-8'))
            if not isinstance(data, dict):
                if etag_box is not None:
                    etag_box['etag'], etag_box['data'] = '', None
                return None
            if etag_box is not None:
                etag_box['etag'] = r.headers.get('ETag') or ''
                etag_box['data'] = data
            return data
    except Exception:
        if etag_box is not None:
            etag_box['etag'], etag_box['data'] = '', None
        return None


async def _post_json(session, url, body, timeout=5.0, headers=None, max_bytes=65536):
    try:
        async with session.post(url, json=body, headers=headers or {}, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            raw = await _read_bounded(r.content, max_bytes)
            try:
                data = json.loads(raw.decode('utf-8')) if raw and len(raw) <= max_bytes else None
            except ValueError:
                data = None
            return r.status, data if isinstance(data, dict) else None
    except asyncio.TimeoutError:
        return 504, None
    except Exception:
        return 0, None




def _tz_key(tz=None) -> str:
    """时区的 IANA 名字（上游走 thinksmart_tz；这里没有那个模块）。"""
    tz_obj = LOCAL_TZ if tz is None else tz
    return getattr(tz_obj, 'key', None) or str(tz_obj)


async def qweather_jwt_fast():
    """和风天气的 JWT：这里不用和风（weather_credentials 是空的），潮汐的实时天气走 Open-Meteo。"""
    return None


def qweather_headers(_key):
    return {}, ''


def _make_local_dt(day: dt.date, h: int, m: int, tz, s: int = 0, us: int = 0) -> dt.datetime:
    cand = dt.datetime(day.year, day.month, day.day, h, m, s, us, fold=0, tzinfo=tz)
    try:
        return cand.astimezone(dt.timezone.utc).astimezone(tz)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return cand


OM_FORECAST_URL = os.environ.get('HOME_OPEN_METEO_FORECAST_URL', 'https://api.open-meteo.com/v1/forecast')


_SHARED_SSL_CTX = None


def _get_ssl_ctx():
    global _SHARED_SSL_CTX
    if _SHARED_SSL_CTX is None:
        import ssl
        _SHARED_SSL_CTX = ssl.create_default_context()
    return _SHARED_SSL_CTX


def _finite_float(val) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


_OM_WMO_MAP = {
    0: ('晴', '100', '150'),
    1: ('晴间多云', '101', '151'),
    2: ('多云', '101', '151'),
    3: ('阴', '104', '104'),
    45: ('雾', '501', '501'),
    48: ('雾凇', '501', '501'),
    51: ('毛毛雨', '309', '309'),
    53: ('毛毛雨', '309', '309'),
    55: ('小雨', '305', '305'),
    56: ('冻雨', '313', '313'),
    57: ('冻雨', '313', '313'),
    61: ('小雨', '305', '305'),
    63: ('中雨', '306', '306'),
    65: ('大雨', '307', '307'),
    66: ('冻雨', '313', '313'),
    67: ('冻雨', '313', '313'),
    71: ('小雪', '400', '400'),
    73: ('中雪', '401', '401'),
    75: ('大雪', '402', '402'),
    77: ('米雪', '400', '400'),
    80: ('阵雨', '300', '350'),
    81: ('阵雨', '300', '350'),
    82: ('强阵雨', '301', '351'),
    85: ('阵雪', '407', '457'),
    86: ('大阵雪', '407', '457'),
    95: ('雷阵雨', '302', '302'),
    96: ('雷阵雨冰雹', '304', '304'),
    99: ('雷阵雨冰雹', '304', '304'),
}
_OM_WIND_DIRS = ('北风', '东北风', '东风', '东南风', '南风', '西南风', '西风', '西北风')
_OM_BEAUFORT = (1, 6, 12, 20, 29, 39, 50, 62, 75, 89, 103, 118)


def _om_wmo_info(code, *, is_day: bool = True, precip_mm=None, is_daily: bool = False) -> tuple[str, str]:
    cf = _finite_float(code)
    if cf is None:
        return '多云', ('101' if is_day else '151')
    ci = int(cf)
    # Open-Meteo daily code reflects the most severe hour; avoid labeling 0.1 mm trace drizzle as rain.
    if is_daily and ci in (51, 53, 55, 61, 80) and precip_mm is not None:
        pm = _finite_float(precip_mm)
        if pm is not None:
            if pm < 0.3:
                return '多云', ('101' if is_day else '151')
            if pm < 1.0:
                return '零星小雨', '309'
    txt, d_ic, n_ic = _OM_WMO_MAP.get(ci, ('多云', '101', '151'))
    return txt, (d_ic if is_day else n_ic)


def _om_wind_dir(deg) -> str:
    d = _finite_float(deg)
    if d is None:
        return ''
    return _OM_WIND_DIRS[round(d / 45.0) % 8]


def _om_wind_scale(kmh) -> str:
    v = _finite_float(kmh)
    if v is None:
        return ''
    v = max(0.0, v)
    lvl = next((i for i, top in enumerate(_OM_BEAUFORT) if v < top), 12)
    return str(lvl)


def _om_wind_pair(deg, kmh) -> tuple[str, str]:
    sc = _om_wind_scale(kmh)
    if sc == '0':
        return '无风', '0'
    return _om_wind_dir(deg), sc


def _om_num_str(val, digits: int = 0, lim: int = 6) -> str:
    if val is None or isinstance(val, bool):
        return ''
    f = _finite_float(val)
    if f is None:
        return ''
    if digits <= 0:
        iv = int(round(f))
        return str(0 if iv == 0 else iv)[:lim]
    rv = round(f, digits)
    if rv == 0:
        rv = 0.0
    return f'{rv:.{digits}f}'[:lim]



# 倒数日 / 纪念日 / 生日（CountdownStore，上游 4563-5362 行）用到农历
import calendar as _pycal   # noqa: E402
from .lunar_python import Lunar, LunarMonth, LunarYear, Solar   # noqa: E402
_ORIG_SOLAR = Solar
COUNTDOWN_PATH = STATE / 'countdowns.json'

FAMILY = ('爸爸', '妈妈', '大宝', '二宝', '爷爷', '奶奶')   # 倒数日「谁的」可选（上游写的是它自家的名字）
WEEK_CN = '一二三四五六日'
MAX_COUNTDOWNS = 60
CD_TITLE_MAX = 24
CD_KINDS = ('once', 'yearly_solar', 'yearly_lunar', 'countup')
CD_CATS = ('exam', 'birthday', 'anniv', 'life')
LUNAR_M_CN = ('', '正月', '二月', '三月', '四月', '五月', '六月', '七月', '八月', '九月', '十月', '冬月', '腊月')
LUNAR_D_CN = (
    '', '初一', '初二', '初三', '初四', '初五', '初六', '初七', '初八', '初九', '初十',
    '十一', '十二', '十三', '十四', '十五', '十六', '十七', '十八', '十九', '二十',
    '廿一', '廿二', '廿三', '廿四', '廿五', '廿六', '廿七', '廿八', '廿九', '三十',
)
_CN_DIG = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}


def _infer_cd_cat(title: str, kind: str) -> str:
    t = title or ''
    if any(k in t for k in ('生日', '生辰', '周岁', '寿', '诞辰')):
        return 'birthday'
    if any(k in t for k in ('考', '中考', '高考', '期末', '期中', '开学', '放假', '寒假', '暑假', '比赛', '竞赛', '报名', '答辩', '查分')):
        return 'exam'
    if any(k in t for k in ('纪念', '结婚', '领证', '相识', '恋爱', '在一起', '周年', '乔迁', '入职')):
        return 'anniv'
    return 'life'


def _solar_in_year(year: int, month: int, day: int) -> dt.date:
    if month == 2 and day == 29 and not _pycal.isleap(year):
        return dt.date(year, 2, 28)
    return dt.date(year, month, day)


def _lunar_occ_in_year(ly: int, lm: int, ld: int, is_leap: bool):
    if Lunar is None or LunarYear is None or LunarMonth is None:
        return None
    try:
        leap_m = LunarYear.fromYear(ly).getLeapMonth()
        eff_m = -lm if (is_leap and leap_m == lm) else lm
        m_obj = LunarMonth.fromYm(ly, eff_m)
        if m_obj is None:
            eff_m = lm
            m_obj = LunarMonth.fromYm(ly, eff_m)
        max_d = m_obj.getDayCount() if m_obj is not None else 29
        eff_d = min(max(1, ld), max_d)
        s = Lunar.fromYmd(ly, eff_m, eff_d).getSolar()
        return dt.date(s.getYear(), s.getMonth(), s.getDay())
    except Exception:
        return None


def _next_lunar_occ(today: dt.date, lm: int, ld: int, is_leap: bool):
    if Solar is None:
        return today, today.year
    base_ly = Solar.fromYmd(today.year, today.month, today.day).getLunar().getYear()
    best = None
    for ly in (base_ly - 1, base_ly, base_ly + 1, base_ly + 2):
        cand = _lunar_occ_in_year(ly, lm, ld, is_leap)
        if cand is not None and cand >= today:
            if best is None or cand < best[0]:
                best = (cand, ly)
    if best is not None:
        return best
    cand = _lunar_occ_in_year(base_ly, lm, ld, is_leap) or today
    return cand, base_ly


def _solar_lunar_str(d: dt.date) -> str:
    if Solar is None:
        return ''
    try:
        lu = Solar.fromYmd(d.year, d.month, d.day).getLunar()
        return f'农历{lu.getMonthInChinese()}月{lu.getDayInChinese()}'
    except Exception:
        return ''


def _parse_cn_num(s: str):
    s = (s or '').strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if s == '初十':
        return 10
    if s.startswith('初') and len(s) == 2 and s[1] in _CN_DIG:
        return _CN_DIG[s[1]]
    if s == '十':
        return 10
    if s == '二十' or s == '廿':
        return 20
    if s == '三十' or s == '卅':
        return 30
    if s.startswith('十') and len(s) == 2 and s[1] in _CN_DIG:
        return 10 + _CN_DIG[s[1]]
    if s.startswith('廿') and len(s) == 2 and s[1] in _CN_DIG:
        return 20 + _CN_DIG[s[1]]
    if s.startswith('卅') and len(s) == 2 and s[1] in _CN_DIG:
        return 30 + _CN_DIG[s[1]]
    if s.startswith('二') and len(s) >= 2 and '百' not in s:
        rest = s[2:] if s.startswith('二十') else s[1:]
        if len(rest) == 1 and rest in _CN_DIG:
            return 20 + _CN_DIG[rest]
    if all(ch in _CN_DIG for ch in s):
        val = 0
        for ch in s:
            val = val * 10 + _CN_DIG[ch]
        return val
    # Standard Chinese numerals 1..999 with 百 / 十 (e.g. 四十五, 九十, 一百, 一百零五, 一百二十, 两百)
    rem = s
    total = 0
    if '百' in rem:
        hp, rem = rem.split('百', 1)
        if len(hp) != 1 or hp not in _CN_DIG or _CN_DIG[hp] == 0:
            return None
        total += _CN_DIG[hp] * 100
        if not rem:
            return total
        if rem[0] in ('零', '〇'):
            rem = rem[1:]
            if not rem:
                return total
            if '十' not in rem:
                return (total + _CN_DIG[rem]) if (len(rem) == 1 and rem in _CN_DIG) else None
        elif len(rem) == 1 and rem in _CN_DIG:
            # Colloquial '一百五' -> 150
            return total + _CN_DIG[rem] * 10
    if '十' in rem:
        tp, up = rem.split('十', 1)
        if tp == '':
            tval = 1
        elif len(tp) == 1 and tp in _CN_DIG and _CN_DIG[tp] > 0:
            tval = _CN_DIG[tp]
        else:
            return None
        total += tval * 10
        if not up:
            return total
        if len(up) == 1 and up in _CN_DIG:
            return total + _CN_DIG[up]
        return None
    return None


def parse_lunar_spec(raw) -> tuple:
    """Parse Chinese/numeric lunar month-day text like '闰六月十五', '腊月廿八', '10-12', '十月12日' -> (m, d, leap)."""
    s = str(raw or '').strip()
    s = re.sub(r'^(?:(?:今年|明年|后年|每年|\d{4}\s*年?)\s*)*(?:农历|阴历|旧历)?\s*', '', s)
    s = s.replace('农历', '').replace('阴历', '').replace('旧历', '').strip()
    if not s:
        raise ValueError('农历日期不能为空')
    is_leap = False
    if s.startswith('闰'):
        is_leap = True
        s = s[1:].strip()
    m_num = re.fullmatch(r'(\d{1,2})[-/.月](\d{1,2})[日号]?', s)
    if m_num:
        lm, ld = int(m_num.group(1)), int(m_num.group(2))
        if 1 <= lm <= 12 and 1 <= ld <= 30:
            return lm, ld, is_leap
        raise ValueError('农历月日超出范围')
    m_map = {'正': 1, '一': 1, '元': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6,
             '七': 7, '八': 8, '九': 9, '十': 10, '十一': 11, '冬': 11, '十二': 12, '腊': 12}
    if '月' in s:
        mp, dp = s.split('月', 1)
        mp = mp.strip()
        dp = dp.strip().rstrip('日号')
        lm = int(mp) if mp.isdigit() else m_map.get(mp)
        ld = _parse_cn_num(dp)
        if lm and ld and 1 <= lm <= 12 and 1 <= ld <= 30:
            return lm, ld, is_leap
    raise ValueError('没听清农历几月几日，例如“农历十月十二”')


def convert_calendar_preview(cal: str, y: int, m: int, d: int, is_leap: bool = False, today: dt.date = None, yearly_rule: bool = False) -> dict:
    today = today or dt.datetime.now(_local_tz()).date()
    y = max(1920, min(2099, int(y)))
    m = max(1, min(12, int(m)))
    if cal == 'lunar':
        if Solar is None or Lunar is None or LunarYear is None or LunarMonth is None:
            raise ValueError('农历组件不可用')
        leap_in_year = LunarYear.fromYear(y).getLeapMonth()
        if yearly_rule:
            max_d = 30
            eff_d = max(1, min(int(d), 30))
            eff_leap = bool(is_leap)
            next_occ, next_occ_ly = _next_lunar_occ(today, m, eff_d, eff_leap)
            sd = next_occ
            occ_ly = next_occ_ly
        else:
            eff_leap = bool(is_leap and leap_in_year == m)
            eff_m = -m if eff_leap else m
            m_obj = LunarMonth.fromYm(y, eff_m)
            max_d = m_obj.getDayCount() if m_obj is not None else 29
            eff_d = max(1, min(int(d), max_d))
            lu = Lunar.fromYmd(y, eff_m, eff_d)
            so = lu.getSolar()
            sd = dt.date(so.getYear(), so.getMonth(), so.getDay())
            next_occ, next_occ_ly = _next_lunar_occ(today, m, eff_d, eff_leap)
            occ_ly = y
        base_lu_lbl = f'农历{"闰" if eff_leap else ""}{LUNAR_M_CN[m]}{LUNAR_D_CN[eff_d]}'
        if hasattr(Solar, 'fromYmd'):
            ny_lu = Solar.fromYmd(next_occ.year, next_occ.month, next_occ.day).getLunar()
            ny_rm = ny_lu.getMonth()
            ny_lbl = f'农历{"闰" if ny_rm < 0 else ""}{LUNAR_M_CN[abs(ny_rm)]}{LUNAR_D_CN[ny_lu.getDay()]}'
        else:
            ny_lbl = base_lu_lbl
        return {
            'ok': True, 'cal': 'lunar',
            'solar': sd.isoformat(), 'solar_y': sd.year, 'solar_m': sd.month, 'solar_d': sd.day,
            'weekday': '星期' + WEEK_CN[sd.weekday()],
            'lunar_y': occ_ly, 'lunar_m': m, 'lunar_d': eff_d, 'lunar_leap': eff_leap,
            'leap_month_in_year': leap_in_year, 'max_days': max_d,
            'lunar_label': base_lu_lbl,
            'days_from_today': (sd - today).days,
            'next_yearly_solar': next_occ.isoformat(),
            'next_yearly_days': (next_occ - today).days,
            'next_yearly_occ_year': next_occ_ly,
            'next_yearly_lunar_label': ny_lbl,
        }
    max_d = (29 if m == 2 else _pycal.monthrange(2024, m)[1]) if yearly_rule else _pycal.monthrange(y, m)[1]
    eff_d = max(1, min(int(d), max_d))
    cand_yr = _solar_in_year(today.year, m, eff_d)
    if cand_yr < today:
        cand_yr = _solar_in_year(today.year + 1, m, eff_d)
    sd = cand_yr if yearly_rule else dt.date(y, m, eff_d)
    lu_y, lu_m, lu_d, lu_leap, leap_in_y, lu_lbl, ny_lbl = sd.year, m, sd.day, False, 0, '', ''
    if Solar is not None and hasattr(Solar, 'fromYmd'):
        lu = Solar.fromYmd(sd.year, sd.month, sd.day).getLunar()
        raw_lm = lu.getMonth()
        lu_y, lu_m, lu_d, lu_leap = lu.getYear(), abs(raw_lm), lu.getDay(), (raw_lm < 0)
        leap_in_y = LunarYear.fromYear(lu_y).getLeapMonth() if LunarYear is not None else 0
        lu_lbl = f'农历{"闰" if lu_leap else ""}{LUNAR_M_CN[lu_m]}{LUNAR_D_CN[lu_d]}'
        if cand_yr == sd:
            ny_lbl = lu_lbl
        else:
            ny_lu = Solar.fromYmd(cand_yr.year, cand_yr.month, cand_yr.day).getLunar()
            ny_rm = ny_lu.getMonth()
            ny_lbl = f'农历{"闰" if ny_rm < 0 else ""}{LUNAR_M_CN[abs(ny_rm)]}{LUNAR_D_CN[ny_lu.getDay()]}'
    return {
        'ok': True, 'cal': 'solar',
        'solar': sd.isoformat(), 'solar_y': sd.year, 'solar_m': m, 'solar_d': eff_d if yearly_rule else sd.day,
        'weekday': '星期' + WEEK_CN[sd.weekday()],
        'lunar_y': lu_y, 'lunar_m': lu_m, 'lunar_d': lu_d, 'lunar_leap': lu_leap,
        'leap_month_in_year': leap_in_y, 'max_days': max_d,
        'lunar_label': lu_lbl,
        'days_from_today': (sd - today).days,
        'next_yearly_solar': cand_yr.isoformat(),
        'next_yearly_days': (cand_yr - today).days,
        'next_yearly_occ_year': cand_yr.year,
        'next_yearly_lunar_label': ny_lbl,
    }


_CD_MILESTONES = (7, 21, 30, 50, 100, 200, 365, 500, 1000)


def _cd_span_and_progress(kind: str, days: int, today: dt.date, target_iso: str, created_at: float) -> tuple:
    """Return (span_hint, progress_pct, progress_label) with 0..100 integer-friendly float."""
    if kind == 'countup':
        if days < 0:
            ad = abs(days)
            return (f'{ad} 天后开始', 0, f'将于 {target_iso} 开始累计')
        nxt = next((m for m in _CD_MILESTONES if m > days), ((days // 365) + 1) * 365)
        prev = 0
        for m in _CD_MILESTONES:
            if m <= days:
                prev = m
            else:
                break
        if days >= 1000 and prev == 1000:
            prev = (days // 365) * 365
        span_len = max(1, nxt - prev)
        pct = max(4, min(100, round((days - prev) * 100 / span_len)))
        rem = nxt - days
        if days in _CD_MILESTONES or (days >= 365 and days % 365 == 0):
            hint = f'已达成 {days} 天里程碑'
            plbl = f'里程碑达成 · 下一目标 {nxt} 天'
            pct = 100
        else:
            hint = f'距 {nxt} 天还差 {rem} 天'
            plbl = f'下一里程碑 {nxt} 天 · 还差 {rem} 天'
        return (hint, pct, plbl)

    if days == 0:
        return ('就是今天', 100, '今天到期 · 重要日子')
    if days < 0:
        ad = abs(days)
        hint = '昨天' if ad == 1 else ('前天' if ad == 2 else f'已过去 {ad} 天')
        return (hint, 100, f'目标日已过去 {ad} 天')

    if days == 1:
        hint = '明天'
    elif days == 2:
        hint = '后天'
    elif days < 14:
        hint = f'{days} 天后'
    elif days < 60:
        w, r = divmod(days, 7)
        hint = f'约 {w} 周' + (f' {r} 天' if r else '')
    else:
        mo, r = divmod(days, 30)
        wk = round(days / 7)
        hint = f'约 {mo} 个月' + (f' {r} 天' if r >= 3 else '') + f' · {wk} 周'

    if kind.startswith('yearly_'):
        pct = max(4, min(99, round(max(0, 365 - min(365, days)) * 100 / 365)))
        plbl = f'年度周期进度 · 还有 {days} 天（{hint}）'
    else:
        created_d = today
        if created_at and created_at > 946684800:
            try:
                created_d = dt.datetime.fromtimestamp(created_at, _local_tz()).date()
            except (OSError, OverflowError, ValueError):
                created_d = today
        tgt_d = dt.date.fromisoformat(target_iso)
        total_d = (tgt_d - created_d).days
        if total_d > days and total_d >= 2:
            done_d = total_d - days
            pct = max(4, min(99, round(done_d * 100 / total_d)))
            plbl = f'自添加已走过 {done_d}/{total_d} 天 · 剩余 {hint}'
        else:
            pct = max(6, min(96, round(max(0, 100 - min(95, days)))))
            plbl = f'距离目标还有 {days} 天（{hint}）'
    return (hint, pct, plbl)


def _enrich_cd(item: dict, today: dt.date) -> dict:
    kind = item.get('kind') or 'once'
    cat = item.get('category') if item.get('category') in CD_CATS else _infer_cd_cat(item.get('title', ''), kind)
    start_year = item.get('start_year') if type(item.get('start_year')) is int else None
    created_at = float(item.get('created_at') or 0.0)
    anniv_num = None
    anniv_label = ''
    if kind == 'yearly_solar':
        m = int(item.get('month') or 1)
        d = int(item.get('day') or 1)
        cand = _solar_in_year(today.year, m, d)
        if cand < today:
            cand = _solar_in_year(today.year + 1, m, d)
        days = (cand - today).days
        target_iso = cand.isoformat()
        rule_lbl = f'每年公历 {m}月{d}日'
        lunar_s = _solar_lunar_str(cand)
        if start_year and cand.year > start_year:
            anniv_num = cand.year - start_year
            anniv_label = f'{anniv_num}{"周岁" if cat == "birthday" else "周年"}'
        wk = '星期' + WEEK_CN[cand.weekday()]
    elif kind == 'yearly_lunar':
        lm = int(item.get('lunar_month') or 1)
        ld = int(item.get('lunar_day') or 1)
        lp = bool(item.get('lunar_leap'))
        cand, occ_ly = _next_lunar_occ(today, lm, ld, lp)
        days = (cand - today).days
        target_iso = cand.isoformat()
        rule_lbl = f'每年农历{"闰" if lp else ""}{LUNAR_M_CN[lm]}{LUNAR_D_CN[ld]}'
        lunar_s = _solar_lunar_str(cand) or f'农历{"闰" if lp else ""}{LUNAR_M_CN[lm]}{LUNAR_D_CN[ld]}'
        if start_year and occ_ly > start_year:
            anniv_num = occ_ly - start_year
            anniv_label = f'{anniv_num}{"周岁" if cat == "birthday" else "周年"}'
        wk = '星期' + WEEK_CN[cand.weekday()]
    elif kind == 'countup':
        orig = dt.date.fromisoformat(item['date'])
        days = (today - orig).days
        target_iso = orig.isoformat()
        rule_lbl = f'起始日 {target_iso}'
        lunar_s = _solar_lunar_str(orig)
        if days >= 365:
            yrs = days // 365
            anniv_num = yrs
            anniv_label = f'满{yrs}年'
        wk = '星期' + WEEK_CN[orig.weekday()]
    else:
        tgt = dt.date.fromisoformat(item['date'])
        days = (tgt - today).days
        target_iso = tgt.isoformat()
        rule_lbl = '单次倒数'
        lunar_s = _solar_lunar_str(tgt)
        wk = '星期' + WEEK_CN[tgt.weekday()]
    span_hint, prog_pct, prog_lbl = _cd_span_and_progress(kind, days, today, target_iso, created_at)
    return {
        'id': item['id'],
        'title': item['title'],
        'kind': kind,
        'category': cat,
        'pinned': bool(item.get('pinned')),
        'who': item.get('who') or '',
        'date': item.get('date') or '',
        'month': int(item.get('month') or 0),
        'day': int(item.get('day') or 0),
        'lunar_month': int(item.get('lunar_month') or 0),
        'lunar_day': int(item.get('lunar_day') or 0),
        'lunar_leap': bool(item.get('lunar_leap')),
        'start_year': start_year,
        'created_at': created_at,
        'target_date': target_iso,
        'days': days,
        'weekday': wk,
        'lunar_str': lunar_s,
        'rule_label': rule_lbl,
        'anniv_num': anniv_num,
        'anniv_label': anniv_label,
        'span_hint': span_hint,
        'progress_pct': prog_pct,
        'progress_label': prog_lbl,
    }


def _cd_sort_key(e: dict):
    active = (e['kind'] == 'countup' and e['days'] >= 0) or (e['kind'] != 'countup' and e['days'] >= 0)
    if e['pinned'] and active:
        return (0, 0 if e['kind'] != 'countup' else 1, e['days'] if e['kind'] != 'countup' else -e['days'], -e['created_at'])
    if e['kind'] != 'countup' and e['days'] >= 0:
        return (1, 0, e['days'], -e['created_at'])
    if e['kind'] == 'countup':
        return (2, 0 if e['days'] >= 0 else 1, -e['days'] if e['days'] >= 0 else abs(e['days']), -e['created_at'])
    return (3, 0, -e['days'], -e['created_at'])


class CountdownStore:
    _PROD_CD_PATH = Path('/var/lib/thinksmart-home/countdowns.json')

    def __init__(self, path=COUNTDOWN_PATH):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.items = []
        self.version = 1
        self.open_ui_seq = 0
        self._open_ui_mono = 0.0
        self.close_ui_seq = 0
        self._close_ui_mono = 0.0
        self._summary_memo = {'key': None, 'val': None}
        self._list_memo = {'key': None, 'val': None}
        self._sync_checked_mono = time.monotonic()
        self._path_sig = _reg_file_sig(self.path)
        self._load()

    def _sync_disk_locked(self, force: bool = False):
        now_m = time.monotonic()
        if not force and self.path == self._PROD_CD_PATH and (now_m - self._sync_checked_mono) < 1.5:
            return
        self._sync_checked_mono = now_m
        cur_sig = _reg_file_sig(self.path)
        if cur_sig != self._path_sig:
            self._path_sig = cur_sig
            self.items = []
            self._load()
            self.version += 1
            self._summary_memo = {'key': None, 'val': None}
            self._list_memo = {'key': None, 'val': None}

    def sync_disk(self):
        with self.lock:
            self._sync_disk_locked()

    def _sanitize_stored(self, raw):
        if not isinstance(raw, dict):
            return None
        cid = raw.get('id')
        title = ' '.join(str(raw.get('title') or '').split())[:CD_TITLE_MAX]
        kind = raw.get('kind')
        if not (isinstance(cid, str) and re.fullmatch(r'[0-9a-f]{12}', cid) and title and kind in CD_KINDS):
            return None
        cat = raw.get('category') if raw.get('category') in CD_CATS else _infer_cd_cat(title, kind)
        sy = raw.get('start_year')
        sy = int(sy) if type(sy) is int and 1920 <= sy <= 2099 else None
        out = {
            'id': cid, 'title': title, 'kind': kind, 'category': cat,
            'pinned': bool(raw.get('pinned')),
            'who': str(raw.get('who') or '').strip()[:8],
            'date': '', 'month': 0, 'day': 0,
            'lunar_month': 0, 'lunar_day': 0, 'lunar_leap': False,
            'start_year': sy,
            'created_at': float(raw['created_at']) if (type(raw.get('created_at')) in (int, float) and math.isfinite(raw['created_at'])) else 0.0,
        }
        try:
            if kind in ('once', 'countup'):
                d = dt.date.fromisoformat(str(raw.get('date') or ''))
                if not (1920 <= d.year <= 2099):
                    return None
                out['date'] = d.isoformat()
            elif kind == 'yearly_solar':
                m, d = int(raw.get('month') or 0), int(raw.get('day') or 0)
                dt.date(2024, m, d)
                out['month'], out['day'] = m, d
            elif kind == 'yearly_lunar':
                lm, ld = int(raw.get('lunar_month') or 0), int(raw.get('lunar_day') or 0)
                if not (1 <= lm <= 12 and 1 <= ld <= 30):
                    return None
                out['lunar_month'], out['lunar_day'], out['lunar_leap'] = lm, ld, bool(raw.get('lunar_leap'))
        except Exception:
            return None
        return out

    def _load(self):
        with contextlib.suppress(OSError, ValueError, UnicodeDecodeError):
            raw = json.loads(_read_regular_bytes(self.path, 256 * 1024, private=True).decode('utf-8'))
            if isinstance(raw, list):
                seen = set()
                loaded = []
                pinned_seen = False
                for x in raw[:MAX_COUNTDOWNS]:
                    clean = self._sanitize_stored(x)
                    if clean and clean['id'] not in seen:
                        seen.add(clean['id'])
                        if clean['pinned']:
                            if pinned_seen:
                                clean['pinned'] = False
                            else:
                                pinned_seen = True
                        loaded.append(clean)
                self.items = loaded

    def trigger_open_ui(self):
        with self.lock:
            self.open_ui_seq += 1
            self._open_ui_mono = time.monotonic()
            return self.open_ui_seq

    def is_open_ui_fresh(self) -> bool:
        return self.open_ui_seq > 0 and (time.monotonic() - self._open_ui_mono) < 18.0

    def trigger_close_ui(self):
        with self.lock:
            self.close_ui_seq += 1
            self._close_ui_mono = time.monotonic()
            return self.close_ui_seq

    def is_close_ui_fresh(self) -> bool:
        return self.close_ui_seq > 0 and (time.monotonic() - self._close_ui_mono) < 18.0

    def upsert(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError('参数格式错误')
        cid = payload.get('id')
        is_edit = bool(cid)
        if is_edit and (not isinstance(cid, str) or not re.fullmatch(r'[0-9a-f]{12}', cid)):
            raise ValueError('条目 ID 无效')
        title = ' '.join(str(payload.get('title') or '').split())
        if not title:
            raise ValueError('请填写倒数日名称')
        if len(title) > CD_TITLE_MAX:
            raise ValueError(f'名称最多 {CD_TITLE_MAX} 个字')
        kind = str(payload.get('kind') or 'once').strip()
        if kind not in CD_KINDS:
            raise ValueError('不支持的日期类型')
        raw_cat = str(payload.get('category') or '').strip()
        cat = raw_cat if raw_cat in CD_CATS else _infer_cd_cat(title, kind)
        who = str(payload.get('who') or '').strip()[:8]
        sy_raw = payload.get('start_year')
        start_year = None
        if sy_raw not in (None, '', 0, '0', False):
            if isinstance(sy_raw, bool):
                raise ValueError('起始年份需在 1920 到 2099 之间')
            try:
                sy_val = int(sy_raw)
                if not (1920 <= sy_val <= 2099):
                    raise ValueError()
                start_year = sy_val
            except (TypeError, ValueError, OverflowError):
                raise ValueError('起始年份需在 1920 到 2099 之间') from None

        rec = {
            'id': cid or secrets.token_hex(6),
            'title': title, 'kind': kind, 'category': cat,
            'pinned': False, 'who': who,
            'date': '', 'month': 0, 'day': 0,
            'lunar_month': 0, 'lunar_day': 0, 'lunar_leap': False,
            'start_year': start_year if kind in ('yearly_solar', 'yearly_lunar') else None,
            'created_at': time.time(),
        }
        if kind in ('once', 'countup'):
            d_str = str(payload.get('date') or '').strip()
            try:
                d_obj = dt.date.fromisoformat(d_str)
            except ValueError:
                raise ValueError('请选择有效的公历日期（YYYY-MM-DD）') from None
            min_y = 1920 if kind == 'countup' else 1950
            if not (min_y <= d_obj.year <= 2099):
                raise ValueError(f'年份需在 {min_y} 到 2099 之间')
            rec['date'] = d_obj.isoformat()
        elif kind == 'yearly_solar':
            m_val, d_val = payload.get('month'), payload.get('day')
            if (m_val is None or d_val is None) and payload.get('date'):
                ds = str(payload.get('date')).strip()
                m_iso = re.fullmatch(r'(?:(\d{4})-)?(\d{1,2})-(\d{1,2})', ds)
                if m_iso:
                    m_val, d_val = int(m_iso.group(2)), int(m_iso.group(3))
            if isinstance(m_val, bool) or isinstance(d_val, bool):
                raise ValueError('请选择有效的公历月和日')
            try:
                m_i, d_i = int(m_val), int(d_val)
                dt.date(2024, m_i, d_i)
            except (TypeError, ValueError, OverflowError):
                raise ValueError('请选择有效的公历月和日') from None
            rec['month'], rec['day'] = m_i, d_i
        elif kind == 'yearly_lunar':
            if Solar is None or Lunar is None:
                raise ValueError('农历组件暂不可用')
            lm_raw, ld_raw = payload.get('lunar_month'), payload.get('lunar_day')
            if isinstance(lm_raw, bool) or isinstance(ld_raw, bool):
                raise ValueError('请选择有效的农历月和日')
            try:
                lm_i, ld_i = int(lm_raw), int(ld_raw)
            except (TypeError, ValueError, OverflowError):
                raise ValueError('请选择有效的农历月和日') from None
            if not (1 <= lm_i <= 12 and 1 <= ld_i <= 30):
                raise ValueError('农历月份需在 1-12、日期需在 1-30 之间')
            rec['lunar_month'] = lm_i
            rec['lunar_day'] = ld_i
            rec['lunar_leap'] = bool(payload.get('lunar_leap'))

        today = dt.datetime.now(_local_tz()).date()
        with self.lock:
            self._sync_disk_locked()
            existing_idx = next((i for i, x in enumerate(self.items) if x['id'] == rec['id']), None)
            if is_edit and existing_idx is None:
                raise LookupError('要修改的倒数日不存在')
            if existing_idx is None and len(self.items) >= MAX_COUNTDOWNS:
                raise OverflowError(f'倒数日最多保存 {MAX_COUNTDOWNS} 条，请先删除旧条目')
            if 'pinned' in payload and payload['pinned'] is not None:
                want_pin = bool(payload['pinned'])
            elif existing_idx is not None:
                want_pin = bool(self.items[existing_idx].get('pinned'))
            else:
                want_pin = False
            rec['pinned'] = want_pin
            if existing_idx is not None:
                rec['created_at'] = self.items[existing_idx].get('created_at') or rec['created_at']
                if 'who' not in payload:
                    rec['who'] = self.items[existing_idx].get('who') or ''
            next_items = []
            for i, x in enumerate(self.items):
                if i == existing_idx:
                    next_items.append(rec)
                else:
                    nx = dict(x)
                    if want_pin and nx.get('pinned'):
                        nx['pinned'] = False
                    next_items.append(nx)
            if existing_idx is None:
                next_items.append(rec)
            _write_private_json(self.path, next_items)
            self._path_sig = _reg_file_sig(self.path)
            self.items = next_items
            self.version += 1
            return _enrich_cd(rec, today)

    def set_pin(self, cid: str, pinned=None) -> dict:
        if not isinstance(cid, str) or not re.fullmatch(r'[0-9a-f]{12}', cid):
            raise ValueError('条目 ID 无效')
        today = dt.datetime.now(_local_tz()).date()
        with self.lock:
            self._sync_disk_locked()
            target = next((x for x in self.items if x['id'] == cid), None)
            if target is None:
                raise LookupError('这条倒数日不存在')
            want_pin = (not target.get('pinned')) if pinned is None else bool(pinned)
            next_items = []
            saved = None
            for x in self.items:
                nx = dict(x)
                if nx['id'] == cid:
                    nx['pinned'] = want_pin
                    saved = nx
                elif want_pin and nx.get('pinned'):
                    nx['pinned'] = False
                next_items.append(nx)
            _write_private_json(self.path, next_items)
            self._path_sig = _reg_file_sig(self.path)
            self.items = next_items
            self.version += 1
            return _enrich_cd(saved, today)

    def remove(self, cid: str) -> dict:
        if not isinstance(cid, str) or not re.fullmatch(r'[0-9a-f]{12}', cid):
            raise ValueError('条目 ID 无效')
        today = dt.datetime.now(_local_tz()).date()
        with self.lock:
            self._sync_disk_locked()
            target = next((x for x in self.items if x['id'] == cid), None)
            if target is None:
                raise LookupError('这条倒数日已经不在了')
            next_items = [x for x in self.items if x['id'] != cid]
            _write_private_json(self.path, next_items)
            self._path_sig = _reg_file_sig(self.path)
            self.items = next_items
            self.version += 1
            return _enrich_cd(target, today)

    def clear_expired(self, today: dt.date = None) -> int:
        today = today or dt.datetime.now(_local_tz()).date()
        today_iso = today.isoformat()
        with self.lock:
            self._sync_disk_locked()
            kept = [x for x in self.items if not (x.get('kind') == 'once' and str(x.get('date') or '') < today_iso)]
            removed_n = len(self.items) - len(kept)
            if removed_n > 0:
                _write_private_json(self.path, kept)
                self._path_sig = _reg_file_sig(self.path)
                self.items = kept
                self.version += 1
            return removed_n

    def list_enriched(self, today: dt.date = None) -> list:
        today = today or dt.datetime.now(_local_tz()).date()
        use_memo = (Solar is _ORIG_SOLAR and Lunar is not None) or Solar is None
        with self.lock:
            self._sync_disk_locked()
            key = (today.isoformat(), self.version)
            if use_memo and self._list_memo['key'] == key and self._list_memo['val'] is not None:
                return [dict(x) for x in self._list_memo['val']]
            snap = [dict(x) for x in self.items]
        out = [_enrich_cd(x, today) for x in snap]
        out.sort(key=_cd_sort_key)
        if use_memo:
            with self.lock:
                if key == (today.isoformat(), self.version):
                    self._list_memo = {'key': key, 'val': tuple(dict(x) for x in out)}
        return out

    def state_summary(self, today: dt.date = None) -> dict:
        today = today or dt.datetime.now(_local_tz()).date()
        with self.lock:
            self._sync_disk_locked()
            key = (today.isoformat(), self.version)
            if self._summary_memo['key'] == key and self._summary_memo['val'] is not None:
                return self._summary_memo['val']
        enriched = self.list_enriched(today)
        active = [e for e in enriched if e['kind'] == 'countup' or e['days'] >= 0]
        today_items = [e for e in active if e['kind'] != 'countup' and e['days'] == 0]
        top = active[0] if active else None
        nxt = active[1] if len(active) > 1 else None
        val = {
            'seq': self.version,
            'count': len(enriched),
            'active_count': len(active),
            'top': top,
            'next': nxt,
            'today_items': today_items,
        }
        with self.lock:
            if key == (today.isoformat(), self.version):
                self._summary_memo = {'key': key, 'val': val}
        return val

    def marks_for_dates(self, date_isos: list) -> dict:
        if not date_isos:
            return {}
        with self.lock:
            self._sync_disk_locked()
            if not self.items:
                return {}
            snap = [dict(x) for x in self.items]
        parsed_dates = []
        years = set()
        for iso in date_isos:
            try:
                d = dt.date.fromisoformat(iso)
                parsed_dates.append((iso, d))
                years.add(d.year)
            except ValueError:
                continue
        if not parsed_dates:
            return {}
        # Precompute lunar occurrence solar dates for candidate lunar years once per item (O(items) instead of O(42))
        lunar_by_iso = {}
        if Solar is not None:
            cand_lys = sorted({y + off for y in years for off in (-1, 0, 1)})
            for x in snap:
                if x['kind'] != 'yearly_lunar':
                    continue
                for ly in cand_lys:
                    if x.get('start_year') and ly < x['start_year']:
                        continue
                    occ = _lunar_occ_in_year(ly, x['lunar_month'], x['lunar_day'], x['lunar_leap'])
                    if occ is not None:
                        lunar_by_iso.setdefault(occ.isoformat(), []).append(x)
        marks = {}
        for iso, d in parsed_dates:
            hits = []
            for x in snap:
                k = x['kind']
                if k == 'once':
                    if x['date'] == iso:
                        hits.append(x)
                elif k == 'countup':
                    if x['date'] == iso:
                        hits.append(x)
                    else:
                        orig = dt.date.fromisoformat(x['date'])
                        if d > orig and d == _solar_in_year(d.year, orig.month, orig.day):
                            hits.append(x)
                elif k == 'yearly_solar':
                    if (not x.get('start_year') or d.year >= x['start_year']) and d == _solar_in_year(d.year, x['month'], x['day']):
                        hits.append(x)
            for lx in lunar_by_iso.get(iso, ()):
                if all(h['id'] != lx['id'] for h in hits):
                    hits.append(lx)
            if hits:
                hits.sort(key=lambda it: (0 if it.get('pinned') else 1, 0 if it.get('category') in ('birthday', 'exam') else 1))
                marks[iso] = [{'id': h['id'], 'title': h['title'], 'category': h['category'], 'kind': h['kind']} for h in hits[:3]]
        return marks


def get_config_city():
    return ''


def weather_credentials():
    return '', ''


class _Idle:
    is_playing = False
    is_recording = False


class _Weather:
    """世界时钟里本地那张卡片原来用主页的和风天气：这里没有，本地也按坐标查（见 _wc_wx_pull）。"""
    detail_map = {}

    async def get_detail_with_seq(self, _sess):
        return ({}, 0)


def register(app, hub_http=None):
    """把工具箱的接口挂到客户端的 aiohttp 应用上。hub_http(path) -> dict：问网关（世界时钟的天气）。"""
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    eff_state = STATE
    clip_player = _Idle()
    voice_recorder = _Idle()
    weather = _Weather()
    inbox = None
    bg_tasks = set()

    def _plg_on(pid: str) -> bool:
        return True

    def _plg_off_resp(msg: str):
        return web.json_response({'ok': False, 'error': msg}, status=503, headers={'Cache-Control': 'no-store'})

    def _forget_state():
        pass

    def internal(_request):
        pass        # 只听 127.0.0.1：本机的语音工具（mcp.py）直接调


    def _etag_of(raw_bytes):
        return f'"{hashlib.blake2b(raw_bytes, digest_size=8).hexdigest()}"'


    async def body_of(request, max_bytes=16384):
        raw = await _read_bounded(request.content, max_bytes)
        if len(raw) > max_bytes:
            raise web.HTTPRequestEntityTooLarge(max_size=max_bytes, actual_size=len(raw))
        try:
            body = json.loads(
                raw.decode('utf-8'),
                parse_constant=lambda _c: (_ for _ in ()).throw(ValueError('non-finite constant')),
            ) if raw else None
        except (ValueError, UnicodeDecodeError):
            raise web.HTTPBadRequest()
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        return body


    def _spawn_bg(coro):
        try:
            t = asyncio.create_task(coro)
        except RuntimeError:
            coro.close()
            return None
        bg_tasks.add(t)
        t.add_done_callback(bg_tasks.discard)
        return t


    alarms_etag_box = {'etag': None, 'data': None}
    alarms_full_etag_box = {'etag': None, 'data': None}
    alarms_memo = {'at': -1e9, 'items': []}
    MED_ALARM_PREFIX = '吃药提醒 · '


    async def _io(fn, *args, **kwargs):
        return await asyncio.get_running_loop().run_in_executor(_IO_POOL, functools.partial(fn, *args, **kwargs))


    def _memo_resp(request, memo, key, build_fn, max_len=8):
        hit = memo.get(key)
        if hit is None:
            body = json.dumps(build_fn(), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            hit = (_etag_of(body), body)
            if len(memo) >= max_len:
                memo.clear()
            memo[key] = hit
        etag, body = hit
        if etag_matches(request.headers.get('If-None-Match'), etag):
            return web.Response(status=304, headers={'ETag': etag})
        return web.Response(body=body, content_type='application/json', charset='utf-8', headers={'ETag': etag})
    countdowns = CountdownStore(STATE / 'countdowns.json')
    cd_conv_memo = {}
    toolbox_reapers = []
    toolbox_inflight_dicts = []

    async def _toolbox_session(app_):
        app_[SESSION] = aiohttp.ClientSession(trust_env=False)
        yield
        await app_[SESSION].close()

    app.cleanup_ctx.append(_toolbox_session)


    def _who_of(v):
        return v if isinstance(v, str) and v in FAMILY else ''
    cd_memo = {}
    cd_conv_memo = {}

    def _cd_spoken_desc(e: dict) -> str:
        t = f'「{e["title"]}」'
        extra = f'（{e["anniv_label"]}）' if e.get('anniv_label') else ''
        if e['kind'] == 'countup':
            return f'{t}（{e["rule_label"]}）已累计 {e["days"]} 天' if e['days'] >= 0 else f'{t}（{e["target_date"]} 开始）还有 {-e["days"]} 天开始'
        when_s = f'{e["rule_label"]}，下一次 {e["target_date"]}' if e['kind'].startswith('yearly_') else f'{e["target_date"]} {e["weekday"]}'
        if e['days'] == 0:
            return f'{t}{extra}就是今天（{e["target_date"]}）'
        if e['days'] > 0:
            return f'{t}{extra}（{when_s}）还有 {e["days"]} 天'
        return f'{t}（{e["target_date"]}）已过去 {-e["days"]} 天'

    def _parse_voice_solar(raw_date, today: dt.date, prefer_past: bool = False):
        s = str(raw_date or '').strip().replace(' ', '')
        if not s:
            return None
        rel_fixed = {'今天': 0, '今日': 0, '明天': 1, '明日': 1, '后天': 2, '大后天': 3, '昨天': -1, '前天': -2}
        if s in rel_fixed:
            return today + dt.timedelta(days=rel_fixed[s])
        m_rel_after = re.fullmatch(r'(?:过)?(\d+|[一二两三四五六七八九十百]+)[天日]后', s)
        if m_rel_after:
            n = _parse_cn_num(m_rel_after.group(1))
            if n is not None and 0 <= n <= 36500:
                return today + dt.timedelta(days=n)
        m_rel_before = re.fullmatch(r'(\d+|[一二两三四五六七八九十百]+)[天日]前', s)
        if m_rel_before:
            n = _parse_cn_num(m_rel_before.group(1))
            if n is not None and 0 <= n <= 36500:
                return today - dt.timedelta(days=n)
        m_wk = re.fullmatch(r'(下周|下星期|本周|这周|这星期)([一二三四五六日天])', s)
        if m_wk:
            wk_idx = {'一': 0, '二': 1, '三': 2, '四': 3, '五': 4, '六': 5, '日': 6, '天': 6}[m_wk.group(2)]
            base = today - dt.timedelta(days=today.weekday())
            if m_wk.group(1).startswith('下'):
                base += dt.timedelta(days=7)
            return base + dt.timedelta(days=wk_idx)
        m_full = re.search(r'(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})', s)
        if m_full:
            try:
                d_full = dt.date(int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3)))
                return d_full if 1920 <= d_full.year <= 2099 else None
            except ValueError:
                return None
        yr_prefix = None
        rest = s
        if rest.startswith('明年'):
            yr_prefix, rest = today.year + 1, rest[2:]
        elif rest.startswith('后年'):
            yr_prefix, rest = today.year + 2, rest[2:]
        elif rest.startswith('今年'):
            yr_prefix, rest = today.year, rest[2:]
        elif rest.startswith('去年'):
            yr_prefix, rest = today.year - 1, rest[2:]
        m_md = re.fullmatch(r'(\d{1,2})[-/.月](\d{1,2})[日号]?', rest)
        if m_md:
            mm, dd = int(m_md.group(1)), int(m_md.group(2))
        else:
            mm = dd = None
            if '月' in rest:
                mp, dp = rest.split('月', 1)
                mm = _parse_cn_num(mp)
                dd = _parse_cn_num(dp.rstrip('日号'))
        if mm and dd and 1 <= mm <= 12 and 1 <= dd <= 31:
            try:
                if yr_prefix is not None:
                    return _solar_in_year(yr_prefix, mm, dd)
                cand = _solar_in_year(today.year, mm, dd)
                if prefer_past:
                    if cand > today:
                        cand = _solar_in_year(today.year - 1, mm, dd)
                elif cand < today:
                    cand = _solar_in_year(today.year + 1, mm, dd)
                return cand
            except ValueError:
                return None
        return None

    async def get_countdowns(request):
        today = dt.datetime.now(_local_tz()).date()
        countdowns.sync_disk()
        return _memo_resp(request, cd_memo, (today.isoformat(), countdowns.version),
                          lambda: {'ok': True, 'today': today.isoformat(), 'family': list(FAMILY),
                                   'seq': countdowns.version, 'items': countdowns.list_enriched(today)}, 4)

    async def get_countdown_convert(request):
        raw_cal = (request.query.get('cal') or request.query.get('calendar') or '').strip().lower()
        cal = 'lunar' if raw_cal == 'lunar' else 'solar'
        today = dt.datetime.now(_local_tz()).date()
        raw_y = request.query.get('y') if 'y' in request.query else request.query.get('year')
        raw_m = request.query.get('m') if 'm' in request.query else request.query.get('month')
        raw_d = request.query.get('d') if 'd' in request.query else request.query.get('day')
        default_y, default_m, default_d = today.year, today.month, today.day
        if cal == 'lunar' and Solar is not None and hasattr(Solar, 'fromYmd'):
            with contextlib.suppress(Exception):
                lu_today = Solar.fromYmd(today.year, today.month, today.day).getLunar()
                default_y = lu_today.getYear()
                if not raw_m:
                    default_m = abs(lu_today.getMonth())
                if not raw_d:
                    default_d = lu_today.getDay()
        try:
            y = int(raw_y) if raw_y not in (None, '') else default_y
            m = int(raw_m) if raw_m not in (None, '') else default_m
            d = int(raw_d) if raw_d not in (None, '') else default_d
        except (TypeError, ValueError, OverflowError):
            return web.json_response({'ok': False, 'error': '日期参数无效'}, status=400)
        raw_lp = request.query.get('leap') if 'leap' in request.query else request.query.get('lunar_leap')
        raw_yr = request.query.get('yearly')
        raw_rep = (request.query.get('repeat') or '').strip().lower()
        lp = str(raw_lp or '').strip().lower() in ('1', 'true', 'yes')
        yr = str(raw_yr or '').strip().lower() in ('1', 'true', 'yes') or raw_rep in ('1', 'true', 'yearly')
        try:
            conv_key = (cal, y, m, d, lp, yr, today.isoformat())
            if Solar is _ORIG_SOLAR and conv_key in cd_conv_memo:
                return _memo_resp(request, cd_conv_memo, conv_key, lambda: None, 32)
            res = convert_calendar_preview(cal, y, m, d, lp, today, yearly_rule=yr)
        except (TypeError, ValueError) as exc:
            return web.json_response({'ok': False, 'error': str(exc) or '日期参数无效'}, status=400)
        if Solar is _ORIG_SOLAR:
            return _memo_resp(request, cd_conv_memo, conv_key, lambda: res, 32)
        return web.json_response(res)

    async def post_countdown(request):
        if not _plg_on('countdown'):
            return _plg_off_resp('家庭倒数日插件已关闭')
        body = await body_of(request)
        try:
            item = await _io(countdowns.upsert, body)
        except LookupError as exc:
            return web.json_response({'ok': False, 'error': str(exc)}, status=404)
        except (ValueError, OverflowError) as exc:
            return web.json_response({'ok': False, 'error': str(exc)}, status=400)
        except OSError:
            return web.json_response({'ok': False, 'error': '保存失败，请稍后重试'}, status=503)
        _forget_state()
        return web.json_response({'ok': True, 'item': item, 'seq': countdowns.version})

    async def post_countdown_pin(request):
        if not _plg_on('countdown'):
            return _plg_off_resp('家庭倒数日插件已关闭')
        body = await body_of(request)
        try:
            item = await _io(countdowns.set_pin, body.get('id'), body.get('pinned'))
        except LookupError as exc:
            return web.json_response({'ok': False, 'error': str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({'ok': False, 'error': str(exc)}, status=400)
        except OSError:
            return web.json_response({'ok': False, 'error': '保存失败，请稍后重试'}, status=503)
        _forget_state()
        return web.json_response({'ok': True, 'item': item, 'seq': countdowns.version})

    async def post_countdown_delete(request):
        if not _plg_on('countdown'):
            return _plg_off_resp('家庭倒数日插件已关闭')
        body = await body_of(request)
        if body.get('clear_expired') is True:
            try:
                removed_count = await _io(countdowns.clear_expired, dt.datetime.now(_local_tz()).date())
            except OSError:
                return web.json_response({'ok': False, 'error': '清理失败，请稍后重试'}, status=503)
            _forget_state()
            return web.json_response({'ok': True, 'cleared': removed_count, 'seq': countdowns.version})
        try:
            removed = await _io(countdowns.remove, body.get('id'))
        except LookupError as exc:
            return web.json_response({'ok': False, 'error': str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({'ok': False, 'error': str(exc)}, status=400)
        except OSError:
            return web.json_response({'ok': False, 'error': '保存失败，请稍后重试'}, status=503)
        _forget_state()
        return web.json_response({'ok': True, 'removed': removed, 'seq': countdowns.version})

    async def post_countdown_tool(request):
        """小麦语音桥接：增删查置顶与打开倒数日页面（不含法定节假日，只管家里自己的日子）。"""
        internal(request)
        if not _plg_on('countdown'):
            return _plg_off_resp('家庭倒数日插件已关闭')
        body = await body_of(request)
        act = str(body.get('action') or 'list').strip().lower()
        want_open = bool(body.get('open_ui')) or act in ('open', 'open_ui', 'show')
        today = dt.datetime.now(_local_tz()).date()
        try:
            if act in ('close', 'hide', 'back', 'exit'):
                countdowns.trigger_close_ui()
                _forget_state()
                return web.json_response({'ok': True, 'close_ui': True, 'text': '好的，已关闭倒数日页面回到主页。'})

            if act in ('open', 'open_ui', 'show'):
                countdowns.trigger_open_ui()
                _forget_state()
                top = countdowns.state_summary(today).get('top')
                tail = f'最近一条是{_cd_spoken_desc(top)}。' if top else '目前还没有添加倒数日，可以在屏幕上点击新建。'
                return web.json_response({'ok': True, 'open_ui': True, 'text': f'好的，已在屏幕上打开倒数日页面。{tail}'})

            def _cd_brief(e: dict) -> dict:
                return {
                    k: e.get(k)
                    for k in ('id', 'title', 'date', 'target_date', 'days', 'kind', 'pinned', 'who')
                    if e.get(k) not in (None, '')
                }

            if act in ('list', 'query', 'check', 'get'):
                if want_open:
                    countdowns.trigger_open_ui()
                    _forget_state()
                items = countdowns.list_enriched(today)
                kw = ' '.join(str(body.get('keyword') or body.get('title') or '').split())
                if not items:
                    return web.json_response({'ok': True, 'items': [], 'text': '家里目前还没有添加倒数日或纪念日，可以对我说“帮我记个倒数日”'})
                if kw:
                    cat_alias = {'生日': 'birthday', '考试': 'exam', '纪念日': 'anniv', '正数日': 'countup'}
                    hits = [e for e in items if kw in e['title'] or (e['who'] and kw in e['who'])
                            or (cat_alias.get(kw) and (e['category'] == cat_alias[kw] or e['kind'] == cat_alias[kw]))]
                    if hits:
                        return web.json_response({'ok': True, 'items': [_cd_brief(e) for e in hits[:12]], 'text': '；'.join(_cd_spoken_desc(e) for e in hits[:5])})
                    names = '、'.join(f'「{e["title"]}」' for e in items[:5])
                    return web.json_response({'ok': True, 'items': [_cd_brief(e) for e in items[:12]], 'text': f'家里还没有记「{kw}」；目前记着的有：{names}'})
                active = [e for e in items if e['kind'] == 'countup' or e['days'] >= 0] or items
                desc = '；'.join(_cd_spoken_desc(e) for e in active[:5])
                more = f'；一共 {len(items)} 条，可以在屏幕倒数日页面查看全部' if len(items) > 5 else ''
                return web.json_response({'ok': True, 'items': [_cd_brief(e) for e in active[:12]], 'text': f'家里记着的日子：{desc}{more}'})

            if act in ('add', 'create', 'set', 'update', 'edit', 'modify'):
                existing_items = countdowns.list_enriched(today)
                cid_in = str(body.get('id') or '').strip()
                title_raw = ' '.join(str(body.get('title') or '').split())
                kw_match = ' '.join(str(body.get('keyword') or '').split())
                matched_existing = None
                if cid_in:
                    matched_existing = next((e for e in existing_items if e['id'] == cid_in), None)
                    if matched_existing is None:
                        return web.json_response({'ok': False, 'text': f'未找到 ID 为 {cid_in} 的倒数日'})
                title = title_raw or (matched_existing['title'] if matched_existing is not None else kw_match)
                if not title:
                    return web.json_response({'ok': False, 'text': '要记什么日子呢？请告诉我名称和日期'})
                if matched_existing is None:
                    matched_existing = next((e for e in existing_items if e['title'] == title), None)
                if matched_existing is None and act in ('update', 'edit', 'modify'):
                    probe_kw = kw_match or title
                    sub_hits = [e for e in existing_items if probe_kw and (probe_kw in e['title'] or e['title'] in probe_kw)]
                    if len(sub_hits) == 1:
                        matched_existing = sub_hits[0]
                        if not title_raw or title_raw == probe_kw:
                            title = matched_existing['title']
                    elif len(sub_hits) > 1:
                        names = '、'.join(f"「{e['title']}」" for e in sub_hits[:4])
                        return web.json_response({'ok': False, 'text': f'找到多个相近的倒数日：{names}，请说清楚要改哪一个'})
                raw_kind = str(body.get('kind') or '').strip().lower()
                cal_hint = str(body.get('calendar') or '').strip().lower()
                lunar_txt = str(body.get('lunar_date') or body.get('lunar') or '').strip()
                date_str_raw = str(body.get('date') or '').strip()
                if not lunar_txt and date_str_raw and re.search(r'(?:农历|阴历|旧历|正月|冬月|腊月|闰.{1,2}月|[初廿卅])', date_str_raw):
                    lunar_txt = date_str_raw
                lm, ld, lp = body.get('lunar_month'), body.get('lunar_day'), bool(body.get('lunar_leap'))
                if isinstance(lm, str) and lm.strip().startswith('闰'):
                    lp = True
                    lm = lm.strip()[1:].strip()
                is_lunar = (
                    raw_kind == 'yearly_lunar'
                    or cal_hint == 'lunar'
                    or bool(lunar_txt)
                    or (lm is not None and ld is not None)
                    or bool(re.search(r'(?:农历|阴历|旧历)', title))
                )
                cat_guess = _infer_cd_cat(title, raw_kind or (matched_existing['kind'] if matched_existing else 'once'))
                if not raw_kind or raw_kind not in CD_KINDS:
                    if is_lunar:
                        raw_kind = 'yearly_lunar'
                    elif matched_existing is not None and body.get('repeat') is None and cal_hint != 'solar':
                        raw_kind = matched_existing['kind']
                    elif body.get('repeat') or (cat_guess in ('birthday', 'anniv') and not re.search(r'\d{4}', str(body.get('date') or ''))):
                        raw_kind = 'yearly_solar'
                    else:
                        raw_kind = 'once'
                payload = {
                    'title': title,
                    'kind': raw_kind,
                    'category': body.get('category') or (matched_existing['category'] if matched_existing else cat_guess),
                    'who': _who_of(body.get('who')) or str(body.get('who') or '').strip()[:8] or (matched_existing['who'] if matched_existing else ''),
                    'pinned': bool(body['pinned']) if 'pinned' in body and body['pinned'] is not None else (matched_existing['pinned'] if matched_existing else False),
                    'start_year': body.get('start_year') if body.get('start_year') is not None else (matched_existing['start_year'] if matched_existing else None),
                }
                if matched_existing is not None:
                    payload['id'] = matched_existing['id']
                def _cd_int(val, is_lunar_month=False):
                    if isinstance(val, bool):
                        raise ValueError('没听清具体月日数字，请再说一遍')
                    if type(val) is int:
                        return val
                    if isinstance(val, float):
                        if math.isfinite(val) and val.is_integer():
                            return int(val)
                        raise ValueError('没听清具体月日数字，请再说一遍')
                    s_v = str(val or '').strip().rstrip('月日号')
                    if is_lunar_month and s_v in ('正', '元'):
                        return 1
                    if is_lunar_month and s_v == '冬':
                        return 11
                    if is_lunar_month and s_v == '腊':
                        return 12
                    n_v = _parse_cn_num(s_v)
                    if n_v is not None:
                        return n_v
                    raise ValueError('没听清具体月日数字，请再说一遍')

                if raw_kind == 'yearly_lunar':
                    if lm is None or ld is None:
                        if not (lunar_txt or date_str_raw) and matched_existing is not None and matched_existing.get('kind') == 'yearly_lunar':
                            lm, ld = matched_existing.get('lunar_month'), matched_existing.get('lunar_day')
                            if 'lunar_leap' not in body:
                                lp = bool(matched_existing.get('lunar_leap'))
                        else:
                            lm, ld, lp = parse_lunar_spec(lunar_txt or body.get('date') or '')
                    payload.update(lunar_month=_cd_int(lm, is_lunar_month=True), lunar_day=_cd_int(ld), lunar_leap=bool(lp))
                elif raw_kind == 'yearly_solar':
                    m_v, d_v = body.get('month'), body.get('day')
                    if (m_v is None or d_v is None) and not date_str_raw and matched_existing is not None and matched_existing.get('kind') == 'yearly_solar':
                        m_v, d_v = matched_existing.get('month'), matched_existing.get('day')
                    if m_v is None or d_v is None:
                        raw_dt_s = re.sub(r'\s+', '', str(body.get('date') or '').strip())
                        m_yr = re.search(r'(\d{4})', raw_dt_s)
                        rest_s = re.sub(r'^(?:今年|明年|后年|去年|\d{4}[-/.年])', '', raw_dt_s)
                        mm_s = dd_s = None
                        m_md_s = re.fullmatch(r'(\d{1,2})[-/.月](\d{1,2})[日号]?', rest_s)
                        if m_md_s:
                            mm_s, dd_s = int(m_md_s.group(1)), int(m_md_s.group(2))
                        elif '月' in rest_s:
                            mp_s, dp_s = rest_s.split('月', 1)
                            mm_s = _parse_cn_num(mp_s)
                            dd_s = _parse_cn_num(dp_s.rstrip('日号'))
                        if mm_s and dd_s:
                            try:
                                dt.date(2024, mm_s, dd_s)
                                m_v, d_v = mm_s, dd_s
                            except ValueError:
                                m_v = d_v = None
                        if m_v is None or d_v is None:
                            sd = _parse_voice_solar(body.get('date'), today)
                            if sd is None:
                                return web.json_response({'ok': False, 'text': '没听清公历几月几日，请再说一下日期'})
                            m_v, d_v = sd.month, sd.day
                        if m_yr and not payload.get('start_year') and 1920 <= int(m_yr.group(1)) < today.year:
                            payload['start_year'] = int(m_yr.group(1))
                    payload.update(month=_cd_int(m_v), day=_cd_int(d_v))
                else:
                    raw_d = str(body.get('date') or '').strip()
                    if not raw_d and not lunar_txt and matched_existing is not None and matched_existing.get('kind') in ('once', 'countup') and matched_existing.get('date'):
                        sd = dt.date.fromisoformat(matched_existing['date'])
                    elif is_lunar and not re.fullmatch(r'\d{4}-\d{1,2}-\d{1,2}', raw_d):
                        if lm is None or ld is None:
                            lm, ld, lp = parse_lunar_spec(lunar_txt or raw_d)
                        sd, _ = _next_lunar_occ(today, _cd_int(lm, is_lunar_month=True), _cd_int(ld), bool(lp))
                    else:
                        sd = _parse_voice_solar(body.get('date') or ('今天' if raw_kind == 'countup' else ''), today, prefer_past=(raw_kind == 'countup'))
                    if sd is None:
                        return web.json_response({'ok': False, 'text': '没听清具体哪一天，请说清楚年月日'})
                    payload['date'] = sd.isoformat()
                saved = await _io(countdowns.upsert, payload)
                if want_open:
                    countdowns.trigger_open_ui()
                _forget_state()
                pin_s = '，并已置顶到主页' if saved.get('pinned') else ''
                verb = '更新' if matched_existing is not None else '记下'
                return web.json_response({'ok': True, 'item': saved, 'updated': matched_existing is not None, 'text': f'好的，已{verb}{_cd_spoken_desc(saved)}{pin_s}'})

            if act in ('delete', 'remove', 'cancel'):
                items = countdowns.list_enriched(today)
                if body.get('all') is True:
                    removed_list = []
                    for e in items:
                        rem = await _io(countdowns.remove, e['id'])
                        if rem:
                            removed_list.append({'id': rem['id'], 'title': rem['title']})
                    if removed_list:
                        _forget_state()
                    return web.json_response({
                        'ok': True,
                        'deleted': removed_list,
                        'count': len(removed_list),
                        'text': f'已删除全部 {len(removed_list)} 条倒数日' if removed_list else '家里现在没有倒数日记录',
                    })
                if not items:
                    return web.json_response({'ok': False, 'text': '家里现在没有倒数日记录'})
                cid = str(body.get('id') or '').strip()
                kw = ' '.join(str(body.get('keyword') or body.get('title') or '').split())
                if cid:
                    hits = [e for e in items if e['id'] == cid] if re.fullmatch(r'[0-9a-f]{12}', cid) else []
                    if not hits:
                        return web.json_response({
                            'ok': False,
                            'items': [_cd_brief(e) for e in items[:12]],
                            'text': f'未找到 ID 为 {cid} 的倒数日',
                        })
                elif kw:
                    exact = [e for e in items if e['title'] == kw]
                    hits = exact if len(exact) == 1 else [e for e in items if kw in e['title']]
                else:
                    hits = items if len(items) == 1 else []
                if len(hits) != 1:
                    names = '、'.join(f'「{e["title"]}」' for e in items[:6])
                    return web.json_response({
                        'ok': False,
                        'items': [_cd_brief(e) for e in items[:12]],
                        'text': f'要删除哪一条倒数日？目前有：{names}',
                    })
                removed = await _io(countdowns.remove, hits[0]['id'])
                _forget_state()
                return web.json_response({
                    'ok': True,
                    'removed': {'id': removed['id'], 'title': removed['title']},
                    'text': f'已删除倒数日「{removed["title"]}」',
                })

            if act in ('pin', 'unpin'):
                items = countdowns.list_enriched(today)
                if not items:
                    return web.json_response({'ok': False, 'text': '家里现在没有倒数日记录'})
                cid = str(body.get('id') or '').strip()
                kw = ' '.join(str(body.get('keyword') or body.get('title') or '').split())
                if cid:
                    hits = [e for e in items if e['id'] == cid] if re.fullmatch(r'[0-9a-f]{12}', cid) else []
                    if not hits:
                        return web.json_response({
                            'ok': False,
                            'items': [_cd_brief(e) for e in items[:12]],
                            'text': f'未找到 ID 为 {cid} 的倒数日',
                        })
                else:
                    exact = [e for e in items if kw and e['title'] == kw]
                    hits = exact if len(exact) == 1 else ([e for e in items if kw in e['title']] if kw else (items if len(items) == 1 else []))
                if len(hits) != 1:
                    names = '、'.join(f'「{e["title"]}」' for e in items[:6])
                    prompt = '要取消哪一条的主页置顶' if act == 'unpin' else '要把哪一条置顶到主页'
                    return web.json_response({'ok': False, 'items': [_cd_brief(e) for e in items[:12]], 'text': f'{prompt}？目前有：{names}'})
                want_pin = (act == 'pin') and (body.get('pinned') is not False)
                updated = await _io(countdowns.set_pin, hits[0]['id'], want_pin)
                if want_open:
                    countdowns.trigger_open_ui()
                _forget_state()
                return web.json_response({'ok': True, 'item': updated, 'text': f'已将「{updated["title"]}」{"置顶到屏幕主页" if want_pin else "取消主页置顶"}'})
        except (ValueError, OverflowError, LookupError) as exc:
            return web.json_response({'ok': False, 'text': str(exc)})
        except OSError:
            return web.json_response({'ok': False, 'text': '倒数日保存失败，请稍后再试'})
        return web.json_response({'ok': False, 'text': '不支持的倒数日操作'}, status=400)

    # ---------- 学习工具箱：英语快查词典 / 发音代理 / 生词本持久化 ----------
    dict_memo = {}
    dict_inflight: dict[str, asyncio.Future] = {}
    YOUDAO_DICTS_FILTER = '{"count":99,"dicts":[["ec","ce","rel_word","syno","discriminate","phrs","blng_sents_part","typos"]]}'
    tts_memo = {}
    tts_memo_bytes = 0
    tts_inflight: dict[str, asyncio.Future] = {}
    toolbox_inflight_dicts.extend((dict_inflight, tts_inflight))
    toolbox_last_mono = [time.monotonic()]
    toolbox_dirty = [False]
    tts_sem = asyncio.Semaphore(1)
    vocab_path = eff_state / 'vocab_book.json'
    vocab_lock = asyncio.Lock()
    vocab_memo = {'items': None, 'etag': None, 'body': None}
    vocab_memo_lock = threading.Lock()
    _RE_HTML_TAG = re.compile(r'<[^>]+>')
    _RE_DICT_LATIN40 = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s'.-]{0,40}")
    _RE_DICT_LATIN34 = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s'.-]{0,34}")

    def _clean_dict_text(s) -> str:
        raw = str(s or '')
        if '<' in raw:
            raw = _RE_HTML_TAG.sub('', raw)
        if '&' in raw:
            raw = html.unescape(raw)
        return ' '.join(raw.split())

    def _load_vocab_items() -> list[dict]:
        with vocab_memo_lock:
            if vocab_memo['items'] is not None:
                return vocab_memo['items']
            try:
                raw = json.loads(_read_regular_bytes(vocab_path, 262144, private=True).decode('utf-8'))
                items = [x for x in raw if isinstance(x, dict) and x.get('w')][:300] if isinstance(raw, list) else []
            except Exception:
                items = []
            vocab_memo['items'] = items
            vocab_memo['etag'] = None
            vocab_memo['body'] = None
            return items

    async def _save_vocab_items(items: list[dict]):
        bounded = items[:300]
        await asyncio.get_running_loop().run_in_executor(_IO_POOL, _write_private_json, vocab_path, bounded)
        with vocab_memo_lock:
            vocab_memo['items'] = bounded
            vocab_memo['etag'] = None
            vocab_memo['body'] = None

    def _dict_http_resp(request, body_b: bytes, etag: str):
        hdrs = {'ETag': etag, 'Cache-Control': 'no-store'}
        if etag_matches(request.headers.get('If-None-Match'), etag):
            return web.Response(status=304, headers=hdrs)
        return web.Response(body=body_b, content_type='application/json', charset='utf-8', headers=hdrs)

    async def _read_stream_bounded(resp, limit: int = 524288) -> bytes:
        buf = bytearray()
        async for chunk in resp.content.iter_chunked(32768):
            if not chunk:
                continue
            rem = limit - len(buf)
            if rem <= 0:
                break
            buf.extend(chunk[:rem])
            if len(buf) >= limit:
                break
        return bytes(buf)

    def _consume_fut_exc(fut_obj: asyncio.Future):
        with contextlib.suppress(BaseException):
            if not fut_obj.cancelled():
                fut_obj.exception()

    def _launch_inflight(inflight_map: dict, key, coro):
        task = asyncio.create_task(coro)
        inflight_map[key] = task

        def _cleanup(t, m=inflight_map, k=key):
            _consume_fut_exc(t)
            if m.get(k) is t:
                m.pop(k, None)

        task.add_done_callback(_cleanup)
        return task

    async def get_dict_lookup(request):
        if not _plg_on('dict'):
            return _plg_off_resp('英语词典与生词本插件已关闭')
        toolbox_last_mono[0] = time.monotonic()
        toolbox_dirty[0] = True
        q = ' '.join(str(request.query.get('q') or '').strip().split())[:60]
        if not q:
            return web.json_response({'ok': True, 'q': '', 'entry': None, 'suggest': []})
        ck = q.lower()
        now_m = time.monotonic()
        hit = dict_memo.get(ck)
        if hit and now_m - hit[0] < hit[1]:
            dict_memo[ck] = dict_memo.pop(ck)
            return _dict_http_resp(request, hit[2], hit[3])
        inflight = dict_inflight.get(ck)
        if inflight is not None:
            body_b, etag = await asyncio.shield(inflight)
            return _dict_http_resp(request, body_b, etag)
        sess = request.app[SESSION]
        to = aiohttp.ClientTimeout(total=3.6, sock_connect=2.0)
        headers = {'User-Agent': 'Mozilla/5.0'}

        async def _fetch_sug():
            out = []
            async with sess.get(
                'https://dict.youdao.com/suggest',
                params={'num': '10', 'ver': '3.0', 'doctype': 'json', 'cache': 'false', 'le': 'en', 'q': q},
                headers=headers, timeout=to, allow_redirects=False,
            ) as r_s:
                if r_s.status != 200:
                    raise RuntimeError(f'suggest http {r_s.status}')
                js = json.loads((await _read_stream_bounded(r_s, 524288)).decode('utf-8', 'replace'))
                for it in ((js.get('data') or {}).get('entries') or [])[:10]:
                    if isinstance(it, dict) and it.get('entry'):
                        ew = _clean_dict_text(it['entry'])[:48]
                        em = _clean_dict_text(it.get('explain') or '')[:90]
                        if ew:
                            out.append({'w': ew, 'm': em})
            return out

        async def _fetch_detail():
            ent = None
            tps = []
            api_url = 'https://dict.youdao.com/jsonapi_s?doctype=json&jsonversion=4'
            form = {'q': q, 'le': 'en', 't': '1', 'client': 'web', 'keyfrom': 'webdict', 'dicts': YOUDAO_DICTS_FILTER}
            async with sess.post(api_url, data=form, headers=headers, timeout=to, allow_redirects=False) as r_d:
                if r_d.status != 200:
                    raise RuntimeError(f'detail http {r_d.status}')
                else:
                    jd = json.loads((await _read_stream_bounded(r_d, 524288)).decode('utf-8', 'replace'))
                    ec_top = jd.get('ec') if isinstance(jd.get('ec'), dict) else {}
                    exams = [str(x) for x in (ec_top.get('exam_type') or []) if str(x) in ('初中', '高中', '高考', 'CET4', 'CET6', '考研', '雅思', '托福')][:5]
                    ec = ec_top.get('word') or {}
                    if isinstance(ec, list):
                        ec = ec[0] if ec else {}
                    if not isinstance(ec, dict):
                        ec = {}
                    trs = []
                    for tr in (ec.get('trs') or [])[:8]:
                        if isinstance(tr, dict):
                            pos = _clean_dict_text(tr.get('pos') or '')
                            tran = _clean_dict_text(tr.get('tran') or '')
                            if tran:
                                trs.append({'pos': pos, 'tran': tran})
                    ce_raw = (jd.get('ce') or {}).get('word') if isinstance(jd.get('ce'), dict) else None
                    ce_blocks = ce_raw if isinstance(ce_raw, list) else ([ce_raw] if isinstance(ce_raw, dict) else [])
                    ce_trs = []
                    ce_words = []
                    for w_blk in ce_blocks[:2]:
                        if not isinstance(w_blk, dict):
                            continue
                        for tr in (w_blk.get('trs') or [])[:8]:
                            if not isinstance(tr, dict):
                                continue
                            txt = _clean_dict_text(tr.get('#text') or '')
                            tran = _clean_dict_text(tr.get('#tran') or '')
                            if txt:
                                ce_trs.append({'pos': '汉译英', 'tran': f'{txt}  {tran}'.strip()})
                                if _RE_DICT_LATIN40.fullmatch(txt):
                                    ce_words.append({'w': txt[:42], 'm': tran[:70]})
                    if not trs and ce_trs:
                        trs = ce_trs
                    wfs = []
                    for wf in (ec.get('wfs') or [])[:7]:
                        wfo = wf.get('wf') if isinstance(wf, dict) else None
                        if isinstance(wfo, dict) and wfo.get('name') and wfo.get('value'):
                            wfs.append({'k': _clean_dict_text(wfo['name']), 'v': _clean_dict_text(wfo['value'])})
                    rels = []
                    rel_raw = (jd.get('rel_word') or {}).get('rels') if isinstance(jd.get('rel_word'), dict) else []
                    for rb in (rel_raw or [])[:5]:
                        ro = rb.get('rel') if isinstance(rb, dict) else None
                        if not isinstance(ro, dict):
                            continue
                        rpos = _clean_dict_text(ro.get('pos') or '')
                        for rw in (ro.get('words') or [])[:3]:
                            if isinstance(rw, dict) and rw.get('word'):
                                rw_w = _clean_dict_text(rw['word'])[:40]
                                if rw_w:
                                    rels.append({'pos': rpos, 'w': rw_w, 'm': _clean_dict_text(rw.get('tran') or '')[:70]})
                                if len(rels) >= 8:
                                    break
                        if len(rels) >= 8:
                            break
                    synos = []
                    syno_raw = (jd.get('syno') or {}).get('synos') if isinstance(jd.get('syno'), dict) else []
                    for sb in (syno_raw or [])[:3]:
                        if not isinstance(sb, dict):
                            continue
                        ws = [
                            wc for wc in (_clean_dict_text(w)[:36] for w in (sb.get('ws') or []))
                            if wc and _RE_DICT_LATIN34.fullmatch(wc)
                        ][:5]
                        if ws:
                            synos.append({'pos': _clean_dict_text(sb.get('pos') or ''), 'm': _clean_dict_text(sb.get('tran') or '')[:60], 'ws': ws})
                    discrim = []
                    disc_data = (jd.get('discriminate') or {}).get('data') if isinstance(jd.get('discriminate'), dict) else []
                    if disc_data and isinstance(disc_data[0], dict):
                        for ug in (disc_data[0].get('usages') or [])[:5]:
                            if isinstance(ug, dict) and ug.get('headword') and ug.get('usage'):
                                dw = _clean_dict_text(ug['headword'])[:36]
                                du = _clean_dict_text(ug['usage'])[:120]
                                if dw and du:
                                    discrim.append({'w': dw, 'u': du})
                    phrases = []
                    for ph in (((jd.get('phrs') or {}).get('phrs')) or [])[:6]:
                        if not isinstance(ph, dict):
                            continue
                        p_hw = _clean_dict_text(ph.get('headword') or '')
                        p_tr = ', '.join(pt for pt in (_clean_dict_text(x) for x in (ph.get('translations') or [])) if pt)
                        if p_hw and p_tr:
                            phrases.append({'p': p_hw[:60], 'm': p_tr[:80]})
                    sents = []
                    for sp in (((jd.get('blng_sents_part') or {}).get('sentence-pair')) or [])[:4]:
                        if not isinstance(sp, dict):
                            continue
                        en_s = _clean_dict_text(sp.get('sentence') or '')
                        zh_s = _clean_dict_text(sp.get('sentence-translation') or '')
                        if en_s and zh_s:
                            sents.append({'en': en_s[:170], 'zh': zh_s[:130]})
                    typo_raw = (jd.get('typos') or {}).get('typo') if isinstance(jd.get('typos'), dict) else []
                    for tp_it in (typo_raw or [])[:5]:
                        if isinstance(tp_it, dict) and tp_it.get('word'):
                            tw = _clean_dict_text(tp_it['word'])[:42]
                            if tw:
                                tps.append({'w': tw, 'm': _clean_dict_text(tp_it.get('trans') or '')[:80]})
                    uk = _clean_dict_text(ec.get('ukphone') or '')
                    us = _clean_dict_text(ec.get('usphone') or '')
                    if trs or phrases or sents or ce_words:
                        ent = {
                            'w': (_clean_dict_text(ec.get('return-phrase') or '') or q)[:48],
                            'uk': f'/{uk}/' if uk and not uk.startswith('/') else uk,
                            'us': f'/{us}/' if us and not us.startswith('/') else us,
                            'exams': exams,
                            'trs': trs,
                            'ce_words': ce_words,
                            'wfs': wfs,
                            'rels': rels,
                            'synos': synos,
                            'discrim': discrim,
                            'phrases': phrases,
                            'sents': sents,
                        }
            return ent, tps

        async def _run_lookup():
            sug_res, det_res = await asyncio.gather(_fetch_sug(), _fetch_detail(), return_exceptions=True)
            sug_err = isinstance(sug_res, Exception)
            det_err = isinstance(det_res, Exception)
            suggest = [] if sug_err else sug_res
            entry, typos = (None, []) if det_err else det_res
            offline = (sug_err and det_err) or (det_err and entry is None and not suggest and not typos)
            res = {'ok': True, 'q': q, 'entry': entry, 'suggest': suggest, 'typos': typos, 'offline': offline}
            body_b = json.dumps(res, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            etag = _etag_of(body_b)
            ttl = 5.0 if offline else (86400.0 if entry else 180.0)
            if ck in dict_memo:
                dict_memo.pop(ck, None)
            elif len(dict_memo) >= 256:
                dict_memo.pop(next(iter(dict_memo)))
            dict_memo[ck] = (time.monotonic(), ttl, body_b, etag)
            return body_b, etag

        task = _launch_inflight(dict_inflight, ck, _run_lookup())
        body_b, etag = await asyncio.shield(task)
        return _dict_http_resp(request, body_b, etag)

    def _is_valid_mp3(b: bytes) -> bool:
        return len(b) >= 256 and (b[:3] == b'ID3' or (b[0] == 0xFF and (b[1] & 0xE0) == 0xE0))

    async def _mp3_to_wav48(mp3_bytes: bytes) -> bytes:
        """转码为 48kHz 单声道 16-bit 标准 RIFF WAV 并补 180ms 静音尾帧，自动兼容 ADTS AAC 与 MP3，匹配 PipeWire 48kHz 零重采样播放。"""
        proc = None
        if len(mp3_bytes) < 128:
            return b''
        if mp3_bytes[:2] in (b'\xff\xf1', b'\xff\xf9'):
            fmt_args = ('-f', 'aac')
        elif _is_valid_mp3(mp3_bytes):
            fmt_args = ('-f', 'mp3')
        else:
            fmt_args = ()
        try:
            proc = await asyncio.create_subprocess_exec(
                'ffmpeg', '-nostdin', '-v', 'error', '-threads', '1',
                *fmt_args, '-i', 'pipe:0', '-ar', '48000', '-ac', '1', '-f', 's16le', 'pipe:1',
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            pcm, _ = await asyncio.wait_for(proc.communicate(mp3_bytes), timeout=5.0)
            if proc.returncode != 0 or len(pcm) < 1024:
                return b''
            pcm_padded = pcm + (b'\x00' * (48000 * 2 * 180 // 1000))
            data_len = len(pcm_padded)
            hdr = struct.pack('<4sI4s4sIHHIIHH4sI', b'RIFF', 36 + data_len, b'WAVE', b'fmt ', 16, 1, 1, 48000, 96000, 2, 16, b'data', data_len)
            return hdr + pcm_padded
        except Exception:
            if proc and proc.returncode is None:
                with contextlib.suppress(Exception):
                    proc.kill()
                    await proc.wait()
            return b''

    def _audio_range_response(request, data: bytes, ctype: str = 'audio/wav', etag: str = ''):
        total = len(data)
        rng = request.headers.get('Range') or ''
        et = etag or f'"{hashlib.blake2b(data, digest_size=8).hexdigest()}"'
        base_headers = {
            'Accept-Ranges': 'bytes',
            'Cache-Control': 'private, max-age=3600',
            'ETag': et,
        }
        if not rng and etag_matches(request.headers.get('If-None-Match'), et):
            return web.Response(status=304, headers=base_headers)
        m = re.match(r'^bytes=(\d*)-(\d*)$', rng.strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else (total - 1)
            else:
                suffix = int(m.group(2))
                start = max(0, total - suffix)
                end = total - 1
            if start >= total or end < start:
                return web.Response(status=416, headers={'Content-Range': f'bytes */{total}'})
            end = min(end, total - 1)
            hdrs = dict(base_headers)
            hdrs['Content-Range'] = f'bytes {start}-{end}/{total}'
            return web.Response(status=206, body=data[start:end + 1], content_type=ctype, headers=hdrs)
        return web.Response(body=data, content_type=ctype, headers=base_headers)

    async def get_dict_tts(request):
        nonlocal tts_memo_bytes
        if not _plg_on('dict'):
            return _plg_off_resp('英语词典与生词本插件已关闭')
        toolbox_last_mono[0] = time.monotonic()
        toolbox_dirty[0] = True
        w = ' '.join(str(request.query.get('word') or '').strip().split())[:220]
        tp_raw = str(request.query.get('type') or '2').strip()
        is_sent = tp_raw == '3' or len(w) > 40 or bool(re.search(r'[,.;:?!"–—…]', w))
        if is_sent:
            if not w or not re.search(r'[A-Za-zÀ-ÿ]', w) or re.search(r'[\x00-\x1f\x7f<>\\`]', w):
                raise web.HTTPBadRequest()
            tk = f's:{w.lower()}'
            yd_params = {'audio': w, 'le': 'eng'}
        else:
            w = w.replace('’', "'").replace('‘', "'")
            tp = '1' if tp_raw == '1' else '2'
            if not w or not re.fullmatch(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s'.-]{0,49}", w):
                raise web.HTTPBadRequest()
            tk = f'{tp}:{w.lower()}'
            yd_params = {'audio': w, 'type': tp}
        cached_item = tts_memo.get(tk)
        if cached_item:
            tts_memo[tk] = tts_memo.pop(tk)
            return _audio_range_response(request, cached_item[1], cached_item[0], cached_item[2])

        inflight = tts_inflight.get(tk)
        if inflight is not None:
            item = await asyncio.shield(inflight)
            if not item:
                raise web.HTTPBadGateway()
            return _audio_range_response(request, item[1], item[0], item[2])

        sess = request.app[SESSION]

        async def _run_tts():
            nonlocal tts_memo_bytes
            item = None
            raw_mp3 = b''
            # 1) Youdao dictvoice (read full stream cleanly via iter_chunked)
            try:
                async with sess.get(
                    'https://dict.youdao.com/dictvoice',
                    params=yd_params,
                    headers={'User-Agent': 'Mozilla/5.0'},
                    timeout=aiohttp.ClientTimeout(total=6.0, sock_connect=2.5),
                    allow_redirects=False,
                ) as resp:
                    if resp.status == 200:
                        cand = await _read_stream_bounded(resp, 524288)
                        if _is_valid_mp3(cand):
                            raw_mp3 = cand
            except Exception:
                raw_mp3 = b''
            # 2) Fallback: Baidu TTS (normalize typographic dashes/quotes before calling gettts)
            if not raw_mp3:
                bd_lan = 'uk' if tp_raw == '1' else 'en'
                bd_text = (
                    w.replace('–', ', ')
                     .replace('—', ', ')
                     .replace('’', "'")
                     .replace('‘', "'")
                     .replace('“', '"')
                     .replace('”', '"')
                     .replace('…', '...')
                )
                try:
                    async with sess.get(
                        'https://fanyi.baidu.com/gettts',
                        params={'lan': bd_lan, 'text': bd_text, 'spd': '3', 'source': 'web'},
                        headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://fanyi.baidu.com/'},
                        timeout=aiohttp.ClientTimeout(total=6.0, sock_connect=2.5),
                        allow_redirects=False,
                    ) as resp:
                        if resp.status == 200:
                            cand = await _read_stream_bounded(resp, 524288)
                            if _is_valid_mp3(cand):
                                raw_mp3 = cand
                except Exception:
                    raw_mp3 = b''
            if raw_mp3:
                async with tts_sem:
                    wav = await _mp3_to_wav48(raw_mp3)
                ab = wav if wav else raw_mp3
                act = 'audio/wav' if wav else 'audio/mpeg'
                aet = f'"{hashlib.blake2b(ab, digest_size=8).hexdigest()}"'
                item = (act, ab, aet)
                if tk in tts_memo:
                    tts_memo_bytes -= len(tts_memo.pop(tk)[1])
                tts_memo[tk] = item
                tts_memo_bytes += len(ab)
                while len(tts_memo) > 32 or (tts_memo_bytes > 6 * 1024 * 1024 and len(tts_memo) > 1):
                    _, ev, _ = tts_memo.pop(next(iter(tts_memo)))
                    tts_memo_bytes -= len(ev)
            return item

        task = _launch_inflight(tts_inflight, tk, _run_tts())
        item = await asyncio.shield(task)
        if not item:
            raise web.HTTPBadGateway()
        return _audio_range_response(request, item[1], item[0], item[2])

    # ---------- 学习工具箱：全球主要货币实时汇率（新浪实时直连 + 多源兜底 + 本地持久化） ----------
    FX_TTL = 12 * 3600
    FX_SEED_RATES = {
        'CNY': 1.0, 'USD': 0.1502, 'EUR': 0.1388, 'JPY': 24.11, 'HKD': 1.176,
        'GBP': 0.1158, 'AUD': 0.2267, 'CAD': 0.2143, 'SGD': 0.1944, 'KRW': 198.5,
        'TWD': 4.95, 'THB': 5.09, 'CHF': 0.1276, 'NZD': 0.278, 'MYR': 0.626,
        'MOP': 1.212, 'RUB': 12.43, 'VND': 3946.0, 'PHP': 9.64, 'IDR': 2764.0,
        'INR': 13.97, 'AED': 0.5516, 'SAR': 0.5636, 'BRL': 0.840, 'MXN': 2.941,
        'TRY': 7.64, 'ZAR': 2.608, 'SEK': 1.556, 'NOK': 1.480, 'DKK': 1.037,
        'PLN': 0.616,
    }
    FX_CODES = tuple(FX_SEED_RATES.keys())
    fx_path = eff_state / 'fx_rates.json'
    fx_memo = {'ts': 0.0, 'fail_until': 0.0, 'data': None, 'body': None, 'etag': None}
    fx_lock = asyncio.Lock()

    def _set_fx_memo(payload: dict, ts_val: float | None = None, fail_until: float = 0.0):
        raw_b = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if ts_val is not None:
            fx_memo['ts'] = ts_val
        fx_memo['fail_until'] = fail_until
        fx_memo['data'] = payload
        fx_memo['body'] = raw_b
        fx_memo['etag'] = _etag_of(raw_b)

    def _fx_http_resp(request, allow_304: bool = True):
        et = fx_memo['etag']
        hdrs = {'ETag': et, 'Cache-Control': 'no-store'}
        if allow_304 and etag_matches(request.headers.get('If-None-Match'), et):
            return web.Response(status=304, headers=hdrs)
        return web.Response(body=fx_memo['body'], content_type='application/json', charset='utf-8', headers=hdrs)

    def _load_fx_cache():
        try:
            d = json.loads(_read_regular_bytes(fx_path, 131072, private=True).decode('utf-8'))
            if isinstance(d, dict) and isinstance(d.get('rates'), dict):
                return d
        except Exception:
            pass
        return None

    async def _save_fx_cache(payload: dict):
        await asyncio.get_running_loop().run_in_executor(_IO_POOL, _write_private_json, fx_path, payload)

    def _fx_sane(code: str, v: float) -> bool:
        seed = FX_SEED_RATES.get(code)
        return bool(seed and v > 0 and 0.08 <= (v / seed) <= 12.0)

    async def _fetch_live_fx(sess):
        rates = {}
        sources = []
        quote_time = ''
        non_cny = [c for c in FX_CODES if c != 'CNY']
        # 1) Primary: Sina Finance real-time FX feed (~130ms, intraday ticks)
        try:
            syms = ','.join(f'fx_s{c.lower()}cny' for c in non_cny)
            url = f'https://hq.sinajs.cn/list={syms}'
            async with sess.get(
                url,
                headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn'},
                timeout=aiohttp.ClientTimeout(total=2.3, sock_connect=1.5),
                allow_redirects=False,
            ) as resp:
                if resp.status == 200:
                    raw_b = await _read_stream_bounded(resp, 131072)
                    txt = raw_b.decode('gbk', 'replace')
                    for line in txt.splitlines():
                        if 'hq_str_fx_s' not in line or '="' not in line:
                            continue
                        code = line.split('hq_str_fx_s', 1)[1].split('cny=', 1)[0].upper()
                        if code not in FX_SEED_RATES or code == 'CNY':
                            continue
                        val = line.split('="', 1)[1].rstrip('";')
                        if not val:
                            continue
                        parts = val.split(',')
                        try:
                            px = float(parts[1])
                        except Exception:
                            px = 0.0
                        if px > 0 and _fx_sane(code, 1.0 / px):
                            rates[code] = 1.0 / px
                            if parts[0] and ':' in parts[0] and parts[0] > quote_time:
                                quote_time = parts[0][:8]
                    if rates:
                        sources.append('新浪财经实时')
        except Exception:
            pass

        # 2) Secondary: open.er-api.com (fill any missing or full fallback)
        if len(rates) < len(non_cny):
            try:
                async with sess.get(
                    'https://open.er-api.com/v6/latest/CNY',
                    headers={'User-Agent': 'Mozilla/5.0'},
                    timeout=aiohttp.ClientTimeout(total=2.3, sock_connect=1.5),
                    allow_redirects=False,
                ) as resp:
                    if resp.status == 200:
                        jd = json.loads((await _read_stream_bounded(resp, 524288)).decode('utf-8', 'replace'))
                        rm = jd.get('rates') if isinstance(jd, dict) else None
                        if isinstance(rm, dict) and rm:
                            filled = 0
                            for c in non_cny:
                                if c not in rates and rm.get(c):
                                    v = float(rm[c])
                                    if _fx_sane(c, v):
                                        rates[c] = v
                                        filled += 1
                            if filled:
                                sources.append('ExchangeRate')
                                if not quote_time:
                                    quote_time = str(jd.get('time_last_update_utc') or '')[:22]
            except Exception:
                pass

        # 3) Tertiary: jsDelivr currency-api fallback
        if len(rates) < len(non_cny):
            try:
                async with sess.get(
                    'https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/cny.json',
                    headers={'User-Agent': 'Mozilla/5.0'},
                    timeout=aiohttp.ClientTimeout(total=2.3, sock_connect=1.5),
                    allow_redirects=False,
                ) as resp:
                    if resp.status == 200:
                        jd = json.loads((await _read_stream_bounded(resp, 524288)).decode('utf-8', 'replace'))
                        rm = jd.get('cny') if isinstance(jd, dict) else None
                        if isinstance(rm, dict) and rm:
                            filled = 0
                            for c in non_cny:
                                if c not in rates and rm.get(c.lower()):
                                    v = float(rm[c.lower()])
                                    if _fx_sane(c, v):
                                        rates[c] = v
                                        filled += 1
                            if filled:
                                sources.append('CurrencyAPI')
                                if not quote_time:
                                    quote_time = str(jd.get('date') or '')[:16]
            except Exception:
                pass

        return rates, ' + '.join(sources), quote_time

    async def get_fx_rates(request):
        if not _plg_on('fx'):
            return _plg_off_resp('实时汇率换算插件已关闭')
        force = str(request.query.get('refresh') or '').strip().lower() in ('1', 'true', 'yes')
        now_m = time.monotonic()
        now_ts = int(time.time())
        if not force and fx_memo['data'] and fx_memo['body'] and (
            (not fx_memo['data'].get('offline') and (now_m - fx_memo['ts'] < FX_TTL))
            or (fx_memo['data'].get('offline') and now_m < fx_memo['fail_until'])
        ):
            return _fx_http_resp(request, allow_304=True)

        async with fx_lock:
            now_m = time.monotonic()
            now_ts = int(time.time())
            if not force and fx_memo['data'] and fx_memo['body'] and (
                (not fx_memo['data'].get('offline') and (now_m - fx_memo['ts'] < FX_TTL))
                or (fx_memo['data'].get('offline') and now_m < fx_memo['fail_until'])
            ):
                return _fx_http_resp(request, allow_304=True)

            disk = await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_fx_cache)
            if not force and disk and not disk.get('offline'):
                age = now_ts - int(disk.get('updated_at') or 0)
                if 0 <= age < FX_TTL:
                    _set_fx_memo(disk, ts_val=now_m - age, fail_until=0.0)
                    return _fx_http_resp(request, allow_304=True)

            sess = request.app[SESSION]
            live_rates, src, qtime = await _fetch_live_fx(sess)
            disk_rates = (disk.get('rates') if disk else None) or {}

            if len(live_rates) >= 20:
                merged = {'CNY': 1.0}
                for c in FX_CODES:
                    if c == 'CNY':
                        continue
                    v = live_rates.get(c) or disk_rates.get(c) or FX_SEED_RATES[c]
                    merged[c] = round(float(v), 8)
                payload = {
                    'ok': True,
                    'base': 'CNY',
                    'rates': merged,
                    'source': src or '新浪财经实时',
                    'quote_time': qtime or time.strftime('%H:%M:%S'),
                    'updated_at': now_ts,
                    'offline': False,
                }
                _set_fx_memo(payload, ts_val=now_m, fail_until=0.0)
                with contextlib.suppress(Exception):
                    await _save_fx_cache(payload)
                return _fx_http_resp(request, allow_304=not force)

            # Offline fallback: prefer saved disk cache, else seed rates (brief negative cache avoids 7s stalls)
            fallback_rates = {'CNY': 1.0}
            for c in FX_CODES:
                if c == 'CNY':
                    continue
                fallback_rates[c] = round(float(disk_rates.get(c) or FX_SEED_RATES[c]), 8)
            payload = {
                'ok': True,
                'base': 'CNY',
                'rates': fallback_rates,
                'source': (disk.get('source') + '（离线缓存）') if disk else '内置参考汇率（离线）',
                'quote_time': (disk.get('quote_time') if disk else '') or '离线参考',
                'updated_at': (disk.get('updated_at') if disk else now_ts) or now_ts,
                'offline': True,
            }
            _set_fx_memo(payload, ts_val=None, fail_until=now_m + 20.0)
            return _fx_http_resp(request, allow_304=not force)

    async def vocab_api(request):
        if request.method == 'GET':
            items = _load_vocab_items() if vocab_memo['items'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_vocab_items)
            if vocab_memo['body'] is None:
                raw_b = json.dumps({'ok': True, 'items': items}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                vocab_memo['body'] = raw_b
                vocab_memo['etag'] = f'"{hashlib.blake2b(raw_b, digest_size=8).hexdigest()}"'
            et = vocab_memo['etag']
            hdrs = {'ETag': et, 'Cache-Control': 'no-store'}
            if etag_matches(request.headers.get('If-None-Match'), et):
                return web.Response(status=304, headers=hdrs)
            return web.Response(body=vocab_memo['body'], content_type='application/json', charset='utf-8', headers=hdrs)
        if not _plg_on('dict'):
            return _plg_off_resp('英语词典与生词本插件已关闭')
        body = await body_of(request)
        act = str(body.get('action') or 'toggle').strip()
        w = str(body.get('w') or '').strip()[:48]
        async with vocab_lock:
            items = list(_load_vocab_items() if vocab_memo['items'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_vocab_items))
            if act == 'clear':
                await _save_vocab_items([])
                return web.json_response({'ok': True, 'items': []})
            if not w:
                return web.json_response({'ok': False, 'error': '缺少单词'}, status=400)
            wl = w.lower()
            existed = any(str(x.get('w') or '').lower() == wl for x in items)
            if act == 'remove' or (act == 'toggle' and existed):
                items = [x for x in items if str(x.get('w') or '').lower() != wl]
                saved = False
            else:
                items = [x for x in items if str(x.get('w') or '').lower() != wl]
                items.insert(0, {
                    'w': w,
                    'ph': str(body.get('ph') or '')[:40],
                    'm': str(body.get('m') or '')[:120],
                    'at': int(time.time()),
                })
                saved = True
            await _save_vocab_items(items)
            return web.json_response({'ok': True, 'saved': saved, 'items': items})

    # ---------- 学习工具箱：48 国际音标本地真人录音（转 48kHz WAV 内存缓存，零联网零卡顿） ----------
    ipa_wav_memo: dict[int, tuple[str, bytes, str]] = {}
    ipa_inflight: dict[int, asyncio.Future] = {}
    toolbox_inflight_dicts.append(ipa_inflight)

    async def get_dict_ipa(request):
        if not _plg_on('dict'):
            return _plg_off_resp('英语词典与生词本插件已关闭')
        toolbox_last_mono[0] = time.monotonic()
        toolbox_dirty[0] = True
        raw_id = str(request.match_info.get('id') or '').strip().lower()
        m_id = re.fullmatch(r'(?:ipa_)?0*([1-9]|[1-3][0-9]|4[0-8])(?:\.mp3|\.wav)?', raw_id)
        if not m_id:
            raise web.HTTPBadRequest()
        idx = int(m_id.group(1))
        cached = ipa_wav_memo.get(idx)
        if cached:
            ipa_wav_memo[idx] = ipa_wav_memo.pop(idx)
            return _audio_range_response(request, cached[1], cached[0], cached[2])
        inflight = ipa_inflight.get(idx)
        if inflight is not None:
            item = await asyncio.shield(inflight)
            if not item:
                raise web.HTTPNotFound()
            return _audio_range_response(request, item[1], item[0], item[2])
        mp3_file = SHARE / 'ipa' / f'ipa_{idx:02d}.mp3'
        if not mp3_file.is_file():
            raise web.HTTPNotFound()
        loop = asyncio.get_running_loop()

        async def _run_ipa():
            raw_mp3 = await loop.run_in_executor(_IO_POOL, lambda: _read_regular_bytes(mp3_file, 2097152, private=False))
            async with tts_sem:
                wav = await _mp3_to_wav48(raw_mp3)
            ab = wav if wav else raw_mp3
            act = 'audio/wav' if wav else 'audio/mpeg'
            aet = f'"{hashlib.blake2b(ab, digest_size=8).hexdigest()}"'
            item = (act, ab, aet)
            if idx in ipa_wav_memo:
                ipa_wav_memo.pop(idx, None)
            ipa_wav_memo[idx] = item
            while len(ipa_wav_memo) > 24:
                ipa_wav_memo.pop(next(iter(ipa_wav_memo)))
            return item

        task = _launch_inflight(ipa_inflight, idx, _run_ipa())
        item = await asyncio.shield(task)
        if not item:
            raise web.HTTPNotFound()
        return _audio_range_response(request, item[1], item[0], item[2])

    def _reap_toolbox_caches():
        nonlocal tts_memo_bytes
        if not toolbox_dirty[0]:
            return
        if (time.monotonic() - toolbox_last_mono[0]) < 1800.0:
            return
        if clip_player.is_playing or voice_recorder.is_recording:
            return
        toolbox_dirty[0] = False
        now_m = time.monotonic()
        tts_memo.clear()
        tts_memo_bytes = 0
        ipa_wav_memo.clear()
        cd_conv_memo.clear()
        for dk in [k for k, v in list(dict_memo.items()) if not (v and (now_m - v[0]) < v[1])]:
            dict_memo.pop(dk, None)
        _trim_idle_heap()

    toolbox_reapers.append(_reap_toolbox_caches)

    # ---------- 学习工具箱：双孩全屏大字课程表持久化 ----------
    sched_path = eff_state / 'kid_schedules.json'
    sched_lock = asyncio.Lock()
    sched_memo = {'data': None, 'etag': None, 'body': None}
    sched_ver_box = {'ver': 1}

    def _default_schedules() -> dict:
        return {
            'version': 2,
            'kids': [
                {
                    'id': 'kid1',
                    'name': '大宝',
                    'periods': 7,
                    'am_periods': 4,
                    'has_sat': False,
                    'grid': {
                        '1': ['语文', '数学', '英语', '物理', '历史', '体育', '自习'],
                        '2': ['数学', '英语', '语文', '道法', '地理', '美术', '阅读'],
                        '3': ['英语', '语文', '数学', '物理', '生物', '体育', '信息'],
                        '4': ['语文', '数学', '英语', '历史', '音乐', '地理', '自习'],
                        '5': ['数学', '英语', '语文', '物理', '体育', '班会', '阅读'],
                        '6': ['', '', '', '', '', '', ''],
                    },
                },
                {
                    'id': 'kid2',
                    'name': '二宝',
                    'periods': 6,
                    'am_periods': 4,
                    'has_sat': False,
                    'grid': {
                        '1': ['语文', '数学', '英语', '体育', '美术', '阅读', ''],
                        '2': ['数学', '语文', '科学', '音乐', '道法', '写字', ''],
                        '3': ['英语', '数学', '语文', '体育', '信息', '阅读', ''],
                        '4': ['语文', '英语', '数学', '科学', '美术', '手工', ''],
                        '5': ['数学', '语文', '英语', '体育', '音乐', '班会', ''],
                        '6': ['', '', '', '', '', '', ''],
                    },
                },
            ],
        }

    def _norm_kid_obj(raw_k: dict, idx: int) -> dict:
        def_k = _default_schedules()['kids'][idx]
        if not isinstance(raw_k, dict):
            return def_k
        name = str(raw_k.get('name') or def_k['name']).strip()[:12] or def_k['name']
        try:
            periods = max(5, min(9, int(raw_k.get('periods') or def_k['periods'])))
        except (TypeError, ValueError):
            periods = def_k['periods']
        try:
            am_periods = max(3, min(5, int(raw_k.get('am_periods') or def_k.get('am_periods', 4))))
        except (TypeError, ValueError):
            am_periods = 4
        am_periods = min(am_periods, periods - 1)
        has_sat = bool(raw_k.get('has_sat', False))
        raw_grid = raw_k.get('grid') if isinstance(raw_k.get('grid'), dict) else def_k['grid']
        grid = {}
        for d in ('1', '2', '3', '4', '5', '6'):
            col = raw_grid.get(d) if isinstance(raw_grid.get(d), list) else []
            clean_col = [str(x or '').strip()[:8] for x in col[:9]]
            while len(clean_col) < 9:
                clean_col.append('')
            grid[d] = clean_col
        return {
            'id': f'kid{idx + 1}',
            'name': name,
            'periods': periods,
            'am_periods': am_periods,
            'has_sat': has_sat,
            'grid': grid,
        }

    sched_memo_lock = threading.Lock()

    def _load_schedules() -> dict:
        with sched_memo_lock:
            if sched_memo['data'] is not None:
                return sched_memo['data']
            try:
                raw = json.loads(_read_regular_bytes(sched_path, 131072, private=True).decode('utf-8'))
                raw_kids = raw.get('kids') if isinstance(raw, dict) and isinstance(raw.get('kids'), list) else []
                data = {
                    'version': 2,
                    'kids': [
                        _norm_kid_obj(raw_kids[0] if len(raw_kids) > 0 else None, 0),
                        _norm_kid_obj(raw_kids[1] if len(raw_kids) > 1 else None, 1),
                    ],
                }
            except Exception:
                data = _default_schedules()
                for i in (0, 1):
                    data['kids'][i] = _norm_kid_obj(data['kids'][i], i)
            sched_memo['data'] = data
            sched_memo['etag'] = None
            sched_memo['body'] = None
            return data

    async def _save_schedules(data: dict):
        await asyncio.get_running_loop().run_in_executor(_IO_POOL, _write_private_json, sched_path, data)
        with sched_memo_lock:
            sched_memo['data'] = data
            sched_memo['etag'] = None
            sched_memo['body'] = None
            sched_ver_box['ver'] += 1
        _forget_state()

    def _clone_schedules(src: dict) -> dict:
        return {
            'version': 2,
            'kids': [
                {
                    **k,
                    'grid': {d: list(cols) for d, cols in k['grid'].items()},
                }
                for k in src['kids']
            ],
        }

    async def schedules_api(request):
        if request.method == 'GET':
            d = _load_schedules() if sched_memo['data'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_schedules)
            if sched_memo['body'] is None:
                raw_b = json.dumps({'ok': True, **d}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                sched_memo['body'] = raw_b
                sched_memo['etag'] = f'"{hashlib.blake2b(raw_b, digest_size=8).hexdigest()}"'
            et = sched_memo['etag']
            hdrs = {'ETag': et, 'Cache-Control': 'no-store'}
            if etag_matches(request.headers.get('If-None-Match'), et):
                return web.Response(status=304, headers=hdrs)
            return web.Response(body=sched_memo['body'], content_type='application/json', charset='utf-8', headers=hdrs)
        if not _plg_on('schedule'):
            return _plg_off_resp('孩子双周课表插件已关闭')
        body = await body_of(request)
        act = str(body.get('action') or '').strip()
        kid_id = str(body.get('kid') or 'kid1').strip()
        k_idx = 1 if kid_id == 'kid2' else 0
        async with sched_lock:
            cur = _load_schedules() if sched_memo['data'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_schedules)
            data = _clone_schedules(cur)
            kid = data['kids'][k_idx]
            if act == 'set_cell':
                d = str(body.get('day') or '').strip()
                if d not in ('1', '2', '3', '4', '5', '6'):
                    raise web.HTTPBadRequest()
                try:
                    p = int(body.get('period'))
                except (TypeError, ValueError):
                    raise web.HTTPBadRequest()
                if not (0 <= p < 9):
                    raise web.HTTPBadRequest()
                subj = str(body.get('subject') or '').strip()[:8]
                kid['grid'][d][p] = subj
            elif act == 'update_kid':
                if 'name' in body:
                    nm = str(body.get('name') or '').strip()[:12]
                    if nm:
                        kid['name'] = nm
                if 'periods' in body:
                    try:
                        kid['periods'] = max(5, min(9, int(body.get('periods'))))
                    except (TypeError, ValueError):
                        pass
                if 'am_periods' in body:
                    try:
                        kid['am_periods'] = max(3, min(5, int(body.get('am_periods'))))
                    except (TypeError, ValueError):
                        pass
                kid['am_periods'] = min(int(kid.get('am_periods') or 4), kid['periods'] - 1)
                if 'has_sat' in body:
                    kid['has_sat'] = bool(body.get('has_sat'))
                if isinstance(body.get('grid'), dict):
                    kid = _norm_kid_obj({**kid, 'grid': body['grid']}, k_idx)
                    data['kids'][k_idx] = kid
            elif act == 'clear_grid':
                for d in ('1', '2', '3', '4', '5', '6'):
                    kid['grid'][d] = [''] * 9
            else:
                raise web.HTTPBadRequest()
            await _save_schedules(data)
            return web.json_response({'ok': True, **data})

    # ---------- 学习工具箱：世界时钟（多城市时区列表 + 12/24小时制持久化） ----------
    wc_path = eff_state / 'worldclock.json'
    _PROD_WC_PATH = Path('/var/lib/thinksmart-home/worldclock.json')
    wc_lock = asyncio.Lock()
    wc_memo = {'data': None, 'etag': None, 'body': None, 'sig': None, 'checked_mono': 0.0}
    wc_memo_lock = threading.Lock()
    _RE_IANA_TZ = re.compile(r'^[A-Za-z][A-Za-z0-9_+-]{0,20}(?:/[A-Za-z0-9_+-]{1,32}){1,2}$')
    try:
        _VALID_IANA_TZS = frozenset(zoneinfo.available_timezones())
    except Exception:
        _VALID_IANA_TZS = frozenset()
    _DEFAULT_WC_CITIES = [
        'Asia/Shanghai',
        'Asia/Tokyo',
        'America/New_York',
        'America/Los_Angeles',
        'Europe/London',
        'Europe/Paris',
    ]

    def _norm_wc_tz(v) -> str:
        if not isinstance(v, str):
            return ''
        s = v.strip()
        if not s or len(s) > 64 or not _RE_IANA_TZ.match(s):
            return ''
        if _VALID_IANA_TZS:
            return s if s in _VALID_IANA_TZS else ''
        try:
            ZoneInfo(s)
            return s
        except (ZoneInfoNotFoundError, KeyError, ValueError):
            return ''

    def _norm_wc_data(raw) -> dict:
        if not isinstance(raw, dict):
            return {'version': 1, 'hour12': False, 'cities': list(_DEFAULT_WC_CITIES)}
        hour12 = bool(raw.get('hour12', False))
        raw_cities = raw.get('cities')
        if isinstance(raw_cities, list):
            seen = set()
            cities = []
            for item in raw_cities:
                tz = _norm_wc_tz(item)
                if tz and tz not in seen:
                    seen.add(tz)
                    cities.append(tz)
                    if len(cities) >= 16:
                        break
        else:
            cities = list(_DEFAULT_WC_CITIES)
        return {'version': 1, 'hour12': hour12, 'cities': cities}

    def _load_worldclock(force: bool = False) -> dict:
        with wc_memo_lock:
            now_m = time.monotonic()
            if not force and wc_path == _PROD_WC_PATH and wc_memo['data'] is not None and (now_m - wc_memo['checked_mono']) < 1.5:
                return wc_memo['data']
            cur_sig = _reg_file_sig(wc_path)
            wc_memo['checked_mono'] = now_m
            if wc_memo['data'] is not None and wc_memo['sig'] == cur_sig:
                return wc_memo['data']
            try:
                raw = json.loads(_read_regular_bytes(wc_path, 32768, private=True).decode('utf-8'))
                data = _norm_wc_data(raw)
            except Exception:
                data = _norm_wc_data(None)
            wc_memo['data'] = data
            wc_memo['sig'] = cur_sig
            wc_memo['etag'] = None
            wc_memo['body'] = None
            return data

    def _wc_fast_cached() -> dict | None:
        if wc_path != _PROD_WC_PATH:
            return None
        with wc_memo_lock:
            if wc_memo['data'] is not None and (time.monotonic() - wc_memo['checked_mono']) < 1.5:
                return wc_memo['data']
        return None

    async def _save_worldclock(data: dict):
        norm = _norm_wc_data(data)
        def _write_and_sig():
            _write_private_json(wc_path, norm)
            return _reg_file_sig(wc_path)
        new_sig = await asyncio.get_running_loop().run_in_executor(_IO_POOL, _write_and_sig)
        with wc_memo_lock:
            wc_memo['data'] = norm
            wc_memo['sig'] = new_sig
            wc_memo['checked_mono'] = time.monotonic()
            wc_memo['etag'] = None
            wc_memo['body'] = None

    async def worldclock_api(request):
        cur_local_tz = _tz_key(_local_tz())
        if request.method == 'GET':
            fast = _wc_fast_cached()
            d = fast if fast is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_worldclock, False)
            with wc_memo_lock:
                cur_d = wc_memo['data'] if wc_memo['data'] is not None else d
                if wc_memo['body'] is None or wc_memo.get('local_tz') != cur_local_tz:
                    raw_b = json.dumps({'ok': True, 'local_tz': cur_local_tz, **cur_d}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                    wc_memo['body'] = raw_b
                    wc_memo['etag'] = f'"{hashlib.blake2b(raw_b, digest_size=8).hexdigest()}"'
                    wc_memo['local_tz'] = cur_local_tz
                et = wc_memo['etag']
                body_b = wc_memo['body']
            hdrs = {'ETag': et, 'Cache-Control': 'no-store'}
            if etag_matches(request.headers.get('If-None-Match'), et):
                return web.Response(status=304, headers=hdrs)
            return web.Response(body=body_b, content_type='application/json', charset='utf-8', headers=hdrs)
        if not _plg_on('worldclock'):
            return _plg_off_resp('世界时钟插件已关闭')
        body = await body_of(request)
        act = str(body.get('action') or '').strip()
        async with wc_lock:
            cur = await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_worldclock, True)
            data = {'version': 1, 'hour12': bool(cur.get('hour12', False)), 'cities': list(cur.get('cities') or [])}
            if act == 'add':
                tz = _norm_wc_tz(body.get('tz'))
                if not tz:
                    raise web.HTTPBadRequest()
                if tz not in data['cities']:
                    if len(data['cities']) >= 16:
                        return web.json_response({'ok': False, 'error': '最多添加 16 个城市'}, status=400)
                    data['cities'].append(tz)
            elif act == 'remove':
                tz = _norm_wc_tz(body.get('tz'))
                if not tz:
                    raise web.HTTPBadRequest()
                data['cities'] = [c for c in data['cities'] if c != tz]
            elif act == 'move':
                tz = _norm_wc_tz(body.get('tz'))
                if not tz or tz not in data['cities']:
                    raise web.HTTPBadRequest()
                idx = data['cities'].index(tz)
                if 'to' in body:
                    raw_to = body.get('to')
                    if isinstance(raw_to, bool) or not isinstance(raw_to, int):
                        raise web.HTTPBadRequest()
                    dst = max(0, min(len(data['cities']) - 1, raw_to))
                else:
                    raw_dir = body.get('dir', 0)
                    if isinstance(raw_dir, bool) or not isinstance(raw_dir, int):
                        raise web.HTTPBadRequest()
                    dst = max(0, min(len(data['cities']) - 1, idx + (-1 if raw_dir < 0 else (1 if raw_dir > 0 else 0))))
                if dst != idx:
                    data['cities'].pop(idx)
                    data['cities'].insert(dst, tz)
            elif act == 'set_hour12':
                raw_h12 = body.get('hour12')
                if not isinstance(raw_h12, bool):
                    raise web.HTTPBadRequest()
                data['hour12'] = raw_h12
            elif act == 'set_cities':
                raw_cities = body.get('cities')
                if not isinstance(raw_cities, list):
                    raise web.HTTPBadRequest()
                seen = set()
                cleaned = []
                for item in raw_cities:
                    tz = _norm_wc_tz(item)
                    if not tz:
                        raise web.HTTPBadRequest()
                    if tz not in seen:
                        seen.add(tz)
                        cleaned.append(tz)
                if len(cleaned) > 16:
                    return web.json_response({'ok': False, 'error': '最多添加 16 个城市'}, status=400)
                data['cities'] = cleaned
            elif act == 'reset':
                data['cities'] = list(_DEFAULT_WC_CITIES)
            else:
                raise web.HTTPBadRequest()
            with wc_memo_lock:
                has_file = bool(wc_memo.get('sig') and wc_memo['sig'][1] not in (None, 'bad'))
            if data != cur or not has_file:
                await _save_worldclock(data)
            return web.json_response({'ok': True, 'local_tz': cur_local_tz, **data})

    # ---------- 世界时钟各城市的天气（2026-12-10 Claude：用户要求卡片上的表盘换成天气，接现有的天气插件） ----------
    # 页面开着才会来要，只查「我的时钟」里的城市：实况 30 分钟查一次，逐小时和三天预报 3 小时查一次；
    # 本地那张直接用主页的天气，不另外查。查不到就不给，页面改显示太阳 / 月亮。
    WC_WX_NOW_TTL, WC_WX_FC_TTL, WC_WX_RETRY = 1800.0, 10800.0, 300.0
    # 时区表里写的是加尔各答、埃德蒙顿，页面上显示的是新德里、卡尔加里
    _WC_LL_FIX = {'Asia/Kolkata': (28.61, 77.21), 'America/Edmonton': (51.05, -114.07)}
    _WC_LL_RE = re.compile(r'([+-])(\d{2})(\d{2})(?:\d{2})?([+-])(\d{3})(\d{2})(?:\d{2})?')
    wc_ll = {}         # 时区 -> (纬度, 经度)，来自系统的时区表
    wc_wx = {}         # 时区 -> {now, now_at, hours, days, fc_at, fail_at}
    wc_wx_busy = {}    # 时区 -> 正在查的任务（几个页面同时来要只查一次）
    wc_wx_sem = asyncio.Semaphore(4)

    def _wc_latlon(tz):
        if not wc_ll:
            with contextlib.suppress(OSError, UnicodeDecodeError):
                for line in Path('/usr/share/zoneinfo/zone.tab').read_text('utf-8').splitlines():
                    f = line.split('\t')
                    m = _WC_LL_RE.fullmatch(f[1]) if len(f) > 2 and not line.startswith('#') else None
                    if m:
                        lat, lon = int(m[2]) + int(m[3]) / 60, int(m[5]) + int(m[6]) / 60
                        wc_ll[f[2].strip()] = (-lat if m[1] == '-' else lat, -lon if m[4] == '-' else lon)
            wc_ll.update(_WC_LL_FIX)
        return wc_ll.get(tz)

    def _wc_num(v):
        try:
            return int(round(float(v)))
        except (TypeError, ValueError, OverflowError):
            return None

    def _wc_wx_now(n, at):
        t = _wc_num((n or {}).get('temp'))
        return None if t is None else {
            'temp': t, 'icon': str(n.get('icon') or '')[:4], 'text': str(n.get('text') or '')[:12],
            'feels': _wc_num(n.get('feels', n.get('feelsLike'))), 'humidity': _wc_num(n.get('humidity')), 'at': int(at),
        }

    # WMO 天气代码 -> 页面认的和风图标代码（只用来挑图标：晴 100/150、少云 101/151、阴 104、雨 305、雷 302、雪 400、雾 501）
    def _wc_qw_code(code, day=True):
        c = _wc_num(code)
        if c is None:
            return ''
        if c == 0:
            return '100' if day else '150'
        if c in (1, 2):
            return '101' if day else '151'
        if c == 3:
            return '104'
        if c in (45, 48):
            return '501'
        if c >= 95:
            return '302'
        if 71 <= c <= 77 or c in (85, 86):
            return '400'
        return '305'

    async def _wc_wx_pull(sess, tz, lat, lon):
        """经网关查这个城市的天气（/kiosk/weather?ll=，Open-Meteo），换成页面要的格式。"""
        slot = wc_wx.setdefault(tz, {})
        if hub_http is None:
            slot['fail_at'] = time.monotonic()
            return
        async with wc_wx_sem:
            try:
                res = await hub_http(f'/kiosk/weather?ll={lat:.2f},{lon:.2f}')
            except Exception as e:
                res = {'ok': False, 'error': str(e)}
        w = res.get('weather') if isinstance(res, dict) and res.get('ok') else None
        mono, wall = time.monotonic(), time.time()
        if not isinstance(w, dict):
            was_bad = slot.get('fail_at')
            slot['fail_at'] = mono
            if was_bad is None:
                LOG.warning('worldclock weather %s: %s', tz, (res or {}).get('error') if isinstance(res, dict) else res)
            return
        day = w.get('is_day') != 0
        cur = _wc_wx_now({'temp': w.get('temp'), 'icon': _wc_qw_code(w.get('code'), day), 'text': w.get('text'),
                          'feels': w.get('feels'), 'humidity': w.get('humidity')}, wall)
        if cur:
            slot['now'], slot['now_at'] = cur, mono
        off = w.get('utc_offset') or 0
        hours, days = [], {}
        for h in (w.get('hours') or [])[:24]:
            with contextlib.suppress(AttributeError, TypeError, ValueError):
                t = _wc_num(h.get('temp'))
                at = dt.datetime.fromisoformat(str(h.get('at'))).replace(tzinfo=dt.timezone(dt.timedelta(seconds=off)))
                if t is not None:
                    hd = 6 <= at.hour < 19
                    hours.append([int(at.timestamp()), t, _wc_qw_code(h.get('code'), hd), ''])
        for d in (w.get('days') or [])[:3]:
            with contextlib.suppress(AttributeError):
                lo, hi = _wc_num(d.get('min')), _wc_num(d.get('max'))
                if lo is not None and hi is not None and d.get('iso'):
                    days[str(d['iso'])[:10]] = [lo, hi]
        if hours:
            slot['hours'] = hours
        if days:
            slot['days'] = days
        if hours and days:
            slot['fc_at'] = mono
        slot.pop('fail_at', None)

    def _wc_wx_item(slot):
        now_m, wall = time.monotonic(), time.time()
        out = {}
        if slot.get('now') and now_m - slot.get('now_at', -1e9) < 7200:
            out['now'] = slot['now']
        hours = [h for h in slot.get('hours') or [] if h[0] > wall - 3600]
        if hours:
            out['hours'] = hours
        if out and slot.get('days'):
            out['days'] = slot['days']
        return out

    def _wc_wx_home(det):
        """本地那张：主页的天气换成同样的格式。逐小时列表只写了几点，从取到的那一刻往后数。"""
        if not isinstance(det, dict) or not det.get('ok'):
            return {}
        at = int(det.get('updated') or 0)
        h_at = int(det.get('hourly_at') or at)
        out = {'now': _wc_wx_now(det.get('now'), at)}
        now_cut = time.time() - 3600
        rows = [h for h in det.get('hourly') or [] if isinstance(h, dict)]
        if rows and all(isinstance(h.get('ts'), (int, float)) for h in rows):
            hours = [[int(h['ts']), _wc_num(h.get('temp')), str(h.get('icon') or ''), str(h.get('text') or '')] for h in rows]
            out['hours'] = [h for h in hours if h[1] is not None and h[0] > now_cut]
        else:
            tz_home = _local_tz()
            for k in (0, 1, -1, 2):
                t0 = (h_at // 3600 + k) * 3600
                if rows and dt.datetime.fromtimestamp(t0, tz_home).strftime('%H:%M') == rows[0].get('time'):
                    hours = [[t0 + i * 3600, _wc_num(h.get('temp')), str(h.get('icon') or ''), str(h.get('text') or '')] for i, h in enumerate(rows)]
                    out['hours'] = [h for h in hours if h[1] is not None and h[0] > now_cut]
                    break
        days = {str(d.get('date') or ''): [_wc_num(d.get('min')), _wc_num(d.get('max'))] for d in det.get('daily') or [] if isinstance(d, dict)}
        out['days'] = {k: v for k, v in days.items() if None not in v}
        out = {k: v for k, v in out.items() if v}
        return {**out, 'city': str(det.get('city') or '')[:12]} if out else {}

    async def worldclock_weather_api(request):
        items, on = {}, _plg_on('worldclock') and _plg_on('weather')
        if on:
            sess, home_tz = request.app[SESSION], _tz_key(_local_tz())
            data = await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_worldclock, False)
            cities, now_m, jobs, home_job = data['cities'], time.monotonic(), [], None
            for tz in cities:
                slot, ll = wc_wx.get(tz) or {}, _wc_latlon(tz)
                due = now_m - slot.get('now_at', -1e9) >= WC_WX_NOW_TTL or now_m - slot.get('fc_at', -1e9) >= WC_WX_FC_TTL
                if ll and due and now_m - slot.get('fail_at', -1e9) >= WC_WX_RETRY:
                    if tz not in wc_wx_busy:
                        wc_wx_busy[tz] = _spawn_bg(_wc_wx_pull(sess, tz, *ll))
                        wc_wx_busy[tz].add_done_callback(lambda _t, tz=tz: wc_wx_busy.pop(tz, None))
                    jobs.append(wc_wx_busy[tz])
            jobs += [home_job] if home_job else []
            if jobs:
                await asyncio.wait(jobs, timeout=7.0)      # 页面 9 秒超时；没等到的在后台查完，下次就有
            for tz in [t for t in wc_wx if t not in cities and t not in wc_wx_busy]:
                wc_wx.pop(tz, None)
            for tz in cities:
                it = _wc_wx_item(wc_wx.get(tz) or {})
                if False:
                    if home_job and home_job.done() and not home_job.cancelled() and not home_job.exception():
                        it = _wc_wx_home(home_job.result()[0])
                    else:
                        cached_home = (weather.detail_map.get(get_config_city()) or {}).get('data')
                        it = _wc_wx_home(cached_home) if cached_home else {}
                if it:
                    items[tz] = it
        raw = json.dumps({'ok': True, 'on': on, 'items': items}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        hdrs = {'ETag': _etag_of(raw), 'Cache-Control': 'no-store'}
        if etag_matches(request.headers.get('If-None-Match'), hdrs['ETag']):
            return web.Response(status=304, headers=hdrs)
        return web.Response(body=raw, content_type='application/json', charset='utf-8', headers=hdrs)

    # ---------- 闹钟留言：吃药提醒（和闹铃一样按 HH:MM 到点响铃语音播报 + 饭前饭后次数管理） ----------
    checkin_path = eff_state / 'med_checkins.json'
    checkin_lock = asyncio.Lock()
    med_alarm_retry = asyncio.Event()
    checkin_memo = {'data': None}
    LEGACY_SLOT_TIMES = {
        '早晨': '08:00', '早间': '08:00', '每日1次': '08:00',
        '中午': '12:30', '午间': '12:30',
        '晚上': '19:00', '晚间': '19:00',
        '睡前': '21:00',
    }
    VALID_MEALS = ('饭后', '饭前', '空腹', '睡前', '不限')
    HM_RE = re.compile(r'^([01]?\d|2[0-3]):([0-5]\d)$')

    def _checkin_day_str(now_dt: dt.datetime | None = None) -> str:
        # 凌晨 04:00 作为跨日分界，确保半夜睡前用药仍归入当天不串日
        cur = now_dt or dt.datetime.now(_local_tz())
        return (cur - dt.timedelta(hours=4)).date().isoformat()

    def _hm_eff_min(hm: str) -> int:
        m = HM_RE.match(str(hm or '').strip())
        if not m:
            return 8 * 60
        h, mi = int(m.group(1)), int(m.group(2))
        if h < 4:
            h += 24
        return h * 60 + mi

    def _now_eff_min(now_dt: dt.datetime) -> int:
        h = now_dt.hour + (24 if now_dt.hour < 4 else 0)
        return h * 60 + now_dt.minute

    def _infer_med_cat(title: str, raw_cat: str = '') -> str:
        c = str(raw_cat or '').strip()[:8]
        if c in ('med', 'eye', 'vit'):
            return c
        if any(k in title for k in ('眼', '阿托品', 'OK镜', '泪液', '鼻', '药膏', '外用')):
            return 'eye'
        if any(k in title for k in ('维', '钙', '叶黄素', '益生菌', 'DHA', '铁', '锌')):
            return 'vit'
        return 'med'

    def _norm_med_times(raw_times, raw_slots=None) -> list[str]:
        src = raw_times if isinstance(raw_times, list) and raw_times else (raw_slots if isinstance(raw_slots, list) else [])
        seen = []
        for x in src:
            s = str(x or '').strip()
            if s in LEGACY_SLOT_TIMES:
                s = LEGACY_SLOT_TIMES[s]
            m = HM_RE.match(s)
            if m:
                norm_hm = f'{int(m.group(1)):02d}:{int(m.group(2)):02d}'
                if norm_hm not in seen:
                    seen.append(norm_hm)
        seen.sort(key=_hm_eff_min)
        return seen[:4] or ['08:00', '19:00']

    def _norm_meal(raw_meal, legacy_note: str = '') -> str:
        meal = str(raw_meal or '').strip()[:8]
        if not meal and legacy_note:
            if '空腹' in legacy_note:
                meal = '空腹'
            elif '饭前' in legacy_note:
                meal = '饭前'
            elif '饭后' in legacy_note:
                meal = '饭后'
            elif '睡前' in legacy_note:
                meal = '睡前'
        return meal if meal in VALID_MEALS else '饭后'

    def _norm_cyc_and_days(raw_cyc, raw_days) -> tuple[str, int]:
        cyc = str(raw_cyc or '').strip()[:10]
        d = 0
        if not isinstance(raw_days, bool):
            with contextlib.suppress(TypeError, ValueError):
                d = int(str(raw_days or '0').replace('天', '').strip())
        if cyc == 'every':
            return 'every', max(2, min(90, d or 15))
        if cyc == 'course':
            return 'course', max(2, min(90, d or 3))
        if cyc == 'daily':
            return 'daily', 0
        if d >= 2:
            return 'course', min(90, d)
        return 'daily', 0

    def _pick_course_start_day(cyc: str, today_s: str, now_min: int, times: list[str]) -> str:
        if cyc == 'course' and times and all(_hm_eff_min(hm) < now_min - 20 for hm in times):
            return (dt.date.fromisoformat(today_s) + dt.timedelta(days=1)).isoformat()
        return today_s

    def _next_every_occurrence(start_day: str, days: int, hm: str, now_dt: dt.datetime) -> dt.date:
        eff_today = (now_dt - dt.timedelta(hours=4)).date()
        try:
            anchor = dt.date.fromisoformat(str(start_day or ''))
        except ValueError:
            anchor = eff_today
        step = max(2, min(90, int(days or 15)))
        m = HM_RE.match(str(hm or '08:00').strip())
        h, mi = (int(m.group(1)), int(m.group(2))) if m else (8, 0)
        day_off = dt.timedelta(days=1 if h < 4 else 0)
        cand_day = max(anchor, eff_today)
        rem = (cand_day - anchor).days % step
        if rem != 0:
            cand_day += dt.timedelta(days=(step - rem))
        tz = _local_tz()
        fire_dt = _make_local_dt(cand_day + day_off, h, mi, tz)
        if fire_dt <= now_dt:
            cand_day += dt.timedelta(days=step)
            fire_dt = _make_local_dt(cand_day + day_off, h, mi, tz)
        return fire_dt.date()

    def _item_schedule_state(it: dict, today_s: str, now_dt: dt.datetime) -> tuple[bool, bool, str, str]:
        cyc = it.get('cyc') or 'daily'
        days = int(it.get('days') or 0)
        td = dt.date.fromisoformat(today_s)
        cal_today = now_dt.date()
        try:
            sd = dt.date.fromisoformat(str(it.get('start_day') or today_s))
        except ValueError:
            sd = td
        times = it.get('times') or ['08:00']
        if cyc == 'course' and days >= 2:
            idx = (td - sd).days + 1
            if idx < 1:
                diff_cal = (sd - cal_today).days
                s_tag = '今日开始' if diff_cal <= 0 else ('明日开始' if diff_cal == 1 else f'{sd.isoformat()[5:]}开始')
                r_tag = '今日响铃' if diff_cal <= 0 else ('明日响铃' if diff_cal == 1 else f'{sd.isoformat()[5:]} 响铃')
                return False, False, f'连吃{days}天·{s_tag}', r_tag
            if idx <= days:
                return True, False, f'连吃{days}天·第{idx}/{days}天', ''
            return False, True, f'已满{days}天', ''
        if cyc == 'every' and days >= 2:
            diff = (td - sd).days
            is_today = diff >= 0 and (diff % days == 0)
            nd = min(_next_every_occurrence(sd.isoformat(), days, hm, now_dt) for hm in times)
            d_left = (nd - cal_today).days
            nd_mmdd = nd.isoformat()[5:]
            if is_today:
                return True, False, f'{days}天1次·今日', f'{nd_mmdd} 响铃'
            w_txt = '今天' if d_left <= 0 else ('明天' if d_left == 1 else ('后天' if d_left == 2 else f'下次{nd_mmdd}'))
            return False, False, f'{days}天1次·{w_txt}', f'{nd_mmdd} 响铃'
        return True, False, '每天', ''

    def _med_alarm_texts(it: dict) -> tuple[str, str]:
        who = it.get('who') or '家人'
        title = it.get('title') or '吃药'
        meal = it.get('meal') or ''
        cyc = it.get('cyc') or 'daily'
        days = int(it.get('days') or 0)
        cyc_s = f'{days}天1次' if (cyc == 'every' and days >= 2) else (f'连吃{days}天' if (cyc == 'course' and days >= 2) else '')
        extra = '·'.join(x for x in (meal if meal and meal != '不限' else '', cyc_s) if x)
        label = f"{MED_ALARM_PREFIX}{who} {title}" + (f"（{extra}）" if extra else "")
        verb = '用' if it.get('cat') == 'eye' else '吃'
        say_parts = [f"吃药提醒，该给{who}{verb}{title}啦"]
        if meal and meal != '不限':
            say_parts.append(f"{meal}{'使用' if verb == '用' else '服用'}")
        return label[:60], '，'.join(say_parts)[:180]

    def _default_checkins() -> dict:
        return {
            'version': 4,
            'items': [],
            'logs': {},
        }

    AID_KEY_RE = re.compile(r'^(?:\d{4}-\d{2}-\d{2}\|)?([01]?\d|2[0-3]):([0-5]\d)$')

    def _norm_med_item(it: dict, idx: int) -> dict | None:
        if not isinstance(it, dict):
            return None
        cid = re.sub(r'[^a-zA-Z0-9_-]', '', str(it.get('id') or f'c{idx + 1}'))[:16] or f'c{idx + 1}'
        title = str(it.get('title') or '').strip()[:20]
        if not title:
            return None
        who = str(it.get('who') or '大宝').strip()[:8] or '大宝'
        cat = _infer_med_cat(title, str(it.get('cat') or ''))
        times = _norm_med_times(it.get('times'), it.get('slots'))
        meal = _norm_meal(it.get('meal'), str(it.get('note') or '').strip())
        cyc, days = _norm_cyc_and_days(it.get('cyc'), it.get('days'))
        enabled = bool(it.get('enabled', True))
        course_done = bool(it.get('course_done', False))
        raw_sd = str(it.get('start_day') or it.get('created_day') or '').strip()
        start_day = raw_sd if re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw_sd) else _checkin_day_str()
        raw_aids = it.get('alarm_ids') if isinstance(it.get('alarm_ids'), dict) else {}
        alarm_ids = {}
        for k, v in raw_aids.items():
            if isinstance(k, str) and AID_KEY_RE.match(k) and isinstance(v, int) and not isinstance(v, bool):
                alarm_ids[k] = v
        out = {
            'id': cid, 'title': title, 'who': who, 'cat': cat,
            'meal': meal, 'cyc': cyc, 'days': days, 'start_day': start_day,
            'course_done': course_done,
            'times': times, 'slots': times,
            'enabled': enabled, 'alarm_ids': alarm_ids,
        }
        if isinstance(it.get('alarm_say'), str):
            out['alarm_say'] = it['alarm_say'][:180]
        if isinstance(it.get('created_day'), str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', it['created_day']):
            out['created_day'] = it['created_day']
            with contextlib.suppress(TypeError, ValueError):
                out['created_min'] = int(it.get('created_min') or 0)
        return out

    checkin_ver_box = {'ver': 1}
    checkin_sum_memo = {'key': None, 'val': None}
    checkin_pub_memo = {'key': None, 'etag': None, 'body': None}
    checkin_memo_lock = threading.Lock()

    def _load_checkins() -> dict:
        with checkin_memo_lock:
            if checkin_memo['data'] is not None:
                return checkin_memo['data']
            try:
                raw = json.loads(_read_regular_bytes(checkin_path, 262144, private=True).decode('utf-8'))
                if not isinstance(raw, dict) or not isinstance(raw.get('items'), list):
                    raise ValueError('bad checkins')
                items = []
                for idx, it in enumerate(raw['items'][:16]):
                    ni = _norm_med_item(it, idx)
                    if ni is not None:
                        items.append(ni)
                raw_logs = raw.get('logs') if isinstance(raw.get('logs'), dict) else {}
                logs = {}
                for d_k in sorted(raw_logs.keys())[-14:]:
                    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(d_k)) and isinstance(raw_logs[d_k], dict):
                        logs[str(d_k)] = {
                            str(k)[:28]: str(v)[:8]
                            for k, v in list(raw_logs[d_k].items())[:64]
                            if isinstance(k, str) and isinstance(v, str)
                        }
                data = {'version': 4, 'items': items, 'logs': logs}
            except Exception:
                def_d = _default_checkins()
                data = {'version': 4, 'items': [_norm_med_item(x, i) for i, x in enumerate(def_d['items'])], 'logs': {}}
            checkin_memo['data'] = data
            checkin_ver_box['ver'] += 1
            return data

    def _clone_checkins(src: dict) -> dict:
        return {
            'version': 4,
            'items': [
                {
                    **it,
                    'times': list(it.get('times') or ()),
                    'slots': list(it.get('slots') or ()),
                    'alarm_ids': dict(it.get('alarm_ids') or {}),
                }
                for it in src.get('items', [])
            ],
            'logs': {d: dict(m) for d, m in (src.get('logs') or {}).items()},
        }

    async def _save_checkins(data: dict):
        if isinstance(data.get('logs'), dict) and len(data['logs']) > 14:
            keep = sorted(data['logs'].keys())[-14:]
            data['logs'] = {k: data['logs'][k] for k in keep}
        await asyncio.get_running_loop().run_in_executor(_IO_POOL, _write_private_json, checkin_path, data)
        with checkin_memo_lock:
            checkin_memo['data'] = data
            checkin_ver_box['ver'] += 1

    def _want_live_med_alarms() -> bool:
        return os.environ.get('TOOLBOX_LIVE_ALARMS', '1') == '1'   # 吃药提醒建成客户端的闹钟（测试时关掉）

    def _expire_courses_in_data(data: dict, today_s: str, now_dt: dt.datetime) -> bool:
        changed = False
        for it in data.get('items', []):
            if it.get('enabled', True) and it.get('cyc') == 'course' and int(it.get('days') or 0) >= 2:
                _, expired, _, _ = _item_schedule_state(it, today_s, now_dt)
                if expired:
                    it['enabled'] = False
                    it['course_done'] = True
                    changed = True
        return changed

    async def _sync_med_client_alarms(session, data: dict) -> bool:
        if not _want_live_med_alarms():
            return False
        if session is None or session.closed:
            med_alarm_retry.set()
            return False
        al_raw = await _get_json(session, f'{CLIENT_API}/api/alarms', 2.5)
        if not isinstance(al_raw, dict) or not isinstance(al_raw.get('items'), list):
            med_alarm_retry.set()
            return False
        existing_by_id = {}
        for x in al_raw['items']:
            if isinstance(x, dict) and isinstance(x.get('id'), int):
                existing_by_id[x['id']] = x
        keep_ids = set()
        changed = False
        incomplete = False
        now_dt = dt.datetime.now(_local_tz())
        today_s = _checkin_day_str(now_dt)
        if _expire_courses_in_data(data, today_s, now_dt):
            changed = True
        for it in data.get('items', []):
            old_map = dict(it.get('alarm_ids') or {})
            new_map = {}
            if it.get('enabled', True):
                want_label, want_say = _med_alarm_texts(it)
                same_say = (it.get('alarm_say') or want_say) == want_say
                cyc = it.get('cyc') or 'daily'
                days = int(it.get('days') or 0)
                if cyc == 'every' and days >= 2:
                    sd_s = it.get('start_day') or today_s
                    for hm in it.get('times', []):
                        nd = _next_every_occurrence(sd_s, days, hm, now_dt)
                        mkey = f'{nd.isoformat()}|{hm}'
                        aid = old_map.get(mkey)
                        ex = existing_by_id.get(aid) if aid is not None else None
                        if ex is not None and ex.get('label') == want_label and same_say:
                            new_map[mkey] = aid
                            keep_ids.add(aid)
                        else:
                            st_c, res_c = await _post_json(session, f'{CLIENT_API}/api/alarms/create', {
                                'kind': 'reminder',
                                'date': nd.isoformat(),
                                'time': hm,
                                'label': want_label,
                                'say': want_say,
                            }, 4.0)
                            created_id = (res_c.get('item') or {}).get('id') if (st_c == 200 and isinstance(res_c, dict)) else None
                            if isinstance(created_id, int):
                                new_map[mkey] = created_id
                                keep_ids.add(created_id)
                                changed = True
                            else:
                                incomplete = True
                else:
                    for hm in it.get('times', []):
                        aid = old_map.get(hm)
                        ex = existing_by_id.get(aid) if aid is not None else None
                        if ex is not None and ex.get('label') == want_label and same_say:
                            new_map[hm] = aid
                            keep_ids.add(aid)
                        else:
                            st_c, res_c = await _post_json(session, f'{CLIENT_API}/api/alarms/create', {
                                'kind': 'reminder',
                                'time': hm,
                                'repeat': 'daily',
                                'label': want_label,
                                'say': want_say,
                            }, 4.0)
                            created_id = (res_c.get('item') or {}).get('id') if (st_c == 200 and isinstance(res_c, dict)) else None
                            if isinstance(created_id, int):
                                new_map[hm] = created_id
                                keep_ids.add(created_id)
                                changed = True
                            else:
                                incomplete = True
                if it.get('alarm_say') != want_say:
                    it['alarm_say'] = want_say
                    changed = True
            if new_map != old_map:
                it['alarm_ids'] = new_map
                changed = True
        for eid, ex in existing_by_id.items():
            if str(ex.get('label') or '').startswith(MED_ALARM_PREFIX) and eid not in keep_ids:
                status, reply = await _post_json(session, f'{CLIENT_API}/api/alarms/delete', {'id': eid}, 3.0)
                if status == 200 and isinstance(reply, dict):
                    changed |= reply.get('ok') is True
                else:
                    incomplete = True
        if incomplete:
            med_alarm_retry.set()
        else:
            med_alarm_retry.clear()
        if changed:
            alarms_memo['at'] = -1e9
            alarms_etag_box.update(etag=None, data=None)
            alarms_full_etag_box.update(etag=None, data=None)
        return changed

    def _fmt_med_slot_label(it: dict, hm: str, prefix_date: str = '') -> str:
        who = it.get('who') or ''
        who_p = f'{who} ' if who and who not in ('全家', '孩子') else ''
        meal = it.get('meal') or ''
        meal_s = f'（{meal}）' if meal and meal != '不限' else ''
        dp = f'{prefix_date} ' if prefix_date else ''
        return f"{dp}{hm} {who_p}{it['title']}{meal_s}"

    def _checkins_public(include_recent7: bool = True, now_dt=None) -> dict:
        data = _load_checkins()
        if now_dt is None:
            now_dt = dt.datetime.now(_local_tz())
        today_s = _checkin_day_str(now_dt)
        now_min = _now_eff_min(now_dt)
        today_log = data['logs'].get(today_s) or {}
        total_slots = 0
        done_slots = 0
        due_now = 0
        due_candidates = []
        upcoming_candidates = []
        future_day_candidates = []
        due_slots_map = {}
        pub_items = []
        for it in data['items']:
            en = bool(it.get('enabled', True))
            c_day = it.get('created_day')
            c_min = int(it.get('created_min') or 0)
            times = it.get('times') or ['08:00']
            cyc = it.get('cyc') or 'daily'
            days = int(it.get('days') or 0)
            active_today, expired, day_badge, next_short = _item_schedule_state(it, today_s, now_dt)
            if expired:
                en = False
            pub_items.append({
                'id': it['id'], 'title': it['title'], 'who': it['who'], 'cat': it['cat'],
                'meal': it.get('meal') or '饭后',
                'cyc': cyc, 'days': days, 'start_day': it.get('start_day') or today_s,
                'day_badge': day_badge, 'next_short': next_short,
                'active_today': active_today, 'course_done': bool(it.get('course_done') or expired),
                'times': times, 'slots': times, 'enabled': en,
            })
            if not en:
                continue
            if not active_today:
                for hm in times:
                    k = f"{it['id']}|{hm}"
                    due_slots_map[k] = False
                    if today_log.get(k):
                        total_slots += 1
                        done_slots += 1
                if cyc == 'every' and days >= 2:
                    nd = _next_every_occurrence(it.get('start_day') or today_s, days, times[0], now_dt)
                    future_day_candidates.append((nd.isoformat(), times[0], _fmt_med_slot_label(it, times[0], nd.isoformat()[5:])))
                elif cyc == 'course':
                    sd_s = it.get('start_day') or today_s
                    try:
                        sd_d = dt.date.fromisoformat(sd_s)
                        diff_cal = (sd_d - now_dt.date()).days
                        c_day_lbl = '今日' if diff_cal <= 0 else ('明日' if diff_cal == 1 else sd_s[5:])
                    except ValueError:
                        c_day_lbl = '明日'
                    future_day_candidates.append((sd_s, times[0], _fmt_med_slot_label(it, times[0], c_day_lbl)))
                continue
            for hm in times:
                k = f"{it['id']}|{hm}"
                slot_min = _hm_eff_min(hm)
                if c_day == today_s and slot_min < c_min - 20 and not today_log.get(k):
                    due_slots_map[k] = False
                    if cyc == 'every' and days >= 2:
                        nd = _next_every_occurrence(it.get('start_day') or today_s, days, hm, now_dt)
                        future_day_candidates.append((nd.isoformat(), hm, _fmt_med_slot_label(it, hm, nd.isoformat()[5:])))
                    continue
                total_slots += 1
                is_due = now_min >= slot_min
                due_slots_map[k] = is_due
                if today_log.get(k):
                    done_slots += 1
                else:
                    lbl = _fmt_med_slot_label(it, hm)
                    if is_due:
                        due_now += 1
                        due_candidates.append((slot_min, lbl))
                    else:
                        upcoming_candidates.append((slot_min, lbl))
        due_candidates.sort(key=lambda x: x[0])
        upcoming_candidates.sort(key=lambda x: x[0])
        future_day_candidates.sort(key=lambda x: (x[0], x[1]))
        due_label = due_candidates[0][1] if due_candidates else ''
        next_label = due_label or (upcoming_candidates[0][1] if upcoming_candidates else (future_day_candidates[0][2] if future_day_candidates else ''))
        next_slot_min = upcoming_candidates[0][0] if upcoming_candidates else 9999
        recent7 = []
        if include_recent7:
            base_date = dt.date.fromisoformat(today_s)
            hist_items = [it for it in pub_items if it.get('enabled', True) or it.get('course_done')]
            for delta in range(6, -1, -1):
                ds = (base_date - dt.timedelta(days=delta)).isoformat()
                dlog = data['logs'].get(ds) or {}
                day_tot = 0
                day_cnt = 0
                for it in hist_items:
                    if ds == today_s and not it.get('enabled', True):
                        act_d, exp_d = False, True
                    else:
                        act_d, exp_d, _, _ = _item_schedule_state(it, ds, now_dt)
                    if act_d and not exp_d:
                        day_tot += len(it.get('times') or ())
                    for hm in (it.get('times') or ()):
                        if dlog.get(f"{it['id']}|{hm}"):
                            day_cnt += 1
                recent7.append({'day': ds[5:], 'done': day_cnt, 'total': max(day_tot, day_cnt)})
        return {
            'ok': True,
            'today': today_s,
            'total': total_slots,
            'done': done_slots,
            'pending': max(0, total_slots - done_slots),
            'due_now': due_now,
            'due_label': due_label,
            'next_label': next_label,
            'due_map': due_slots_map,
            'items': pub_items,
            'today_log': today_log,
            'recent7': recent7,
            '_next_slot_min': next_slot_min,
        }

    def _checkins_summary(now_dt=None) -> dict:
        data = _load_checkins()
        if now_dt is None:
            now_dt = dt.datetime.now(_local_tz())
        today_s = _checkin_day_str(now_dt)
        tz_k = _tz_key(now_dt.tzinfo or _local_tz())
        if not _plg_on('checkins'):
            return {'day': today_s, 'total': 0, 'done': 0, 'pending': 0, 'due_now': 0, 'due_label': '', 'next_label': '', 'item_count': 0}
        now_min = _now_eff_min(now_dt)
        prev_k = checkin_sum_memo['key']
        if (
            prev_k is not None
            and checkin_sum_memo['val'] is not None
            and prev_k[0] == checkin_ver_box['ver']
            and prev_k[1] == today_s
            and prev_k[2] <= now_min < prev_k[3]
            and (len(prev_k) <= 4 or prev_k[4] == tz_k)
        ):
            return checkin_sum_memo['val']
        if not data['items']:
            res = {'ver': checkin_ver_box['ver'], 'day': today_s, 'total': 0, 'done': 0, 'pending': 0, 'due_now': 0, 'due_label': '', 'next_label': '', 'item_count': 0}
            checkin_sum_memo['key'] = (checkin_ver_box['ver'], today_s, now_min, 9999, tz_k)
            checkin_sum_memo['val'] = res
            return res
        pub = _checkins_public(include_recent7=False, now_dt=now_dt)
        res = {
            'ver': checkin_ver_box['ver'],
            'day': pub['today'],
            'total': pub['total'],
            'done': pub['done'],
            'pending': pub['pending'],
            'due_now': pub['due_now'],
            'due_label': pub['due_label'],
            'next_label': pub['next_label'],
            'item_count': len(pub['items']),
        }
        checkin_sum_memo['key'] = (checkin_ver_box['ver'], today_s, now_min, pub['_next_slot_min'], tz_k)
        checkin_sum_memo['val'] = res
        return res

    async def checkins_api(request):
        if request.method == 'GET':
            if checkin_memo['data'] is None:
                await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_checkins)
            now_dt = dt.datetime.now(_local_tz())
            today_s = _checkin_day_str(now_dt)
            tz_k = _tz_key(now_dt.tzinfo or _local_tz())
            now_min = _now_eff_min(now_dt)
            prev_pk = checkin_pub_memo['key']
            if not (
                prev_pk is not None
                and checkin_pub_memo['body'] is not None
                and prev_pk[0] == checkin_ver_box['ver']
                and prev_pk[1] == today_s
                and prev_pk[2] <= now_min < prev_pk[3]
                and (len(prev_pk) <= 4 or prev_pk[4] == tz_k)
            ):
                pub = dict(_checkins_public(include_recent7=True, now_dt=now_dt))
                nxt_min = pub.pop('_next_slot_min', 9999)
                raw_b = json.dumps(pub, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                checkin_pub_memo['key'] = (checkin_ver_box['ver'], today_s, now_min, nxt_min, tz_k)
                checkin_pub_memo['body'] = raw_b
                checkin_pub_memo['etag'] = f'"{hashlib.blake2b(raw_b, digest_size=8).hexdigest()}"'
            et = checkin_pub_memo['etag']
            hdrs = {'ETag': et, 'Cache-Control': 'no-store'}
            if etag_matches(request.headers.get('If-None-Match'), et):
                return web.Response(status=304, headers=hdrs)
            return web.Response(body=checkin_pub_memo['body'], content_type='application/json', charset='utf-8', headers=hdrs)
        if not _plg_on('checkins'):
            return _plg_off_resp('吃药打卡提醒插件已关闭')
        body = await body_of(request)
        act = str(body.get('action') or '').strip()
        need_alarm_sync = False
        async with checkin_lock:
            cur = _load_checkins() if checkin_memo['data'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_checkins)
            data = _clone_checkins(cur)
            now_dt = dt.datetime.now(_local_tz())
            today_s = _checkin_day_str(now_dt)
            tlog = data['logs'].setdefault(today_s, {})
            if _expire_courses_in_data(data, today_s, now_dt):
                need_alarm_sync = True
            if act in ('punch', 'unpunch'):
                cid = str(body.get('id') or '').strip()[:16]
                slot = str(body.get('slot') or '').strip()
                if slot in LEGACY_SLOT_TIMES:
                    slot = LEGACY_SLOT_TIMES[slot]
                it = next((x for x in data['items'] if x['id'] == cid), None)
                if not it or slot not in (it.get('times') or ()):
                    raise web.HTTPBadRequest()
                key = f'{cid}|{slot}'
                if act == 'punch':
                    tlog[key] = now_dt.strftime('%H:%M')
                    if it.get('cyc') == 'every' and int(it.get('days') or 0) >= 2:
                        act_td, _, _, _ = _item_schedule_state(it, today_s, now_dt)
                        if not act_td:
                            it['start_day'] = today_s
                            need_alarm_sync = True
                else:
                    tlog.pop(key, None)
            elif act == 'create':
                title = str(body.get('title') or '').strip()[:20]
                if not title:
                    return web.json_response({'ok': False, 'error': '请填写或选择药品名称'}, status=400)
                if len(data['items']) >= 16:
                    return web.json_response({'ok': False, 'error': '吃药提醒最多 16 项'}, status=400)
                who = str(body.get('who') or '大宝').strip()[:8] or '大宝'
                cat = _infer_med_cat(title, str(body.get('cat') or ''))
                times = _norm_med_times(body.get('times'), body.get('slots'))
                meal = _norm_meal(body.get('meal'), str(body.get('note') or '').strip())
                cyc, days = _norm_cyc_and_days(body.get('cyc'), body.get('days'))
                now_m = _now_eff_min(now_dt)
                start_day = _pick_course_start_day(cyc, today_s, now_m, times)
                cid = 'c' + secrets.token_hex(3)
                data['items'].append({
                    'id': cid, 'title': title, 'who': who, 'cat': cat,
                    'meal': meal, 'cyc': cyc, 'days': days,
                    'start_day': start_day, 'course_done': False,
                    'times': times, 'slots': times,
                    'enabled': True, 'alarm_ids': {},
                    'created_day': today_s, 'created_min': now_m,
                })
                need_alarm_sync = True
            elif act == 'update':
                cid = str(body.get('id') or '').strip()[:16]
                it = next((x for x in data['items'] if x['id'] == cid), None)
                if not it:
                    return web.json_response({'ok': False, 'error': '未找到该吃药提醒'}, status=404)
                title = str(body.get('title') or it['title']).strip()[:20]
                if not title:
                    return web.json_response({'ok': False, 'error': '请填写药品名称'}, status=400)
                renamed = title != it['title']
                it['title'] = title
                if 'who' in body:
                    it['who'] = str(body.get('who') or '大宝').strip()[:8] or '大宝'
                # Renames without a category infer it from the new title. A time-only
                # edit must preserve the previously chosen category.
                cat_in = body.get('cat') or ('' if renamed else it.get('cat', ''))
                it['cat'] = _infer_med_cat(title, str(cat_in or ''))
                if 'times' in body or 'slots' in body:
                    new_times = _norm_med_times(body.get('times'), body.get('slots'))
                    it['times'] = new_times
                    it['slots'] = new_times
                    for d_map in data['logs'].values():
                        for k in [k for k in d_map if k.startswith(f'{cid}|') and k.split('|', 1)[1] not in new_times]:
                            d_map.pop(k, None)
                if 'meal' in body or 'note' in body:
                    it['meal'] = _norm_meal(body.get('meal', it.get('meal')), str(body.get('note') or '').strip())
                if 'cyc' in body or 'days' in body:
                    cyc, days = _norm_cyc_and_days(body.get('cyc', it.get('cyc')), body.get('days', it.get('days')))
                    it['cyc'] = cyc
                    it['days'] = days
                    it['start_day'] = _pick_course_start_day(cyc, today_s, _now_eff_min(now_dt), it['times'])
                    it['course_done'] = False
                    if 'enabled' not in body:
                        it['enabled'] = True
                if 'enabled' in body:
                    it['enabled'] = bool(body.get('enabled'))
                need_alarm_sync = True
            elif act == 'toggle':
                cid = str(body.get('id') or '').strip()[:16]
                it = next((x for x in data['items'] if x['id'] == cid), None)
                if not it:
                    raise web.HTTPBadRequest()
                new_en = bool(body['enabled']) if 'enabled' in body else (not bool(it.get('enabled', True)))
                it['enabled'] = new_en
                if new_en:
                    it['course_done'] = False
                    if (it.get('cyc') or 'daily') in ('course', 'every'):
                        it['start_day'] = _pick_course_start_day(it['cyc'], today_s, _now_eff_min(now_dt), it['times'])
                need_alarm_sync = True
            elif act == 'delete':
                cid = str(body.get('id') or '').strip()[:16]
                data['items'] = [x for x in data['items'] if x['id'] != cid]
                for d_map in data['logs'].values():
                    for k in [k for k in d_map if k.startswith(f'{cid}|')]:
                        d_map.pop(k, None)
                need_alarm_sync = True
            elif act == 'reset_today':
                data['logs'][today_s] = {}
            else:
                raise web.HTTPBadRequest()
            if need_alarm_sync:
                with contextlib.suppress(Exception):
                    await _sync_med_client_alarms(request.app[SESSION], data)
            await _save_checkins(data)
            _forget_state()
            return web.json_response(_checkins_public())

    med_reconcile_task = {'t': None}

    async def _boot_med_alarm_reconcile(app_inst):
        if not _want_live_med_alarms():
            return
        async def _loop():
            first = True
            tick = 0
            while True:
                if first:
                    await asyncio.sleep(2.5)
                else:
                    now_local = dt.datetime.now(_local_tz())
                    next_0400 = now_local.replace(hour=4, minute=0, second=0, microsecond=0)
                    if next_0400 <= now_local:
                        next_0400 += dt.timedelta(days=1)
                    wait_s = min(180.0, max(0.5, (next_0400 - now_local).total_seconds()))
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(med_alarm_retry.wait(), timeout=wait_s)
                    if med_alarm_retry.is_set():
                        await asyncio.sleep(15.0)
                if first:
                    _trim_idle_heap()
                tick += 1
                if not checkin_path.is_file():
                    med_alarm_retry.clear()
                    first = False
                    continue
                with contextlib.suppress(Exception):
                    now_dt = dt.datetime.now(_local_tz())
                    today_s = _checkin_day_str(now_dt)
                    cur_mem = _load_checkins() if checkin_memo['data'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_checkins)
                    has_enabled = any(x.get('enabled', True) for x in cur_mem.get('items', []))
                    need_run = first or med_alarm_retry.is_set() or (has_enabled and tick % 20 == 0)
                    if not need_run:
                        for x in cur_mem.get('items', []):
                            if not x.get('enabled', True):
                                continue
                            if x.get('cyc') == 'course' and int(x.get('days') or 0) >= 2:
                                _, exp, _, _ = _item_schedule_state(x, today_s, now_dt)
                                if exp:
                                    need_run = True
                                    break
                            elif x.get('cyc') == 'every' and int(x.get('days') or 0) >= 2:
                                sd_s = x.get('start_day') or today_s
                                amap = x.get('alarm_ids') or {}
                                for hm in x.get('times', []):
                                    nd = _next_every_occurrence(sd_s, int(x['days']), hm, now_dt)
                                    if f'{nd.isoformat()}|{hm}' not in amap:
                                        need_run = True
                                        break
                                if need_run:
                                    break
                    first = False
                    if need_run:
                        async with checkin_lock:
                            # A foreground edit can finish while the reconciler waits for the lock.
                            data = _clone_checkins(await _io(_load_checkins))
                            if await _sync_med_client_alarms(app_inst.get(SESSION), data):
                                await _save_checkins(data)
                                _forget_state()
        med_reconcile_task['t'] = asyncio.create_task(_loop())

    async def _stop_med_alarm_reconcile(_app_inst):
        t = med_reconcile_task.get('t')
        if t is not None:
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t

    async def _trim_home_boot_heap(_app_inst):
        def _trim():
            with contextlib.suppress(Exception):
                import ctypes, gc
                gc.collect()
                ctypes.CDLL('libc.so.6').malloc_trim(0)
        asyncio.get_running_loop().call_later(2.0, _trim)

    app.on_startup.append(_boot_med_alarm_reconcile)
    app.on_startup.append(_trim_home_boot_heap)
    app.on_cleanup.append(_stop_med_alarm_reconcile)

    app.router.add_get('/api/home/dict', get_dict_lookup)
    app.router.add_get('/api/home/dict/tts', get_dict_tts)
    app.router.add_get('/api/home/dict/ipa/{id}', get_dict_ipa)
    app.router.add_get('/api/home/fx', get_fx_rates)
    app.router.add_get('/api/home/vocab', vocab_api)
    app.router.add_post('/api/home/vocab', vocab_api)
    app.router.add_get('/api/home/schedules', schedules_api)
    app.router.add_post('/api/home/schedules', schedules_api)
    app.router.add_get('/api/home/worldclock', worldclock_api)
    app.router.add_post('/api/home/worldclock', worldclock_api)
    app.router.add_get('/api/home/worldclock/weather', worldclock_weather_api)

    # ---------- 学习工具箱：潮汐预报（和风海洋潮汐 + 日月天象 + 实时气象 + 离线天文兜底） ----------
    tide_path = eff_state / 'tide.json'
    tide_lock = asyncio.Lock()
    tide_memo = {'data': None, 'etag': None, 'body': None}
    tide_memo_lock = threading.Lock()
    # (sid, date_iso, has_qw) -> (cached_mono, ttl_sec, payload_dict)
    tide_data_cache: dict[tuple[str, str, bool], tuple[float, float, dict]] = {}
    tide_wx_cache: dict[str, tuple[float, dict]] = {}
    tide_wx_fail: dict[str, float] = {}
    tide_station_cache: dict[tuple[str, bool], tuple[float, list[dict]]] = {}
    tide_inflight: dict[tuple[str, str, bool], asyncio.Task] = {}
    _RE_TIDE_SID = re.compile(r'^[A-Za-z0-9_-]{2,32}$')
    _RE_TIDE_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
    _TIDE_LIVE_TTL = 21600.0        # 6 hours: daily tide tables rarely change, saves QWeather quota
    _TIDE_OFFLINE_ERR_TTL = 60.0    # 60s when QWeather is configured but transiently failed
    _TIDE_OFFLINE_NOCRED_TTL = 600.0
    _TIDE_WX_TTL = 900.0            # 15 min coastal weather cache
    _TIDE_STATION_TTL = 600.0       # 10 min station search cache
    # 18 live-verified official QWeather TSTA station IDs (verified against /geo/v2/poi/lookup & /v7/ocean/tide)
    _BUILTIN_TIDE_STATIONS = [
        {'id': 'P2951', 'name': '大连', 'adm': '辽宁 · 大连', 'lat': '38.87167', 'lon': '121.67833'},
        {'id': 'P2717', 'name': '青岛', 'adm': '山东 · 青岛', 'lat': '36.08333', 'lon': '120.3'},
        {'id': 'P2929', 'name': '厦门', 'adm': '福建 · 厦门', 'lat': '24.44833', 'lon': '118.07'},
        {'id': 'P2429', 'name': '三亚', 'adm': '海南 · 三亚', 'lat': '18.24517', 'lon': '109.4975'},
        {'id': 'P2236', 'name': '深圳蛇口', 'adm': '广东 · 深圳', 'lat': '22.45', 'lon': '113.88333'},
        {'id': 'P2411', 'name': '舟山定海', 'adm': '浙江 · 舟山', 'lat': '29.99333', 'lon': '122.03333'},
        {'id': 'P2743', 'name': '烟台', 'adm': '山东 · 烟台', 'lat': '37.555', 'lon': '121.39167'},
        {'id': 'P2205', 'name': '威海', 'adm': '山东 · 威海', 'lat': '37.51333', 'lon': '122.13333'},
        {'id': 'P2454', 'name': '秦皇岛', 'adm': '河北 · 秦皇岛', 'lat': '39.90667', 'lon': '119.60333'},
        {'id': 'P2862', 'name': '连云港', 'adm': '江苏 · 连云港', 'lat': '34.78333', 'lon': '119.43333'},
        {'id': 'P2462', 'name': '北海', 'adm': '广西 · 北海', 'lat': '21.46667', 'lon': '109.05'},
        {'id': 'P2944', 'name': '海口', 'adm': '海南 · 海口', 'lat': '20.025', 'lon': '110.27667'},
        {'id': 'P2244', 'name': '宁波北仑', 'adm': '浙江 · 宁波', 'lat': '29.93442', 'lon': '121.84833'},
        {'id': 'P2288', 'name': '日照港', 'adm': '山东 · 日照', 'lat': '35.36667', 'lon': '119.56667'},
        {'id': 'P2304', 'name': '珠海香洲', 'adm': '广东 · 珠海', 'lat': '22.28333', 'lon': '113.58333'},
        {'id': 'P2289', 'name': '福州马尾', 'adm': '福建 · 福州', 'lat': '25.96283', 'lon': '119.46638'},
        {'id': 'P2761', 'name': '上海吴淞', 'adm': '上海 · 上海', 'lat': '31.38333', 'lon': '121.5'},
        {'id': 'P2643', 'name': '天津塘沽', 'adm': '天津 · 天津', 'lat': '38.98333', 'lon': '117.78333'},
    ]
    _BUILTIN_TIDE_BY_ID = {s['id']: s for s in _BUILTIN_TIDE_STATIONS}
    # Auto-migrate broken/mismatched builtin station IDs from earlier tide.json files
    _LEGACY_TIDE_ID_MAP = {
        ('P2525', '青岛'): 'P2717',
        ('P2313', '厦门'): 'P2929',
        ('P2356', '三亚'): 'P2429',
        ('P2381', '深圳赤湾'): 'P2236',
        ('P2451', '舟山定海'): 'P2411',
        ('P2532', '烟台'): 'P2743',
        ('P2530', '威海'): 'P2205',
        ('P2558', '秦皇岛'): 'P2454',
        ('P2514', '连云港'): 'P2862',
        ('P2347', '北海'): 'P2462',
        ('P2351', '海口'): 'P2944',
        ('P2450', '宁波北仑'): 'P2244',
        ('P2517', '日照'): 'P2288',
        ('P2374', '珠海'): 'P2304',
        ('P2322', '福州'): 'P2289',
    }
    _DEFAULT_TIDE_CFG = {
        'version': 1,
        'active': 'P2951',
        'stations': [dict(_BUILTIN_TIDE_STATIONS[0]), dict(_BUILTIN_TIDE_STATIONS[1]), dict(_BUILTIN_TIDE_STATIONS[2])],
    }

    def _norm_tide_coord(raw, lo: float, hi: float) -> str:
        s = str(raw or '').strip()[:16]
        if not s:
            return ''
        try:
            v = float(s)
        except (TypeError, ValueError):
            return ''
        if not math.isfinite(v) or v < lo or v > hi:
            return ''
        return f'{v:.5f}'.rstrip('0').rstrip('.') if '.' in f'{v:.5f}' else f'{v:.5f}'

    def _norm_tide_station(raw) -> dict | None:
        if not isinstance(raw, dict):
            return None
        sid = str(raw.get('id') or '').strip()
        if not sid or not _RE_TIDE_SID.match(sid):
            return None
        raw_name = str(raw.get('name') or '').strip()[:24]
        migrated_id = _LEGACY_TIDE_ID_MAP.get((sid, raw_name))
        if migrated_id and migrated_id in _BUILTIN_TIDE_BY_ID:
            return dict(_BUILTIN_TIDE_BY_ID[migrated_id])
        fb = _BUILTIN_TIDE_BY_ID.get(sid) or {}
        name = raw_name or str(fb.get('name') or sid).strip()[:24]
        adm = str(raw.get('adm') or fb.get('adm') or '').strip()[:36]
        lat = _norm_tide_coord(raw.get('lat'), -90.0, 90.0) or _norm_tide_coord(fb.get('lat'), -90.0, 90.0)
        lon = _norm_tide_coord(raw.get('lon'), -180.0, 180.0) or _norm_tide_coord(fb.get('lon'), -180.0, 180.0)
        return {'id': sid, 'name': name, 'adm': adm, 'lat': lat, 'lon': lon}

    def _norm_tide_cfg(raw) -> dict:
        if not isinstance(raw, dict):
            return {'version': 1, 'active': _DEFAULT_TIDE_CFG['active'], 'stations': [dict(s) for s in _DEFAULT_TIDE_CFG['stations']]}
        stations = []
        seen = set()
        remapped_active: dict[str, str] = {}
        for item in (raw.get('stations') if isinstance(raw.get('stations'), list) else []):
            old_sid = str(item.get('id') or '').strip() if isinstance(item, dict) else ''
            st = _norm_tide_station(item)
            if st:
                if old_sid and old_sid != st['id']:
                    remapped_active[old_sid] = st['id']
                if st['id'] not in seen:
                    seen.add(st['id'])
                    stations.append(st)
                    if len(stations) >= 12:
                        break
        if not stations:
            stations = [dict(s) for s in _DEFAULT_TIDE_CFG['stations']]
        act = str(raw.get('active') or '').strip()
        act = remapped_active.get(act, act)
        if act not in {s['id'] for s in stations}:
            act = stations[0]['id']
        return {'version': 1, 'active': act, 'stations': stations}

    def _load_tide_cfg() -> dict:
        with tide_memo_lock:
            if tide_memo['data'] is not None:
                return tide_memo['data']
            try:
                raw = json.loads(_read_regular_bytes(tide_path, 32768, private=True).decode('utf-8'))
                data = _norm_tide_cfg(raw)
            except Exception:
                data = _norm_tide_cfg(None)
            tide_memo['data'] = data
            tide_memo['etag'] = None
            tide_memo['body'] = None
            return data

    async def _save_tide_cfg(data: dict):
        norm = _norm_tide_cfg(data)
        await asyncio.get_running_loop().run_in_executor(_IO_POOL, _write_private_json, tide_path, norm)
        with tide_memo_lock:
            tide_memo['data'] = norm
            tide_memo['etag'] = None
            tide_memo['body'] = None

    async def _tide_qw_creds() -> tuple[str | None, str | None]:
        """Return (host, key) when QWeather is usable via EITHER Ed25519 JWT or API Key."""
        host, key = weather_credentials()
        if not host:
            return None, None
        await qweather_jwt_fast()
        hdrs, _ = qweather_headers(key)
        if not hdrs:
            return None, None
        return host, key

    def _tide_lunar_info(day_obj: dt.date) -> dict:
        lunar_day = 1
        lunar_str = ''
        if Solar is not None and hasattr(Solar, 'fromYmd'):
            with contextlib.suppress(Exception):
                lu = Solar.fromYmd(day_obj.year, day_obj.month, day_obj.day).getLunar()
                lunar_day = int(lu.getDay() or 1)
                lunar_str = f'{lu.getMonthInChinese()}月{lu.getDayInChinese()}'
        if lunar_day in (1, 2, 3, 4, 15, 16, 17, 18):
            tide_kind = '大潮 (活汛)'
        elif lunar_day in (7, 8, 9, 10, 11, 22, 23, 24, 25, 26):
            tide_kind = '小潮 (死汛)'
        else:
            tide_kind = '中潮'
        return {'lunar_day': lunar_day, 'lunar_str': lunar_str, 'tide_kind': tide_kind}

    def _tide_astro_moon_fallback(ld: int) -> tuple[str, int, float]:
        phase_val = round(((ld - 1) % 29.53) / 29.53, 2)
        illum = int(round((1.0 - math.cos(2.0 * math.pi * phase_val)) * 50.0))
        phase_names = [(0.03, '新月'), (0.22, '蛾眉月'), (0.28, '上弦月'), (0.47, '盈凸月'), (0.53, '满月'), (0.72, '亏凸月'), (0.78, '下弦月'), (0.97, '残月'), (1.01, '新月')]
        pname = next((n for thr, n in phase_names if phase_val <= thr), '蛾眉月')
        return pname, illum, phase_val

    def _offline_tide_payload(st: dict, day_obj: dt.date, lu_info: dict) -> dict:
        ld = lu_info['lunar_day']
        phase_shift = ((ld - 1) * 0.805) % 12.42
        spring_factor = 0.72 + 0.28 * math.cos(2.0 * math.pi * (ld - 2) / 14.765)
        amp = round(1.35 * spring_factor, 2)
        base = 1.95
        hourly = []
        for hr in range(24):
            val = base + amp * math.cos(2.0 * math.pi * (hr - phase_shift) / 12.42)
            hourly.append({'time': f'{hr:02d}:00', 'hour': hr, 'height': round(max(0.1, val), 2)})
        table = []
        for k in range(-1, 4):
            h_hi = phase_shift + k * 12.42
            if 0.0 <= h_hi < 24.0:
                hh = int(h_hi)
                mm = int(round((h_hi - hh) * 60))
                if mm == 60:
                    hh, mm = min(23, hh + 1), 0
                table.append({'time': f'{hh:02d}:{mm:02d}', 'height': round(base + amp, 2), 'type': 'H'})
            h_lo = phase_shift + (k + 0.5) * 12.42
            if 0.0 <= h_lo < 24.0:
                hh = int(h_lo)
                mm = int(round((h_lo - hh) * 60))
                if mm == 60:
                    hh, mm = min(23, hh + 1), 0
                table.append({'time': f'{hh:02d}:{mm:02d}', 'height': round(max(0.1, base - amp), 2), 'type': 'L'})
        table.sort(key=lambda x: x['time'])
        pname, illum, phase_val = _tide_astro_moon_fallback(ld)
        return {
            'hourly': hourly,
            'table': table,
            'sunrise': '06:30',
            'sunset': '17:30',
            'moonrise': '',
            'moonset': '',
            'moon_phase': pname,
            'moon_illum': illum,
            'moon_value': phase_val,
            'weather': None,
            'offline': True,
            'source': '离线天文估算',
        }

    def _synth_hourly_from_table(table: list[dict]) -> list[dict]:
        """Fallback cosine interpolation when QWeather returns tideTable without tideHourly."""
        pts = []
        for x in table:
            t_s = str(x.get('time') or '')
            if ':' not in t_s:
                continue
            with contextlib.suppress(Exception):
                hh, mm = map(int, t_s.split(':')[:2])
                pts.append((hh * 60 + mm, float(x['height'])))
        if len(pts) < 2:
            return []
        pts.sort(key=lambda p: p[0])
        out = []
        for hr in range(24):
            m = hr * 60
            if m <= pts[0][0]:
                h = pts[0][1]
            elif m >= pts[-1][0]:
                h = pts[-1][1]
            else:
                h = pts[0][1]
                for idx in range(len(pts) - 1):
                    m1, h1 = pts[idx]
                    m2, h2 = pts[idx + 1]
                    if m1 <= m <= m2:
                        u = (m - m1) / max(1, m2 - m1)
                        h = h1 + (h2 - h1) * 0.5 * (1.0 - math.cos(math.pi * u))
                        break
            out.append({'time': f'{hr:02d}:00', 'hour': hr, 'height': round(h, 2)})
        return out

    def _hhmm_from_iso(s) -> str:
        raw = str(s or '').strip()
        m = re.search(r'T(\d{2}:\d{2})', raw)
        return m.group(1) if m else (raw[:5] if re.match(r'^\d{2}:\d{2}', raw) else '')

    def _enrich_tide_metrics(payload: dict, lunar_day: int = 1) -> dict:
        hourly = payload.get('hourly') or []
        table = payload.get('table') or []
        heights = [float(x['height']) for x in hourly] + [float(x['height']) for x in table]
        h_max = max(heights) if heights else 3.0
        h_min = min(heights) if heights else 0.0
        rng = max(0.0, h_max - h_min)
        # Blend lunar spring/neap cycle (lag ~2.5d after syzygy) with actual range so score matches 大潮/中潮/小潮 across all China seas
        spring_phase = 0.5 * (1.0 + math.cos(2.0 * math.pi * (lunar_day - 2.5) / 14.765))
        base_score = 2.0 + 7.5 * spring_phase
        rng_adj = -1.0 if rng < 0.6 else (0.5 if rng >= 2.5 else 0.0)
        score = max(1, min(10, int(round(base_score + rng_adj))))
        fish_stars = 3 if score >= 7 else (2 if score >= 4 else 1)
        hi_mins, lo_mins = [], []
        for x in table:
            if ':' in str(x.get('time')):
                with contextlib.suppress(Exception):
                    p = str(x['time']).split(':')
                    mins = int(p[0]) * 60 + int(p[1])
                    if x.get('type') == 'H':
                        hi_mins.append(mins)
                    else:
                        lo_mins.append(mins)
        hi_mins.sort()
        lo_mins.sort()
        interval = ''
        if len(hi_mins) >= 2 and hi_mins[1] > hi_mins[0]:
            diff = hi_mins[1] - hi_mins[0]
            interval = f'{diff // 60:02d}:{diff % 60:02d}'
        elif len(lo_mins) >= 2 and lo_mins[1] > lo_mins[0]:
            diff = lo_mins[1] - lo_mins[0]
            interval = f'{diff // 60:02d}:{diff % 60:02d}'
        elif table and len(table) <= 2:
            interval = '24:50'  # Diurnal tide port (e.g. 北海/海口/三亚/秦皇岛)
        payload['range_m'] = round(rng, 2)
        payload['tide_score'] = score
        payload['fish_stars'] = fish_stars
        payload['interval'] = interval or '12:25'
        return payload

    async def tide_config_api(request):
        if request.method == 'GET':
            d = _load_tide_cfg() if tide_memo['data'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_tide_cfg)
            with tide_memo_lock:
                if tide_memo['body'] is None:
                    raw_b = json.dumps({'ok': True, **d}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                    tide_memo['body'] = raw_b
                    tide_memo['etag'] = f'"{hashlib.blake2b(raw_b, digest_size=8).hexdigest()}"'
                et, body_b = tide_memo['etag'], tide_memo['body']
            hdrs = {'ETag': et, 'Cache-Control': 'no-store'}
            if etag_matches(request.headers.get('If-None-Match'), et):
                return web.Response(status=304, headers=hdrs)
            return web.Response(body=body_b, content_type='application/json', charset='utf-8', headers=hdrs)
        if not _plg_on('tide'):
            return _plg_off_resp('潮汐预报插件已关闭')
        body = await body_of(request)
        act = str(body.get('action') or '').strip()
        async with tide_lock:
            cur = _load_tide_cfg() if tide_memo['data'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_tide_cfg)
            data = {'version': 1, 'active': cur['active'], 'stations': [dict(s) for s in cur['stations']]}
            if act == 'select':
                sid = str(body.get('id') or '').strip()
                if sid not in {s['id'] for s in data['stations']}:
                    raise web.HTTPBadRequest()
                data['active'] = sid
            elif act == 'add':
                st = _norm_tide_station(body.get('station') or body)
                if not st:
                    raise web.HTTPBadRequest()
                if st['id'] not in {s['id'] for s in data['stations']}:
                    if len(data['stations']) >= 12:
                        return web.json_response({'ok': False, 'error': '最多收藏 12 个潮汐站点'}, status=400)
                    data['stations'].append(st)
                data['active'] = st['id']
            elif act == 'remove':
                sid = str(body.get('id') or '').strip()
                if not sid:
                    raise web.HTTPBadRequest()
                data['stations'] = [s for s in data['stations'] if s['id'] != sid]
                if not data['stations']:
                    data['stations'] = [dict(_DEFAULT_TIDE_CFG['stations'][0])]
                if data['active'] == sid:
                    data['active'] = data['stations'][0]['id']
            elif act == 'reset':
                data = _norm_tide_cfg(None)
            else:
                raise web.HTTPBadRequest()
            await _save_tide_cfg(data)
            return web.json_response({'ok': True, **data})

    async def tide_stations_api(request):
        if not _plg_on('tide'):
            return _plg_off_resp('潮汐预报插件已关闭')
        q = str(request.query.get('q') or '').strip()[:32]
        ql = q.lower()
        host, key = await _tide_qw_creds()
        now_m = time.monotonic()
        sc_key = (ql, bool(host))
        sc_hit = tide_station_cache.get(sc_key)
        if sc_hit and (now_m - sc_hit[0]) < _TIDE_STATION_TTL:
            return web.json_response({'ok': True, 'stations': sc_hit[1]}, headers={'Cache-Control': 'no-store'})
        out: list[dict] = []
        seen: set[str] = set()
        qw_ok = not (q and host)
        if q and host:
            try:
                sess = request.app.get(SESSION)
                if sess is not None:
                    j = await weather._get(sess, host, key, '/geo/v2/poi/lookup', {'location': q, 'type': 'TSTA', 'lang': 'zh'})
                else:
                    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=_get_ssl_ctx())) as tmp_sess:
                        j = await weather._get(tmp_sess, host, key, '/geo/v2/poi/lookup', {'location': q, 'type': 'TSTA', 'lang': 'zh'})
                qw_ok = True
                for p in (j.get('poi') if isinstance(j, dict) else []) or []:
                    if not isinstance(p, dict):
                        continue
                    sid = str(p.get('id') or '').strip()
                    if not sid or sid in seen or not _RE_TIDE_SID.match(sid):
                        continue
                    seen.add(sid)
                    adm = ' · '.join(x for x in (str(p.get('adm1') or '').strip(), str(p.get('adm2') or '').strip()) if x)
                    out.append({
                        'id': sid,
                        'name': str(p.get('name') or sid).strip()[:24],
                        'adm': adm[:36],
                        'lat': _norm_tide_coord(p.get('lat'), -90.0, 90.0),
                        'lon': _norm_tide_coord(p.get('lon'), -180.0, 180.0),
                    })
            except Exception:
                qw_ok = False
        for s in _BUILTIN_TIDE_STATIONS:
            if s['id'] in seen:
                continue
            if not ql or ql in s['name'].lower() or ql in s['adm'].lower() or ql in s['id'].lower():
                seen.add(s['id'])
                out.append(dict(s))
        res_list = out[:24]
        if qw_ok:
            if len(tide_station_cache) >= 48:
                tide_station_cache.clear()
            tide_station_cache[sc_key] = (now_m, res_list)
        return web.json_response({'ok': True, 'stations': res_list}, headers={'Cache-Control': 'no-store'})

    async def _tide_fetch_wx_now(app_sess, host: str, key: str | None, sid: str, loc_ll: str, now_m: float, force: bool = False) -> dict | None:
        wx_hit = None if force else tide_wx_cache.get(sid)
        if wx_hit and (now_m - wx_hit[0]) < _TIDE_WX_TTL:
            return wx_hit[1]
        if not force and (now_m - tide_wx_fail.get(sid, -1e9)) < 60.0:
            return tide_wx_cache[sid][1] if sid in tide_wx_cache else None
        wx_now = None
        if host:
            with contextlib.suppress(Exception):
                if app_sess is not None:
                    res = await weather._get(app_sess, host, key, '/v7/weather/now', {'location': loc_ll, 'lang': 'zh'})
                else:
                    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=_get_ssl_ctx())) as tmp_sess:
                        res = await weather._get(tmp_sess, host, key, '/v7/weather/now', {'location': loc_ll, 'lang': 'zh'})
                if isinstance(res, dict) and isinstance(res.get('now'), dict):
                    n = res['now']
                    wx_now = {
                        'temp': str(n.get('temp') or ''),
                        'text': str(n.get('text') or ''),
                        'wind_dir': str(n.get('windDir') or ''),
                        'wind_scale': str(n.get('windScale') or ''),
                        'wind_speed': str(n.get('windSpeed') or ''),
                        'pressure': str(n.get('pressure') or ''),
                        'humidity': str(n.get('humidity') or ''),
                    }
        if wx_now is None and app_sess is not None and ',' in loc_ll:
            with contextlib.suppress(Exception):
                lon_s, lat_s = loc_ll.split(',', 1)
                lat_f, lon_f = _finite_float(lat_s), _finite_float(lon_s)
                if lat_f is not None and lon_f is not None:
                    om_r = await weather._om_get_json(app_sess, OM_FORECAST_URL, {
                        'latitude': f'{lat_f:.4f}', 'longitude': f'{lon_f:.4f}', 'timezone': 'auto',
                        'current': 'temperature_2m,relative_humidity_2m,is_day,weather_code,surface_pressure,wind_speed_10m,wind_direction_10m',
                    }, timeout_s=6)
                    oc = om_r.get('current') or {}
                    if isinstance(oc, dict) and _finite_float(oc.get('temperature_2m')) is not None:
                        is_d = True if oc.get('is_day') is None else bool(oc.get('is_day'))
                        otxt, _oic = _om_wmo_info(oc.get('weather_code'), is_day=is_d)
                        owd, ows = _om_wind_pair(oc.get('wind_direction_10m'), oc.get('wind_speed_10m'))
                        wx_now = {
                            'temp': _om_num_str(oc.get('temperature_2m'), 0, 5),
                            'text': otxt,
                            'wind_dir': owd,
                            'wind_scale': ows,
                            'wind_speed': _om_num_str(oc.get('wind_speed_10m'), 0, 6),
                            'pressure': _om_num_str(oc.get('surface_pressure'), 0, 6),
                            'humidity': _om_num_str(oc.get('relative_humidity_2m'), 0, 4),
                        }
        if wx_now is not None:
            if len(tide_wx_cache) >= 32:
                tide_wx_cache.pop(next(iter(tide_wx_cache)), None)
            tide_wx_cache[sid] = (now_m, wx_now)
            tide_wx_fail.pop(sid, None)
            return wx_now
        if len(tide_wx_fail) >= 32:
            tide_wx_fail.pop(next(iter(tide_wx_fail)), None)
        tide_wx_fail[sid] = now_m
        return tide_wx_cache[sid][1] if sid in tide_wx_cache else None

    async def tide_data_api(request):
        if not _plg_on('tide'):
            return _plg_off_resp('潮汐预报插件已关闭')
        cfg = _load_tide_cfg() if tide_memo['data'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_tide_cfg)
        sid = str(request.query.get('station') or cfg['active']).strip()
        if not _RE_TIDE_SID.match(sid):
            raise web.HTTPBadRequest()
        st = next((s for s in cfg['stations'] if s['id'] == sid), None) or _BUILTIN_TIDE_BY_ID.get(sid) or {'id': sid, 'name': sid, 'adm': '', 'lat': '', 'lon': ''}
        date_s = str(request.query.get('date') or '').strip()
        now_dt = dt.datetime.now(_local_tz())
        today = now_dt.date()
        if date_s and _RE_TIDE_DATE.match(date_s):
            try:
                day_obj = dt.date.fromisoformat(date_s)
            except ValueError:
                day_obj = today
        else:
            day_obj = today
        date_iso = day_obj.isoformat()
        date_ymd = day_obj.strftime('%Y%m%d')
        lu_info = _tide_lunar_info(day_obj)

        host, key = await _tide_qw_creds()
        has_qw = bool(host)
        ckey = (sid, date_iso, has_qw)
        now_m = time.monotonic()
        force = request.query.get('refresh') == '1'
        cached = None if force else tide_data_cache.get(ckey)
        loc_ll = f"{st['lon']},{st['lat']}" if (st.get('lon') and st.get('lat')) else ''
        if cached and (now_m - cached[0]) < cached[1]:
            res_body = dict(cached[2])
            if day_obj == today and loc_ll:
                # Refresh coastal live weather independently every 15 min (QWeather or Open-Meteo fallback)
                res_body['weather'] = await _tide_fetch_wx_now(request.app.get(SESSION), host if has_qw else '', key if has_qw else None, sid, loc_ll, now_m, force=False)
            elif day_obj != today:
                res_body['weather'] = None
            return web.json_response({'ok': True, **res_body}, headers={'Cache-Control': 'no-store'})

        async def _compute_tide() -> dict:
            payload = None
            delta_days = (day_obj - today).days
            # QWeather /v7/ocean/tide serves today through +9 days (past dates always error)
            if has_qw and 0 <= delta_days <= 9:
                try:
                    async def _pull_qw(sess):
                        tasks = [weather._get(sess, host, key, '/v7/ocean/tide', {'location': sid, 'date': date_ymd})]
                        if loc_ll:
                            tasks.append(weather._get(sess, host, key, '/v7/astronomy/sun', {'location': loc_ll, 'date': date_ymd}))
                            tasks.append(weather._get(sess, host, key, '/v7/astronomy/moon', {'location': loc_ll, 'date': date_ymd}))
                            if day_obj == today:
                                wx_hit = None if force else tide_wx_cache.get(sid)
                                if not wx_hit or (now_m - wx_hit[0]) >= _TIDE_WX_TTL:
                                    tasks.append(weather._get(sess, host, key, '/v7/weather/now', {'location': loc_ll, 'lang': 'zh'}))
                        return await asyncio.gather(*tasks, return_exceptions=True)

                    app_sess = request.app.get(SESSION)
                    if app_sess is not None:
                        results = await _pull_qw(app_sess)
                    else:
                        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=_get_ssl_ctx())) as tmp_sess:
                            results = await _pull_qw(tmp_sess)
                    jt = results[0] if isinstance(results[0], dict) else {}
                    raw_h = jt.get('tideHourly') if isinstance(jt.get('tideHourly'), list) else []
                    raw_t = jt.get('tideTable') if isinstance(jt.get('tideTable'), list) else []
                    if raw_h or raw_t:
                        hourly = []
                        seen_hrs = set()
                        for i, h_it in enumerate(raw_h[:24]):
                            with contextlib.suppress(Exception):
                                hhmm = _hhmm_from_iso(h_it.get('fxTime')) or f'{i:02d}:00'
                                hr = int(hhmm.split(':')[0])
                                hv = float(h_it.get('height'))
                                if 0 <= hr <= 23 and hr not in seen_hrs and math.isfinite(hv):
                                    seen_hrs.add(hr)
                                    hourly.append({'time': hhmm, 'hour': hr, 'height': round(hv, 2)})
                        hourly.sort(key=lambda x: x['hour'])
                        table = []
                        for t_it in raw_t[:6]:
                            with contextlib.suppress(Exception):
                                ttype = 'H' if str(t_it.get('type') or '').upper() == 'H' else 'L'
                                tm = _hhmm_from_iso(t_it.get('fxTime'))
                                tv = float(t_it.get('height'))
                                if tm and math.isfinite(tv):
                                    table.append({'time': tm, 'height': round(tv, 2), 'type': ttype})
                        table.sort(key=lambda x: x['time'])
                        if not hourly and table:
                            hourly = _synth_hourly_from_table(table)
                        jsun = results[1] if len(results) > 1 and isinstance(results[1], dict) else {}
                        jmoon = results[2] if len(results) > 2 and isinstance(results[2], dict) else {}
                        mp_list = jmoon.get('moonPhase') if isinstance(jmoon.get('moonPhase'), list) else []
                        mp_idx = min(now_dt.hour if day_obj == today else 12, len(mp_list) - 1) if mp_list else 0
                        mp0 = mp_list[mp_idx] if mp_list and isinstance(mp_list[mp_idx], dict) else {}
                        fb_pname, fb_illum, fb_pval = _tide_astro_moon_fallback(lu_info['lunar_day'])
                        wx_now = None
                        if day_obj == today:
                            if len(results) > 3 and isinstance(results[3], dict) and isinstance(results[3].get('now'), dict):
                                n = results[3]['now']
                                wx_now = {
                                    'temp': str(n.get('temp') or ''),
                                    'text': str(n.get('text') or ''),
                                    'wind_dir': str(n.get('windDir') or ''),
                                    'wind_scale': str(n.get('windScale') or ''),
                                    'wind_speed': str(n.get('windSpeed') or ''),
                                    'pressure': str(n.get('pressure') or ''),
                                    'humidity': str(n.get('humidity') or ''),
                                }
                                if len(tide_wx_cache) >= 32:
                                    tide_wx_cache.clear()
                                tide_wx_cache[sid] = (now_m, wx_now)
                                tide_wx_fail.pop(sid, None)
                            elif sid in tide_wx_cache:
                                wx_now = tide_wx_cache[sid][1]
                        payload = {
                            'hourly': hourly,
                            'table': table,
                            'sunrise': _hhmm_from_iso(jsun.get('sunrise')),
                            'sunset': _hhmm_from_iso(jsun.get('sunset')),
                            'moonrise': _hhmm_from_iso(jmoon.get('moonrise')),
                            'moonset': _hhmm_from_iso(jmoon.get('moonset')),
                            'moon_phase': str(mp0.get('name') or '') or fb_pname,
                            'moon_illum': int(float(mp0.get('illumination') or 0)) if str(mp0.get('illumination') or '').replace('.', '', 1).isdigit() else fb_illum,
                            'moon_value': round(float(mp0.get('value') or 0.0), 3) if str(mp0.get('value') or '').replace('.', '', 1).isdigit() else fb_pval,
                            'weather': wx_now,
                            'offline': False,
                            'source': '和风海洋潮汐',
                        }
                except Exception:
                    payload = None

            if payload is None:
                payload = _offline_tide_payload(st, day_obj, lu_info)
                if day_obj == today and loc_ll:
                    payload['weather'] = await _tide_fetch_wx_now(request.app.get(SESSION), '', None, sid, loc_ll, now_m, force=force)
            _enrich_tide_metrics(payload, lu_info['lunar_day'])
            body_out = {
                'station': st,
                'date': date_iso,
                'weekday': ['周一', '周二', '周三', '周四', '周五', '周六', '周日'][day_obj.weekday()],
                'lunar': lu_info['lunar_str'],
                'lunar_day': lu_info['lunar_day'],
                'tide_kind': lu_info['tide_kind'],
                **payload,
            }
            ttl = _TIDE_LIVE_TTL if not payload.get('offline') else (_TIDE_OFFLINE_ERR_TTL if has_qw else _TIDE_OFFLINE_NOCRED_TTL)
            if len(tide_data_cache) >= 48:
                tide_data_cache.clear()
            tide_data_cache[ckey] = (time.monotonic(), ttl, body_out)
            return body_out

        # Coalesce concurrent requests for the same (station, date) to avoid duplicate QWeather bursts
        inflight = None if force else tide_inflight.get(ckey)
        if inflight is None or inflight.done():
            inflight = asyncio.create_task(_compute_tide())
            tide_inflight[ckey] = inflight
            inflight.add_done_callback(lambda _t, k=ckey, task=inflight: tide_inflight.pop(k, None) if tide_inflight.get(k) is task else None)
        res_body = await asyncio.shield(inflight)
        return web.json_response({'ok': True, **res_body}, headers={'Cache-Control': 'no-store'})

    app.router.add_get('/api/home/tide/config', tide_config_api)
    app.router.add_post('/api/home/tide/config', tide_config_api)
    app.router.add_get('/api/home/tide/stations', tide_stations_api)
    app.router.add_get('/api/home/tide/data', tide_data_api)
    app.router.add_get('/api/home/checkins', checkins_api)
    app.router.add_post('/api/home/checkins', checkins_api)
    app.router.add_post('/api/home/countdowns/tool', post_countdown_tool)
    app.router.add_get('/api/home/countdowns', get_countdowns)
    app.router.add_post('/api/home/countdowns', post_countdown)
    app.router.add_get('/api/home/countdowns/convert', get_countdown_convert)
    app.router.add_post('/api/home/countdowns/pin', post_countdown_pin)
    app.router.add_post('/api/home/countdowns/delete', post_countdown_delete)


    async def preflight(_request):
        return web.Response(status=204)

    return app
