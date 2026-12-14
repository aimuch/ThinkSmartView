"""管理后台页面接口：大模型、语音合成、意图识别的读写，切换失败回滚，表情单发。全部使用临时配置文件。"""

import asyncio

import aiohttp
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from core.admin import catalog, config_store, connections, pages
from core.admin import admin_handler as ah
from core.agent import llm_router, reports
from core.providers.asr import doubao_stream

CUSTOM_YAML = """\
selected_module:
  LLM: ClaudeCLI
  Intent: nointent
LLM:
  ClaudeCLI:
    type: claude_cli
    model: haiku
    effort: low
    workdir: ~/xiaozhi-workspace
    allowed_tools: [Read, Grep, Glob]
    permission_mode: default
    turn_timeout_seconds: 120
  ClaudeAPI:
    type: openai
    base_url: https://api.anthropic.com/v1/
    model_name: claude-haiku-5-5
    api_key: 你的Claude API Key
"""


@pytest.fixture
def cfg_path(tmp_path) -> Path:
    p = tmp_path / ".config.yaml"
    p.write_text(CUSTOM_YAML, encoding="utf-8")
    return p


def merged(path):
    return config_store.load_merged(custom_path=path)


# ---------- 大模型 ----------

def test_describe_llm_kinds_and_vendors(cfg_path):
    d = pages.describe_llm(merged(cfg_path))
    assert d["kind"] == "cli" and d["vendor"] is None
    vendors = {v["id"]: v for v in d["vendors"]}
    assert [v["id"] for v in catalog.LLM_VENDORS] == list(vendors)
    assert vendors["claude"]["configured"] is False  # 占位 Key 不算配置好
    assert vendors["openai"]["base_url"] == "https://api.openai.com/v1" and vendors["openai"]["configured"] is False
    assert vendors["deepseek"]["base_url"] == "https://api.deepseek.com"  # 上游条目用的是 url 字段
    assert d["claude"]["values"]["allowed_tools"] == ["Read", "Grep", "Glob"]
    assert pages.llm_kind(merged(cfg_path), "OllamaLLM") == "other"


def test_save_vendor_creates_new_entry_and_masks_key(cfg_path):
    changed = pages.save_vendor("kimi", {"base_url": "https://api.moonshot.cn/v1", "model": "kimi-latest",
                                         "api_key": "sk-kimi-1234567890"}, merged(cfg_path), cfg_path)
    assert set(changed) == {"base_url", "model_name", "api_key"}
    entry = merged(cfg_path)["LLM"]["KimiLLM"]
    assert entry["type"] == "openai" and entry["api_key"] == "sk-kimi-1234567890"
    v = pages.describe_vendor(catalog.VENDOR_BY_ID["kimi"], merged(cfg_path))
    assert v["configured"] and v["key_hint"] == "sk-k…7890" and "sk-kimi-1234567890" not in str(v)
    # 再保存一次、Key 留空：不修改
    assert pages.save_vendor("kimi", {"base_url": "https://api.moonshot.cn/v1", "model": "kimi-latest", "api_key": ""},
                             merged(cfg_path), cfg_path) == []


def test_save_vendor_keeps_upstream_url_field(cfg_path):
    pages.save_vendor("deepseek", {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat",
                                   "api_key": "sk-ds-1234567890"}, merged(cfg_path), cfg_path)
    custom = config_store.load_custom(cfg_path)["LLM"]["DeepSeekLLM"]
    assert custom["url"] == "https://api.deepseek.com/v1" and "base_url" not in custom and "type" not in custom


@pytest.mark.parametrize("payload, message", [
    ({"base_url": "ftp://x", "model": "m"}, "http"),
    ({"base_url": "https://x/v1", "model": ""}, "模型"),
    ({"base_url": "https://x/v1", "model": "m", "api_key": "sk bad"}, "空格"),
])
def test_save_vendor_validation(cfg_path, payload, message):
    with pytest.raises(ValueError, match=message):
        pages.save_vendor("openai", payload, merged(cfg_path), cfg_path)
    with pytest.raises(KeyError):
        pages.save_vendor("nope", payload, merged(cfg_path), cfg_path)


def test_save_claude_cli_validates_choices(cfg_path):
    with pytest.raises(ValueError, match="思考力度"):
        pages.save_claude_cli({"effort": "superhigh"}, merged(cfg_path), cfg_path)
    with pytest.raises(ValueError, match="权限模式"):
        pages.save_claude_cli({"permission_mode": "whatever"}, merged(cfg_path), cfg_path)
    with pytest.raises(ValueError, match="工具名"):
        pages.save_claude_cli({"allowed_tools": ["Read", "rm -rf"]}, merged(cfg_path), cfg_path)
    with pytest.raises(ValueError, match="工作目录"):
        pages.save_claude_cli({"workdir": " "}, merged(cfg_path), cfg_path)
    with pytest.raises(ValueError, match="0 或正数"):
        pages.save_claude_cli({"turn_timeout_seconds": "-1"}, merged(cfg_path), cfg_path)
    with pytest.raises(ValueError, match="大于 0"):
        pages.save_claude_cli({"filler_delay_seconds": "0"}, merged(cfg_path), cfg_path)
    # 超时、空闲关闭、自动接续填 0 有特别含义（不限制 / 每轮关闭 / 不自动接续），要能保存
    assert pages.save_claude_cli({"turn_timeout_seconds": "0"}, merged(cfg_path), cfg_path) == ["turn_timeout_seconds"]
    assert merged(cfg_path)["LLM"]["ClaudeCLI"]["turn_timeout_seconds"] == 0
    changed = pages.save_claude_cli({"effort": "medium", "allowed_tools": ["Read", "WebSearch"], "model": "sonnet"},
                                    merged(cfg_path), cfg_path)
    entry = merged(cfg_path)["LLM"]["ClaudeCLI"]
    assert set(changed) == {"effort", "allowed_tools", "model"}
    assert entry["effort"] == "medium" and entry["allowed_tools"] == ["Read", "WebSearch"]


def test_claude_levels_and_web_switch(cfg_path):
    d = pages.describe_claude_cli(merged(cfg_path))
    assert d["level"] == "read" and d["web"] is False
    assert [o["value"] for o in d["options"]["model"]] == ["haiku", "sonnet", "opus", "fable"]
    assert [o["value"] for o in d["options"]["effort"]] == ["low", "medium", "high", "xhigh", "max"]
    pages.save_claude_cli({"level": "edit", "web": True, "effort": "xhigh"}, merged(cfg_path), cfg_path)
    e = merged(cfg_path)["LLM"]["ClaudeCLI"]
    assert e["permission_mode"] == "acceptEdits" and e["effort"] == "xhigh"
    assert e["allowed_tools"] == ["Read", "Grep", "Glob", "Write", "Edit", "WebSearch", "WebFetch"]
    d = pages.describe_claude_cli(merged(cfg_path))
    assert d["level"] == "edit" and d["web"] is True
    pages.save_claude_cli({"level": "auto", "web": False}, merged(cfg_path), cfg_path)
    e = merged(cfg_path)["LLM"]["ClaudeCLI"]
    assert e["permission_mode"] == "auto" and "Bash" in e["allowed_tools"] and "WebSearch" not in e["allowed_tools"]
    with pytest.raises(ValueError, match="权限级别"):
        pages.save_claude_cli({"level": "root"}, merged(cfg_path), cfg_path)


def test_claude_custom_level_keeps_tools(cfg_path):
    cfg_path.write_text(CUSTOM_YAML.replace("allowed_tools: [Read, Grep, Glob]", "allowed_tools: [Read, Bash]"), encoding="utf-8")
    assert pages.describe_claude_cli(merged(cfg_path))["level"] == "custom"
    pages.save_claude_cli({"level": "custom", "web": True}, merged(cfg_path), cfg_path)
    e = merged(cfg_path)["LLM"]["ClaudeCLI"]
    assert e["allowed_tools"] == ["Read", "Bash", "WebSearch", "WebFetch"] and e["permission_mode"] == "default"


def test_vendor_test_config_prefers_unsaved_values(cfg_path):
    with pytest.raises(ValueError, match="API Key"):
        pages.vendor_test_config("claude", {}, merged(cfg_path))
    cfg = pages.vendor_test_config("claude", {"api_key": "sk-new-123", "model": "claude-sonnet-5-5"}, merged(cfg_path))
    assert cfg["api_key"] == "sk-new-123" and cfg["model_name"] == "claude-sonnet-5-5"
    assert cfg["base_url"] == "https://api.anthropic.com/v1/" and cfg["type"] == "openai"
    assert pages.vendor_test_config("custom", {"base_url": "http://127.0.0.1:1234/v1", "model": "m"},
                                    merged(cfg_path))["api_key"] == "not-needed"


def test_desired_intent(cfg_path):
    m = merged(cfg_path)
    assert pages.desired_intent(m, "ClaudeCLI", cfg_path) == "nointent"
    assert pages.desired_intent(m, "ClaudeAPI", cfg_path) == "function_call"  # 所有 API 模型都能用插件
    assert pages.desired_intent(m, "DeepSeekLLM", cfg_path) == "function_call"
    pages.remember_api_intent("nointent", cfg_path)
    assert pages.desired_intent(m, "DeepSeekLLM", cfg_path) == "nointent"


# ---------- 语音识别、语音合成、意图识别 ----------

def test_describe_asr_and_tts(cfg_path):
    asr = pages.describe_asr(merged(cfg_path))
    assert asr["selected"] and "label" in asr
    tts = pages.describe_tts(merged(cfg_path))
    assert tts["voice"] == "zh-CN-XiaoxiaoNeural" and len(tts["voices"]) == 14
    assert all(v["value"].startswith("zh-") for v in tts["voices"])


def test_save_tts_voice(cfg_path):
    with pytest.raises(ValueError):
        pages.save_tts_voice("en-US-AvaNeural", merged(cfg_path), cfg_path)
    assert pages.save_tts_voice("zh-CN-YunxiNeural", merged(cfg_path), cfg_path) == ["voice"]
    assert merged(cfg_path)["TTS"]["EdgeTTS"]["voice"] == "zh-CN-YunxiNeural"


def test_qwen3_tts_engine(cfg_path):
    """千问 TTS：没有条目时第一次保存按默认值新建；必须有 Key；Key 留空表示不改；音色要在列表里。"""
    d = pages.describe_tts(merged(cfg_path))
    assert d["engine"] == "edge" and [e["id"] for e in d["engines"]] == ["edge", "qwen3", "lan"]
    q = d["engines"][1]
    assert q["exists"] is False and q["key_set"] is False and q["configured"] is False
    assert any(v["value"] == "Jada" and "上海" in v["group"] for v in q["voices"])
    with pytest.raises(ValueError, match="API Key"):
        pages.save_tts("qwen3", {"voice": "Jada"}, merged(cfg_path), cfg_path)
    with pytest.raises(ValueError, match="音色"):
        pages.save_tts("qwen3", {"voice": "zh-CN-YunxiNeural", "api_key": "sk-abcdef123456789"}, merged(cfg_path), cfg_path)
    changed = pages.save_tts("qwen3", {"voice": "Jada", "api_key": "sk-abcdef123456789"}, merged(cfg_path), cfg_path)
    assert set(changed) == {"voice", "api_key", "model", "language_type", "output_dir"}
    entry = merged(cfg_path)["TTS"]["Qwen3TTS"]
    assert entry["type"] == "qwen3_tts" and entry["voice"] == "Jada" and entry["model"] == "qwen3-tts-flash"
    assert pages.save_tts("qwen3", {"voice": "Dylan", "api_key": ""}, merged(cfg_path), cfg_path) == ["voice"]
    assert merged(cfg_path)["TTS"]["Qwen3TTS"]["api_key"] == "sk-abcdef123456789"
    q = pages.describe_tts(merged(cfg_path))["engines"][1]
    assert q["configured"] and q["key_hint"] == "sk-a…6789" and q["voice"] == "Dylan" and not q["using"]
    with pytest.raises(KeyError):
        pages.save_tts("nope", {"voice": "Jada"}, merged(cfg_path), cfg_path)


