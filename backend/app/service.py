"""Business operations shared by the REST API, the MCP server and the scheduler.
Every function takes the caller's workspace id: leads, messages and tasks of other workspaces are invisible."""
import hashlib
import re
import secrets
import smtplib
from datetime import timedelta
from email.message import EmailMessage

from sqlalchemy import func, select, update

from . import agents
from .config import settings
from .db import Lead, Outbox, SessionLocal, Task, Workspace, now
from .validate import critical, validate

RUNNABLE = {"new", "awaiting_approval", "blocked", "error"}  # states where agents may (re)generate a draft
APPROVABLE = {"awaiting_approval", "blocked"}  # blocked drafts can be sent only after an edit that passes validation
REJECTABLE = {"new", "awaiting_approval", "blocked", "error"}
LOCKED = {"sent": "already sent, so its history is kept and it can't be regenerated or re-sent",
          "followed_up": "already sent and followed up, so its history is kept",
          "spam": "marked as spam, so no proposal can be written or sent",
          "rejected": "rejected", "running": "being processed by the agents right now", "sending": "being sent right now"}


class NotFound(LookupError):
    pass


class Conflict(ValueError):
    pass


class Invalid(ValueError):
    def __init__(self, msg, issues=None):
        super().__init__(msg)
        self.issues = issues or []


def mask_email(e: str) -> str:
    name, _, domain = e.partition("@")
    return f"{name[:1]}***@{domain}" if domain else "***"


def _ws(db, ws_id: int) -> Workspace:
    ws = db.get(Workspace, ws_id)
    if not ws:
        raise NotFound("Workspace not found")
    return ws


def _lead(db, ws_id: int, lead_id: int) -> Lead:
    lead = db.get(Lead, lead_id)
    if not lead or lead.workspace_id != ws_id:  # same error for "missing" and "someone else's": no existence leak
        raise NotFound(f"Lead {lead_id} not found")
    return lead


def lead_json(l: Lead, full: bool = True, masked: bool = False) -> dict:
    task = None
    d = {"id": l.id, "name": l.name, "email": mask_email(l.email) if masked else l.email, "company": l.company, "status": l.status,
         "source": l.source, "created": l.created.isoformat(), "triage": l.triage,
         "proposal_type": (l.facts or {}).get("proposal_type"), "flags": (l.facts or {}).get("flags", []),
         "quote_total": (l.quote or {}).get("total")}
    if full:
        d |= {"website": l.website, "message": l.message, "research": l.research, "quote": l.quote, "facts": l.facts,
              "proposal": l.proposal, "review": l.review, "trace": l.trace, "versions": l.versions[-5:],
              "sent_at": l.sent_at and l.sent_at.isoformat(), "follow_up": task}
    return d


def _masked(db, ws_id) -> bool:
    return _ws(db, ws_id).is_demo


def dedupe_key(email: str, message: str) -> str:
    return hashlib.sha256(f"{email.strip().lower()}|{' '.join(message.lower().split())}".encode()).hexdigest()


def create_lead(ws_id: int, name: str, email: str, message: str, company: str = "", website: str = "", source: str = "form") -> dict:
    """Creates a lead. A repeat of the same email+message within 10 minutes returns the existing lead (duplicate=True)."""
    key = dedupe_key(email, message)
    with SessionLocal() as db:
        recent = db.scalar(select(Lead).where(Lead.workspace_id == ws_id, Lead.dedupe_key == key, Lead.created >= now() - timedelta(minutes=10)))
        if recent:
            return lead_json(recent, masked=_masked(db, ws_id)) | {"duplicate": True}
        lead = Lead(workspace_id=ws_id, name=name.strip(), email=email.strip(), message=message.strip(), company=company.strip(),
                    website=website.strip(), source=source, trace=[], versions=[], dedupe_key=key)
        db.add(lead)
        db.commit()
        return lead_json(lead, masked=_masked(db, ws_id)) | {"duplicate": False}


def list_leads(ws_id: int, status: str | None = None) -> list[dict]:
    with SessionLocal() as db:
        q = select(Lead).where(Lead.workspace_id == ws_id).order_by(Lead.id.desc())
        if status:
            q = q.where(Lead.status == status)
        m = _masked(db, ws_id)
        return [lead_json(l, full=False, masked=m) for l in db.scalars(q)]


def get_lead(ws_id: int, lead_id: int) -> dict:
    with SessionLocal() as db:
        lead = _lead(db, ws_id, lead_id)
        d = lead_json(lead, masked=_masked(db, ws_id))
        t = db.scalar(select(Task).where(Task.lead_id == lead.id).order_by(Task.id.desc()))
        d["follow_up"] = t and {"id": t.id, "status": t.status, "due": t.due.isoformat(), "note": t.note}
        return d


