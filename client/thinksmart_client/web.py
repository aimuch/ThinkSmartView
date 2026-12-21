"""The page the kiosk shows (127.0.0.1 only): static files, an event stream and button actions."""
import asyncio
import json
import logging
import re
import time
import urllib.parse

import aiohttp
from aiohttp import web

from . import bg
from . import __version__, camera, kiosk_watch, looks, netcfg, photos, services, toolbox, update
from .app import ALBUM, PHOTOS, ROOT, Client, local_ip
from .device import proximity_status
from .screen_state import ScreenState

log = logging.getLogger(__name__)
WEB = ROOT / 'web'
# changes on every restart (every deploy restarts the client): the page reloads itself when it
# reconnects to a different run, so the kiosk never keeps running an old app.js
BUILD = str(int(time.time()))


PAGE_PATHS = ('/', '/v1', '/v2')


@web.middleware
async def fresh_pages(request, handler):
    """The page and its scripts are always sent whole, never "304 not modified": release packages set
    every file's time to 0, so aiohttp's ETag is just the size, and a fix that kept a file's size
    (0.1.617 moved a block in index.html) left the kiosk on the broken old page. Local files, tiny."""
    if request.path in PAGE_PATHS or request.path.startswith('/static/'):
        headers = request.headers.copy()
        for h in ('If-None-Match', 'If-Modified-Since', 'If-Range'):
            headers.popall(h, None)
        request = request.clone(headers=headers)
    return await handler(request)



def page_state_routes(app, client=None):
    """Local diagnostic history includes the last known page even after disconnect."""
    screens = getattr(client, 'screens', None) or ScreenState()

    async def page_state_set(request):
        try:
            changed = screens.record(json.loads((await request.text())[:500]))
        except (ValueError, AttributeError):
            return web.Response(status=400)
        if changed:
            log.info('page view: %s', screens.recent[-1]['view'])
        return web.Response(status=204 if changed is not None else 409)

    async def page_state(request):
        recent = screens.recent
        last = recent[-1] if recent else {}
        return web.json_response({'view': last.get('view'), 'since': last.get('at'), 'recent': recent[::-1],
                                  'runtime': screens.snapshot(client)})

    app.router.add_post('/api/page-state', page_state_set)
    app.router.add_get('/api/page-state', page_state)
    return screens


