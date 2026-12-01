"""LLM access through any OpenAI-compatible API (Groq, Gemini, OpenRouter, or a keyless free endpoint)."""
import json
import logging
import re
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from .config import settings

log = logging.getLogger("llm")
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
    return ChatOpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key, model=model or settings.llm_model,
                      temperature=temperature, timeout=settings.llm_timeout, max_retries=1)


def ask(system: str, user: str, temperature: float = 0.1) -> str:
    try:
        return get_chat(temperature).invoke([SystemMessage(system), HumanMessage(user)]).content.strip()
    except LLMUnavailable:
        raise
    except Exception as e:  # callers fall back gracefully; log so failures are visible in the host's logs
        log.warning("LLM call failed: %s: %s", type(e).__name__, str(e)[:300])
        raise


def ask_json(system: str, user: str):
    """Ask for JSON and parse the first JSON object/array in the reply (small models add prose around it)."""
    raw = ask(system, user, 0)
    m = re.search(r"(\{.*\}|\[.*\])", raw, re.S)
    if not m:
        raise ValueError(f"no JSON in reply: {raw[:120]}")
    return json.loads(m.group(1))
