"""Business operations shared by the REST API, the MCP server and the scheduler."""
from datetime import timedelta

from sqlalchemy import func, select

from . import agents
from .config import settings
from .db import Lead, Outbox, SessionLocal, Task, now


class NotFound(LookupError):
    pass


class Conflict(ValueError):
    pass


def lead_json(l: Lead, full: bool = True) -> dict:
    d = {"id": l.id, "name": l.name, "email": l.email, "company": l.company, "status": l.status, "source": l.source,
         "created": l.created.isoformat(), "triage": l.triage, "quote_total": (l.quote or {}).get("total")}
    if full:
        d |= {"website": l.website, "message": l.message, "research": l.research, "quote": l.quote,
              "proposal": l.proposal, "review": l.review, "trace": l.trace}
    return d


def create_lead(name: str, email: str, message: str, company: str = "", website: str = "", source: str = "form") -> dict:
    with SessionLocal() as db:
        lead = Lead(name=name.strip(), email=email.strip(), message=message.strip(), company=company.strip(),
                    website=website.strip(), source=source, trace=[])
        db.add(lead)
        db.commit()
        return lead_json(lead)


def list_leads(status: str | None = None) -> list[dict]:
    with SessionLocal() as db:
        q = select(Lead).order_by(Lead.id.desc())
        if status:
            q = q.where(Lead.status == status)
        return [lead_json(l, full=False) for l in db.scalars(q)]


def get_lead(lead_id: int) -> dict:
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        if not lead:
            raise NotFound(f"Lead {lead_id} not found")
        return lead_json(lead)


def run_pipeline(lead_id: int) -> dict:
    lead = get_lead(lead_id)
    if lead["status"] == "running":
        raise Conflict("The agents are already working on this lead.")
    agents.run(lead_id)
    return get_lead(lead_id)


def approve(lead_id: int, proposal: str | None = None) -> dict:
    """Human-in-the-loop step: send the proposal (to the outbox) and schedule an automatic follow-up."""
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        if not lead:
            raise NotFound(f"Lead {lead_id} not found")
        if lead.status != "awaiting_approval":
            raise Conflict(f"Only proposals awaiting approval can be sent (this one is '{lead.status}').")
        if proposal:
            lead.proposal = proposal.strip()
        db.add(Outbox(lead_id=lead.id, to=lead.email, subject=f"Your project proposal{' for ' + lead.company if lead.company else ''}", body=lead.proposal))
        db.add(Task(lead_id=lead.id, due=now() + timedelta(days=settings.follow_up_days)))
        lead.status = "sent"
        lead.trace = [*lead.trace, {"agent": "You", "summary": "Approved and sent; follow-up scheduled", "ms": 0}]
        db.commit()
        return lead_json(lead)


def reject(lead_id: int) -> dict:
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        if not lead:
            raise NotFound(f"Lead {lead_id} not found")
        lead.status = "rejected"
        db.commit()
        return lead_json(lead)


def run_due_tasks(at=None) -> int:
    """Workflow automation: send follow-ups for proposals with no reply after N days."""
    done = 0
    with SessionLocal() as db:
        for task in db.scalars(select(Task).where(Task.done.is_(False), Task.due <= (at or now()))):
            lead = db.get(Lead, task.lead_id)
            if lead.status == "sent":
                first = lead.name.split()[0] if lead.name else "there"
                db.add(Outbox(lead_id=lead.id, to=lead.email, kind="follow_up", subject="Following up on your proposal",
                              body=f"Hi {first},\n\nJust checking whether you had a chance to look at the proposal I sent. "
                                   "Happy to answer questions or adjust the scope. Would a 15-minute call this week help?\n\nBest,\nShravani"))
                lead.status = "followed_up"
                lead.trace = [*lead.trace, {"agent": "Automation", "summary": "Follow-up email sent", "ms": 0}]
            task.done = True
            done += 1
        db.commit()
    return done


def outbox(limit: int = 50) -> list[dict]:
    with SessionLocal() as db:
        return [{"id": o.id, "lead_id": o.lead_id, "to": o.to, "subject": o.subject, "body": o.body, "kind": o.kind,
                 "created": o.created.isoformat()} for o in db.scalars(select(Outbox).order_by(Outbox.id.desc()).limit(limit))]


def stats() -> dict:
    with SessionLocal() as db:
        by = dict(db.execute(select(Lead.status, func.count()).group_by(Lead.status)).all())
        total_value = sum((l.quote or {}).get("total") or 0 for l in db.scalars(select(Lead).where(Lead.status.in_(["awaiting_approval", "sent", "followed_up"]))))
        due = db.scalar(select(func.count()).select_from(Task).where(Task.done.is_(False)))
    return {"by_status": by, "total": sum(by.values()), "pipeline_value": total_value, "follow_ups_scheduled": due}
