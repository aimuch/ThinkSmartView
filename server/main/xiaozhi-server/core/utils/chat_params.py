"""[xiaozhi-hub] 发 Chat Completions 请求前按模型改参数（来自 fubin0478/thinksmart-view 的 thinksmart_chat.py，GPL-3.0）。

OpenAI 的 gpt-5、gpt-6、o1、o3、o4 不认 max_tokens，要写成 max_completion_tokens；gpt-6 思考时不收 temperature、top_p；
gpt-6-luna 带工具时必须关掉思考。别的模型和厂商原样发出去。网关的大模型、看图和讲题服务（tutor/）都从这里过。
"""
import re

# 只认这些型号和它们的版本，o10、gpt-60 不算
_REASONING_MODEL = re.compile(r"^(gpt-[56]|o[134])(?=$|[-.])")


def model_id(model) -> str:
    """去掉中转加的前缀（openai/gpt-6 → gpt-6），只用来认型号。"""
    return str(model or "").strip().rsplit("/", 1)[-1].lower()


def prepare_chat(body: dict) -> dict:
    """→ 要发出去的参数；不改传进来的 body。"""
    name = model_id(body.get("model"))
    family = _REASONING_MODEL.match(name)
    if not family:
        return body
    # SDK 最后才把 extra_body 并进请求体：两边的写法先合成一个，用户在 extra_body 里写的优先
    out = body.copy()
    extra = dict(out.pop("extra_body", None) or {})
    limit = None
    for source in (out, extra):
        limit = source.pop("max_tokens", limit)
        limit = source.pop("max_completion_tokens", limit)
    if limit not in (None, ""):
        out["max_completion_tokens"] = limit
    if family.group(1) == "gpt-6":
        tools = extra.get("tools", out.get("tools"))
        if tools and (name == "gpt-6-luna" or name.startswith("gpt-6-luna-")):
            extra.pop("reasoning_effort", None)
            out["reasoning_effort"] = "none"
        if extra.get("reasoning_effort", out.get("reasoning_effort")) != "none":
            for field in ("temperature", "top_p", "logprobs", "top_logprobs"):
                out.pop(field, None)
                extra.pop(field, None)
    if extra:
        out["extra_body"] = extra
    return out
