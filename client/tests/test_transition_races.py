"""Reproduce ownership changes at transport / updater await points without real hardware."""
import asyncio
import datetime
from types import SimpleNamespace

import pytest

from test_barge_in import ask, make_client
from test_power import make_client as power_client
from thinksmart_client import config, update
from thinksmart_client.listening import Phase


@pytest.mark.asyncio
@pytest.mark.parametrize('interrupt', ['abort', 'closed', 'muted', 'error', 'cancel'])
async def test_reopen_interrupted_during_send(interrupt):
    c = make_client()
    await ask(c)
    entered, resume = asyncio.Event(), asyncio.Event()

    async def send(msg):
        if msg.get('follow_up'):
            entered.set()
            await resume.wait()
            return interrupt != 'error'
        return True

    c.hub.send = send
    task = asyncio.create_task(c._listen_after_reply())
    await asyncio.wait_for(entered.wait(), 1)
    assert c.listening.phase is Phase.OPENING
    if interrupt == 'abort':
        await c.abort()
    elif interrupt == 'closed':
        c.hub.connected = False
        c.load_history = lambda: asyncio.sleep(0)
        await c._on_closed()
    elif interrupt == 'muted':
        c.keys.mic_on = False
    elif interrupt == 'cancel':
        task.cancel()
    resume.set()
    if interrupt == 'cancel':
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await task
    assert not c.uploading and not c.deadline and c.state == 'idle'
    assert c.listening.phase is Phase.CLOSED


@pytest.mark.asyncio
async def test_old_reply_cannot_consume_new_followup_or_duplicate_it():
    c = make_client()
    await ask(c)
    old = c.listening.generation
    await c._on_json({'type': 'stt', 'text': '第二句'})
    await c._listen_after_reply(old)
    assert c.listen_after_reply and not c.uploading
    token = c.listening.generation
    await asyncio.gather(c._listen_after_reply(token), c._listen_after_reply(token))
    assert sum(bool(m.get('follow_up')) for m in c.hub.sent) == 1


@pytest.mark.asyncio
async def test_abort_completion_cannot_erase_new_question():
    c = make_client()
    await ask(c)

    async def send(msg):
        await c._on_json({'type': 'tts', 'state': 'stop', 'interrupted': True})
        await c._on_json({'type': 'stt', 'text': '第二句'})
        return True

    c.hub.send = send
    await c.abort()
    assert c.question['text'] == '第二句' and c.state == 'thinking'


@pytest.mark.asyncio
async def test_power_probe_excludes_install_and_is_shared(monkeypatch):
    c, ran, _ = power_client(monkeypatch, {'job': {'state': 'testing'}})
    entered, resume = asyncio.Event(), asyncio.Event()

    async def probe():
        entered.set()
        await resume.wait()
        return False

    c._update_running = probe
    first = asyncio.create_task(c.power_off())
    await entered.wait()
    second = asyncio.create_task(c.power_off())
    assert not c.update_request('install', '1.2.0')['ok']
    first.cancel()
    resume.set()
    assert (await second)['ok']
    await asyncio.sleep(0.01)
    assert len(ran) == 1 and c.maintenance.phase == update.Phase.HALTING


@pytest.mark.asyncio
async def test_queued_install_prevents_halt_before_first_status(monkeypatch, tmp_path):
    c, ran, _ = power_client(monkeypatch)
    monkeypatch.setattr(update, 'REQUESTS', tmp_path)
    assert c.update_request('install', '1.2.0')['ok']
    assert not (await c.power_off())['ok']
    (tmp_path / 'install').unlink()
    assert not (await c.power_off())['ok'] and not ran
    assert not c.update_request('install', '1.3.0')['ok']


@pytest.mark.asyncio
async def test_shutdown_error_releases_gate(monkeypatch):
    c, ran, events = power_client(monkeypatch)

    async def fail():
        raise OSError('connection reset')

    c.end = fail
    assert not (await c.power_off())['ok']
    assert not ran and not c.powering_off and c.maintenance.phase == update.Phase.READY
    assert ('power', {'state': 'failed'}) in events


def test_nightly_retries_only_until_accepted_and_remembers_restart(tmp_path, monkeypatch):
    now = datetime.datetime(2026, 12, 14, 3, 45).timestamp()
    monkeypatch.setattr(update, 'REQUESTS', tmp_path)
    monkeypatch.setattr(update, 'read', lambda: {'available': {'version':'1.2.0'}})
    saved = {}
    monkeypatch.setattr(config, 'save', lambda **v: saved.update(v))
    calls = []
    monkeypatch.setattr(update, 'request', lambda *args: calls.append(args) or len(calls) > 1)
    c = make_client()
    c.cfg['auto_update'] = True
    c.alarms = SimpleNamespace(items=[{'at': now + 30}])
    c._auto_update_tick(now)
    c.alarms.items.clear()
    c.intercom = SimpleNamespace(active=True)
    c._auto_update_tick(now)
    assert not calls
    c.intercom.active = False
    c._auto_update_tick(now)
    assert not saved
    c._auto_update_tick(now + 60)
    assert saved['auto_update_day'] == '2026-12-14'
    restarted = make_client()
    restarted.cfg.update(auto_update=True, **saved)
    restarted._auto_update_tick(now + 120)
    assert len(calls) == 2
