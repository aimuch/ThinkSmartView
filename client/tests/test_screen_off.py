"""Auto screen-off: the setting, the hint the blanker gets (idle-blanker.py) and the page's API.

  uv run --no-project --with numpy --with soxr --with websockets --with aiohttp --with pytest --with pytest-asyncio \\
      python -m pytest -q tests
"""
import json
import sys
import types

import pytest

sys.modules.setdefault('sounddevice', types.ModuleType('sounddevice'))
sys.modules.setdefault('thinksmart_client.webrtc_apm', types.ModuleType('thinksmart_client.webrtc_apm'))

from thinksmart_client import app, config, device  # noqa: E402


@pytest.fixture
def hint(tmp_path, monkeypatch):
    monkeypatch.setattr(device, 'HINT_PATH', tmp_path / 'screen.json')
    return lambda: json.loads((tmp_path / 'screen.json').read_text())


def test_normalize():
    assert device.normalize_screen_off(None) == {'enabled': True, 'minutes': 5, 'proximity': True, 'blank': 0, 'dark': False, 'dark_level': 1}
    assert device.normalize_screen_off({'enabled': False, 'minutes': 30, 'x': 1}) == {'enabled': False, 'minutes': 30, 'proximity': True, 'blank': 0, 'dark': False, 'dark_level': 1}
    assert device.normalize_screen_off({'minutes': 10}, {'enabled': False, 'minutes': None}) == \
        {'enabled': False, 'minutes': 10, 'proximity': True, 'blank': 0, 'dark': False, 'dark_level': 1}
    for bad in (2, 0, True, '5', 60):
        with pytest.raises(ValueError):
            device.normalize_screen_off(None, {'minutes': bad})


def test_the_hint_carries_the_users_screen_off(hint):
    s = device.Screen()
    s.blank_after(180)
    s.release()
    assert hint()['idle'] == 180 and hint()['after'] == 180 and not hint()['hold']
    seq = hint()['seq']
    s.blank_after(0)                      # turned off: no "after" an older blanker would blank on
    assert hint()['idle'] == 0 and 'after' not in hint() and hint()['seq'] == seq
    s.hold()
    assert hint()['hold'] and 'after' not in hint() and hint()['seq'] == seq + 1


@pytest.mark.asyncio
async def test_set_screen_off_saves_and_hints(hint, monkeypatch):
    saved = {}
    monkeypatch.setattr(config, 'save', lambda **kw: saved.update(kw))
    c = app.Client.__new__(app.Client)
    c.screen, c.screen_off, c.state = device.Screen(), device.normalize_screen_off(None), 'idle'
    c.set_state = lambda state: None
    assert await c.set_screen_off(minutes=1) == {'enabled': True, 'minutes': 1, 'proximity': True, 'blank': 0, 'dark': False, 'dark_level': 1}
    assert hint()['idle'] == 60 and saved['screen_off'] == {'enabled': True, 'minutes': 1, 'proximity': True, 'blank': 0, 'dark': False, 'dark_level': 1}
    # 走近亮屏（设计画布第 59 块）：关掉写进给熄屏程序和接近传感器的提示里
    assert hint()['proximity'] is True
    assert (await c.set_screen_off(proximity=False))['proximity'] is False and hint()['proximity'] is False
    assert await c.set_screen_off(enabled=False) == {'enabled': False, 'minutes': 1, 'proximity': False, 'blank': 0, 'dark': False, 'dark_level': 1}
    assert hint()['idle'] == 0
    with pytest.raises(ValueError):
        await c.set_screen_off(minutes=7)
    assert c.screen_off == {'enabled': False, 'minutes': 1, 'proximity': False, 'blank': 0, 'dark': False, 'dark_level': 1}


@pytest.mark.asyncio
@pytest.mark.parametrize('changes, idle', [({'minutes': 1}, 60), ({'minutes': 30}, 1800), ({'enabled': False}, 0)])
async def test_sleep_hours_keep_the_users_screen_off(hint, monkeypatch, changes, idle):
    """The sleep hours dim the screen; screen-off still follows the setting (the user asked)."""
    monkeypatch.setattr(config, 'save', lambda **kw: None)
    c = app.Client.__new__(app.Client)
    c.screen, c.screen_off, c.state = device.Screen(), device.normalize_screen_off(None), 'idle'
    c.set_state = lambda state: None
    c.sleep, c.bright_in_sleep = {'enabled': True, 'start': '00:00', 'end': '00:00'}, False
    monkeypatch.setattr(app.sleep, 'active', lambda setting, now=None: True)
    c._apply_sleep()
    await c.set_screen_off(**changes)
    assert c.screen.dimmed and hint()['brightness'] == app.sleep.BRIGHTNESS and hint()['idle'] == idle   # 睡眠亮度（第 29 块）
    seq = hint()['seq']
    c._on_new_report()                    # a report in the sleep hours only lights the screen
    assert hint()['seq'] == seq + 1 and hint()['brightness'] == app.sleep.BRIGHTNESS and hint()['idle'] == idle
    assert hint().get('after') == (idle or None)


