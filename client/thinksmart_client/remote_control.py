"""Operator actions delivered once through the existing local SSH tunnel heartbeat."""
import asyncio
import logging
import secrets
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlparse

from . import update

log = logging.getLogger(__name__)


class RemoteControl:
    def __init__(self, client):
        self.client = client
        self.device = client.cfg.get('device_id')
        self.instance = secrets.token_hex(16)
        self.recent = deque(maxlen=32)
        self.power = None
        try:
            boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        except OSError:
            boot = 'unknown'
        self.capability = None
        hub = urlparse(client.cfg.get('hub_http', ''))
        if self.device and hub.scheme in ('http', 'https') and hub.hostname in ('127.0.0.1', '::1'):
            self.capability = {'instance': self.instance, 'boot': boot}

    async def acknowledge(self, key, state, message=''):
        try:
            await asyncio.wait_for(self.client._hub_http('/kiosk/device-action', {
                'device': self.device, 'instance': self.instance, 'id': key, 'state': state, 'message': message
            }), timeout=2)
        except Exception:
            log.warning('remote action: no acknowledgement from gateway')

    def busy(self):
        c = self.client
        return (c.state != 'idle' or c.uploading or c.listen_after_reply or c.ring
                or (c.intercom and c.intercom.active) or (c.door and c.door.view())
                or (c.media and (c.media.view() or {}).get('playing')))

    async def receive(self, cmd, started):
        if not self.capability or not isinstance(cmd, dict) or cmd.get('device') != self.device:
            return
        key = cmd.get('id')
        if (cmd.get('instance') != self.instance or not isinstance(key, str) or not 0 < len(key) <= 64
                or key in self.recent):
            return
        self.recent.append(key)
        action, ttl = cmd.get('action'), cmd.get('ttl')
        if not isinstance(ttl, (float, int)) or not time.monotonic() - started < ttl <= 22:
            return await self.acknowledge(key, 'failed', '操作已过期')
        c = self.client
        try:
            if c.maintenance.phase in (update.Phase.CHECKING_POWER, update.Phase.HALTING):
                return await self.acknowledge(key, 'failed', '正在执行电源操作')
            if action == 'locate':
                c.screen.poke()
                c.events.publish('toast', {'kind': 'info', 'text': '设备识别码 · ' + self.device[-5:]})
                result = {'ok': True}
            elif action == 'check':
                result = c.update_request('check')
            elif action == 'install':
                # 只装这台设备自己检查到、现在还能装的那个版本；下载、校验、自检、退回都是更新程序的事
                ready, client, system = update.brief(update.read()), cmd.get('client') or '', cmd.get('system') or ''
                if not (client or system) or client not in ('', ready['client']) or system not in ('', ready['system']):
                    return await self.acknowledge(key, 'failed', '可装的版本变了，请刷新后再试')
                if self.busy():
                    return await self.acknowledge(key, 'failed', '设备正在使用，请在空闲时重试')
                result = c.update_request('install', client, system)
            elif action in ('reboot', 'shutdown'):
                if self.busy():
                    return await self.acknowledge(key, 'failed', '设备正在使用，请在空闲时重试')
                self.power = key
                result = await c.power_off(reboot=action == 'reboot', remote=True)
                if self.power != key:  # A fast systemctl failure has already sent the final outcome.
                    return
                if not result['ok']:
                    self.power = None
            else:
                return await self.acknowledge(key, 'failed', '不支持的操作')
            state = 'accepted' if action in ('shutdown', 'reboot', 'install') else 'done'
            await self.acknowledge(key, state if result['ok'] else 'failed', result.get('error', ''))
        except Exception:
            log.exception('remote action failed')
            await self.acknowledge(key, 'failed', '设备无法执行操作')