def start_run(ws_id: int, lead_id: int) -> None:
    """Atomically claim a lead for the agents. Refuses locked states instead of silently resetting them."""
    with SessionLocal() as db:
        lead = _lead(db, ws_id, lead_id)
        if lead.status not in RUNNABLE:
            raise Conflict(f"This lead is {LOCKED.get(lead.status, lead.status)}.")
        if lead.proposal:  # keep the previous draft
            lead.versions = [*lead.versions, {"proposal": lead.proposal, "review": lead.review, "at": now().isoformat()}][-10:]
        claimed = db.execute(update(Lead).where(Lead.id == lead.id, Lead.status.in_(RUNNABLE))
                             .values(status="running", trace=[], review=None, versions=lead.versions)).rowcount
        db.commit()
        if not claimed:
            raise Conflict("Another request started the agents first.")


def run_pipeline(ws_id: int, lead_id: int, fresh: bool = False, instructions: str = "") -> dict:
    start_run(ws_id, lead_id)
    agents.run(lead_id, fresh=fresh, instructions=instructions)
    return get_lead(ws_id, lead_id)


def _deliver(ws: Workspace, msg: Outbox) -> str:
    """Real email only when the owner configured SMTP and this isn't the shared demo. Otherwise 'simulated'."""
    if settings.email_delivery != "smtp" or ws.is_demo or not all([settings.smtp_host, settings.smtp_user, settings.smtp_password, settings.smtp_from]):
        return "simulated"
    try:
        em = EmailMessage()
        em["From"], em["To"], em["Subject"] = settings.smtp_from, msg.to, msg.subject
        em.set_content(msg.body)
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as s:
            s.starttls()
            s.login(settings.smtp_user, settings.smtp_password)
            s.send_message(em)
        return "sent"
    except Exception:
        return "failed"


def approve(ws_id: int, lead_id: int, proposal: str | None = None) -> dict:
    """Human approval: revalidate the (possibly edited) text, then send exactly once and schedule one follow-up."""
    with SessionLocal() as db:
        ws = _ws(db, ws_id)
        lead = _lead(db, ws_id, lead_id)
        if lead.status not in APPROVABLE:
            raise Conflict(f"Only drafts waiting for approval can be sent (this lead is {LOCKED.get(lead.status, lead.status)}).")
        text = (proposal if proposal is not None else lead.proposal).strip()
        issues = validate(text, lead.facts)
        if critical(issues):
            raise Invalid("The proposal has critical issues and can't be sent until they're fixed.", critical(issues))
        # atomic claim: concurrent or repeated approvals can't both pass this line
        if not db.execute(update(Lead).where(Lead.id == lead.id, Lead.status.in_(APPROVABLE)).values(status="sending")).rowcount:
            db.rollback()
            raise Conflict("This proposal is already being sent.")
        msg = Outbox(workspace_id=ws_id, lead_id=lead.id, to=lead.email, subject=f"Your project proposal{' for ' + lead.company if lead.company else ''}", body=text)
        msg.delivery_status = _deliver(ws, msg)
        db.add(msg)
        lead.proposal, lead.status, lead.sent_at = text, "sent", now()
        lead.review = {**(lead.review or {}), "approved": True, "blocked": False, "issues": issues, "approved_by": "owner"}
        note = "follow-up scheduled" if ws.follow_up_enabled else "follow-ups are paused"
        if ws.follow_up_enabled and not db.scalar(select(Task).where(Task.lead_id == lead.id, Task.status == "scheduled")):
            db.add(Task(workspace_id=ws_id, lead_id=lead.id, due=now() + timedelta(days=ws.follow_up_days)))
        label = "Approved; simulated send (saved to Outbox, not emailed)" if msg.delivery_status == "simulated" else f"Approved; email {msg.delivery_status}"
        lead.trace = [*lead.trace, {"agent": "You", "summary": f"{label}; {note}", "ms": 0}]
        db.commit()
        return lead_json(lead, masked=ws.is_demo) | {"delivery_status": msg.delivery_status}


def reject(ws_id: int, lead_id: int) -> dict:
    with SessionLocal() as db:
        lead = _lead(db, ws_id, lead_id)
        if lead.status not in REJECTABLE:
            raise Conflict(f"This lead can't be rejected: it is {LOCKED.get(lead.status, lead.status)}.")
        lead.status = "rejected"
        db.execute(update(Task).where(Task.lead_id == lead.id, Task.status == "scheduled").values(status="cancelled", note="lead rejected"))
        db.commit()
        return lead_json(lead, masked=_masked(db, ws_id))


def cancel_follow_up(ws_id: int, lead_id: int) -> dict:
    with SessionLocal() as db:
        lead = _lead(db, ws_id, lead_id)
        n = db.execute(update(Task).where(Task.lead_id == lead.id, Task.status == "scheduled").values(status="cancelled", note="cancelled by owner", done_at=now())).rowcount
        db.commit()
        return {"cancelled": n}


