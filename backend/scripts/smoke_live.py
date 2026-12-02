"""End-to-end checks against a running AgentDesk deployment.
Usage: python scripts/smoke_live.py https://agentdesk-multi-agent-automation.onrender.com [webhook-token]"""
import sys
import time

import httpx

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8078").rstrip("/")
WEBHOOK = sys.argv[2] if len(sys.argv) > 2 else None
c = httpx.Client(base_url=BASE, timeout=120)
results = []
LEAD = {"name": "Smoke Test", "email": "smoke@example.com", "company": "Smoke Bakery",
        "message": "We need an online store for our bakery with about 30 products and checkout. Launching next week, budget $3k."}


def check(name, fn):
    try:
        results.append((True, name, fn() or ""))
    except AssertionError as e:
        results.append((False, name, str(e)))
    except Exception as e:
        results.append((False, name, f"{type(e).__name__}: {e}"))


tok = c.post("/api/auth/login", json={"email": "demo@agentdesk.app", "password": "demo1234"}).json().get("token")
H = {"Authorization": f"Bearer {tok}"}


def wait_done(lead_id, timeout=150):
    end = time.time() + timeout
    while time.time() < end:
        lead = c.get(f"/api/leads/{lead_id}", headers=H).json()
        if lead["status"] not in ("new", "running"):
            return lead
        time.sleep(2)
    raise AssertionError(f"lead {lead_id} still running after {timeout}s")


def health():
    h = c.get("/api/health").json()
    assert h["ok"], h
    return f"models={(h['llm'] or {}).get('available')} triage={h['triage']} last_error={h.get('llm_error')}"


def pages():
    for p in ["/", "/app.html"]:
        assert c.get(p).status_code == 200, p
    assert c.get("/").headers.get("x-content-type-options") == "nosniff"


def auth():
    assert tok, "login failed"
    assert c.get("/api/leads").status_code == 401
    assert c.post("/api/auth/login", json={"email": "demo@agentdesk.app", "password": "nope"}).status_code == 401


state = {}


def public_form_runs_agents():
    lead_id = c.post("/api/leads/public", json=LEAD).json()["id"]
    lead = wait_done(lead_id)
    state["lead"] = lead
    agents = [t["agent"] for t in lead["trace"]]
    assert lead["status"] == "awaiting_approval", lead["status"]
    assert agents[:4] == ["Triage", "Research", "Writer", "Reviewer"], agents
    assert lead["triage"]["service"] == "ecommerce", lead["triage"]
    total = lead["quote"]["total"]
    assert f"{total:,}" in lead["proposal"] or str(total) in lead["proposal"], "proposal missing the quoted total"
    return f"{lead['triage']['backend']} · ${total:,} · {len(agents)} agent steps"


def spam_stops():
    lead_id = c.post("/api/leads/public", json={**LEAD, "message": "Cheap SEO backlinks and casino guest posts, reply for crypto offers"}).json()["id"]
    lead = wait_done(lead_id)
    assert lead["status"] == "spam" and len(lead["trace"]) == 1, (lead["status"], lead["trace"])


def ssrf_blocked():
    lead_id = c.post("/api/leads/public", json={**LEAD, "website": "http://169.254.169.254/latest/meta-data"}).json()["id"]
    lead = wait_done(lead_id)
    assert "169.254" not in lead["research"] and "ami-id" not in lead["research"], lead["research"][:200]


def approve_and_follow_up():
    lid = state["lead"]["id"]
    sent = c.post(f"/api/leads/{lid}/approve", headers=H, json={})
    assert sent.status_code == 200 and sent.json()["status"] == "sent", sent.text
    assert c.post(f"/api/leads/{lid}/approve", headers=H, json={}).status_code == 409
    assert c.post("/api/automation/run?days_ahead=4", headers=H).json()["processed"] >= 1
    assert c.get(f"/api/leads/{lid}", headers=H).json()["status"] == "followed_up"
    kinds = [m["kind"] for m in c.get("/api/outbox", headers=H).json() if m["lead_id"] == lid]
    assert "proposal" in kinds and "follow_up" in kinds, kinds


def webhook():
    assert c.post("/api/hooks/lead?token=wrong", json=LEAD).status_code == 403
    if WEBHOOK:
        assert c.post(f"/api/hooks/lead?token={WEBHOOK}", json=LEAD).status_code == 200


def validation():
    assert c.post("/api/leads/public", json={**LEAD, "email": "not-an-email"}).status_code == 422
    assert c.post("/api/leads/public", json={**LEAD, "message": "short"}).status_code == 422
    assert c.get("/api/leads/999999", headers=H).status_code == 404


def mcp_http():
    assert c.post("/mcp/", json={}).status_code == 401
    hdr = {**H, "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    init = c.post("/mcp/", headers=hdr, json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                                "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1"}}})
    assert init.status_code == 200 and "AgentDesk" in init.text, init.text[:200]
    sid = init.headers.get("mcp-session-id")
    h2 = {**hdr, **({"mcp-session-id": sid} if sid else {})}
    c.post("/mcp/", headers=h2, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    tools = c.post("/mcp/", headers=h2, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    for name in ["list_leads", "run_agents", "approve_proposal", "pipeline_stats"]:
        assert name in tools.text, f"{name} missing from tools/list"
    stats = c.post("/mcp/", headers=h2, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "pipeline_stats", "arguments": {}}})
    assert "by_status" in stats.text, stats.text[:200]


def model_report():
    m = c.get("/api/model", headers=H).json()
    assert m.get("available"), "no fine-tune report deployed"
    best = max(m["results"], key=lambda r: r["exact_match"])
    return f"best exact match: {best['name']} {best['exact_match']:.0%}"


for name, fn in [("health", health), ("pages + security headers", pages), ("auth", auth),
                 ("public form -> 4 agents -> approval", public_form_runs_agents), ("spam stops at triage", spam_stops),
                 ("SSRF blocked in research tool", ssrf_blocked), ("approve -> outbox -> follow-up automation", approve_and_follow_up),
                 ("webhook token", webhook), ("input validation", validation), ("MCP over HTTP (auth, tools/list, tools/call)", mcp_http),
                 ("fine-tune report served", model_report)]:
    check(name, fn)

for ok, name, detail in results:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")
print(f"\n{sum(r[0] for r in results)}/{len(results)} passed against {BASE}")
sys.exit(0 if all(r[0] for r in results) else 1)


def routing_report():
    h = c.get("/api/health").json()["llm"] or {}
    for m, st in h.get("models", {}).items():
        print(f"      {m}: calls={st['calls']} rate_limited={st['rate_limited']} tools={st['tools']} json={st['json']} remaining_tokens={st['remaining_tokens']}")
    print(f"      cache: {h.get('cache')}")


routing_report()
