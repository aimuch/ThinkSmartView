"""工具箱后端（toolbox.py，来自 fubin0478/thinksmart-view）：几个接口能回、世界时钟的天气经网关换成页面的格式。"""
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer


@pytest.fixture
def toolbox(tmp_path, monkeypatch):
    monkeypatch.setenv('TOOLBOX_LIVE_ALARMS', '0')
    from thinksmart_client import toolbox as tb
    monkeypatch.setattr(tb, 'STATE', tmp_path)
    return tb


async def fake_hub(path):
    assert path.startswith('/kiosk/weather?ll=')
    return {'ok': True, 'weather': {'temp': 12.3, 'code': 61, 'text': '小雨', 'is_day': 1, 'utc_offset': 3600,
                                    'hours': [{'temp': 11, 'code': 0, 'at': '2026-12-11T15:00'}],
                                    'days': [{'iso': '2026-12-11', 'min': 5, 'max': 13}]}}


@pytest.mark.asyncio
async def test_endpoints_answer(toolbox):
    app = web.Application()
    toolbox.register(app, fake_hub)
    async with TestClient(TestServer(app)) as c:
        for path in ('/api/home/vocab', '/api/home/schedules', '/api/home/worldclock', '/api/home/checkins'):
            r = await c.get(path)
            assert r.status == 200 and (await r.json())['ok'], path
        r = await c.get('/api/home/worldclock/weather')
        items = (await r.json())['items']
        sh = items['Asia/Shanghai']
        assert sh['now']['temp'] == 12 and sh['now']['icon'] == '305' and sh['now']['text'] == '小雨'
        assert sh['days'] == {'2026-12-11': [5, 13]}
        assert sh['hours'][0][2] == '100'
