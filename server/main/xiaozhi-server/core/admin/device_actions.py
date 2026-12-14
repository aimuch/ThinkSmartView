"""Single-use commands for the current local-tunnel heartbeat. Owned by the HTTP event loop."""
import secrets
import time

ACTIONS = {'locate', 'check', 'reboot', 'shutdown'}
POWER = {'reboot', 'shutdown'}
FRESH = 30
DELIVERY = 22
CONFIRM = 25
ACTIVE = {'queued', 'sent', 'accepted'}


class DeviceActions:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.clients = {}
        self.jobs = {}
        self.confirmations = {}
        self.next_cleanup = 0

    def _cleanup(self, now):
        if now < self.next_cleanup:
            return
        self.next_cleanup = now + 60
        self.clients = {d: v for d, v in self.clients.items() if now - v['seen'] < 300}
        self.jobs = {d: v for d, v in self.jobs.items() if now - v['created'] < 1800}
        self.confirmations = {d: v for d, v in self.confirmations.items() if now < v[-1]}

    def _current(self, device, now):
        job = self.jobs.get(device)
        if job and job['state'] in ACTIVE and now >= job['until']:
            if job['state'] == 'queued':
                job.update(state='expired', message='设备未领取，操作已过期')
            elif job['state'] == 'accepted' and job['action'] == 'shutdown':
                client = self.clients.get(device)
                if not client or now - client['seen'] > FRESH:
                    job.update(state='offline', message='关机已受理，设备已离线')
                else:
                    job.update(state='unknown', message='设备仍有心跳，请核实关机结果')
            else:
                job.update(state='unknown', message='未确认结果，请先核实设备状态')
        return job

    def heartbeat(self, device, capability):
        now = self.clock()
        self._cleanup(now)
        if not isinstance(capability, dict):
            self.clients.pop(device, None)
            return None
        instance, boot = capability.get('instance'), capability.get('boot')
        if not all(isinstance(v, str) and 0 < len(v) <= 64 for v in (instance, boot)):
            return None
        previous = self.clients.get(device)
        restarted = previous['restarted'] if previous else 0
        if previous and previous['boot'] != boot:
            restarted = time.time()
        self.clients[device] = dict(instance=instance, boot=boot, seen=now, restarted=restarted)
        job = self._current(device, now)
        if not job or job['state'] not in ACTIVE:
            return None
        if instance != job['instance'] or boot != job['boot']:
            if job['state'] != 'queued' and job['action'] == 'reboot' and boot != job['boot']:
                job.update(state='done', message='整机已重启，设备已恢复心跳')
            else:
                job.update(state='expired', message='设备连接已更换，原操作失效')
            return None
        if job['state'] == 'queued':
            ttl = job['until'] - now
            job.update(state='sent', message='已下发，等待设备回应', until=now + 25)
            return dict(device=device, action=job['action'], id=job['id'], instance=instance, ttl=ttl)
        return None

    def view(self, device):
        now = self.clock()
        client = self.clients.get(device)
        job = self._current(device, now)
        return dict(ready=bool(client and now - client['seen'] < FRESH),
                    restarted=client['restarted'] if client else 0,
                    job={k: job[k] for k in ('action', 'state', 'message', 'at')} if job else None)

    def request(self, device, action, session, *, prepare=False, token=None):
        now = self.clock()
        self._cleanup(now)
        if not device or not isinstance(action, str) or action not in ACTIONS:
            raise ValueError('不支持的设备操作')
        if not self.view(device)['ready']:
            raise ValueError('设备离线或未启用远程管理，请检查客户端和网关隧道')
        previous = self.jobs.get(device)
        if previous and previous['state'] in ACTIVE:
            raise ValueError('已有操作正在进行，请等待结果')
        c = self.clients[device]
        if action in POWER:
            if prepare:
                key = secrets.token_urlsafe(24)
                self.confirmations[device] = (session, action, c['instance'], key, now + CONFIRM)
                return dict(token=key, expires=CONFIRM)
            saved = self.confirmations.get(device)
            if not saved or now >= saved[-1] or saved[:-1] != (session, action, c['instance'], token):
                raise ValueError('确认已失效，请重新选择设备和操作')
        elif prepare:
            raise ValueError('此操作无需确认')
        self.confirmations.pop(device, None)
        self.jobs[device] = dict(id=secrets.token_urlsafe(18), action=action, instance=c['instance'],
                                 boot=c['boot'], created=now, at=int(time.time()), until=now + DELIVERY,
                                 state='queued', message='等待设备领取，通常在 10 秒内')
        return self.view(device)

    def acknowledge(self, device, body):
        now = self.clock()
        job = self._current(device, now)
        if not job or job['state'] not in ('sent', 'accepted'):
            return False
        if job['id'] != body.get('id') or job['instance'] != body.get('instance'):
            return False
        state = body.get('state')
        if state == 'failed':
            job.update(state=state, message=str(body.get('message') or '操作失败')[:100])
        elif state == 'accepted' and job['action'] in POWER and job['state'] == 'sent':
            reboot = job['action'] == 'reboot'
            job.update(state=state, until=now + (180 if reboot else 45),
                       message='正在重启，等待新开机心跳' if reboot else '关机已受理，等待心跳停止')
        elif state == 'done' and job['action'] not in POWER:
            job.update(state=state, message='已在屏幕显示识别码' if job['action'] == 'locate' else '设备已提交更新检查')
        else:
            return False
        return True
