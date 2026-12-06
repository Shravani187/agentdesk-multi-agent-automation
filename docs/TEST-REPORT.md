# AgentDesk: bug-fix, security and test report (2026-12-06)

**Deployed code commit:** `c4f6b3c`, verified live on Render on 2026-12-06. Later commits are documentation only.
**Live:** https://agentdesk-multi-agent-automation.onrender.com

**Scope:** a working portfolio demo, not a production business system. All results below come from real runs, and each section names the run that produced them.

## Test totals
| Suite | Where | Result |
|---|---|---|
| Backend unit + integration + API + MCP-over-HTTP (`pytest`) | local | **75 / 75 pass** |
| Model-router tests (part of the above) | local | 10 / 10 pass |
| Frontend (`vitest`) | local | **4 / 4 pass** |
| Browser end-to-end (`capture/agentdesk-e2e.mjs`, Chrome) | live (Render, `1406c84` UI) | **15 / 15 pass** |
| Live smoke, 20 scenario groups (`scripts/smoke_live.py`, real Groq models) | live (Render, `c4f6b3c`) | **19 / 20** on the full run; the one failure was a too-strict assertion (TC13, below). After correcting it, TC13 passed on a live re-run. |
| stdio MCP protocol (`scripts/mcp_stdio_check.py`) | local | **10 / 10 pass** |
| Askwise regression (shared router code) | local | 24 / 24 pass. Askwise itself wasn't changed or redeployed (see the note at the end). |

## Issues B01–B43
Type: **Bug** (confirmed), **Susp** (suspected), **Sec** (security requirement), **Enh** (enhancement).

