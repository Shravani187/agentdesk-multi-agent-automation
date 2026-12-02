"""LLM access with model routing (Groq, or any OpenAI-compatible API, via the single LLM_API_KEY).

- Tiers: "light" for quick classification and rewriting, "heavy" for writing and tool-using reasoning.
- Before a model is used for JSON or tool calls, a tiny probe verifies it supports that, and the result is cached.
- HTTP 429: honours Retry-After / x-ratelimit-reset-*, cools that model down and fails over to the next one.
- Quota: reads x-ratelimit-remaining-* headers and deprioritises a model that is nearly out of tokens.
- Tokens: responses to identical prompts are cached and prompts are trimmed to a budget.
"""
import hashlib
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

import openai
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

from .config import settings

log = logging.getLogger("llm")
last_error: str | None = None  # surfaced by /api/health (account IDs are masked)
PROMPTS = Path(__file__).parent / "prompts"


def prompt(name: str, **kw) -> str:
    text = (PROMPTS / f"{name}.md").read_text(encoding="utf-8")
    for k, v in kw.items():
        text = text.replace("{" + k + "}", str(v))
    return text


class LLMUnavailable(RuntimeError):
    pass


def configured() -> bool:
    return bool(settings.llm_api_key)


def get_chat(temperature: float = 0.2, model: str | None = None):
    if not configured():
        raise LLMUnavailable("LLM_API_KEY is not set")
    return ChatOpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key, model=model or tier_models("heavy")[0],
                      temperature=temperature, timeout=settings.llm_timeout, max_retries=0, include_response_headers=True)


def tier_models(tier: str) -> list[str]:
    raw = settings.llm_light_models if tier == "light" else settings.llm_heavy_models
    return [m.strip() for m in raw.split(",") if m.strip()]


def _seconds(v) -> float | None:
    """Parse '12', '7.5s', '2m59.6s', '450ms' into seconds."""
    if v is None:
        return None
    v = str(v).strip()
    try:
        return float(v)
    except ValueError:
        pass
    found = re.findall(r"([\d.]+)(ms|h|m|s)", v)
    return sum(float(n) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[u] for n, u in found) if found else None


def _mask(msg: str) -> str:
    return re.sub(r"org_\w+", "org_…", msg)


class Router:
    LOW_TOKENS = 1500  # below this many remaining tokens/min, prefer another model until the window resets

    def __init__(self):
        self.lock = threading.Lock()
        self.state: dict[str, dict] = {}
        self._models: list[str] | None = None
        self._models_at = 0.0
        self.last_model: str | None = None

    def _s(self, m: str) -> dict:
        return self.state.setdefault(m, {"cool_until": 0.0, "remaining_tokens": None, "remaining_requests": None,
                                         "caps": {}, "calls": 0, "rate_limited": 0})

    def available(self) -> list[str]:
        """Models the provider currently serves (cached 1 h). Falls back to the configured list if listing fails."""
        wanted = list(dict.fromkeys(tier_models("light") + tier_models("heavy")))
        if not configured():
            return wanted
        if self._models is None or time.time() - self._models_at > 3600:
            try:
                import httpx
                r = httpx.get(f"{settings.llm_base_url.rstrip('/')}/models", headers={"Authorization": f"Bearer {settings.llm_api_key}"}, timeout=10)
                served = {m["id"] for m in r.json()["data"]}
                self._models = [m for m in wanted if m in served]
                if missing := [m for m in wanted if m not in served]:
                    log.warning("Configured models not served by the provider: %s", missing)
            except Exception:
                self._models = wanted
            self._models_at = time.time()
        return self._models

    def candidates(self, tier: str, need: str | None) -> list[str]:
        now, avail = time.time(), set(self.available())
        order = tier_models(tier) + [m for m in tier_models("heavy" if tier == "light" else "light") if m not in tier_models(tier)]
        out = [m for m in order if m in avail and not self._s(m).get("gone") and self._s(m)["cool_until"] <= now and (not need or self._s(m)["caps"].get(need) is not False)]
        return sorted(out, key=lambda m: (self._s(m)["remaining_tokens"] or 10**9) < self.LOW_TOKENS)  # stable: low-quota models last

    def cooldown(self, m: str, seconds: float):
        with self.lock:
            s = self._s(m)
            s["cool_until"] = max(s["cool_until"], time.time() + min(max(seconds, 1), settings.llm_max_cooldown))
            s["rate_limited"] += 1

    def record(self, m: str, msg):
        h = {k.lower(): v for k, v in ((getattr(msg, "response_metadata", None) or {}).get("headers") or {}).items()}
        with self.lock:
            s = self._s(m)
            s["calls"] += 1
            for key in ("remaining_tokens", "remaining_requests"):
                v = h.get("x-ratelimit-" + key.replace("_", "-"))
                if v is not None and str(v).isdigit():
                    s[key] = int(v)
            if s["remaining_tokens"] is not None and s["remaining_tokens"] < self.LOW_TOKENS:
                if reset := _seconds(h.get("x-ratelimit-reset-tokens")):
                    s["cool_until"] = max(s["cool_until"], time.time() + min(reset, settings.llm_max_cooldown))

    def probe(self, m: str, need: str) -> bool:
        """Verify a model supports structured JSON or tool calls before relying on it (result cached per process)."""
        try:
            if need == "tools":
                @tool
                def ping(x: int) -> str:
                    """Echo a number."""
                    return str(x)
                reply = get_chat(0, m).bind_tools([ping]).invoke([HumanMessage("Call the ping tool with x=1. Do not answer in text.")])
                ok = bool(reply.tool_calls) and reply.tool_calls[0]["name"] == "ping"
            else:
                reply = get_chat(0, m).invoke([SystemMessage("Reply with JSON only."), HumanMessage('Return {"ok": true}')])
                found = re.search(r"\{.*\}", reply.content, re.S)
                ok = bool(found) and json.loads(found.group(0)).get("ok") is True
            self.record(m, reply)
        except (openai.RateLimitError, LLMUnavailable):
            raise
        except Exception as e:
            log.warning("Capability probe %s/%s failed: %s", m, need, type(e).__name__)
            ok = False
        with self.lock:
            self._s(m)["caps"][need] = ok
        return ok

    def call(self, tier: str, fn, need: str | None = None):
        """Run fn(model) on the best model for the tier, failing over on 429s, retired models and missing capabilities."""
        global last_error
        for _ in range(8):
            cands = self.candidates(tier, need)
            if not cands:
                waits = [self._s(m)["cool_until"] - time.time() for m in self.available() if not need or self._s(m)["caps"].get(need) is not False]
                wait = min([w for w in waits if w > 0], default=None)
                if wait is not None and wait <= settings.llm_max_wait:
                    time.sleep(wait)
                    continue
                raise LLMUnavailable(f"No model available for tier={tier} need={need} (rate limited or unsupported)")
            m = cands[0]
            try:
                if need and self._s(m)["caps"].get(need) is None and not self.probe(m, need):
                    self._s(m)["caps"][need] = False
                    continue
                result = fn(m)
                self.record(m, result)
                self.last_model = m
                return result
            except openai.RateLimitError as e:
                h = e.response.headers if getattr(e, "response", None) is not None else {}
                wait = next((w for w in (_seconds(h.get(k)) for k in ("retry-after", "x-ratelimit-reset-tokens", "x-ratelimit-reset-requests")) if w), 10)
                last_error = f"RateLimitError on {m}: cooling down {wait:.0f}s"
                log.warning(last_error)
                self.cooldown(m, wait)
            except openai.NotFoundError as e:  # model retired or not enabled for this account
                last_error = _mask(f"NotFoundError on {m}: {str(e)[:160]}")
                log.warning(last_error)
                with self.lock:
                    self._s(m)["gone"] = True
            except LLMUnavailable:
                raise
            except Exception as e:
                last_error = _mask(f"{type(e).__name__} on {m}: {str(e)[:160]}")
                log.warning("LLM call failed: %s", last_error)
                raise
        raise LLMUnavailable("Gave up after repeated failovers")

    def status(self) -> dict:
        now = time.time()
        return {"available": self.available(),
                "models": {m: {"cooldown_s": max(0, round(s["cool_until"] - now)), "remaining_tokens": s["remaining_tokens"],
                               "remaining_requests": s["remaining_requests"], "tools": s["caps"].get("tools"), "json": s["caps"].get("json"),
                               "calls": s["calls"], "rate_limited": s["rate_limited"]} for m, s in self.state.items()}}


