"""[xiaozhi-hub] 到 Edge 语音合成的长连接：开口说话时就建好，合成时边收边给。

edge_tts 每合成一句都新建一次连接（TLS 加握手约 0.7 秒），而且原来要等整句收完才开始播。
这里一条连接连着合成多句，实测第一块声音从约 1 秒降到 0.25 秒。

- 每个对话连接（ConnectionHandler）一个 EdgeLink，合成线程一次只合成一句。
- warm()：听到说话时调，后台建好一条备着；已经有了、正在建、刚失败过都不做事，可以每帧都调。
- 空闲 IDLE_KEEP 秒自己关掉（Edge 那边 30～55 秒会断），平时不占连接。
- 出任何错都抛异常：调用方（tts/base.py）退回 edge_tts 原来的整段合成。

连接都在网关的事件循环里收发；stream() 给合成线程用，中间隔一个队列。
消息格式用 edge_tts 自己的函数拼（requirements.txt 固定了版本）；哪天它们改名了，SUPPORTED 变 False，自动走原来的路。
"""

import asyncio
import queue
import time

import aiohttp

from config.logger import setup_logging

try:
    from xml.sax.saxutils import escape

    from edge_tts.communicate import (
        _SSL_CTX,
        TTSConfig,
        connect_id,
        date_to_string,
        mkssml,
        remove_incompatible_characters,
        ssml_headers_plus_data,
    )
    from edge_tts.constants import SEC_MS_GEC_VERSION, WSS_HEADERS, WSS_URL
    from edge_tts.drm import DRM

    SUPPORTED = True
except ImportError:
    SUPPORTED = False

TAG = __name__
logger = setup_logging()

SAMPLE_RATE = 24000     # audio-24khz-48kbitrate-mono-mp3
MAX_BYTES = 4096        # 一次请求最多这么多字节的文字（edge_tts 超过就拆开）
IDLE_KEEP = 25          # 空闲这么久就关
RETRY_AFTER = 10        # 没连上：这么久以后 warm() 才再试
CONNECT_TIMEOUT = 5
FIRST_TIMEOUT = 3.0     # 这么久没有第一块声音就算失败（正常 0.25 秒，现连一条约 1 秒）
NEXT_TIMEOUT = 3.0      # 两块声音之间

_CONFIG = (
    "Content-Type:application/json; charset=utf-8\r\nPath:speech.config\r\n\r\n"
    '{"context":{"synthesis":{"audio":{"metadataoptions":{'
    '"sentenceBoundaryEnabled":"false","wordBoundaryEnabled":"false"},'
    '"outputFormat":"audio-24khz-48kbitrate-mono-mp3"}}}}\r\n'
)


def build_ssml(text: str, voice: str, rate: str, volume: str, pitch: str) -> str:
    """一句话的 SSML；太长（要拆成几次请求）时抛 ValueError。"""
    body = escape(remove_incompatible_characters(text))
    if not body.strip() or len(body.encode("utf-8")) > MAX_BYTES:
        raise ValueError("空的或者太长")
    return mkssml(TTSConfig(voice, rate, volume, pitch, "SentenceBoundary"), body)


class _Socket:
    """一条连好的连接。"""

    def __init__(self, session, ws):
        self.session, self.ws, self.reused = session, ws, False

    @classmethod
    async def open(cls):
        session = aiohttp.ClientSession(
            trust_env=True, timeout=aiohttp.ClientTimeout(total=None, sock_connect=CONNECT_TIMEOUT))
        try:
            ws = await asyncio.wait_for(cls._connect(session), CONNECT_TIMEOUT)
            await ws.send_str(f"X-Timestamp:{date_to_string()}\r\n{_CONFIG}")
            return cls(session, ws)
        except BaseException:
            await session.close()
            raise

    @staticmethod
    async def _connect(session):
        for again in (True, False):
            try:
                return await session.ws_connect(
                    f"{WSS_URL}&ConnectionId={connect_id()}&Sec-MS-GEC={DRM.generate_sec_ms_gec()}"
                    f"&Sec-MS-GEC-Version={SEC_MS_GEC_VERSION}",
                    compress=15, headers=DRM.headers_with_muid(WSS_HEADERS), ssl=_SSL_CTX)
            except aiohttp.ClientResponseError as e:
                if e.status != 403 or not again:
                    raise
                DRM.handle_client_response_error(e)     # 本机时钟偏了：按服务器的时间算签名再试一次

    async def say(self, ssml):
        """合成一句，一块一块给 MP3。正常结束后这条连接还能接着用。"""
        await self.ws.send_str(ssml_headers_plus_data(connect_id(), date_to_string(), ssml))
        async for msg in self.ws:
            if msg.type == aiohttp.WSMsgType.BINARY:
                size = int.from_bytes(msg.data[:2], "big")      # 开头两字节是消息头长度
                if b"Path:audio" not in msg.data[2 : 2 + size]:
                    raise ConnectionError("收到的不是声音")
                if len(msg.data) > 2 + size:
                    yield msg.data[2 + size :]
            elif msg.type == aiohttp.WSMsgType.TEXT:
                if "Path:turn.end" in msg.data:
                    return
            else:
                break
        raise ConnectionError("合成到一半连接断了")

    async def close(self):
        try:
            await self.ws.close()
        finally:
            await self.session.close()


