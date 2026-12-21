"""[xiaozhi-hub] 常用口令的执行（设计画布第 53 块）：core/agent/commands.py 认出来以后，直接调设备工具、回一句话。

在呼名、清除聊天记录、拍照问之后，意图识别和大模型之前。和拍照问一样：不能在消息循环里原地等设备回复，
所以接手以后放到后台任务里做；设备的工具清单还没到（刚连上）、工具不认识、或者要问清楚的（好几个倒计时取消哪个）
就照常交给大模型。回复照常念出来、记进对话，所以接着说「改成八点」大模型也知道是哪个闹钟。
"""
import asyncio
import re
import json
from typing import TYPE_CHECKING

from core.agent import commands

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
_TASKS = set()
_muted = {}          # 设备 → 静音前的音量（「取消静音」调回去）
KIND_NAME = {"alarm": "闹钟", "timer": "倒计时", "reminder": "提醒"}


def _device(conn) -> str:
    return str(getattr(conn, "device_id", None) or (getattr(conn, "headers", None) or {}).get("device-id") or "")


def _content(text: str) -> str:
    """带说话人的 JSON（{"speaker", "content"}）只看正文。"""
    if text.lstrip().startswith("{"):
        try:
            d = json.loads(text)
            if isinstance(d, dict) and d.get("content"):
                return str(d["content"])
        except ValueError:
            pass
    return text


async def handle(conn: "ConnectionHandler", text: str):
    """返回 None 表示已经接手；否则返回要交给大模型的文字（可能加了口令里写的提示）。"""
    content = _content(text)
    cfg = commands.load()
    device = _device(conn)
    if not commands.active(cfg, device):
        return text
    plan, _ = commands.match(content, cfg)
    if not plan:
        commands.record(device, content, "llm")
        return text
    if plan.kind == "llm":
        commands.record(device, content, "llm", plan.rule)
        if not plan.hint:
            return text
        if content != text:     # JSON 包着：提示加在正文里
            d = json.loads(text)
            d["content"] = f"{content}（{plan.hint}）"
            return json.dumps(d, ensure_ascii=False)
        return f"{text}（{plan.hint}）"
    conn.logger.bind(tag=TAG).info(f"口令：{content} → {plan.rule} {plan.tool or plan.kind} {plan.args}")
    task = asyncio.create_task(_run(conn, content, plan, device))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return None


async def _to_llm(conn, heard, why):
    from core.handle.sendAudioHandle import send_stt_message

    conn.logger.bind(tag=TAG).info(f"口令：{why}，交给大模型：{heard}")
    commands.record(_device(conn), heard, "llm", why)
    await send_stt_message(conn, heard)
    conn.client_abort = False
    conn.executor.submit(conn.chat, heard)


async def _client(conn, tools):
    for _ in range(30):     # 刚连上时工具清单可能还没到：最多等 3 秒
        client = getattr(conn, "mcp_client", None)
        if client and all(client.has_tool(t.replace(".", "_")) for t in tools):
            return client
        await asyncio.sleep(0.1)
    return None


async def _call(conn, client, tool, args):
    from core.providers.tools.device_mcp.mcp_handler import call_mcp_tool

    raw = await call_mcp_tool(conn, client, tool.replace(".", "_"), json.dumps(args, ensure_ascii=False), timeout=10)
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        data = {"response": str(raw)}
    return data if isinstance(data, dict) else {"response": str(data)}


def _said(data: dict) -> str:
    if data.get("success") is False:
        return str(data.get("reason") or "没办成")
    return str(data.get("response") or data.get("note") or "")


async def _run(conn, heard, plan, device):
    from core.agent.call_names import _speak

    try:
        if plan.kind == "answer":
            reply = plan.reply
            if plan.note == "lunar":
                from core.admin.admin_handler import _lunar_today
                lu = await asyncio.to_thread(_lunar_today)
                if not lu.get("text"):
                    return await _to_llm(conn, heard, "农历算不出来")
                reply = f"今天是农历{lu['text']}" + (f"，{lu['term']}" if lu.get("term") else "") + (f"，{lu['festival']}" if lu.get("festival") else "")
            elif plan.note == "weather":
                reply = await _weather(device, plan.args.get("day", 0), plan.args.get("ask", ""), plan.args.get("item", ""))
                if not reply:
                    return await _to_llm(conn, heard, "天气查不到")
        elif plan.kind == "say":
            reply = plan.reply or "好的"
        else:
            tools = [plan.tool] if plan.kind == "tool" else [READS[plan.args["what"]]] if plan.steps == "read" else STEP_TOOLS[plan.steps]
            client = await _client(conn, tools)
            if client is None:
                return await _to_llm(conn, heard, "设备没有这个工具")
            if plan.kind == "tool":
                data = await _call(conn, client, plan.tool, plan.args)
                if data.get("success") is False:
                    reply = _said(data)
                else:
                    reply = commands.fill(plan.reply, {**plan.values, "结果": _said(data)}) if plan.reply else (_said(data) or "好的")
            else:
                reply = await STEPS[plan.steps](conn, client, plan, device)
                if reply is None:
                    return await _to_llm(conn, heard, "要问清楚")
    except Exception as e:  # noqa: BLE001
        conn.logger.bind(tag=TAG).warning(f"口令执行出错（{e}），交给大模型")
        return await _to_llm(conn, heard, "执行出错")
    commands.record(device, heard, "fast", plan.rule)
    await _speak(conn, heard, str(reply or "好的"))


