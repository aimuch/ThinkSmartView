"""[xiaozhi-hub] 按模型改 Chat Completions 参数（来自 fubin0478/thinksmart-view）。"""
from types import SimpleNamespace

import pytest

from core.providers.llm.openai import openai as provider
from core.utils.chat_params import prepare_chat

TOOLS = [{"type": "function", "function": {"name": "sample", "parameters": {"type": "object"}}}]


@pytest.mark.parametrize("model", ["gpt-5", "openai/GPT-5.2", "gpt-6.1-terra", "o1-mini", "o3", "openai/o4-mini"])
def test_reasoning_models_get_the_new_limit_name(model):
    body = {"model": model, "max_tokens": 400}
    out = prepare_chat(body)
    assert out["max_completion_tokens"] == 400 and "max_tokens" not in out
    assert body == {"model": model, "max_tokens": 400}                      # 不改传进来的


@pytest.mark.parametrize("model", ["gpt-4o", "gpt-oss", "o10", "custom/gpt-60", "deepseek-chat", "claude-opus-5-6", None])
def test_other_models_are_left_alone(model):
    body = {"model": model, "max_tokens": 400, "temperature": 0.3}
    assert prepare_chat(body) is body


def test_extra_body_wins_and_stays_single():
    extra = {"max_completion_tokens": 999, "metadata": {"a": 1}}
    out = prepare_chat({"model": "gpt-5", "max_tokens": 400, "extra_body": extra})
    assert out["max_completion_tokens"] == 999 and out["extra_body"] == {"metadata": {"a": 1}}
    assert extra["max_completion_tokens"] == 999


def test_gpt6_sampling_and_luna_tools():
    base = {"model": "gpt-6-luna", "temperature": 0.3, "top_p": 0.4}
    assert not {"temperature", "top_p"} & prepare_chat(base).keys()
    out = prepare_chat({**base, "tools": TOOLS, "extra_body": {"reasoning_effort": "low"}})
    assert out["reasoning_effort"] == "none" and out["temperature"] == 0.3 and "extra_body" not in out
    assert "reasoning_effort" not in prepare_chat({"model": "gpt-6.1-terra", "tools": TOOLS})


def test_the_voice_model_request_goes_through_it():
    sent = []
    p = provider.LLMProvider({"model_name": "gpt-5", "api_key": "sk-test", "base_url": "https://example.org/v1", "max_tokens": 256})
    p.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **k: sent.append(k))))
    p._create({"model": "gpt-5", "messages": [], "stream": True, "max_tokens": 256})
    assert sent[0]["max_completion_tokens"] == 256 and "max_tokens" not in sent[0]
