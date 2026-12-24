"""[xiaozhi-hub] 边合成边播：放出去的和整段合成一样；断了、打断了都不丢不重；连接复用、断线重连、空闲就关。"""
import asyncio
import queue
import shutil
import subprocess
import threading
import time
from types import SimpleNamespace

import aiohttp
import numpy as np
import pytest
from aiohttp import web

import core.providers.tts.base as tts_base
from core.providers.tts.base import TTSProviderBase
from core.providers.tts.dto.dto import SentenceType
from core.utils import edge_link, mp3_decode, pcm_gain, tts_phrase_cache
from core.utils.opus_encoder_utils import OpusEncoderUtils

RATE = 24000
needs_mp3 = pytest.mark.skipif(not mp3_decode.available() or not shutil.which("ffmpeg"), reason="需要 libmpg123 和 ffmpeg")


def speechlike(seconds=2.0, loud=0.8):
    t = np.arange(int(RATE * seconds)) / RATE
    x = loud * np.sin(2 * np.pi * 220 * t) * (0.3 + 0.7 * np.abs(np.sin(2 * np.pi * 3 * t)))
    return np.round(x * 32767).astype(np.int16).tobytes()


@pytest.fixture(scope="module")
def mp3():
    return subprocess.run(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "-",
                           "-b:a", "48k", "-f", "mp3", "-"], input=speechlike(), capture_output=True, check=True).stdout


def pieces(data, size):
    return [data[i : i + size] for i in range(0, len(data), size)]


@needs_mp3
@pytest.mark.parametrize("size", [100, 720, 5000])
def test_mp3_in_pieces_decodes_the_same(mp3, size):
    with mp3_decode.Mp3Stream() as d:
        got = b"".join(d.feed(p) for p in pieces(mp3, size))
        assert (d.rate, d.channels) == (RATE, 1)
    assert got == mp3_decode.decode_mp3(mp3, RATE)


@pytest.mark.parametrize("size", [2, 190, 192, 1000, 2880, 50000])
@pytest.mark.parametrize("gain", [1.0, 1.5, 2.0])
def test_gain_in_pieces_is_the_same(gain, size):
    pcm = speechlike(0.35) + b"\x05\x00" * 37          # 最后不足一块
    s = pcm_gain.GainStream(gain, RATE)
    got = b"".join([s.feed(p) for p in pieces(pcm, size)] + [s.finish()])
    a, b = (np.frombuffer(x, np.int16).astype(int) for x in (got, pcm_gain.apply_gain(pcm, gain, RATE)))
    assert len(a) == len(b) and np.abs(a - b).max() <= 1


def test_gain_of_nothing():
    s = pcm_gain.GainStream(1.5, RATE)
    assert s.feed(b"") == b"" and s.finish() == b""


class FakeTTS(TTSProviderBase):
    voice, post_gain = "v", 1.5

    def __init__(self, whole, chunks=None):
        super().__init__({}, True)
        self.audio_file_type = "mp3"
        self.whole, self.chunks, self.calls = whole, chunks, 0
        self.conn = SimpleNamespace(sample_rate=RATE, client_abort=False, sentence_id="s1", turn_marks={})
        self.current_sentence_id = "s1"
        self.opus_encoder = OpusEncoderUtils(sample_rate=RATE, channels=1, frame_size_ms=60)

    async def text_to_speak(self, text, output_file):
        self.calls += 1
        return self.whole

    def stream_mp3(self, text):
        return None if self.chunks is None else self.chunks(self)

    def run(self, text="今天多云，最高气温十二度，出门不用带伞"):
        self.to_tts_stream(text, opus_handler=self.handle_opus)
        items = []
        while not self.tts_audio_queue.empty():
            items.append(self.tts_audio_queue.get())
        assert all(i[3] == "s1" for i in items)
        return [i for i in items if i[0] is SentenceType.FIRST], [i[1] for i in items if i[0] is SentenceType.MIDDLE]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(tts_phrase_cache, "_cache", type(tts_phrase_cache._cache)())
    recorded = []
    monkeypatch.setattr(tts_base.health, "record", lambda kind, ok, t=None: recorded.append((kind, ok)))
    return recorded


@needs_mp3
def test_streamed_audio_is_the_same_as_whole(mp3, fresh):
    first0, whole = FakeTTS(mp3).run()
    tts = FakeTTS(mp3, lambda t: (p for p in pieces(mp3, 720)))
    first, streamed = tts.run()
    assert len(first) == 1 and first[0][2] == first0[0][2]
    assert streamed == whole and tts.calls == 0
    assert fresh == [("tts", True), ("tts", True)]
    assert "synth" in tts.conn.turn_marks


