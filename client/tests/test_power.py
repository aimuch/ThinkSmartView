"""关机 in the settings: halt (not poweroff, which powers straight back on with the cable in).

Run like test_barge_in.py (same stubs).
"""
import asyncio

import pytest

import test_barge_in
from thinksmart_client import app as app_mod


def make_client(monkeypatch, status=None, rc=0, updater_states=b'activating\ninactive\n'):
    c = test_barge_in.make_client()
    c.play = lambda name: None

    async def close():
        c.hub.connected = False
    c.hub.close = close
    monkeypatch.setattr(app_mod.update, 'read', lambda: status or {'enabled': True, 'current': '0.1.1'})
    monkeypatch.setattr(app_mod, 'HALT_AFTER', 0)
    ran = []

    class Proc:
        returncode = rc
        async def communicate(self):
            if self.cmd[0] == 'systemctl':
                return updater_states, b''
            return b'', b'sudo: a password is required' if rc else b''

    async def exec_(*cmd, **kw):
        ran.append(cmd)
        p = Proc()
        p.cmd = cmd
        return p
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', exec_)
    events = []
    c.events.publish = lambda kind, data: events.append((kind, data))
    return c, ran, events


@pytest.mark.asyncio
async def test_power_off_shows_the_screen_then_halts(monkeypatch):
    c, ran, events = make_client(monkeypatch)
    assert await c.power_off() == {'ok': True}
    assert ('power', {'state': 'off'}) in events
    await asyncio.sleep(0.05)
    assert ran == [('sudo', '-n', 'systemctl', 'halt')]


@pytest.mark.asyncio
async def test_power_off_ends_a_conversation_first(monkeypatch):
    c, ran, events = make_client(monkeypatch)
    await c.start_listening('realtime')
    assert c.hub.connected
    await c.power_off()
    assert not c.hub.connected and not c.uploading and c.state == 'idle'


@pytest.mark.asyncio
async def test_no_power_off_during_an_update(monkeypatch):
    c, ran, events = make_client(monkeypatch, {'enabled': True, 'job': {'state': 'downloading'}})
    r = await c.power_off()
    assert not r['ok'] and '更新' in r['error']
    await asyncio.sleep(0.05)
    assert ran == [('systemctl', 'is-active', 'thinksmart-update-run.service', 'thinksmart-update-boot.service')]
    assert not any(k == 'power' for k, _ in events)


@pytest.mark.asyncio
async def test_status_left_busy_by_a_killed_updater_does_not_block(monkeypatch):
    c, ran, events = make_client(monkeypatch, {'enabled': True, 'job': {'state': 'downloading'}},
                                 updater_states=b'inactive\ninactive\n')
    assert await c.power_off() == {'ok': True}
    await asyncio.sleep(0.05)
    assert ran[-1] == ('sudo', '-n', 'systemctl', 'halt')


@pytest.mark.asyncio
async def test_second_tap_does_not_halt_twice(monkeypatch):
    c, ran, events = make_client(monkeypatch)
    await asyncio.gather(c.power_off(), c.power_off())
    await asyncio.sleep(0.05)
    assert ran == [('sudo', '-n', 'systemctl', 'halt')]
    assert [d for k, d in events if k == 'power'] == [{'state': 'off'}]


@pytest.mark.asyncio
async def test_failed_halt_takes_the_screen_away_again(monkeypatch):
    c, ran, events = make_client(monkeypatch, rc=1)
    await c.power_off()
    await asyncio.sleep(0.05)
    assert ('power', {'state': 'failed'}) in events
    assert any(k == 'toast' and d['kind'] == 'error' for k, d in events)
    assert not c.powering_off   # it can be tried again


@pytest.mark.asyncio
async def test_reboot_is_separate_from_halt_and_only_runs_once(monkeypatch):
    c, ran, events = make_client(monkeypatch)
    result = await asyncio.gather(c.power_off(reboot=True), c.power_off(), c.power_off(reboot=True))
    assert [r['ok'] for r in result] == [True, False, True]
    await asyncio.sleep(0.03)
    assert ran == [('sudo', '-n', 'systemctl', 'reboot')]
    assert [d for k, d in events if k == 'power'] == [{'state': 'reboot'}]


@pytest.mark.asyncio
async def test_reboot_respects_call_alarm_and_update(monkeypatch):
    from types import SimpleNamespace
    c, ran, events = make_client(monkeypatch)
    c.ring = object()
    assert not (await c.power_off(reboot=True))['ok']
    c.ring, c.intercom = None, SimpleNamespace(active=True)
    assert not (await c.power_off(reboot=True))['ok']
    c.intercom = None
    monkeypatch.setattr(app_mod.update, 'read', lambda: {'job': {'state': 'rolling_back'}})
    assert not (await c.power_off(reboot=True))['ok']
    assert not any(k == 'power' for k, _ in events)
    assert all(cmd[0] == 'systemctl' for cmd in ran)


@pytest.mark.asyncio
async def test_failed_reboot_unblocks_power_menu(monkeypatch):
    c, ran, events = make_client(monkeypatch, rc=1)
    await c.power_off(reboot=True)
    await asyncio.sleep(0.03)
    assert ('power', {'state': 'failed'}) in events
    assert any(k == 'toast' and '重启' in d['text'] for k, d in events)
    assert not c.powering_off
    assert (await c.power_off())['ok']
    await asyncio.sleep(0.03)
    assert ran[-1] == ('sudo', '-n', 'systemctl', 'halt')


@pytest.mark.asyncio
async def test_power_http_routes_choose_fixed_action_and_refuse_cross_origin(monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer
    from thinksmart_client.web import make_app
    c = test_barge_in.make_client()
    calls = []

    async def record(*, reboot):
        calls.append(reboot)
        return {'ok': True}

    c.power_off = record
    async with TestClient(TestServer(make_app(c))) as http:
        for path in ('/api/power-off', '/api/reboot'):
            assert (await http.post(path, data='')).status == 403
            assert (await http.post(path, json={}, headers={'Origin': 'https://other.example'})).status == 403
            assert (await http.post(path, json={}, headers={'Origin': str(http.make_url('/')).rstrip('/')})).status == 200
    assert calls == [False, True]
