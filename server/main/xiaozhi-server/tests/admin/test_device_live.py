"""后台直接拖设备的音量、亮度（core/admin/device_live.py）。"""
import pytest

from core.admin.device_live import FAST, STALE, DeviceLive
from .test_admin import cfg_path, client  # noqa: F401


def test_values_are_carried_once_and_fast_while_watched():
    clock = [100.0]
    m = DeviceLive(lambda: clock[0])
    assert m.view('a') == {'supported': False, 'online': False}        # 没报过：客户端太旧
    assert m.beat('a', {'volume': 40, 'brightness': 70, 'dark': False}) == {'fast': 1}   # 后台刚看过：每秒查
    v = m.view('a')
    assert v['supported'] and v['online'] and v['volume'] == 40 and v['brightness'] == 70 and not v['pending']
    assert m.set('a', {'device': 'a', 'volume': 65.4, 'brightness': 'x'}) == {'volume': 65}
    assert m.view('a')['volume'] == 65 and m.view('a')['pending']         # 等设备取的时候显示要设的值
    assert m.beat('a', {'volume': 40, 'brightness': 70}) == {'live': {'volume': 65}, 'fast': 1}
    assert m.beat('a', {'volume': 65, 'brightness': 70}) == {'fast': 1}   # 只带一次
    clock[0] += FAST + 1
    assert m.beat('a', {'volume': 65, 'brightness': 70}) == {}           # 后台不看了：回到 10 秒一次
    clock[0] += STALE + 1
    assert m.view('a')['online'] is False


def test_bad_values_are_refused():
    m = DeviceLive()
    for bad in ({}, {'volume': None}, {'volume': True}, {'brightness': float('nan')}, {'other': 5}):
        with pytest.raises(ValueError):
            m.set('a', bad)
    assert m.set('a', {'volume': 150, 'brightness': -3}) == {'volume': 100, 'brightness': 0}
    m.beat('b', 'not a dict')                                              # 旧客户端不带 live：照常
    assert m.view('b') == {'supported': False, 'online': False}


async def test_endpoints(client):
    assert (await client.get('/admin/api/device-live?device=a')).status == 401
    await client.post('/admin/api/setup', json={'password': 'pass-1234'})
    r = await (await client.post('/kiosk/reports', json={'device': 'a', 'live': {'volume': 30, 'brightness': 80}})).json()
    assert 'live' not in r and 'fast' not in r
    v = await (await client.get('/admin/api/device-live?device=a')).json()
    assert v['volume'] == 30 and v['brightness'] == 80 and v['online']
    url = '/admin/api/device-live'
    assert (await client.post(url, json={'device': 'a', 'volume': 50}, headers={'Origin': 'https://other.invalid'})).status == 403
    assert (await client.post(url, json={'volume': 50})).status == 400
    assert (await client.post(url, json={'device': 'a', 'volume': 'loud'})).status == 400
    assert (await client.post(url, json={'device': 'a', 'brightness': 55})).status == 200
    r = await (await client.post('/kiosk/reports', json={'device': 'a', 'live': {'volume': 30, 'brightness': 80}})).json()
    assert r['live'] == {'brightness': 55} and r['fast'] == 1