def test_save_vad_silence(cfg_path):
    v = pages.describe_asr(merged(cfg_path))["vad"]
    assert v["selected"] == "SileroVAD" and v["supported"] and v["silence_ms"] == 800
    for bad in ("abc", "100", "6000", "1.5"):
        with pytest.raises(ValueError, match="200～5000"):
            pages.save_vad_silence(bad, merged(cfg_path), cfg_path)
    assert pages.save_vad_silence("1000", merged(cfg_path), cfg_path) == 1000
    assert merged(cfg_path)["VAD"]["SileroVAD"]["min_silence_duration_ms"] == 1000
    assert pages.save_vad_silence(1000, merged(cfg_path), cfg_path) is None  # 没变不写


def test_describe_vad_flags_stream_asr(cfg_path):
    cfg_path.write_text(CUSTOM_YAML.replace("selected_module:\n", "selected_module:\n  ASR: AliyunStreamASR\n"),
                        encoding="utf-8")
    assert pages.describe_vad(merged(cfg_path))["asr_stream"] is True
    # 豆包也是流式，但它按这里的时长断句
    cfg_path.write_text(CUSTOM_YAML.replace("selected_module:\n", "selected_module:\n  ASR: DoubaoStreamASRV2\n"),
                        encoding="utf-8")
    v = pages.describe_vad(merged(cfg_path))
    assert v["asr_stream"] is False and v["asr_doubao"] is True


def test_intent_plugins_keep_manual_extras(cfg_path):
    cfg_path.write_text(CUSTOM_YAML + """Intent:
  function_call:
    functions: [get_weather, my_custom_plugin]
""", encoding="utf-8")
    d = pages.describe_intent(merged(cfg_path))
    assert d["locked"] is True and d["mode"] == "nointent" and d["extra"] == ["my_custom_plugin"]
    assert next(p for p in d["plugins"] if p["name"] == "web_search")["needs_config"] is True  # 上游默认 Key 是 mk-xxx
    with pytest.raises(ValueError):
        pages.save_intent_plugins(["evil"], merged(cfg_path), cfg_path)
    pages.save_intent_plugins(["play_music", "get_weather"], merged(cfg_path), cfg_path)
    assert merged(cfg_path)["Intent"]["function_call"]["functions"] == ["get_weather", "play_music", "my_custom_plugin"]


def test_home_systems_live_outside_the_intent_list(cfg_path):
    """家里的系统（设计画布第 63 块）：意图识别页不列；在那里保存不丢；外部服务页单独开关。"""
    cfg_path.write_text(CUSTOM_YAML + """Intent:
  function_call:
    functions: [get_weather, smart_hub]
""", encoding="utf-8")
    d = pages.describe_intent(merged(cfg_path))
    assert not any(p.get("home") for p in d["plugins"]) and "智能桌面（DeskHub）" in d["home"]
    pages.save_intent_plugins(["play_music"], merged(cfg_path), cfg_path)          # 意图识别页发来的列表里没有它们
    assert merged(cfg_path)["Intent"]["function_call"]["functions"] == ["play_music", "smart_hub"]
    pages.save_home_plugin("rack_status", True, merged(cfg_path), cfg_path)
    pages.save_home_plugin("smart_hub", False, merged(cfg_path), cfg_path)
    assert merged(cfg_path)["Intent"]["function_call"]["functions"] == ["play_music", "rack_status"]
    home = {p["name"]: p for p in pages.home_plugins(merged(cfg_path))}
    assert list(home) == ["smart_hub", "rack_status", "repo_status", "desk_hub", "home_assistant"] and home["rack_status"]["enabled"]
    assert home["smart_hub"]["needs_config"] and not home["repo_status"]["needs_config"]       # 令牌是必填的；仓库同步没有必填
    with pytest.raises(ValueError):
        pages.save_home_plugin("get_weather", True, merged(cfg_path), cfg_path)


# ---------- HTTP：切换、回滚、联动 ----------

@pytest.fixture
async def client(cfg_path):
    app = web.Application()
    config = {"selected_module": {"LLM": "ClaudeCLI", "Intent": "nointent"}, "LLM": {}, "Intent": {}}
    handler = ah.AdminHandler(config, ws_server=None, config_path=cfg_path)
    handler.register(app)
    async with TestClient(TestServer(app)) as c:
        await c.post("/admin/api/setup", json={"password": "pass-1234"})
        c.handler = handler
        yield c


async def test_switch_failure_restores_selection(cfg_path, monkeypatch):
    """切换失败时，磁盘上的选择要恢复成原来的，避免下次启动出问题。"""
    def boom(*a, **k):
        raise RuntimeError("load failed.")
    monkeypatch.setattr(ah, "initialize_modules", boom)
    ws = SimpleNamespace(config_lock=asyncio.Lock(), _llm="old-llm")
    running = {"selected_module": {"LLM": "ClaudeCLI"}, "LLM": {}}
    h = ah.AdminHandler(running, ws_server=ws, config_path=cfg_path)
    result = await h._switch("LLM", "ChatGLMLLM")
    assert result["ok"] is False and "已恢复为原来的 ClaudeCLI" in result["note"] and "。。" not in result["note"]
    assert merged(cfg_path)["selected_module"]["LLM"] == "ClaudeCLI" and ws._llm == "old-llm"


async def test_llm_use_links_intent(client, cfg_path):
    r = await client.post("/admin/api/llm/use", json={"kind": "api", "vendor": "deepseek"})
    assert r.status == 400 and "还没配置好" in (await r.json())["error"]
    r = await client.post("/admin/api/llm/vendors/deepseek",
                          json={"base_url": "https://api.deepseek.com", "model": "deepseek-chat", "api_key": "sk-ds-123456789"})
    assert r.status == 200
    r = await client.post("/admin/api/llm/use", json={"kind": "api", "vendor": "deepseek"})
    data = await r.json()
    assert r.status == 200 and "用插件" in data["note"]
    m = merged(cfg_path)["selected_module"]
    assert m["LLM"] == "DeepSeekLLM" and m["Intent"] == "function_call"
    # 回到 Claude CLI：意图识别自动改回 nointent；API 模式下不能选插件的限制随之生效
    r = await client.post("/admin/api/llm/use", json={"kind": "cli"})
    assert r.status == 200 and merged(cfg_path)["selected_module"]["Intent"] == "nointent"
    r = await client.post("/admin/api/intent", json={"mode": "function_call", "functions": []})
    assert r.status == 400


async def test_saving_non_default_model_updates_running_config(client):
    """后台保存不是默认的模型后，运行中的配置要跟着更新：呼名切模型照它判断是否配好、创建实例，不用重启。"""
    assert "DeepSeekLLM" not in client.handler.config["LLM"]
    r = await client.post("/admin/api/llm/vendors/deepseek",
                          json={"base_url": "https://api.deepseek.com", "model": "deepseek-chat", "api_key": "sk-ds-123456789"})
    assert r.status == 200 and (await r.json())["note"] == "已保存"
    running = client.handler.config
    assert running["selected_module"]["LLM"] == "ClaudeCLI"  # 默认模型不变
    assert running["LLM"]["DeepSeekLLM"]["model_name"] == "deepseek-chat"
    assert llm_router.model_ready(running, "DeepSeekLLM")
    await client.post("/admin/api/llm/vendors/deepseek", json={"base_url": "https://api.deepseek.com", "model": "deepseek-reasoner"})
    assert running["LLM"]["DeepSeekLLM"]["model_name"] == "deepseek-reasoner"
    # Claude Code 不是默认时改它的设置（例如把权限从 Auto 调回只读），呼名切过去也要用上新设置
    assert (await client.post("/admin/api/llm/use", json={"kind": "api", "vendor": "deepseek"})).status == 200
    assert running["selected_module"]["LLM"] == "DeepSeekLLM"
    r = await client.post("/admin/api/llm/claude", json={"level": "auto"})
    assert r.status == 200 and running["LLM"]["ClaudeCLI"]["permission_mode"] == "auto"
    r = await client.post("/admin/api/llm/claude", json={"level": "read"})
    assert r.status == 200 and running["LLM"]["ClaudeCLI"]["permission_mode"] == "default"
    assert "Bash" not in running["LLM"]["ClaudeCLI"]["allowed_tools"]


async def test_llm_and_page_endpoints(client):
    data = await (await client.get("/admin/api/llm")).json()
    assert data["kind"] == "cli" and "install" in data["claude"]
    r = await client.post("/admin/api/llm/claude", json={"effort": "nope"})
    assert r.status == 400 and "思考力度" in (await r.json())["error"]
    assert (await client.get("/admin/api/asr")).status == 200
    tts = await (await client.get("/admin/api/tts")).json()
    assert len(tts["voices"]) == 14
    assert (await client.get("/admin/api/tts/preview?voice=en-US-AvaNeural")).status == 400
    r = await client.post("/admin/api/tts", json={"voice": "zh-CN-YunxiNeural"})
    assert r.status == 200 and (await r.json())["changed"] == ["voice"]
    # 千问 TTS：没保存 Key 不能试听；保存音色和 Key 后改用它
    assert (await client.get("/admin/api/tts/preview?engine=qwen3&voice=Jada")).status == 400
    assert (await client.get("/admin/api/tts/preview?engine=qwen3&voice=bogus")).status == 400
    r = await client.post("/admin/api/tts", json={"engine": "qwen3", "voice": "Jada", "api_key": "sk-abcdef123456789"})
    assert r.status == 200, await r.text()
    tts = await (await client.get("/admin/api/tts")).json()
    assert tts["selected"] == "Qwen3TTS" and tts["engine"] == "qwen3" and tts["voice"] == "Jada"
    assert "sk-abcdef123456789" not in await (await client.get("/admin/api/tts")).text()
    r = await client.post("/admin/api/tts", json={"engine": "edge", "voice": "zh-CN-YunxiNeural"})
    assert r.status == 200 and (await (await client.get("/admin/api/tts")).json())["engine"] == "edge"
    intent = await (await client.get("/admin/api/intent")).json()
    assert intent["locked"] is True
    for path in ("llm", "asr", "tts", "intent"):
        await client.post("/admin/api/logout", json={})
        assert (await client.get(f"/admin/api/{path}")).status == 401
        await client.post("/admin/api/login", json={"password": "pass-1234"})


# ---------- 本机设备接口（/kiosk） ----------

@pytest.fixture
def kiosk(client, tmp_path, monkeypatch):
    """不登录也能用；Claude Code 当作已安装；设备记住的模型写到临时文件。"""
    from core.agent.session_store import SessionStore

    monkeypatch.setattr(llm_router, "_store", SessionStore(tmp_path / "agent_sessions.json", "last_model"))
    monkeypatch.setattr(ah.AdminHandler, "_claude_install", lambda self, merged, version=True: {"installed": True})
    return client


async def test_kiosk_llm_list_and_device_model(kiosk):
    r = await kiosk.post("/admin/api/llm/vendors/deepseek",
                         json={"base_url": "https://api.deepseek.com", "model": "deepseek-chat", "api_key": "sk-ds-123456789"})
    assert r.status == 200
    await kiosk.post("/admin/api/logout", json={})
    data = await (await kiosk.get("/kiosk/llm")).json()
    assert data["ok"] and data["selected"] == data["default"] == "ClaudeCLI" and data["kind"] == "cli"
    assert [(o["kind"], o["vendor"], o["entry"]) for o in data["options"]] == \
        [("cli", "claude-code", "ClaudeCLI"), ("api", "deepseek", "DeepSeekLLM")]  # 没配好的厂商不列
    assert data["options"][1]["model"] == "deepseek-chat"
    assert "claude" in data["options"][0]["calls"]            # 称呼：「嗨 + 称呼」临时叫它
    # 设备上次切到的模型（呼名或在屏幕上切换）才是它实际会用的
    llm_router.store().put("dev-1", {"model": "DeepSeekLLM"})
    data = await (await kiosk.get("/kiosk/llm?device=dev-1")).json()
    assert data["selected"] == "DeepSeekLLM" and data["default"] == "ClaudeCLI"
    llm_router.store().put("dev-1", {"model": "ChatGLMLLM"})  # 没配好：退回默认
    assert (await (await kiosk.get("/kiosk/llm?device=dev-1")).json())["selected"] == "ClaudeCLI"


