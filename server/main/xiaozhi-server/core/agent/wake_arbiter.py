"""[xiaozhi-hub] 就近唤醒（设计画布第 55 块）：几台小麦同时听到唤醒词时，只让离得最近的那台回答。

设备听到唤醒词先不响，把听到的音量（唤醒词那一段最响 0.5 秒的 dBFS）报到 /kiosk/wake/claim；网关等 window 秒
收齐这一声的报告，选音量最大的那台回 win，其他回 lose（不出声，回到待机）。窗口关了以后 LATE 秒内才到的报告
算同一声（比如那台设备慢了一点），直接 lose。都在内存里；设置存在 data/wake_arbiter.json。
"""
import asyncio
from dataclasses import dataclass, field
from enum import Enum
import json
import math
import os
import threading
import time
from collections import deque

from config.config_loader import get_project_dir
from core.utils.atomic_file import write_json

WINDOWS = (0.2, 0.3, 0.5)
LATE = 1.5
DEFAULTS = {"enabled": True, "window": 0.3}


def _path() -> str:
    return os.path.join(get_project_dir(), "data", "wake_arbiter.json")


def load() -> dict:
    d = dict(DEFAULTS)
    try:
        with open(_path(), encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw.get("enabled"), bool):
            d["enabled"] = raw["enabled"]
        if raw.get("window") in WINDOWS:
            d["window"] = raw["window"]
    except (OSError, ValueError, AttributeError):
        pass
    return d


_lock = threading.Lock()   # 后台的保存在线程池里跑：读改写要串行，不然同时改开关和窗口时一个会丢


def save(enabled=None, window=None) -> dict:
    with _lock:
        d = load()
        if isinstance(enabled, bool):
            d["enabled"] = enabled
        if window in WINDOWS:
            d["window"] = window
        write_json(_path(), d)
    return d


class Phase(Enum):
    COLLECTING = "collecting"
    DECIDED = "decided"
    EXPIRED = "expired"


@dataclass
class Round:
    deadline: float
    t: float = field(default_factory=time.time)
    phase: Phase = Phase.COLLECTING
    claims: dict = field(default_factory=dict)
    waiters: dict = field(default_factory=dict)
    decided: asyncio.Event = field(default_factory=asyncio.Event)
    winner: str = None
    timer: asyncio.TimerHandle = None


class Arbiter:
    def __init__(self):
        self.round = None
        self.history = deque(maxlen=20)

    async def claim(self, device: str, score: float, window: float) -> dict:
        now = time.monotonic()
        score = score if math.isfinite(score) else -200.0
        r = self.round
        # 配置变更只影响下一轮。事件循环堵塞时，先结算已到期的轮次。
        if r and now >= r.deadline:
            self._decide(r)
            if now > r.deadline + LATE:
                r.phase = Phase.EXPIRED
                r = None
        if r is None:
            r = self.round = Round(now + window)
            r.timer = asyncio.get_running_loop().call_later(window, self._decide, r)
        if r.phase is Phase.DECIDED:
            if device == r.winner:
                return {"win": True, "winner": device}
            r.claims.setdefault(device, score)
            return {"win": False, "winner": r.winner, "late": True}
        r.claims[device] = max(score, r.claims.get(device, -200))
        r.waiters[device] = r.waiters.get(device, 0) + 1
        try:
            await asyncio.wait_for(r.decided.wait(), max(0., r.deadline - now) + 0.1)
        except asyncio.CancelledError:
            if r.phase is Phase.COLLECTING:
                r.waiters[device] -= 1
                if not r.waiters[device]:
                    r.claims.pop(device)
                if not r.claims:
                    r.timer.cancel()
                    r.phase = Phase.EXPIRED
                    self.round = None
            raise
        except asyncio.TimeoutError:
            # 定时回调迟到时也只能选出一台，所有等待者共用同一次裁决。
            self._decide(r)
        return {"win": r.winner == device, "winner": r.winner}

    def _decide(self, r):
        if r.phase is not Phase.COLLECTING:
            return
        if r.timer:
            r.timer.cancel()
            r.timer = None
        # 相同音量先报先得。设备的最后一个等待者退出后才撤回该设备。
        r.winner = max(r.claims, key=r.claims.get)
        r.phase = Phase.DECIDED
        r.decided.set()
        self.history.appendleft({"t": int(r.t), "winner": r.winner, "claims": r.claims})
