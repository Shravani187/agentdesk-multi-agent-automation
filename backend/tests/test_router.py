"""Model router: tiering, capability checks, 429 failover with Retry-After, quota awareness, caching, trimming."""
import time

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage

from app import llm


def rate_limit(retry_after="7"):
    resp = httpx.Response(429, headers={"retry-after": retry_after}, request=httpx.Request("POST", "https://x/chat"))
    return openai.RateLimitError("rate limited", response=resp, body=None)


class Fake:
    """Stands in for ChatOpenAI; behaviour per model id."""
    def __init__(self, model, plan, calls):
        self.model, self.plan, self.calls = model, plan, calls

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        self.calls.append(self.model)
        out = self.plan.get(self.model, "ok")
        if isinstance(out, Exception):
            raise out
        return out if isinstance(out, AIMessage) else AIMessage(out)


@pytest.fixture
def plan(monkeypatch):
    calls, plan = [], {}
    monkeypatch.setattr(llm, "get_chat", lambda t=0.2, m=None: Fake(m, plan, calls))
    return plan, calls


def test_light_and_heavy_tiers_pick_different_models(plan):
    _, calls = plan
    llm.ask("s", "classify", tier="light")
    llm.ask("s", "write", tier="heavy")
    assert calls == ["openai/gpt-oss-20b", "openai/gpt-oss-120b"]


def test_429_cools_down_and_fails_over_honouring_retry_after(plan):
    p, calls = plan
    p["openai/gpt-oss-120b"] = rate_limit("30")
    assert llm.ask("s", "write", tier="heavy") == "ok"
    assert calls == ["openai/gpt-oss-120b", "qwen/qwen3.8-27b"]
    cool = llm.router.state["openai/gpt-oss-120b"]["cool_until"] - time.time()
    assert 25 < cool <= 30
    llm.ask("s", "another", tier="heavy")
    assert calls[-1] == "qwen/qwen3.8-27b"  # still cooling: not retried


def test_all_models_limited_raises_so_callers_fall_back(plan, monkeypatch):
    p, _ = plan
    for m in llm.router.available():
        p[m] = rate_limit("90")
    with pytest.raises(llm.LLMUnavailable):
        llm.ask("s", "x", tier="heavy")


def test_models_without_tool_support_are_skipped(plan, monkeypatch):
    _, calls = plan
    monkeypatch.setattr(llm.router, "probe", lambda m, need: m != "openai/gpt-oss-120b")
    llm.invoke_tools([], [], tier="heavy")
    assert calls == ["qwen/qwen3.8-27b"]


def test_low_remaining_quota_is_deprioritised(plan):
    _, calls = plan
    llm.router._s("openai/gpt-oss-20b")["remaining_tokens"] = 200
    llm.ask("s", "classify", tier="light")
    assert calls == ["qwen/qwen3.8-27b"]


def test_quota_headers_are_recorded():
    msg = AIMessage("x", response_metadata={"headers": {"x-ratelimit-remaining-tokens": "900", "x-ratelimit-remaining-requests": "12",
                                                         "x-ratelimit-reset-tokens": "4.5s"}})
    llm.router.record("openai/gpt-oss-20b", msg)
    s = llm.router.state["openai/gpt-oss-20b"]
    assert s["remaining_tokens"] == 900 and s["remaining_requests"] == 12 and s["cool_until"] > time.time()


def test_retired_model_is_dropped(plan):
    p, calls = plan
    p["openai/gpt-oss-20b"] = openai.NotFoundError("gone", response=httpx.Response(404, request=httpx.Request("POST", "https://x")), body=None)
    assert llm.ask("s", "x", tier="light") == "ok"
    assert calls == ["openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
    llm.ask("s", "y", tier="light")
    assert calls[-1] == "qwen/qwen3.8-27b"  # retired model is not tried again


def test_identical_prompts_are_cached(plan):
    _, calls = plan
    assert llm.ask("s", "same") == llm.ask("s", "same")
    assert len(calls) == 1 and llm.cache.hits == 1


def test_long_prompts_are_trimmed(plan, monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "get_chat", lambda t=0.2, m=None: type("C", (), {"invoke": lambda self, msgs: (seen.append(msgs), AIMessage("ok"))[1]})())
    llm.ask("s" * 50000, "u" * 50000)
    assert len(seen[0][0].content) <= llm.settings.llm_max_system_chars and len(seen[0][1].content) <= llm.settings.llm_max_user_chars


def test_duration_parsing():
    assert llm._seconds("12") == 12 and llm._seconds("7.5s") == 7.5 and llm._seconds("2m30s") == 150 and llm._seconds("450ms") == 0.45
