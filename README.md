# AgentDesk: multi-agent lead-to-proposal automation

**A team of AI agents triages every enquiry, works out the budget, currency and deadline in code, and drafts a quotation, a budget negotiation or clarifying questions. A reviewer checks every number and promise before you approve. Approved replies go to an Outbox (simulated in the demo), and follow-ups are scheduled automatically. Also an MCP server, so you can run it from Claude Desktop or any MCP client.**

**Live demo:** https://agentdesk-multi-agent-automation.onrender.com · **Dashboard:** https://agentdesk-multi-agent-automation.onrender.com/app.html (shared demo `demo@agentdesk.app` / `demo1234`, or create your own workspace) · **[Case study](docs/CASE-STUDY.md)** · **[Test report](docs/TEST-REPORT.md)**

![AgentDesk lead with budget, conversion and negotiation reply](docs/screens-live/02-drawer-negotiation.png)

> **Transparency:** a personal portfolio project, built with AI assistance. Demo leads are fictional, the fine-tuning dataset is synthetic, and **the demo never sends real email**: approved messages are saved to an Outbox and labelled "simulated". It's a working portfolio demo, not a production business system.

## What it does
1. **Capture.** Leads arrive from the demo contact form, a webhook (n8n, Zapier or Make, authenticated with a per-workspace header token), the dashboard, or an MCP client. Repeat submissions within 10 minutes are de-duplicated.
2. **Triage agent.** Labels the service, project scope, priority and spam. On the hosted demo this uses Groq models (rules as fallback). An LLM "spam" verdict is overridden, and flagged, when the rules see a real service and budget.
3. **Deterministic assessment (no LLM).**
   - Extracts budget and currency: ₹80,000, ₹1,50,000, Rs. 1.5 lakh, INR 150000, $5k, €2,000, £1,500.
   - Converts with dated European Central Bank rates (frankfurter.dev).
   - Compares the budget with the catalog price, checks the deadline against realistic delivery times, and decides the reply type:
     - **quotation**, when the budget and timeline fit
     - **negotiation**, when the budget is short or the deadline too tight
     - **clarification**, when the service or budget is unclear, or the conversion can't be verified
   - The client's business size is reported only if stated; otherwise "Unknown".
4. **Research agent.** Reads the client's public website with an SSRF-safe fetch tool.
5. **Writer agent.** Receives the facts as readable text (never raw data), plus any instructions you give for regeneration.
6. **Reviewer agent.** Deterministic validation rejects:
   - unverified amounts or conversions, and unauthorised percentages or discounts
   - deposits before agreement, and deposit amounts outside policy
   - promises faster than realistic, and "guaranteed" claims
   - links (no booking integration exists), placeholders, and raw data
   - clarification replies without questions

   An LLM review adds tone suggestions. Failing drafts go back to the writer (up to 2 rounds, or fewer if the same mistakes repeat). If problems remain, the lead is **blocked**: it can't be sent until an edit or regeneration passes the checks.
7. **Human in the loop.** You preview (rendered Markdown) or edit; edits are re-validated live and again on approval. Approval is atomic, so concurrent or repeated approvals send once. It writes one Outbox message and schedules one follow-up.
8. **Automation.** Follow-up interval, pause and per-lead cancel are configurable. The scheduler claims each task atomically and only follows up leads still in "Sent"; the counts it reports match the Outbox. A "demo simulation" button processes follow-ups due within N days without changing the clock.

```mermaid
flowchart LR
  F[Form / webhook / MCP] --> T[Triage + budget/deadline<br/>assessment in code]
  T -- spam --> X((stop))
  T --> R[Research<br/>SSRF-safe fetch]
  R --> W[Writer<br/>facts + your instructions]
  W --> V{Reviewer<br/>deterministic checks}
  V -- critical issues, progress --> W
  V -- unresolved --> B[Blocked: edit or regenerate]
  V -- passes --> H[You approve<br/>re-validated, sends once]
  H --> O[(Outbox: simulated)] --> S[Follow-up scheduler]
```

