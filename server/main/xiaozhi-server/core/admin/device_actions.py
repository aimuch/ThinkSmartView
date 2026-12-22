"""Single-use commands for the current local-tunnel heartbeat. Owned by the HTTP event loop.

install：设备自己检查到的新版本才能装，装什么由设备的更新程序校验；这里只转达「就装你报上来的那个」。
"""
import re
import secrets
import time

ACTIONS = {'locate', 'check', 'reboot', 'shutdown', 'install'}
POWER = {'reboot', 'shutdown'}
CONFIRMED = POWER | {'install'}
INSTALL = 1500          # 下载、安装、自检、退回，最多等这么久（_cleanup 半小时后清掉）
FRESH = 30
DELIVERY = 22
CONFIRM = 25
ACTIVE = {'queued', 'sent', 'accepted'}
VERSION = re.compile(r'\d{1,5}(\.\d{1,5}){2}')


def update_view(raw):
    """设备心跳里带的更新情况，只留认得的：能装的版本（client、system）和正在做的那一次（job）。旧客户端不带，返回 None。"""
    if not isinstance(raw, dict):
        return None
    version = lambda v: v if isinstance(v, str) and VERSION.fullmatch(v) else ''
    job = raw.get('job') if isinstance(raw.get('job'), dict) else {}
    progress = job.get('progress')
    return dict(client=version(raw.get('client')), system=version(raw.get('system')),
                job=dict(state=str(job.get('state') or '')[:20], version=version(job.get('version')),
                         message=str(job.get('message') or '')[:100], time=job.get('time') if isinstance(job.get('time'), int) else 0,
                         progress=round(progress, 2) if isinstance(progress, (int, float)) and 0 <= progress <= 1 else None))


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

    def heartbeat(self, device, capability, update=None):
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
        update = update_view(update)
        self.clients[device] = dict(instance=instance, boot=boot, seen=now, restarted=restarted, update=update)
        job = self._current(device, now)
        if not job or job['state'] not in ACTIVE:
            return None
        if job['action'] == 'install' and job['state'] != 'queued':
            self._installing(job, update, now)               # 装的时候客户端、整机都可能重启：不按「换了连接」作废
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
            return dict(device=device, action=job['action'], id=job['id'], instance=instance, ttl=ttl,
                        **{k: job[k] for k in ('client', 'system') if job.get(k)})
        return None

    @staticmethod
    def _installing(job, update, now):
        """设备报上来的安装进度。before 是下命令时设备上一次更新的结果，没变就还没开始。"""
        if not update or update['job'] == job['before']:
            return
        state, message = update['job']['state'], update['job']['message']
        if state in ('failed', 'rolled_back'):
            job.update(state='failed', message=message or '没装上，设备保留原来的版本')
        elif state == 'done':
            left = any(job.get(k) and update[k] == job[k] for k in ('client', 'system'))
            if not left:                                     # 系统层装完接着装客户端：都装完才算
                job.update(state='done', message=message or '已更新到 ' + job['title'])
        elif state:
            pct = update['job']['progress']
            if job['state'] == 'sent':                       # 已经在装了，只是那句「收到」没送到
                job.update(state='accepted', until=now + INSTALL)
            job['message'] = (message or '正在安装') + (f' {round(pct * 100)}%' if pct is not None else '')

    def view(self, device):
        now = self.clock()
        client = self.clients.get(device)
        job = self._current(device, now)
        update = client and client.get('update')
        return dict(ready=bool(client and now - client['seen'] < FRESH),
                    update={k: update[k] for k in ('client', 'system')} if update else None,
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
        target = {}
        if action == 'install':
            target = {k: v for k in ('system', 'client') if (v := (c['update'] or {}).get(k))}
            if not target:
                raise ValueError('这台设备没有可装的新版本，请先点「检查更新」')
        subject = (action, *target.values())                 # 确认的是这几个版本：中途又出了新的，要重新确认
        if action in CONFIRMED:
            if prepare:
                key = secrets.token_urlsafe(24)
                self.confirmations[device] = (session, subject, c['instance'], key, now + CONFIRM)
                return dict(token=key, expires=CONFIRM)
            saved = self.confirmations.get(device)
            if not saved or now >= saved[-1] or saved[:-1] != (session, subject, c['instance'], token):
                raise ValueError('确认已失效，请重新选择设备和操作')
        elif prepare:
            raise ValueError('此操作无需确认')
        self.confirmations.pop(device, None)
        self.jobs[device] = dict(id=secrets.token_urlsafe(18), action=action, instance=c['instance'],
                                 boot=c['boot'], created=now, at=int(time.time()), until=now + DELIVERY,
                                 state='queued', message='等待设备领取，通常在 10 秒内')
        if target:
            names = {'client': '客户端', 'system': '系统层'}
            self.jobs[device].update(target, before=c['update']['job'], title='、'.join(f'{names[k]} {v}' for k, v in target.items()))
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
        elif state == 'accepted' and job['action'] == 'install' and job['state'] == 'sent':
            job.update(state=state, until=now + INSTALL, message='设备开始安装')
        elif state == 'done' and job['action'] not in CONFIRMED:
            job.update(state=state, message='已在屏幕显示识别码' if job['action'] == 'locate' else '设备已提交更新检查')
        else:
            return False
        return True