async def test_kiosk_llm_use_is_per_device(kiosk, cfg_path, monkeypatch):
    """设备上切模型同呼名切换：只切这台设备（在线连接马上跟着切）、记住它；后台默认模型和意图识别不变，
    运行中的默认实例不重建；直接返回切换后的模型列表。"""
    switched = []
    monkeypatch.setattr(llm_router, "switch", lambda conn, name, remember=True: switched.append((conn.session_id, name, remember)))
    rebuilt = []
    monkeypatch.setattr(ah, "initialize_modules", lambda *a, **k: rebuilt.append(k) or {})
    await kiosk.post("/admin/api/llm/vendors/deepseek",
                     json={"base_url": "https://api.deepseek.com", "model": "deepseek-chat", "api_key": "sk-ds-123456789"})
    await kiosk.post("/admin/api/logout", json={})
    before = cfg_path.read_text(encoding="utf-8")
    mine = SimpleNamespace(session_id="s-8", device_id="dev-8", client_ip="127.0.0.1")
    other = SimpleNamespace(session_id="s-9", device_id="dev-9", client_ip="127.0.0.1")
    connections.register(mine)
    connections.register(other)
    try:
        r = await kiosk.post("/kiosk/llm/use", json={"kind": "api", "vendor": "deepseek", "device": "dev-8"})
        data = await r.json()
        assert r.status == 200 and data["ok"]
        assert data["selected"] == "DeepSeekLLM" and data["default"] == "ClaudeCLI"  # 返回切换后的列表
        assert [o["entry"] for o in data["options"]] == ["ClaudeCLI", "DeepSeekLLM"]
        assert switched == [("s-8", "DeepSeekLLM", False)]  # 别的设备不动
        assert llm_router.store().get("dev-8")["model"] == "DeepSeekLLM"
        assert cfg_path.read_text(encoding="utf-8") == before and rebuilt == []  # 不写配置、不重建默认实例
        # 后台保存了但没设成默认的条目补进运行中的配置，切换时照它创建实例
        assert kiosk.handler.config["LLM"]["DeepSeekLLM"]["model_name"] == "deepseek-chat"
        assert kiosk.handler.config["selected_module"] == {"LLM": "ClaudeCLI", "Intent": "nointent"}

        r = await kiosk.post("/kiosk/llm/use", json={"kind": "cli", "device": "dev-8"})
        assert r.status == 200 and switched[-1] == ("s-8", "ClaudeCLI", False)
        assert (await r.json())["selected"] == "ClaudeCLI"
        r = await kiosk.post("/kiosk/llm/use", json={"kind": "api", "vendor": "openai", "device": "dev-8"})
        assert r.status == 400 and "还没配置好" in (await r.json())["error"] and len(switched) == 2
        assert (await kiosk.post("/kiosk/llm/use", json={"kind": "cli"})).status == 400  # 要说明是哪台设备
    finally:
        connections.unregister(mine)
        connections.unregister(other)


async def test_kiosk_llm_use_failure_keeps_old_model(kiosk, monkeypatch):
    def boom(conn, name, remember=True):
        raise RuntimeError("claude 启动失败")
    monkeypatch.setattr(llm_router, "switch", boom)
    await kiosk.post("/admin/api/llm/vendors/deepseek",
                     json={"base_url": "https://api.deepseek.com", "model": "deepseek-chat", "api_key": "sk-ds-123456789"})
    await kiosk.post("/admin/api/logout", json={})
    llm_router.store().put("dev-8", {"model": "DeepSeekLLM"})
    fake = SimpleNamespace(session_id="s-8", device_id="dev-8", client_ip="127.0.0.1")
    connections.register(fake)
    try:
        r = await kiosk.post("/kiosk/llm/use", json={"kind": "cli", "device": "dev-8"})
        assert r.status == 500 and "claude 启动失败" in (await r.json())["error"]
        assert llm_router.store().get("dev-8")["model"] == "DeepSeekLLM"  # 还记着原来的
        llm_router.store().forget("dev-8")
        r = await kiosk.post("/kiosk/llm/use", json={"kind": "cli", "device": "dev-8"})
        assert r.status == 500 and llm_router.store().get("dev-8") is None
    finally:
        connections.unregister(fake)


async def test_kiosk_grok_bot_is_per_device(kiosk, cfg_path, monkeypatch):
    """Grok Bot 也列出来；选它和喊称呼一样：只切这台设备、记住它，默认模型不变。"""
    switched = []
    monkeypatch.setattr(llm_router, "switch", lambda conn, name, remember=True: switched.append((conn.session_id, name, remember)))
    custom = config_store.load_custom(cfg_path)
    custom["LLM"]["GrokBot_孙悟空"] = {"type": "grok_bot", "bot_id": "bot-1", "bot_name": "孙悟空"}
    custom["LLM"]["GrokBot_没勾好"] = {"type": "grok_bot", "bot_name": "没勾好"}
    config_store.save_custom(custom, cfg_path)
    await kiosk.post("/admin/api/logout", json={})
    data = await (await kiosk.get("/kiosk/llm?device=dev-1")).json()
    assert data["options"][-1] == {"kind": "grok", "vendor": "grok_bot", "label": "孙悟空",
                                   "entry": "GrokBot_孙悟空", "model": "Grok Bot", "calls": [], "logo": "grok-color"}
    assert all(o["entry"] != "GrokBot_没勾好" for o in data["options"])  # 没有 bot_id 的不列
    mine = SimpleNamespace(session_id="s-1", device_id="dev-1", client_ip="127.0.0.1")
    other = SimpleNamespace(session_id="s-2", device_id="dev-2", client_ip="127.0.0.1")
    connections.register(mine)
    connections.register(other)
    try:
        body = {"kind": "grok", "vendor": "grok_bot", "entry": "GrokBot_孙悟空", "device": "dev-1"}
        r = await kiosk.post("/kiosk/llm/use", json=body)
        assert r.status == 200 and (await r.json())["ok"]
        assert switched == [("s-1", "GrokBot_孙悟空", False)]  # 别的设备不动
        assert merged(cfg_path)["selected_module"]["LLM"] == "ClaudeCLI"  # 默认模型不变
        assert llm_router.store().get("dev-1")["model"] == "GrokBot_孙悟空"
        data = await (await kiosk.get("/kiosk/llm?device=dev-1")).json()
        assert data["selected"] == "GrokBot_孙悟空" and data["default"] == "ClaudeCLI"
        assert (await kiosk.post("/kiosk/llm/use", json={**body, "device": ""})).status == 400
        assert (await kiosk.post("/kiosk/llm/use", json={**body, "entry": "GrokBot_没勾好"})).status == 404
        assert (await kiosk.post("/kiosk/llm/use", json={**body, "entry": "DeepSeekLLM"})).status == 404
    finally:
        connections.unregister(mine)
        connections.unregister(other)


async def test_kiosk_reports(kiosk):
    reports.clear()
    try:
        assert (await kiosk.post("/kiosk/reports", json={})).status == 400
        reports.add("dev-1", "bot-1", "孙悟空做完了：好。")
        data = await (await kiosk.post("/kiosk/reports", json={"device": "dev-1", "quiet": True})).json()
        assert {k: data[k] for k in ("ok", "count", "playing")} == {"ok": True, "count": 1, "playing": False}
        assert "dev-1" in reports._quiet
        data = await (await kiosk.post("/kiosk/reports", json={"device": "dev-1", "play": True})).json()
        assert {k: data[k] for k in ("ok", "count", "playing")} == {"ok": True, "count": 1, "playing": False}  # 设备没连着，念不了
        assert "dev-1" not in reports._quiet
    finally:
        reports.clear()


async def test_kiosk_asr(kiosk):
    pcm = b"\x00\x10" * 16000  # 1 秒
    assert (await kiosk.post("/kiosk/asr", data=pcm)).status == 501  # 服务没在跑识别
    heard = []

    class LocalASR:
        def recognize_pcm(self, data):
            heard.append(len(data))
            return "小麦小麦"
    kiosk.handler.ws_server = SimpleNamespace(_asr=LocalASR())
    data = await (await kiosk.post("/kiosk/asr", data=pcm)).json()
    assert data["ok"] and data["text"] == "小麦小麦" and isinstance(data["ms"], int) and heard == [32000]
    assert (await kiosk.post("/kiosk/asr", data=b"")).status == 400
    assert (await kiosk.post("/kiosk/asr", data=b"\x00" * (ah.KIOSK_ASR_MAX_BYTES + 2))).status == 400
    kiosk.handler.ws_server = SimpleNamespace(_asr=object())  # 豆包之类的远程识别
    assert (await kiosk.post("/kiosk/asr", data=pcm)).status == 501


async def test_kiosk_chat_history_and_clear(kiosk, tmp_path, monkeypatch):
    from core.agent import chat_history

    monkeypatch.setattr(chat_history, "get_project_dir", lambda: str(tmp_path))
    store = chat_history.db()
    store.insert("dev-1", "DeepSeekLLM", "user", "我叫小明")
    store.insert("dev-1", "DeepSeekLLM", "assistant", "你好小明")
    store.insert("dev-1", "ClaudeCLI", "user", "看看日志")
    store.insert("dev-2", "DeepSeekLLM", "user", "别人的")
    assert (await kiosk.get("/kiosk/chat/history")).status == 400
    data = await (await kiosk.get("/kiosk/chat/history?device=dev-1&limit=1")).json()
    assert data["ok"] and {k: [m["text"] for m in v] for k, v in data["models"].items()} == \
        {"DeepSeekLLM": ["你好小明"], "ClaudeCLI": ["看看日志"]}
    assert (await kiosk.get("/kiosk/chat/history?device=dev-1&limit=x")).status == 400

    store.set_memory("dev-1", "- 用户叫小明", "summary", progress={"DeepSeekLLM": 1})
    data = await (await kiosk.post("/kiosk/chat/clear", json={"device": "dev-1", "memory_only": True})).json()
    assert data == {"ok": True, "deleted": 0, "agents": []}
    assert store.memory("dev-1")["summary"] == "" and store.progress("dev-1") == {"DeepSeekLLM": 1}
    assert (await kiosk.post("/kiosk/chat/clear", json={})).status == 400
    data = await (await kiosk.post("/kiosk/chat/clear", json={"device": "dev-1"})).json()
    assert data == {"ok": True, "deleted": 3, "agents": ["Claude"]}
    assert (await (await kiosk.get("/kiosk/chat/history?device=dev-1")).json())["models"] == {}
    assert store.models("dev-2") == ["DeepSeekLLM"]


async def test_memory_page(client, tmp_path):
    from core.agent import chat_history

    store = chat_history.db()
    store.insert("dev-1", "DeepSeekLLM", "user", "我叫小明")
    store.insert("dev-1", "ClaudeCLI", "user", "看看日志")
    store.set_memory("dev-1", "- 用户叫小明", "summary")
    data = await (await client.get("/admin/api/memory")).json()
    assert data["ok"] and data["settings"]["max_messages"] == 30
    [dev] = data["devices"]
    assert dev["device"] == "dev-1" and dev["memory"]["summary"] == "- 用户叫小明" and dev["memory"]["source"] == "summary"
    assert dev["memory"]["updated"] and dev["online"] is False
    assert {(m["entry"], m["count"], m["agent"]) for m in dev["models"]} == {("DeepSeekLLM", 1, False), ("ClaudeCLI", 1, True)}

    v = dev["memory"]["version"]
    r = await client.post("/admin/api/memory/save", json={"device": "dev-1", "summary": "- 用户叫小红", "version": v})
    assert r.status == 200 and (await r.json())["memory"]["summary"] == "- 用户叫小红"
    assert store.memory("dev-1")["source"] == "manual"
    r = await client.post("/admin/api/memory/save", json={"device": "dev-1", "summary": "旧的", "version": v})
    assert r.status == 409 and (await r.json())["memory"]["summary"] == "- 用户叫小红"
    r = await client.post("/admin/api/memory/save", json={"device": "dev-1", "summary": ""})
    assert r.status == 200 and store.memory("dev-1")["summary"] == ""
    assert (await client.post("/admin/api/memory/save", json={"device": "dev-1"})).status == 400
    assert (await client.post("/admin/api/memory/save", json={"device": "dev-1", "summary": "长" * 5001})).status == 400

    await client.post("/admin/api/logout", json={})
    assert (await client.get("/admin/api/memory")).status == 401
    assert (await client.post("/admin/api/memory/save", json={"device": "dev-1", "summary": "x"})).status == 401