def make_app(client: Client):
    app = web.Application(middlewares=[fresh_pages])

    async def index(_request):
        # the second design (orb with a face) is the UI since 2026-10-31; /v1 keeps the first one
        return web.FileResponse(WEB / 'v2' / 'index.html', headers={'Cache-Control': 'no-cache'})

    async def index_v1(_request):
        return web.FileResponse(WEB / 'index.html', headers={'Cache-Control': 'no-cache'})

    async def events(request):
        resp = web.StreamResponse(headers={'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache'})
        await resp.prepare(request)
        q = asyncio.Queue()
        client.events.queues.add(q)
        # Plain /events readers (health checks, test scripts) must not replace the kiosk.
        stream = screens.connect() if request.query.get('screen') == 'v2' else None
        try:
            q.put_nowait(('snapshot', {**client.snapshot(), 'screen_stream': stream, 'build': BUILD, 'version': __version__,
                                       'update': update.read(), 'auto_update': bool(client.cfg.get('auto_update'))}))
            while True:
                try:
                    event, data = await asyncio.wait_for(q.get(), timeout=15)
                    await resp.write(f'event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n'.encode())
                except asyncio.TimeoutError:
                    await resp.write(b'event: ping\ndata: {}\n\n')   # 页面看得到：40 秒什么都没收到就重连（app.js connectEvents）
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            client.events.queues.discard(q)
            if stream:
                screens.disconnect(stream)
        return resp

    def action(coro_fn):
        async def handler(_request):
            bg.spawn(coro_fn())
            return web.json_response({'ok': True})
        return handler

    async def text(request):
        body = await request.json()
        bg.spawn(client.say(body.get('text', '')))
        return web.json_response({'ok': True})

    async def model(request):
        body = await request.json()
        return web.json_response(await client.set_model(body.get('kind'), body.get('vendor'), body.get('entry')))

    async def sleep_setting(request):
        body = await request.json()
        try:
            value = await client.set_sleep(**{k: body.get(k) for k in ('enabled', 'start', 'end', 'brightness', 'volume')})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        return web.json_response({'ok': True, 'sleep': value})

    async def brightness(request):
        body = await request.json()
        try:
            value = await client.set_brightness(body.get('level'))
        except (TypeError, ValueError) as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        return web.json_response({'ok': True, 'brightness': value})

    async def screen_off(request):
        body = await request.json()
        try:
            value = await client.set_screen_off(preview=bool(body.get('preview')),
                                                **{k: body.get(k) for k in ('enabled', 'minutes', 'proximity', 'blank', 'dark', 'dark_level')})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        return web.json_response({'ok': True, 'screen_off': value})

    async def media_lyrics(request):
        """放着的歌的歌词（网关 /kiosk/media/lyrics，来自 fubin0478/thinksmart-view 的做法）：[{time 秒, text}]。"""
        sid = request.match_info['id']
        try:
            data = await client._hub_http('/kiosk/media/lyrics/' + urllib.parse.quote(sid, safe=''))
        except Exception:
            data = {'ok': False, 'lines': []}
        return web.json_response({'ok': True, 'lines': (data or {}).get('lines') or []})

    async def services_view(_request):
        """设置 → 系统 → 后台服务：每个服务开没开、占多少内存（services.py）。"""
        return web.json_response(await asyncio.get_running_loop().run_in_executor(None, services.view))

    async def auto_update_set(request):
        body = await request.json()
        return web.json_response({'ok': True, 'enabled': client.set_auto_update(bool(body.get('enabled')))})

    async def net_cfg(request):
        """设置 → 网络 → DNS 和代理：GET 现在的；POST {action: set-dns|test-dns|set-proxy|test-proxy, ...}。"""
        if request.method == 'GET':
            return web.json_response(await netcfg.call('status', {}))
        try:
            body = await request.json()
            assert isinstance(body, dict)
        except Exception:
            return web.json_response({'ok': False, 'error': '要 JSON'}, status=400)
        action = str(body.pop('action', ''))
        if action not in ('set-dns', 'test-dns', 'set-proxy', 'test-proxy'):
            return web.json_response({'ok': False, 'error': '未知网络操作'}, status=400)
        return web.json_response(await netcfg.call(action, body))

    async def timezone(request):
        """设置 → 系统 → 时区（上游 issue #15）：GET 现在的；GET ?q= 搜；POST {timezone} 改。改了系统层会重开一次屏幕
        （网页只在启动时读时区），客户端自己 tzset 一下，闹钟、日程马上按新时区算。"""
        if request.method == 'GET':
            if 'q' in request.query:
                items = await asyncio.get_running_loop().run_in_executor(None, netcfg.tz_search, request.query.get('q', '')[:40])
                return web.json_response({'ok': True, 'items': items})
            return web.json_response(await netcfg.call('get-timezone', {}))
        try:
            body = await request.json()
            tz = str(body.get('timezone') or '')[:64]
        except Exception:
            return web.json_response({'ok': False, 'error': '要 JSON'}, status=400)
        r = await netcfg.call('set-timezone', {'timezone': tz})
        if r.get('ok'):
            time.tzset()
        return web.json_response(r)

    async def screen_black(request):
        """时钟屏保「纯黑」：待机页换上纯黑时叫一声，背光关到 0（碰一下照常亮）。"""
        client.screen.black()
        return web.json_response({'ok': True})

    async def quiet_set(request):
        """静音和勿扰（设计画布第 81 块）：{mute, lock, alarms, dnd: 分钟 | 'morning' | 'forever' | 'off'}。"""
        body = await request.json()
        keys = ('mute', 'lock', 'alarms', 'dnd')
        try:
            view = await client.set_quiet(**{k: body[k] for k in keys if isinstance(body, dict) and k in body})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        return web.json_response({'ok': True, 'quiet': view})

    async def work_settings(request):
        body = await request.json()
        return web.json_response({'ok': True, 'work': await client.set_work(body if isinstance(body, dict) else {})})

    async def repo_command(request):
        body = await request.json()
        return await _hub_call(client.repo_command, str(body.get('op') or ''), str(body.get('id') or ''), body.get('on'))

    async def hub_node_switch(request):
        body = await request.json()
        return web.json_response({'ok': True, 'hub_node': await client.set_hub_node(bool(body.get('on')))})

    async def screen_light(_request):
        """关灯熄屏的设置卡片：传感器现在读到的光照（接近传感器那个程序每 2 秒写一次；系统层 0.2.19 起）。"""
        p = proximity_status() or {}
        lux, at = p.get('lux'), p.get('lux_at')
        fresh = isinstance(lux, (int, float)) and isinstance(at, (int, float)) and time.time() - at < 40
        return web.json_response({'ok': True, 'lux': lux if fresh else None})

    async def volume(request):
        body = await request.json()
        try:
            value = await client.set_volume(body.get('volume'))
        except (TypeError, ValueError) as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        return web.json_response({'ok': True, 'volume': value})

    async def alarm_volume(request):
        body = await request.json()
        try:
            value = await client.set_alarm_volume(body.get('volume'))
        except (TypeError, ValueError) as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        return web.json_response({'ok': True, 'volume': value})

    async def alarm_tone(request):
        body = await request.json()
        try:
            if body.get('stop'):
                await client._stop_preview()      # the settings closed while a tone was being tried
            elif body.get('preview'):
                await client.preview_tone(body.get('tone'))
            else:
                client.set_alarm_tone(body.get('tone'))
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        return web.json_response({'ok': True})

    async def alarms_list(_request):
        """闹钟和提醒（本机的工具页用，例如吃药提醒；来自 fubin0478/thinksmart-view）。"""
        return web.json_response({'ok': True, **client.alarm_view()}, headers={'Cache-Control': 'no-store'})

    async def alarm_create(request):
        """本机页面建一条闹钟或提醒：{kind, label, say, repeat, weekdays, month_day, time, date, hours, minutes, ...}。"""
        try:
            body = await request.json()
            assert isinstance(body, dict)
        except Exception:
            return web.json_response({'ok': False, 'error': '要 JSON'}, status=400)
        kind = str(body.get('kind') or 'alarm').strip()
        rule = str(body.get('repeat') or '').strip() or None
        repeat = rule and {'type': rule, 'days': body.get('weekdays'), 'day': body.get('month_day')}
        when = {k: body[k] for k in ('hours', 'minutes', 'seconds', 'time', 'date', 'days_from_today')
                if body.get(k) is not None and body.get(k) != ''}
        try:
            item = await client.create_alarm(kind=kind, label=str(body.get('label') or '').strip()[:60],
                                             say=str(body.get('say') or '').strip()[:200], repeat=repeat, **when)
        except (ValueError, TypeError, OverflowError) as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        return web.json_response({'ok': True, 'item': item})

    async def alarm_delete(request):
        body = await request.json()
        try:
            item = await client.delete_alarm(int(body.get('id')))
        except (TypeError, ValueError):
            return web.json_response({'ok': False, 'error': 'id must be a number'}, status=400)
        return web.json_response({'ok': bool(item), **({} if item else {'error': '这一条已经没有了'})})

    async def alarm_snooze(_request):
        found = await client.snooze_alarm()
        return web.json_response({'ok': bool(found), **({} if found else {'error': '没有刚响过的闹钟'})})

    async def alarm_stop(_request):
        return web.json_response({'ok': await client.stop_alarm()})

    async def alarm_missed_clear(_request):
        client.clear_missed()
        return web.json_response({'ok': True})

    async def clear_history(request):
        body = await request.json()
        return web.json_response(await client.clear_history(bool(body.get('memory_only'))))

    async def bluetooth(request):
        body = await request.json()
        args = {k: body[k] for k in ('enabled', 'window', 'remove', 'disconnect') if k in body}
        ok = await client.bluetooth(**args)
        return web.json_response({'ok': bool(ok), **({} if ok else {'error': '蓝牙没有响应'})})

    async def remote_mic(request):
        """遥控器无线麦（remote_mic.py）：GET 看现在的样子；POST {action, on, id, profile}。"""
        if request.method == 'GET':
            return web.json_response(client.remote_mic.view())
        body = await request.json()
        try:
            view = await client.remote_mic.control(str(body.get('action') or ''), on=body.get('on'), id=body.get('id'),
                                                   profile_=body.get('profile') if isinstance(body.get('profile'), dict) else None)
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)})
        return web.json_response({'ok': True, 'remote': view})

    # ---- Mijia (thinksmart_client/mijia) ----

    async def mijia_view(_request):
        return web.json_response(client.mijia.view())

    async def mijia_login(request):
        body = await request.json()
        await client.mijia.login_start(body.get('region') or 'cn')
        return web.json_response({'ok': True})

    async def mijia_login_cancel(_request):
        await client.mijia.login_cancel()
        client.mijia._changed()
        return web.json_response({'ok': True})

    async def mijia_logout(_request):
        await client.mijia.logout()
        return web.json_response({'ok': True})

    async def mijia_home(request):
        body = await request.json()
        bg.spawn(client.mijia.set_home(str(body.get('id') or '')))
        return web.json_response({'ok': True})

    async def mijia_visible(request):
        body = await request.json()
        await client.mijia.set_visible(bool(body.get('visible')), None if 'home' not in body else bool(body.get('home')))
        return web.json_response({'ok': True})

    async def mijia_favorite(request):
        body = await request.json()
        try:
            favs = client.mijia.set_favorite(str(body.get('id') or ''), bool(body.get('on')))
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        return web.json_response({'ok': True, 'favorites': favs})

    async def mijia_refresh(_request):
        bg.spawn(client.mijia.reload())
        return web.json_response({'ok': True})

    async def mijia_control(request):
        body = await request.json()
        r = await client.mijia.control(str(body.get('id') or ''), str(body.get('op') or ''), body.get('value'),
                                       confirm=bool(body.get('confirm')), by_voice=False)
        return web.json_response({'ok': r['ok'], 'need_confirm': r.get('need_confirm', False),
                                  **({} if r['ok'] or r.get('need_confirm') else {'error': r['text']}),
                                  'text': r['text']})

    # 工作台和蓝牙灯（设计画布第 38 块）：经网关的 /kiosk/integrations、/kiosk/smarthub、/kiosk/deskhub
    async def integrations_get(request):
        fresh = request.query.get('fresh') == '1'
        data = await client.refresh_integrations(fresh) if fresh or client.integrations is None else client.integrations
        return web.json_response({'ok': data is not None, 'integrations': data,
                                  **({} if data is not None else {'error': '连不上小麦网关'})})

    async def integrations_visible(request):
        body = await request.json()
        return web.json_response({'ok': True, **await client.set_integrations_visible(body.get('visible'))})

    async def _hub_call(fn, *args):
        try:
            r = await fn(*args)
        except Exception as e:
            log.info('integration action: %s', e)
            return web.json_response({'ok': False, 'error': '连不上小麦网关'})
        r = r if isinstance(r, dict) else {'ok': False, 'error': '网关回的不对'}
        return web.json_response(r)

    async def integrations_plugin(request):
        body = await request.json()
        name, on = str(body.get('name') or ''), body.get('on')
        if name not in ('smart_hub', 'rack_status', 'repo_status', 'desk_hub') or not isinstance(on, bool):
            return web.json_response({'ok': False, 'error': '参数不对'}, status=400)
        return await _hub_call(client.set_plugin, name, on)

    async def hass_get(request):
        """家居里的 Home Assistant（设计画布第 84 块）：网关读好的区域和每块；?fresh=1 不用网关的 3 秒缓存。"""
        try:
            return web.json_response(await client.hass_view(request.query.get('fresh') == '1'))
        except Exception as e:  # noqa: BLE001
            return web.json_response({'ok': False, 'error': f'连不上小麦网关：{type(e).__name__}'})

    async def hass_control(request):
        body = await request.json()
        try:
            r = await client.hass_control(str(body.get('entity') or ''), str(body.get('op') or ''), body.get('value'))
        except Exception as e:  # noqa: BLE001
            r = {'ok': False, 'error': f'连不上小麦网关：{type(e).__name__}'}
        return web.json_response(r)

    async def smarthub_act(request):
        body = await request.json()
        return await _hub_call(client.smarthub_act, str(body.get('id') or ''), str(body.get('action') or ''), body.get('value'))

    async def desk_command(request):
        body = await request.json()
        return await _hub_call(client.desk_command, str(body.get('op') or ''), str(body.get('id') or ''))

    async def billing(_request):
        """The hub's model spending (today, this month, total, quota) for the settings page."""
        try:
            data = await client._hub_http('/kiosk/billing')
        except Exception:
            return web.json_response({'ok': False, 'error': '连不上小麦网关'})
        return web.json_response(data if isinstance(data, dict) else {'ok': False})

    async def rotation_set(request):
        body = await request.json()
        try:
            view = await client.rotation.set(value=body.get('value'), auto=body.get('auto'))
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        return web.json_response({'ok': True, 'rotation': view})

    async def wake_call(fn, *args):
        try:
            return web.json_response({'ok': True, **(await fn(*args) or {})})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)})

    async def wake_record_start(_request):
        return await wake_call(client.wake_record_start)

    async def wake_record_stop(_request):
        async def stop():
            return {'heard': await client.wake_record_stop()}
        return await wake_call(stop)

    async def wake_add(request):
        body = await request.json()

        async def add():
            view, warning = await client.add_wake_word(str(body.get('label') or ''), body.get('picks'))
            return {'wake_words': view, 'warning': warning}
        return await wake_call(add)

    async def wake_remove(request):
        body = await request.json()

        async def remove():
            return {'wake_words': await client.remove_wake_word(str(body.get('label') or ''))}
        return await wake_call(remove)

    async def wake_reset(_request):
        async def reset():
            return {'wake_words': await client.reset_wake_words()}
        return await wake_call(reset)

    # ---- 照片轮播：设备上别的程序把缩好的照片发过来（photos.py，上游 PR #3） ----
    async def read_part(part, limit):
        buf = bytearray()
        while True:
            chunk = await part.read_chunk(64 * 1024)
            if not chunk:
                return bytes(buf)
            buf += chunk
            if len(buf) > limit:
                raise ValueError(f'a part is over {limit} bytes')

    async def photos_show(request):
        """multipart/form-data: image (repeated, in order; JPEG/PNG/WebP already sized for the screen),
        title, interval_seconds, minutes. Replaces the open show. 127.0.0.1 only, like the whole page."""
        if client.slides is None:
            return web.json_response({'ok': False, 'error': 'slideshows are not available'}, status=503)
        try:
            reader = await request.multipart()
        except (AssertionError, ValueError, KeyError):
            return web.json_response({'ok': False, 'error': 'send multipart/form-data'}, status=400)
        upload = client.slides.begin()
        fields = {}
        try:
            while True:
                part = await reader.next()
                if part is None:
                    break
                name = getattr(part, 'name', None)   # a nested multipart has none
                if name == 'image':
                    upload.add(await read_part(part, photos.MAX_IMAGE_BYTES))
                elif name in ('title', 'interval_seconds', 'minutes'):
                    fields[name] = (await read_part(part, 1024)).decode('utf-8', 'replace')
                else:
                    await part.release()
            show = upload.commit(**fields)
        except ValueError as e:
            upload.abort()
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        except BaseException:
            upload.abort()
            raise
        client.show_photos(show)
        return web.json_response({'ok': True, 'photos': show.view()})

    async def photos_close(_request):
        return web.json_response({'ok': True, 'closed': await client.close_photos()})

    async def photos_get(_request):
        return web.json_response({'photos': client.slides_view()})

    async def slide_file(request):
        found = client.slides.file(request.match_info['show'], request.match_info['n']) if client.slides else None
        if found is None:
            raise web.HTTPNotFound()
        path, content_type = found
        # a show's id is never reused: its images can be cached for as long as it may be open
        return web.FileResponse(path, headers={'Content-Type': content_type,
                                               'Cache-Control': f'private, max-age={photos.MINUTES_RANGE[1] * 60}'})

    async def health(_request):
        return web.json_response({'version': __version__, **client.health()})

    async def power_off(request):
        if request.content_type != 'application/json' or request.headers.get('Origin') not in (
                None, f'{request.scheme}://{request.host}'):
            raise web.HTTPForbidden()
        return web.json_response(await client.power_off(reboot=request.path == '/api/reboot'))

    async def network(_request):
        return web.json_response({'ip': local_ip(), 'admin': getattr(client, 'hub_admin', None)})

    async def update_check(_request):
        return web.json_response(client.update_request('check'))

    async def update_install(request):
        body = await request.json()
        result = client.update_request('install', str(body.get('version') or ''), str(body.get('system') or ''))
        return web.json_response(result, status=200 if result['ok'] else 409)

    watchers = []   # keeps the task referenced

    async def watch_updates(_app):
        watchers.append(asyncio.create_task(update.watch(client.events.publish)))
        watchers.append(asyncio.create_task(kiosk_watch.watch(client.events)))   # 屏幕页面卡住时让 kiosk 重新打开

    app.on_startup.append(watch_updates)
    app.router.add_get('/', index)
    app.router.add_get('/v2', index)
    app.router.add_get('/v1', index_v1)
    app.router.add_get('/events', events)
    app.router.add_post('/api/wake', action(lambda: client.wake('button')))
    app.router.add_post('/api/end', action(client.end))
    app.router.add_post('/api/abort', action(client.abort))
    app.router.add_post('/api/ptt/start', action(client.ptt_start))
    app.router.add_post('/api/ptt/stop', action(client.ptt_stop))
    app.router.add_post('/api/model', model)
    app.router.add_post('/api/text', text)

    async def page_log(request):
        """屏幕页面的脚本错误（index.html 开头的上报）、第一次显示出来的内容和点按快慢：写进日志，每分钟最多 20 条。"""
        now = time.monotonic()
        recent = [t for t in page_log.times if now - t < 60]
        page_log.times = recent
        if len(recent) < 20:
            page_log.times.append(now)
            try:
                body = (await request.text())[:2000]
            except Exception:  # noqa: BLE001
                body = '?'
            if body.startswith('{"kind":"rendered"'):
                log.info('page shown: %s', body)
            elif body.startswith('{"kind":"taps"'):   # 点按要多久（app.js 开头）：中位数、90% 分位，毫秒
                log.info('page taps: %s', body)
            else:
                log.warning('page error: %s', body)
        return web.Response(status=204)
    page_log.times = []
    app.router.add_post('/api/page-log', page_log)

    screens = page_state_routes(app, client)
    app.router.add_post('/api/photos', photos_show)
    app.router.add_post('/api/photos/close', photos_close)
    app.router.add_get('/api/photos', photos_get)
    app.router.add_get('/photos/{show}/{n}', slide_file)
    app.router.add_post('/api/sleep', sleep_setting)
    app.router.add_post('/api/brightness', brightness)
    app.router.add_post('/api/screen-off', screen_off)
    app.router.add_post('/api/screen-black', screen_black)
    app.router.add_post('/api/update/auto', auto_update_set)
    app.router.add_get('/api/services', services_view)
    app.router.add_get('/api/media/lyrics/{id}', media_lyrics)
    app.router.add_get('/api/net-cfg', net_cfg)
    app.router.add_post('/api/net-cfg', net_cfg)
    app.router.add_get('/api/timezone', timezone)
    app.router.add_post('/api/timezone', timezone)
    app.router.add_get('/api/screen-light', screen_light)
    app.router.add_post('/api/hub-node', hub_node_switch)
    app.router.add_post('/api/work', work_settings)
    app.router.add_post('/api/quiet', quiet_set)
    app.router.add_post('/api/integrations/repo', repo_command)
    app.router.add_post('/api/volume', volume)
    app.router.add_post('/api/alarm-volume', alarm_volume)
    app.router.add_post('/api/alarm-tone', alarm_tone)
    app.router.add_get('/api/alarms', alarms_list)
    app.router.add_post('/api/alarms/create', alarm_create)
    app.router.add_post('/api/alarms/delete', alarm_delete)
    app.router.add_post('/api/alarms/snooze', alarm_snooze)
    app.router.add_post('/api/alarms/stop', alarm_stop)
    app.router.add_post('/api/alarms/missed/clear', alarm_missed_clear)
    app.router.add_post('/api/reports/play', action(client.play_reports))
    app.router.add_post('/api/history/clear', clear_history)
    app.router.add_post('/api/bluetooth', bluetooth)
    app.router.add_get('/api/remote-mic', remote_mic)
    app.router.add_post('/api/remote-mic', remote_mic)
    app.router.add_get('/api/mijia', mijia_view)
    app.router.add_post('/api/mijia/favorite', mijia_favorite)
    app.router.add_post('/api/mijia/login/start', mijia_login)
    app.router.add_post('/api/mijia/login/cancel', mijia_login_cancel)
    app.router.add_post('/api/mijia/logout', mijia_logout)
    app.router.add_post('/api/mijia/home', mijia_home)
    app.router.add_post('/api/mijia/visible', mijia_visible)
    app.router.add_post('/api/mijia/refresh', mijia_refresh)
    app.router.add_post('/api/mijia/control', mijia_control)
    app.router.add_get('/api/billing', billing)
    app.router.add_get('/api/integrations', integrations_get)
    app.router.add_post('/api/integrations/visible', integrations_visible)
    app.router.add_post('/api/integrations/smarthub', smarthub_act)
    app.router.add_get('/api/hass', hass_get)
    app.router.add_post('/api/hass/control', hass_control)
    app.router.add_post('/api/integrations/plugin', integrations_plugin)
    app.router.add_post('/api/integrations/desk', desk_command)
    app.router.add_post('/api/rotation', rotation_set)
    app.router.add_post('/api/wake-words/record/start', wake_record_start)
    app.router.add_post('/api/wake-words/record/stop', wake_record_stop)
    app.router.add_post('/api/wake-words/add', wake_add)
    app.router.add_post('/api/wake-words/remove', wake_remove)
    app.router.add_post('/api/wake-words/reset', wake_reset)

    async def broadcast_set(request):
        body = await request.json()
        if body.get('test'):
            bg.spawn(client.play_broadcast(body['test'] if isinstance(body['test'], str) else None))
            return web.json_response({'ok': True})

        async def change():
            keys = ('add', 'update', 'delete', 'all', 'shift', 'time', 'days', 'on', 'what', 'say')
            return {'broadcast': await client.set_broadcast(**{k: body[k] for k in keys if k in body})}
        return await wake_call(change)

    async def home_record_start(_request):
        return await wake_call(client.home_record_start)

    async def home_record_stop(_request):
        return await wake_call(client.home_record_stop)

    async def home_set(request):
        body = await request.json()

        async def change():
            if body.get('text'):   # typed or picked: look it up first
                return await client.find_place(str(body['text']))
            return {'broadcast': await client.set_home(None if body.get('clear') else body.get('place'))}
        return await wake_call(change)

    async def photo_start(request):
        body = await request.json() if request.can_read_body else {}
        return await wake_call(client.photo_start, str(body.get('question') or ''))

    async def photo_cancel(_request):
        await client.photo_cancel()
        return web.json_response({'ok': True})

    async def photo_file(request):
        name = request.match_info['name']
        path = PHOTOS / name
        if not re.fullmatch(r'[0-9A-Za-z_-]+\.jpg', name) or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={'Cache-Control': 'max-age=86400'})

    async def looks_set(request):
        body = await request.json()

        async def change():
            if body.get('delete'):
                return {'looks': await client.delete_avatar(str(body['delete']))}
            keys = ('theme', 'avatar', 'blocks', 'move', 'toggle', 'layout', 'dash_default', 'dash_move', 'dash_toggle')
            return {'looks': await client.set_looks(**{k: body[k] for k in keys if k in body})}
        return await wake_call(change)

    async def avatar_file(request):
        name = request.match_info['name']
        path = looks.PHOTO_DIR / name
        if not re.fullmatch(r'[0-9A-Za-z_-]{1,40}\.png', name) or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={'Cache-Control': 'max-age=31536000'})

    async def avatar_pack(_request):
        """形象库的全部款式（设计画布第 41 块）。"""
        return web.json_response(looks.pack_view())

    async def avatar_pack_file(request):
        name = request.match_info['name']
        path = looks.PACK_DIR / 'img' / name
        if not looks.PACK_FILE.match(name) or '..' in name or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={'Cache-Control': 'max-age=31536000', 'Content-Type': 'image/webp'})

    async def avatar_pose_file(request):
        name = request.match_info['name']
        path = looks.POSE_DIR / name
        if not re.fullmatch(r'[0-9A-Za-z_-]{1,40}-[1-9]\.png', name) or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={'Cache-Control': 'max-age=31536000'})

    # ---- 性能页（perf.py，设计画布第 30 块）：页面打开时每 2 秒取一次 ----
    async def perf_get(_request):
        data = await asyncio.get_running_loop().run_in_executor(None, client.perf.sample)
        return web.json_response(data)

    # ---- 机身摄像头（camera.py，设计画布第 27 块）----
    async def camera_preview(request):
        """实时画面：multipart/x-mixed-replace 的 JPEG（页面上 <img> 直接显示），摄像头只在有人看时开。"""
        if not camera.available():
            raise web.HTTPNotFound()
        resp = web.StreamResponse(headers={'Content-Type': 'multipart/x-mixed-replace; boundary=frame',
                                           'Cache-Control': 'no-store'})
        await resp.prepare(request)
        frames = client.camera.frames()
        try:
            async for jpeg in frames:
                await resp.write(b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: '
                                 + str(len(jpeg)).encode() + b'\r\n\r\n' + jpeg + b'\r\n')
        except (ConnectionResetError, asyncio.CancelledError, asyncio.TimeoutError):
            pass
        finally:
            # 页面断开时生成器停在 yield 上：不主动关，它的 finally（放开摄像头）就不会跑，
            # ffmpeg 一直开着（2026-11-10 实测占了 3 个多核几个小时）
            await frames.aclose()
        return resp

    async def call_post(request):
        """视频对讲（设计画布第 51 块）：{"action": accept|decline|hangup|mute|camera|auto_answer, "value"}。"""
        body = await request.json()
        try:
            return web.json_response({'ok': True, 'intercom': await client.call_action(body.get('action'), body.get('value'))})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)})
        except Exception as e:
            log.exception('call action')
            return web.json_response({'ok': False, 'error': f'没接通（{type(e).__name__}）'})

    async def listen_set(request):
        """说完以后怎么听（设计画布第 52 块）：{"follow_up": question|always|never, "seconds": 5|10|20, "lock": bool}。"""
        body = await request.json()
        try:
            return web.json_response({'ok': True, 'listen': client.set_listen(
                body.get('follow_up'), body.get('seconds'), body.get('lock') if isinstance(body.get('lock'), bool) else None)})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)})

    async def call_info(_request):
        return web.json_response(await client.call_info())

    async def call_video(request):
        """通话画面：对方（remote）或自己的小窗（self），和摄像头预览一样的 multipart JPEG。"""
        which = request.match_info['which']
        if which not in ('remote', 'self'):
            raise web.HTTPNotFound()
        resp = web.StreamResponse(headers={'Content-Type': 'multipart/x-mixed-replace; boundary=frame',
                                           'Cache-Control': 'no-store'})
        await resp.prepare(request)
        frames = client.intercom.frames(which)
        try:
            async for jpeg in frames:
                await resp.write(b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: '
                                 + str(len(jpeg)).encode() + b'\r\n\r\n' + jpeg + b'\r\n')
        except (ConnectionResetError, asyncio.CancelledError, asyncio.TimeoutError):
            pass
        finally:
            await frames.aclose()
        return resp

    async def camera_shoot(_request):
        try:
            return web.json_response({'ok': True, **await client.camera_shoot()})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)

    async def learn(request):
        body = await request.json()
        try:
            return web.json_response({'ok': True, **await client.learn(str(body.get('kind') or ''))})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)})

    async def voice_get(_request):
        try:
            return web.json_response(await client.voice_view())
        except Exception as e:
            return web.json_response({'ok': False, 'error': f'连不上小麦网关（{type(e).__name__}）'})

    async def voice_clone(request):
        """复刻我的声音（设计画布第 50 块）：{"action": "start" | "stop" | "upload" | "cancel", "name"}。"""
        body = await request.json()
        action = body.get('action')
        try:
            if action == 'start':
                await client.clone_record_start()
                return web.json_response({'ok': True, 'seconds': client.CLONE_SECONDS, 'passage': client.CLONE_PASSAGE})
            if action == 'stop':
                return web.json_response({'ok': True, **client.clone_record_stop()})
            if action == 'upload':
                return web.json_response({'ok': True, 'clone': await client.clone_upload(str(body.get('name') or '').strip())})
            if action == 'cancel':
                if client.wake_rec is not None:
                    client._record_audio()
                client.clone_audio = None
                return web.json_response({'ok': True})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)})
        return web.json_response({'ok': False, 'error': '不认识的操作'})

    async def voice_set(request):
        body = await request.json()
        try:
            return web.json_response(await client.set_voice(body.get('voice')))
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)})
        except Exception as e:
            return web.json_response({'ok': False, 'error': f'连不上小麦网关（{type(e).__name__}）'})

    async def camera_done(_request):
        try:
            return web.json_response({'ok': True, **await client.camera_done()})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)})

    async def camera_phone(_request):
        return web.json_response({'ok': True, **await client.camera_to_phone()})

    async def avatar_start(_request):
        return await wake_call(client.avatar_start)

    async def avatar_style(request):
        body = await request.json()
        return await wake_call(client.avatar_style, body.get('style'))

    async def avatar_use(_request):
        return await wake_call(client.avatar_use)

    app.router.add_post('/api/avatar/start', avatar_start)
    app.router.add_post('/api/avatar/style', avatar_style)
    app.router.add_post('/api/avatar/use', avatar_use)
    async def kids_set(request):
        body = await request.json()

        async def change():
            keys = ('enabled', 'age', 'daily_minutes', 'bedtime', 'voice', 'bedtime_shift', 'minutes_step')
            return {'kids': await client.set_kids(**{k: body[k] for k in keys if k in body})}
        return await wake_call(change)

    async def cook_start(request):
        body = await request.json() if request.can_read_body else {}
        return await wake_call(client.cook_start, body.get('card'))

    async def cook_go(request):
        body = await request.json()
        return await wake_call(client.cook_go, body.get('by', 0), body.get('to'))

    async def cook_stop(_request):
        return await wake_call(client.cook_stop)

    async def cook_timer(_request):
        return await wake_call(client.cook_timer)

    async def weather_get(request):
        """天气详情页（设计画布第 47 块）：?city= 空是家。带上这台设备的城市列表。"""
        data = await client.weather_detail(request.query.get('city', ''))
        return web.json_response({**data, 'cities': client.weather_cities(), 'home': (client.home or {}).get('name')})

    async def weather_cities(request):
        body = await request.json()
        try:
            return web.json_response({'ok': True, 'cities': await client.weather_city(add=body.get('add'), remove=body.get('remove'))})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e), 'cities': client.weather_cities()})

    async def focus_set(request):
        """专注计时（设计画布第 47 块）：{"action": start|break|pause|resume|stop, "minutes", "sounds", "study"}。"""
        body = await request.json()
        sounds = body.get('sounds')
        with_study = body.get('study') if isinstance(body.get('study'), bool) else None
        return web.json_response({'ok': True, 'focus': await client.focus_action(body.get('action'), body.get('minutes'),
                                                                                 sounds if isinstance(sounds, list) else None,
                                                                                 with_study=with_study),
                                  'study': client.study_view()})

    async def airplay_get(request):
        return web.json_response({'ok': True, 'airplay': client.airplay.view()})

    async def airplay_post(request):
        """AirPlay（设计画布第 49 块）：{"install": true} 装 shairport-sync；{"enabled"}、{"name"}；{"control": pause|resume|playpause|next|prev}
        遥控手机；屏幕镜像：{"mirror_install": true} 装它要的软件包、{"mirror": bool} 开关、{"mirror_stop": true} 停止投屏。
        装要一两分钟：先回、装完发 airplay 事件。"""
        body = await request.json()
        if body.get('install'):
            async def install():
                try:
                    await client.airplay_set(install=True, enabled=True)
                except ValueError:
                    pass                      # the error is in the view the page gets
            bg.spawn(install(), name='airplay-install')
            return web.json_response({'ok': True, 'airplay': {**client.airplay.view(), 'installing': True}})
        if body.get('mirror_install'):            # 屏幕镜像要的软件包（约 300 MB）：先回，装完发 airplay 事件
            async def mirror_install():
                try:
                    await client.airplay_set(mirror_install=True)
                except ValueError:
                    pass
            bg.spawn(mirror_install(), name='mirror-install')
            view = client.airplay.view()
            return web.json_response({'ok': True, 'airplay': {**view, 'mirror': {**view['mirror'], 'installing': True}}})
        if body.get('mirror_stop'):               # 「停止投屏」：手机那边断开
            return web.json_response({'ok': client.airplay.mirror.end_session(), 'airplay': client.airplay.view()})
        if body.get('control') in ('pause', 'resume', 'playpause', 'next', 'prev'):   # 在设备上遥控手机（上游 issue #4）
            ok = await client.airplay.control(body['control'])
            return web.json_response({'ok': ok, 'airplay': client.airplay.view(), **({} if ok else {'error': '手机没响应'})})
        try:
            view = await client.airplay_set(enabled=body.get('enabled') if isinstance(body.get('enabled'), bool) else None,
                                            name=body.get('name') if isinstance(body.get('name'), str) else None,
                                            mirror=body.get('mirror') if isinstance(body.get('mirror'), bool) else None)
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)})
        return web.json_response({'ok': True, 'airplay': view})

    async def study_get(request):
        """学习陪伴（设计画布第 48 块）：?date=YYYY-MM-DD 那天的记录（默认今天），加上现在的开关和设置。"""
        date = request.query.get('date') or time.strftime('%Y-%m-%d')
        return web.json_response({'ok': True, 'study': client.study_view(), 'date': date,
                                  'day': client.study.day(date), 'days': client.study.days()[:14]})

    async def study_set(request):
        """{"enabled": bool} 开关；{"interval", "auto_off", "issues"} 改设置。"""
        body = await request.json()
        settings = {k: body[k] for k in ('interval', 'auto_off', 'issues') if k in body} or None
        try:
            view = await client.study_control(body.get('enabled') if isinstance(body.get('enabled'), bool) else None, settings)
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)})
        return web.json_response({'ok': True, 'study': view})

    async def usb_get(_request):
        """USB 接口（设计画布第 46 块）：设置 › 系统 打开时每 3 秒问一次（U 盘插上要一两秒才挂好）。"""
        return web.json_response(await client.usb.refresh())

    async def usb_set(request):
        """{"mode": "host"|"device"} 切换；{"import": "<挂载路径>"} 把 U 盘照片导进相册。"""
        body = await request.json()
        try:
            if body.get('import'):
                n = await client.usb.import_photos(str(body['import']))
                return web.json_response({'ok': True, 'imported': n, 'usb': client.usb.view()})
            return web.json_response({'ok': True, 'usb': await client.usb.set_mode(str(body.get('mode')))})
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e), 'usb': client.usb.view()})

    async def gentle_set(request):
        """温柔叫醒（设计画布第 46 块）：{"stop": true} 碰了屏幕；否则 enabled / minutes / birds。"""
        body = await request.json()
        if body.get('stop'):
            return web.json_response({'ok': True, 'gentle': await client.gentle_stop()})
        keys = ('enabled', 'minutes', 'birds')
        return web.json_response({'ok': True, 'gentle': client.set_gentle(**{k: body[k] for k in keys if k in body})})

    async def near_watch(request):
        """待机页开着、选了「有人走近时」去哪页：{"on": true} 让接近传感器亮屏时也看着（系统层 0.2.30 起）。"""
        try:
            on = (await request.json()).get('on') is True
        except Exception:
            on = False
        client.screen.watch_near(on)
        return web.json_response({'ok': True, 'watch': on})

    async def standby_set(request):
        body = await request.json()

        async def change():
            if body.get('delete'):
                return {'standby': await client.album_delete(str(body['delete']))}
            keys = ('enabled', 'minutes', 'album', 'source', 'albums', 'style', 'interval', 'order', 'night', 'near')
            return {'standby': await client.set_standby(**{k: body[k] for k in keys if k in body})}
        return await wake_call(change)

    async def door_post(request):
        """{"action": "close" | "more" | "show"}：门口来人的按钮（设计画布第 86 块）。"""
        body = await request.json()
        try:
            door = await client.door_action(str(body.get('action') or ''))
        except ValueError as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=400)
        return web.json_response({'ok': True, 'door': door})

    async def door_camera(_request):
        """门口摄像头的一张快照：页面每秒换一次（弹着的时候才拉）。"""
        if not (client.door and client.door.view()):
            return web.Response(status=404)
        try:
            body = await client.door.camera()
        except Exception as e:
            return web.json_response({'ok': False, 'error': str(e)}, status=502)
        return web.Response(body=body, content_type='image/jpeg', headers={'Cache-Control': 'no-store'})

    async def album_start(_request):
        return await wake_call(client.album_start)

    async def album_hub_file(request):
        """网关家庭相册缓存在设备上的照片（设计画布第 66 块）。"""
        path = client.hub_album.path(request.match_info['name'])
        if not path:
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={'Cache-Control': 'max-age=31536000'})

    async def album_now(request):
        """{"id"}：待机页正在放哪张（「这张是哪年的」「别放这张了」用）；不是网关相册的给 null。"""
        body = await request.json()
        client.album_now_set(body.get('id'))
        return web.json_response({'ok': True})

    async def album_file(request):
        name = request.match_info['name']
        path = ALBUM / name
        if not re.fullmatch(r'[0-9A-Za-z_-]{1,60}\.jpg', name) or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={'Cache-Control': 'max-age=31536000'})

    async def daily_set(request):
        body = await request.json()
        kind = request.match_info['kind']

        async def change():
            if kind == 'scenes':
                return {'scenes': await client.delete_scene(str(body.get('delete') or ''))}
            if kind == 'notes':
                if body.get('read'):
                    return await client.note_read(str(body['read']))
                return {'notes': await client.note_done(str(body.get('done') or ''))}
            if kind == 'lists':
                if body.get('op') == 'refresh':
                    return {'lists': await client.refresh_lists()}
                extra = {k: body[k] for k in ('scope', 'new_name', 'text', 'due', 'time', 'repeat', 'remind') if k in body}
                return {'lists': await client.list_change(body.get('op'), body.get('name'), body.get('items') or [], body.get('done'), **extra)}
            if kind == 'music':           # 屏幕上的音乐按钮（设计画布第 58 块）
                minutes = body.get('minutes')
                if body.get('action') == 'video':     # 网页里的 <video> 报放到哪、放完了（设计画布第 60 块）
                    client.video_event(str(body.get('event') or ''), body.get('at'), body.get('duration'))
                    return {}
                r = await client.music_control(body.get('action') or 'play', body.get('query') or None, body.get('tag') or None,
                                               body.get('mode') or None,
                                               minutes if isinstance(minutes, (int, float)) and minutes > 0 else None,
                                               body.get('section') or None, body.get('lesson') or None)
                if r.get('success') is False:
                    raise ValueError(r.get('reason') or '放不了')
                return {'media': client.media_view()}
            if body.get('stop'):
                return {'media': await client.media_stop()}
            await client.media_play(body.get('kind'), body.get('name'), body.get('minutes'))
            return {'media': client.media_view()}
        return await wake_call(change)

    async def proactive_set(request):
        body = await request.json()
        kind = request.match_info['kind']

        async def change():
            if kind == 'tasks':
                return {'tasks': await client.task_delete(str(body.get('delete') or ''))}
            if kind == 'alerts':
                if body.get('clear'):
                    return {'alerts': await client.clear_alert()}
                return {'alerts': await client.set_alerts(**{k: body[k] for k in ('leak', 'door_night', 'rack') if k in body})}
            return {'translate': await client.set_translate(body.get('enabled'), body.get('a'), body.get('b'))}
        return await wake_call(change)

    async def voices(request):
        body = await request.json() if request.can_read_body else {}
        act = request.match_info['act']

        async def run():
            if act == 'list':
                return {'voices': await client.voices_view()}
            if act == 'start':
                return await client.voice_record_start()
            if act == 'name':
                return await client.voice_name_stop()
            if act == 'sample':
                return await client.voice_sample_stop(str(body.get('name') or ''), bool(body.get('child')))
            return {'voices': await client.voice_remove(str(body.get('name') or ''))}
        return await wake_call(run)

    app.router.add_post('/api/voices/{act}', voices)
    app.router.add_post('/api/proactive/{kind}', proactive_set)
    async def music_cover(request):
        """专辑封面：从网关中转（/kiosk/media/cover/<id>），设备上缓存一天。"""
        sid = request.match_info['id']
        if not re.fullmatch(r'[a-z]\.[\w\-=./]{0,400}', sid):
            raise web.HTTPNotFound()
        url = f"{client.cfg['hub_http']}/kiosk/media/cover/{urllib.parse.quote(sid, safe='')}?size=300"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
                async with s.get(url) as r:
                    if r.status != 200 or not r.content_type.startswith('image/'):
                        raise web.HTTPNotFound()
                    body = await r.read()
                    ctype = r.content_type
        except aiohttp.ClientError:
            raise web.HTTPNotFound()
        return web.Response(body=body, content_type=ctype, headers={'Cache-Control': 'max-age=86400'})

    app.router.add_get('/api/music/cover/{id}', music_cover)
    app.router.add_post('/api/daily/{kind}', daily_set)
    app.router.add_post('/api/cook/start', cook_start)
    app.router.add_post('/api/cook/go', cook_go)
    app.router.add_post('/api/cook/stop', cook_stop)
    app.router.add_post('/api/cook/timer', cook_timer)
    app.router.add_post('/api/standby', standby_set)
    app.router.add_post('/api/near-watch', near_watch)
    app.router.add_post('/api/gentle', gentle_set)
    app.router.add_get('/api/usb', usb_get)
    app.router.add_post('/api/focus', focus_set)
    app.router.add_get('/api/study', study_get)
    app.router.add_get('/api/airplay', airplay_get)
    app.router.add_post('/api/call', call_post)
    app.router.add_post('/api/listen', listen_set)
    app.router.add_get('/api/call/info', call_info)
    app.router.add_get('/api/call/video/{which}', call_video)
    app.router.add_post('/api/airplay', airplay_post)
    app.router.add_post('/api/door', door_post)
    app.router.add_get('/api/door/camera', door_camera)
    app.router.add_post('/api/study', study_set)
    app.router.add_get('/api/weather', weather_get)
    app.router.add_post('/api/weather/cities', weather_cities)
    app.router.add_post('/api/usb', usb_set)
    app.router.add_post('/api/album/start', album_start)
    app.router.add_get('/api/album/hub/{name}', album_hub_file)
    app.router.add_post('/api/album/now', album_now)
    app.router.add_get('/api/album/{name}', album_file)
    app.router.add_post('/api/kids', kids_set)
    app.router.add_post('/api/looks', looks_set)
    app.router.add_get('/api/avatars/{name}', avatar_file)
    app.router.add_get('/api/avatar-pack', avatar_pack)
    app.router.add_get('/api/avatar-pack/img/{name}', avatar_pack_file)
    app.router.add_get('/api/camera/preview', camera_preview)
    app.router.add_get('/api/perf', perf_get)
    app.router.add_post('/api/camera/shoot', camera_shoot)
    app.router.add_post('/api/camera/phone', camera_phone)
    app.router.add_post('/api/camera/done', camera_done)
    app.router.add_post('/api/learn', learn)
    app.router.add_get('/api/voice', voice_get)
    app.router.add_post('/api/voice', voice_set)
    app.router.add_post('/api/voice/clone', voice_clone)
    app.router.add_get('/api/avatars/poses/{name}', avatar_pose_file)
    app.router.add_post('/api/photo', photo_start)
    app.router.add_post('/api/photo/cancel', photo_cancel)
    app.router.add_get('/api/photos/{name}', photo_file)
    app.router.add_post('/api/broadcast', broadcast_set)
    app.router.add_post('/api/home/record/start', home_record_start)
    app.router.add_post('/api/home/record/stop', home_record_stop)
    app.router.add_post('/api/home', home_set)
    app.router.add_get('/api/health', health)
    app.router.add_get('/api/network', network)
    app.router.add_post('/api/power-off', power_off)
    app.router.add_post('/api/reboot', power_off)
    app.router.add_post('/api/update/check', update_check)
    app.router.add_post('/api/update/install', update_install)
    # 工具箱（科学计算、英语词典、课程表、汇率、世界时钟、吃药提醒；来自 fubin0478/thinksmart-view）
    toolbox.register(app, client._hub_http)
    app.router.add_get('/study_data.json', lambda _r: web.FileResponse(WEB / 'v2' / 'tools' / 'study_data.json'))
    app.router.add_static('/static/', WEB)

    async def revalidate(request, response):
        # the kiosk keeps a disk cache; without this it goes on running the old app.js/css after
        # an update (heuristic freshness from Last-Modified). no-cache = check the ETag every load.
        if request.path.startswith('/static/') or request.path in PAGE_PATHS:
            response.headers['Cache-Control'] = 'no-store'
            response.headers.popall('ETag', None)
            response.headers.popall('Last-Modified', None)
    app.on_response_prepare.append(revalidate)
    return app
