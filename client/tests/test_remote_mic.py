"""遥控器无线麦（remote_mic.py）：开关和按键安排、一句话怎么送到网关、什么时候不录、按键做什么。

和 test_barge_in.py 一样的替身：没有真的蓝牙、麦克风、网关。
"""
import asyncio
import base64
import json
import types

import numpy as np
import pytest

import test_barge_in
from thinksmart_client import app, media, remote_mic as rm

ADDR = 'AA:BB:CC:DD:EE:FF'
PCM = (np.sin(np.arange(1600) / 5) * 8000).astype('<i2').tobytes()      # 0.1 秒


@pytest.fixture
def client(tmp_path, monkeypatch):
    c = test_barge_in.make_client()
    c.listening = app.Listening()
    c.ptt_held, c.listen_mode, c.dark = False, None, False
    c.intercom, c.wake_rec, c.kids, c.airplay = None, None, None, None
    c.volume_lock, c.held_volume = asyncio.Lock(), None
    c.sent, c.packets, c.done = [], [], []
    c.hub.ws = object()

    async def refuse():
        return False

    async def connect():
        c.hub.connected = True
        return True

    async def bt_send(msg):
        c.sent.append(msg)
        return True

    async def bluetooth(**kw):
        c.done.append(('bluetooth', kw))
        c.bt.enabled = kw.get('enabled', c.bt.enabled)
        return True

    async def send_audio(packet, expected_ws=None):
        if expected_ws is not c.hub.ws:
            return False
        c.packets.append(packet)
        return True
    c.kids_refuse, c.ensure_connected, c.bluetooth, c.hub.send_audio = refuse, connect, bluetooth, send_audio
    c.bt = types.SimpleNamespace(enabled=True, state={'available': True, 'window': 0}, _send=bt_send)
    c.screen.poke = lambda: c.done.append('poke')
    c.screen.black = lambda: c.done.append('black')
    c.open_page = lambda p: c.done.append(('page', p))

    async def volume_step(d):
        c.done.append(('volume', d))
    c.volume_step = volume_step
    c.remote_mic = rm.RemoteMic(c, tmp_path / 'remote-mic.json')
    return c


async def ready(c, model='rc003', **prof):
    r = c.remote_mic
    r.enabled, r.address, r.model = True, ADDR, model
    if prof:
        r.profiles[model] = rm.profile(model, prof)
    await r.configure()
    event(c, 'status', state={'connected': True, 'ready': True, 'battery': 80, 'candidates': []})
    return r


def event(c, kind, **kw):
    c.remote_mic.receive({'event': kind, 'epoch': c.remote_mic.epoch, **kw})


def key(c, name, serial, release=True):
    event(c, 'key', key=name, serial=serial, repeat=False)
    if release:
        event(c, 'release', key=name, serial=serial)


async def settle(times=30):
    for _ in range(times):
        await asyncio.sleep(0)


async def talk(c, serial=1, pieces=5, submit=True):
    event(c, 'key', key='voice', serial=serial, repeat=False)
    await settle()
    for _ in range(pieces):
        event(c, 'audio', serial=serial, pcm=base64.b64encode(PCM).decode())
    event(c, 'end', serial=serial, submit=submit)
    task = c.remote_mic.session and c.remote_mic.session.task
    if task:
        await asyncio.wait_for(asyncio.shield(task), 5)


def listens(c):
    return [m['state'] for m in c.hub.sent if m.get('type') == 'listen']


@pytest.mark.asyncio
async def test_a_sentence_goes_to_the_hub_like_push_to_talk(client):
    await ready(client)
    await talk(client)
    assert listens(client) == ['start', 'stop'] and client.hub.sent[0]['mode'] == 'manual'
    assert len(client.packets) == 25                                  # 0.5 秒，20 ms 一包，一包不少
    assert client.state == 'thinking' and not client.remote_mic.capturing and not client.ptt_held
    assert [m['action'] for m in client.sent] == ['configure', 'open']


@pytest.mark.asyncio
async def test_letting_go_while_connecting_never_opens_the_screen_mic(client):
    """连网关慢、话已经说完：攒着的照样送出去，不会变成屏幕自己接着听。"""
    await ready(client)
    gate, woke = asyncio.Event(), []

    async def slow():
        await gate.wait()
        client.hub.connected = True
        return True

    async def wake(*a, **k):
        woke.append(a)
    client.ensure_connected, client.wake = slow, wake
    asyncio.get_running_loop().call_later(.05, gate.set)
    await talk(client)
    assert listens(client) == ['start', 'stop'] and len(client.packets) == 25 and not woke


