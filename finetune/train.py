"""LoRA fine-tune of SmolLM2-135M-Instruct for lead triage (runs on a laptop CPU in minutes).
Loss is computed only on the assistant's JSON answer. Usage (from backend/): python ../finetune/train.py"""
import json
import random
import sys
import time
from pathlib import Path

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.triage import format_prompt  # noqa: E402  same prompt at train and inference time

BASE = "HuggingFaceTB/SmolLM2-135M-Instruct"
HERE = Path(__file__).parent
EPOCHS, BATCH, LR, MAXLEN = 1, 8, 3e-4, 256  # loss plateaus within one epoch on CPU
torch.manual_seed(0)
random.seed(0)
torch.set_num_threads(max(1, torch.get_num_threads()))

tok = AutoTokenizer.from_pretrained(BASE)
tok.pad_token = tok.eos_token
model = get_peft_model(AutoModelForCausalLM.from_pretrained(BASE),
                       LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules=["q_proj", "k_proj", "v_proj", "o_proj"], task_type="CAUSAL_LM"))
model.print_trainable_parameters()


def encode(row):
    prompt = tok(format_prompt(row["text"]))["input_ids"]
    answer = tok(json.dumps(row["label"]) + "<|im_end|>")["input_ids"]
    ids = (prompt + answer)[:MAXLEN]
    return ids, ([-100] * len(prompt) + answer)[:MAXLEN]


rows = [json.loads(l) for l in open(HERE / "data" / "train.jsonl", encoding="utf-8")]
data = [encode(r) for r in rows]
opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=LR)
steps = EPOCHS * (len(data) // BATCH)
sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: 1 - s / steps)
model.train()
t0, step = time.time(), 0
for epoch in range(EPOCHS):
    random.shuffle(data)
    for i in range(0, len(data) - BATCH + 1, BATCH):
        batch = data[i:i + BATCH]
        n = max(len(x) for x, _ in batch)
        ids = torch.tensor([x + [tok.pad_token_id] * (n - len(x)) for x, _ in batch])
        labels = torch.tensor([y + [-100] * (n - len(y)) for _, y in batch])
        mask = torch.tensor([[1] * len(x) + [0] * (n - len(x)) for x, _ in batch])
        loss = model(input_ids=ids, attention_mask=mask, labels=labels).loss
        loss.backward()
        opt.step(), sched.step(), opt.zero_grad()
        step += 1
        if step % 20 == 0:
            print(f"epoch {epoch + 1} step {step}/{steps} loss {loss.item():.4f} ({time.time() - t0:.0f}s)", flush=True)
        if step % 40 == 0:  # checkpoint so an interrupted run still leaves a usable adapter
            model.save_pretrained(HERE / "out" / "triage-lora")

out = HERE / "out" / "triage-lora"
model.save_pretrained(out)
(HERE / "out" / "train_meta.json").write_text(json.dumps({"base": BASE, "examples": len(rows), "epochs": EPOCHS, "batch": BATCH, "lr": LR,
                                                          "lora_r": 16, "final_loss": round(loss.item(), 4), "seconds": round(time.time() - t0)}))
print("saved", out)
