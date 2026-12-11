"""工具箱的后端：英语词典（有道在线查词、发音）、48 个音标点读、生词本、两个孩子的课程表、汇率换算、
世界时钟（城市和各地天气）、吃药提醒（到点像闹钟一样响，点一下打卡）。

代码来自 fubin0478/thinksmart-view（GPL-3.0，device/home/thinksmart-home.py 的「学习工具箱」那一段和
它用到的几个小函数），接口路径不变（/api/home/...），前端 web/v2/tools/ 原样用它的 study_tools.js。
改动：放进客户端自己的 aiohttp 服务（register(app, client)）；状态存在 ~/.local/share/thinksmart-client/toolbox/；
插件开关都算开着；世界时钟的天气改经网关 /kiosk/weather?ll=（Open-Meteo，不用和风天气的 Key）；
吃药提醒建的闹钟走客户端自己的 /api/alarms。
"""
import asyncio
import collections
import concurrent.futures
import contextlib
import datetime as dt
import functools
import hashlib
import html
import json
import logging
import math
import os
import re
import secrets
import stat
import struct
import threading
import time
import zoneinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp
from aiohttp import web

LOG = logging.getLogger('toolbox')
_IO_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix='toolbox-io')
SHARE = Path(__file__).resolve().parent.parent / 'web' / 'v2' / 'tools'   # ipa/*.mp3
STATE = Path(os.environ.get('TOOLBOX_STATE', os.path.expanduser('~/.local/share/thinksmart-client/toolbox')))
CLIENT_API = os.environ.get('TOOLBOX_CLIENT_URL', 'http://127.0.0.1:8090')
SESSION = web.AppKey('toolbox_session', aiohttp.ClientSession)
_HUB = web.AppKey('toolbox_hub', object)


def _local_tz():
    try:
        return ZoneInfo(Path('/etc/timezone').read_text().strip() or 'Asia/Shanghai')
    except Exception:
        return ZoneInfo('Asia/Shanghai')


LOCAL_TZ = _local_tz()


_ENTITY_TAG = re.compile(r'(?:^|,)\s*(?:W/)?("[\x21\x23-\x7e\x80-\xff]*")\s*(?=,|$)')


def etag_matches(value: str | None, current: str) -> bool:
    """Weak comparison for If-None-Match against the selected representation."""
    if not value or not current:
        return False
    cur = current[2:] if current.startswith('W/') else current
    if value == current or value == cur:
        return True
    value = value.strip()
    if value == '*':
        return True
    return any(tag[1] == cur for tag in _ENTITY_TAG.finditer(value))



def _trim_idle_heap() -> bool:
    """上游在自己的进程里整理内存；这里和语音客户端同一个进程，不去打扰它。"""
    return False


def _read_regular_bytes(path, max_bytes, private=False):
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            raise OSError('not a bounded regular file')
        if private and (st.st_mode & 0o077) != 0 and st.st_uid == os.getuid():
            with contextlib.suppress(OSError):
                os.fchmod(fd, 0o600)
        chunks, rem = [], max_bytes + 1
        while rem > 0:
            b = os.read(fd, min(65536, rem))
            if not b:
                break
            chunks.append(b)
            rem -= len(b)
        raw = b''.join(chunks)
        if len(raw) > max_bytes:
            raise OSError('file too large')
        return raw
    finally:
        os.close(fd)


def _harden_private_dir(d):
    with contextlib.suppress(OSError):
        st = os.lstat(d)
        # 带粘滞位的是公用目录（/tmp）：以 root 跑测试时也不能把它收成 0700（2026-11-25 真发生过）
        if stat.S_ISDIR(st.st_mode) and not st.st_mode & stat.S_ISVTX and (st.st_mode & 0o077) != 0 and st.st_uid == os.getuid():
            os.chmod(d, 0o700)



