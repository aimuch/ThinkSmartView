"""设备自己报健康状况（设计画布第 83 块）：每分钟一份交给网关，后台「设备」页每台一张卡片。

报的是：开机多久、客户端跑了多久、整机 CPU 和最占的几个进程、内存、温度、Wi‑Fi 信号、到网关多快、
屏幕上是哪一页、最近几次对话从说完到出声多久、常驻循环出错重启了几次（bg.forever）、最近 20 条警告和错误。
不报对话内容：警告和错误里没有识别出的话（那些是 INFO），页面脚本错误只有出错的位置。
"""
import collections
import logging
import statistics
import time

from . import bg, perf

RECENT = collections.deque(maxlen=20)   # 最近的警告和错误
MSG_MAX = 240
REPLIES = collections.deque(maxlen=20)  # 最近几次对话：(什么时候, 说完到喇叭出声多少毫秒)


class _Recent(logging.Handler):
    def emit(self, record):
        try:
            RECENT.append({'t': round(record.created, 1), 'level': record.levelname.lower(), 'name': record.name.rsplit('.', 1)[-1],
                           'msg': record.getMessage()[:MSG_MAX]})
        except Exception:  # noqa: BLE001  a log handler never raises
            pass


def install():
    """把警告和错误也记一份到 RECENT（客户端启动时调一次）。"""
    root = logging.getLogger()
    if not any(isinstance(h, _Recent) for h in root.handlers):
        h = _Recent(level=logging.WARNING)
        root.addHandler(h)


def replied(seconds):
    """一次对话从说完到喇叭出声用了多久。说完的时刻看麦克风音量，每 0.1 秒看一次；旁边有别的声音时会偏短。"""
    if 0 <= seconds < 120:
        REPLIES.append((round(time.time()), round(seconds * 1000)))


def replies():
    """{'n', 'median', 'last': [[时间, 毫秒], …]}，还没对话过时 None。只有时间，没有说了什么。"""
    rows = list(REPLIES)
    return {'n': len(rows), 'median': round(statistics.median(ms for _, ms in rows)), 'last': rows} if rows else None


def wifi(iface='wlan0'):
    """{'ssid', 'signal': dBm}（iw dev wlan0 link；这台的内核没有 /proc/net/wireless），没连 Wi‑Fi 时 None。"""
    import subprocess
    try:
        out = subprocess.run(['iw', 'dev', iface, 'link'], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    info = {}
    for line in out.splitlines():
        key, _, value = line.strip().partition(':')
        if key == 'SSID':
            info['ssid'] = value.strip()
        elif key == 'signal':
            try:
                info['signal'] = round(float(value.split()[0]))
            except (ValueError, IndexError):
                pass
    return info or None


class Health:
    def __init__(self):
        self.perf = perf.Perf()          # 自己的一份：不打扰设置页「性能」的曲线
        self.started = time.monotonic()
        self.perf.sample()               # 第一次只是起点：下一次的占用是这一分钟的平均

    def report(self, **extra):
        s = self.perf.sample()
        mem = s['mem']
        return {
            'uptime': s['uptime'], 'client_uptime': round(time.monotonic() - self.started),
            'cpu': s['cpu']['usage'], 'top': [{'name': p['name'], 'cpu': p['cpu']} for p in s['top'][:4]],
            'mem': round(100 * mem['used'] / mem['total']) if mem['total'] else None,
            'temp': s['temps']['cpu'], 'gpu_temp': s['temps']['gpu'], 'disk': s['disk']['root'],
            'wifi': wifi(), 'restarts': dict(bg.restarts), 'errors': list(RECENT), 'reply': replies(), **extra,
        }
