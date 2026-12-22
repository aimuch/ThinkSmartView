"""Gateway actions on a local tunnel. Subprocess and HTTP are both stubs."""
import asyncio
import time

import pytest

from test_power import make_client
from thinksmart_client import update


def fixture(monkeypatch, **kwargs):
    c, ran, events = make_client(monkeypatch, **kwargs)
    c.cfg.update(device_id='study-12345', hub_http='http://127.0.0.1:16688')
    c.door = c.media = c.intercom = None
    acks = []

    async def reply(path, body):
        assert path == '/kiosk/device-action'
        acks.append(body)
        return {'ok': True}

    c._hub_http = reply
    return c, ran, events, acks


def command(c, action, **fields):
    return {'device': c.cfg['device_id'], 'id': 'once', 'instance': c.remote_control.instance,
            'action': action, 'ttl': 19, **fields}


@pytest.mark.asyncio
@pytest.mark.parametrize('action,kind', [('shutdown', 'halt'), ('reboot', 'reboot')])
async def test_control_once(monkeypatch, action, kind):
    c, ran, _, acks = fixture(monkeypatch)
    cmd = command(c, action)
    await asyncio.gather(*(c.remote_control.receive(cmd, time.monotonic()) for _ in range(2)))
    await asyncio.sleep(.03)
    assert ran == [('sudo', '-n', 'systemctl', kind)]
    assert [a['state'] for a in acks] == ['accepted']


@pytest.mark.asyncio
async def test_wrong_target_expired_unknown_and_busy(monkeypatch):
    c, ran, _, acks = fixture(monkeypatch)
    for field in ({'device': 'different'}, {'instance': 'previous'}):
        await c.remote_control.receive(command(c, 'reboot', **field), time.monotonic())
    assert not acks
    await c.remote_control.receive(command(c, 'shutdown'), time.monotonic() - 30)
    await c.remote_control.receive(command(c, 'arbitrary', id='2'), time.monotonic())
    c.state = 'listening'
    await c.remote_control.receive(command(c, 'reboot', id='3'), time.monotonic())
    assert not ran and [a['state'] for a in acks] == ['failed'] * 3


@pytest.mark.asyncio
async def test_remote_busy_after_probe(monkeypatch):
    c, ran, _, acks = fixture(monkeypatch, status={'job': {'state': 'testing'}})

    async def probe():
        c.state = 'thinking'
        return False

    c._update_running = probe
    await c.remote_control.receive(command(c, 'reboot'), time.monotonic())
    assert acks[0]['state'] == 'failed' and not ran and not c.powering_off


@pytest.mark.asyncio
async def test_failure_after_acceptance(monkeypatch):
    c, _, _, acks = fixture(monkeypatch, rc=1)
    await c.remote_control.receive(command(c, 'shutdown'), time.monotonic())
    await asyncio.sleep(.04)
    assert [a['state'] for a in acks] in (['failed'], ['accepted', 'failed'])
    assert c.maintenance.phase == update.Phase.READY


@pytest.mark.asyncio
async def test_locate_and_check(monkeypatch):
    c, ran, events, acks = fixture(monkeypatch)
    monkeypatch.setattr(update, 'request', lambda *a: a[0] == 'check')
    await c.remote_control.receive(command(c, 'locate'), time.monotonic())
    await c.remote_control.receive(command(c, 'check', id='2'), time.monotonic())
    assert '12345' in events[-1][1]['text']
    assert [a['state'] for a in acks] == ['done'] * 2 and not ran


@pytest.mark.asyncio
async def test_remote_requires_local_transport(monkeypatch):
    c, ran, _, acks = fixture(monkeypatch)
    c.cfg['hub_http'] = 'http://gateway.invalid'
    assert c.remote_control.capability is None
    await c.remote_control.receive(command(c, 'reboot'), time.monotonic())
    assert not ran and not acks


@pytest.mark.asyncio
async def test_admin_volume_and_brightness(monkeypatch):
    """网关后台拖了音量、亮度：心跳报上现在的值，回复里的 live 设上；后台盯着（fast）时每秒查一次。"""
    c, _, events, _ = fixture(monkeypatch)
    sent, set_to = [], {}
    c.volume = 40

    async def hub(path, body):
        sent.append(body)
        return {'ok': True, 'count': 0, 'live': {'volume': 70, 'brightness': 30}, 'fast': 1}
    c._hub_http = hub

    async def set_volume(v, source='page'):
        set_to['volume'] = (v, source)
        c.volume = v
        return v

    async def set_brightness(level=None, change=None):
        set_to['brightness'] = level
        return {'level': level, 'dimmed': False}
    c.set_volume, c.set_brightness = set_volume, set_brightness
    data = await c.poll_reports()
    assert sent[0]['live']['volume'] == 40 and 'brightness' in sent[0]['live'] and 'dark' in sent[0]['live']
    assert set_to == {'volume': (70, 'admin'), 'brightness': 30} and data['fast'] == 1
    c._hub_http = lambda path, body: hub(path, body)
    naps = []

    async def nap(s):
        naps.append(s)
        raise asyncio.CancelledError
    from thinksmart_client import app as app_mod
    monkeypatch.setattr(app_mod.alarms, 'clock_synced', lambda: False)   # 睡眠时段那一步不管
    monkeypatch.setattr(asyncio, 'sleep', nap)
    with pytest.raises(asyncio.CancelledError):
        await c._report_poller()
    assert naps == [1]


OFFER = {'available': {'version': '0.1.745'}, 'system': {'available': {'version': '0.2.34'}},
         'job': {'state': 'done', 'version': '0.1.744', 'message': 'ok', 'progress': None, 'time': 1, 'component': 'client'}}


def test_heartbeat_update_summary():
    assert update.brief(OFFER) == {'client': '0.1.745', 'system': '0.2.34', 'job': {
        'state': 'done', 'version': '0.1.744', 'message': 'ok', 'progress': None, 'time': 1}}
    assert update.brief({'available': None, 'system': {'available': {'version': '0.2.34', 'missing': ['x']}}})['system'] == ''
    assert update.brief({})['client'] == ''


@pytest.mark.asyncio
async def test_install_only_the_offered_versions_when_idle(monkeypatch):
    c, _, _, acks = fixture(monkeypatch, status=OFFER)
    asked = []
    monkeypatch.setattr(c, 'update_request', lambda *a: asked.append(a) or {'ok': True})
    for i, fields in enumerate([{}, {'client': '0.1.999'}, {'client': '0.1.745', 'system': '0.2.99'}]):
        await c.remote_control.receive(command(c, 'install', **{'id': f'bad{i}', **fields}), time.monotonic())
    c.state = 'listening'
    await c.remote_control.receive(command(c, 'install', id='busy', client='0.1.745'), time.monotonic())
    assert not asked and [a['state'] for a in acks] == ['failed'] * 4
    c.state = 'idle'
    await c.remote_control.receive(command(c, 'install', client='0.1.745', system='0.2.34'), time.monotonic())
    assert asked == [('install', '0.1.745', '0.2.34')] and acks[-1]['state'] == 'accepted'
