"""Interactive local demo of the fine-tuned triage model (LoRA on SmolLM2-135M). Runs on CPU; not used by the hosted demo.
Usage (from backend/, with requirements-ml.txt installed):  python ../finetune/classify.py "We need an online store for 30 products, launching next week"
Without an argument it reads leads from stdin, one per line."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
os.environ.setdefault("TRIAGE_BACKEND", "local")
from app.triage import _local_model, local  # noqa: E402

if not _local_model():
    sys.exit("Adapter or PyTorch not found: install backend/requirements-ml.txt and keep finetune/out/triage-lora.")
print("Model: HuggingFaceTB/SmolLM2-135M-Instruct + LoRA adapter (finetune/out/triage-lora), running locally on CPU")
for text in (sys.argv[1:] or (line.strip() for line in sys.stdin)):
    if text:
        t = time.time()
        print(f"{local(text)}  ({(time.time() - t) * 1000:.0f} ms)  <- {text[:70]}")