@needs_mp3
def test_first_sound_does_not_wait_for_the_rest(mp3):
    seen = []

    def chunks(t):
        for i, p in enumerate(pieces(mp3, 720)):
            if i == 3:
                seen.append(t.tts_audio_queue.qsize())
            yield p
    FakeTTS(mp3, chunks).run()
    assert seen[0] >= 2         # 才收了三块（0.36 秒），句首和声音已经放出去了


@needs_mp3
@pytest.mark.parametrize("good", [0, 6])
def test_broken_stream_goes_on_with_whole_synthesis(mp3, good, fresh):
    """断在出声前：整段重来。断在中间：接着已经放出去的往下放，不重复、不缺，句首只发一次。"""
    def chunks(t):
        yield from pieces(mp3, 720)[:good]
        raise ConnectionError("断了")
    _, whole = FakeTTS(mp3).run()
    tts = FakeTTS(mp3, chunks)
    first, got = tts.run()
    assert len(first) == 1 and tts.calls == 1
    assert len(got) == len(whole)
    assert fresh[-1] == ("tts", True)


@needs_mp3
@pytest.mark.parametrize("how", ["abort", "next turn"])
def test_interruption_stops_the_synthesis(mp3, how):
    closed = []

    def chunks(t):
        try:
            for i, p in enumerate(pieces(mp3, 720)):
                if i == 5:
                    if how == "abort":
                        t.conn.client_abort = True
                    else:
                        t.conn.sentence_id = "s2"
                yield p
        finally:
            closed.append(True)
    _, whole = FakeTTS(mp3).run()
    tts = FakeTTS(mp3, chunks)
    _, got = tts.run()
    assert 0 < len(got) < len(whole) and tts.calls == 0 and closed == [True]


@needs_mp3
def test_short_phrases_are_cached_from_the_stream(mp3):
    asked = []
    tts = FakeTTS(mp3, lambda t: asked.append(1) or (p for p in pieces(mp3, 720)))
    _, a = tts.run("好的我看一下")
    first, b = tts.run("好的我看一下")
    assert len(asked) == 1 and tts.calls == 0 and len(first) == 1 and len(a) == len(b)


@needs_mp3
def test_wrong_rate_falls_back(mp3):
    tts = FakeTTS(mp3, lambda t: (p for p in pieces(mp3, 720)))
    tts.conn.sample_rate = 16000
    tts.opus_encoder = OpusEncoderUtils(sample_rate=16000, channels=1, frame_size_ms=60)
    first, got = tts.run()
    assert len(first) == 1 and tts.calls == 1 and got


# ---- 连接（对着本机假的 Edge 服务） ----