async def _weather(device: str, day: int, ask: str, item: str = "") -> str:
    """住宅地址的天气说成一句话：今天（现在几度、天气、最高最低、下雨的可能）、明天、后天；item 是只问一项的
    （high 最高、low 最低、humidity 湿度、air 空气、sunrise 日出、sunset 日落）。查不到返回空，交给大模型。"""
    from core.utils import device_homes, open_meteo

    home = device_homes.get(device or "")
    name = ""
    if not home:
        from core.admin import config_store   # 网关里早已载入；这里才用，免得没设住宅地址时也去载
        merged = await asyncio.to_thread(config_store.load_merged)
        name = str(((merged.get("plugins") or {}).get("get_weather") or {}).get("home_location") or "").strip()
        if not name:
            return ""
    n = lambda v: "?" if v is None else str(round(v))
    try:
        if item in ("sunrise", "sunset"):
            at = open_meteo.detail(*await open_meteo.fetch_detail(home, None if home else name)).get(item)
            return f"今天{'日出' if item == 'sunrise' else '日落'}是 {at}。" if at else ""
        w = open_meteo.brief(*await open_meteo.fetch(home, None if home else name))
    except open_meteo.WeatherError:
        return ""
    if item in ("high", "low"):
        v = (w.get("today") or {}).get("max" if item == "high" else "min")
        return "" if v is None else f"今天{'最高' if item == 'high' else '最低'} {n(v)} 度。"
    if item == "humidity":
        return "" if w.get("humidity") is None else f"现在外面湿度 {n(w['humidity'])}%。"
    if item == "air":
        return "" if w.get("pm25") is None else f"现在空气{w.get('air') or ''}，PM2.5 是 {n(w['pm25'])}。"
    d = w.get("today") if day == 0 else w.get("tomorrow") if day == 1 else None
    if day == 2 or not d:
        return ""
    when = "今天" if day == 0 else "明天"
    rain = d.get("rain")
    rain_s = f"，下雨的可能{n(rain)}%" if rain is not None else ""
    if day == 0:
        s = f"{w.get('place') or ''}现在{n(w.get('temp'))}度，{w.get('text') or ''}；今天{n(d.get('min'))}到{n(d.get('max'))}度{rain_s}"
    else:
        s = f"{w.get('place') or ''}{when}{d.get('text') or ''}，{n(d.get('min'))}到{n(d.get('max'))}度{rain_s}"
    if re.search(r"下雨|下雪", ask) and rain is not None:
        s += "，" + ("记得带伞" if rain >= 50 else "应该不用带伞")
    return s + "。"


# ---- 要先读再做的几种

async def _volume(conn, client, plan, device):
    cur = (await _call(conn, client, "self.audio_speaker.get_volume", {})).get("volume")
    if not isinstance(cur, (int, float)):
        return None
    v = max(5, min(100, int(cur) + int(plan.args.get("change", 0))))
    await _call(conn, client, "self.audio_speaker.set_volume", {"volume": v})
    return f"音量 {v}"


async def _mute(conn, client, plan, device):
    cur = (await _call(conn, client, "self.audio_speaker.get_volume", {})).get("volume")
    if isinstance(cur, (int, float)) and cur > 0:
        _muted[device] = int(cur)
    await _call(conn, client, "self.audio_speaker.set_volume", {"volume": 0})
    return "已静音，说「取消静音」就恢复"


async def _unmute(conn, client, plan, device):
    v = _muted.pop(device, 50)
    await _call(conn, client, "self.audio_speaker.set_volume", {"volume": v})
    return f"声音回来了，音量 {v}"


