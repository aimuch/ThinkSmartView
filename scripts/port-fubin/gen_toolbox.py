import os, sys, re
U=os.environ.get('FUBIN_DEVICE', '../thinksmart-view/device')   # 上游克隆的 device/ 目录
home=open(U+'/home/thinksmart-home.py').read().split('\n')
http=open(U+'/system/bin/thinksmart_http.py').read()
def L(a,b): return '\n'.join(home[a-1:b])
etag=http[http.index('_ENTITY_TAG ='):]
out=[]
out.append('''"""工具箱的后端：英语词典（有道在线查词、发音）、48 个音标点读、生词本、两个孩子的课程表、汇率换算、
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

''')
out.append(etag)
out.append('\n')
out.append('''def _trim_idle_heap() -> bool:
    \"\"\"上游在自己的进程里整理内存；这里和语音客户端同一个进程，不去打扰它。\"\"\"
    return False

''')
for a,b in ((308,329),(332,338),(357,379),(3232,3239),(4418,4426),(4429,4452),(4455,4467)):
    out.append(L(a,b)); out.append('\n')
# 上游 v1.2.2～v1.2.7 新代码用到的小函数（潮汐、世界时钟、吃药提醒）：时区、SSL、数值、Open-Meteo 天气（没 Key 时潮汐的实时天气走它）
out.append('''

def _tz_key(tz=None) -> str:
    \"\"\"时区的 IANA 名字（上游走 thinksmart_tz；这里没有那个模块）。\"\"\"
    tz_obj = LOCAL_TZ if tz is None else tz
    return getattr(tz_obj, 'key', None) or str(tz_obj)


async def qweather_jwt_fast():
    \"\"\"和风天气的 JWT：这里不用和风（weather_credentials 是空的），潮汐的实时天气走 Open-Meteo。\"\"\"
    return None


def qweather_headers(_key):
    return {}, ''

''')
for a,b in ((146,151),(233,233),(279,279),(283,288),(1286,1293),(1327,1358),(1370,1422)):
    out.append(L(a,b)); out.append('\n')
out.append('''
# 倒数日 / 纪念日 / 生日（CountdownStore，上游 4563-5362 行）用到农历
import calendar as _pycal   # noqa: E402
from .lunar_python import Lunar, LunarMonth, LunarYear, Solar   # noqa: E402
_ORIG_SOLAR = Solar
COUNTDOWN_PATH = STATE / 'countdowns.json'
''')
out.append("FAMILY = ('爸爸', '妈妈', '大宝', '二宝', '爷爷', '奶奶')   # 倒数日「谁的」可选（上游写的是它自家的名字）"); out.append(L(276,276))
out.append(L(4563,5362))
out.append('''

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

''')
for a,b in ((5381,5382),(5453,5466),(5598,5606),(5852,5855),(5906,5907)):
    out.append(L(a,b)); out.append('\n')
out.append(L(5391,5402))
out.append('''    countdowns = CountdownStore(STATE / 'countdowns.json')
    cd_conv_memo = {}
    toolbox_reapers = []
    toolbox_inflight_dicts = []

    async def _toolbox_session(app_):
        app_[SESSION] = aiohttp.ClientSession(trust_env=False)
        yield
        await app_[SESSION].close()

    app.cleanup_ctx.append(_toolbox_session)

''')
blk=L(7270,7271) + '\n' + L(7756,8205) + '\n' + L(8453,11197) + '''
    app.router.add_post('/api/home/countdowns/tool', post_countdown_tool)
    app.router.add_get('/api/home/countdowns', get_countdowns)
    app.router.add_post('/api/home/countdowns', post_countdown)
    app.router.add_get('/api/home/countdowns/convert', get_countdown_convert)
    app.router.add_post('/api/home/countdowns/pin', post_countdown_pin)
    app.router.add_post('/api/home/countdowns/delete', post_countdown_delete)'''
out.append(blk)
out.append('''

    async def preflight(_request):
        return web.Response(status=204)

    return app
''')
s='\n'.join(out)
a=s.index('    async def _wc_wx_pull(sess, tz, lat, lon):'); b=s.index('    def _wc_wx_item(slot):')
s=s[:a]+"""    # WMO 天气代码 -> 页面认的和风图标代码（只用来挑图标：晴 100/150、少云 101/151、阴 104、雨 305、雷 302、雪 400、雾 501）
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
        \"\"\"经网关查这个城市的天气（/kiosk/weather?ll=，Open-Meteo），换成页面要的格式。\"\"\"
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

"""+s[b:]
def must(s, a, b):
    assert s.count(a) == 1, '上游这里变了，脚本要跟着改：' + a[:60]
    return s.replace(a, b, 1)
s=must(s, "                if tz == home_tz:\n                    home_job = _spawn_bg(weather.get_detail_with_seq(sess))\n                    continue\n","")
s=must(s, "                if tz == home_tz:\n                    if home_job","                if False:\n                    if home_job")
open(sys.argv[1],'w').write(s)

# 和上游环境绑定的几处
t=open(sys.argv[1]).read()
t=must(t, "return (inbox.path == Path('/var/lib/thinksmart-home/messages.json')) or (CLIENT_API != 'http://127.0.0.1:8090') or bool(os.environ.get('HOME_CLIENT_URL'))",
            "return os.environ.get('TOOLBOX_LIVE_ALARMS', '1') == '1'   # 吃药提醒建成客户端的闹钟（测试时关掉）")
open(sys.argv[1],'w').write(t)