class EdgeLink:
    def __init__(self):
        self._idle = None           # 备着的 _Socket
        self._opening = None        # 正在建的 Task
        self._expire = None         # 到点关掉备着的那条
        self._failed_at = None
        self._closed = False
        self._tasks = set()

    # ---- 事件循环线程里调 ----

    def warm(self):
        """备好一条连接。没有要做的就立即返回。"""
        if self._closed or self._idle or self._opening:
            return
        if self._failed_at is not None and time.monotonic() - self._failed_at < RETRY_AFTER:
            return
        self._opening = asyncio.get_running_loop().create_task(self._open_spare())

    async def _open_spare(self):
        try:
            self._put_back(await _Socket.open())
            self._failed_at = None
        except Exception as e:  # noqa: BLE001 —— 备不上就算了，合成时再连
            self._failed_at = time.monotonic()
            logger.bind(tag=TAG).info(f"语音合成的连接没提前建好（用到时再连）：{type(e).__name__} {e}")
        finally:
            self._opening = None

    def _put_back(self, sock):
        if self._closed or self._idle:
            self._drop(sock)
            return
        self._idle = sock
        self._expire = asyncio.get_running_loop().call_later(IDLE_KEEP, self._discard_idle)

    def _discard_idle(self):
        sock = self._pop_idle()
        if sock:
            self._drop(sock)

    def _pop_idle(self):
        sock, self._idle = self._idle, None
        if self._expire:
            self._expire.cancel()
            self._expire = None
        return sock

    def _drop(self, sock):
        """后台关掉（关闭要等对方回应，不拖住合成）。"""
        task = asyncio.get_running_loop().create_task(self._close_quietly(sock))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @staticmethod
    async def _close_quietly(sock):
        try:
            await asyncio.wait_for(sock.close(), 3)
        except Exception:  # noqa: BLE001
            pass

    async def _take(self):
        if self._opening:
            # shield：这一句被打断时，正在建的那条留给下一句
            await asyncio.shield(self._opening)
        sock = self._pop_idle()
        if sock and not sock.ws.closed:
            sock.reused = True
            return sock
        if sock:
            self._drop(sock)
        return await _Socket.open()

    async def _pump(self, ssml, out: queue.Queue):
        """合成一句放进 out；备着的那条已经被对方断开时（还没出声）换一条新的重来。"""
        try:
            while True:
                sock, got = await self._take(), False
                try:
                    async for chunk in sock.say(ssml):
                        got = True
                        out.put(chunk)
                    if not got:
                        raise ConnectionError("没有收到声音")
                except BaseException as e:
                    self._drop(sock)
                    if isinstance(e, Exception) and sock.reused and not got:
                        continue
                    raise
                self._put_back(sock)
                return
        finally:
            out.put(None)

    async def close(self):
        self._closed = True
        if self._opening:
            self._opening.cancel()
        self._discard_idle()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    # ---- 合成线程里调 ----

    def stream(self, loop, ssml):
        """一块一块给 MP3，出错、太久没有声音时抛异常。提前停下（打断）时这条连接作废。"""
        out = queue.Queue()
        future = asyncio.run_coroutine_threadsafe(self._pump(ssml, out), loop)
        try:
            timeout = FIRST_TIMEOUT
            while True:
                try:
                    chunk = out.get(timeout=timeout)
                except queue.Empty:
                    raise TimeoutError(f"{timeout:g} 秒没有收到声音") from None
                if chunk is None:
                    future.result(timeout=1)    # 出过错就在这里抛出来
                    return
                yield chunk
                timeout = NEXT_TIMEOUT
        finally:
            if not future.done():
                future.cancel()
