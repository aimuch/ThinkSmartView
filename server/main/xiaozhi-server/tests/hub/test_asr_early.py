"""[xiaozhi-hub] 提前识别：刚停顿就把整句送去识别，真说完了直接用；又说话、尾音里还有声音就作废，照常识别。"""
import asyncio
import threading

import numpy as np

import core.providers.asr.base as base
from core.providers.asr.base import ASR_TAIL_BYTES, ASRProviderBase
from tests.hub.test_asr_tail import FRAME, FakeASR, make_conn

LOUD = (np.sin(np.arange(320) / 3) * 3000).astype(np.int16).tobytes()


class EarlyASR(FakeASR):
    early_ms = 100
    segment_pause_ms = 0
    delete_audio_file = True
    handle_voice_stop = ASRProviderBase.handle_voice_stop
    stop_ws_connection = lambda self: None

    def __init__(self, text="今天天气怎么样？"):
        super().__init__()
        self.early, self.normal, self.text = [], 0, text
        self.go = threading.Event()
        self.go.set()

    def recognize_pcm(self, pcm):
        self.early.append(pcm)
        self.go.wait(5)
        if isinstance(self.text, Exception):
            raise self.text
        return self.text

    async def speech_to_text_wrapper(self, pcm, session_id):
        self.normal += 1
        self.got = b"".join(pcm)
        return "照常识别的", None


def run(monkeypatch, asr, plan, tail=FRAME, settle=0.02):
    """plan：[(有声帧数, 静音帧数), …]，最后一帧静音判定说完；tail 是静音帧的内容。"""
    said = []

    async def to_chat(conn, text, gen=None):
        said.append(text)
    monkeypatch.setattr(base, "startToChat", to_chat)
    monkeypatch.setattr(base, "correct_and_record", lambda conn, text: text)
    monkeypatch.setattr(base, "enqueue_asr_report", lambda *a: None)
    monkeypatch.setattr(base.reply_echo, "during_reply", lambda conn: False)
    monkeypatch.setattr(base.health, "record", lambda *a: None)

    async def go():
        conn = make_conn(asr, {})
        conn.voiceprint_provider = None
        for k, (voiced, silent) in enumerate(plan):
            for _ in range(voiced):
                conn.client_have_voice = True
                await asr.receive_audio(conn, LOUD, True)
            for i in range(silent):
                conn.client_voice_stop = k == len(plan) - 1 and i == silent - 1
                await asr.receive_audio(conn, tail(i) if callable(tail) else tail, False)
                if i == 5:
                    # 不用 asyncio.sleep：conftest 把它换成了空操作
                    await asyncio.get_running_loop().run_in_executor(None, threading.Event().wait, settle)
        return conn
    conn = asyncio.run(go())
    assert getattr(conn, "asr_early", None) is None
    return said


def test_the_early_result_is_used(monkeypatch):
    asr = EarlyASR()
    assert run(monkeypatch, asr, [(60, 15)]) == ["今天天气怎么样？"]
    assert len(asr.early) == 1 and asr.normal == 0
    assert len(asr.early[0]) == 60 * len(FRAME) + ASR_TAIL_BYTES     # 整句，尾部补到和正式识别一样长


def test_talking_again_discards_it(monkeypatch):
    asr = EarlyASR()
    assert run(monkeypatch, asr, [(60, 8), (30, 15)]) == ["今天天气怎么样？"]
    assert [len(p) // len(FRAME) for p in asr.early] == [60 + 15, 60 + 8 + 30 + 15] and asr.normal == 0


def test_one_at_a_time_and_a_late_one_is_not_used(monkeypatch):
    """第一次停顿那份一直没算完：第二次停顿不再送，说完照常识别，不会用上半句的结果。"""
    asr = EarlyASR()
    asr.go.clear()
    threading.Timer(0.3, asr.go.set).start()
    assert run(monkeypatch, asr, [(60, 8), (30, 15)]) == ["照常识别的"]
    assert len(asr.early) == 1 and asr.normal == 1


def test_sound_in_the_tail_discards_it(monkeypatch):
    """VAD 没当成说话的轻声尾字：送去时还没收到，提前的那份不能用。"""
    quiet = (np.sin(np.arange(320) / 3) * 400).astype(np.int16).tobytes()
    asr = EarlyASR()
    assert run(monkeypatch, asr, [(60, 15)], tail=lambda i: quiet if i > 8 else FRAME) == ["照常识别的"]
    assert len(asr.early) == 1 and asr.normal == 1


def test_errors_and_empty_text_fall_back(monkeypatch):
    for text in (RuntimeError("坏了"), ""):
        asr = EarlyASR(text)
        assert run(monkeypatch, asr, [(60, 15)]) == ["照常识别的"]


def test_when_it_does_not_run(monkeypatch):
    for change in ({"early_ms": 0}, {"delete_audio_file": False}):
        asr = EarlyASR()
        for k, v in change.items():
            setattr(asr, k, v)
        assert run(monkeypatch, asr, [(60, 15)]) == ["照常识别的"] and not asr.early, change
    asr = EarlyASR()
    assert run(monkeypatch, asr, [(800, 15)]) == ["照常识别的"] and not asr.early      # 16 秒：太长
    asr = EarlyASR()
    assert run(monkeypatch, asr, [(20, 15)]) == [] and not asr.early                 # 太短：本来就不识别


def test_speaking_warms_up_the_synthesis(monkeypatch):
    calls = []

    async def go():
        asr = EarlyASR()
        conn = make_conn(asr, {})
        conn.tts = type("T", (), {"warm": lambda self: calls.append(1)})()
        await asr.receive_audio(conn, FRAME, False)
        assert not calls
        conn.client_have_voice = True
        await asr.receive_audio(conn, LOUD, True)
    asyncio.run(go())
    assert calls == [1]
