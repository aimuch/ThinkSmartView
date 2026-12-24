"""待机时少叫醒处理器（audio.py 的 resting）：两块一起交、没声音就不混音，但听到的、放出来的一样不少。"""
import sys
import types

import numpy as np

sys.modules.setdefault('sounddevice', types.ModuleType('sounddevice'))
sys.modules.setdefault('thinksmart_client.webrtc_apm', types.ModuleType('thinksmart_client.webrtc_apm'))

from thinksmart_client import audio  # noqa: E402

SIL = np.zeros((audio.OUT_BLOCK, 2), np.float32)


def make(aec_hold=False):
    a = audio.Audio.__new__(audio.Audio)
    heard, far = [], []
    a.on_block = lambda block, wake: heard.append((block, wake))
    a.player, a.background, a.airplay, a.call = audio.Player(), audio.Background(), audio.Background(), audio.Background()
    a.muted, a.aec_hold, a._held, a._streams = False, aec_hold, [], []
    a._block, a._echo, a._q = np.zeros(1, np.float32), np.zeros(4), audio.queue.Queue(maxsize=200)
    a.aec = types.SimpleNamespace(feed_far=lambda out: far.append(out.copy()), skip_far=far.clear,
                                  process_near=lambda b: b * 0.5, linear=None)
    return a, heard, far


def mic(a, i):
    a._in_cb(np.full((audio.BLOCK, 1), i / 100, np.float32), audio.BLOCK, None, None)


def work(a):
    n = 0
    while not a._q.empty():
        n += 1
        for b in a._q.get():
            a._handle(b)
    return n


def test_every_mic_block_arrives_in_order_with_half_the_wakeups():
    a, heard, _ = make()
    wakes = 0
    for i in range(21):
        mic(a, i)
        wakes += work(a)
    assert a.resting and wakes == 11                       # 第一块单独交，之后两块一起
    assert [round(float(b[0]) * 100) for b, _ in heard] == list(range(21))
    assert all(len(b) == audio.BLOCK for b, _ in heard)    # 上传的编码器一次只认 20 毫秒
    assert abs(a.mic_level - 0.2) < 1e-6


def test_a_conversation_gets_each_block_at_once():
    a, heard, _ = make()
    for i in range(4):
        mic(a, i)
        work(a)
    a.aec_hold = True                                      # 开始对话：手里压着的那块和下一块一起交，之后一块一交
    mic(a, 4); work(a); mic(a, 5); work(a)
    assert not a.resting
    before = len(heard)
    mic(a, 6)
    assert work(a) == 1 and len(heard) == before + 1
    assert [round(float(b[0]) * 100) for b, _ in heard[-1:]] == [3]      # 这时经过回声消除（这里是减半）


def test_silence_is_cheap_and_sound_is_not_missed():
    a, _, far = make()
    out = np.ones_like(SIL)
    mic(a, 0); work(a)
    assert a.resting
    a._out_cb(out, len(out), None, None)
    assert not out.any() and far == []                     # 没声音：清零就走，不给回声消除喂静音
    tone = np.random.default_rng(1).uniform(-0.3, 0.3, (audio.OUT_BLOCK * 2 + 100, 2)).astype(np.float32)
    other = audio.Player()
    for p in (a.player, other):
        p.push(tone)
    for _ in range(5):                                     # 和一直老老实实混音的结果逐个样本一样，收尾的淡出也在
        a._out_cb(out, len(out), None, None)
        np.testing.assert_array_equal(out, other.pull(len(out)))
    assert len(far) >= 3 and a.player.idle()
    mic(a, 1); mic(a, 2); work(a)
    assert not a.resting                                   # 刚放过声音：回声消除接着跑


def test_a_phone_playing_is_not_idle():
    a, _, _ = make()
    a.resting = True
    out = np.empty_like(SIL)
    a.background.push(np.full((audio.OUT_RATE // 5, 2), 0.2, np.float32))
    a._out_cb(out, len(out), None, None)
    assert abs(float(out.max()) - 0.2) < 1e-6


def test_polling_loops_wake_together():
    """几个轮询在同一刻醒（app.on_beat），不管各自是什么时候开始的。"""
    import asyncio
    from thinksmart_client import app

    async def go():
        loop, at = asyncio.get_running_loop(), []

        async def poll(late):
            await asyncio.sleep(late)
            for _ in range(3):
                await app.on_beat(0.05)
                at.append(loop.time())
        await asyncio.gather(poll(0.001), poll(0.013))
        return at
    at = asyncio.run(go())
    assert all(t % 0.05 < 0.03 for t in at)
