"""Software updates, as far as the client is concerned: show what the root updater found, ask it to install.

The updater (thinksmart-update, system layer: thinksmart-ubuntu-image/update/) checks after boot and once a
day and never installs by itself. It updates the client and the system layer (shell, welcome page,
audio and Bluetooth configuration...): the status file has the client at the top level and the system
layer under "system". The client runs as ubuntu and installs nothing: it reads the
updater's status file and drops a request file that a systemd path unit hands to the root service,
which installs only the version it checked and verified itself, whatever the request says.
"""
import asyncio
import json
import logging
import os
import time
from enum import Enum
from pathlib import Path

log = logging.getLogger(__name__)

STATE = Path('/var/lib/thinksmart-update')
STATUS = STATE / 'status.json'
REQUESTS = STATE / 'requests'


def read():
    """The updater's status ({} with enabled=False when the updater isn't installed)."""
    try:
        return {'enabled': True, **json.loads(STATUS.read_text())}
    except FileNotFoundError:
        return {'enabled': REQUESTS.is_dir()}
    except (OSError, ValueError):
        return {'enabled': True}


def brief(status):
    """心跳里带给网关后台的：能装的版本，和正在做（或上一次）的那一次。系统层要重刷镜像才能装的不算。"""
    avail = status.get('available') or {}
    sys_avail = (status.get('system') or {}).get('available') or {}
    job = status.get('job') or {}
    return {'client': str(avail.get('version') or ''),
            'system': '' if sys_avail.get('missing') else str(sys_avail.get('version') or ''),
            'job': {k: job.get(k) for k in ('state', 'version', 'message', 'progress', 'time')}}


def request(action, version='', system=''):
    """Ask the updater to 'check', or to 'install' the client version and/or the system layer version
    (system first); False if it isn't installed/allowed."""
    try:
        tmp = REQUESTS / f'.{action}.tmp'
        tmp.write_text(json.dumps({'action': action, 'version': version, 'system': system}))
        os.replace(tmp, REQUESTS / action)
        return True
    except OSError as e:
        log.warning('update request %s: %s', action, e)
        return False


BUSY = {'preparing', 'downloading', 'installing', 'testing', 'rolling_back', 'checking'}


class Phase(Enum):
    READY = 'ready'
    QUEUED = 'queued'
    CHECKING_POWER = 'checking_power'
    HALTING = 'halting'


class Maintenance:
    """Synchronous admission on the app loop, including the gap before the updater starts."""
    def __init__(self):
        self.phase = Phase.READY
        self.power_task = None
        self.reboot = False
        self.queued_until = 0
        self.previous_job = None

    def pending(self, status):
        if (REQUESTS / 'install').exists():
            return True
        if self.phase == Phase.QUEUED:
            if self.previous_job == status.get('job') and time.monotonic() < self.queued_until:
                return True
            self.phase = Phase.READY
        return False

    def submit(self, action, version='', system=''):
        if self.phase in (Phase.CHECKING_POWER, Phase.HALTING):
            return {'ok': False, 'error': '正在关机或重启，暂时不能更新'}
        status = read()
        if self.pending(status) or (status.get('job') or {}).get('state') in BUSY:
            return {'ok': False, 'error': '更新任务已在进行中'}
        if not request(action, version, system):
            return {'ok': False, 'error': '无法提交请求，请检查更新服务'}
        if action == 'install':
            self.phase = Phase.QUEUED
            self.previous_job = status.get('job')
            self.queued_until = time.monotonic() + 30
        return {'ok': True}


NIGHT = (3 * 60 + 30, 4 * 60 + 30)   # 凌晨自动更新的时间段（分钟）


def nightly_request(status, minute_of_day, idle):
    """凌晨自动更新：在 NIGHT 时段、设备空闲、更新服务检查到了新版本（客户端或系统层，系统层要不用重刷镜像）时，
    返回要请求安装的 (version, system)，否则 None。"""
    if not idle or not (NIGHT[0] <= minute_of_day < NIGHT[1]) or not status.get('enabled', True):
        return None
    job = status.get('job') or {}
    if job.get('state') in BUSY:
        return None
    avail = status.get('available') or {}
    sys_avail = (status.get('system') or {}).get('available') or {}
    version = str(avail.get('version') or '') if isinstance(avail, dict) else ''
    system = str(sys_avail.get('version') or '') if isinstance(sys_avail, dict) and not sys_avail.get('missing') else ''
    return (version, system) if version or system else None


async def watch(publish):
    """Publish 'update' whenever the status file changes (download progress comes this way)."""
    last = None
    while True:
        try:
            mtime = STATUS.stat().st_mtime_ns
        except OSError:
            mtime = None
        if mtime != last:
            last = mtime
            publish('update', read())
        await asyncio.sleep(2)