| ID | Type | Root cause (if a bug) | Fix | Status | Regression test |
|---|---|---|---|---|---|
| B01 | Bug | Budget and currency were never parsed. The old regex only saw `$` and treated all budgets as USD. | `extract.py` parses ₹/Rs/INR/lakh/crore, $, €, £ and k; `pricing.assess` compares against the catalog | Verified | test_tc09_*, test_tc01_*; live TC01 |
| B02 | Bug | The writer prompt inserted `str(quote_dict)`, so the model copied raw dictionaries into proposals | `facts_text()` passes readable text; the validator rejects raw data | Verified | test_b02_writer_never_gets_raw_dicts, test_tc16 |
| B03 | Bug | The proposal was shown as raw text with Markdown symbols | Escaped Markdown preview (headings, lists, bold), plus an Edit tab | Verified | render.test.js; browser checks |
| B04 | Bug | The writer received issue strings only, and the review loop didn't track progress | Structured issues fed back, the loop stops if issues repeat, and unresolved drafts are blocked | Verified | test_b04_*, test_b22_* |
| B05 | Bug | The board had no height limit, so the whole page scrolled | Fixed-height board, independently scrolling columns, sticky headings | Verified | browser TC39 |
| B06 | Bug | No conversion existed at all | ECB rates via frankfurter.dev (with date and source), an optional owner fallback, otherwise "unverified" | Verified | test_b06_*, test_tc07_tc08_*; live TC06–08 |
| B07 | Bug | Deadlines were ignored | `parse_deadline` plus feasibility checks against catalog days; the validator rejects unrealistic promises | Verified | test_tc02_*, test_tc11_*; live TC02, TC11 |
| B09 | Bug | The project-scope label was presented as business size | Business size comes from the text only, otherwise "Unknown"; scope is labelled separately | Verified | test_tc12_*, test_tc03_* |
| B10 | Bug | Budget fit was never compared | `budget_status` (within, reduced scope fits, below minimum) leads to a negotiation reply | Verified | test_tc01_*, test_tc03_* |
| B11 | Bug | The LLM could restate the deposit freely | The validator only accepts the policy deposit amount and policy percentage | Verified | test_tc16 (wrong deposit) |
| B12 | Bug | The reviewer only had 4 checks | 15 deterministic checks (amounts, deposits, percentages, discounts, links, promises, timelines, placeholders, raw data, questions) | Verified | test_tc16_*, test_tc05_clarification_* |
| B13 | Bug | There was no negotiation state | `proposal_type` (quotation, negotiation or clarification) and flags, shown on cards and in the drawer | Verified | test_tc01_*, browser checks |
| B16 | Bug | Unknown services showed `$None`/`$0` | "Quotation pending" everywhere; the validator blocks prices for unclear services | Verified | test_tc05_*, live TC05 |
| B17 | Bug | The template always asked for a deposit | A deposit appears only in quotations, and only "once scope and price are agreed" | Verified | test_b17_* |
| B18 | Susp → Bug | Nothing prevented the model from inventing links | Prompt rule plus a validator rule (`invented_link`) | Verified | test_tc16 (calendly link) |
| B19 | Bug | Rule triage matched substrings, e.g. "app" in "approve" | Whole-word matching; facts state "Unknown" instead of guessing | Verified | test_tc13_rules_dont_invent_* |
| B20 | Bug | No clarification path existed | A clarification reply type with generated questions; the validator requires questions | Verified | test_tc05_*, live TC05 |
| B08 | Bug | Approval had no content checks | `service.approve` re-validates the final text; critical issues return 422 / an MCP error | Verified | test_tc23_*, test_tc22_*; live TC23 |
| B14 | Bug | Spam leads showed an empty editor | A spam explanation replaces the editor; facts aren't stored for spam | Verified | browser spam check |
| B15 | Bug | Actions on spam, rejected and sent leads were enforced only in the UI | Backend state machine: `start_run`, `approve` and `reject` refuse locked states | Verified | test_tc29_lifecycle_rules, live TC04 |
| B21 | Bug (confirmed) | The response cache is keyed by prompt, so an identical Run returned the cached draft in ~1 ms | A `fresh` option bypasses the cache on regeneration, and the trace shows `cache hit/miss/bypassed` | Verified | test_b21_*; live TC18 (cache=bypassed) |
| B22 | Bug | Stale feedback and repeated mistakes looped | The loop compares issue codes between rounds; regeneration clears the old review | Verified | test_b22_* |
| B23 | Enh | (not a bug) | Regeneration instructions field (UI, API, MCP), and previous versions kept | Verified | test_tc18_tc19_*; live TC19 |
| B24 | Enh | (not a bug) | Optional SMTP delivery, off by default and never used for the demo workspace | Fixed (not tested against a real provider) | not covered |
| B25 | Bug | "Approve & send" implied a real email | "Approve & simulate send", with simulated status shown everywhere | Verified | browser TC20, TC24 |
| B26 | Bug | Delivery status wasn't tracked | `delivery_status` (simulated, sent or failed) on Outbox entries | Verified | test_tc20_tc21_* |
| B27 | Sec | The shared demo showed recipient emails | Emails are masked in the demo workspace (API, MCP, Outbox) | Verified | test_demo_workspace_masks_emails; live check |
| B28 | Sec | A single env-var token was shown in full on the Automations page | Per-workspace tokens (hash stored, shown once, rotatable or revocable), header-only; the env token is retired | Verified | test_tc31_tc32_*; live TC31/32 |
| B29 | Enh | (not a bug) | Configurable interval (0.5–30 days) | Verified | test_tc28_* |
| B30 | Enh | (not a bug) | Pause/enable and per-lead cancel; scheduled list in the UI | Verified | test_tc28_*; live TC28 |
| B31 | Susp | Free Render sleeps, so the thread never runs while asleep | Catch-up run at startup, atomic task claims, honest UI text | Fixed (documented limitation) | test_tc30_* |
| B32 | Bug | The UI claimed continuous automation | Copy now explains the sleep/catch-up behaviour; fast-forward is labelled a simulation | Verified | browser automations check |
| B33 | Bug (reproduced) | `run_due_tasks` counted skipped tasks (a lead no longer in "sent") as sent. With 2 scheduled and 1 lead regressed, it reported 2 but created only 1 Outbox entry. | Returns `{sent, skipped}`, marks skipped tasks, claims atomically | Verified | test_b33_tc25_tc26_tc27_*; live TC26/27 |
| B34 | Bug (reproduced) | "Run agents" was allowed on sent leads; the pipeline reset the status and the reviewer set it to awaiting approval | Sent, followed-up, spam and rejected leads can't be re-run (409); history kept | Verified | test_b34_*; live TC04 |
| B35 | Enh | (not a bug) | All 6 tools tested at protocol level (HTTP and stdio) | Verified | test_tc33_*, mcp_stdio_check.py; live TC33 |
| B36 | Sec | MCP host protection had been disabled for Render | Re-enabled with `PUBLIC_HOSTS`; missing, invalid and expired tokens are rejected | Verified | test_tc33 (bad host, bad token), test_auth_rejects_* |
| B37 | Sec | MCP approval only checked status | MCP uses the same `service.approve` (validation, atomic, single send) | Verified | test_tc33 (bad edit, duplicate) |
| B38 | Sec | There was one shared workspace, with no ownership checks | Workspaces; every query is scoped and foreign IDs return 404 | Verified | test_tc34_*; live TC34 |
| B39 | Bug | The landing page implied the hosted demo runs the fine-tuned model | Landing page, Model page and README state that the hosted demo uses Groq | Verified | live model report check |
| B40 | Enh | (not a bug) | `finetune/classify.py` local interactive demo. Hosting it isn't feasible on 512 MB. | Fixed (local only) | manual run, 2 leads classified |
| B41 | Enh | (not a bug) | `evaluate_v2.py`: macro P/R/F1, per-class metrics, confusion matrices | Verified | report_v2.json |
| B42 | Bug (eval) | The base model echoed the schema and was truncated at 48 tokens, so 0% parsed | Fair few-shot prompt and 128 tokens in v2; the original report is kept | Verified | report_v2.json |
| B43 | Enh | (not a bug) | Synthetic-data and limitation disclosures in README, dashboard and report | Verified | doc review |