def run_due_tasks(at=None, ws_id: int | None = None) -> dict:
    """Workflow automation: send follow-ups that are due. Returns exact counts of what happened.
    Each task is claimed atomically, so overlapping runs (scheduler + button) can't double-send."""
    sent = skipped = 0
    at = at or now()
    with SessionLocal() as db:
        q = select(Task).where(Task.status == "scheduled", Task.due <= at)
        if ws_id is not None:
            q = q.where(Task.workspace_id == ws_id)
        for task in list(db.scalars(q)):
            ws = db.get(Workspace, task.workspace_id)
            if not ws.follow_up_enabled:
                continue  # paused: stays scheduled
            if not db.execute(update(Task).where(Task.id == task.id, Task.status == "scheduled").values(status="processing")).rowcount:
                continue
            lead = db.get(Lead, task.lead_id)
            if lead.status != "sent":
                task.status, task.note, task.done_at = "skipped", f"lead is {lead.status}", now()
                skipped += 1
                continue
            first = lead.name.split()[0] if lead.name else "there"
            msg = Outbox(workspace_id=ws.id, lead_id=lead.id, to=lead.email, kind="follow_up", subject="Following up on your proposal",
                         body=f"Hi {first},\n\nJust checking whether you had a chance to look at the proposal I sent. "
                              "Happy to answer questions or adjust the scope. Would a short call this week help?\n\nBest,\nShravani")
            msg.delivery_status = _deliver(ws, msg)
            db.add(msg)
            lead.status = "followed_up"
            lead.trace = [*lead.trace, {"agent": "Automation", "summary": f"Follow-up {'simulated (saved to Outbox)' if msg.delivery_status == 'simulated' else msg.delivery_status}", "ms": 0}]
            task.status, task.done_at = "sent", now()
            sent += 1
        db.commit()
    return {"sent": sent, "skipped": skipped}


def scheduled(ws_id: int) -> list[dict]:
    with SessionLocal() as db:
        rows = db.execute(select(Task, Lead).join(Lead, Lead.id == Task.lead_id).where(Task.workspace_id == ws_id).order_by(Task.id.desc()).limit(50)).all()
        return [{"id": t.id, "lead_id": l.id, "lead": l.company or l.name, "status": t.status, "due": t.due.isoformat(), "note": t.note} for t, l in rows]


def outbox(ws_id: int, limit: int = 50) -> list[dict]:
    with SessionLocal() as db:
        m = _masked(db, ws_id)
        return [{"id": o.id, "lead_id": o.lead_id, "to": mask_email(o.to) if m else o.to, "subject": o.subject, "body": o.body, "kind": o.kind,
                 "delivery_status": o.delivery_status, "created": o.created.isoformat()}
                for o in db.scalars(select(Outbox).where(Outbox.workspace_id == ws_id).order_by(Outbox.id.desc()).limit(limit))]


def stats(ws_id: int) -> dict:
    with SessionLocal() as db:
        by = dict(db.execute(select(Lead.status, func.count()).where(Lead.workspace_id == ws_id).group_by(Lead.status)).all())
        quoted = [l for l in db.scalars(select(Lead).where(Lead.workspace_id == ws_id, Lead.status.in_(["awaiting_approval", "sent", "followed_up"])))
                  if (l.facts or {}).get("proposal_type") == "quotation"]
        due = db.scalar(select(func.count()).select_from(Task).where(Task.workspace_id == ws_id, Task.status == "scheduled"))
        sent_msgs = db.scalar(select(func.count()).select_from(Outbox).where(Outbox.workspace_id == ws_id))
    return {"by_status": by, "total": sum(by.values()), "quoted_value": sum((l.quote or {}).get("total") or 0 for l in quoted),
            "quoted_value_note": "Sum of firm quotations awaiting approval or sent. Not revenue: nothing is agreed or paid yet.",
            "needs_approval": by.get("awaiting_approval", 0), "blocked": by.get("blocked", 0),
            "follow_ups_scheduled": due, "outbox_messages": sent_msgs}


def automation_settings(ws_id: int, enabled: bool | None = None, days: float | None = None) -> dict:
    with SessionLocal() as db:
        ws = _ws(db, ws_id)
        if enabled is not None:
            ws.follow_up_enabled = enabled
        if days is not None:
            if not 0.5 <= days <= 30:
                raise Invalid("Follow-up interval must be between 0.5 and 30 days.")
            ws.follow_up_days = days
        db.commit()
        return {"follow_up_enabled": ws.follow_up_enabled, "follow_up_days": ws.follow_up_days}


def rotate_webhook(ws_id: int) -> str:
    """New webhook secret, returned once. Only its hash is stored, so the old token stops working immediately."""
    token = "whk_" + secrets.token_urlsafe(24)
    with SessionLocal() as db:
        ws = _ws(db, ws_id)
        if ws.is_demo:
            raise Conflict("Webhooks are disabled in the shared demo workspace. Create your own workspace to use them.")
        ws.webhook_hash, ws.webhook_hint, ws.webhook_rotated = hashlib.sha256(token.encode()).hexdigest(), token[:8], now()
        db.commit()
    return token


def revoke_webhook(ws_id: int) -> None:
    with SessionLocal() as db:
        ws = _ws(db, ws_id)
        ws.webhook_hash = ws.webhook_hint = None
        db.commit()


def workspace_for_webhook(token: str) -> int | None:
    if not token or not re.fullmatch(r"whk_[\w-]{20,64}", token):
        return None
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).where(Workspace.webhook_hash == hashlib.sha256(token.encode()).hexdigest()))
        return ws.id if ws and not ws.is_demo else None
