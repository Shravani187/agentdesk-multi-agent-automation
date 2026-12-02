# AgentDesk: multi-agent lead-to-proposal automation

**A team of AI agents triages every enquiry, researches the client, drafts a priced proposal and reviews it against guardrails. You approve with one click, it sends, and it follows up automatically. Also an MCP server, so you can run it from Claude Desktop or any MCP client.**

**Live demo:** https://agentdesk-multi-agent-automation.onrender.com · **Dashboard:** https://agentdesk-multi-agent-automation.onrender.com/app.html (`demo@agentdesk.app` / `demo1234`) · **[Demo video](docs/agentdesk-demo.mp4)** · **[Case study](docs/CASE-STUDY.md)**

![AgentDesk dashboard with the animated agent graph](docs/screens/02-lead-detail.png)

> **Transparency:** a personal portfolio project, built with AI assistance. Leads in the demo are fictional, the fine-tuning dataset is synthetic, and the demo never sends real email: messages go to an outbox you can read.

## What it does
1. **Capture.** Leads arrive from the contact form, a webhook (n8n, Zapier, Make or Tally), the dashboard, or an MCP client.
2. **Triage agent.** A **LoRA fine-tuned SmolLM2-135M** model labels the service, size, priority and spam. A hosted LLM is the next fallback, then keyword rules.
3. **Research agent.** Reads the client's public website with an SSRF-safe fetch tool and checks catalog fit.
4. **Writer agent.** Drafts a short proposal. Prices come from a **deterministic quote tool**, not from the model.
5. **Reviewer agent.** Applies guardrails: exact price stated, no over-promising, under 300 words, clear next step. It can also ask an LLM to judge tone. Rejected drafts go back to the writer, for up to 2 rounds.
6. **Human in the loop.** You edit and approve. AgentDesk "sends" the proposal to the outbox and **schedules a follow-up**, which a background scheduler sends if the lead doesn't move on.

```mermaid
flowchart LR
  F[Form / webhook / MCP] --> T[Triage agent<br/>fine-tuned SmolLM2]
  T -- spam --> X((stop))
  T --> R[Research agent<br/>fetch_site tool]
  R --> W[Writer agent<br/>quote tool]
  W --> V{Reviewer agent<br/>guardrails}
  V -- changes needed --> W
  V -- ok --> H[You approve]
  H --> O[(Outbox)] --> S[Scheduler: follow-up after 3 days]
```

## Fine-tuning results
LoRA (r=16) on `HuggingFaceTB/SmolLM2-135M-Instruct`, trained for 2 epochs on 900 synthetic leads (about 85 minutes of laptop-CPU compute, final loss 0.0047). The test set uses **phrasings held out of training**, for example "a way for customers to buy our candles on the internet" with no "shop" or "store" keyword.

Results on 160 unseen test leads ([`finetune/report.json`](finetune/report.json)):

| Model | Valid JSON | Exact match (all 4 labels) | Service | Size | Priority | Spam | ms per lead |
|---|---|---|---|---|---|---|---|
| Keyword rules | 100% | 14.4% | 39.4% | 42.5% | 43.8% | 100% | ~0 |
| SmolLM2-135M, prompt only | 0% | 0% | 0% | 0% | 0% | 0% | 6,051 |
| **SmolLM2-135M + LoRA** | **100%** | **42.5%** | **51.2%** | **91.2%** | **87.5%** | **99.4%** | 2,409 |

**What this shows:**
- The base model never produced parseable JSON with this prompt. Fine-tuning taught it the output format, 100% of the time.
- It roughly tripled exact-match accuracy over the rules.
- Size and priority generalise well to new phrasings.
- Service type on unseen wording (51%) is the weak spot. More varied training data, or a larger base model, would be the next step.
- The hosted demo uses an LLM or the rules for triage, because PyTorch doesn't fit Render's 512 MB free tier. The fine-tuned model runs locally, or with `WITH_ML=1` on a bigger host.

Reproduce it: `python finetune/make_data.py`, then `python ../finetune/train.py` and `python ../finetune/evaluate.py` from `backend/` (needs `requirements-ml.txt`).

## MCP server
Tools: `list_leads`, `get_lead`, `create_lead`, `run_agents`, `approve_proposal`, `pipeline_stats`. Resource: `agentdesk://catalog`.
- **stdio (Claude Desktop):** `{"command": "python", "args": ["-m", "app.mcp_server"], "cwd": "<repo>/backend"}`
- **HTTP:** `https://agentdesk-multi-agent-automation.onrender.com/mcp/` (streamable HTTP), with header `Authorization: Bearer <login token>`

## Tech stack
| Layer | Tools |
|---|---|
| Agents | LangGraph (state graph with a review loop), LangChain OpenAI-compatible client (Groq free tier by default), tool functions with guardrails |
| Fine-tuning | PyTorch, Hugging Face Transformers, PEFT (LoRA), a synthetic data generator, and an evaluation script against the base model and the rules |
| Integration | Model Context Protocol (official Python SDK, stdio and streamable HTTP) and an inbound webhook |
| Backend | FastAPI, SQLAlchemy (SQLite, or Postgres via `DATABASE_URL`), JWT auth, a background scheduler and rate limiting |
| Frontend | Vanilla JS, Sass, Vite and GSAP (Flip-animated Kanban, an animated SVG agent graph, scroll reveals) |
| Quality | 12 pytest tests (agents, review loop, LLM-failure fallbacks, automation, SSRF guard, API, MCP), Vitest and GitHub Actions |

## Run locally
```bash
cd backend && python -m venv .venv && .venv/Scripts/activate
pip install -r requirements.txt            # add requirements-ml.txt to use the fine-tuned model
uvicorn app.main:app --port 8078           # optional: set LLM_API_KEY=<free Groq key>
cd ../frontend && npm install && npm run dev
```
Tests: `cd backend && pytest -q` and `cd frontend && npm test`.

| Env var | Default | Purpose |
|---|---|---|
| `LLM_API_KEY` | *(empty)* | Groq or any OpenAI-compatible key. Without it, the agents use their rule-based fallbacks. |
| `TRIAGE_BACKEND` | `auto` | `auto`, `local` (fine-tuned), `llm` or `rules` |
| `WEBHOOK_TOKEN`, `JWT_SECRET`, `OWNER_EMAIL`, `OWNER_PASSWORD` | demo values | **Change these in production** |
| `FOLLOW_UP_DAYS` | `3` | Days before the automatic follow-up |

## Deploy (free)
- **Render:** `render.yaml` blueprint. The hosted demo runs triage with the LLM or rules, because the 512 MB free tier is too small for PyTorch.
- **Hugging Face Spaces (Docker):** build with `--build-arg WITH_ML=1` to run the fine-tuned model in production.

## Limitations
- The demo is a single-tenant workspace shared by visitors. Real use needs per-user accounts and real email (SMTP or Gmail API) behind the approval step.
- The fine-tuning data is synthetic. A real deployment would fine-tune on the owner's labelled history.

---
Built by **Shravani Kadam**: [portfolio](https://shravani187.github.io) · [GitHub](https://github.com/Shravani187)