def test_sherpa_recognize_pcm():
    from core.providers.asr.sherpa_onnx_local import ASRProvider

    seen = {}

    class Stream:
        result = SimpleNamespace(text="小麦小麦")

        def accept_waveform(self, rate, samples):
            seen.update(rate=rate, samples=samples)

    asr = ASRProvider.__new__(ASRProvider)
    asr.model = SimpleNamespace(create_stream=Stream, decode_stream=lambda s: None)
    assert asr.recognize_pcm(b"\x00\x40\x00\xc0\x01") == "小麦小麦"  # 多出的半个采样丢掉
    assert seen["rate"] == 16000 and list(seen["samples"]) == [0.5, -0.5]


async def test_kiosk_only_from_this_machine(kiosk, monkeypatch):
    calls = [("get", "/kiosk/llm", None), ("post", "/kiosk/llm/use", {"kind": "cli"}),
             ("post", "/kiosk/reports", {"device": "dev-1"}), ("post", "/kiosk/asr", None),
             ("post", "/kiosk/tts", {"text": "该晾衣服了"}),
             ("get", "/kiosk/chat/history?device=dev-1", None), ("post", "/kiosk/chat/clear", {"device": "dev-1"}),
             ("get", "/kiosk/geocode?q=青浦", None), ("post", "/kiosk/home", {"device": "dev-1", "place": None})]
    for method, path, body in calls:  # 本机反向代理转发来的不算本机
        r = await getattr(kiosk, method)(path, json=body, headers={"X-Forwarded-For": "203.0.113.5"})
        assert r.status == 403
    monkeypatch.setattr(web.BaseRequest, "remote", property(lambda self: "192.168.1.20"))  # 局域网里的其他电脑
    for method, path, body in calls:
        r = await getattr(kiosk, method)(path, json=body)
        assert r.status == 403 and (await r.json())["error"] == "仅限本机"


async def test_vendor_test_endpoint(client, monkeypatch):
    seen = {}

    def fake_test(config):
        seen.update(config)
        return {"ok": False, "error": "API Key 不对或已失效"}
    monkeypatch.setattr(ah.AdminHandler, "_test_llm", staticmethod(fake_test))
    r = await client.post("/admin/api/llm/vendors/openai/test", json={"model": "gpt-5-mini", "api_key": "sk-x"})
    assert r.status == 400 and (await r.json())["error"] == "API Key 不对或已失效"
    assert seen["base_url"] == "https://api.openai.com/v1" and seen["timeout"] == 20
    r = await client.post("/admin/api/llm/vendors/openai/test", json={"model": "gpt-5-mini"})
    assert r.status == 400 and "API Key" in (await r.json())["error"]


async def test_emotion_single_and_stop(client):
    sent = []

    class FakeWS:
        async def send(self, data):
            sent.append(data)

    fake = SimpleNamespace(session_id="s-9", device_id="dev-9", client_ip="x", websocket=FakeWS())
    connections.register(fake)
    try:
        r = await client.post("/admin/api/devices/s-9/emotion", json={"emotion": "happy"})
        assert r.status == 200 and '"emotion": "happy"' in sent[-1]
        assert (await client.post("/admin/api/devices/s-9/emotion", json={"emotion": "nope"})).status == 400
        assert (await client.post("/admin/api/devices/none/emotion", json={"emotion": "happy"})).status == 404
        await client.post("/admin/api/devices/s-9/emotion-test", json={"interval": 1})
        r = await client.post("/admin/api/devices/s-9/emotion-test/stop", json={})
        assert r.status == 200
        for _ in range(50):
            await asyncio.sleep(0)
        devices = (await (await client.get("/admin/api/devices")).json())
        progress = devices["devices"][0]["emotion_test"]
        assert progress["running"] is False and progress["total"] == 21
        assert len(devices["emotions"]) == 21 and devices["emotions"][0]["label"]
    finally:
        connections.unregister(fake)


# ---------- 呼名 ----------

def test_claude_cli_new_fields_can_be_added(cfg_path):
    """老配置里没有的进度提示两项，后台也能设置；留空不写入、不报错。"""
    assert pages.save_claude_cli({"progress_interval_seconds": "", "progress_reply": ""}, merged(cfg_path), cfg_path) == []
    changed = pages.save_claude_cli({"progress_interval_seconds": "45", "progress_reply": "还在弄"}, merged(cfg_path), cfg_path)
    assert set(changed) == {"progress_interval_seconds", "progress_reply"}
    entry = merged(cfg_path)["LLM"]["ClaudeCLI"]
    assert entry["progress_interval_seconds"] == 45 and entry["progress_reply"] == "还在弄"
    with pytest.raises(ValueError):
        pages.save_claude_cli({"progress_interval_seconds": "-1"}, merged(cfg_path), cfg_path)
    assert pages.save_claude_cli({"progress_interval_seconds": "0"}, merged(cfg_path), cfg_path)  # 0 表示关闭


def test_describe_call_names_defaults(cfg_path, monkeypatch):
    from core.providers.llm.claude_cli import claude_cli

    monkeypatch.setattr(claude_cli, "find_claude_cli", lambda configured=None: "/usr/local/bin/claude")
    d = pages.describe_call_names(merged(cfg_path))
    assert d["enabled"] is True and d["default"] == "ClaudeCLI"
    assert [m["entry"] for m in d["models"]] == ["ClaudeCLI"] and "cloud" in d["models"][0]["aliases"]
    assert d["models"][0]["ready"] is True and d["models"][0]["missing"] == ""
    monkeypatch.setattr(claude_cli, "find_claude_cli", lambda configured=None: None)   # 网关上没装：卡片标红
    m = pages.describe_call_names(merged(cfg_path))["models"][0]
    assert m["ready"] is False and m["missing"] == "Claude Code"
    assert [t["entry"] for t in d["targets"]] == ["ClaudeCLI"]  # API 厂商都还没填 Key，不能选


def _configure_deepseek(path):
    pages.save_vendor("deepseek", {"base_url": "https://api.deepseek.com", "api_key": "sk-1234567890abcdef",
                                   "model": "deepseek-chat"}, merged(path), path)


def test_describe_call_names_legacy_key_and_targets(cfg_path):
    with config_store.edit_custom(cfg_path) as data:
        data["call_names"] = {"models": {"claude": ["cloud"]}}  # 第一期的写法
    _configure_deepseek(cfg_path)
    d = pages.describe_call_names(merged(cfg_path))
    assert [(m["entry"], m["aliases"]) for m in d["models"]] == [("ClaudeCLI", ["cloud"])]
    defaults = {t["entry"]: t["defaults"] for t in d["targets"]}
    assert defaults["DeepSeekLLM"] == ["deepseek"]
    assert defaults["ClaudeCLI"] == ["claude", "cloud", "clod", "clot", "克劳德"]


def test_call_targets_defaults_use_english_vendor_id(cfg_path):
    for vid in ("qwen", "claude"):
        pages.save_vendor(vid, {"base_url": "https://example.com", "api_key": "sk-1234567890abcdef",
                                "model": "m"}, merged(cfg_path), cfg_path)
    defaults = {t["entry"]: t["defaults"] for t in pages.call_targets(merged(cfg_path))}
    assert defaults["AliLLM"] == ["qwen"]  # 中文名“通义千问”也只填英文
    assert defaults["ClaudeAPI"] == []  # claude 已给本机 Claude Code


def test_save_call_names_validates_and_writes(cfg_path):
    _configure_deepseek(cfg_path)
    payload = {"reply": "在呢", "models": [{"entry": "ClaudeCLI", "aliases": ["Cloud", "克劳德", "cloud", " "]},
                                          {"entry": "DeepSeekLLM", "aliases": ["深度求索"]}]}
    changed = pages.save_call_names(payload, merged(cfg_path), cfg_path)
    assert set(changed) == {"models", "reply"}
    d = pages.describe_call_names(merged(cfg_path))
    assert [(m["entry"], m["aliases"]) for m in d["models"]] == [("ClaudeCLI", ["cloud", "克劳德"]),
                                                                ("DeepSeekLLM", ["深度求索"])]  # 去重、去空、转小写
    assert d["reply"] == "在呢"
    assert pages.save_call_names(payload, merged(cfg_path), cfg_path) == []

    def models(*items):
        return {"models": [{"entry": e, "aliases": a} for e, a in items]}

    for bad, msg in ((models(("ClaudeCLI", ["cloud code"])), "空格或标点"), (models(("ClaudeCLI", ["c"])), "2 到 20"),
                     (models(("ClaudeCLI", ["hi"])), "招呼语"), (models(("ClaudeCLI", [])), "至少要有一个称呼"),
                     (models(), "至少要给一个模型"), (models(("KimiLLM", ["kimi"])), "还没配置好"),
                     (models(("ClaudeCLI", ["cloud"]), ("DeepSeekLLM", ["cloud"])), "只能给一个模型"),
                     (models(("ClaudeCLI", ["cloud"]), ("ClaudeCLI", ["claude"])), "重复")):
        with pytest.raises(ValueError, match=msg):
            pages.save_call_names(bad, merged(cfg_path), cfg_path)
    assert pages.save_call_names({"models": [], "enabled": False}, merged(cfg_path), cfg_path)  # 关闭时可以不留称呼


def test_save_call_names_keeps_model_no_longer_configured(cfg_path):
    _configure_deepseek(cfg_path)
    pages.save_call_names({"models": [{"entry": "DeepSeekLLM", "aliases": ["deepseek"]}]}, merged(cfg_path), cfg_path)
    with config_store.edit_custom(cfg_path) as data:
        data["LLM"]["DeepSeekLLM"]["api_key"] = "你的key"  # 之后 Key 被清掉了
    d = pages.describe_call_names(merged(cfg_path))
    assert d["models"][0]["ready"] is False
    # 原来就有的可以保留，只改称呼也能保存
    assert pages.save_call_names({"models": [{"entry": "DeepSeekLLM", "aliases": ["deepseek", "深度"]}]},
                                 merged(cfg_path), cfg_path) == ["models"]


async def test_call_names_endpoints_apply_to_online_connections(client):
    from core.agent.call_names import learner

    fake = SimpleNamespace(session_id="s-7", device_id="dev-7", client_ip="x", config={})
    connections.register(fake)
    try:
        d = await (await client.get("/admin/api/call-names")).json()
        assert d["ok"] and d["devices"][0]["session_id"] == "s-7" and d["learning"]["active"] is False
        r = await client.post("/admin/api/call-names", json={"models": [{"entry": "ClaudeCLI", "aliases": ["cloud", "克老德"]}]})
        assert r.status == 200 and (await r.json())["changed"] == ["models"]
        assert fake.config["call_names"]["models"]["ClaudeCLI"] == ["cloud", "克老德"]  # 在线连接马上生效
        assert client.handler.config["call_names"]["models"]["ClaudeCLI"] == ["cloud", "克老德"]
        bad = {"models": [{"entry": "ClaudeCLI", "aliases": ["x y"]}]}
        assert (await client.post("/admin/api/call-names", json=bad)).status == 400

        r = await (await client.post("/admin/api/call-names/learn", json={"target": "ClaudeCLI"})).json()
        assert r["learning"]["active"] and r["learning"]["session_id"] == "s-7"  # 只有一台在线时自动选它
        assert r["learning"]["target"] == "ClaudeCLI"
        assert (await client.post("/admin/api/call-names/learn", json={"session_id": "gone"})).status == 400
        r = await (await client.post("/admin/api/call-names/learn/stop", json={})).json()
        assert r["learning"]["active"] is False
    finally:
        learner.stop()
        connections.unregister(fake)
    assert (await client.post("/admin/api/call-names/learn", json={})).status == 400  # 没有设备在线