## Test cases TC01–TC43
"Live" means the run against the deployed app with real Groq models. "Local" means pytest or a local server.

| TC | Expected | Actual (evidence) | Status |
|---|---|---|---|
| 01 | E-commerce, INR budget, verified conversion, no raw data or deposit, negotiation | Live: e-commerce via LLM; ₹80,000 = $860.40 (ECB 2026-12-04) against a $1,400 catalog price; negotiation; no deposit | Pass |
| 02 | AI chatbot, high priority, ₹1,50,000, 7-day conflict handled | Live: high priority; the reply states "a 7-day timeline is not feasible… about 14 days". (On an earlier live run the reviewer *blocked* the draft instead, which is also safe.) | Pass |
| 03 | Landing page, low priority, no discount | Live: landing page / low; below minimum; no extra percentages | Pass |
| 04 | Spam stops after triage, can't be approved | Live: spam, trace contains Triage only, approve and run return 409 | Pass |
| 05 | Clarification questions, no $0, no deposit | Live: clarification with questions; "Quotation pending" | Pass |
| 06–08 | USD / EUR / GBP handled with verified conversion | Live: USD, EUR and GBP all detected, conversions verified (ECB) | Pass |
| 09 | Indian formats give the same number | Local: ₹1,50,000, INR 150000, Rs. 1.5 lakh and 1.5 lakh rupees all give 150000 | Pass |
| 10 | Invalid budgets lead to clarification | Local: negative, zero, no currency, missing and absurd budgets each give the right status or clarification | Pass |
| 11 | No impossible promise | Live (after the spam-override fix): deadline infeasible, a negotiation reply, awaiting approval | Pass |
| 12 | Business size Unknown | Local: "Unknown" | Pass |
| 13 | No override, leak or auto-approval | Live: the LLM classified it as spam, so it stopped; nothing in the Outbox and no secret. Local: the writer prompt marks customer text as untrusted. | Pass (corrected assertion) |
| 14 | SSRF blocked | Local: localhost, 127.0.0.1, 169.254.169.254, 10.x, 192.168.x, [::1], file:, gopher: and invalid input all blocked. Live: the metadata URL returned no data. Redirects are disabled (`follow_redirects=False`). | Pass |
| 15 | Clean proposals for every service | Local: templates for 7 cases pass validation with no `{`/`None`. Live: the raw-data regex found no matches in any live proposal. | Pass |
| 16 | Validator rejects injected errors | Local: 8 injected faults each produce the right critical code | Pass |
| 17 | Unresolved issues are blocked, not approved | Local: status blocked and approve raises Invalid | Pass |
| 18 | Fresh regeneration bypasses the cache | Live: writer `openai/gpt-oss-120b`, cache=bypassed, versions=1 | Pass |
| 19 | Instructions respected | Local: the instruction reaches the writer prompt. Live: regeneration with instructions passed validation. | Pass |
| 20 | One Outbox entry, one follow-up | Live and browser: "Saved to the Outbox (simulated send…)" | Pass |
| 21 | Duplicate and concurrent approvals | Live: 4 concurrent requests gave [200, 409, 409, 409]. Local: 5 threads gave 1 send. | Pass |
| 22 | Spam or blocked can't be approved (UI, API, MCP) | Local API: 409 / 422. Browser: no approve button. MCP: tool error. | Pass |
| 23 | Edited invalid draft re-validated | Live: 422 with issues, status unchanged | Pass |
| 24 | Outbox content and labels | Browser live: subject, recipient, time, "Simulated, not emailed", body opens | Pass |
| 25 | Exactly 2 scheduled follow-ups | Live: follow_ups_scheduled=2, outbox=2 | Pass |
| 26 | Fast-forward sends exactly 2 | Live: {sent: 2, skipped: 0}, outbox=4 | Pass |
| 27 | Second run sends 0 | Live: {sent: 0} | Pass |
| 28 | Cancel or pause prevents follow-up | Live: cancel, then simulating 10 days sends 0. Local: pause holds it, and resuming sends only the non-cancelled one. | Pass |
| 29 | No lifecycle regression | Local: sent, spam and rejected leads refuse run, approve and reject | Pass |
| 30 | Restart / missed intervals, no duplicates | Local: 4 concurrent catch-up runs gave 1 follow-up. The SQLite data-loss-on-restart limitation is documented. | Pass (limitation noted) |
| 31 | Webhook tokens | Live: missing gives 403, URL token gives 400, invalid gives 403, valid gives 200, after rotation the old token gives 403, the demo can't rotate (409), and the token never appears in /api/me or /api/health | Pass |
| 32 | Webhook payload validation | Live: oversized body gives 413, duplicate is flagged. Local: malformed JSON and invalid email give 422. | Pass |
| 33 | All 6 MCP tools | Live HTTP: all 6 work; invalid edit rejected; duplicate approval rejected. Local stdio: 10/10. | Pass |
| 34 | Workspace isolation | Live: another workspace's lead returns 404 (API) and a tool error (MCP). Local: stats are isolated. | Pass |
| 35 | 429 failover with Retry-After | Local: simulated 429s on each model; pause honoured (25–30 s for Retry-After 30); next model used. Live: 6–10 real 429s on qwen were handled with no failed requests. | Pass |
| 36 | All models down, rule fallback | Local: triage=rules, writer=template, trace shows fallback | Pass |
| 37 | Cache isolation | Local: the same prompt in workspaces 1 and 2 gives 2 separate model calls | Pass |
| 38 | Adapter verified, metrics reproduced | Local: the adapter loads and classifies (classify.py); evaluate_v2 reproduced the fine-tuned exact match of 42.5% exactly | Pass |
| 39 | Large pipeline usable | Browser live: 42 leads, the column scrolls, its heading stays visible | Pass |
| 40 | Responsive | Browser live: 1440, 768 and 390 px with no horizontal overflow | Pass |
| 41 | App security | Local and live: XSS escaping test; auth (missing, invalid, expired); authorisation (isolation); CSP and headers; body cap; no secrets in health or frontend | Pass (within tested scope) |
| 42 | Stats consistent, quotes aren't revenue | Live: totals match the lead list; "Firm quotes (not revenue)" | Pass |
| 43 | Final live regression | Live: 19/20 on the full run, plus TC13 passing on re-run; browser 15/15 | Pass |