class FakeEdge:
    """每句回三块声音。mode：ok / silent（不回）/ hangup（收到就断）/ half（回一块就断）/ slow（回一块就没下文）。"""

    def __init__(self):
        self.connections = self.sentences = self.open = 0
        self.mode = "ok"

    async def handle(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.connections += 1
        self.open += 1
        try:
            async for msg in ws:
                if "Path:ssml" not in msg.data:
                    continue
                self.sentences += 1
                if self.mode == "hangup":
                    break
                if self.mode == "silent":
                    continue
                await ws.send_str("X-RequestId:1\r\nPath:turn.start\r\n\r\n{}")
                head = b"X-RequestId:1\r\nContent-Type:audio/mpeg\r\nPath:audio\r\n"
                for i in range(3):
                    await ws.send_bytes(len(head).to_bytes(2, "big") + head + b"mp3-%d" % i)
                    if self.mode == "half":
                        return ws
                    if self.mode == "slow":
                        break
                if self.mode == "slow":
                    continue
                await ws.send_bytes(len(head).to_bytes(2, "big") + head)         # 结尾那条没有内容
                await ws.send_str("X-RequestId:1\r\nPath:turn.end\r\n\r\n{}")
        finally:
            self.open -= 1
        return ws


@pytest.fixture
def edge(monkeypatch):
    """假服务和 EdgeLink 都在另一个线程的事件循环里，测试本身当合成线程。"""
    if not edge_link.SUPPORTED:
        pytest.skip("没有 edge_tts")
    server, loop = FakeEdge(), asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()

    def call(coro):
        return asyncio.run_coroutine_threadsafe(coro, loop).result(5)

    async def start():
        app = web.Application()
        app.router.add_get("/ws", server.handle)
        runner = web.AppRunner(app, shutdown_timeout=0.1)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        return runner, site._server.sockets[0].getsockname()[1]
    runner, port = call(start())
    monkeypatch.setattr(edge_link, "WSS_URL", f"ws://127.0.0.1:{port}/ws?x=1")
    monkeypatch.setattr(edge_link, "_SSL_CTX", False)
    link = edge_link.EdgeLink()

    async def warm():
        link.warm()
    server.link, server.loop, server.call = link, loop, call
    server.warm = lambda: call(warm())
    server.say = lambda text="你好": list(link.stream(loop, edge_link.build_ssml(text, "zh-CN-XiaoxiaoNeural", "+0%", "+0%", "+0Hz")))
    yield server
    call(link.close())
    call(runner.cleanup())
    loop.call_soon_threadsafe(loop.stop)


def until(cond, timeout=3):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "等不到"
        time.sleep(0.01)


SOUND = [b"mp3-0", b"mp3-1", b"mp3-2"]


def test_one_connection_for_many_sentences(edge):
    for _ in range(5):
        edge.warm()             # 每帧都会调：只建一条
    until(lambda: edge.link._idle)
    assert [edge.say() for _ in range(3)] == [SOUND] * 3
    assert edge.connections == 1


def test_connects_by_itself_when_not_warmed(edge):
    assert edge.say() == SOUND and edge.connections == 1


def test_a_dead_spare_is_replaced(edge):
    edge.warm()
    until(lambda: edge.link._idle)
    edge.mode = "hangup"
    with pytest.raises(ConnectionError):        # 换了一条还是断：交给调用方
        edge.say()
    assert edge.connections == 2 and edge.sentences == 2
    edge.mode = "ok"
    assert edge.say() == SOUND


def test_breaking_halfway_is_not_retried_here(edge):
    """已经出过声的不能从头再来（会重复），交给调用方接着放。"""
    edge.warm()
    until(lambda: edge.link._idle)
    edge.mode = "half"
    got = []
    with pytest.raises(ConnectionError):
        for chunk in edge.link.stream(edge.loop, edge_link.build_ssml("你好", "zh-CN-XiaoxiaoNeural", "+0%", "+0%", "+0Hz")):
            got.append(chunk)
    assert got == [b"mp3-0"] and edge.sentences == 1


def test_stuck_service_times_out(edge, monkeypatch):
    monkeypatch.setattr(edge_link, "FIRST_TIMEOUT", 0.3)
    edge.mode = "silent"
    with pytest.raises(TimeoutError):
        edge.say()
    until(lambda: edge.open == 0)               # 卡住的连接关掉了


def test_stopping_early_drops_the_connection(edge):
    """打断：没收完的那条不能给下一句用（会串进上一句的声音）。"""
    edge.warm()
    until(lambda: edge.link._idle)
    edge.mode = "slow"
    chunks = edge.link.stream(edge.loop, edge_link.build_ssml("你好", "zh-CN-XiaoxiaoNeural", "+0%", "+0%", "+0Hz"))
    assert next(chunks) == b"mp3-0"
    chunks.close()
    until(lambda: edge.open == 0)
    assert edge.link._idle is None
    edge.mode = "ok"
    assert edge.say() == SOUND and edge.connections == 2


def test_idle_connection_is_closed(edge, monkeypatch):
    monkeypatch.setattr(edge_link, "IDLE_KEEP", 0.1)
    edge.warm()
    until(lambda: edge.connections == 1)
    until(lambda: edge.open == 0 and edge.link._idle is None)


def test_no_reconnect_storm_when_offline(edge, monkeypatch):
    tries = []

    async def fail():
        tries.append(1)
        raise OSError("没网")
    monkeypatch.setattr(edge_link._Socket, "open", fail)
    for _ in range(30):
        edge.warm()
        time.sleep(0.005)
    assert len(tries) == 1
    with pytest.raises(OSError):
        edge.say()              # 真要合成时照样试


def test_closed_with_the_conversation(edge):
    edge.warm()
    until(lambda: edge.link._idle)
    edge.call(edge.link.close())
    until(lambda: edge.open == 0)
    edge.warm()
    time.sleep(0.05)
    assert edge.connections == 1


def test_ssml_escapes_and_limits():
    s = edge_link.build_ssml("a < b & c", "zh-CN-XiaoxiaoNeural", "+0%", "+0%", "+0Hz")
    assert "a &lt; b &amp; c" in s
    for bad in ("", "  ", "字" * 2000):
        with pytest.raises(ValueError):
            edge_link.build_ssml(bad, "zh-CN-XiaoxiaoNeural", "+0%", "+0%", "+0Hz")


def test_edge_provider_switches():
    from core.providers.tts.edge import TTSProvider
    on, off = TTSProvider({"voice": "zh-CN-XiaoxiaoNeural"}, True), TTSProvider({"voice": "zh-CN-XiaoxiaoNeural", "stream": False}, True)
    off.warm()
    off.conn = on.conn = SimpleNamespace(sample_rate=16000)
    assert off._link is None and off.stream_mp3("你好") is None
    assert on.stream_mp3("你好") is None        # 设备要 16000：照旧整段合成再换采样率
    assert bool(on._link) == (mp3_decode.available() and edge_link.SUPPORTED)