## Business configuration
Prices, delivery days, the deposit policy (40%, requested only after agreement), project scopes and supported currencies are in [`backend/business.json`](backend/business.json); point `BUSINESS_CONFIG` at your own file. Exchange rates come from `FX_SOURCE_URL` (ECB via frankfurter.dev), or from an owner-configured `FX_FALLBACK` JSON with an `as_of` date. With neither, conversions are reported as unverified and no converted figure is used.

## Fine-tuning results
LoRA (r=16) on `HuggingFaceTB/SmolLM2-135M-Instruct`: 2 epochs (224 steps) on 900 synthetic leads, about 85 minutes of laptop-CPU compute, final loss 0.0047. Tested on 160 leads written with phrasings held out of training. "Scope" means project size, not the client's business size.

**Original evaluation** ([`finetune/report.json`](finetune/report.json), unchanged):

| Model | Valid JSON | Exact match | Service | Scope | Priority | Spam |
|---|---|---|---|---|---|---|
| Keyword rules | 100% | 14.4% | 39.4% | 42.5% | 43.8% | 100% |
| SmolLM2-135M, prompt only | 0% | 0% | 0% | 0% | 0% | 0% |
| **SmolLM2-135M + LoRA** | **100%** | **42.5%** | **51.2%** | **91.2%** | **87.5%** | **99.4%** |

**Why the prompt-only baseline scored 0%:** the base model echoed the schema text (`"service": "landing_page|website|..."`) and was cut off at 48 new tokens, so nothing parsed. That was a format and decoding problem, not proof that it can't classify.

**Corrected evaluation** ([`finetune/report_v2.json`](finetune/report_v2.json), [`evaluate_v2.py`](finetune/evaluate_v2.py)): the same test set, with a fair few-shot chat prompt for the base model, macro precision/recall/F1, per-class metrics and confusion matrices.

| System | Valid JSON | Exact match | Service F1 | Scope F1 | Priority F1 | Spam F1 |
|---|---|---|---|---|---|---|
| Keyword rules | 100% | 14.4% | 0.27 | 0.29 | 0.27 | 1.00 |
| Base, original prompt (128 tokens) | 0.6% | 0% | 0.00 | 0.00 | 0.00 | 0.01 |
| Base, few-shot chat prompt | 88.7% | 1.3% | 0.04 | 0.14 | 0.16 | 0.47 |
| **Fine-tuned (LoRA)** | **100%** | **42.5%** | **0.38** | **0.92** | **0.87** | **0.98** |

**What this shows:**
- With a fair prompt, the base model mostly produces valid JSON, but its labels are close to random.
- Fine-tuning's real gain is classification quality.
- Service type on unseen wording (macro F1 0.38) is still weak.

**Limitations:** the data is synthetic, and these results don't predict real-world accuracy.

**Where it runs:**
- **The hosted demo does not run the fine-tuned model.** PyTorch doesn't fit Render's 512 MB free tier, so the demo uses Groq models with rules as fallback.
- **Locally:** run `python ../finetune/classify.py "your lead text"` from `backend/` (needs `requirements-ml.txt`), or set `TRIAGE_BACKEND=local`.

## Security
- **Data separation:** each owner has a workspace, and every lead, message, task and statistic is scoped to it. Other workspaces' records return 404, through both the API and MCP.
- **Shared demo:** the demo workspace masks email addresses and has webhooks disabled.
- **Webhook tokens:**
  - Per workspace, generated in the dashboard and shown once. Only a hash is stored.
  - Rotation invalidates the previous token immediately, and tokens are accepted **only in headers**.
  - The old environment-variable token is retired and no longer accepted.
- **MCP:** needs a login token, and DNS-rebinding protection is on (`PUBLIC_HOSTS` lists allowed hostnames). All tools use the same service layer, so MCP can't bypass validation, spam blocks or approval rules.
- **Headers:** CSP, X-Frame-Options, nosniff and Referrer-Policy are set, API responses use no-store, and request bodies are capped at 32 KB.
- **Input handling:** model output is escaped before rendering, and prompts mark customer text as untrusted.
- **CSRF:** auth uses Bearer tokens rather than cookies, so there's no CSRF surface.

