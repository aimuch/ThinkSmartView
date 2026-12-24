"""[xiaozhi-hub] 常用口令（设计画布第 53 块）：哪些句子认准了直接办，哪些交给大模型。"""
import asyncio
import datetime
import json
from types import SimpleNamespace

import pytest

from core.agent import command_exec, commands as cm

NOW = datetime.datetime(2026, 11, 14, 20, 30)     # 星期六晚上


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "_path", lambda: str(tmp_path / "commands.json"))
    monkeypatch.setattr(cm, "_stats_path", lambda: str(tmp_path / "commands_stats.json"))


def plan(text, cfg=None):
    p, _ = cm.match(text, cfg or cm.defaults(), NOW)
    return p


def test_numbers_and_cleaning():
    assert cm.cn_number("二十五") == 25 and cm.cn_number("十") == 10 and cm.cn_number("一百") == 100 and cm.cn_number("两") == 2
    assert cm.clean("小麦小麦，帮我定个七点半的闹钟吧！") == "定个7点半的闹钟"
    assert cm.parse_duration("1个半小时") == 5400 and cm.parse_duration("3分半") == 210 and cm.parse_duration("半个小时") == 1800


def test_date_time_answers():
    assert plan("现在几点了").reply == "现在是 20:30"
    assert plan("今天几号").reply == "今天是 11 月 14 日，星期六"
    assert plan("明天星期几").reply == "明天是 11 月 15 日，星期日"
    assert plan("今天农历几号").note == "lunar"


def test_timers():
    p = plan("倒计时五分钟")
    assert (p.tool, p.args, p.reply) == ("self.alarm.create", {"kind": "timer", "minutes": 5}, "好的，5 分钟后提醒你")
    assert plan("十分钟后叫我").args == {"kind": "timer", "minutes": 10}
    assert plan("一个半小时的计时").args == {"kind": "timer", "hours": 1, "minutes": 30}
    p = plan("二十分钟后提醒我关火")
    assert p.args == {"kind": "reminder", "minutes": 20, "say": "关火", "label": "关火"} and p.reply == "好的，20 分钟后提醒你关火"
    assert plan("十分钟后提醒我每天喝水") is None                 # 带重复：交给大模型


def test_alarms():
    p = plan("明天早上七点半叫我")
    assert p.args == {"kind": "alarm", "time": "07:30", "days_from_today": 1} and p.reply == "好的，明天早上 7:30 叫你"
    assert plan("明天七点叫我").args["time"] == "07:00"            # 明天 + 5-11 点：早上
    assert plan("晚上九点提醒我吃药").args == {"kind": "reminder", "time": "21:00", "say": "吃药", "label": "吃药"}
    assert plan("下午三点提醒我开会").args["days_from_today"] == 1   # 今天下午三点已经过了：明天
    assert plan("七点叫我") is None                                 # 今晚还是明早：交给大模型问
    assert plan("定个六点半的闹钟") is None
    p = plan("下周一早上八点叫我")
    assert p.args["days_from_today"] == 2 and p.args["time"] == "08:00"
    assert plan("工作日每天七点叫我") is None


def test_cancel_query_volume_screen_media():
    assert plan("取消所有闹钟").args == {"all": True, "kind": "alarm"}
    p = plan("取消倒计时")
    assert p.kind == "steps" and p.steps == "cancel_one" and p.args == {"kind": "timer"}
    assert plan("我有哪些闹钟").steps == "list" and plan("还剩多久").args == {"kind": "timer"}
    assert plan("大点声").args == {"change": 15} and plan("声音小一点").args == {"change": -15}
    assert plan("音量调到五十").args == {"volume": 50} and plan("最大声").args == {"volume": 100}
    assert plan("静音").steps == "mute" and plan("取消静音").steps == "unmute"
    assert plan("屏幕亮一点").args == {"change": 20} and plan("亮度调到30").args == {"brightness": 30}
    assert plan("开启睡眠模式").args == {"enabled": True}
    assert plan("别放了").args == {"action": "stop"} and plan("打开学习陪伴").args == {"action": "on"}
    for t in ("后天天气怎么样", "给我讲个笑话", "把声音调大一点然后放首歌", "大一点的字"):
        assert plan(t) is None, t