def _write_private_json(path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _harden_private_dir(path.parent)
    tmp = path.parent / f'.{path.name}.{os.getpid()}.{threading.get_ident()}.tmp'
    created = False
    try:
        if path.is_symlink():
            raise OSError('refusing symlink')
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        created = True
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(json.dumps(obj, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        if path.is_symlink():
            raise OSError('refusing symlink')
        os.replace(tmp, path)
        created = False
    finally:
        if created:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)


def _reg_file_sig(path: Path):
    try:
        st = os.lstat(path)
        if stat.S_ISREG(st.st_mode):
            return (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        pass
    return None


async def _read_bounded(stream, max_bytes: int) -> bytes:
    if hasattr(stream, 'iter_chunked'):
        buf = bytearray()
        async for chunk in stream.iter_chunked(min(65536, max_bytes + 1)):
            buf.extend(chunk)
            if len(buf) > max_bytes:
                break
        return bytes(buf)
    return await stream.read(max_bytes + 1)


async def _get_json(session, url, timeout=2.0, max_bytes=262144, etag_box=None):
    hdrs = {'If-None-Match': etag_box['etag']} if etag_box and etag_box.get('etag') else None
    try:
        async with session.get(url, headers=hdrs, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            if r.status == 304 and etag_box and isinstance(etag_box.get('data'), dict):
                return etag_box['data']
            raw = await _read_bounded(r.content, max_bytes)
            if r.status != 200 or len(raw) > max_bytes:
                if etag_box is not None:
                    etag_box['etag'], etag_box['data'] = '', None
                return None
            data = json.loads(raw.decode('utf-8'))
            if not isinstance(data, dict):
                if etag_box is not None:
                    etag_box['etag'], etag_box['data'] = '', None
                return None
            if etag_box is not None:
                etag_box['etag'] = r.headers.get('ETag') or ''
                etag_box['data'] = data
            return data
    except Exception:
        if etag_box is not None:
            etag_box['etag'], etag_box['data'] = '', None
        return None


async def _post_json(session, url, body, timeout=5.0, headers=None):
    try:
        async with session.post(url, json=body, headers=headers or {}, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            raw = await _read_bounded(r.content, 65536)
            try:
                data = json.loads(raw.decode('utf-8')) if raw and len(raw) <= 65536 else None
            except ValueError:
                data = None
            return r.status, data if isinstance(data, dict) else None
    except Exception:
        return 0, None




def get_config_city():
    return ''


def weather_credentials():
    return '', ''


class _Idle:
    is_playing = False
    is_recording = False


class _Weather:
    """世界时钟里本地那张卡片原来用主页的和风天气：这里没有，本地也按坐标查（见 _wc_wx_pull）。"""
    detail_map = {}

    async def get_detail_with_seq(self, _sess):
        return ({}, 0)


def register(app, hub_http=None):
    """把工具箱的接口挂到客户端的 aiohttp 应用上。hub_http(path) -> dict：问网关（世界时钟的天气）。"""
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    eff_state = STATE
    clip_player = _Idle()
    voice_recorder = _Idle()
    weather = _Weather()
    inbox = None
    bg_tasks = set()

    def _plg_on(pid: str) -> bool:
        return True

    def _plg_off_resp(msg: str):
        return web.json_response({'ok': False, 'error': msg}, status=503, headers={'Cache-Control': 'no-store'})

    def _forget_state():
        pass


    def _etag_of(raw_bytes):
        return f'"{hashlib.blake2b(raw_bytes, digest_size=8).hexdigest()}"'


    async def body_of(request, max_bytes=16384):
        raw = await _read_bounded(request.content, max_bytes)
        if len(raw) > max_bytes:
            raise web.HTTPRequestEntityTooLarge(max_size=max_bytes, actual_size=len(raw))
        try:
            body = json.loads(
                raw.decode('utf-8'),
                parse_constant=lambda _c: (_ for _ in ()).throw(ValueError('non-finite constant')),
            ) if raw else None
        except (ValueError, UnicodeDecodeError):
            raise web.HTTPBadRequest()
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        return body


    def _spawn_bg(coro):
        try:
            t = asyncio.create_task(coro)
        except RuntimeError:
            coro.close()
            return None
        bg_tasks.add(t)
        t.add_done_callback(bg_tasks.discard)
        return t


    alarms_etag_box = {'etag': None, 'data': None}
    alarms_full_etag_box = {'etag': None, 'data': None}
    alarms_memo = {'at': -1e9, 'items': []}
    MED_ALARM_PREFIX = '吃药提醒 · '


    async def _io(fn, *args, **kwargs):
        return await asyncio.get_running_loop().run_in_executor(_IO_POOL, functools.partial(fn, *args, **kwargs))


    cd_conv_memo = {}
    toolbox_reapers = []

    async def _toolbox_session(app_):
        app_[SESSION] = aiohttp.ClientSession(trust_env=False)
        yield
        await app_[SESSION].close()

    app.cleanup_ctx.append(_toolbox_session)



    # ---------- 学习工具箱：英语快查词典 / 发音代理 / 生词本持久化 ----------
    dict_memo = {}
    dict_inflight: dict[str, asyncio.Future] = {}
    YOUDAO_DICTS_FILTER = '{"count":99,"dicts":[["ec","ce","rel_word","syno","discriminate","phrs","blng_sents_part","typos"]]}'
    tts_memo = {}
    tts_memo_bytes = 0
    tts_inflight: dict[str, asyncio.Future] = {}
    toolbox_last_mono = [time.monotonic()]
    toolbox_dirty = [False]
    tts_sem = asyncio.Semaphore(1)
    vocab_path = eff_state / 'vocab_book.json'
    vocab_lock = asyncio.Lock()
    vocab_memo = {'items': None, 'etag': None, 'body': None}
    vocab_memo_lock = threading.Lock()
    _RE_HTML_TAG = re.compile(r'<[^>]+>')
    _RE_DICT_LATIN40 = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s'.-]{0,40}")
    _RE_DICT_LATIN34 = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s'.-]{0,34}")

    def _clean_dict_text(s) -> str:
        raw = str(s or '')
        if '<' in raw:
            raw = _RE_HTML_TAG.sub('', raw)
        if '&' in raw:
            raw = html.unescape(raw)
        return ' '.join(raw.split())

    def _load_vocab_items() -> list[dict]:
        with vocab_memo_lock:
            if vocab_memo['items'] is not None:
                return vocab_memo['items']
            try:
                raw = json.loads(_read_regular_bytes(vocab_path, 262144, private=True).decode('utf-8'))
                items = [x for x in raw if isinstance(x, dict) and x.get('w')][:300] if isinstance(raw, list) else []
            except Exception:
                items = []
            vocab_memo['items'] = items
            vocab_memo['etag'] = None
            vocab_memo['body'] = None
            return items

    async def _save_vocab_items(items: list[dict]):
        bounded = items[:300]
        await asyncio.get_running_loop().run_in_executor(_IO_POOL, _write_private_json, vocab_path, bounded)
        with vocab_memo_lock:
            vocab_memo['items'] = bounded
            vocab_memo['etag'] = None
            vocab_memo['body'] = None

    def _dict_http_resp(request, body_b: bytes, etag: str):
        hdrs = {'ETag': etag, 'Cache-Control': 'no-store'}
        if etag_matches(request.headers.get('If-None-Match'), etag):
            return web.Response(status=304, headers=hdrs)
        return web.Response(body=body_b, content_type='application/json', charset='utf-8', headers=hdrs)

    async def _read_stream_bounded(resp, limit: int = 524288) -> bytes:
        buf = bytearray()
        async for chunk in resp.content.iter_chunked(32768):
            if not chunk:
                continue
            rem = limit - len(buf)
            if rem <= 0:
                break
            buf.extend(chunk[:rem])
            if len(buf) >= limit:
                break
        return bytes(buf)

    def _consume_fut_exc(fut_obj: asyncio.Future):
        with contextlib.suppress(BaseException):
            if not fut_obj.cancelled():
                fut_obj.exception()

    async def get_dict_lookup(request):
        if not _plg_on('dict'):
            return _plg_off_resp('英语词典与生词本插件已关闭')
        toolbox_last_mono[0] = time.monotonic()
        toolbox_dirty[0] = True
        q = ' '.join(str(request.query.get('q') or '').strip().split())[:60]
        if not q:
            return web.json_response({'ok': True, 'q': '', 'entry': None, 'suggest': []})
        ck = q.lower()
        now_m = time.monotonic()
        hit = dict_memo.get(ck)
        if hit and now_m - hit[0] < hit[1]:
            dict_memo[ck] = dict_memo.pop(ck)
            return _dict_http_resp(request, hit[2], hit[3])
        inflight = dict_inflight.get(ck)
        if inflight is not None:
            body_b, etag = await asyncio.shield(inflight)
            return _dict_http_resp(request, body_b, etag)
        sess = request.app[SESSION]
        to = aiohttp.ClientTimeout(total=3.6, sock_connect=2.0)
        headers = {'User-Agent': 'Mozilla/5.0'}

        async def _fetch_sug():
            out = []
            async with sess.get(
                'https://dict.youdao.com/suggest',
                params={'num': '10', 'ver': '3.0', 'doctype': 'json', 'cache': 'false', 'le': 'en', 'q': q},
                headers=headers, timeout=to,
            ) as r_s:
                if r_s.status != 200:
                    raise RuntimeError(f'suggest http {r_s.status}')
                js = json.loads((await _read_stream_bounded(r_s, 524288)).decode('utf-8', 'replace'))
                for it in ((js.get('data') or {}).get('entries') or [])[:10]:
                    if isinstance(it, dict) and it.get('entry'):
                        ew = _clean_dict_text(it['entry'])[:48]
                        em = _clean_dict_text(it.get('explain') or '')[:90]
                        if ew:
                            out.append({'w': ew, 'm': em})
            return out

        async def _fetch_detail():
            ent = None
            tps = []
            api_url = 'https://dict.youdao.com/jsonapi_s?doctype=json&jsonversion=4'
            form = {'q': q, 'le': 'en', 't': '1', 'client': 'web', 'keyfrom': 'webdict', 'dicts': YOUDAO_DICTS_FILTER}
            async with sess.post(api_url, data=form, headers=headers, timeout=to) as r_d:
                if r_d.status != 200:
                    raise RuntimeError(f'detail http {r_d.status}')
                else:
                    jd = json.loads((await _read_stream_bounded(r_d, 524288)).decode('utf-8', 'replace'))
                    ec_top = jd.get('ec') if isinstance(jd.get('ec'), dict) else {}
                    exams = [str(x) for x in (ec_top.get('exam_type') or []) if str(x) in ('初中', '高中', '高考', 'CET4', 'CET6', '考研', '雅思', '托福')][:5]
                    ec = ec_top.get('word') or {}
                    if isinstance(ec, list):
                        ec = ec[0] if ec else {}
                    if not isinstance(ec, dict):
                        ec = {}
                    trs = []
                    for tr in (ec.get('trs') or [])[:8]:
                        if isinstance(tr, dict):
                            pos = _clean_dict_text(tr.get('pos') or '')
                            tran = _clean_dict_text(tr.get('tran') or '')
                            if tran:
                                trs.append({'pos': pos, 'tran': tran})
                    ce_raw = (jd.get('ce') or {}).get('word') if isinstance(jd.get('ce'), dict) else None
                    ce_blocks = ce_raw if isinstance(ce_raw, list) else ([ce_raw] if isinstance(ce_raw, dict) else [])
                    ce_trs = []
                    ce_words = []
                    for w_blk in ce_blocks[:2]:
                        if not isinstance(w_blk, dict):
                            continue
                        for tr in (w_blk.get('trs') or [])[:8]:
                            if not isinstance(tr, dict):
                                continue
                            txt = _clean_dict_text(tr.get('#text') or '')
                            tran = _clean_dict_text(tr.get('#tran') or '')
                            if txt:
                                ce_trs.append({'pos': '汉译英', 'tran': f'{txt}  {tran}'.strip()})
                                if _RE_DICT_LATIN40.fullmatch(txt):
                                    ce_words.append({'w': txt[:42], 'm': tran[:70]})
                    if not trs and ce_trs:
                        trs = ce_trs
                    wfs = []
                    for wf in (ec.get('wfs') or [])[:7]:
                        wfo = wf.get('wf') if isinstance(wf, dict) else None
                        if isinstance(wfo, dict) and wfo.get('name') and wfo.get('value'):
                            wfs.append({'k': _clean_dict_text(wfo['name']), 'v': _clean_dict_text(wfo['value'])})
                    rels = []
                    rel_raw = (jd.get('rel_word') or {}).get('rels') if isinstance(jd.get('rel_word'), dict) else []
                    for rb in (rel_raw or [])[:5]:
                        ro = rb.get('rel') if isinstance(rb, dict) else None
                        if not isinstance(ro, dict):
                            continue
                        rpos = _clean_dict_text(ro.get('pos') or '')
                        for rw in (ro.get('words') or [])[:3]:
                            if isinstance(rw, dict) and rw.get('word'):
                                rw_w = _clean_dict_text(rw['word'])[:40]
                                if rw_w:
                                    rels.append({'pos': rpos, 'w': rw_w, 'm': _clean_dict_text(rw.get('tran') or '')[:70]})
                                if len(rels) >= 8:
                                    break
                        if len(rels) >= 8:
                            break
                    synos = []
                    syno_raw = (jd.get('syno') or {}).get('synos') if isinstance(jd.get('syno'), dict) else []
                    for sb in (syno_raw or [])[:3]:
                        if not isinstance(sb, dict):
                            continue
                        ws = [
                            wc for wc in (_clean_dict_text(w)[:36] for w in (sb.get('ws') or []))
                            if wc and _RE_DICT_LATIN34.fullmatch(wc)
                        ][:5]
                        if ws:
                            synos.append({'pos': _clean_dict_text(sb.get('pos') or ''), 'm': _clean_dict_text(sb.get('tran') or '')[:60], 'ws': ws})
                    discrim = []
                    disc_data = (jd.get('discriminate') or {}).get('data') if isinstance(jd.get('discriminate'), dict) else []
                    if disc_data and isinstance(disc_data[0], dict):
                        for ug in (disc_data[0].get('usages') or [])[:5]:
                            if isinstance(ug, dict) and ug.get('headword') and ug.get('usage'):
                                dw = _clean_dict_text(ug['headword'])[:36]
                                du = _clean_dict_text(ug['usage'])[:120]
                                if dw and du:
                                    discrim.append({'w': dw, 'u': du})
                    phrases = []
                    for ph in (((jd.get('phrs') or {}).get('phrs')) or [])[:6]:
                        if not isinstance(ph, dict):
                            continue
                        p_hw = _clean_dict_text(ph.get('headword') or '')
                        p_tr = ', '.join(pt for pt in (_clean_dict_text(x) for x in (ph.get('translations') or [])) if pt)
                        if p_hw and p_tr:
                            phrases.append({'p': p_hw[:60], 'm': p_tr[:80]})
                    sents = []
                    for sp in (((jd.get('blng_sents_part') or {}).get('sentence-pair')) or [])[:4]:
                        if not isinstance(sp, dict):
                            continue
                        en_s = _clean_dict_text(sp.get('sentence') or '')
                        zh_s = _clean_dict_text(sp.get('sentence-translation') or '')
                        if en_s and zh_s:
                            sents.append({'en': en_s[:170], 'zh': zh_s[:130]})
                    typo_raw = (jd.get('typos') or {}).get('typo') if isinstance(jd.get('typos'), dict) else []
                    for tp_it in (typo_raw or [])[:5]:
                        if isinstance(tp_it, dict) and tp_it.get('word'):
                            tw = _clean_dict_text(tp_it['word'])[:42]
                            if tw:
                                tps.append({'w': tw, 'm': _clean_dict_text(tp_it.get('trans') or '')[:80]})
                    uk = _clean_dict_text(ec.get('ukphone') or '')
                    us = _clean_dict_text(ec.get('usphone') or '')
                    if trs or phrases or sents or ce_words:
                        ent = {
                            'w': (_clean_dict_text(ec.get('return-phrase') or '') or q)[:48],
                            'uk': f'/{uk}/' if uk and not uk.startswith('/') else uk,
                            'us': f'/{us}/' if us and not us.startswith('/') else us,
                            'exams': exams,
                            'trs': trs,
                            'ce_words': ce_words,
                            'wfs': wfs,
                            'rels': rels,
                            'synos': synos,
                            'discrim': discrim,
                            'phrases': phrases,
                            'sents': sents,
                        }
            return ent, tps

        fut = asyncio.get_running_loop().create_future()
        fut.add_done_callback(_consume_fut_exc)
        dict_inflight[ck] = fut
        try:
            sug_res, det_res = await asyncio.gather(_fetch_sug(), _fetch_detail(), return_exceptions=True)
            sug_err = isinstance(sug_res, Exception)
            det_err = isinstance(det_res, Exception)
            suggest = [] if sug_err else sug_res
            entry, typos = (None, []) if det_err else det_res
            offline = (sug_err and det_err) or (det_err and entry is None and not suggest and not typos)
            res = {'ok': True, 'q': q, 'entry': entry, 'suggest': suggest, 'typos': typos, 'offline': offline}
            body_b = json.dumps(res, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            etag = _etag_of(body_b)
            ttl = 5.0 if offline else (86400.0 if entry else 180.0)
            if ck in dict_memo:
                dict_memo.pop(ck, None)
            elif len(dict_memo) >= 256:
                dict_memo.pop(next(iter(dict_memo)))
            dict_memo[ck] = (time.monotonic(), ttl, body_b, etag)
            if not fut.done():
                fut.set_result((body_b, etag))
            return _dict_http_resp(request, body_b, etag)
        except asyncio.CancelledError:
            if not fut.done():
                fut.cancel()
            raise
        except BaseException as exc:
            if not fut.done():
                fut.set_exception(exc)
            raise
        finally:
            dict_inflight.pop(ck, None)

    def _is_valid_mp3(b: bytes) -> bool:
        return len(b) >= 256 and (b[:3] == b'ID3' or (b[0] == 0xFF and (b[1] & 0xE0) == 0xE0))

    async def _mp3_to_wav48(mp3_bytes: bytes) -> bytes:
        """转码为 48kHz 单声道 16-bit 标准 RIFF WAV 并补 180ms 静音尾帧，自动兼容 ADTS AAC 与 MP3，匹配 PipeWire 48kHz 零重采样播放。"""
        proc = None
        if len(mp3_bytes) < 128:
            return b''
        if mp3_bytes[:2] in (b'\xff\xf1', b'\xff\xf9'):
            fmt_args = ('-f', 'aac')
        elif _is_valid_mp3(mp3_bytes):
            fmt_args = ('-f', 'mp3')
        else:
            fmt_args = ()
        try:
            proc = await asyncio.create_subprocess_exec(
                'ffmpeg', '-nostdin', '-v', 'error', '-threads', '1',
                *fmt_args, '-i', 'pipe:0', '-ar', '48000', '-ac', '1', '-f', 's16le', 'pipe:1',
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            pcm, _ = await asyncio.wait_for(proc.communicate(mp3_bytes), timeout=5.0)
            if proc.returncode != 0 or len(pcm) < 1024:
                return b''
            pcm_padded = pcm + (b'\x00' * (48000 * 2 * 180 // 1000))
            data_len = len(pcm_padded)
            hdr = struct.pack('<4sI4s4sIHHIIHH4sI', b'RIFF', 36 + data_len, b'WAVE', b'fmt ', 16, 1, 1, 48000, 96000, 2, 16, b'data', data_len)
            return hdr + pcm_padded
        except Exception:
            if proc and proc.returncode is None:
                with contextlib.suppress(Exception):
                    proc.kill()
                    await proc.wait()
            return b''

    def _audio_range_response(request, data: bytes, ctype: str = 'audio/wav', etag: str = ''):
        total = len(data)
        rng = request.headers.get('Range') or ''
        et = etag or f'"{hashlib.blake2b(data, digest_size=8).hexdigest()}"'
        base_headers = {
            'Accept-Ranges': 'bytes',
            'Cache-Control': 'private, max-age=3600',
            'ETag': et,
        }
        if not rng and etag_matches(request.headers.get('If-None-Match'), et):
            return web.Response(status=304, headers=base_headers)
        m = re.match(r'^bytes=(\d*)-(\d*)$', rng.strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else (total - 1)
            else:
                suffix = int(m.group(2))
                start = max(0, total - suffix)
                end = total - 1
            if start >= total or end < start:
                return web.Response(status=416, headers={'Content-Range': f'bytes */{total}'})
            end = min(end, total - 1)
            hdrs = dict(base_headers)
            hdrs['Content-Range'] = f'bytes {start}-{end}/{total}'
            return web.Response(status=206, body=data[start:end + 1], content_type=ctype, headers=hdrs)
        return web.Response(body=data, content_type=ctype, headers=base_headers)

    async def get_dict_tts(request):
        nonlocal tts_memo_bytes
        if not _plg_on('dict'):
            return _plg_off_resp('英语词典与生词本插件已关闭')
        toolbox_last_mono[0] = time.monotonic()
        toolbox_dirty[0] = True
        w = ' '.join(str(request.query.get('word') or '').strip().split())[:220]
        tp_raw = str(request.query.get('type') or '2').strip()
        is_sent = tp_raw == '3' or len(w) > 40 or bool(re.search(r'[,.;:?!"–—…]', w))
        if is_sent:
            if not w or not re.search(r'[A-Za-zÀ-ÿ]', w) or re.search(r'[\x00-\x1f\x7f<>\\`]', w):
                raise web.HTTPBadRequest()
            tk = f's:{w.lower()}'
            yd_params = {'audio': w, 'le': 'eng'}
        else:
            w = w.replace('’', "'").replace('‘', "'")
            tp = '1' if tp_raw == '1' else '2'
            if not w or not re.fullmatch(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s'.-]{0,49}", w):
                raise web.HTTPBadRequest()
            tk = f'{tp}:{w.lower()}'
            yd_params = {'audio': w, 'type': tp}
        cached_item = tts_memo.get(tk)
        if cached_item:
            tts_memo[tk] = tts_memo.pop(tk)
            return _audio_range_response(request, cached_item[1], cached_item[0], cached_item[2])

        inflight = tts_inflight.get(tk)
        if inflight is not None:
            item = await asyncio.shield(inflight)
            if not item:
                raise web.HTTPBadGateway()
            return _audio_range_response(request, item[1], item[0], item[2])

        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        fut.add_done_callback(_consume_fut_exc)
        tts_inflight[tk] = fut
        item = None
        cancelled = False
        try:
            sess = request.app[SESSION]
            raw_mp3 = b''
            # 1) Youdao dictvoice (read full stream cleanly via iter_chunked)
            try:
                async with sess.get(
                    'https://dict.youdao.com/dictvoice',
                    params=yd_params,
                    headers={'User-Agent': 'Mozilla/5.0'},
                    timeout=aiohttp.ClientTimeout(total=6.0, sock_connect=2.5),
                ) as resp:
                    if resp.status == 200:
                        cand = await _read_stream_bounded(resp, 524288)
                        if _is_valid_mp3(cand):
                            raw_mp3 = cand
            except Exception:
                raw_mp3 = b''
            # 2) Fallback: Baidu TTS (normalize typographic dashes/quotes before calling gettts)
            if not raw_mp3:
                bd_lan = 'uk' if tp_raw == '1' else 'en'
                bd_text = (
                    w.replace('–', ', ')
                     .replace('—', ', ')
                     .replace('’', "'")
                     .replace('‘', "'")
                     .replace('“', '"')
                     .replace('”', '"')
                     .replace('…', '...')
                )
                try:
                    async with sess.get(
                        'https://fanyi.baidu.com/gettts',
                        params={'lan': bd_lan, 'text': bd_text, 'spd': '3', 'source': 'web'},
                        headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://fanyi.baidu.com/'},
                        timeout=aiohttp.ClientTimeout(total=6.0, sock_connect=2.5),
                    ) as resp:
                        if resp.status == 200:
                            cand = await _read_stream_bounded(resp, 524288)
                            if _is_valid_mp3(cand):
                                raw_mp3 = cand
                except Exception:
                    raw_mp3 = b''
            if raw_mp3:
                async with tts_sem:
                    wav = await _mp3_to_wav48(raw_mp3)
                ab = wav if wav else raw_mp3
                act = 'audio/wav' if wav else 'audio/mpeg'
                aet = f'"{hashlib.blake2b(ab, digest_size=8).hexdigest()}"'
                item = (act, ab, aet)
                if tk in tts_memo:
                    tts_memo_bytes -= len(tts_memo.pop(tk)[1])
                tts_memo[tk] = item
                tts_memo_bytes += len(ab)
                while len(tts_memo) > 32 or (tts_memo_bytes > 6 * 1024 * 1024 and len(tts_memo) > 1):
                    _, ev, _ = tts_memo.pop(next(iter(tts_memo)))
                    tts_memo_bytes -= len(ev)
        except asyncio.CancelledError:
            cancelled = True
            if not fut.done():
                fut.cancel()
            raise
        finally:
            tts_inflight.pop(tk, None)
            if not cancelled and not fut.done():
                fut.set_result(item)
        if not item:
            raise web.HTTPBadGateway()
        return _audio_range_response(request, item[1], item[0], item[2])

    # ---------- 学习工具箱：全球主要货币实时汇率（新浪实时直连 + 多源兜底 + 本地持久化） ----------
    FX_TTL = 12 * 3600
    FX_SEED_RATES = {
        'CNY': 1.0, 'USD': 0.1502, 'EUR': 0.1388, 'JPY': 24.11, 'HKD': 1.176,
        'GBP': 0.1158, 'AUD': 0.2267, 'CAD': 0.2143, 'SGD': 0.1944, 'KRW': 198.5,
        'TWD': 4.95, 'THB': 5.09, 'CHF': 0.1276, 'NZD': 0.278, 'MYR': 0.626,
        'MOP': 1.212, 'RUB': 12.43, 'VND': 3946.0, 'PHP': 9.64, 'IDR': 2764.0,
        'INR': 13.97, 'AED': 0.5516, 'SAR': 0.5636, 'BRL': 0.840, 'MXN': 2.941,
        'TRY': 7.64, 'ZAR': 2.608, 'SEK': 1.556, 'NOK': 1.480, 'DKK': 1.037,
        'PLN': 0.616,
    }
    FX_CODES = tuple(FX_SEED_RATES.keys())
    fx_path = eff_state / 'fx_rates.json'
    fx_memo = {'ts': 0.0, 'fail_until': 0.0, 'data': None, 'body': None, 'etag': None}
    fx_lock = asyncio.Lock()

    def _set_fx_memo(payload: dict, ts_val: float | None = None, fail_until: float = 0.0):
        raw_b = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if ts_val is not None:
            fx_memo['ts'] = ts_val
        fx_memo['fail_until'] = fail_until
        fx_memo['data'] = payload
        fx_memo['body'] = raw_b
        fx_memo['etag'] = _etag_of(raw_b)

    def _fx_http_resp(request, allow_304: bool = True):
        et = fx_memo['etag']
        hdrs = {'ETag': et, 'Cache-Control': 'no-store'}
        if allow_304 and etag_matches(request.headers.get('If-None-Match'), et):
            return web.Response(status=304, headers=hdrs)
        return web.Response(body=fx_memo['body'], content_type='application/json', charset='utf-8', headers=hdrs)

    def _load_fx_cache():
        try:
            d = json.loads(_read_regular_bytes(fx_path, 131072, private=True).decode('utf-8'))
            if isinstance(d, dict) and isinstance(d.get('rates'), dict):
                return d
        except Exception:
            pass
        return None

    async def _save_fx_cache(payload: dict):
        await asyncio.get_running_loop().run_in_executor(_IO_POOL, _write_private_json, fx_path, payload)

    def _fx_sane(code: str, v: float) -> bool:
        seed = FX_SEED_RATES.get(code)
        return bool(seed and v > 0 and 0.08 <= (v / seed) <= 12.0)

    async def _fetch_live_fx(sess):
        rates = {}
        sources = []
        quote_time = ''
        non_cny = [c for c in FX_CODES if c != 'CNY']
        # 1) Primary: Sina Finance real-time FX feed (~130ms, intraday ticks)
        try:
            syms = ','.join(f'fx_s{c.lower()}cny' for c in non_cny)
            url = f'https://hq.sinajs.cn/list={syms}'
            async with sess.get(
                url,
                headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn'},
                timeout=aiohttp.ClientTimeout(total=2.3, sock_connect=1.5),
            ) as resp:
                if resp.status == 200:
                    raw_b = await _read_stream_bounded(resp, 131072)
                    txt = raw_b.decode('gbk', 'replace')
                    for line in txt.splitlines():
                        if 'hq_str_fx_s' not in line or '="' not in line:
                            continue
                        code = line.split('hq_str_fx_s', 1)[1].split('cny=', 1)[0].upper()
                        if code not in FX_SEED_RATES or code == 'CNY':
                            continue
                        val = line.split('="', 1)[1].rstrip('";')
                        if not val:
                            continue
                        parts = val.split(',')
                        try:
                            px = float(parts[1])
                        except Exception:
                            px = 0.0
                        if px > 0 and _fx_sane(code, 1.0 / px):
                            rates[code] = 1.0 / px
                            if parts[0] and ':' in parts[0] and parts[0] > quote_time:
                                quote_time = parts[0][:8]
                    if rates:
                        sources.append('新浪财经实时')
        except Exception:
            pass

        # 2) Secondary: open.er-api.com (fill any missing or full fallback)
        if len(rates) < len(non_cny):
            try:
                async with sess.get(
                    'https://open.er-api.com/v6/latest/CNY',
                    headers={'User-Agent': 'Mozilla/5.0'},
                    timeout=aiohttp.ClientTimeout(total=2.3, sock_connect=1.5),
                ) as resp:
                    if resp.status == 200:
                        jd = json.loads((await _read_stream_bounded(resp, 524288)).decode('utf-8', 'replace'))
                        rm = jd.get('rates') if isinstance(jd, dict) else None
                        if isinstance(rm, dict) and rm:
                            filled = 0
                            for c in non_cny:
                                if c not in rates and rm.get(c):
                                    v = float(rm[c])
                                    if _fx_sane(c, v):
                                        rates[c] = v
                                        filled += 1
                            if filled:
                                sources.append('ExchangeRate')
                                if not quote_time:
                                    quote_time = str(jd.get('time_last_update_utc') or '')[:22]
            except Exception:
                pass

        # 3) Tertiary: jsDelivr currency-api fallback
        if len(rates) < len(non_cny):
            try:
                async with sess.get(
                    'https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/cny.json',
                    headers={'User-Agent': 'Mozilla/5.0'},
                    timeout=aiohttp.ClientTimeout(total=2.3, sock_connect=1.5),
                ) as resp:
                    if resp.status == 200:
                        jd = json.loads((await _read_stream_bounded(resp, 524288)).decode('utf-8', 'replace'))
                        rm = jd.get('cny') if isinstance(jd, dict) else None
                        if isinstance(rm, dict) and rm:
                            filled = 0
                            for c in non_cny:
                                if c not in rates and rm.get(c.lower()):
                                    v = float(rm[c.lower()])
                                    if _fx_sane(c, v):
                                        rates[c] = v
                                        filled += 1
                            if filled:
                                sources.append('CurrencyAPI')
                                if not quote_time:
                                    quote_time = str(jd.get('date') or '')[:16]
            except Exception:
                pass

        return rates, ' + '.join(sources), quote_time

    async def get_fx_rates(request):
        if not _plg_on('fx'):
            return _plg_off_resp('实时汇率换算插件已关闭')
        force = str(request.query.get('refresh') or '').strip().lower() in ('1', 'true', 'yes')
        now_m = time.monotonic()
        now_ts = int(time.time())
        if not force and fx_memo['data'] and fx_memo['body'] and (
            (not fx_memo['data'].get('offline') and (now_m - fx_memo['ts'] < FX_TTL))
            or (fx_memo['data'].get('offline') and now_m < fx_memo['fail_until'])
        ):
            return _fx_http_resp(request, allow_304=True)

        async with fx_lock:
            now_m = time.monotonic()
            now_ts = int(time.time())
            if not force and fx_memo['data'] and fx_memo['body'] and (
                (not fx_memo['data'].get('offline') and (now_m - fx_memo['ts'] < FX_TTL))
                or (fx_memo['data'].get('offline') and now_m < fx_memo['fail_until'])
            ):
                return _fx_http_resp(request, allow_304=True)

            disk = await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_fx_cache)
            if not force and disk and not disk.get('offline'):
                age = now_ts - int(disk.get('updated_at') or 0)
                if 0 <= age < FX_TTL:
                    _set_fx_memo(disk, ts_val=now_m - age, fail_until=0.0)
                    return _fx_http_resp(request, allow_304=True)

            sess = request.app[SESSION]
            live_rates, src, qtime = await _fetch_live_fx(sess)
            disk_rates = (disk.get('rates') if disk else None) or {}

            if len(live_rates) >= 20:
                merged = {'CNY': 1.0}
                for c in FX_CODES:
                    if c == 'CNY':
                        continue
                    v = live_rates.get(c) or disk_rates.get(c) or FX_SEED_RATES[c]
                    merged[c] = round(float(v), 8)
                payload = {
                    'ok': True,
                    'base': 'CNY',
                    'rates': merged,
                    'source': src or '新浪财经实时',
                    'quote_time': qtime or time.strftime('%H:%M:%S'),
                    'updated_at': now_ts,
                    'offline': False,
                }
                _set_fx_memo(payload, ts_val=now_m, fail_until=0.0)
                with contextlib.suppress(Exception):
                    await _save_fx_cache(payload)
                return _fx_http_resp(request, allow_304=not force)

            # Offline fallback: prefer saved disk cache, else seed rates (brief negative cache avoids 7s stalls)
            fallback_rates = {'CNY': 1.0}
            for c in FX_CODES:
                if c == 'CNY':
                    continue
                fallback_rates[c] = round(float(disk_rates.get(c) or FX_SEED_RATES[c]), 8)
            payload = {
                'ok': True,
                'base': 'CNY',
                'rates': fallback_rates,
                'source': (disk.get('source') + '（离线缓存）') if disk else '内置参考汇率（离线）',
                'quote_time': (disk.get('quote_time') if disk else '') or '离线参考',
                'updated_at': (disk.get('updated_at') if disk else now_ts) or now_ts,
                'offline': True,
            }
            _set_fx_memo(payload, ts_val=None, fail_until=now_m + 20.0)
            return _fx_http_resp(request, allow_304=not force)

    async def vocab_api(request):
        if request.method == 'GET':
            items = _load_vocab_items() if vocab_memo['items'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_vocab_items)
            if vocab_memo['body'] is None:
                raw_b = json.dumps({'ok': True, 'items': items}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                vocab_memo['body'] = raw_b
                vocab_memo['etag'] = f'"{hashlib.blake2b(raw_b, digest_size=8).hexdigest()}"'
            et = vocab_memo['etag']
            hdrs = {'ETag': et, 'Cache-Control': 'no-store'}
            if etag_matches(request.headers.get('If-None-Match'), et):
                return web.Response(status=304, headers=hdrs)
            return web.Response(body=vocab_memo['body'], content_type='application/json', charset='utf-8', headers=hdrs)
        if not _plg_on('dict'):
            return _plg_off_resp('英语词典与生词本插件已关闭')
        body = await body_of(request)
        act = str(body.get('action') or 'toggle').strip()
        w = str(body.get('w') or '').strip()[:48]
        async with vocab_lock:
            items = list(_load_vocab_items() if vocab_memo['items'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_vocab_items))
            if act == 'clear':
                await _save_vocab_items([])
                return web.json_response({'ok': True, 'items': []})
            if not w:
                return web.json_response({'ok': False, 'error': '缺少单词'}, status=400)
            wl = w.lower()
            existed = any(str(x.get('w') or '').lower() == wl for x in items)
            if act == 'remove' or (act == 'toggle' and existed):
                items = [x for x in items if str(x.get('w') or '').lower() != wl]
                saved = False
            else:
                items = [x for x in items if str(x.get('w') or '').lower() != wl]
                items.insert(0, {
                    'w': w,
                    'ph': str(body.get('ph') or '')[:40],
                    'm': str(body.get('m') or '')[:120],
                    'at': int(time.time()),
                })
                saved = True
            await _save_vocab_items(items)
            return web.json_response({'ok': True, 'saved': saved, 'items': items})

    # ---------- 学习工具箱：48 国际音标本地真人录音（转 48kHz WAV 内存缓存，零联网零卡顿） ----------
    ipa_wav_memo: dict[int, tuple[str, bytes, str]] = {}
    ipa_inflight: dict[int, asyncio.Future] = {}

    async def get_dict_ipa(request):
        if not _plg_on('dict'):
            return _plg_off_resp('英语词典与生词本插件已关闭')
        toolbox_last_mono[0] = time.monotonic()
        toolbox_dirty[0] = True
        raw_id = str(request.match_info.get('id') or '').strip().lower()
        m_id = re.fullmatch(r'(?:ipa_)?0*([1-9]|[1-3][0-9]|4[0-8])(?:\.mp3|\.wav)?', raw_id)
        if not m_id:
            raise web.HTTPBadRequest()
        idx = int(m_id.group(1))
        cached = ipa_wav_memo.get(idx)
        if cached:
            ipa_wav_memo[idx] = ipa_wav_memo.pop(idx)
            return _audio_range_response(request, cached[1], cached[0], cached[2])
        inflight = ipa_inflight.get(idx)
        if inflight is not None:
            item = await asyncio.shield(inflight)
            if not item:
                raise web.HTTPNotFound()
            return _audio_range_response(request, item[1], item[0], item[2])
        mp3_file = SHARE / 'ipa' / f'ipa_{idx:02d}.mp3'
        if not mp3_file.is_file():
            raise web.HTTPNotFound()
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        fut.add_done_callback(_consume_fut_exc)
        ipa_inflight[idx] = fut
        item = None
        cancelled = False
        try:
            raw_mp3 = await loop.run_in_executor(_IO_POOL, lambda: _read_regular_bytes(mp3_file, 2097152, private=False))
            async with tts_sem:
                wav = await _mp3_to_wav48(raw_mp3)
            ab = wav if wav else raw_mp3
            act = 'audio/wav' if wav else 'audio/mpeg'
            aet = f'"{hashlib.blake2b(ab, digest_size=8).hexdigest()}"'
            item = (act, ab, aet)
            if idx in ipa_wav_memo:
                ipa_wav_memo.pop(idx, None)
            ipa_wav_memo[idx] = item
            while len(ipa_wav_memo) > 24:
                ipa_wav_memo.pop(next(iter(ipa_wav_memo)))
        except asyncio.CancelledError:
            cancelled = True
            if not fut.done():
                fut.cancel()
            raise
        finally:
            ipa_inflight.pop(idx, None)
            if not cancelled and not fut.done():
                fut.set_result(item)
        if not item:
            raise web.HTTPNotFound()
        return _audio_range_response(request, item[1], item[0], item[2])

    def _reap_toolbox_caches():
        nonlocal tts_memo_bytes
        if not toolbox_dirty[0]:
            return
        if (time.monotonic() - toolbox_last_mono[0]) < 1800.0:
            return
        if clip_player.is_playing or voice_recorder.is_recording:
            return
        toolbox_dirty[0] = False
        now_m = time.monotonic()
        tts_memo.clear()
        tts_memo_bytes = 0
        ipa_wav_memo.clear()
        cd_conv_memo.clear()
        for dk in [k for k, v in list(dict_memo.items()) if not (v and (now_m - v[0]) < v[1])]:
            dict_memo.pop(dk, None)
        _trim_idle_heap()

    toolbox_reapers.append(_reap_toolbox_caches)

    # ---------- 学习工具箱：双孩全屏大字课程表持久化 ----------
    sched_path = eff_state / 'kid_schedules.json'
    sched_lock = asyncio.Lock()
    sched_memo = {'data': None, 'etag': None, 'body': None}

    def _default_schedules() -> dict:
        return {
            'version': 2,
            'kids': [
                {
                    'id': 'kid1',
                    'name': '大宝',
                    'periods': 7,
                    'am_periods': 4,
                    'has_sat': False,
                    'grid': {
                        '1': ['语文', '数学', '英语', '物理', '历史', '体育', '自习'],
                        '2': ['数学', '英语', '语文', '道法', '地理', '美术', '阅读'],
                        '3': ['英语', '语文', '数学', '物理', '生物', '体育', '信息'],
                        '4': ['语文', '数学', '英语', '历史', '音乐', '地理', '自习'],
                        '5': ['数学', '英语', '语文', '物理', '体育', '班会', '阅读'],
                        '6': ['', '', '', '', '', '', ''],
                    },
                },
                {
                    'id': 'kid2',
                    'name': '二宝',
                    'periods': 6,
                    'am_periods': 4,
                    'has_sat': False,
                    'grid': {
                        '1': ['语文', '数学', '英语', '体育', '美术', '阅读', ''],
                        '2': ['数学', '语文', '科学', '音乐', '道法', '写字', ''],
                        '3': ['英语', '数学', '语文', '体育', '信息', '阅读', ''],
                        '4': ['语文', '英语', '数学', '科学', '美术', '手工', ''],
                        '5': ['数学', '语文', '英语', '体育', '音乐', '班会', ''],
                        '6': ['', '', '', '', '', '', ''],
                    },
                },
            ],
        }

    def _norm_kid_obj(raw_k: dict, idx: int) -> dict:
        def_k = _default_schedules()['kids'][idx]
        if not isinstance(raw_k, dict):
            return def_k
        name = str(raw_k.get('name') or def_k['name']).strip()[:12] or def_k['name']
        try:
            periods = max(5, min(9, int(raw_k.get('periods') or def_k['periods'])))
        except (TypeError, ValueError):
            periods = def_k['periods']
        try:
            am_periods = max(3, min(5, int(raw_k.get('am_periods') or def_k.get('am_periods', 4))))
        except (TypeError, ValueError):
            am_periods = 4
        am_periods = min(am_periods, periods - 1)
        has_sat = bool(raw_k.get('has_sat', False))
        raw_grid = raw_k.get('grid') if isinstance(raw_k.get('grid'), dict) else def_k['grid']
        grid = {}
        for d in ('1', '2', '3', '4', '5', '6'):
            col = raw_grid.get(d) if isinstance(raw_grid.get(d), list) else []
            clean_col = [str(x or '').strip()[:8] for x in col[:9]]
            while len(clean_col) < 9:
                clean_col.append('')
            grid[d] = clean_col
        return {
            'id': f'kid{idx + 1}',
            'name': name,
            'periods': periods,
            'am_periods': am_periods,
            'has_sat': has_sat,
            'grid': grid,
        }

    sched_memo_lock = threading.Lock()

    def _load_schedules() -> dict:
        with sched_memo_lock:
            if sched_memo['data'] is not None:
                return sched_memo['data']
            try:
                raw = json.loads(_read_regular_bytes(sched_path, 131072, private=True).decode('utf-8'))
                raw_kids = raw.get('kids') if isinstance(raw, dict) and isinstance(raw.get('kids'), list) else []
                data = {
                    'version': 2,
                    'kids': [
                        _norm_kid_obj(raw_kids[0] if len(raw_kids) > 0 else None, 0),
                        _norm_kid_obj(raw_kids[1] if len(raw_kids) > 1 else None, 1),
                    ],
                }
            except Exception:
                data = _default_schedules()
                for i in (0, 1):
                    data['kids'][i] = _norm_kid_obj(data['kids'][i], i)
            sched_memo['data'] = data
            sched_memo['etag'] = None
            sched_memo['body'] = None
            return data

    async def _save_schedules(data: dict):
        await asyncio.get_running_loop().run_in_executor(_IO_POOL, _write_private_json, sched_path, data)
        with sched_memo_lock:
            sched_memo['data'] = data
            sched_memo['etag'] = None
            sched_memo['body'] = None

    def _clone_schedules(src: dict) -> dict:
        return {
            'version': 2,
            'kids': [
                {
                    **k,
                    'grid': {d: list(cols) for d, cols in k['grid'].items()},
                }
                for k in src['kids']
            ],
        }

    async def schedules_api(request):
        if request.method == 'GET':
            d = _load_schedules() if sched_memo['data'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_schedules)
            if sched_memo['body'] is None:
                raw_b = json.dumps({'ok': True, **d}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                sched_memo['body'] = raw_b
                sched_memo['etag'] = f'"{hashlib.blake2b(raw_b, digest_size=8).hexdigest()}"'
            et = sched_memo['etag']
            hdrs = {'ETag': et, 'Cache-Control': 'no-store'}
            if etag_matches(request.headers.get('If-None-Match'), et):
                return web.Response(status=304, headers=hdrs)
            return web.Response(body=sched_memo['body'], content_type='application/json', charset='utf-8', headers=hdrs)
        if not _plg_on('schedule'):
            return _plg_off_resp('孩子双周课表插件已关闭')
        body = await body_of(request)
        act = str(body.get('action') or '').strip()
        kid_id = str(body.get('kid') or 'kid1').strip()
        k_idx = 1 if kid_id == 'kid2' else 0
        async with sched_lock:
            cur = _load_schedules() if sched_memo['data'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_schedules)
            data = _clone_schedules(cur)
            kid = data['kids'][k_idx]
            if act == 'set_cell':
                d = str(body.get('day') or '').strip()
                if d not in ('1', '2', '3', '4', '5', '6'):
                    raise web.HTTPBadRequest()
                try:
                    p = int(body.get('period'))
                except (TypeError, ValueError):
                    raise web.HTTPBadRequest()
                if not (0 <= p < 9):
                    raise web.HTTPBadRequest()
                subj = str(body.get('subject') or '').strip()[:8]
                kid['grid'][d][p] = subj
            elif act == 'update_kid':
                if 'name' in body:
                    nm = str(body.get('name') or '').strip()[:12]
                    if nm:
                        kid['name'] = nm
                if 'periods' in body:
                    try:
                        kid['periods'] = max(5, min(9, int(body.get('periods'))))
                    except (TypeError, ValueError):
                        pass
                if 'am_periods' in body:
                    try:
                        kid['am_periods'] = max(3, min(5, int(body.get('am_periods'))))
                    except (TypeError, ValueError):
                        pass
                kid['am_periods'] = min(int(kid.get('am_periods') or 4), kid['periods'] - 1)
                if 'has_sat' in body:
                    kid['has_sat'] = bool(body.get('has_sat'))
                if isinstance(body.get('grid'), dict):
                    kid = _norm_kid_obj({**kid, 'grid': body['grid']}, k_idx)
                    data['kids'][k_idx] = kid
            elif act == 'clear_grid':
                for d in ('1', '2', '3', '4', '5', '6'):
                    kid['grid'][d] = [''] * 9
            else:
                raise web.HTTPBadRequest()
            await _save_schedules(data)
            return web.json_response({'ok': True, **data})

    # ---------- 学习工具箱：世界时钟（多城市时区列表 + 12/24小时制持久化） ----------
    wc_path = eff_state / 'worldclock.json'
    _PROD_WC_PATH = Path('/var/lib/thinksmart-home/worldclock.json')
    wc_lock = asyncio.Lock()
    wc_memo = {'data': None, 'etag': None, 'body': None, 'sig': None, 'checked_mono': 0.0}
    wc_memo_lock = threading.Lock()
    _RE_IANA_TZ = re.compile(r'^[A-Za-z][A-Za-z0-9_+-]{0,20}(?:/[A-Za-z0-9_+-]{1,32}){1,2}$')
    try:
        _VALID_IANA_TZS = frozenset(zoneinfo.available_timezones())
    except Exception:
        _VALID_IANA_TZS = frozenset()
    _DEFAULT_WC_CITIES = [
        'Asia/Shanghai',
        'Asia/Tokyo',
        'America/New_York',
        'America/Los_Angeles',
        'Europe/London',
        'Europe/Paris',
    ]

    def _norm_wc_tz(v) -> str:
        if not isinstance(v, str):
            return ''
        s = v.strip()
        if not s or len(s) > 64 or not _RE_IANA_TZ.match(s):
            return ''
        if _VALID_IANA_TZS:
            return s if s in _VALID_IANA_TZS else ''
        try:
            ZoneInfo(s)
            return s
        except (ZoneInfoNotFoundError, KeyError, ValueError):
            return ''

    def _norm_wc_data(raw) -> dict:
        if not isinstance(raw, dict):
            return {'version': 1, 'hour12': False, 'cities': list(_DEFAULT_WC_CITIES)}
        hour12 = bool(raw.get('hour12', False))
        raw_cities = raw.get('cities')
        if isinstance(raw_cities, list):
            seen = set()
            cities = []
            for item in raw_cities:
                tz = _norm_wc_tz(item)
                if tz and tz not in seen:
                    seen.add(tz)
                    cities.append(tz)
                    if len(cities) >= 16:
                        break
        else:
            cities = list(_DEFAULT_WC_CITIES)
        return {'version': 1, 'hour12': hour12, 'cities': cities}

    def _load_worldclock(force: bool = False) -> dict:
        with wc_memo_lock:
            now_m = time.monotonic()
            if not force and wc_path == _PROD_WC_PATH and wc_memo['data'] is not None and (now_m - wc_memo['checked_mono']) < 1.5:
                return wc_memo['data']
            cur_sig = _reg_file_sig(wc_path)
            wc_memo['checked_mono'] = now_m
            if wc_memo['data'] is not None and wc_memo['sig'] == cur_sig:
                return wc_memo['data']
            try:
                raw = json.loads(_read_regular_bytes(wc_path, 32768, private=True).decode('utf-8'))
                data = _norm_wc_data(raw)
            except Exception:
                data = _norm_wc_data(None)
            wc_memo['data'] = data
            wc_memo['sig'] = cur_sig
            wc_memo['etag'] = None
            wc_memo['body'] = None
            return data

    def _wc_fast_cached() -> dict | None:
        if wc_path != _PROD_WC_PATH:
            return None
        with wc_memo_lock:
            if wc_memo['data'] is not None and (time.monotonic() - wc_memo['checked_mono']) < 1.5:
                return wc_memo['data']
        return None

    async def _save_worldclock(data: dict):
        norm = _norm_wc_data(data)
        def _write_and_sig():
            _write_private_json(wc_path, norm)
            return _reg_file_sig(wc_path)
        new_sig = await asyncio.get_running_loop().run_in_executor(_IO_POOL, _write_and_sig)
        with wc_memo_lock:
            wc_memo['data'] = norm
            wc_memo['sig'] = new_sig
            wc_memo['checked_mono'] = time.monotonic()
            wc_memo['etag'] = None
            wc_memo['body'] = None

    async def worldclock_api(request):
        if request.method == 'GET':
            fast = _wc_fast_cached()
            d = fast if fast is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_worldclock, False)
            with wc_memo_lock:
                cur_d = wc_memo['data'] if wc_memo['data'] is not None else d
                if wc_memo['body'] is None:
                    raw_b = json.dumps({'ok': True, **cur_d}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                    wc_memo['body'] = raw_b
                    wc_memo['etag'] = f'"{hashlib.blake2b(raw_b, digest_size=8).hexdigest()}"'
                et = wc_memo['etag']
                body_b = wc_memo['body']
            hdrs = {'ETag': et, 'Cache-Control': 'no-store'}
            if etag_matches(request.headers.get('If-None-Match'), et):
                return web.Response(status=304, headers=hdrs)
            return web.Response(body=body_b, content_type='application/json', charset='utf-8', headers=hdrs)
        if not _plg_on('worldclock'):
            return _plg_off_resp('世界时钟插件已关闭')
        body = await body_of(request)
        act = str(body.get('action') or '').strip()
        async with wc_lock:
            cur = await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_worldclock, True)
            data = {'version': 1, 'hour12': bool(cur.get('hour12', False)), 'cities': list(cur.get('cities') or [])}
            if act == 'add':
                tz = _norm_wc_tz(body.get('tz'))
                if not tz:
                    raise web.HTTPBadRequest()
                if tz not in data['cities']:
                    if len(data['cities']) >= 16:
                        return web.json_response({'ok': False, 'error': '最多添加 16 个城市'}, status=400)
                    data['cities'].append(tz)
            elif act == 'remove':
                tz = _norm_wc_tz(body.get('tz'))
                if not tz:
                    raise web.HTTPBadRequest()
                data['cities'] = [c for c in data['cities'] if c != tz]
            elif act == 'move':
                tz = _norm_wc_tz(body.get('tz'))
                if not tz or tz not in data['cities']:
                    raise web.HTTPBadRequest()
                idx = data['cities'].index(tz)
                if 'to' in body:
                    raw_to = body.get('to')
                    if isinstance(raw_to, bool) or not isinstance(raw_to, int):
                        raise web.HTTPBadRequest()
                    dst = max(0, min(len(data['cities']) - 1, raw_to))
                else:
                    raw_dir = body.get('dir', 0)
                    if isinstance(raw_dir, bool) or not isinstance(raw_dir, int):
                        raise web.HTTPBadRequest()
                    dst = max(0, min(len(data['cities']) - 1, idx + (-1 if raw_dir < 0 else (1 if raw_dir > 0 else 0))))
                if dst != idx:
                    data['cities'].pop(idx)
                    data['cities'].insert(dst, tz)
            elif act == 'set_hour12':
                raw_h12 = body.get('hour12')
                if not isinstance(raw_h12, bool):
                    raise web.HTTPBadRequest()
                data['hour12'] = raw_h12
            elif act == 'set_cities':
                raw_cities = body.get('cities')
                if not isinstance(raw_cities, list):
                    raise web.HTTPBadRequest()
                seen = set()
                cleaned = []
                for item in raw_cities:
                    tz = _norm_wc_tz(item)
                    if not tz:
                        raise web.HTTPBadRequest()
                    if tz not in seen:
                        seen.add(tz)
                        cleaned.append(tz)
                if len(cleaned) > 16:
                    return web.json_response({'ok': False, 'error': '最多添加 16 个城市'}, status=400)
                data['cities'] = cleaned
            elif act == 'reset':
                data['cities'] = list(_DEFAULT_WC_CITIES)
            else:
                raise web.HTTPBadRequest()
            with wc_memo_lock:
                has_file = bool(wc_memo.get('sig') and wc_memo['sig'][1] not in (None, 'bad'))
            if data != cur or not has_file:
                await _save_worldclock(data)
            return web.json_response({'ok': True, **data})

    # ---------- 世界时钟各城市的天气（2026-12-10 Claude：用户要求卡片上的表盘换成天气，接现有的天气插件） ----------
    # 页面开着才会来要，只查「我的时钟」里的城市：实况 30 分钟查一次，逐小时和三天预报 3 小时查一次；
    # 本地那张直接用主页的天气，不另外查。查不到就不给，页面改显示太阳 / 月亮。
    WC_WX_NOW_TTL, WC_WX_FC_TTL, WC_WX_RETRY = 1800.0, 10800.0, 300.0
    # 时区表里写的是加尔各答、埃德蒙顿，页面上显示的是新德里、卡尔加里
    _WC_LL_FIX = {'Asia/Kolkata': (28.61, 77.21), 'America/Edmonton': (51.05, -114.07)}
    _WC_LL_RE = re.compile(r'([+-])(\d{2})(\d{2})(?:\d{2})?([+-])(\d{3})(\d{2})(?:\d{2})?')
    wc_ll = {}         # 时区 -> (纬度, 经度)，来自系统的时区表
    wc_wx = {}         # 时区 -> {now, now_at, hours, days, fc_at, fail_at}
    wc_wx_busy = {}    # 时区 -> 正在查的任务（几个页面同时来要只查一次）
    wc_wx_sem = asyncio.Semaphore(4)

    def _wc_latlon(tz):
        if not wc_ll:
            with contextlib.suppress(OSError, UnicodeDecodeError):
                for line in Path('/usr/share/zoneinfo/zone.tab').read_text('utf-8').splitlines():
                    f = line.split('\t')
                    m = _WC_LL_RE.fullmatch(f[1]) if len(f) > 2 and not line.startswith('#') else None
                    if m:
                        lat, lon = int(m[2]) + int(m[3]) / 60, int(m[5]) + int(m[6]) / 60
                        wc_ll[f[2].strip()] = (-lat if m[1] == '-' else lat, -lon if m[4] == '-' else lon)
            wc_ll.update(_WC_LL_FIX)
        return wc_ll.get(tz)

    def _wc_num(v):
        try:
            return int(round(float(v)))
        except (TypeError, ValueError, OverflowError):
            return None

    def _wc_wx_now(n, at):
        t = _wc_num((n or {}).get('temp'))
        return None if t is None else {
            'temp': t, 'icon': str(n.get('icon') or '')[:4], 'text': str(n.get('text') or '')[:12],
            'feels': _wc_num(n.get('feels', n.get('feelsLike'))), 'humidity': _wc_num(n.get('humidity')), 'at': int(at),
        }

    # WMO 天气代码 -> 页面认的和风图标代码（只用来挑图标：晴 100/150、少云 101/151、阴 104、雨 305、雷 302、雪 400、雾 501）
    def _wc_qw_code(code, day=True):
        c = _wc_num(code)
        if c is None:
            return ''
        if c == 0:
            return '100' if day else '150'
        if c in (1, 2):
            return '101' if day else '151'
        if c == 3:
            return '104'
        if c in (45, 48):
            return '501'
        if c >= 95:
            return '302'
        if 71 <= c <= 77 or c in (85, 86):
            return '400'
        return '305'

    async def _wc_wx_pull(sess, tz, lat, lon):
        """经网关查这个城市的天气（/kiosk/weather?ll=，Open-Meteo），换成页面要的格式。"""
        slot = wc_wx.setdefault(tz, {})
        if hub_http is None:
            slot['fail_at'] = time.monotonic()
            return
        async with wc_wx_sem:
            try:
                res = await hub_http(f'/kiosk/weather?ll={lat:.2f},{lon:.2f}')
            except Exception as e:
                res = {'ok': False, 'error': str(e)}
        w = res.get('weather') if isinstance(res, dict) and res.get('ok') else None
        mono, wall = time.monotonic(), time.time()
        if not isinstance(w, dict):
            was_bad = slot.get('fail_at')
            slot['fail_at'] = mono
            if was_bad is None:
                LOG.warning('worldclock weather %s: %s', tz, (res or {}).get('error') if isinstance(res, dict) else res)
            return
        day = w.get('is_day') != 0
        cur = _wc_wx_now({'temp': w.get('temp'), 'icon': _wc_qw_code(w.get('code'), day), 'text': w.get('text'),
                          'feels': w.get('feels'), 'humidity': w.get('humidity')}, wall)
        if cur:
            slot['now'], slot['now_at'] = cur, mono
        off = w.get('utc_offset') or 0
        hours, days = [], {}
        for h in (w.get('hours') or [])[:24]:
            with contextlib.suppress(AttributeError, TypeError, ValueError):
                t = _wc_num(h.get('temp'))
                at = dt.datetime.fromisoformat(str(h.get('at'))).replace(tzinfo=dt.timezone(dt.timedelta(seconds=off)))
                if t is not None:
                    hd = 6 <= at.hour < 19
                    hours.append([int(at.timestamp()), t, _wc_qw_code(h.get('code'), hd), ''])
        for d in (w.get('days') or [])[:3]:
            with contextlib.suppress(AttributeError):
                lo, hi = _wc_num(d.get('min')), _wc_num(d.get('max'))
                if lo is not None and hi is not None and d.get('iso'):
                    days[str(d['iso'])[:10]] = [lo, hi]
        if hours:
            slot['hours'] = hours
        if days:
            slot['days'] = days
        if hours and days:
            slot['fc_at'] = mono
        slot.pop('fail_at', None)

    def _wc_wx_item(slot):
        now_m, wall = time.monotonic(), time.time()
        out = {}
        if slot.get('now') and now_m - slot.get('now_at', -1e9) < 7200:
            out['now'] = slot['now']
        hours = [h for h in slot.get('hours') or [] if h[0] > wall - 3600]
        if hours:
            out['hours'] = hours
        if out and slot.get('days'):
            out['days'] = slot['days']
        return out

    def _wc_wx_home(det):
        """本地那张：主页的天气换成同样的格式。逐小时列表只写了几点，从取到的那一刻往后数。"""
        if not isinstance(det, dict) or not det.get('ok'):
            return {}
        at = int(det.get('updated') or 0)
        h_at = int(det.get('hourly_at') or at)
        out = {'now': _wc_wx_now(det.get('now'), at)}
        rows = [h for h in det.get('hourly') or [] if isinstance(h, dict)]
        for k in (0, 1, -1, 2):
            t0 = (h_at // 3600 + k) * 3600
            if rows and dt.datetime.fromtimestamp(t0, LOCAL_TZ).strftime('%H:%M') == rows[0].get('time'):
                hours = [[t0 + i * 3600, _wc_num(h.get('temp')), str(h.get('icon') or ''), str(h.get('text') or '')] for i, h in enumerate(rows)]
                out['hours'] = [h for h in hours if h[1] is not None and h[0] > time.time() - 3600]
                break
        days = {str(d.get('date') or ''): [_wc_num(d.get('min')), _wc_num(d.get('max'))] for d in det.get('daily') or [] if isinstance(d, dict)}
        out['days'] = {k: v for k, v in days.items() if None not in v}
        out = {k: v for k, v in out.items() if v}
        return {**out, 'city': str(det.get('city') or '')[:12]} if out else {}

    async def worldclock_weather_api(request):
        items, on = {}, _plg_on('worldclock') and _plg_on('weather')
        if on:
            sess, home_tz = request.app[SESSION], LOCAL_TZ.key
            data = await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_worldclock, False)
            cities, now_m, jobs, home_job = data['cities'], time.monotonic(), [], None
            for tz in cities:
                slot, ll = wc_wx.get(tz) or {}, _wc_latlon(tz)
                due = now_m - slot.get('now_at', -1e9) >= WC_WX_NOW_TTL or now_m - slot.get('fc_at', -1e9) >= WC_WX_FC_TTL
                if ll and due and now_m - slot.get('fail_at', -1e9) >= WC_WX_RETRY:
                    if tz not in wc_wx_busy:
                        wc_wx_busy[tz] = _spawn_bg(_wc_wx_pull(sess, tz, *ll))
                        wc_wx_busy[tz].add_done_callback(lambda _t, tz=tz: wc_wx_busy.pop(tz, None))
                    jobs.append(wc_wx_busy[tz])
            jobs += [home_job] if home_job else []
            if jobs:
                await asyncio.wait(jobs, timeout=7.0)      # 页面 9 秒超时；没等到的在后台查完，下次就有
            for tz in [t for t in wc_wx if t not in cities and t not in wc_wx_busy]:
                wc_wx.pop(tz, None)
            for tz in cities:
                it = _wc_wx_item(wc_wx.get(tz) or {})
                if False:
                    if home_job and home_job.done() and not home_job.cancelled() and not home_job.exception():
                        it = _wc_wx_home(home_job.result()[0])
                    else:
                        cached_home = (weather.detail_map.get(get_config_city()) or {}).get('data')
                        it = _wc_wx_home(cached_home) if cached_home else {}
                if it:
                    items[tz] = it
        raw = json.dumps({'ok': True, 'on': on, 'items': items}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        hdrs = {'ETag': _etag_of(raw), 'Cache-Control': 'no-store'}
        if etag_matches(request.headers.get('If-None-Match'), hdrs['ETag']):
            return web.Response(status=304, headers=hdrs)
        return web.Response(body=raw, content_type='application/json', charset='utf-8', headers=hdrs)

    # ---------- 闹钟留言：吃药提醒（和闹铃一样按 HH:MM 到点响铃语音播报 + 饭前饭后次数管理） ----------
    checkin_path = eff_state / 'med_checkins.json'
    checkin_lock = asyncio.Lock()
    med_alarm_retry = asyncio.Event()
    checkin_memo = {'data': None}
    LEGACY_SLOT_TIMES = {
        '早晨': '08:00', '早间': '08:00', '每日1次': '08:00',
        '中午': '12:30', '午间': '12:30',
        '晚上': '19:00', '晚间': '19:00',
        '睡前': '21:00',
    }
    VALID_MEALS = ('饭后', '饭前', '空腹', '睡前', '不限')
    HM_RE = re.compile(r'^([01]?\d|2[0-3]):([0-5]\d)$')

    def _checkin_day_str(now_dt: dt.datetime | None = None) -> str:
        # 凌晨 04:00 作为跨日分界，确保半夜睡前用药仍归入当天不串日
        cur = now_dt or dt.datetime.now(LOCAL_TZ)
        return (cur - dt.timedelta(hours=4)).date().isoformat()

    def _hm_eff_min(hm: str) -> int:
        m = HM_RE.match(str(hm or '').strip())
        if not m:
            return 8 * 60
        h, mi = int(m.group(1)), int(m.group(2))
        if h < 4:
            h += 24
        return h * 60 + mi

    def _now_eff_min(now_dt: dt.datetime) -> int:
        h = now_dt.hour + (24 if now_dt.hour < 4 else 0)
        return h * 60 + now_dt.minute

    def _infer_med_cat(title: str, raw_cat: str = '') -> str:
        c = str(raw_cat or '').strip()[:8]
        if c in ('med', 'eye', 'vit'):
            return c
        if any(k in title for k in ('眼', '阿托品', 'OK镜', '泪液', '鼻', '药膏', '外用')):
            return 'eye'
        if any(k in title for k in ('维', '钙', '叶黄素', '益生菌', 'DHA', '铁', '锌')):
            return 'vit'
        return 'med'

    def _norm_med_times(raw_times, raw_slots=None) -> list[str]:
        src = raw_times if isinstance(raw_times, list) and raw_times else (raw_slots if isinstance(raw_slots, list) else [])
        seen = []
        for x in src:
            s = str(x or '').strip()
            if s in LEGACY_SLOT_TIMES:
                s = LEGACY_SLOT_TIMES[s]
            m = HM_RE.match(s)
            if m:
                norm_hm = f'{int(m.group(1)):02d}:{int(m.group(2)):02d}'
                if norm_hm not in seen:
                    seen.append(norm_hm)
        seen.sort(key=_hm_eff_min)
        return seen[:4] or ['08:00', '19:00']

    def _norm_meal(raw_meal, legacy_note: str = '') -> str:
        meal = str(raw_meal or '').strip()[:8]
        if not meal and legacy_note:
            if '空腹' in legacy_note:
                meal = '空腹'
            elif '饭前' in legacy_note:
                meal = '饭前'
            elif '饭后' in legacy_note:
                meal = '饭后'
            elif '睡前' in legacy_note:
                meal = '睡前'
        return meal if meal in VALID_MEALS else '饭后'

    def _norm_cyc_and_days(raw_cyc, raw_days) -> tuple[str, int]:
        cyc = str(raw_cyc or '').strip()[:10]
        d = 0
        if not isinstance(raw_days, bool):
            with contextlib.suppress(TypeError, ValueError):
                d = int(str(raw_days or '0').replace('天', '').strip())
        if cyc == 'every':
            return 'every', max(2, min(90, d or 15))
        if cyc == 'course':
            return 'course', max(2, min(90, d or 3))
        if cyc == 'daily':
            return 'daily', 0
        if d >= 2:
            return 'course', min(90, d)
        return 'daily', 0

    def _pick_course_start_day(cyc: str, today_s: str, now_min: int, times: list[str]) -> str:
        if cyc == 'course' and times and all(_hm_eff_min(hm) < now_min - 20 for hm in times):
            return (dt.date.fromisoformat(today_s) + dt.timedelta(days=1)).isoformat()
        return today_s

    def _next_every_occurrence(start_day: str, days: int, hm: str, now_dt: dt.datetime) -> dt.date:
        eff_today = (now_dt - dt.timedelta(hours=4)).date()
        try:
            anchor = dt.date.fromisoformat(str(start_day or ''))
        except ValueError:
            anchor = eff_today
        step = max(2, min(90, int(days or 15)))
        m = HM_RE.match(str(hm or '08:00').strip())
        h, mi = (int(m.group(1)), int(m.group(2))) if m else (8, 0)
        day_off = dt.timedelta(days=1 if h < 4 else 0)
        cand_day = max(anchor, eff_today)
        rem = (cand_day - anchor).days % step
        if rem != 0:
            cand_day += dt.timedelta(days=(step - rem))
        fire_dt = dt.datetime.combine(cand_day + day_off, dt.time(h, mi), tzinfo=LOCAL_TZ)
        if fire_dt <= now_dt:
            cand_day += dt.timedelta(days=step)
            fire_dt = dt.datetime.combine(cand_day + day_off, dt.time(h, mi), tzinfo=LOCAL_TZ)
        return fire_dt.date()

    def _item_schedule_state(it: dict, today_s: str, now_dt: dt.datetime) -> tuple[bool, bool, str, str]:
        cyc = it.get('cyc') or 'daily'
        days = int(it.get('days') or 0)
        td = dt.date.fromisoformat(today_s)
        cal_today = now_dt.date()
        try:
            sd = dt.date.fromisoformat(str(it.get('start_day') or today_s))
        except ValueError:
            sd = td
        times = it.get('times') or ['08:00']
        if cyc == 'course' and days >= 2:
            idx = (td - sd).days + 1
            if idx < 1:
                diff_cal = (sd - cal_today).days
                s_tag = '今日开始' if diff_cal <= 0 else ('明日开始' if diff_cal == 1 else f'{sd.isoformat()[5:]}开始')
                r_tag = '今日响铃' if diff_cal <= 0 else ('明日响铃' if diff_cal == 1 else f'{sd.isoformat()[5:]} 响铃')
                return False, False, f'连吃{days}天·{s_tag}', r_tag
            if idx <= days:
                return True, False, f'连吃{days}天·第{idx}/{days}天', ''
            return False, True, f'已满{days}天', ''
        if cyc == 'every' and days >= 2:
            diff = (td - sd).days
            is_today = diff >= 0 and (diff % days == 0)
            nd = min(_next_every_occurrence(sd.isoformat(), days, hm, now_dt) for hm in times)
            d_left = (nd - cal_today).days
            nd_mmdd = nd.isoformat()[5:]
            if is_today:
                return True, False, f'{days}天1次·今日', f'{nd_mmdd} 响铃'
            w_txt = '今天' if d_left <= 0 else ('明天' if d_left == 1 else ('后天' if d_left == 2 else f'下次{nd_mmdd}'))
            return False, False, f'{days}天1次·{w_txt}', f'{nd_mmdd} 响铃'
        return True, False, '每天', ''

    def _med_alarm_texts(it: dict) -> tuple[str, str]:
        who = it.get('who') or '家人'
        title = it.get('title') or '吃药'
        meal = it.get('meal') or ''
        cyc = it.get('cyc') or 'daily'
        days = int(it.get('days') or 0)
        cyc_s = f'{days}天1次' if (cyc == 'every' and days >= 2) else (f'连吃{days}天' if (cyc == 'course' and days >= 2) else '')
        extra = '·'.join(x for x in (meal if meal and meal != '不限' else '', cyc_s) if x)
        label = f"{MED_ALARM_PREFIX}{who} {title}" + (f"（{extra}）" if extra else "")
        verb = '用' if it.get('cat') == 'eye' else '吃'
        say_parts = [f"吃药提醒，该给{who}{verb}{title}啦"]
        if meal and meal != '不限':
            say_parts.append(f"{meal}{'使用' if verb == '用' else '服用'}")
        return label[:60], '，'.join(say_parts)[:180]

    def _default_checkins() -> dict:
        return {
            'version': 4,
            'items': [],
            'logs': {},
        }

    AID_KEY_RE = re.compile(r'^(?:\d{4}-\d{2}-\d{2}\|)?([01]?\d|2[0-3]):([0-5]\d)$')

    def _norm_med_item(it: dict, idx: int) -> dict | None:
        if not isinstance(it, dict):
            return None
        cid = re.sub(r'[^a-zA-Z0-9_-]', '', str(it.get('id') or f'c{idx + 1}'))[:16] or f'c{idx + 1}'
        title = str(it.get('title') or '').strip()[:20]
        if not title:
            return None
        who = str(it.get('who') or '大宝').strip()[:8] or '大宝'
        cat = _infer_med_cat(title, str(it.get('cat') or ''))
        times = _norm_med_times(it.get('times'), it.get('slots'))
        meal = _norm_meal(it.get('meal'), str(it.get('note') or '').strip())
        cyc, days = _norm_cyc_and_days(it.get('cyc'), it.get('days'))
        enabled = bool(it.get('enabled', True))
        course_done = bool(it.get('course_done', False))
        raw_sd = str(it.get('start_day') or it.get('created_day') or '').strip()
        start_day = raw_sd if re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw_sd) else _checkin_day_str()
        raw_aids = it.get('alarm_ids') if isinstance(it.get('alarm_ids'), dict) else {}
        alarm_ids = {}
        for k, v in raw_aids.items():
            if isinstance(k, str) and AID_KEY_RE.match(k) and isinstance(v, int) and not isinstance(v, bool):
                alarm_ids[k] = v
        out = {
            'id': cid, 'title': title, 'who': who, 'cat': cat,
            'meal': meal, 'cyc': cyc, 'days': days, 'start_day': start_day,
            'course_done': course_done,
            'times': times, 'slots': times,
            'enabled': enabled, 'alarm_ids': alarm_ids,
        }
        if isinstance(it.get('alarm_say'), str):
            out['alarm_say'] = it['alarm_say'][:180]
        if isinstance(it.get('created_day'), str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', it['created_day']):
            out['created_day'] = it['created_day']
            with contextlib.suppress(TypeError, ValueError):
                out['created_min'] = int(it.get('created_min') or 0)
        return out

    checkin_ver_box = {'ver': 1}
    checkin_sum_memo = {'key': None, 'val': None}
    checkin_pub_memo = {'key': None, 'etag': None, 'body': None}
    checkin_memo_lock = threading.Lock()

    def _load_checkins() -> dict:
        with checkin_memo_lock:
            if checkin_memo['data'] is not None:
                return checkin_memo['data']
            try:
                raw = json.loads(_read_regular_bytes(checkin_path, 262144, private=True).decode('utf-8'))
                if not isinstance(raw, dict) or not isinstance(raw.get('items'), list):
                    raise ValueError('bad checkins')
                items = []
                for idx, it in enumerate(raw['items'][:16]):
                    ni = _norm_med_item(it, idx)
                    if ni is not None:
                        items.append(ni)
                raw_logs = raw.get('logs') if isinstance(raw.get('logs'), dict) else {}
                logs = {}
                for d_k in sorted(raw_logs.keys())[-14:]:
                    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(d_k)) and isinstance(raw_logs[d_k], dict):
                        logs[str(d_k)] = {
                            str(k)[:28]: str(v)[:8]
                            for k, v in list(raw_logs[d_k].items())[:64]
                            if isinstance(k, str) and isinstance(v, str)
                        }
                data = {'version': 4, 'items': items, 'logs': logs}
            except Exception:
                def_d = _default_checkins()
                data = {'version': 4, 'items': [_norm_med_item(x, i) for i, x in enumerate(def_d['items'])], 'logs': {}}
            checkin_memo['data'] = data
            checkin_ver_box['ver'] += 1
            return data

    def _clone_checkins(src: dict) -> dict:
        return {
            'version': 4,
            'items': [
                {
                    **it,
                    'times': list(it.get('times') or ()),
                    'slots': list(it.get('slots') or ()),
                    'alarm_ids': dict(it.get('alarm_ids') or {}),
                }
                for it in src.get('items', [])
            ],
            'logs': {d: dict(m) for d, m in (src.get('logs') or {}).items()},
        }

    async def _save_checkins(data: dict):
        if isinstance(data.get('logs'), dict) and len(data['logs']) > 14:
            keep = sorted(data['logs'].keys())[-14:]
            data['logs'] = {k: data['logs'][k] for k in keep}
        await asyncio.get_running_loop().run_in_executor(_IO_POOL, _write_private_json, checkin_path, data)
        with checkin_memo_lock:
            checkin_memo['data'] = data
            checkin_ver_box['ver'] += 1

    def _want_live_med_alarms() -> bool:
        return os.environ.get('TOOLBOX_LIVE_ALARMS', '1') == '1'   # 吃药提醒建成客户端的闹钟（测试时关掉）

    def _expire_courses_in_data(data: dict, today_s: str, now_dt: dt.datetime) -> bool:
        changed = False
        for it in data.get('items', []):
            if it.get('enabled', True) and it.get('cyc') == 'course' and int(it.get('days') or 0) >= 2:
                _, expired, _, _ = _item_schedule_state(it, today_s, now_dt)
                if expired:
                    it['enabled'] = False
                    it['course_done'] = True
                    changed = True
        return changed

    async def _sync_med_client_alarms(session, data: dict) -> bool:
        if not _want_live_med_alarms():
            return False
        if session is None or session.closed:
            med_alarm_retry.set()
            return False
        al_raw = await _get_json(session, f'{CLIENT_API}/api/alarms', 2.5)
        if not isinstance(al_raw, dict) or not isinstance(al_raw.get('items'), list):
            med_alarm_retry.set()
            return False
        existing_by_id = {}
        for x in al_raw['items']:
            if isinstance(x, dict) and isinstance(x.get('id'), int):
                existing_by_id[x['id']] = x
        keep_ids = set()
        changed = False
        incomplete = False
        now_dt = dt.datetime.now(LOCAL_TZ)
        today_s = _checkin_day_str(now_dt)
        if _expire_courses_in_data(data, today_s, now_dt):
            changed = True
        for it in data.get('items', []):
            old_map = dict(it.get('alarm_ids') or {})
            new_map = {}
            if it.get('enabled', True):
                want_label, want_say = _med_alarm_texts(it)
                same_say = (it.get('alarm_say') or want_say) == want_say
                cyc = it.get('cyc') or 'daily'
                days = int(it.get('days') or 0)
                if cyc == 'every' and days >= 2:
                    sd_s = it.get('start_day') or today_s
                    for hm in it.get('times', []):
                        nd = _next_every_occurrence(sd_s, days, hm, now_dt)
                        mkey = f'{nd.isoformat()}|{hm}'
                        aid = old_map.get(mkey)
                        ex = existing_by_id.get(aid) if aid is not None else None
                        if ex is not None and ex.get('label') == want_label and same_say:
                            new_map[mkey] = aid
                            keep_ids.add(aid)
                        else:
                            st_c, res_c = await _post_json(session, f'{CLIENT_API}/api/alarms/create', {
                                'kind': 'reminder',
                                'date': nd.isoformat(),
                                'time': hm,
                                'label': want_label,
                                'say': want_say,
                            }, 4.0)
                            created_id = (res_c.get('item') or {}).get('id') if (st_c == 200 and isinstance(res_c, dict)) else None
                            if isinstance(created_id, int):
                                new_map[mkey] = created_id
                                keep_ids.add(created_id)
                                changed = True
                            else:
                                incomplete = True
                else:
                    for hm in it.get('times', []):
                        aid = old_map.get(hm)
                        ex = existing_by_id.get(aid) if aid is not None else None
                        if ex is not None and ex.get('label') == want_label and same_say:
                            new_map[hm] = aid
                            keep_ids.add(aid)
                        else:
                            st_c, res_c = await _post_json(session, f'{CLIENT_API}/api/alarms/create', {
                                'kind': 'reminder',
                                'time': hm,
                                'repeat': 'daily',
                                'label': want_label,
                                'say': want_say,
                            }, 4.0)
                            created_id = (res_c.get('item') or {}).get('id') if (st_c == 200 and isinstance(res_c, dict)) else None
                            if isinstance(created_id, int):
                                new_map[hm] = created_id
                                keep_ids.add(created_id)
                                changed = True
                            else:
                                incomplete = True
                if it.get('alarm_say') != want_say:
                    it['alarm_say'] = want_say
                    changed = True
            if new_map != old_map:
                it['alarm_ids'] = new_map
                changed = True
        for eid, ex in existing_by_id.items():
            if str(ex.get('label') or '').startswith(MED_ALARM_PREFIX) and eid not in keep_ids:
                status, reply = await _post_json(session, f'{CLIENT_API}/api/alarms/delete', {'id': eid}, 3.0)
                if status == 200 and isinstance(reply, dict):
                    changed |= reply.get('ok') is True
                else:
                    incomplete = True
        if incomplete:
            med_alarm_retry.set()
        else:
            med_alarm_retry.clear()
        if changed:
            alarms_memo['at'] = -1e9
            alarms_etag_box.update(etag=None, data=None)
            alarms_full_etag_box.update(etag=None, data=None)
        return changed

    def _fmt_med_slot_label(it: dict, hm: str, prefix_date: str = '') -> str:
        who = it.get('who') or ''
        who_p = f'{who} ' if who and who not in ('全家', '孩子') else ''
        meal = it.get('meal') or ''
        meal_s = f'（{meal}）' if meal and meal != '不限' else ''
        dp = f'{prefix_date} ' if prefix_date else ''
        return f"{dp}{hm} {who_p}{it['title']}{meal_s}"

    def _checkins_public(include_recent7: bool = True, now_dt=None) -> dict:
        data = _load_checkins()
        if now_dt is None:
            now_dt = dt.datetime.now(LOCAL_TZ)
        today_s = _checkin_day_str(now_dt)
        now_min = _now_eff_min(now_dt)
        today_log = data['logs'].get(today_s) or {}
        total_slots = 0
        done_slots = 0
        due_now = 0
        due_candidates = []
        upcoming_candidates = []
        future_day_candidates = []
        due_slots_map = {}
        pub_items = []
        for it in data['items']:
            en = bool(it.get('enabled', True))
            c_day = it.get('created_day')
            c_min = int(it.get('created_min') or 0)
            times = it.get('times') or ['08:00']
            cyc = it.get('cyc') or 'daily'
            days = int(it.get('days') or 0)
            active_today, expired, day_badge, next_short = _item_schedule_state(it, today_s, now_dt)
            if expired:
                en = False
            pub_items.append({
                'id': it['id'], 'title': it['title'], 'who': it['who'], 'cat': it['cat'],
                'meal': it.get('meal') or '饭后',
                'cyc': cyc, 'days': days, 'start_day': it.get('start_day') or today_s,
                'day_badge': day_badge, 'next_short': next_short,
                'active_today': active_today, 'course_done': bool(it.get('course_done') or expired),
                'times': times, 'slots': times, 'enabled': en,
            })
            if not en:
                continue
            if not active_today:
                for hm in times:
                    k = f"{it['id']}|{hm}"
                    due_slots_map[k] = False
                    if today_log.get(k):
                        total_slots += 1
                        done_slots += 1
                if cyc == 'every' and days >= 2:
                    nd = _next_every_occurrence(it.get('start_day') or today_s, days, times[0], now_dt)
                    future_day_candidates.append((nd.isoformat(), times[0], _fmt_med_slot_label(it, times[0], nd.isoformat()[5:])))
                elif cyc == 'course':
                    sd_s = it.get('start_day') or today_s
                    try:
                        sd_d = dt.date.fromisoformat(sd_s)
                        diff_cal = (sd_d - now_dt.date()).days
                        c_day_lbl = '今日' if diff_cal <= 0 else ('明日' if diff_cal == 1 else sd_s[5:])
                    except ValueError:
                        c_day_lbl = '明日'
                    future_day_candidates.append((sd_s, times[0], _fmt_med_slot_label(it, times[0], c_day_lbl)))
                continue
            for hm in times:
                k = f"{it['id']}|{hm}"
                slot_min = _hm_eff_min(hm)
                if c_day == today_s and slot_min < c_min - 20 and not today_log.get(k):
                    due_slots_map[k] = False
                    if cyc == 'every' and days >= 2:
                        nd = _next_every_occurrence(it.get('start_day') or today_s, days, hm, now_dt)
                        future_day_candidates.append((nd.isoformat(), hm, _fmt_med_slot_label(it, hm, nd.isoformat()[5:])))
                    continue
                total_slots += 1
                is_due = now_min >= slot_min
                due_slots_map[k] = is_due
                if today_log.get(k):
                    done_slots += 1
                else:
                    lbl = _fmt_med_slot_label(it, hm)
                    if is_due:
                        due_now += 1
                        due_candidates.append((slot_min, lbl))
                    else:
                        upcoming_candidates.append((slot_min, lbl))
        due_candidates.sort(key=lambda x: x[0])
        upcoming_candidates.sort(key=lambda x: x[0])
        future_day_candidates.sort(key=lambda x: (x[0], x[1]))
        due_label = due_candidates[0][1] if due_candidates else ''
        next_label = due_label or (upcoming_candidates[0][1] if upcoming_candidates else (future_day_candidates[0][2] if future_day_candidates else ''))
        next_slot_min = upcoming_candidates[0][0] if upcoming_candidates else 9999
        recent7 = []
        if include_recent7:
            base_date = dt.date.fromisoformat(today_s)
            hist_items = [it for it in pub_items if it.get('enabled', True) or it.get('course_done')]
            for delta in range(6, -1, -1):
                ds = (base_date - dt.timedelta(days=delta)).isoformat()
                dlog = data['logs'].get(ds) or {}
                day_tot = 0
                day_cnt = 0
                for it in hist_items:
                    if ds == today_s and not it.get('enabled', True):
                        act_d, exp_d = False, True
                    else:
                        act_d, exp_d, _, _ = _item_schedule_state(it, ds, now_dt)
                    if act_d and not exp_d:
                        day_tot += len(it.get('times') or ())
                    for hm in (it.get('times') or ()):
                        if dlog.get(f"{it['id']}|{hm}"):
                            day_cnt += 1
                recent7.append({'day': ds[5:], 'done': day_cnt, 'total': max(day_tot, day_cnt)})
        return {
            'ok': True,
            'today': today_s,
            'total': total_slots,
            'done': done_slots,
            'pending': max(0, total_slots - done_slots),
            'due_now': due_now,
            'due_label': due_label,
            'next_label': next_label,
            'due_map': due_slots_map,
            'items': pub_items,
            'today_log': today_log,
            'recent7': recent7,
            '_next_slot_min': next_slot_min,
        }

    def _checkins_summary(now_dt=None) -> dict:
        data = _load_checkins()
        if now_dt is None:
            now_dt = dt.datetime.now(LOCAL_TZ)
        today_s = _checkin_day_str(now_dt)
        if not _plg_on('checkins'):
            return {'day': today_s, 'total': 0, 'done': 0, 'pending': 0, 'due_now': 0, 'due_label': '', 'next_label': '', 'item_count': 0}
        now_min = _now_eff_min(now_dt)
        prev_k = checkin_sum_memo['key']
        if (
            prev_k is not None
            and checkin_sum_memo['val'] is not None
            and prev_k[0] == checkin_ver_box['ver']
            and prev_k[1] == today_s
            and prev_k[2] <= now_min < prev_k[3]
        ):
            return checkin_sum_memo['val']
        if not data['items']:
            res = {'day': today_s, 'total': 0, 'done': 0, 'pending': 0, 'due_now': 0, 'due_label': '', 'next_label': '', 'item_count': 0}
            checkin_sum_memo['key'] = (checkin_ver_box['ver'], today_s, now_min, 9999)
            checkin_sum_memo['val'] = res
            return res
        pub = _checkins_public(include_recent7=False, now_dt=now_dt)
        res = {
            'day': pub['today'],
            'total': pub['total'],
            'done': pub['done'],
            'pending': pub['pending'],
            'due_now': pub['due_now'],
            'due_label': pub['due_label'],
            'next_label': pub['next_label'],
            'item_count': len(pub['items']),
        }
        checkin_sum_memo['key'] = (checkin_ver_box['ver'], today_s, now_min, pub['_next_slot_min'])
        checkin_sum_memo['val'] = res
        return res

    async def checkins_api(request):
        if request.method == 'GET':
            if checkin_memo['data'] is None:
                await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_checkins)
            now_dt = dt.datetime.now(LOCAL_TZ)
            today_s = _checkin_day_str(now_dt)
            now_min = _now_eff_min(now_dt)
            prev_pk = checkin_pub_memo['key']
            if not (
                prev_pk is not None
                and checkin_pub_memo['body'] is not None
                and prev_pk[0] == checkin_ver_box['ver']
                and prev_pk[1] == today_s
                and prev_pk[2] <= now_min < prev_pk[3]
            ):
                pub = dict(_checkins_public(include_recent7=True, now_dt=now_dt))
                nxt_min = pub.pop('_next_slot_min', 9999)
                raw_b = json.dumps(pub, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                checkin_pub_memo['key'] = (checkin_ver_box['ver'], today_s, now_min, nxt_min)
                checkin_pub_memo['body'] = raw_b
                checkin_pub_memo['etag'] = f'"{hashlib.blake2b(raw_b, digest_size=8).hexdigest()}"'
            et = checkin_pub_memo['etag']
            hdrs = {'ETag': et, 'Cache-Control': 'no-store'}
            if etag_matches(request.headers.get('If-None-Match'), et):
                return web.Response(status=304, headers=hdrs)
            return web.Response(body=checkin_pub_memo['body'], content_type='application/json', charset='utf-8', headers=hdrs)
        if not _plg_on('checkins'):
            return _plg_off_resp('吃药打卡提醒插件已关闭')
        body = await body_of(request)
        act = str(body.get('action') or '').strip()
        need_alarm_sync = False
        async with checkin_lock:
            cur = _load_checkins() if checkin_memo['data'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_checkins)
            data = _clone_checkins(cur)
            now_dt = dt.datetime.now(LOCAL_TZ)
            today_s = _checkin_day_str(now_dt)
            tlog = data['logs'].setdefault(today_s, {})
            if _expire_courses_in_data(data, today_s, now_dt):
                need_alarm_sync = True
            if act in ('punch', 'unpunch'):
                cid = str(body.get('id') or '').strip()[:16]
                slot = str(body.get('slot') or '').strip()
                if slot in LEGACY_SLOT_TIMES:
                    slot = LEGACY_SLOT_TIMES[slot]
                it = next((x for x in data['items'] if x['id'] == cid), None)
                if not it or slot not in (it.get('times') or ()):
                    raise web.HTTPBadRequest()
                key = f'{cid}|{slot}'
                if act == 'punch':
                    tlog[key] = now_dt.strftime('%H:%M')
                    if it.get('cyc') == 'every' and int(it.get('days') or 0) >= 2:
                        act_td, _, _, _ = _item_schedule_state(it, today_s, now_dt)
                        if not act_td:
                            it['start_day'] = today_s
                            need_alarm_sync = True
                else:
                    tlog.pop(key, None)
            elif act == 'create':
                title = str(body.get('title') or '').strip()[:20]
                if not title:
                    return web.json_response({'ok': False, 'error': '请填写或选择药品名称'}, status=400)
                if len(data['items']) >= 16:
                    return web.json_response({'ok': False, 'error': '吃药提醒最多 16 项'}, status=400)
                who = str(body.get('who') or '大宝').strip()[:8] or '大宝'
                cat = _infer_med_cat(title, str(body.get('cat') or ''))
                times = _norm_med_times(body.get('times'), body.get('slots'))
                meal = _norm_meal(body.get('meal'), str(body.get('note') or '').strip())
                cyc, days = _norm_cyc_and_days(body.get('cyc'), body.get('days'))
                now_m = _now_eff_min(now_dt)
                start_day = _pick_course_start_day(cyc, today_s, now_m, times)
                cid = 'c' + secrets.token_hex(3)
                data['items'].append({
                    'id': cid, 'title': title, 'who': who, 'cat': cat,
                    'meal': meal, 'cyc': cyc, 'days': days,
                    'start_day': start_day, 'course_done': False,
                    'times': times, 'slots': times,
                    'enabled': True, 'alarm_ids': {},
                    'created_day': today_s, 'created_min': now_m,
                })
                need_alarm_sync = True
            elif act == 'update':
                cid = str(body.get('id') or '').strip()[:16]
                it = next((x for x in data['items'] if x['id'] == cid), None)
                if not it:
                    return web.json_response({'ok': False, 'error': '未找到该吃药提醒'}, status=404)
                title = str(body.get('title') or it['title']).strip()[:20]
                if not title:
                    return web.json_response({'ok': False, 'error': '请填写药品名称'}, status=400)
                it['title'] = title
                if 'who' in body:
                    it['who'] = str(body.get('who') or '大宝').strip()[:8] or '大宝'
                it['cat'] = _infer_med_cat(title, str(body.get('cat') or ''))
                if 'times' in body or 'slots' in body:
                    new_times = _norm_med_times(body.get('times'), body.get('slots'))
                    it['times'] = new_times
                    it['slots'] = new_times
                    for d_map in data['logs'].values():
                        for k in [k for k in d_map if k.startswith(f'{cid}|') and k.split('|', 1)[1] not in new_times]:
                            d_map.pop(k, None)
                if 'meal' in body or 'note' in body:
                    it['meal'] = _norm_meal(body.get('meal', it.get('meal')), str(body.get('note') or '').strip())
                if 'cyc' in body or 'days' in body:
                    cyc, days = _norm_cyc_and_days(body.get('cyc', it.get('cyc')), body.get('days', it.get('days')))
                    it['cyc'] = cyc
                    it['days'] = days
                    it['start_day'] = _pick_course_start_day(cyc, today_s, _now_eff_min(now_dt), it['times'])
                    it['course_done'] = False
                    if 'enabled' not in body:
                        it['enabled'] = True
                if 'enabled' in body:
                    it['enabled'] = bool(body.get('enabled'))
                need_alarm_sync = True
            elif act == 'toggle':
                cid = str(body.get('id') or '').strip()[:16]
                it = next((x for x in data['items'] if x['id'] == cid), None)
                if not it:
                    raise web.HTTPBadRequest()
                new_en = bool(body['enabled']) if 'enabled' in body else (not bool(it.get('enabled', True)))
                it['enabled'] = new_en
                if new_en:
                    it['course_done'] = False
                    if (it.get('cyc') or 'daily') in ('course', 'every'):
                        it['start_day'] = _pick_course_start_day(it['cyc'], today_s, _now_eff_min(now_dt), it['times'])
                need_alarm_sync = True
            elif act == 'delete':
                cid = str(body.get('id') or '').strip()[:16]
                data['items'] = [x for x in data['items'] if x['id'] != cid]
                for d_map in data['logs'].values():
                    for k in [k for k in d_map if k.startswith(f'{cid}|')]:
                        d_map.pop(k, None)
                need_alarm_sync = True
            elif act == 'reset_today':
                data['logs'][today_s] = {}
            else:
                raise web.HTTPBadRequest()
            if need_alarm_sync:
                with contextlib.suppress(Exception):
                    await _sync_med_client_alarms(request.app[SESSION], data)
            await _save_checkins(data)
            _forget_state()
            return web.json_response(_checkins_public())

    med_reconcile_task = {'t': None}

    async def _boot_med_alarm_reconcile(app_inst):
        if not _want_live_med_alarms():
            return
        async def _loop():
            first = True
            tick = 0
            while True:
                if first:
                    await asyncio.sleep(2.5)
                else:
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(med_alarm_retry.wait(), timeout=180.0)
                    if med_alarm_retry.is_set():
                        await asyncio.sleep(15.0)
                if first:
                    _trim_idle_heap()
                tick += 1
                if not checkin_path.is_file():
                    med_alarm_retry.clear()
                    first = False
                    continue
                with contextlib.suppress(Exception):
                    now_dt = dt.datetime.now(LOCAL_TZ)
                    today_s = _checkin_day_str(now_dt)
                    cur_mem = _load_checkins() if checkin_memo['data'] is not None else await asyncio.get_running_loop().run_in_executor(_IO_POOL, _load_checkins)
                    has_enabled = any(x.get('enabled', True) for x in cur_mem.get('items', []))
                    need_run = first or med_alarm_retry.is_set() or (has_enabled and tick % 20 == 0)
                    if not need_run:
                        for x in cur_mem.get('items', []):
                            if not x.get('enabled', True):
                                continue
                            if x.get('cyc') == 'course' and int(x.get('days') or 0) >= 2:
                                _, exp, _, _ = _item_schedule_state(x, today_s, now_dt)
                                if exp:
                                    need_run = True
                                    break
                            elif x.get('cyc') == 'every' and int(x.get('days') or 0) >= 2:
                                sd_s = x.get('start_day') or today_s
                                amap = x.get('alarm_ids') or {}
                                for hm in x.get('times', []):
                                    nd = _next_every_occurrence(sd_s, int(x['days']), hm, now_dt)
                                    if f'{nd.isoformat()}|{hm}' not in amap:
                                        need_run = True
                                        break
                                if need_run:
                                    break
                    first = False
                    if need_run:
                        async with checkin_lock:
                            # A foreground edit can finish while the reconciler waits for the lock.
                            data = _clone_checkins(await _io(_load_checkins))
                            if await _sync_med_client_alarms(app_inst.get(SESSION), data):
                                await _save_checkins(data)
                                _forget_state()
        med_reconcile_task['t'] = asyncio.create_task(_loop())

    async def _stop_med_alarm_reconcile(_app_inst):
        t = med_reconcile_task.get('t')
        if t is not None:
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t

    async def _trim_home_boot_heap(_app_inst):
        def _trim():
            with contextlib.suppress(Exception):
                import ctypes, gc
                gc.collect()
                ctypes.CDLL('libc.so.6').malloc_trim(0)
        asyncio.get_running_loop().call_later(2.0, _trim)

    app.on_startup.append(_boot_med_alarm_reconcile)
    app.on_startup.append(_trim_home_boot_heap)
    app.on_cleanup.append(_stop_med_alarm_reconcile)

    app.router.add_get('/api/home/dict', get_dict_lookup)
    app.router.add_get('/api/home/dict/tts', get_dict_tts)
    app.router.add_get('/api/home/dict/ipa/{id}', get_dict_ipa)
    app.router.add_get('/api/home/fx', get_fx_rates)
    app.router.add_get('/api/home/vocab', vocab_api)
    app.router.add_post('/api/home/vocab', vocab_api)
    app.router.add_get('/api/home/schedules', schedules_api)
    app.router.add_post('/api/home/schedules', schedules_api)
    app.router.add_get('/api/home/worldclock', worldclock_api)
    app.router.add_post('/api/home/worldclock', worldclock_api)
    app.router.add_get('/api/home/worldclock/weather', worldclock_weather_api)
    app.router.add_get('/api/home/checkins', checkins_api)
    app.router.add_post('/api/home/checkins', checkins_api)


    async def preflight(_request):
        return web.Response(status=204)

    return app
