"""Lead triage: a fine-tuned small LLM (LoRA on SmolLM2-135M) when available, then a hosted LLM, then rules.
Output: {"service": <catalog key or "other">, "size": small|medium|large, "priority": high|medium|low, "spam": bool}"""
import json
import re
from functools import lru_cache
from pathlib import Path

from . import llm
from .catalog import SERVICES
from .config import settings
from .extract import parse_budget

LABELS = {"service": [*SERVICES, "other"], "size": ["small", "medium", "large"], "priority": ["high", "medium", "low"]}
SPAM = re.compile(r"\b(seo backlinks?|crypto|casino|guest posts?|viagra|loan offer|bitcoin|forex|you (have )?won|claim your|free prize|lottery|jackpot|you are a winner)\b", re.I)
URGENT = re.compile(r"\b(asap|urgent(ly)?|immediately|tomorrow|this week|next week|within \d+ days|deadline|launch(ing)? on|by (monday|friday|the \d+))\b", re.I)
RELAXED = re.compile(r"\b(no (rush|urgency|hurry)|not urgent|just exploring|no deadline|flexible)\b", re.I)
BIG = re.compile(r"\b(\d{2,}\s*(pages|screens|products)|enterprise|multi-?language|complex|large|marketplace)\b", re.I)
SMALL = re.compile(r"\b(simple|small|quick|single|one[- ]page|minor|just a)\b", re.I)
BUDGET = re.compile(r"\$\s?(\d[\d,]*)k?|(\d[\d,]*)\s?(usd|dollars)", re.I)

PROMPT = "Classify this sales lead. Reply with JSON only: " + json.dumps(
    {"service": "|".join(LABELS["service"]), "size": "small|medium|large", "priority": "high|medium|low", "spam": "true|false"})


def clean(d: dict) -> dict:
    out = {k: (d.get(k) if d.get(k) in v else v[1] if k != "service" else "other") for k, v in LABELS.items()}
    out["spam"] = str(d.get("spam")).lower() == "true"
    return out


def rules(text: str) -> dict:
    t = text.lower()
    if SPAM.search(t):
        return {"service": "other", "size": "small", "priority": "low", "spam": True}
    scores = {k: sum(bool(re.search(rf"\b{re.escape(w)}s?\b", t)) for w in s["keywords"]) for k, s in SERVICES.items()}
    specific = {k: v for k, v in scores.items() if v and k not in ("website", "landing_page")}
    # "e-commerce website" is an online store: a specific service beats the generic website/landing keywords
    service = max(specific, key=specific.get) if specific else max(scores, key=scores.get) if max(scores.values()) else "other"
    size = "large" if BIG.search(t) else "small" if SMALL.search(t) else "medium"
    m = BUDGET.search(t)
    budget = int((m.group(1) or m.group(2)).replace(",", "")) * (1000 if m and "k" in m.group(0).lower() else 1) if m else 0
    priority = "low" if RELAXED.search(t) or service == "other" else "high" if URGENT.search(t) or budget >= 3000 else "medium"
    return {"service": service, "size": size, "priority": priority, "spam": False}


@lru_cache
def _local_model():
    """Load base model + LoRA adapter once. Returns None if torch/adapter aren't installed."""
    path = Path(settings.triage_model_dir)
    if not (path / "adapter_config.json").exists():
        return None
    try:
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer
    except ImportError:
        return None
    tok = AutoTokenizer.from_pretrained(settings.triage_base_model)
    model = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(settings.triage_base_model, torch_dtype=torch.float32), path).merge_and_unload()
    return tok, model.eval()


def format_prompt(text: str) -> str:
    return f"<|im_start|>user\n{PROMPT}\n\nLead:\n{text[:1200]}<|im_end|>\n<|im_start|>assistant\n"


def local(text: str) -> dict:
    import torch
    tok, model = _local_model()
    ids = tok(format_prompt(text), return_tensors="pt")
    with torch.no_grad():
        out = model.generate(**ids, max_new_tokens=48, do_sample=False, pad_token_id=tok.eos_token_id)
    reply = tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True)
    return clean(json.loads(re.search(r"\{.*?\}", reply, re.S).group(0)))


def classify(text: str, scope: str = "", fresh: bool = False, meta: dict | None = None) -> tuple[dict, str]:
    """Returns (labels, backend used). 'size' is PROJECT SCOPE (small/medium/large), not the client's business size."""
    backend = settings.triage_backend
    if backend in ("auto", "local") and _local_model():
        try:
            return local(text), "fine-tuned SmolLM2-135M (LoRA)"
        except Exception:
            pass
    if backend in ("auto", "llm") and llm.configured():
        try:
            m = meta if meta is not None else {}
            labels = clean(llm.ask_json(PROMPT, text[:1500], scope=scope, fresh=fresh, meta=m))
            r = rules(text)
            if labels["spam"] and not r["spam"] and r["service"] != "other" and parse_budget(text)["status"] == "ok":
                # A real service + a stated budget isn't spam even if the request is unrealistic: let the
                # pricing/deadline checks answer it, and record that the model's spam verdict was overridden.
                labels = {**labels, "spam": False, "spam_overridden": True}
            return labels, f"LLM ({m.get('model')})"
        except Exception:
            pass
    return rules(text), "rules"