def test_sleep_setting_has_brightness_and_volume():
    """睡眠时段可以设亮度和音量（设计画布第 29 块）；超出范围的截到 0–100，写错的用默认值。"""
    from thinksmart_client import sleep
    s = sleep.normalize({'enabled': True}, {'brightness': 150, 'volume': 'x'})
    assert s['brightness'] == 100 and s['volume'] == sleep.VOLUME
    assert sleep.normalize(None)['brightness'] == sleep.BRIGHTNESS


def test_sleep_brightness_goes_to_the_blanker(tmp_path, monkeypatch):
    """调暗时把睡眠亮度当亮度发给熄屏程序（不用它固定的暗亮度）。"""
    import json
    from thinksmart_client import device
    monkeypatch.setattr(device, 'HINT_PATH', tmp_path / 'hint.json')
    s = device.Screen()
    s.sleep_level = 25
    s.dim(True)
    h = json.loads((tmp_path / 'hint.json').read_text())
    assert h['dim'] is False and h['brightness'] == 25
    s.dim(False)
    h = json.loads((tmp_path / 'hint.json').read_text())
    assert h['dim'] is False and h['brightness'] == 100


def test_proximity_status(tmp_path):
    """走近亮屏（设计画布第 59 块）：接近传感器上次熄屏时量的读数，设置页显示。"""
    p = tmp_path / 'thinksmart-proximity.json'
    assert device.proximity_status(p) is None
    p.write_text('{"baseline": 182, "threshold": 252, "measured": 1, "last_wake": null, "enabled": true}')
    assert device.proximity_status(p)['threshold'] == 252
    p.write_text('[1]')
    assert device.proximity_status(p) is None



@pytest.mark.asyncio
async def test_dark_setting_goes_to_the_hint(hint, monkeypatch):
    """关灯熄屏（设计画布第 74 块）：开了就在 hint 里写 dark_lux（三档之一），关了就不写。"""
    saved = {}
    monkeypatch.setattr(config, 'save', lambda **kw: saved.update(kw))
    c = app.Client.__new__(app.Client)
    c.screen, c.screen_off, c.state = device.Screen(), device.normalize_screen_off(None), 'idle'
    c.set_state = lambda state: None
    v = await c.set_screen_off(dark=True, dark_level=0)
    assert v['dark'] is True and v['dark_level'] == 0 and hint()['dark_lux'] == 0.3
    await c.set_screen_off(dark_level=2)
    assert hint()['dark_lux'] == 3.0
    await c.set_screen_off(dark=False)
    assert 'dark_lux' not in hint() and saved['screen_off']['dark'] is False
    with pytest.raises(ValueError):
        await c.set_screen_off(dark_level=7)


def test_black_goes_to_the_hint_only_while_fresh(hint, monkeypatch):
    """时钟屏保「纯黑」：hint 里带一个新的 black（不算活动）；过了几秒不再带，客户端重启也不会让屏幕黑掉。"""
    s = device.Screen()
    s.release()
    seq = hint()['seq']
    assert 'black' not in hint()
    s.black()
    first = hint()['black']
    assert hint()['seq'] == seq
    s.black()
    assert hint()['black'] != first
    now = device.time.time()
    monkeypatch.setattr(device.time, 'time', lambda: now + 11)
    s.brightness(40)
    assert 'black' not in hint()


def test_standby_page_asks_the_proximity_daemon_to_watch(hint):
    """待机页开着、选了「有人走近时」去哪页：提示里带 watch，接近传感器亮屏时也看着（系统层 0.2.30）。"""
    s = device.Screen()
    s.release()
    assert 'watch' not in hint()
    s.watch_near(True)
    assert hint()['watch'] is True
    seq = hint()['seq']
    s.watch_near(False)
    assert 'watch' not in hint() and hint()['seq'] == seq             # 不算有人碰过屏幕