def test_custom_aliases_switches():
    cfg = cm.defaults()
    p = plan("打开机柜", cfg)                                        # 内置示例
    assert (p.rule, p.tool, p.args, p.reply) == ("custom:rack", "self.screen.open_page", {"page": "work.rack"}, "好的")
    cfg["aliases"] = [{"say": "安静会儿", "means": "静音"}]
    assert plan("安静会儿", cfg).steps == "mute"
    cfg["custom"].append(cm.validate_rule({"id": "light", "phrases": ["{时长}后关灯"], "action": {"type": "say", "text": "好，{时长}秒后关"},
                                           "reply": ""}))
    assert plan("十分钟后关灯", cfg).reply == "好，600秒后关"
    cfg["custom"].append(cm.validate_rule({"id": "vol", "phrases": ["音量{数字}档"], "action": {"type": "tool", "tool": "self.audio_speaker.set_volume",
                                           "args": {"volume": "{数字}"}}, "reply": "音量 {数字}"}))
    p = plan("音量三十档", cfg)
    assert p.args == {"volume": 30} and p.reply == "音量 30"
    cfg["builtin"]["volume"]["enabled"] = False
    assert plan("大点声", cfg) is None                               # 这一类关了：交给大模型
    cfg["builtin"]["timer"]["reply"] = "收到，{时长}后叫你"
    assert plan("倒计时三分钟", cfg).reply == "收到，3 分钟后叫你"
    assert cm.active({"enabled": True, "devices": {"d2": False}}, "d2") is False
    assert cm.active({"enabled": False, "devices": {"d3": True}}, "d3") is True
    assert cm.validate_rule({"phrases": ["x"], "action": {"type": "page", "page": "nowhere"}}) is None


def test_save_load_and_stats():
    cfg = cm.defaults()
    cfg["enabled"] = False
    cfg["custom"].append({"phrases": ["回首页"], "action": {"type": "page", "page": "home"}})
    saved = cm.save(cfg)
    assert cm.load() == saved and saved["enabled"] is False and len(saved["custom"]) == 2
    cm.record("d1", "倒计时五分钟", "fast", "timer")
    cm.record("d1", "十分钟后关灯", "llm")
    cm.record("d1", "十分钟后关灯", "llm")
    s = cm.stats()
    assert s["fast"] == 1 and s["llm"] == 2 and s["misses"][0] == {"text": "10分钟后关灯", "count": 2}
    assert cm.explain("七点叫我")["matched"] is False


def test_exec_hands_on_or_passes_through(monkeypatch):
    ran = []

    async def fake_run(conn, heard, plan, device):
        ran.append((heard, plan.rule))
    monkeypatch.setattr(command_exec, "_run", fake_run)
    conn = SimpleNamespace(device_id="d1", headers={}, logger=SimpleNamespace(bind=lambda **k: SimpleNamespace(info=lambda *a: None)))

    async def go():
        assert await command_exec.handle(conn, "倒计时五分钟") is None
        assert await command_exec.handle(conn, "给我讲个笑话") == "给我讲个笑话"
        wrapped = json.dumps({"speaker": "妈妈", "content": "大点声"}, ensure_ascii=False)
        assert await command_exec.handle(conn, wrapped) is None
        await asyncio.sleep(0)
    asyncio.run(go())
    assert ran == [("倒计时五分钟", "timer"), ("大点声", "volume")]
    cfg = cm.defaults()
    cfg["devices"] = {"d1": False}
    cm.save(cfg)
    assert asyncio.run(command_exec.handle(conn, "倒计时五分钟")) == "倒计时五分钟"   # 这台设备关了：全走大模型


