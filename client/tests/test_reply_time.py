"""说完到喇叭出声用了多久：每轮只记第一段声音，随健康状况报给网关。"""
import asyncio
import time

import pytest

from test_barge_in import PACKET, make_client
from thinksmart_client import health


@pytest.fixture(autouse=True)
def fresh():
    health.REPLIES.clear()
    yield
    health.REPLIES.clear()


def test_nothing_yet():
    assert health.replies() is None


@pytest.mark.asyncio
async def test_first_sound_of_each_turn_is_timed():
    c = make_client()
    await c.start_listening('realtime')
    c.speech_end = time.monotonic()
    await asyncio.sleep(0.05)
    await c._on_json({'type': 'stt', 'text': '今天天气怎么样'})
    await c._on_json({'type': 'tts', 'state': 'start'})
    for _ in range(3):
        c._on_audio(PACKET)
    v = health.replies()
    assert v['n'] == 1 and 50 <= v['median'] < 1000


@pytest.mark.asyncio
async def test_no_time_without_a_spoken_question():
    c = make_client()
    c._on_audio(PACKET)                       # 网关自己播的（提醒、播报）
    await c.start_listening('realtime')
    await c._on_json({'type': 'stt', 'text': '打字问的'})     # 没听到说话
    await c._on_json({'type': 'tts', 'state': 'start'})
    c._on_audio(PACKET)
    assert health.replies() is None
