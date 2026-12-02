"""Corrected, more detailed evaluation (keeps the original report.json untouched).

Why a v2: the original prompt-only baseline scored 0% because SmolLM2 echoed the schema text
("landing_page|website|...") and was cut off at 48 new tokens, so no output parsed. v2 separates format failures
from classification errors and gives the base model a fair chance:
  - base-original: same prompt as before but 128 new tokens (isolates truncation)
  - base-fewshot: chat template + one worked example with concrete values (fair prompt for an un-tuned model)
  - fine-tuned: the prompt it was trained on
Same 160 held-out test leads for every system. Writes report_v2.json with accuracy, macro P/R/F1, per-class
metrics and confusion matrices. Usage (from backend/): python ../finetune/evaluate_v2.py
"""
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "backend"))
from app.triage import LABELS, PROMPT, clean, format_prompt, rules  # noqa: E402

BASE = "HuggingFaceTB/SmolLM2-135M-Instruct"
FIELDS = ["service", "size", "priority", "spam"]
CLASSES = {**LABELS, "spam": [True, False]}
test = [json.loads(l) for l in open(HERE / "data" / "test.jsonl", encoding="utf-8")]
tok = AutoTokenizer.from_pretrained(BASE)
EXAMPLE = ('Lead: "Hi, we need an online shop for our tea brand with about 40 products. Launching in two weeks."\n'
           'JSON: {"service": "ecommerce", "size": "large", "priority": "high", "spam": false}')


def fewshot_prompt(text):
    msgs = [{"role": "system", "content": "You classify sales leads. Output exactly one JSON object and nothing else."},
            {"role": "user", "content": f"{PROMPT}\nPick ONE value per field.\n\nExample:\n{EXAMPLE}\n\nLead: \"{text[:1000]}\"\nJSON:"}]
    return tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)


def parse(reply):
    """Tolerant extraction: first {...} block; accepts single quotes and Python booleans. None = invalid format."""
    m = re.search(r"\{[^{}]*\}", reply, re.S)
    if not m:
        return None
    raw = m.group(0).replace("'", '"').replace("True", "true").replace("False", "false")
    try:
        d = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if any("|" in str(d.get(k, "")) for k in ("service", "size", "priority")):
        return None  # echoed the schema instead of choosing
    return clean(d)


def generator(model, make_prompt, max_new=128):
    def run(text):
        ids = tok(make_prompt(text), return_tensors="pt")
        with torch.no_grad():
            out = model.generate(**ids, max_new_tokens=max_new, do_sample=False, pad_token_id=tok.eos_token_id)
        return parse(tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True))
    return run


def metrics(golds, preds, classes):
    conf = {g: Counter() for g in classes}
    for g, p in zip(golds, preds):
        conf[g][p if p in classes else "invalid"] += 1
    per = {}
    for c in classes:
        tp = conf[c][c]
        fp = sum(conf[g][c] for g in classes if g != c)
        fn = sum(conf[c].values()) - tp
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        per[str(c)] = {"precision": round(prec, 3), "recall": round(rec, 3), "f1": round(2 * prec * rec / (prec + rec) if prec + rec else 0.0, 3), "support": sum(conf[c].values())}
    macro = {k: round(sum(v[k] for v in per.values()) / len(per), 3) for k in ("precision", "recall", "f1")}
    return {"accuracy": round(sum(g == p for g, p in zip(golds, preds)) / len(golds), 3), "macro": macro, "per_class": per,
            "confusion": {str(g): {str(k): v for k, v in row.items()} for g, row in conf.items()}}


def evaluate(name, fn):
    t = time.time()
    preds = [fn(r["text"]) for r in test]
    valid = [p for p in preds if p]
    res = {"name": name, "valid_json": round(len(valid) / len(test), 3),
           "exact_match": round(sum(bool(p) and all(p[f] == r["label"][f] for f in FIELDS) for p, r in zip(preds, test)) / len(test), 3),
           "ms_per_lead": round((time.time() - t) * 1000 / len(test)), "fields": {}}
    for f in FIELDS:
        res["fields"][f] = metrics([r["label"][f] for r in test], [p[f] if p else "invalid" for p in preds], CLASSES[f])
    # accuracy among outputs that parsed, to separate format failures from wrong labels
    res["exact_match_on_valid"] = round(sum(all(p[f] == r["label"][f] for f in FIELDS) for p, r in zip(preds, test) if p) / len(valid), 3) if valid else None
    print(json.dumps({k: res[k] for k in ("name", "valid_json", "exact_match", "exact_match_on_valid", "ms_per_lead")}), flush=True)
    return res


base = AutoModelForCausalLM.from_pretrained(BASE).eval()
results = [evaluate("Keyword rules", rules),
           evaluate("SmolLM2-135M base, original prompt (128 tokens)", generator(base, format_prompt)),
           evaluate("SmolLM2-135M base, few-shot chat prompt", generator(base, fewshot_prompt))]
tuned = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(BASE), HERE / "out" / "triage-lora").merge_and_unload().eval()
results.append(evaluate("SmolLM2-135M + LoRA (trained prompt)", generator(tuned, format_prompt)))
(HERE / "report_v2.json").write_text(json.dumps({"test_examples": len(test), "results": results,
                                                  "method": __doc__.strip(), "note": "Synthetic data; held-out phrasings. 'size' is project scope, not business size."}, indent=2))
print("wrote report_v2.json")