async def _cancel_one(conn, client, plan, device):
    kind = plan.args.get("kind")
    items = (await _call(conn, client, "self.alarm.list", {"kind": kind})).get("items") or []
    name = KIND_NAME.get(kind, "闹钟")
    if not items:
        return f"现在没有{name}"
    if len(items) > 1:
        return None                       # 好几个：交给大模型问清楚取消哪个
    one = items[0]
    data = await _call(conn, client, "self.alarm.cancel", {"id": one["id"]})
    if data.get("success") is False:
        return _said(data)
    if kind == "timer":
        return "好的，倒计时取消了"
    return f"好的，取消了{_short_when(one.get('when'))}的{name}"


def _short_when(when) -> str:
    """设备的 when「今天（11月14日 星期六）07:00」念起来太长：去掉括号里的。"""
    import re
    return re.sub(r"[（(][^）)]*[）)]", "", str(when or "")).strip()


async def _list(conn, client, plan, device):
    kind = plan.args.get("kind")
    items = (await _call(conn, client, "self.alarm.list", {"kind": kind} if kind else {})).get("items") or []
    name = KIND_NAME.get(kind, "闹钟和提醒")
    if not items:
        return f"现在没有{name}"
    if kind == "timer" and len(items) == 1:
        return f"倒计时还剩 {items[0].get('in') or ''}"
    parts = [f"{KIND_NAME.get(i.get('type'), i.get('type') or '')} {_short_when(i.get('when'))}{('，' + i['label']) if i.get('label') else ''}" for i in items[:3]]
    more = f"，还有 {len(items) - 3} 个" if len(items) > 3 else ""
    return f"有 {len(items)} 个：" + "；".join(parts) + more


_CLOCK = re.compile(r"(\d{1,2}:\d{2})")


async def _alarms_on(conn, client, plan, device):
    """「明天有闹钟吗」「下个闹钟什么时候响」：设备的列表按响的先后排，when 开头是「今天」「明天」。"""
    data = await _call(conn, client, "self.alarm.list", {"kind": "alarm"})
    items = data.get("items") or []
    day = plan.args.get("day")
    if day is None:
        if not items:
            return "现在没有闹钟"
        one = items[0]
        return f"下一个闹钟是{_short_when(one.get('when'))}" + (f"，{one['label']}" if one.get("label") else "")
    name = "今天" if day == 0 else "明天"
    hits = [i for i in items if str(i.get("when") or "").startswith(name)]
    if day == 1 and any(i.get("repeat") and str(i.get("when") or "").startswith("今天") for i in items):
        return None                       # 重复的闹钟只列下一次（今天那次），明天响不响看不出来：交给大模型
    if not hits:
        return "明天没有闹钟" if day else "今天没有要响的闹钟了"
    times = [m.group(1) if (m := _CLOCK.search(str(i.get("when")))) else _short_when(i.get("when")) for i in hits]
    return f"{name}有 {len(hits)} 个闹钟：" + "、".join(times[:5])


async def _read(conn, client, plan, device):
    """只读一项说出来：音量、闹钟音量、亮度、专注还剩多久。"""
    what = plan.args.get("what")
    data = await _call(conn, client, READS[what], {"action": "status"} if what == "focus" else {})
    if what == "focus":
        if data.get("phase") in (None, "idle") or not data.get("minutes_left"):
            return "现在没在专注计时"
        return f"{'休息' if data['phase'] == 'break' else '专注'}还剩 {data['minutes_left']} 分钟"
    v = data.get("level" if what == "brightness" else "volume")
    if not isinstance(v, (int, float)):
        return None
    return f"{SAY_READ[what]} {round(v)}"


SAY_READ = {"volume": "现在音量", "alarm_volume": "闹钟音量", "brightness": "屏幕亮度"}
READS = {"volume": "self.audio_speaker.get_volume", "alarm_volume": "self.alarm.get_volume",
         "brightness": "self.screen.get_brightness", "focus": "self.focus.control"}


async def _music(conn, client, plan, device):
    """放歌（设计画布第 58 块）：设备说 pass（没在放歌却说「暂停」、音乐库里没找到、没标儿歌）就交给大模型。"""
    data = await _call(conn, client, "self.music.play", plan.args)
    if data.get("pass"):
        return None
    return _said(data) or "好的"


STEPS = {"volume": _volume, "mute": _mute, "unmute": _unmute, "cancel_one": _cancel_one, "list": _list, "music": _music,
         "alarms_on": _alarms_on, "read": _read}
STEP_TOOLS = {"volume": ["self.audio_speaker.get_volume", "self.audio_speaker.set_volume"],
              "mute": ["self.audio_speaker.get_volume", "self.audio_speaker.set_volume"],
              "unmute": ["self.audio_speaker.set_volume"],
              "cancel_one": ["self.alarm.list", "self.alarm.cancel"], "list": ["self.alarm.list"],
              "music": ["self.music.play"], "alarms_on": ["self.alarm.list"]}
