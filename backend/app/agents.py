r"""Multi-agent lead-to-proposal pipeline (LangGraph).

triage (+ deterministic budget/deadline assessment) --spam--> END
   \-> research -> writer -> reviewer --critical issues, progress being made--> writer (max N rounds)
                                       \-> no critical issues: awaiting your approval
                                       \-> still critical after N rounds or no progress: BLOCKED (cannot be sent)
Every trace entry records the agent, model, cache status, fallback use and time.
"""
import time
from typing import TypedDict

from langgraph.graph import END, StateGraph

from . import llm, triage
from .catalog import describe, quote
from .config import settings
from .db import Lead, SessionLocal
from .pricing import assess, facts_text, money
from .tools import fetch_site
from .validate import critical, validate


class S(TypedDict, total=False):
    lead_id: int
    ws: int
    fresh: bool
    instructions: str
    text: str
    website: str
    name: str
    company: str
    triage: dict
    facts: dict
    research: str
    proposal: str
    review: dict
    rounds: int
    prev_codes: list


def _save(lead_id: int, agent: str, summary: str, started: float, meta: dict | None = None, **fields):
    """Persist each agent's output immediately so the dashboard shows live progress."""
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        for k, v in fields.items():
            setattr(lead, k, v)
        m = meta or {}
        lead.trace = [*lead.trace, {"agent": agent, "summary": summary, "ms": int((time.time() - started) * 1000),
                                    "model": m.get("model"), "cache": m.get("cache"), "fallback": m.get("fallback", False)}]
        db.commit()


def triage_agent(s: S) -> S:
    t, meta = time.time(), {}
    labels, backend = triage.classify(s["text"], scope=str(s["ws"]), fresh=s.get("fresh", False), meta=meta)
    meta["fallback"] = backend == "rules"
    meta.setdefault("model", backend)
    facts = assess(s["text"], labels["service"], labels["size"])
    q = quote(labels["service"], labels["size"])
    if labels["spam"]:
        summary = "Spam: stopped here. No proposal will be written."
    else:
        b = facts["budget"]
        budget = money(b["amount"], b["currency"]) if b["status"] == "ok" else b["status"].replace("_", " ")
        summary = (f"{q['name']} · scope {labels['size']} · {labels['priority']} priority · budget {budget} · "
                   f"{facts['proposal_type']} ({backend})")
    _save(s["lead_id"], "Triage", summary, t, meta, triage=labels | {"backend": backend}, facts=None if labels["spam"] else facts,
          quote=None if labels["spam"] else q,
          status="spam" if labels["spam"] else "running")
    return {"triage": labels, "facts": facts, "rounds": 0, "prev_codes": []}


def research_agent(s: S) -> S:
    t, meta = time.time(), {"fallback": True}
    site = fetch_site(s["website"]) if s.get("website") else "No website given."
    notes = f"Service fit: {describe(s['triage']['service'])}\nWebsite: {site}\nBusiness size: {s['facts']['business_size']}"
    if llm.configured():
        try:
            notes = llm.ask(llm.prompt("research"), f"Lead message:\n{s['text']}\n\nWebsite findings:\n{site}\n\nCatalog fit:\n{describe(s['triage']['service'])}",
                            scope=str(s["ws"]), fresh=s.get("fresh", False), meta=meta)
            meta["fallback"] = False
        except Exception:
            pass
    _save(s["lead_id"], "Research", "Checked the website and catalog fit" if "Title:" in site else "Checked catalog fit (no website data)", t, meta, research=notes)
    return {"research": notes}


def template(s: S) -> str:
    """Deterministic, validated fallback proposal for each reply type."""
    f, first = s["facts"], (s["name"].split()[0] if s.get("name") else "there")
    cur, b, d = f["catalog_currency"], f["budget"], f["deadline"]
    hello = f"Hi {first},\n\nThanks for getting in touch{' about ' + s['company'] if s.get('company') else ''}."
    sign = "\n\nBest regards,\nShravani"
    if f["proposal_type"] == "clarification":
        qs = "\n".join(f"- {q}" for q in f["questions"])
        price = f"For reference, my {f['service_name'].lower()} packages start at {money(f['reduced_scope_total'], cur)}." if f["known_service"] else \
            "I'll prepare a quotation once I understand the scope."
        return f"{hello} Before I put together a quotation, I'd like to understand your project a little better:\n\n{qs}\n\n{price} Just reply to this email with the details.{sign}"
    budget_line = ""
    if b["status"] == "ok":
        budget_line = f"You mentioned a budget of {money(b['amount'], b['currency'])}"
        if b["currency"] != cur and b["in_catalog_currency"]:
            budget_line += f" (about {money(b['in_catalog_currency'], cur)} at the {f['fx']['as_of']} ECB rate)"
        budget_line += ". "
    if f["proposal_type"] == "negotiation":
        options = []
        if f["budget_status"] in ("reduced_scope_fits", "below_minimum"):
            options.append(f"- A smaller first version: my standard starter package is {money(f['reduced_scope_total'], cur)} (about {f['reduced_scope_days']} days)")
        options.append(f"- The full scope you described: {money(f['quote_total'], cur)} (about {f['quote_days']} days)")
        if d["status"] in ("infeasible", "tight"):
            options.append(f"- A phased plan: a realistic minimum timeline is about {f['reduced_scope_days']} days for the first phase, so {d['raw']} isn't achievable for the full project")
        return (f"{hello} {budget_line}Based on my price list, the {f['service_name'].lower()} you described is {money(f['quote_total'], cur)}, "
                f"so I want to be upfront about the gap rather than cut corners. Here are the options:\n\n" + "\n".join(options) +
                f"\n\nLet me know which direction suits you, or share which features matter most, and I'll put together a firm quotation.{sign}")
    return (f"{hello} {budget_line}Here's how I'd approach your {f['service_name'].lower()}:\n\n"
            "- Discovery: confirm goals, audience and must-have features\n- Design: wireframes, then high-fidelity screens for your review\n"
            "- Build and launch: develop, test on mobile and desktop, and hand over with a walkthrough\n\n"
            f"Based on my price list, the total is {money(f['quote_total'], cur)}, with delivery in about {f['quote_days']} days. "
            f"Once you're happy with the scope and price, a {f['deposit']['percent']}% deposit ({money(f['deposit']['amount'], cur)}) starts the project.\n\n"
            f"If this sounds good, reply to this email and I'll send a short agreement.{sign}")