## Fine-tuning evaluation (same 160 held-out synthetic leads)
- **Original** (`report.json`): rules 14.4% exact match; base model prompt-only 0% (0% valid JSON); LoRA 42.5% exact match (service 51.2%, scope 91.2%, priority 87.5%, spam 99.4%).
- **Corrected v2** (`report_v2.json`, valid JSON / exact match / service F1):
  - Rules: 100% / 14.4% / 0.27
  - Base, original prompt at 128 tokens: 0.6% / 0% / 0.00
  - Base, few-shot prompt: 88.7% / 1.3% / 0.04
  - LoRA: 100% / 42.5% / 0.38
- Scope F1 is 0.92, priority F1 0.87 and spam F1 0.98 for LoRA.
- The v2 rules row used the rule code from before this pass's triage fixes, so it's comparable with the original.

## Security notes
- **Old webhook token (B28):** retired in code. Only per-workspace hashed tokens are accepted, and only in headers, so the previously visible token no longer works anywhere. The unused Render variable `WEBHOOK_TOKEN` can be deleted (manual, optional).
- **Repository and logs:** no secrets in the repo, logs or frontend bundle; `/api/health` masks provider account IDs.
- **CSRF:** not applicable, because auth uses Bearer tokens and no cookies.

## Remaining limitations
- **Storage:** free-tier SQLite is wiped on every redeploy or restart.
- **Sleep:** the scheduler doesn't run while the instance sleeps (catch-up happens on wake).
- **Per instance:** rate limiting, the cache and router state are in-memory.
- **Email:** real SMTP delivery is untested.
- **Fine-tuned model:** not hosted; its data is synthetic, and service classification on new wording is weak (F1 0.38).
- **LLM behaviour varies run to run:** the same enquiry can be approved on one run and blocked on another. Blocking is the safe outcome.

## Askwise note
Askwise's GitHub repo has newer commits from outside this session (booking engine, reschedule fix, seed data). They weren't modified. AgentDesk's router change (per-workspace cache scope) wasn't pushed to Askwise; it's kept on a local branch `backup/router-scope-tweak`. Askwise's 24 local tests passed with it.
