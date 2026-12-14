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


def _forecast():
    """固定白天和夜间各一小时，日期用当地明天，避免时钟走到晚上让用例失败。"""
    import datetime
    zone = datetime.timezone(datetime.timedelta(hours=1))
    tomorrow = datetime.datetime.now(zone).date() + datetime.timedelta(days=1)
    return [{'temp': 11, 'code': 0, 'at': f'{tomorrow}T{hour}:00'} for hour in (12, 21)]


async def fake_hub(path):
    assert path.startswith('/kiosk/weather?ll=')
    return {'ok': True, 'weather': {'temp': 12.3, 'code': 61, 'text': '小雨', 'is_day': 1, 'utc_offset': 3600,
                                    'hours': _forecast(),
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
        assert [h[2] for h in sh['hours']] == ['100', '150']


@pytest.mark.asyncio
async def test_countdowns_and_medicine(toolbox):
    """倒数日（农历生日按今年/明年算）和吃药提醒（建、打卡、撤销、删）。"""
    app = web.Application()
    toolbox.register(app, fake_hub)
    async with TestClient(TestServer(app)) as c:
        r = await c.post('/api/home/countdowns', json={'title': '妈妈生日', 'kind': 'yearly_lunar', 'lunar_month': 3,
                                                       'lunar_day': 12, 'category': 'birthday', 'who': '妈妈'})
        assert (await r.json())['ok']
        items = (await (await c.get('/api/home/countdowns')).json())['items']
        assert items[0]['lunar_str'] == '农历三月十二' and items[0]['days'] >= 0
        r = await c.post('/api/home/checkins', json={'action': 'create', 'title': '维生素D', 'who': '大宝', 'meal': '饭后',
                                                     'times': ['23:59'], 'cyc': 'daily'})
        d = await r.json()
        it = d['items'][0]
        assert it['title'] == '维生素D' and it['times'] == ['23:59']
        d = await (await c.post('/api/home/checkins', json={'action': 'punch', 'id': it['id'], 'slot': '23:59'})).json()
        assert d['today_log'].get(f"{it['id']}|23:59")
        d = await (await c.post('/api/home/checkins', json={'action': 'delete', 'id': it['id']})).json()
        assert d['items'] == []


@pytest.mark.asyncio
async def test_countdown_voice_tool(toolbox):
    """说「帮我记个倒数日」走 /api/home/countdowns/tool（mcp.py 的 self.countdowns.manage）：加、问、删，回一句话。"""
    app = web.Application()
    toolbox.register(app, fake_hub)
    async with TestClient(TestServer(app)) as c:
        d = await (await c.post('/api/home/countdowns/tool', json={'action': 'add', 'title': '中考', 'date': '2030-06-20'})).json()
        assert d['ok'] and '中考' in d['text']
        d = await (await c.post('/api/home/countdowns/tool', json={'action': 'add', 'title': '妈妈生日', 'lunar_month': 3, 'lunar_day': 12})).json()
        assert d['ok']
        d = await (await c.post('/api/home/countdowns/tool', json={'action': 'list'})).json()
        assert '中考' in d['text'] and '妈妈生日' in d['text']
        d = await (await c.post('/api/home/countdowns/tool', json={'action': 'delete', 'keyword': '中考'})).json()
        assert d['ok']
        items = (await (await c.get('/api/home/countdowns')).json())['items']
        assert [x['title'] for x in items] == ['妈妈生日'] and items[0]['kind'] == 'yearly_lunar'
