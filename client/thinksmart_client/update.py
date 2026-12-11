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


NIGHT = (3 * 60 + 30, 4 * 60 + 30)   # 凌晨自动更新的时间段（分钟）


def nightly_request(status, minute_of_day, idle):
    """凌晨自动更新：在 NIGHT 时段、设备空闲、更新服务检查到了新版本（客户端或系统层，系统层要不用重刷镜像）时，
    返回要请求安装的 (version, system)，否则 None。"""
    if not idle or not (NIGHT[0] <= minute_of_day < NIGHT[1]) or not status.get('enabled', True):
        return None
    job = status.get('job') or {}
    if job.get('state') in ('downloading', 'installing', 'testing', 'checking'):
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
