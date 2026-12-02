"""Multi-agent lead-to-proposal pipeline (LangGraph).

triage --spam--> END
   \-> research -> writer -> reviewer --needs changes (max N rounds)--> writer
                                       \-> approved: wait for a human to approve and send
Each agent records a trace entry (agent, summary, ms) that the dashboard animates.
Every agent has a deterministic fallback, so the pipeline completes even without an LLM key.
"""
import re
import time
from typing import TypedDict

from langgraph.graph import END, StateGraph

from . import llm, triage
from .catalog import describe, quote
from .config import settings
from .db import Lead, SessionLocal
from .tools import fetch_site


class S(TypedDict, total=False):
    lead_id: int
    text: str
    website: str
    name: str
    company: str
    triage: dict
    research: str
    quote: dict
    proposal: str
    review: dict
    rounds: int


def _save(lead_id: int, agent: str, summary: str, started: float, **fields):
    """Persist each agent's output as soon as it finishes, so the dashboard can show progress live."""
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        for k, v in fields.items():
            setattr(lead, k, v)
        lead.trace = [*lead.trace, {"agent": agent, "summary": summary, "ms": int((time.time() - started) * 1000)}]
        db.commit()


def triage_agent(s: S) -> S:
    t = time.time()
    labels, backend = triage.classify(s["text"])
    q = quote(labels["service"], labels["size"])
    summary = "Spam: stopped here." if labels["spam"] else f"{q['name']} · {labels['size']} · {labels['priority']} priority (via {backend})"
    _save(s["lead_id"], "Triage", summary, t, triage=labels | {"backend": backend}, quote=q, status="spam" if labels["spam"] else "running")
    return {"triage": labels, "quote": q, "rounds": 0}


def research_agent(s: S) -> S:
    t = time.time()
    site = fetch_site(s["website"]) if s.get("website") else "No website given."
    notes = f"Service fit: {describe(s['triage']['service'])}\nWebsite: {site}"
    if llm.configured():
        try:
            notes = llm.ask(llm.prompt("research"), f"Lead message:\n{s['text']}\n\nWebsite findings:\n{site}\n\nCatalog fit:\n{describe(s['triage']['service'])}")
        except Exception:
            pass
    _save(s["lead_id"], "Research", "Checked the website and catalog fit" if "Title:" in site else "Checked catalog fit (no website data)", t, research=notes)
    return {"research": notes}


def _template(s: S) -> str:
    q, first = s["quote"], s["name"].split()[0] if s["name"] else "there"
    price = (f"Based on what you've shared, the estimate is ${q['total']:,} ({q['name']}, about {q['days']} days), "
             f"with a {round(q['deposit'] / q['total'] * 100)}% deposit (${q['deposit']:,}) to start.") if q.get("total") else \
            "Your project is outside my standard packages, so I'd suggest a short paid discovery call to scope it properly."
    return (f"Hi {first},\n\nThanks for reaching out about your project{' at ' + s['company'] if s.get('company') else ''}. "
            f"Here's how I'd approach it:\n\n- Discovery: confirm goals, audience and must-have features\n- Design: wireframes, then high-fidelity screens for your review\n"
            f"- Build and launch: develop, test on mobile and desktop, and hand over with a short walkthrough\n\n{price}\n\n"
            "If this sounds good, reply to this email and I'll send a short agreement and a kickoff call link.\n\nBest regards,\nShravani")


def writer_agent(s: S) -> S:
    t = time.time()
    feedback = "\n".join(s.get("review", {}).get("issues", []))
    draft = _template(s)
    if llm.configured():
        try:
            draft = llm.ask(llm.prompt("writer", quote=s["quote"], feedback=feedback or "none"),
                            f"Lead from {s['name']} ({s.get('company') or 'no company'}):\n{s['text']}\n\nResearch notes:\n{s['research']}", 0.4, tier="heavy")
        except Exception:
            pass
    rounds = s.get("rounds", 0) + 1
    _save(s["lead_id"], "Writer", f"Drafted proposal (round {rounds})", t, proposal=draft)
    return {"proposal": draft, "rounds": rounds}


BANNED = re.compile(r"\b(guarantee[ds]?|100% (success|satisfaction)|#1 ranking|unlimited revisions)\b", re.I)


def review_checks(proposal: str, q: dict) -> list[str]:
    """Deterministic guardrails the reviewer always applies."""
    issues = []
    if q.get("total") and f"{q['total']:,}" not in proposal and str(q["total"]) not in proposal:
        issues.append(f"State the exact quoted total of ${q['total']:,} from the pricing tool.")
    if BANNED.search(proposal):
        issues.append("Remove promises we can't guarantee (e.g. 'guaranteed', 'unlimited revisions').")
    if len(proposal.split()) > 320:
        issues.append("Shorten to under 300 words.")
    if not re.search(r"\b(reply|call|book|schedule)\b", proposal, re.I):
        issues.append("End with a clear next step (reply or book a call).")
    return issues


def reviewer_agent(s: S) -> S:
    t = time.time()
    issues = review_checks(s["proposal"], s["quote"])
    if not issues and llm.configured():
        try:
            verdict = llm.ask_json(llm.prompt("reviewer"), f"Lead:\n{s['text']}\n\nProposal:\n{s['proposal']}")
            issues = [i for i in verdict.get("issues", []) if isinstance(i, str)][:3] if not verdict.get("approved", True) else []
        except Exception:
            pass
    approved = not issues
    final = approved or s["rounds"] >= settings.max_review_rounds
    summary = "Approved for human review" if approved else f"Requested {len(issues)} change(s)" + (" (max rounds reached, sent to human)" if final else "")
    _save(s["lead_id"], "Reviewer", summary, t, review={"approved": approved, "issues": issues, "rounds": s["rounds"]},
          **({"status": "awaiting_approval"} if final else {}))
    return {"review": {"approved": approved, "issues": issues}}


def build():
    g = StateGraph(S)
    for fn in (triage_agent, research_agent, writer_agent, reviewer_agent):
        g.add_node(fn.__name__, fn)  # node names must differ from state keys
    g.set_entry_point("triage_agent")
    g.add_conditional_edges("triage_agent", lambda s: END if s["triage"]["spam"] else "research_agent")
    g.add_edge("research_agent", "writer_agent")
    g.add_edge("writer_agent", "reviewer_agent")
    g.add_conditional_edges("reviewer_agent", lambda s: END if s["review"]["approved"] or s["rounds"] >= settings.max_review_rounds else "writer_agent")
    return g.compile()


graph = build()


def run(lead_id: int):
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        lead.status, lead.trace, lead.review = "running", [], None
        db.commit()
        state = {"lead_id": lead.id, "text": lead.message, "website": lead.website, "name": lead.name, "company": lead.company}
    try:
        graph.invoke(state)
    except Exception as e:  # never leave a lead stuck in "running"
        _save(lead_id, "System", f"Pipeline error: {type(e).__name__}", time.time(), status="error")