def test_weather_and_device_status_answer_without_the_model(monkeypatch):
    """常用问题秒答（来自 fubin0478/thinksmart-view）：天气按住宅地址查 Open-Meteo 直接说，设备温度调设备工具。"""
    p = plan("明天会下雨吗")
    assert (p.rule, p.kind, p.note, p.args["day"]) == ("weather", "answer", "weather", 1)
    assert plan("外面冷不冷").args["day"] == 0
    assert plan("后天天气怎么样") is None or plan("后天天气怎么样").kind == "llm"   # 后天的交给大模型（它有天气工具）
    assert plan("设备温度多少").tool == "self.device.performance"
    from core.utils import device_homes, open_meteo
    monkeypatch.setattr(device_homes, "get", lambda d: {"name": "青浦", "latitude": 31.1, "longitude": 121.1})

    async def fake_fetch(place, location=None, sources=None):
        return place, {"current": {"temperature_2m": 6.4, "weather_code": 3},
                       "daily": {"weather_code": [3, 61], "temperature_2m_min": [2, 4], "temperature_2m_max": [9, 8],
                                 "precipitation_probability_max": [10, 80]}}, None
    monkeypatch.setattr(open_meteo, "fetch", fake_fetch)
    loop = asyncio.new_event_loop()
    try:
        assert loop.run_until_complete(command_exec._weather("d1", 0, "今天天气怎么样")) == "青浦现在6度，阴；今天2到9度，下雨的可能10%。"
        assert loop.run_until_complete(command_exec._weather("d1", 1, "明天会下雨吗")).endswith("下雨的可能80%，记得带伞。")
    finally:
        loop.close()


def test_spoken_questions_are_answered_and_look_alikes_are_not():
    """口语的问法（来自 fubin0478/thinksmart-view）：只读的才直接答。"""
    for text, rule, steps in [("闹铃啥时候响", "cancel", "alarms_on"), ("下一个闹钟是几点", "cancel", "alarms_on"),
                              ("明儿有没有闹钟", "cancel", "alarms_on"), ("我想知道现在音量是多少", "volume", "read"), ("闹钟的音量是多少", "volume", "read"),
                              ("屏幕亮度多少", "screen", "read"), ("番茄钟还剩多久", "cancel", "read"), ("倒计时还有几分钟", "cancel", "list"),
                              ("这首歌叫什么名字", "music", "music"), ("现在放的歌是谁唱的", "music", "music")]:
        p = plan(text)
        assert p and (p.rule, p.steps) == (rule, steps), text
    for text, item in [("今儿个最高多少度", "high"), ("今天最低温度是多少", "low"), ("外头湿度多大", "humidity"), ("空气质量怎么样", "air"),
                       ("太阳几点落山", "sunset"), ("今天日出是几点", "sunrise"), ("这会儿外面几度", "now")]:
        p = plan(text)
        assert p and p.note == "weather" and p.args["item"] == item, text
    assert plan("今儿个几号").reply == "今天是 11 月 14 日，星期六"
    assert plan("请告诉我现在几点了").reply == "现在是 20:30"
    assert plan("外头冷不冷").note == "weather"
    assert plan("这台机器有多热").tool == "self.device.performance"
    for text in ("今天最高多少", "手机的ip是多少", "泰山几点日出", "北京今天最高多少度", "倒计时一共多久", "明天最高多少度",
                 "闹钟音量调大一点", "这首歌好听吗", "别告诉我现在几点"):
        assert plan(text) is None, text


def test_spoken_rewording_never_acts():
    """换了说法以后落到会动手的口令上：不算。"""
    assert cm._spoken("说说取消所有闹钟", NOW) is None
    assert cm._spoken("瞧瞧静音", NOW) is None
    p = plan("打开潮汐")
    assert p.args == {"page": "tools.tide"} and "tools.tide" in cm.PAGE_IDS


class Tools:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    async def __call__(self, conn, client, tool, args):
        self.calls.append((tool, args))
        return self.answers[tool]


def said(monkeypatch, text, answers):
    monkeypatch.setattr(command_exec, "_call", Tools(answers))
    p = plan(text)
    return asyncio.run(command_exec.STEPS[p.steps](None, None, p, "d1"))


