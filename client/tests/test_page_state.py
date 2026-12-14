"""屏幕上现在是哪一页（web/v2/screen.js 报给 /api/page-state）：记下现在和最近 20 次，坏的请求不收。

Run like test_barge_in.py.
"""
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from thinksmart_client.web import page_state_routes


@pytest.mark.asyncio
async def test_page_state_keeps_the_last_views():
    app = web.Application()
    page_state_routes(app)
    async with TestClient(TestServer(app)) as c:
        assert (await (await c.get('/api/page-state')).json())['view'] is None
        for i in range(25):
            assert (await c.post('/api/page-state', data=f'{{"view": "settings/p{i}"}}')).status == 204
        assert (await c.post('/api/page-state', data='not json')).status == 400
        assert (await c.post('/api/page-state', data='[1]')).status == 400
        body = await (await c.get('/api/page-state')).json()
        assert body['view'] == 'settings/p24' and len(body['recent']) == 20 and body['recent'][0]['view'] == 'settings/p24'


@pytest.mark.asyncio
async def test_late_reports_and_stale_streams():
    from types import SimpleNamespace
    from thinksmart_client.screen_state import ScreenState
    app = web.Application()
    device = SimpleNamespace(screens=ScreenState(), state='listening', uploading=True)
    state = page_state_routes(app, device)
    async with TestClient(TestServer(app)) as http:
        async def send(stream, seq, view='settings/system', visible=True):
            res = await http.post('/api/page-state', json=dict(stream=stream, seq=seq, view=view, visible=visible))
            return res.status

        first = state.connect()
        assert await send(first, 2) == await send(first, 3) == 204
        assert await send(first, 1, 'main/home') == 409
        assert await send(first, 4, visible='false') == 400
        assert await send(first, 4, 'bad\nlog') == 400
        assert len(state.recent) == 1
        assert await send(first, 4, visible=False) == 204
        assert len(state.recent) == 2
        second = state.connect()
        assert state.current is None
        assert await send(first, 5) == 409
        state.disconnect(first)
        assert await send(second, 1, 'ring') == 204
        info = await (await http.get('/api/page-state')).json()
        assert info['runtime']['view'] == info['view'] == 'ring'
        assert info['runtime']['visible']
        state.disconnect(second)
        assert state.current is None and state.snapshot(device)['view'] is None
        assert await send(second, 2) == 409


@pytest.mark.asyncio
async def test_agent_state_is_read_only_and_allowlisted():
    import json
    from types import SimpleNamespace
    from thinksmart_client import mcp
    from thinksmart_client.screen_state import ScreenState
    state = ScreenState()
    device = SimpleNamespace(screens=state, state='listening', recognising=True, uploading=True,
                             ring={'label': 'private'}, open_page=lambda page: None)
    stream = state.connect()

    async def call(name='get_state', **args):
        result = await mcp.handle({'id': 1, 'method': 'tools/call',
                                   'params': {'name': 'self.screen.' + name, 'arguments': args}}, client=device)
        return json.loads(result['result']['content'][0]['text'])

    assert (await call())['screen'] == 'unknown'
    state.record(dict(view='settings/private', stream=stream, seq=1))
    assert (await call())['view'] is None
    state.record(dict(view='settings/search', stream=stream, seq=2))
    assert (await call('open_page', page='home'))['status'] == 'requested'
    assert await call() == dict(screen='reported', view='settings/search', visible=True, turn='recognising',
                                uploading=True, ringing=True)
    device.abort_pending = 0
    assert (await call())['turn'] == 'interrupting'
    assert len(state.recent) == 2


def test_agent_knows_each_settings_pane_and_sheet():
    import re
    from pathlib import Path
    from thinksmart_client.screen_state import VIEWS
    markup = (Path(__file__).parents[1] / 'web/v2/index.html').read_text()
    sheets = re.findall(r'<div class="sheet(?: [^"]*)?" id="(\w+)"', markup)
    panes = re.findall(r'<section class="set-pane" data-pane="(\w+)"', markup)
    assert sheets and panes
    assert set(sheets) <= VIEWS
    assert {'settings/' + name for name in panes} <= VIEWS
