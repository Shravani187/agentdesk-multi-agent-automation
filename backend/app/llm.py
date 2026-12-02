"""LLM access through any OpenAI-compatible API (Groq, Gemini, OpenRouter, or a keyless free endpoint)."""
import json
from functools import lru_cache
import logging
import re
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from .config import settings

log = logging.getLogger("llm")
last_error: str | None = None  # surfaced by /api/health to debug provider issues (never contains the key)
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


PREFER = ("llama-3.3-70b", "gpt-oss-120b", "llama-4", "70b", "gpt-oss", "qwen", "llama")
SKIP = ("whisper", "guard", "tts", "embed", "orpheus", "prompt", "safeguard", "compound")


@lru_cache
def model_name() -> str:
    """Providers retire model IDs often: use LLM_MODEL if it's still served, else the best available chat model."""
    try:
        import httpx
        r = httpx.get(f"{settings.llm_base_url.rstrip('/')}/models", headers={"Authorization": f"Bearer {settings.llm_api_key}"}, timeout=10)
        ids = [m["id"] for m in r.json().get("data", []) if not any(x in m["id"].lower() for x in SKIP)]
    except Exception:
        return settings.llm_model
    if not ids or settings.llm_model in ids:
        return settings.llm_model
    for pref in PREFER:
        for i in ids:
            if pref in i.lower():
                log.warning("LLM_MODEL %s is not available; using %s", settings.llm_model, i)
                return i
    return ids[0]


def get_chat(temperature: float = 0.2, model: str | None = None):
    if not configured():
        raise LLMUnavailable("LLM_API_KEY is not set")
    return ChatOpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key, model=model or model_name(),
                      temperature=temperature, timeout=settings.llm_timeout, max_retries=1)


def ask(system: str, user: str, temperature: float = 0.1) -> str:
    try:
        return get_chat(temperature).invoke([SystemMessage(system), HumanMessage(user)]).content.strip()
    except LLMUnavailable:
        raise
    except Exception as e:  # callers fall back gracefully; log so failures are visible in the host's logs
        global last_error
        last_error = re.sub(r"org_\w+", "org_…", f"{type(e).__name__}: {str(e)[:200]}")  # health is public: hide account IDs
        log.warning("LLM call failed: %s", last_error)
        raise


def ask_json(system: str, user: str):
    """Ask for JSON and parse the first JSON object/array in the reply (small models add prose around it)."""
    raw = ask(system, user, 0)
    m = re.search(r"(\{.*\}|\[.*\])", raw, re.S)
    if not m:
        raise ValueError(f"no JSON in reply: {raw[:120]}")
    return json.loads(m.group(1))