## MCP server
Tools: `list_leads`, `get_lead`, `create_lead`, `run_agents` (`fresh`, `instructions`), `approve_proposal` (re-validated, sends once), `pipeline_stats`.
- **stdio (Claude Desktop):** `{"command": "python", "args": ["-m", "app.mcp_server"], "cwd": "<repo>/backend", "env": {"MCP_WORKSPACE_EMAIL": "you@example.com"}}`
- **HTTP:** `https://agentdesk-multi-agent-automation.onrender.com/mcp/` (streamable HTTP), with `Authorization: Bearer <login token>`
- **Protocol checks:** `python scripts/mcp_stdio_check.py` (stdio) and the MCP section of `scripts/smoke_live.py` (HTTP).

## Model routing
Groq via the single `LLM_API_KEY`:
- **Light tier:** `openai/gpt-oss-20b`, for triage, research, review and summaries.
- **Heavy tier:** `openai/gpt-oss-120b`, for writing.
- **Fallback for both:** `qwen/qwen3.8-27b`.

The router:
- Verifies JSON and tool-calling support with a probe before use.
- On HTTP 429, honours `Retry-After` / `x-ratelimit-reset-*` and pauses that model.
- Moves models that are low on quota to the back of the queue, and drops retired ones.
- Caches identical prompts per workspace. "Regenerate (fresh)" bypasses the cache.
- Trims prompts to a budget.
- Falls back to rules and templates when no model is available.

Every trace step shows the model used, cache status, fallback use and time.

## Tests
- **Backend:** `cd backend && pytest -q` runs 75 tests covering extraction, FX, pricing, validation, the agents, regeneration, lifecycle rules, concurrency, follow-up counts, webhooks, isolation, MCP over HTTP and routing.
- **Frontend:** `cd frontend && npm test`.
- **Browser end-to-end:** `node agentdesk-e2e.mjs <url>` (15 checks).
- **Live smoke:** `python scripts/smoke_live.py <url>` (20 scenario groups).

See [docs/TEST-REPORT.md](docs/TEST-REPORT.md).

## Run locally
```bash
cd backend && python -m venv .venv && .venv/Scripts/activate
pip install -r requirements.txt            # add requirements-ml.txt to use the fine-tuned model
uvicorn app.main:app --port 8078           # optional: set LLM_API_KEY=<free Groq key>
cd ../frontend && npm install && npm run dev
```

| Env var | Default | Purpose |
|---|---|---|
| `LLM_API_KEY` | *(empty)* | Groq or any OpenAI-compatible key. Without it, the agents use rule-based fallbacks. |
| `JWT_SECRET` | dev value | **Set a long random value in production** (the Render blueprint generates one) |
| `TRIAGE_BACKEND` | `auto` | `auto`, `local` (fine-tuned), `llm` or `rules` |
| `BUSINESS_CONFIG`, `FX_SOURCE_URL`, `FX_FALLBACK` | see above | Pricing and exchange-rate sources |
| `EMAIL_DELIVERY` + `SMTP_*` | `simulated` | Optional real email (never for the demo workspace). Off by default. |
| `PUBLIC_HOSTS` | Render host + localhost | Hostnames allowed for MCP over HTTP |

## Limitations
- **Free hosting:** Render's free instance sleeps when idle. Nothing runs while it sleeps; overdue follow-ups are processed when it wakes (the scheduler catches up on startup).
- **Storage:** SQLite on the free tier is wiped on every restart or redeploy, including leads, Outbox and schedules. Use `DATABASE_URL` (free Postgres) for persistence.
- **Single instance:** rate limits, the response cache and the model router's quota state are in-memory and per instance.
- **Fine-tuned model:** its training data is synthetic and it isn't deployed on the free tier.
- **Email:** real delivery is optional and untested against a real provider; the demo only simulates it.

---
Built by **Shravani Kadam**: [portfolio](https://shravani187.github.io) · [GitHub](https://github.com/Shravani187)
