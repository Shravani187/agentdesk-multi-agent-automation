"""Compare rules vs. base SmolLM2-135M (prompt only) vs. LoRA fine-tuned on the held-out test set.
Writes report.json (shown on the dashboard's Model page). Usage (from backend/): python ../finetune/evaluate.py"""
import json
import re
import sys
import time
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "backend"))
from app.triage import clean, format_prompt, rules  # noqa: E402

BASE = "HuggingFaceTB/SmolLM2-135M-Instruct"
FIELDS = ["service", "size", "priority", "spam"]
test = [json.loads(l) for l in open(HERE / "data" / "test.jsonl", encoding="utf-8")]
tok = AutoTokenizer.from_pretrained(BASE)


def generator(model):
    def run(text):
        ids = tok(format_prompt(text), return_tensors="pt")
        with torch.no_grad():
            out = model.generate(**ids, max_new_tokens=48, do_sample=False, pad_token_id=tok.eos_token_id)
        reply = tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True)
        m = re.search(r"\{.*?\}", reply, re.S)
        try:
            return clean(json.loads(m.group(0))) if m else None
        except json.JSONDecodeError:
            return None
    return run


def score(name, fn):
    t, hits, exact, valid = time.time(), {f: 0 for f in FIELDS}, 0, 0
    for row in test:
        pred = fn(row["text"])
        if pred is None:
            continue
        valid += 1
        ok = {f: pred[f] == row["label"][f] for f in FIELDS}
        for f in FIELDS:
            hits[f] += ok[f]
        exact += all(ok.values())
    n = len(test)
    res = {"name": name, "valid_json": round(valid / n, 3), "exact_match": round(exact / n, 3),
           **{f: round(hits[f] / n, 3) for f in FIELDS}, "ms_per_lead": round((time.time() - t) * 1000 / n)}
    print(res, flush=True)
    return res


base = AutoModelForCausalLM.from_pretrained(BASE).eval()
results = [score("Keyword rules", rules), score("SmolLM2-135M, prompt only", generator(base))]
tuned = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(BASE), HERE / "out" / "triage-lora").merge_and_unload().eval()
results.append(score("SmolLM2-135M + LoRA fine-tune", generator(tuned)))
meta = json.loads((HERE / "out" / "train_meta.json").read_text())
(HERE / "report.json").write_text(json.dumps({"available": True, "test_examples": len(test), "train": meta, "results": results,
                                              "note": "Synthetic dataset; test set uses held-out phrasings not seen in training."}, indent=2))
print("wrote report.json")
