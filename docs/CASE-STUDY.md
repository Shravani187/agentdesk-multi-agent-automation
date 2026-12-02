# Case study: AgentDesk, multi-agent lead-to-proposal automation

**Role:** solo full-stack and AI developer (personal portfolio project, built with AI assistance) · **Timeline:** Dec 2026 · **Stack:** FastAPI, LangGraph, MCP Python SDK, PyTorch, Transformers, PEFT, SQLAlchemy, Vite, Sass, GSAP

> Self-initiated project. The demo leads are fictional, the fine-tuning data is synthetic, and the demo never sends real email. Numbers below come from automated tests and a held-out evaluation on synthetic data.

## 1. Problem
Freelancers and small agencies lose deals in the gap between an enquiry and a reply. Every lead needs the same steps:
1. Is this real or spam?
2. What do they need?
3. Who are they?
4. What would it cost?
5. Write it up nicely, and remember to follow up.

One general-purpose chatbot doesn't fit. The steps need different tools, prices must be exact, and nothing should go out without a human checking it.

**Goal:** a pipeline of specialised agents that does the busywork in seconds, with a human approving every proposal and automation handling the follow-up.

## 2. Solution
- **Triage agent.** Labels the service, size, priority and spam. It runs a LoRA fine-tuned SmolLM2-135M model locally, falls back to a hosted LLM, then to rules.
- **Research agent.** Reads the client's public website with a `fetch_site` tool that blocks private and internal addresses (SSRF), then summarises fit against the service catalog.
- **Writer agent.** Drafts the proposal. Prices come from a deterministic `quote` tool, and the model only writes the words.
- **Reviewer agent.** Applies code-level guardrails: the exact price must appear, no "guaranteed" or "unlimited revisions", under 300 words, and a clear next step. It can also ask an LLM to judge tone. A failing draft goes back to the writer, for up to 2 rounds.
- **Human in the loop.** The owner edits and approves in the dashboard. Approval writes the email to the outbox and schedules a follow-up.
- **Automation.** A background scheduler sends follow-ups after 3 days if nothing has changed. An inbound webhook accepts leads from n8n, Zapier, Make or form tools.
- **MCP server.** The same operations are exposed as MCP tools over stdio (for Claude Desktop) and streamable HTTP (behind the login token). Another AI agent can run the pipeline: "approve lead 7".

## 3. Key decisions
| Decision | Why |
|---|---|
| Separate agents in a LangGraph state graph, with a review loop | Each step has its own tools, prompt and fallback. The loop gives self-correction without endless retries. |
| A deterministic quote tool | A model must never invent prices. The reviewer verifies the exact total appears. |
| Fine-tuning a 135M model for triage | Triage runs on every lead. A tiny local model is free, private and fast, while the bigger LLM is kept for writing. |
| Synthetic data with held-out phrasings | There's no real labelled history for a portfolio demo. Holding out whole phrasings tests generalisation rather than memorisation. |
| Fallbacks for every agent | The pipeline still reaches human approval with no API key, and the tests verify it. |
| An MCP server on top of a shared service layer | REST, MCP and the scheduler all call the same functions, so behaviour is identical everywhere. |
| An SSRF guard on the research tool | Lead-supplied URLs are untrusted. Only public http(s) hosts are fetched, with redirects disabled. |

## 4. Fine-tuning
- **Data:** 900 training and 160 test examples, generated from templates (`finetune/make_data.py`). The test set uses phrasings never seen in training.
- **Training:** LoRA (r=16, alpha 32) on the attention projections, loss on the answer tokens only, 2 epochs, run on a laptop CPU (`finetune/train.py`).
- **Evaluation:** `finetune/evaluate.py` compares keyword rules, the base model prompted zero-shot, and the fine-tuned model. Results are on the dashboard's Model page and in the README.

## 5. Testing
12 pytest tests cover:
- rule triage
- sanitising model output
- deterministic quotes
- reviewer guardrails
- the full no-key pipeline
- spam short-circuiting
- the reviewer-to-writer revision loop
- LLM-failure fallbacks
- approval, outbox and follow-up automation
- the SSRF guard
- the REST API (auth, public form, webhook token, validation)
- MCP auth and tools

Vitest covers the safe renderer, and GitHub Actions runs everything on every push.

## 6. What I'd do next
- Real email through the Gmail API or SMTP behind the approval step, plus reply detection to stop follow-ups.
- Fine-tune on a real owner's labelled history and track drift.
- Multi-user workspaces and audit logs for every agent decision.