router = Router()


class _Cache:
    """Small LRU+TTL cache for identical prompts (classification, grading and repeat FAQ answers)."""
    def __init__(self, size=512, ttl=3600):
        self.data, self.size, self.ttl, self.hits, self.misses, self.lock = OrderedDict(), size, ttl, 0, 0, threading.Lock()

    def get(self, key):
        with self.lock:
            v = self.data.get(key)
            if v and time.time() - v[1] < self.ttl:
                self.data.move_to_end(key)
                self.hits += 1
                return v[0]
            self.misses += 1

    def put(self, key, value):
        with self.lock:
            self.data[key] = (value, time.time())
            self.data.move_to_end(key)
            while len(self.data) > self.size:
                self.data.popitem(last=False)


cache = _Cache()


def _trim(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 40] + "\n…[trimmed to fit the context budget]"


def ask(system: str, user: str, temperature: float = 0.1, tier: str = "light", need: str | None = None,
        scope: str = "", fresh: bool = False, meta: dict | None = None) -> str:
    """scope isolates cache entries (e.g. per workspace); fresh skips cached replies (explicit regeneration);
    meta, if given, is filled with {'model', 'cache'} for traces."""
    system, user = _trim(system, settings.llm_max_system_chars), _trim(user, settings.llm_max_user_chars)
    key = hashlib.sha256(json.dumps([scope, tier, temperature, need, system, user]).encode()).hexdigest()
    if not fresh and (hit := cache.get(key)) is not None:
        if meta is not None:
            meta.update(model=hit[1], cache="hit")
        return hit[0]
    msg = router.call(tier, lambda m: get_chat(temperature, m).invoke([SystemMessage(system), HumanMessage(user)]), need)
    text = msg.content.strip()
    cache.put(key, (text, router.last_model))
    if meta is not None:
        meta.update(model=router.last_model, cache="bypassed" if fresh else "miss")
    return text


def ask_json(system: str, user: str, tier: str = "light", **kw):
    """Ask for JSON and parse the first JSON object/array in the reply (small models add prose around it)."""
    raw = ask(system, user, 0, tier, need="json", **kw)
    m = re.search(r"(\{.*\}|\[.*\])", raw, re.S)
    if not m:
        raise ValueError(f"no JSON in reply: {raw[:120]}")
    return json.loads(m.group(1))


def invoke_tools(messages: list, tools: list, tier: str = "heavy"):
    """One tool-calling step on a model verified to support tool calls (not cached: tools have side effects)."""
    return router.call(tier, lambda m: get_chat(0, m).bind_tools(tools).invoke(messages), need="tools")


def status() -> dict:
    return router.status() | {"cache": {"hits": cache.hits, "misses": cache.misses, "size": len(cache.data)}}