async def test_vad_save_applies_to_running_instances(cfg_path):
    shared = SimpleNamespace(silence_threshold_ms=200)
    own = SimpleNamespace(silence_threshold_ms=200)  # 设备有私有配置时，连接用的是自己的实例
    ws = SimpleNamespace(config_lock=asyncio.Lock(), _vad=shared)
    running = {"selected_module": {"VAD": "SileroVAD"}, "VAD": {"SileroVAD": {"min_silence_duration_ms": 200}}}
    app = web.Application()
    handler = ah.AdminHandler(running, ws_server=ws, config_path=cfg_path)
    handler.register(app)
    doubao = SimpleNamespace(interface_type="stream", end_window_size=200)  # 连接自己的豆包实例
    fake = SimpleNamespace(session_id="s-8", device_id="dev-8", client_ip="x", vad=own, asr=doubao,
                           config={"VAD": {"SileroVAD": {"min_silence_duration_ms": 200}}})
    connections.register(fake)
    try:
        async with TestClient(TestServer(app)) as c:
            await c.post("/admin/api/setup", json={"password": "pass-1234"})
            r = await c.post("/admin/api/vad", json={"silence_ms": "6000"})
            assert r.status == 400 and "200～5000" in (await r.json())["error"]
            r = await (await c.post("/admin/api/vad", json={"silence_ms": "900"})).json()
            assert r["note"] == "已保存，马上生效"
            assert shared.silence_threshold_ms == 900 and own.silence_threshold_ms == 900
            assert doubao.end_window_size == 900  # 豆包下一句话就用新的判停时长
            assert running["VAD"]["SileroVAD"]["min_silence_duration_ms"] == 900
            assert fake.config["VAD"]["SileroVAD"]["min_silence_duration_ms"] == 900
            assert merged(cfg_path)["VAD"]["SileroVAD"]["min_silence_duration_ms"] == 900
            r = await (await c.post("/admin/api/vad", json={"silence_ms": 900})).json()
            assert r["note"] == "没有修改"
            await c.post("/admin/api/logout", json={})
            assert (await c.post("/admin/api/vad", json={"silence_ms": 800})).status == 401
    finally:
        connections.unregister(fake)


def test_asr_model_check_by_model_type(tmp_path):
    entry = {"type": "sherpa_onnx_local", "model_type": "funasr_nano", "model_dir": str(tmp_path)}
    assert pages.asr_label(entry) == "本地识别 · Fun-ASR-Nano（sherpa-onnx），不需要联网"
    r = pages.asr_model_check(entry)
    assert r["ok"] is False and "llm.int8.onnx" in r["detail"]
    (tmp_path / "llm.int8.onnx").write_bytes(b"\0" * (101 * 1024 * 1024))
    for name in ("encoder_adaptor.int8.onnx", "embedding.int8.onnx"):
        (tmp_path / name).write_bytes(b"x")
    assert "Qwen3-0.6B" in pages.asr_model_check(entry)["detail"]  # 分词器目录也要有
    (tmp_path / "Qwen3-0.6B").mkdir()
    assert pages.asr_model_check(entry) == {"ok": True, "detail": "llm.int8.onnx 101MB"}
    # 没写 model_type 时按上游默认的 SenseVoice 检查
    assert "model.int8.onnx" in pages.asr_model_check({"type": "sherpa_onnx_local", "model_dir": str(tmp_path)})["detail"]
    assert pages.asr_model_check({"type": "doubao_stream"}) is None


def test_default_xasr_entry_and_label(tmp_path):
    """config.yaml 里本项目默认的 X-ASR 条目：transducer 类型，支持热词（默认热词在代码里），后台显示为 X-ASR。"""
    empty = tmp_path / ".config.yaml"
    empty.write_text("{}\n", encoding="utf-8")
    cfg = config_store.load_merged(custom_path=empty)
    entry = cfg["ASR"]["SherpaXASR"]
    assert entry["type"] == "sherpa_onnx_local" and entry["model_type"] == "transducer"
    assert "hotwords" not in entry and pages.hotwords_supported(entry)
    words = pages.describe_hotwords({**cfg, "selected_module": {"ASR": "SherpaXASR"}})["words"]
    assert "Claude Code" in words and "StackChan" in words
    assert pages.asr_label(entry) == "本地识别 · X-ASR 中英混合（sherpa-onnx），不需要联网"
    tmpl = (Path(__file__).resolve().parents[4] / "scripts" / "config.template.yaml").read_text(encoding="utf-8")
    assert "ASR: SherpaXASR" in tmpl


XASR_YAML = CUSTOM_YAML.replace("selected_module:\n", "selected_module:\n  ASR: SherpaXASR\n")


def test_save_hotwords(cfg_path):
    cfg_path.write_text(XASR_YAML, encoding="utf-8")
    h = pages.describe_asr(merged(cfg_path))["hotwords"]
    assert h["supported"] and "StackChan" in h["words"] and "Claude" not in h["auto"]  # Claude 已在默认热词里
    with pytest.raises(ValueError, match="逗号"):
        pages.save_hotwords(["a,b"], merged(cfg_path), cfg_path)
    assert pages.save_hotwords(["GitHub", " Stack  Chan ", "github", ""], merged(cfg_path), cfg_path) == ["hotwords"]
    assert merged(cfg_path)["asr_hotwords"] == ["GitHub", "Stack Chan"]  # 存在顶层，整个覆盖、去重
    assert pages.save_hotwords(["GitHub", "Stack Chan"], merged(cfg_path), cfg_path) == []
    # SenseVoice 不支持热词
    cfg_path.write_text(CUSTOM_YAML.replace("selected_module:\n", "selected_module:\n  ASR: SherpaASR\n"), encoding="utf-8")
    assert pages.describe_hotwords(merged(cfg_path))["supported"] is False
    with pytest.raises(ValueError, match="不支持热词"):
        pages.save_hotwords(["x"], merged(cfg_path), cfg_path)


def test_save_corrections(cfg_path):
    d = pages.describe_corrections(merged(cfg_path))
    assert d[0]["target"] == "Claude Code" and "cloud code" in d[0]["aliases"]
    for bad, msg in [([{"target": "", "aliases": ["xx"]}], "正确写法"), ([{"target": "A", "aliases": ["x"]}], "2～40"),
                     ([{"target": "A", "aliases": ["xy"]}, {"target": "B", "aliases": ["XY"]}], "只能保留一个"),
                     ([{"target": "A", "aliases": ["a"]}], "2～40"), ([{"target": "Abc", "aliases": ["abc"]}], "还没有")]:
        with pytest.raises(ValueError, match=msg):
            pages.save_corrections(bad, merged(cfg_path), cfg_path)
    items = [{"target": "Claude Code", "aliases": ["cloud code", "克拉德扣的"]}, {"target": "GitHub", "aliases": ["get hub"]}]
    assert pages.save_corrections(items, merged(cfg_path), cfg_path) == ["asr_corrections"]
    assert merged(cfg_path)["asr_corrections"] == {"Claude Code": ["cloud code", "克拉德扣的"], "GitHub": ["get hub"]}
    assert pages.save_corrections(items, merged(cfg_path), cfg_path) == []
    assert pages.save_corrections([], merged(cfg_path), cfg_path) == ["asr_corrections"]  # 清空
    assert merged(cfg_path)["asr_corrections"] == {}


async def test_hotwords_and_corrections_endpoints(cfg_path, monkeypatch):
    cfg_path.write_text(XASR_YAML, encoding="utf-8")
    loaded = []

    def fake_init(logger, config, **kwargs):
        loaded.append(config["asr_hotwords"])
        return {"asr": "new-asr"}
    monkeypatch.setattr(ah, "initialize_modules", fake_init)
    ws = SimpleNamespace(config_lock=asyncio.Lock(), _asr="old-asr")
    running = {"selected_module": {"ASR": "SherpaXASR"}, "ASR": {}}
    app = web.Application()
    handler = ah.AdminHandler(running, ws_server=ws, config_path=cfg_path)
    handler.register(app)
    fake = SimpleNamespace(session_id="s-9", device_id="dev-9", client_ip="x", config={})
    connections.register(fake)
    try:
        async with TestClient(TestServer(app)) as c:
            await c.post("/admin/api/setup", json={"password": "pass-1234"})
            r = await (await c.post("/admin/api/asr/hotwords", json={"words": ["GitHub", "Sonnet"]})).json()
            assert r["applied"] and "重新加载" in r["note"] and ws._asr == "new-asr" and loaded == [["GitHub", "Sonnet"]]
            assert running["asr_hotwords"] == ["GitHub", "Sonnet"] == fake.config["asr_hotwords"]
            assert (await c.post("/admin/api/asr/hotwords", json={"words": ["a,b"]})).status == 400
            r = await (await c.post("/admin/api/asr/corrections",
                                    json={"items": [{"target": "GitHub", "aliases": ["get hub"]}]})).json()
            assert r["note"] == "已保存，马上生效"
            assert fake.config["asr_corrections"] == {"GitHub": ["get hub"]} == running["asr_corrections"]
            d = await (await c.get("/admin/api/asr")).json()
            assert d["corrections"] == [{"target": "GitHub", "aliases": ["get hub"]}] and isinstance(d["recent"], list)
            await c.post("/admin/api/logout", json={})
            assert (await c.post("/admin/api/asr/corrections", json={"items": []})).status == 401
    finally:
        connections.unregister(fake)


def test_save_hotwords_moves_legacy_list(cfg_path):
    """旧版本存在 X-ASR 条目里的热词：读得到，保存时搬到顶层并删掉旧的。"""
    cfg_path.write_text(XASR_YAML + "ASR:\n  SherpaXASR:\n    hotwords: [Docker]\n", encoding="utf-8")
    assert pages.describe_hotwords(merged(cfg_path))["words"] == ["Docker"]
    assert pages.save_hotwords(["Docker"], merged(cfg_path), cfg_path) == ["hotwords"]  # 内容一样也要搬
    m = merged(cfg_path)
    assert m["asr_hotwords"] == ["Docker"] and "hotwords" not in m["ASR"]["SherpaXASR"]


# ---------- 豆包语音识别 ----------

DOUBAO_YAML = CUSTOM_YAML.replace("selected_module:\n", "selected_module:\n  ASR: DoubaoStreamASRV2\n")


def test_describe_doubao_defaults(cfg_path):
    d = pages.describe_asr(merged(cfg_path))
    assert d["doubao"]["entry"] == catalog.DOUBAO_ASR_ENTRY and d["doubao"]["configured"] is False  # 占位文本不算
    assert d["doubao"]["auth"] == "key" and d["doubao"]["resource_id"] == "volc.seedasr.sauc.duration"
    assert d["local"]["exists"] and d["choice"] in ("local", "other")
    cfg_path.write_text(DOUBAO_YAML, encoding="utf-8")
    assert pages.asr_choice(merged(cfg_path)) == "doubao"
    assert pages.describe_hotwords(merged(cfg_path))["supported"] is True  # 豆包也能用后台的热词


@pytest.mark.parametrize("payload, message", [
    ({"auth": "key"}, "API Key"),
    ({"auth": "key", "api_key": "a b"}, "空格"),
    ({"auth": "app", "access_token": "t"}, "APP ID"),
    ({"auth": "app", "appid": "123"}, "Access Token"),
    ({"auth": "key", "api_key": "k", "resource_id": "volc.other"}, "资源 ID"),
    ({"auth": "x"}, "鉴权方式"),
])
def test_save_doubao_validation(cfg_path, payload, message):
    with pytest.raises(ValueError, match=message):
        pages.save_doubao(payload, merged(cfg_path), cfg_path)


