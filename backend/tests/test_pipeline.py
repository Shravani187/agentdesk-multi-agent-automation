import asyncio
import json
from datetime import timedelta

import pytest

from app import llm, service
from app.agents import review_checks
from app.catalog import quote
from app.db import now
from app.tools import safe_url
from app.triage import clean, rules

BAKERY = "We want to sell cakes online. Need an online store with about 30 products and a checkout. Launching on the 15th, urgent."


def make(msg=BAKERY, **kw):
    return service.create_lead(kw.get("name", "Mei Chen"), "mei@example.com", msg, kw.get("company", "Kettle & Crumb"))


def test_rules_triage_labels():
    assert rules(BAKERY) == {"service": "ecommerce", "size": "large", "priority": "high", "spam": False}
    assert rules("Cheap SEO backlinks and casino guest posts")["spam"] is True
    assert rules("Need a simple one page landing page for an event")["size"] == "small"
    assert rules("Build an AI chatbot for our FAQ, budget $3k")["priority"] == "high"


def test_model_output_is_sanitised():
    assert clean({"service": "rocket_ship", "size": "huge", "priority": "!!", "spam": "yes"}) == \
        {"service": "other", "size": "medium", "priority": "medium", "spam": False}


def test_quote_is_deterministic():
    q = quote("ecommerce", "large")
    assert q["total"] == 1400 + 7 * 25 and q["deposit"] == round(q["total"] * 0.4)
    assert quote("unknown")["total"] is None


def test_reviewer_guardrails():
    q = quote("landing_page", "small")
    assert review_checks("Price is $350. Reply to start.", q) == []
    issues = review_checks("We guarantee #1 ranking!", q)
    assert any("350" in i for i in issues) and any("guarantee" in i for i in issues) and any("next step" in i for i in issues)


def test_full_pipeline_without_llm_reaches_human_approval():
    lead = service.run_pipeline(make()["id"])
    assert lead["status"] == "awaiting_approval"
    assert [t["agent"] for t in lead["trace"]] == ["Triage", "Research", "Writer", "Reviewer"]
    assert "$1,575" in lead["proposal"] and lead["review"]["approved"]


def test_spam_stops_after_triage():
    lead = service.run_pipeline(make("Cheap SEO backlinks and crypto guest posts for you", name="Spam Bot")["id"])
    assert lead["status"] == "spam" and [t["agent"] for t in lead["trace"]] == ["Triage"]


def test_reviewer_sends_bad_drafts_back_to_writer(monkeypatch):
    drafts = iter(["We guarantee results!", "Total is $1,575. Reply to book a call."])
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "ask", lambda system, user, *a, **k: next(drafts) if "write short" in system else "notes")
    monkeypatch.setattr(llm, "ask_json", lambda system, user, *a, **k: {"approved": True, "issues": []} if "review" in system else
                        {"service": "ecommerce", "size": "large", "priority": "high", "spam": "false"})
    lead = service.run_pipeline(make()["id"])
    agents = [t["agent"] for t in lead["trace"]]
    assert agents == ["Triage", "Research", "Writer", "Reviewer", "Writer", "Reviewer"]
    assert lead["review"]["approved"] and lead["proposal"].startswith("Total is $1,575")


def test_llm_failure_falls_back_everywhere(monkeypatch):
    monkeypatch.setattr(llm, "configured", lambda: True)
    def boom(*a, **k):
        raise TimeoutError
    monkeypatch.setattr(llm, "ask", boom)
    monkeypatch.setattr(llm, "ask_json", boom)
    assert service.run_pipeline(make()["id"])["status"] == "awaiting_approval"


def test_approval_sends_and_follow_up_automation_fires():
    lead = service.run_pipeline(make()["id"])
    with pytest.raises(service.Conflict):
        service.approve(make()["id"])  # a brand-new lead has no proposal to send yet
    sent = service.approve(lead["id"], "Edited proposal: total $1,575. Reply to start.")
    assert sent["status"] == "sent" and service.outbox()[0]["body"].startswith("Edited proposal")
    assert service.run_due_tasks() == 0  # not due yet
    assert service.run_due_tasks(now() + timedelta(days=4)) >= 1
    assert service.get_lead(lead["id"])["status"] == "followed_up"
    assert service.outbox()[0]["kind"] == "follow_up"


def test_ssrf_guard_blocks_private_hosts():
    for bad in ["http://localhost:8000", "http://127.0.0.1", "http://169.254.169.254/latest/meta-data", "http://10.0.0.5", "file:///etc/passwd", ""]:
        assert safe_url(bad) is None


def test_api_auth_public_form_and_webhook(client, auth):
    assert client.get("/api/leads").status_code == 401
    assert client.post("/api/auth/login", json={"email": "demo@agentdesk.app", "password": "x"}).status_code == 401
    body = {"name": "Ravi K", "email": "ravi@example.com", "message": "Need a mobile app UI for our gym, about 12 screens."}
    lead_id = client.post("/api/leads/public", json=body).json()["id"]
    assert client.get(f"/api/leads/{lead_id}", headers=auth).json()["status"] == "awaiting_approval"  # agents ran in background
    assert client.post("/api/hooks/lead?token=wrong", json=body).status_code == 403
    assert client.post("/api/hooks/lead?token=demo-webhook-token", json=body).status_code == 200
    assert client.post("/api/leads/public", json={**body, "email": "not-an-email"}).status_code == 422
    assert client.post(f"/api/leads/{lead_id}/approve", headers=auth, json={}).json()["status"] == "sent"
    assert client.post(f"/api/leads/{lead_id}/approve", headers=auth, json={}).status_code == 409
    assert client.get("/api/stats", headers=auth).json()["total"] >= 2


def test_mcp_endpoint_requires_auth_and_lists_tools(client):
    assert client.post("/mcp/", json={}).status_code == 401
    from app.mcp_server import mcp
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {"list_leads", "get_lead", "create_lead", "run_agents", "approve_proposal", "pipeline_stats"} <= names
    result = asyncio.run(mcp.call_tool("create_lead", {"name": "Via MCP", "email": "mcp@example.com", "message": "Need an n8n workflow automation for our CRM"}))
    created = json.loads(result[0].text if isinstance(result, list) else result[0][0].text)
    assert created["source"] == "mcp"
