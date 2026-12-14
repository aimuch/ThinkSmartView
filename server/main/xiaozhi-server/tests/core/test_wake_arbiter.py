"""[xiaozhi-hub] 就近唤醒（设计画布第 55 块）：几台同时听到，只让最响的那台回答。"""
import asyncio

import pytest

from core.agent import wake_arbiter as wa


async def pause(seconds):
    try:
        await asyncio.wait_for(asyncio.Event().wait(), seconds)    # conftest 把 asyncio.sleep 换成了立即返回
    except asyncio.TimeoutError:
        pass


def test_loudest_wins_and_late_one_loses():
    async def go():
        a = wa.Arbiter()
        r1, r2 = await asyncio.gather(a.claim("study", -31, 0.1), a.claim("living", -44, 0.1))
        assert r1 == {"win": True, "winner": "study"} and r2["win"] is False and r2["winner"] == "study"
        late = await a.claim("bedroom", -20, 0.1)                  # 窗口关了才到：同一声，慢了一步
        assert late["win"] is False and late["late"]
        assert a.history[0]["winner"] == "study" and set(a.history[0]["claims"]) == {"study", "living", "bedroom"}
        await pause(1.7)                                           # 过了 LATE：新的一声
        r = await a.claim("living", -50, 0.05)
        assert r["win"] is True
    asyncio.run(go())


def test_single_device_and_ties():
    async def go():
        a = wa.Arbiter()
        assert (await a.claim("study", -40, 0.05))["win"]
        await pause(1.7)
        r1, r2 = await asyncio.gather(a.claim("a", -30, 0.05), a.claim("b", -30, 0.05))
        assert r1["win"] and not r2["win"]                          # 一样响：先报的那台
    asyncio.run(go())


def test_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(wa, "_path", lambda: str(tmp_path / "wa.json"))
    assert wa.load() == {"enabled": True, "window": 0.3}
    assert wa.save(False, 0.5) == {"enabled": False, "window": 0.5}
    assert wa.save(window=0.7) == {"enabled": False, "window": 0.5}   # 不在可选里：不改
    assert wa.load()["enabled"] is False


def test_timer_delay_closes_window_once_and_new_settings_do_not_change_old_deadline():
    async def go():
        a = wa.Arbiter()
        first = asyncio.create_task(a.claim('a', -54, .5))
        await pause(.01)
        r = a.round
        r.timer.cancel()
        r.deadline = wa.time.monotonic() - .01
        assert (await a.claim('b', -1, .2))['late']
        assert (await first)['win'] and r.phase is wa.Phase.DECIDED
        a._decide(r)
        assert len(a.history) == 1
        r.deadline = wa.time.monotonic() - wa.LATE - .01
        assert (await a.claim('b', -55, .01))['win']
        assert r.phase is wa.Phase.EXPIRED
        a._decide(r)
        assert len(a.history) == 2 and a.history[0]['winner'] == 'b'
    asyncio.run(go())


def test_missing_timer_uses_one_shared_winner_and_ignores_nonfinite_scores():
    async def go():
        a = wa.Arbiter()
        tasks = [asyncio.create_task(a.claim(k, v, .05)) for k, v in
                 [('broken', float('nan')), ('b', -35), ('a', -40), ('a', -20)]]
        await pause(.01)
        a.round.timer.cancel()
        answers = await asyncio.gather(*tasks)
        assert {x['winner'] for x in answers} == {'a'}
        assert [x['win'] for x in answers] == [False, False, True, True]
        assert len(a.history) == 1 and a.history[0]['claims']['broken'] == -200
    asyncio.run(go())


def test_cancelled_claim_does_not_win_or_cancel_another_waiter():
    async def go():
        a = wa.Arbiter()
        lost, clone, kept = [asyncio.create_task(a.claim(k, v, .5))
                             for k, v in [('a', -10), ('b', -20), ('b', -21)]]
        await pause(.01)
        lost.cancel()
        clone.cancel()
        await asyncio.gather(lost, clone, return_exceptions=True)
        a._decide(a.round)
        assert (await kept)['win'] and set(a.history[0]['claims']) == {'b'}
        a = wa.Arbiter()
        only = asyncio.create_task(a.claim('alone', -30, .5))
        await pause(.01)
        only.cancel()
        with pytest.raises(asyncio.CancelledError):
            await only
        assert a.round is None and not a.history
    asyncio.run(go())