def test_save_doubao_auth_modes(cfg_path):
    key = "volc-key-0123456789"
    assert pages.save_doubao({"auth": "key", "api_key": key}, merged(cfg_path), cfg_path) == ["api_key"]
    d = pages.describe_doubao(merged(cfg_path))
    assert d["configured"] and d["auth"] == "key" and d["key_hint"] == "volc…6789"
    # 密钥留空表示不改
    assert pages.save_doubao({"auth": "key", "resource_id": "volc.seedasr.sauc.concurrent"},
                             merged(cfg_path), cfg_path) == ["resource_id"]
    # 换成旧版控制台：清掉 API Key，按 APP ID 鉴权
    changed = pages.save_doubao({"auth": "app", "appid": "123456", "access_token": "tok-abcdefghijk"},
                                merged(cfg_path), cfg_path)
    assert set(changed) == {"appid", "access_token", "api_key"}
    entry = merged(cfg_path)["ASR"]["DoubaoStreamASRV2"]
    assert entry["api_key"] == "" and entry["appid"] == "123456"
    d = pages.describe_doubao(merged(cfg_path))
    assert d["auth"] == "app" and d["configured"] and d["token_set"]
    # 测试连接的配置：页面上还没保存的值优先
    cfg = pages.doubao_test_config({"auth": "key", "api_key": "new-key"}, merged(cfg_path))
    assert cfg["api_key"] == "new-key" and cfg["resource_id"] == "volc.seedasr.sauc.concurrent"  # 没填时用已保存的
    cfg = pages.doubao_test_config({"auth": "app"}, merged(cfg_path))
    assert cfg["api_key"] == "" and cfg["access_token"] == "tok-abcdefghijk"


def test_describe_hotwords_doubao_dropped(cfg_path):
    words = [f"word{i:03d}" for i in range(40)]
    cfg_path.write_text(DOUBAO_YAML + "asr_hotwords: [" + ", ".join(words) + "]\n", encoding="utf-8")
    h = pages.describe_hotwords(merged(cfg_path))
    assert h["dropped"] and h["dropped"][-1] == "word039"  # 超出豆包上限，后面的带不上


async def test_asr_use_and_doubao_endpoints(cfg_path, monkeypatch):
    loaded = []

    def fake_init(logger, config, **kwargs):
        loaded.append(config["selected_module"]["ASR"])
        return {"asr": "new-asr"}
    monkeypatch.setattr(ah, "initialize_modules", fake_init)

    async def fake_check(config):
        return {"ok": True, "seconds": 0.3} if config.get("api_key") == "good-key" else {"ok": False, "error": "鉴权失败"}
    monkeypatch.setattr(doubao_stream, "check_connection", fake_check)
    monkeypatch.setattr(pages, "asr_model_check", lambda entry: {"ok": True, "detail": "ok"}
                        if entry.get("type") == "sherpa_onnx_local" else None)
    ws = SimpleNamespace(config_lock=asyncio.Lock(), _asr="old-asr")
    running = {"selected_module": {"ASR": "SherpaXASR"}, "ASR": {}}
    app = web.Application()
    ah.AdminHandler(running, ws_server=ws, config_path=cfg_path).register(app)
    async with TestClient(TestServer(app)) as c:
        await c.post("/admin/api/setup", json={"password": "pass-1234"})
        r = await c.post("/admin/api/asr/use", json={"choice": "doubao"})
        assert r.status == 400 and "还没配置好" in (await r.json())["error"]
        r = await c.post("/admin/api/asr/doubao/test", json={"auth": "key", "api_key": "bad-key"})
        assert r.status == 400 and (await r.json())["error"] == "鉴权失败"
        r = await (await c.post("/admin/api/asr/doubao/test", json={"auth": "key", "api_key": "good-key"})).json()
        assert r == {"ok": True, "seconds": 0.3}
        r = await (await c.post("/admin/api/asr/doubao", json={"auth": "key", "api_key": "good-key"})).json()
        assert r["changed"] == ["api_key"] and loaded == []  # 没在用，只保存不加载
        r = await (await c.post("/admin/api/asr/use", json={"choice": "doubao"})).json()
        assert r["ok"] and loaded == ["DoubaoStreamASRV2"] and running["selected_module"]["ASR"] == "DoubaoStreamASRV2"
        d = await (await c.get("/admin/api/asr")).json()
        assert d["choice"] == "doubao" and "good-key" not in str(d)  # Key 只写不读
        r = await (await c.post("/admin/api/asr/use", json={"choice": "local"})).json()
        assert r["ok"] and loaded[-1] == "SherpaXASR"
        assert (await c.post("/admin/api/asr/use", json={"choice": "funasr"})).status == 400


async def test_kiosk_tts(kiosk, monkeypatch):
    """只合成、不对话：返回 WAV；流式合成 501，合成失败 502，文字长度要合理。"""
    import io
    import wave

    from core.providers.tts.dto.dto import InterfaceType
    from core.utils import modules_initialize

    said = []

    class FakeTTS:
        interface_type = InterfaceType.NON_STREAM

        def synthesize_pcm(self, text, sample_rate=16000):
            said.append((text, sample_rate))
            return b"\x01\x00" * 2400
    monkeypatch.setattr(modules_initialize, "initialize_tts", lambda config: FakeTTS())
    r = await kiosk.post("/kiosk/tts", json={"text": " 该晾衣服了 "})
    assert r.status == 200 and r.content_type == "audio/wav"
    with wave.open(io.BytesIO(await r.read())) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (1, 2, ah.KIOSK_TTS_RATE, 2400)
    assert said == [("该晾衣服了", ah.KIOSK_TTS_RATE)]
    for bad in ({}, {"text": "  "}, {"text": "字" * (ah.KIOSK_TTS_MAX_CHARS + 1)}):
        assert (await kiosk.post("/kiosk/tts", json=bad)).status == 400
    FakeTTS.synthesize_pcm = lambda self, text, sample_rate=16000: None   # 连不上合成服务
    assert (await kiosk.post("/kiosk/tts", json={"text": "该晾衣服了"})).status == 502
    FakeTTS.synthesize_pcm = lambda self, text, sample_rate=16000: 1 / 0
    assert (await kiosk.post("/kiosk/tts", json={"text": "该晾衣服了"})).status == 502
    FakeTTS.interface_type = InterfaceType.DUAL_STREAM   # 流式合成
    assert (await kiosk.post("/kiosk/tts", json={"text": "该晾衣服了"})).status == 501


async def test_kiosk_home_and_geocode(kiosk, tmp_path, monkeypatch):
    from core.utils import device_homes, open_meteo

    monkeypatch.setattr(device_homes, "_path", lambda: str(tmp_path / "device_homes.json"))
    place = {"name": "浙江省杭州市西湖区", "latitude": 30.26, "longitude": 120.13}

    async def lookup(name):
        if name == "青埔":
            raise open_meteo.WeatherError("没找到「青埔」这个地方")
        return place
    monkeypatch.setattr(open_meteo, "lookup", lookup)
    data = await (await kiosk.get("/kiosk/geocode?q=杭州西湖区")).json()
    assert data == {"ok": True, "place": place}
    data = await (await kiosk.get("/kiosk/geocode?q=青埔")).json()
    assert not data["ok"] and "没找到" in data["error"]
    assert (await kiosk.get("/kiosk/geocode?q=")).status == 400
    assert (await kiosk.post("/kiosk/home", json={"device": "dev-1", "place": place})).status == 200
    assert device_homes.get("dev-1")["name"] == "浙江省杭州市西湖区"
    for bad in ({"place": place}, {"device": "dev-1", "place": {"name": "x"}},
                {"device": "dev-1", "place": {"name": "x", "latitude": 99, "longitude": 0}}):
        assert (await kiosk.post("/kiosk/home", json=bad)).status == 400
    assert (await kiosk.post("/kiosk/home", json={"device": "dev-1", "place": None})).status == 200
    assert device_homes.get("dev-1") is None


# ---------- 拍照问答（core/agent/photo_ask.py） ----------

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 2000


async def test_photo_question_round_trip(kiosk, tmp_path, monkeypatch):
    from core.agent import photo_ask

    monkeypatch.setattr(photo_ask, "_photos_dir", lambda device="": str(tmp_path / "photos" / device))
    seen = {}

    def ask_vision(merged, question, jpeg, device=None):
        seen.update(question=question, size=len(jpeg), device=device)
        return "这是鲜贝，可以吃"
    monkeypatch.setattr(photo_ask, "ask_vision", ask_vision)
    r = await (await kiosk.post("/kiosk/photo/start", json={"device": "dev-1", "question": "这个能吃吗"})).json()
    assert r["ok"] and r["question"] == "这个能吃吗" and r["url"].endswith("/photo/" + r["token"]) and r["vision_ready"] is False
    token = r["token"]
    page = await kiosk.get(f"/photo/{token}")
    assert page.status == 200 and "拍照问" in await page.text()
    assert (await (await kiosk.get(f"/photo/{token}/status")).json())["state"] == "waiting"
    assert (await (await kiosk.get("/photo/nope/status")).json())["ok"] is False

    form = aiohttp.FormData()
    form.add_field("question", "这个宝宝能吃吗")
    form.add_field("photo", JPEG, filename="p.jpg", content_type="image/jpeg")
    r = await (await kiosk.post(f"/photo/{token}", data=form)).json()
    assert r == {"ok": True}
    for _ in range(50):
        v = await (await kiosk.get(f"/kiosk/photo/{token}")).json()
        if v["state"] == "done":
            break
        await asyncio.sleep(0.05)
    assert v["answer"] == "这是鲜贝，可以吃" and v["question"] == "这个宝宝能吃吗"
    assert seen == {"question": "这个宝宝能吃吗", "size": len(JPEG), "device": "dev-1"}
    img = await kiosk.get(f"/kiosk/photo/{token}/image")
    assert img.status == 200 and await img.read() == JPEG
    # 一次性：再传就不收
    form = aiohttp.FormData()
    form.add_field("photo", JPEG, filename="p.jpg", content_type="image/jpeg")
    assert "用过" in (await (await kiosk.post(f"/photo/{token}", data=form)).json())["error"]
    # 清除聊天记录时照片一起删
    assert (tmp_path / "photos" / "dev-1").is_dir()
    await kiosk.post("/kiosk/chat/clear", json={"device": "dev-1"})
    assert not (tmp_path / "photos" / "dev-1").exists()


async def test_photo_rejects_bad_files_and_cancel(kiosk, tmp_path, monkeypatch):
    from core.agent import photo_ask

    monkeypatch.setattr(photo_ask, "_photos_dir", lambda device="": str(tmp_path / "photos" / device))
    token = (await (await kiosk.post("/kiosk/photo/start", json={"device": "dev-1"})).json())["token"]
    form = aiohttp.FormData()
    form.add_field("photo", b"GIF89a....", filename="p.gif", content_type="image/gif")
    assert "JPEG" in (await (await kiosk.post(f"/photo/{token}", data=form)).json())["error"]
    assert (await (await kiosk.post(f"/kiosk/photo/{token}/cancel", json={})).json())["cancelled"] is True
    assert (await (await kiosk.get(f"/kiosk/photo/{token}")).json())["state"] == "cancelled"
    # 过期
    token = (await (await kiosk.post("/kiosk/photo/start", json={"device": "dev-1"})).json())["token"]
    photo_ask._sessions[token]["created"] -= photo_ask.UPLOAD_SECONDS + 1
    assert (await (await kiosk.get(f"/photo/{token}/status")).json())["state"] == "expired"


