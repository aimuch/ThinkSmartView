"""后台直接拖设备的音量和亮度（想法来自 fubin0478/thinksmart-view 后台的即时音量、亮度滑块）。

设备每次查 /kiosk/reports 时报上现在的音量、亮度、屏幕熄没熄（live）；后台拖了滑块，要设的值记在这里，
下一次查询时带回去（只带一次，设备设好后下一次查询会报上新的值）。
后台开着这台设备的滑块时（watch），回复里加 fast，设备在 FAST 秒内每秒查一次，拖完一秒内生效；平时照旧 10 秒一次。
只在 HTTP 的事件循环里用，不加锁。
"""
import time

FAST = 60          # 后台看着以后，这么久内设备每秒查一次
STALE = 60         # 设备这么久没报：当它不在线，后台的滑块变灰
KEYS = ("volume", "brightness")


def _level(v):
    """0～100 的整数；不是数就是 None。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    return max(0, min(100, int(round(v))))


class DeviceLive:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.now = {}        # device → {"volume", "brightness", "dark", "seen"}
        self.pending = {}    # device → {"volume"?, "brightness"?}：等设备来取
        self.watch = {}      # device → 后台看到几时（clock）

    def beat(self, device: str, live) -> dict:
        """设备查询时调：记下它报的值，返回要捎给它的 {"live": {...}} 和 {"fast": 1}。"""
        now = self.clock()
        if isinstance(live, dict):
            rec = {k: _level(live.get(k)) for k in KEYS}
            rec.update(dark=bool(live.get("dark")), seen=now)
            self.now[device] = rec
        out = {}
        p = self.pending.pop(device, None)
        if p:
            out["live"] = p
        if self.watch.get(device, 0) > now:
            out["fast"] = 1
        return out

    def view(self, device: str) -> dict:
        """后台读：现在的音量、亮度，屏幕熄着没有；supported=False 是设备没报过（客户端太旧或没心跳）。顺便开始盯着。"""
        now = self.clock()
        self.watch[device] = now + FAST
        rec = self.now.get(device)
        if not rec:
            return {"supported": False, "online": False}
        p = self.pending.get(device) or {}
        return {"supported": True, "online": now - rec["seen"] < STALE, "dark": rec["dark"],
                **{k: p.get(k, rec[k]) for k in KEYS}, "pending": bool(p)}

    def set(self, device: str, values: dict) -> dict:
        """后台拖了：{"volume"?, "brightness"?}，0～100。返回记下的；一个都不对抛 ValueError。"""
        got = {k: _level(values.get(k)) for k in KEYS if k in values}
        got = {k: v for k, v in got.items() if v is not None}
        if not got:
            raise ValueError("音量、亮度要 0～100 的数")
        self.pending.setdefault(device, {}).update(got)
        self.watch[device] = self.clock() + FAST
        return got