def writer_agent(s: S) -> S:
    t, meta = time.time(), {"fallback": True, "model": "template"}
    issues = s.get("review", {}).get("issues", [])
    feedback = "\n".join(f"- [{i['severity']}] {i['message']}" for i in issues) or "none"
    draft = template(s)
    if llm.configured():
        try:
            draft = llm.ask(llm.prompt("writer", facts=facts_text(s["facts"]), feedback=feedback, instructions=s.get("instructions") or "none"),
                            f"Lead from {s['name']} ({s.get('company') or 'company not given'}):\n{s['text']}\n\nResearch notes:\n{s['research']}",
                            0.4, tier="heavy", scope=str(s["ws"]), fresh=s.get("fresh", False) or bool(issues), meta=meta)
            meta["fallback"] = False
        except Exception:
            meta.update(fallback=True, model="template")
    rounds = s.get("rounds", 0) + 1
    _save(s["lead_id"], "Writer", f"Drafted {s['facts']['proposal_type']} reply (round {rounds})" + (f", addressing {len(issues)} issue(s)" if issues else ""),
          t, meta, proposal=draft)
    return {"proposal": draft, "rounds": rounds}


def reviewer_agent(s: S) -> S:
    t, meta = time.time(), {"model": "deterministic checks"}
    issues = validate(s["proposal"], s["facts"])
    if not critical(issues) and llm.configured():
        try:
            m2 = {}
            verdict = llm.ask_json(llm.prompt("reviewer", facts=facts_text(s["facts"])), f"Lead:\n{s['text']}\n\nProposal:\n{s['proposal']}",
                                   scope=str(s["ws"]), fresh=s.get("fresh", False), meta=m2)
            meta = {"model": f"deterministic + {m2.get('model')}", "cache": m2.get("cache")}
            issues += [{"code": "llm_review", "severity": "warning", "message": i} for i in verdict.get("issues", [])[:3] if isinstance(i, str) and not verdict.get("approved", True)]
        except Exception:
            meta["fallback"] = True
    crit = critical(issues)
    codes = sorted(i["code"] for i in crit)
    no_progress = bool(crit) and codes == s.get("prev_codes")
    final = not crit or s["rounds"] >= settings.max_review_rounds or no_progress
    blocked = bool(crit) and final
    review = {"approved": not crit, "blocked": blocked, "issues": issues, "rounds": s["rounds"],
              "reason": "unresolved critical issues after revision" + (" (the writer repeated the same mistakes)" if no_progress else "") if blocked else ""}
    if not crit:
        summary = "Passed all checks: ready for your approval" + (f" ({len(issues)} suggestion(s))" if issues else "")
    elif blocked:
        summary = f"BLOCKED: {len(crit)} critical issue(s) unresolved. Fix by editing or regenerating; it can't be sent as is."
    else:
        summary = f"Sent back to the writer: {len(crit)} critical issue(s)"
    _save(s["lead_id"], "Reviewer", summary, t, meta, review=review, **({"status": "blocked" if blocked else "awaiting_approval"} if final else {}))
    return {"review": review, "prev_codes": codes}


def build():
    g = StateGraph(S)
    for fn in (triage_agent, research_agent, writer_agent, reviewer_agent):
        g.add_node(fn.__name__, fn)  # node names must differ from state keys
    g.set_entry_point("triage_agent")
    g.add_conditional_edges("triage_agent", lambda s: END if s["triage"]["spam"] else "research_agent")
    g.add_edge("research_agent", "writer_agent")
    g.add_edge("writer_agent", "reviewer_agent")
    g.add_conditional_edges("reviewer_agent", lambda s: END if s["review"]["approved"] or s["review"]["blocked"] else "writer_agent")
    return g.compile()


graph = build()


def run(lead_id: int, fresh: bool = False, instructions: str = ""):
    """Callers must have claimed the lead (status 'running') first; see service.start_run."""
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        state = {"lead_id": lead.id, "ws": lead.workspace_id, "fresh": fresh, "instructions": instructions[:500],
                 "text": lead.message, "website": lead.website, "name": lead.name, "company": lead.company}
    try:
        graph.invoke(state)
    except Exception as e:  # never leave a lead stuck in "running"
        _save(lead_id, "System", f"Pipeline error: {type(e).__name__}", time.time(), status="error")