@pytest.mark.asyncio
async def test_taps_cancels_and_silence_send_nothing(client):
    r = await ready(client)
    await talk(client, pieces=0)                                      # 碰了一下
    assert listens(client) == [] and client.packets == []
    await talk(client, serial=2, submit=False)                        # 断了：说到一半的不提交
    assert 'stop' not in listens(client)
    assert not r.capturing and not client.uploading


@pytest.mark.asyncio
async def test_screen_mic_steps_aside_while_the_remote_talks(client):
    r = await ready(client)
    heard = []
    client.kws = types.SimpleNamespace(feed=lambda b: heard.append(1), recent=lambda: None)
    client.backlog = []
    event(client, 'key', key='voice', serial=1, repeat=False)
    assert r.capturing
    client.uploading = True
    client._on_block(np.zeros(320), np.zeros(320))
    assert heard == [] and client.backlog is None
    client.uploading = False
    await client.ptt_start()                                          # 页面上的按钮这时不起作用
    assert not client.ptt_held
    client._on_mic(False)                                             # 拨了机身的麦克风开关：这句作废
    await settle()
    assert not r.capturing


@pytest.mark.asyncio
async def test_no_recording_when_the_mic_is_off_or_in_a_call(client):
    r = await ready(client)
    client.keys.mic_on = False
    key(client, 'voice', 1)
    assert not r.capturing and '麦克风已关' in r.error
    client.keys.mic_on = True
    client.intercom = types.SimpleNamespace(active=True)
    key(client, 'voice', 2)
    key(client, 'home', 3)
    await settle()
    assert not r.capturing and ('page', 'home') not in client.done
    key(client, 'vol_up', 4)
    await settle()
    assert ('volume', 5) in client.done                               # 通话时只能调音量


@pytest.mark.asyncio
async def test_another_turn_takes_over(client):
    """说着的时候别处开始了新的一轮：这一句不再送，也不把新的一轮关掉。"""
    r = await ready(client)
    event(client, 'key', key='voice', serial=1, repeat=False)
    await settle()
    for _ in range(3):
        event(client, 'audio', serial=1, pcm=base64.b64encode(PCM).decode())
    await settle(60)
    task, n = r.session.task, len(client.packets)
    assert n and client.uploading
    client.listening.replace()
    closed = []

    async def end():
        closed.append(1)
    client.end = end
    event(client, 'audio', serial=1, pcm=base64.b64encode(PCM).decode())
    await asyncio.wait_for(asyncio.shield(task), 2)
    assert len(client.packets) == n and not closed and 'stop' not in listens(client)


@pytest.mark.asyncio
async def test_keys_do_their_jobs(client):
    r = await ready(client)
    played = []

    class Player:
        now = None

        async def music_seek(self, d):
            played.append(d)
            return {}
    p = Player()
    client._media_player = lambda: p

    async def music_control(action):
        played.append(action)
        return {'success': bool(p.now), 'pass': not p.now}
    client.music_control = music_control
    for i, name in enumerate(('home', 'back', 'menu', 'tv', 'power', 'left', 'right', 'down')):
        key(client, name, i + 1)
    await settle()
    assert [d for d in client.done if d[0] == 'page'] == [('page', 'home'), ('page', 'close'), ('page', 'tools'), ('page', 'smart')]
    assert 'black' in client.done and played == [-10, 10, 'next'] and r.error == '现在没在放歌'
    client.dark, p.now = True, {'paused': False}
    client.done.clear()
    key(client, 'power', 20)
    key(client, 'ok', 21)
    await settle()
    p.now = {'paused': True}
    key(client, 'ok', 22)
    await settle()
    assert client.done == ['poke'] and played[-2:] == ['pause', 'resume']


@pytest.mark.asyncio
async def test_mute_key_puts_the_volume_back(client, monkeypatch):
    await ready(client, 'chromecast')
    level = [45]

    async def get():
        return level[0]

    async def put(v):
        level[0] = v
        return v
    monkeypatch.setattr(rm.mcp, 'get_volume', get)
    client._apply_volume = put
    key(client, 'mute', 1)
    await settle()
    assert level == [0]
    key(client, 'mute', 2)
    await settle()
    assert level == [45]