async def test_vision_settings(client, cfg_path):
    d = await (await client.get("/admin/api/vision")).json()
    assert d["ok"] and d["ready"] is False and [p["id"] for p in d["providers"]][:3] == ["deepseek", "zhipu", "qwen"]
    r = await client.post("/admin/api/vision", json={"provider": "zhipu"})
    assert r.status == 400 and "API Key" in (await r.json())["error"]
    r = await client.post("/admin/api/vision", json={"provider": "zhipu", "api_key": "abc.def123"})
    d = await r.json()
    assert d["ok"] and d["selected"] == "zhipu" and d["ready"] and "api_key" in d["changed"]
    m = merged(cfg_path)
    assert m["selected_module"]["VLLM"] == "ChatGLMVLLM" and m["VLLM"]["ChatGLMVLLM"]["api_key"] == "abc.def123"
    assert (await client.post("/admin/api/vision", json={"provider": "nope", "api_key": "x"})).status == 404
    # 不登录不能看、不能改
    await client.post("/admin/api/logout", json={})
    assert (await client.get("/admin/api/vision")).status == 401


def test_vision_test_image_is_a_png():
    png = ah._test_image()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 100


async def test_kiosk_today(kiosk, tmp_path, monkeypatch):
    from core.utils import device_homes, open_meteo

    monkeypatch.setattr(device_homes, "_path", lambda: str(tmp_path / "device_homes.json"))
    data = await (await kiosk.get("/kiosk/today?device=dev-1")).json()
    assert data["ok"] and data["weather"] is None and data["weather_error"] == "还没设住宅地址"
    assert "text" in data["lunar"]
    device_homes.put("dev-1", {"name": "上海市青浦区", "latitude": 31.15, "longitude": 121.12})
    calls = []

    async def fetch(place=None, location=None):
        calls.append(place["name"])
        return place, {"current": {"temperature_2m": 10.7, "apparent_temperature": 5.8, "weather_code": 51},
                       "daily": {"weather_code": [51, 3], "temperature_2m_min": [8, 6], "temperature_2m_max": [15, 16],
                                 "precipitation_probability_max": [53, 0]}}, {"current": {"pm2_5": 12}}
    monkeypatch.setattr(open_meteo, "fetch", fetch)
    w = (await (await kiosk.get("/kiosk/today?device=dev-1")).json())["weather"]
    assert w["temp"] == 10.7 and w["text"] == "小毛毛雨" and w["icon"] and w["air"] == "优"
    assert w["today"] == {"text": "小毛毛雨", "icon": "🌦", "min": 8, "max": 15, "rain": 53} and w["tomorrow"]["max"] == 16
    await kiosk.get("/kiosk/today?device=dev-1")
    assert calls == ["上海市青浦区"]   # cached

    # 缓存过了期、天气服务又都连不上：照旧给上一次的，标上是几分钟前的（设计画布第 56 块）
    async def down(place=None, location=None):
        raise open_meteo.WeatherError("天气服务连不上（Open-Meteo连不上）")
    monkeypatch.setattr(open_meteo, "fetch", down)
    h = kiosk.handler
    for k, (t, v) in list(h._today_cache.items()):
        h._today_cache[k] = (t - 1800, v)
    h._save_today_weather()
    data = await (await kiosk.get("/kiosk/today?device=dev-1")).json()
    assert data["weather"]["temp"] == 10.7 and data["weather"]["stale_min"] == 30 and "连不上" in data["weather_error"]
    h._today_cache = None    # 网关重启了（部署）：上一次的天气从 data/.today-weather.json 读回来
    data = await (await kiosk.get("/kiosk/today?device=dev-1")).json()
    assert data["weather"]["temp"] == 10.7 and data["weather"]["stale_min"] == 30
    # 地名查不到不算连不上：不拿旧的顶替
    async def nowhere(place=None, location=None):
        raise open_meteo.PlaceNotFound("没找到")
    monkeypatch.setattr(open_meteo, "fetch", nowhere)
    data = await (await kiosk.get("/kiosk/today?device=dev-1")).json()
    assert data["weather"] is None


async def test_avatar_generation(kiosk, tmp_path, monkeypatch):
    from core.agent import photo_ask

    monkeypatch.setattr(photo_ask, "_photos_dir", lambda device="": str(tmp_path / "photos" / device))
    r = await (await kiosk.post("/kiosk/photo/start", json={"device": "dev-1", "purpose": "avatar"})).json()
    assert r["avatar_ready"] is False and {"id": 1, "name": "3D童话"} in r["styles"]
    token = r["token"]
    form = aiohttp.FormData()
    form.add_field("photo", JPEG, filename="p.jpg", content_type="image/jpeg")
    assert (await (await kiosk.post(f"/photo/{token}", data=form)).json())["ok"]
    await asyncio.sleep(0.1)
    v = await (await kiosk.get(f"/kiosk/photo/{token}")).json()
    assert v["state"] == "received" and v["purpose"] == "avatar" and v["answer"] is None   # not sent to the vision model
    # 没有百炼 Key：退回 received，带原因，可以换个画风再试
    assert (await (await kiosk.post(f"/kiosk/photo/{token}/avatar", json={"style": 1})).json())["ok"]
    for _ in range(50):
        v = await (await kiosk.get(f"/kiosk/photo/{token}")).json()
        if v["state"] != "generating":
            break
        await asyncio.sleep(0.05)
    assert v["state"] == "received" and "百炼 Key" in v["error"]
    monkeypatch.setattr(photo_ask, "dashscope_key", lambda merged: "sk-test")
    monkeypatch.setattr(photo_ask, "_wanx", lambda key, jpeg, style: b"\x89PNGcartoon" + bytes([style]))
    assert not (await (await kiosk.post(f"/kiosk/photo/{token}/avatar", json={"style": 99})).json())["ok"]
    assert (await (await kiosk.post(f"/kiosk/photo/{token}/avatar", json={"style": 7})).json())["ok"]
    for _ in range(50):
        v = await (await kiosk.get(f"/kiosk/photo/{token}")).json()
        if v["state"] == "generated":
            break
        await asyncio.sleep(0.05)
    assert v["state"] == "generated" and v["has_avatar"]
    assert await (await kiosk.get(f"/kiosk/photo/{token}/avatar")).read() == b"\x89PNGcartoon\x07"


async def test_kiosk_prefs_kids_mode(kiosk, tmp_path, monkeypatch):
    from core.utils import device_prefs

    monkeypatch.setattr(device_prefs, "_path", lambda: str(tmp_path / "device_prefs.json"))
    assert device_prefs.kids("dev-1") is None
    r = await kiosk.post("/kiosk/prefs", json={"device": "dev-1", "kids": {"enabled": True, "age": 4, "voice": "child"}})
    assert r.status == 200 and device_prefs.kids("dev-1")["age"] == 4
    assert (await kiosk.post("/kiosk/prefs", json={"device": "dev-1", "kids": {"enabled": True, "age": 40}})).status == 400

    class EdgeLike:
        voice = "zh-CN-XiaoxiaoNeural"
    EdgeLike.__module__ = "core.providers.tts.edge"
    tts = EdgeLike()
    assert device_prefs.apply_voice(tts, "dev-1") and tts.voice == device_prefs.KIDS_VOICE_EDGE
    other = type("Qwen", (), {"voice": "Cherry", "__module__": "core.providers.tts.qwen3_tts"})()
    assert not device_prefs.apply_voice(other, "dev-1") and other.voice == "Cherry"
    await kiosk.post("/kiosk/prefs", json={"device": "dev-1", "kids": {"enabled": False}})
    assert device_prefs.kids("dev-1") is None


def test_kids_prompt_section():
    from jinja2 import Template

    text = open("hub-base-prompt.txt", encoding="utf-8").read()
    out = Template(text).render(kids_age=3, base_prompt="", language="中文", emojiList=[])
    assert "<kids_mode>" in out and "3-year-old" in out
    assert "<kids_mode>" not in Template(text).render(kids_age=0, base_prompt="", language="中文", emojiList=[])


async def test_album_upload_takes_several(kiosk, tmp_path, monkeypatch):
    from core.agent import photo_ask

    monkeypatch.setattr(photo_ask, "_photos_dir", lambda device="": str(tmp_path / "photos" / device))
    token = (await (await kiosk.post("/kiosk/photo/start", json={"device": "dev-1", "purpose": "album"})).json())["token"]
    for i in range(3):
        form = aiohttp.FormData()
        form.add_field("photo", JPEG + bytes([i]), filename="p.jpg", content_type="image/jpeg")
        assert (await (await kiosk.post(f"/photo/{token}", data=form)).json())["ok"]
    v = await (await kiosk.get(f"/kiosk/photo/{token}")).json()
    assert v["state"] == "waiting" and v["album_count"] == 3 and v["answer"] is None
    assert await (await kiosk.get(f"/kiosk/photo/{token}/album/2")).read() == JPEG + b"\x02"
    assert (await kiosk.get(f"/kiosk/photo/{token}/album/3")).status == 404


async def test_memory_history(client):
    r = await client.get("/admin/api/memory/history?device=dev-1")
    assert r.status == 200 and (await r.json())["ok"]
    await client.post("/admin/api/logout", json={})
    assert (await client.get("/admin/api/memory/history?device=dev-1")).status == 401


async def test_lists_device_and_phone(kiosk, tmp_path, monkeypatch):
    """清单（设计画布第 11、76 块）：购物清单全家共用，待办只在这台；手机扫哪台的码看到全家的 + 那台的。"""
    from core.agent import intercom
    from core.utils import device_lists

    monkeypatch.setattr(device_lists, "_path", lambda: str(tmp_path / "device_lists.json"))

    async def ts():
        return "https://dev.example.ts.net/call"
    monkeypatch.setattr(intercom, "tailnet_url", ts)
    v = await (await kiosk.get("/kiosk/lists?device=dev-1")).json()
    assert v["ok"] and v["scopes"] == {"购物清单": "family", "待办": "device"} and v["url"].endswith("/lists/" + v["secret"])
    assert v["url_out"] == "https://dev.example.ts.net/lists/" + v["secret"]
    v = await (await kiosk.post("/kiosk/lists", json={"device": "dev-1", "op": "add", "name": "购物清单", "items": ["酱油", "鸡蛋", "酱油"]})).json()
    assert [x["text"] for x in v["lists"]["购物清单"]] == ["酱油", "鸡蛋"]
    await kiosk.post("/kiosk/lists", json={"device": "dev-1", "op": "add", "name": "待办", "items": ["周五交报告"]})
    # 另一台设备：看得到全家的购物清单，看不到 dev-1 的待办
    v2 = await (await kiosk.get("/kiosk/lists?device=dev-2")).json()
    assert [x["text"] for x in v2["lists"]["购物清单"]] == ["酱油", "鸡蛋"] and v2["lists"]["待办"] == []
    secret = v["secret"]
    page = await kiosk.get(f"/lists/{secret}")
    assert page.status == 200 and "清单" in await page.text()
    egg = v["lists"]["购物清单"][1]["id"]
    r = await (await kiosk.post(f"/lists/{secret}/data", json={"op": "check", "name": "购物清单", "items": [egg], "done": True})).json()
    assert r["ok"] and r["lists"]["购物清单"][1]["done"] is True
    assert (await (await kiosk.post(f"/lists/{secret}/data", json={"op": "delete_list", "name": "待办"})).json())["ok"] is False
    assert (await (await kiosk.get("/lists/wrong/data")).json())["ok"] is False
    # 手机上设定时和重复：每月 15 号 9 点、提前 1 天响
    r = await (await kiosk.post(f"/lists/{secret}/data", json={"op": "add", "name": "待办", "items": ["交物业费"], "time": "09:00",
                                                                 "repeat": {"freq": "monthly", "monthday": 15}, "remind": {"mode": "ring", "before": [0, 1440]}},
                                headers={"Tailscale-User-Login": "mom@example.com", "Tailscale-User-Name": "妈妈"})).json()
    fee = r["lists"]["待办"][-1]
    assert fee["by"] == "妈妈的手机" and fee["repeat_text"] == "每月 15 号" and fee["remind"]["before"] == [0, 1440] and fee["due"].endswith("-15")
    first = fee["due"]
    r = await (await kiosk.post(f"/lists/{secret}/data", json={"op": "check", "name": "待办", "items": [fee["id"]], "done": True})).json()
    fee2 = r["lists"]["待办"][-1]
    assert fee2["done"] is False and fee2["due"] > first and fee2["times"] == 1     # 重复的：排到下个月，不划掉
    data = await (await kiosk.get(f"/lists/{secret}/data")).json()
    assert data["here"] == "dev-1" and data["scopes"]["待办"] == "device"
    v = await (await kiosk.post("/kiosk/lists", json={"device": "dev-1", "op": "create_list", "name": "药店", "scope": "family"})).json()
    assert v["scopes"]["药店"] == "family"
    assert (await (await kiosk.post("/kiosk/lists", json={"device": "dev-1", "op": "create_list", "name": "药店"})).json())["ok"] is False


