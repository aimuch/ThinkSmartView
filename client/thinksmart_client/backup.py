"""这台设备自己的设置备份和换机（想法来自 fubin0478/thinksmart-view 的「完整迁移备份」，网关那边是 core/agent/device_backup.py）.

每天把本机的设置打成 .tar.gz 交给网关（/kiosk/device-backup）；每十分钟问一次网关有没有记给这台的「待恢复」（网关后台「备份」页
点的「恢复到」），有就取回来、换上、退出让 systemd 重启客户端。只打包、只换下面 PARTS 里的东西（相对 HOME）：形象库、离线
语音、网关相册的缓存都能重新取，不放进去。
"""
import asyncio
import io
import json
import logging
import os
import tarfile
import time
import urllib.parse
from pathlib import Path

import aiohttp

log = logging.getLogger(__name__)

HOME = Path.home()
PARTS = ('.config/thinksmart-client/config.json', '.local/share/thinksmart-client/alarms', '.local/share/thinksmart-client/album',
         '.local/share/thinksmart-client/photos', '.local/share/thinksmart-client/cards.json',
         '.local/share/thinksmart-client/toolbox', '.local/share/thinksmart-client/mijia')
MAX_BYTES = 25 * 1024 * 1024
DAY = 24 * 3600
POLL = 600


def _allowed(name: str) -> bool:
    n = os.path.normpath(name)
    return not n.startswith(('/', '..')) and any(n == p or n.startswith(p + '/') for p in PARTS)


def make(home: Path = None, meta: dict = None) -> bytes:
    home = home or HOME
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tar:
        info = tarfile.TarInfo('backup.json')
        data = json.dumps({**(meta or {}), 'time': int(time.time()), 'parts': list(PARTS)}, ensure_ascii=False).encode()
        info.size, info.mtime = len(data), int(time.time())
        tar.addfile(info, io.BytesIO(data))
        for part in PARTS:
            p = home / part
            if p.exists():
                tar.add(str(p), arcname=part, filter=lambda ti: None if ti.issym() or ti.islnk() else ti)
    return buf.getvalue()


def restore(blob: bytes, home: Path = None) -> int:
    """换上备份里的设置（只认 PARTS 里的普通文件和文件夹）；返回换了几个文件。备份里有的部分先整个挪开，
    放在 <名字>.before-restore，换坏了能手动找回。"""
    home = home or HOME
    n = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode='r:gz') as tar:
        members = [m for m in tar.getmembers() if m.name != 'backup.json']
        bad = [m.name for m in members if not _allowed(m.name) or not (m.isfile() or m.isdir())]
        if bad:
            raise ValueError(f'备份里有不认的东西：{bad[0]}')
        tops = {next(p for p in PARTS if m.name == p or m.name.startswith(p + '/')) for m in members}
        for part in tops:
            p = home / part
            if p.exists():
                old = p.with_name(p.name + '.before-restore')
                if old.is_dir():
                    import shutil
                    shutil.rmtree(old)
                elif old.exists():
                    old.unlink()
                p.rename(old)
        for m in members:
            dest = home / m.name
            if m.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as src, open(dest, 'wb') as out:
                out.write(src.read())
            os.chmod(dest, m.mode & 0o700 | 0o600)
            n += 1
    return n


class DeviceBackup:
    def __init__(self, hub_url, device_id, version, on_restored=None):
        self.hub_url = hub_url          # 返回网关地址的函数
        self.device_id = device_id
        self.version = version
        self.on_restored = on_restored or (lambda: os._exit(0))   # 退出，systemd 重启客户端，读新的设置
        self.stamp = HOME / '.local/share/thinksmart-client/.backup-sent'   # 上次交的时间：重启不重交
        try:
            self.last_push = self.stamp.stat().st_mtime
        except OSError:
            self.last_push = 0.0

    def _url(self, path):
        return f"{self.hub_url()}{path}?device={urllib.parse.quote(self.device_id)}"

    async def push(self):
        blob = await asyncio.get_running_loop().run_in_executor(None, make, None, {'device': self.device_id, 'version': self.version})
        if len(blob) > MAX_BYTES:
            log.warning('device backup too big: %d bytes', len(blob))
            return
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
            async with s.post(self._url('/kiosk/device-backup'), data=blob, headers={'Content-Type': 'application/gzip'}) as r:
                data = await r.json(content_type=None)
        if not data.get('ok'):
            raise RuntimeError(data.get('error') or r.status)
        self.last_push = time.time()
        try:
            self.stamp.touch()
        except OSError:
            pass
        log.info('device backup sent to the hub: %s bytes', len(blob))

    async def check_restore(self):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
            async with s.get(self._url('/kiosk/device-backup/pending')) as r:
                pend = (await r.json(content_type=None)).get('pending')
            if not pend:
                return False
            async with s.get(self._url('/kiosk/device-backup/file')) as r:
                if r.status != 200:
                    return False
                blob = await r.read()
            n = await asyncio.get_running_loop().run_in_executor(None, restore, blob)
            async with s.post(self._url('/kiosk/device-backup/done')) as r:
                await r.read()
        log.warning('restored %d files from the backup of %s (%s); restarting', n, pend.get('source'), pend.get('name'))
        self.on_restored()
        return True

    async def loop(self):
        await asyncio.sleep(90)          # 开机先忙别的
        while True:
            try:
                await self.check_restore()
                if time.time() - self.last_push > DAY:
                    await self.push()
            except Exception as e:  # noqa: BLE001
                log.info('device backup: %s', e)
            await asyncio.sleep(POLL)