@pytest.mark.asyncio
async def test_hold_double_and_long_press(client):
    await ready(client, double={'home': 'weather'}, long={'home': 'album'})
    key(client, 'home', 1)
    assert not [d for d in client.done if d[0] == 'page']             # 等等看有没有第二下
    await asyncio.sleep(.35)
    key(client, 'home', 2)
    key(client, 'home', 3)
    await asyncio.sleep(.35)
    event(client, 'key', key='home', serial=4, repeat=False)
    await asyncio.sleep(.65)
    event(client, 'release', key='home', serial=4)
    await asyncio.sleep(.35)
    assert [d[1] for d in client.done if d[0] == 'page'] == ['home', 'weather', 'album']
    event(client, 'key', key='vol_up', serial=5, repeat=False)        # 按住音量键连着加，松开就停
    event(client, 'key', key='vol_up', serial=5, repeat=True)
    event(client, 'release', key='vol_up', serial=5)
    event(client, 'key', key='vol_up', serial=5, repeat=True)
    await settle()
    assert client.done.count(('volume', 5)) == 2


@pytest.mark.asyncio
async def test_trying_keys_only_shows_them(client):
    r = await ready(client)
    await r.control('learn')
    key(client, 'home', 1)
    key(client, 'voice', 2)
    await settle()
    v = r.view()
    assert v['key'] == 'voice' and v['sequence'] == 2 and v['learning'] == 15
    assert not r.capturing and client.done == []


@pytest.mark.asyncio
async def test_settings_are_kept_and_checked(client):
    r = client.remote_mic
    with pytest.raises(ValueError):
        await r.control('scan')                                       # 没开
    client.bt.enabled = False
    await r.control('enable', on=True)
    assert client.sent[-1]['enabled'] is True
    await r.control('scan')
    assert ('bluetooth', {'enabled': True}) in client.done and client.sent[-1]['action'] == 'scan'
    event(client, 'status', state={'scanning': True, 'candidates': [{'id': 'x1', 'name': '遥控器'}]})
    with pytest.raises(ValueError):
        await r.control('pair', id='other')
    await r.control('pair', id='x1')
    event(client, 'bound', address=ADDR, model='rc001')
    await r.control('save', profile_={'keys': {'tv': 'weather'}, 'long': {'ok': 'end', 'up': 'none'}})
    for bad in ({'keys': {'tv': 'talk'}}, {'keys': {'youtube': 'home'}}, {'mode': 'toggle'}, {'long': {'voice': 'home'}},
                {'keys': {'tv': 'format-disk'}}, {'double': {'key_300': 'home'}}):
        with pytest.raises(ValueError):
            await r.control('save', profile_=bad)
    again = rm.RemoteMic(client, r.path)
    assert (again.enabled, again.address, again.model) == (True, ADDR, 'rc001')
    assert again.keys['tv'] == 'weather' and again.keys['ok'] == 'play' and again.profiles['rc001']['long'] == {'ok': 'end'}
    assert ADDR not in json.dumps(r.view())                           # 页面用不着地址
    with pytest.raises(ValueError):
        await r.control('scan')                                       # 已经绑了一个
    event(client, 'bound', address='')
    assert rm.load(r.path)['address'] == '' and rm.load(r.path)['profiles']['rc001']['keys']['tv'] == 'weather'
    r.path.write_text('{"enabled": true, "profiles": {"rc003": {"keys": {"tv": "nope"}}, "chromecast": {"mode": "toggle"}}}')
    st = rm.load(r.path)
    assert st['enabled'] and st['profiles']['rc003'] == rm.profile('rc003', {}) and st['profiles']['chromecast']['mode'] == 'toggle'


@pytest.mark.asyncio
async def test_old_answers_and_disconnects(client):
    r = await ready(client)
    r.receive({'event': 'key', 'key': 'home', 'serial': 9, 'epoch': r.epoch - 1})
    await settle()
    assert client.done == [] and r.sequence == 0
    event(client, 'key', key='voice', serial=1, repeat=False)
    task = r.session.task
    r.offline()                                                       # 助手进程没了
    await asyncio.wait_for(asyncio.shield(task), 2)
    assert not r.capturing and not r.view()['ready']


@pytest.mark.asyncio
async def test_seek_stays_inside_the_song():
    p = media.Player.__new__(media.Player)
    at = []

    async def restart(offset=0.0):
        at.append(offset)
    p._restart, p.position, p.is_video = restart, lambda: 6.0, lambda: False
    p.queue, p.now = object(), {'kind': 'music', 'paused': False, 'duration': 12}
    await p.music_seek(-10)
    await p.music_seek(10)
    p.now['paused'] = True
    assert await p.music_seek(10) is None and at == [0.0, 11]