def test_lists_migrate_old_format(tmp_path, monkeypatch):
    """以前每台一份：两台的购物清单合成全家一份（同名留一条，没划掉的优先），待办留在原来那台，先备份。"""
    import json
    from core.utils import device_lists

    path = tmp_path / "device_lists.json"
    monkeypatch.setattr(device_lists, "_path", lambda: str(path))
    path.write_text(json.dumps({"a": {"secret": "s1", "version": 3, "lists": {"购物清单": [{"text": "酱油", "done": True}], "待办": [{"text": "报告", "done": False}]}},
                                "b": {"secret": "s2", "version": 1, "lists": {"购物清单": [{"text": "酱油", "done": False}, {"text": "牛奶", "done": False}], "待办": []}}}), encoding="utf-8")
    va = device_lists.view("a")
    assert [(x["text"], x["done"]) for x in va["lists"]["购物清单"]] == [("酱油", True)]   # b 还没合进来
    vb = device_lists.view("b")
    assert sorted((x["text"], x["done"]) for x in vb["lists"]["购物清单"]) == [("牛奶", False), ("酱油", False)]
    assert [x["text"] for x in device_lists.view("a")["lists"]["待办"]] == ["报告"] and vb["lists"]["待办"] == []
    assert (tmp_path / "device_lists.json.bak-76").exists() and device_lists.by_secret("s1") == "a"


async def test_kiosk_prefs_translate(kiosk, tmp_path, monkeypatch):
    from jinja2 import Template

    from core.utils import device_prefs

    monkeypatch.setattr(device_prefs, "_path", lambda: str(tmp_path / "device_prefs.json"))
    r = await kiosk.post("/kiosk/prefs", json={"device": "dev-1", "translate": {"enabled": True, "a": "中文", "b": "英文"}})
    assert r.status == 200 and device_prefs.translate("dev-1") == {**device_prefs.translate("dev-1"), "a": "中文", "b": "英文"}
    assert device_prefs.kids("dev-1") is None      # translate didn't touch kids
    text = open("hub-base-prompt.txt", encoding="utf-8").read()
    out = Template(text).render(translate_a="中文", translate_b="英文", base_prompt="", language="中文", emojiList=[])
    assert "<translate_mode>" in out and "ONLY with its 英文 translation" in out
    await kiosk.post("/kiosk/prefs", json={"device": "dev-1", "translate": {"enabled": False}})
    assert device_prefs.translate("dev-1") is None


async def test_voiceprint_enroll_and_identify(kiosk, tmp_path, monkeypatch):
    import numpy as np

    from core.utils import local_voiceprint as lv

    monkeypatch.setattr(lv, "_path", lambda: str(tmp_path / "voiceprints.json"))
    monkeypatch.setattr(lv, "available", lambda: True)
    # 假的说话人向量：按音频的「音高」分成两个方向
    def embed(x):
        v = np.zeros(192, np.float32)
        v[0 if float(np.mean(np.abs(x))) > 0.2 else 1] = 1
        return v
    monkeypatch.setattr(lv, "embed", embed)
    loud = (np.ones(16000 * 3) * 0.3 * 32767).astype("<i2").tobytes()
    soft = (np.ones(16000 * 3) * 0.05 * 32767).astype("<i2").tobytes()
    r = await (await kiosk.post("/kiosk/voiceprint/enroll?device=dev-1&name=妈妈", data=loud)).json()
    assert r == {"ok": True, "name": "妈妈", "samples": 1}
    r = await (await kiosk.post("/kiosk/voiceprint/enroll?device=dev-1&name=宝宝&child=1", data=soft)).json()
    assert r["ok"]
    assert (await (await kiosk.post("/kiosk/voiceprint/enroll?device=dev-1&name=x", data=loud[:3000])).json())["ok"] is False
    people = (await (await kiosk.get("/kiosk/voiceprint?device=dev-1")).json())["people"]
    assert {p["name"]: p["child"] for p in people} == {"妈妈": False, "宝宝": True}
    assert lv.identify("dev-1", lv.pcm16_to_float(loud))[0] == "妈妈"
    assert lv.identify("dev-1", lv.pcm16_to_float(soft))[0] == "宝宝（孩子）"
    # 全家共用（设计画布第 57 块）：别的设备也认得，设备页列的也是全家的人
    assert lv.identify("dev-2", lv.pcm16_to_float(loud))[0] == "妈妈"
    assert lv.for_device("dev-9") is not None
    people2 = (await (await kiosk.get("/kiosk/voiceprint?device=dev-2")).json())["people"]
    assert {p["name"]: (p["devices"], p["here"]) for p in people2} == {"妈妈": (["另一台"], False), "宝宝": (["另一台"], False)}   # 没起名字的设备
    assert (await (await kiosk.post("/kiosk/voiceprint/remove", json={"device": "dev-2", "name": "妈妈"})).json())["ok"]
    assert [p["name"] for p in lv.people("dev-1")] == ["宝宝"]


async def test_kiosk_voice_per_device(kiosk, tmp_path, monkeypatch):
    from core.utils import device_settings

    monkeypatch.setattr(device_settings, "_path", lambda: str(tmp_path / "device_settings.json"))
    data = await (await kiosk.get("/kiosk/voice?device=dev-1")).json()
    assert data["ok"] and data["current"] is None
    if not data["voices"]:          # 运行中的语音合成没有固定音色表（局域网服务等）：只能跟着网关
        return
    v = data["voices"][-1]["value"]
    assert (await kiosk.post("/kiosk/voice", json={"device": "dev-1", "voice": v})).status == 200
    assert (await (await kiosk.get("/kiosk/voice?device=dev-1")).json())["current"] == v
    assert (await kiosk.post("/kiosk/voice", json={"device": "dev-1", "voice": "nope"})).status == 400
    assert (await kiosk.post("/kiosk/voice", json={"device": "dev-1", "voice": None})).status == 200
    assert (await (await kiosk.get("/kiosk/voice?device=dev-1")).json())["current"] is None


# ---------- 外部服务（core/agent/services.py，设计画布第 56 块） ----------

async def test_services_page_and_kiosk_radio(kiosk, tmp_path, monkeypatch):
    from core.agent import services

    monkeypatch.setattr(services, "_path", lambda: str(tmp_path / "services.json"))
    d = await (await kiosk.get("/admin/api/services")).json()
    assert [w["id"] for w in d["weather"]] == ["open-meteo", "qweather"] and d["qweather_ready"] is False
    assert d["line"]["host"] == "api.open-meteo.com" and len(d["radio"]) == 6 and d["geoip"]["on"]
    assert [n["id"] for n in d["news"]] == ["newsnow", "chinanews"] and "llm" in d["ai"]
    r = await kiosk.post("/admin/api/services", json={"op": "add", "group": "radio", "name": "上海交通广播", "url": "http://x/a.m3u8"})
    assert r.status == 200 and (await r.json())["radio"][-1]["name"] == "上海交通广播"
    r = await kiosk.post("/admin/api/services", json={"op": "add", "group": "radio", "name": "", "url": "http://x/a.m3u8"})
    assert r.status == 400 and "台名" in (await r.json())["error"]
    await kiosk.post("/admin/api/services", json={"op": "toggle", "group": "radio", "id": "zgzs", "on": False})
    stations = (await (await kiosk.get("/kiosk/radio")).json())["stations"]
    assert stations[-1]["name"] == "上海交通广播" and "zgzs" not in [s["id"] for s in stations]
    assert (await kiosk.post("/admin/api/services/test", json={"group": "nope", "id": "x"})).status == 400
    await kiosk.post("/admin/api/logout", json={})
    assert (await kiosk.get("/admin/api/services")).status == 401
    assert (await kiosk.get("/kiosk/radio")).status == 200   # 设备经隧道来，算本机


# ---------- 认人打招呼（core/agent/greetings.py，设计画布第 57 块） ----------

async def test_wake_greeting(kiosk, tmp_path, monkeypatch):
    import base64

    import numpy as np

    from core.agent import greetings
    from core.utils import local_voiceprint as lv

    monkeypatch.setattr(greetings, "_path", lambda: str(tmp_path / "greetings.json"))
    monkeypatch.setattr(lv, "_path", lambda: str(tmp_path / "voiceprints.json"))
    monkeypatch.setattr(lv, "available", lambda: True)
    greetings.history.clear()
    pcm = (np.ones(16000 * 2) * 0.3 * 32767).astype("<i2").tobytes()
    # 家里还没录声音：不打招呼
    assert (await (await kiosk.post("/kiosk/wake/greet?device=dev-1", data=pcm)).json())["text"] == ""
    monkeypatch.setattr(lv, "rank", lambda x, m=0.8: [("宝宝", 0.72, True), ("妈妈", 0.41, False)])
    said = []
    monkeypatch.setattr(ah.AdminHandler, "_synthesize", lambda self, text: said.append(text) or b"\x01\x00" * 2400)
    await kiosk.post("/admin/api/greetings", json={"people": {"宝宝": {"call": "小宝", "lines": ["你好呀，{称呼}"]}}})
    r = await (await kiosk.post("/kiosk/wake/greet?device=dev-1", data=pcm)).json()
    assert r["speaker"] == "宝宝" and r["child"] and r["text"] == "你好呀，小宝" and r["id"]
    assert base64.b64decode(r["wav"])[:4] == b"RIFF"
    await kiosk.post("/kiosk/wake/greet?device=dev-1", data=pcm)
    assert said.count("你好呀，小宝") == 1                         # 合成过的记住
    d = await (await kiosk.get("/admin/api/greetings")).json()
    assert d["people"]["宝宝"]["call"] == "小宝" and d["history"][0]["text"] == "你好呀，小宝"
    wav = await kiosk.post("/admin/api/greetings/preview", json={"text": "你好呀，小宝"})
    assert wav.status == 200 and wav.content_type == "audio/wav"
    # 分不清：只叮
    monkeypatch.setattr(lv, "rank", lambda x, m=0.8: [("妈妈", 0.60, False), ("奶奶", 0.58, False)])
    assert (await (await kiosk.post("/kiosk/wake/greet?device=dev-1", data=pcm)).json())["text"] == ""
    await kiosk.post("/admin/api/logout", json={})
    assert (await kiosk.get("/admin/api/greetings")).status == 401


def test_subtab_attribute_is_reserved_for_tabify():
    """data-tab 只给 tabify 标段用：页面里别的按钮再用它，点一下就会被当成「换标签」重画（飞牛影视填不进去）。"""
    import re
    from pathlib import Path
    html = (Path(__file__).resolve().parents[2] / "core/admin/static/index.html").read_text(encoding="utf-8")
    scripts = Path(__file__).resolve().parents[2] / "core/admin/static/ui"
    html += "\n".join(path.read_text(encoding="utf-8") for path in scripts.glob("*.js"))
    start = html.index("function tabify(")
    body = html[start:html.index("\n}\n", start)]
    assert html.count('querySelectorAll("[data-tab]")') == body.count('querySelectorAll("[data-tab]")') >= 1   # 只有 tabify 里用
    assert not re.search(r'<button[^>]*\sdata-tab=', html)