def test_alarm_questions_read_the_list(monkeypatch):
    daily = {"id": 1, "type": "alarm", "when": "明天（11月15日 星期日）07:00", "repeat": "每天"}
    once = {"id": 2, "type": "alarm", "when": "明天（11月15日 星期日）08:30", "label": "开会"}
    ask = lambda text, items: said(monkeypatch, text, {"self.alarm.list": {"items": items}})
    assert ask("明天有没有闹钟", [daily, once]) == "明天有 2 个闹钟：07:00、08:30"
    assert ask("今天有闹钟没", [daily]) == "今天没有要响的闹钟了"
    assert ask("下次闹钟几点", [once]) == "下一个闹钟是明天08:30，开会"
    assert ask("闹铃什么时候响", []) == "现在没有闹钟"
    # 每天响的今天还没响：列表里只有今天那次，不能说明天没有
    assert ask("明天有没有闹钟", [{**daily, "when": "今天（11月14日 星期六）22:00"}]) is None


def test_reads_say_the_number(monkeypatch):
    assert said(monkeypatch, "音量多大", {"self.audio_speaker.get_volume": {"volume": 45}}) == "现在音量 45"
    assert said(monkeypatch, "闹钟音量多少", {"self.alarm.get_volume": {"volume": 70}}) == "闹钟音量 70"
    assert said(monkeypatch, "屏幕有多亮", {"self.screen.get_brightness": {"level": 30, "dimmed": False}}) == "屏幕亮度 30"
    assert said(monkeypatch, "番茄钟还剩多久", {"self.focus.control": {"phase": "focus", "minutes_left": 12}}) == "专注还剩 12 分钟"
    assert said(monkeypatch, "专注还剩多久", {"self.focus.control": {"phase": None, "minutes_left": None}}) == "现在没在专注计时"


def test_one_weather_item(monkeypatch):
    from core.utils import device_homes, open_meteo

    fc = {"current": {"time": "2026-11-14T20:00", "temperature_2m": 9.6, "relative_humidity_2m": 61, "weather_code": 0},
          "daily": {"time": ["2026-11-14"], "temperature_2m_max": [14.4], "temperature_2m_min": [5.2], "weather_code": [0],
                    "sunrise": ["2026-11-14T06:51"], "sunset": ["2026-11-14T17:02"]}}

    async def fetch(*a, **k):
        return {"name": "家"}, fc, {"current": {"pm2_5": 20}}
    monkeypatch.setattr(device_homes, "get", lambda d: {"name": "家", "latitude": 1, "longitude": 2})
    monkeypatch.setattr(open_meteo, "fetch", fetch)
    monkeypatch.setattr(open_meteo, "fetch_detail", fetch)
    ask = lambda item: asyncio.run(command_exec._weather("d1", 0, "", item))
    assert ask("high") == "今天最高 14 度。" and ask("low") == "今天最低 5 度。"
    assert ask("humidity") == "现在外面湿度 61%。" and ask("sunset") == "今天日落是 17:02。" and ask("sunrise") == "今天日出是 06:51。"
    assert ask("air").startswith("现在空气") and "PM2.5 是 20" in ask("air")
    assert "现在10度" in ask("now")


def test_open_a_page_by_its_full_name():
    page = lambda s: (p := plan(s)) and p.tool == "self.screen.open_page" and p.args["page"]
    for say, want in (("回首页", "home"), ("回到首页吧", "home"), ("返回主页", "home"), ("嗯，打开设置", "settings"), ("打开天气页面", "weather"),
                      ("打开工作台", "work"), ("看看学习记录页面", None), ("打开相册", "album"), ("关掉这个页面", "close")):
        assert (page(say) or None) == want, say
    assert {p for p, _ in cm.PAGE_WORDS} <= set(cm.PAGE_IDS)
    for say in ("返回", "关掉", "首页", "专注", "设置", "打开首页的灯", "打开天气预报的网站", "关闭屏幕", "把首页改一下", "设置一个闹钟"):
        assert not page(say), say


def test_fillers_and_bare_play():
    assert plan("嗯今天天气怎么样").note == "weather" and plan("呃，小麦小麦，现在几点了").kind == "answer"
    assert plan("播放").args == {"action": "resume"}      # 没有暂停着的：设备回 pass，照常交给大模型
    for say in ("嗯", "哎呀", "嗯嗯嗯"):
        assert plan(say) is None, say
