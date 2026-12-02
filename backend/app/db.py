from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import settings


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Workspace(Base):
    """One business owner's account. Every lead, message and task belongs to exactly one workspace."""
    __tablename__ = "workspaces"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    follow_up_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    follow_up_days: Mapped[float] = mapped_column(Float, default=3)
    webhook_hash: Mapped[str | None] = mapped_column(String(64), unique=True, default=None)  # sha256 of the token; token shown once
    webhook_hint: Mapped[str | None] = mapped_column(String(16), default=None)
    webhook_rotated: Mapped[datetime | None] = mapped_column(DateTime, default=None)
    created: Mapped[datetime] = mapped_column(DateTime, default=now)


class Lead(Base):
    __tablename__ = "leads"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200))
    company: Mapped[str] = mapped_column(String(160), default="")
    website: Mapped[str] = mapped_column(String(300), default="")
    message: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(30), default="form")
    # new -> running -> awaiting_approval | blocked -> sending -> sent -> followed_up ; or spam / rejected / error
    status: Mapped[str] = mapped_column(String(30), default="new", index=True)
    triage: Mapped[dict | None] = mapped_column(JSON, default=None)
    facts: Mapped[dict | None] = mapped_column(JSON, default=None)  # deterministic budget / pricing / deadline assessment
    research: Mapped[str] = mapped_column(Text, default="")
    quote: Mapped[dict | None] = mapped_column(JSON, default=None)
    proposal: Mapped[str] = mapped_column(Text, default="")
    review: Mapped[dict | None] = mapped_column(JSON, default=None)
    trace: Mapped[list] = mapped_column(JSON, default=list)
    versions: Mapped[list] = mapped_column(JSON, default=list)  # previous proposal drafts
    dedupe_key: Mapped[str | None] = mapped_column(String(64), index=True, default=None)
    created: Mapped[datetime] = mapped_column(DateTime, default=now)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, default=None)


class Outbox(Base):
    """Messages the automation produced. delivery_status: simulated (demo, never emailed), sent, failed."""
    __tablename__ = "outbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id"), index=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), index=True)
    to: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(20), default="proposal")
    delivery_status: Mapped[str] = mapped_column(String(20), default="simulated")
    created: Mapped[datetime] = mapped_column(DateTime, default=now)


class Task(Base):
    """Scheduled follow-up. status: scheduled -> processing -> sent | skipped ; or cancelled."""
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id"), index=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="follow_up")
    due: Mapped[datetime] = mapped_column(DateTime, index=True)
    status: Mapped[str] = mapped_column(String(20), default="scheduled", index=True)
    note: Mapped[str] = mapped_column(String(200), default="")
    done_at: Mapped[datetime | None] = mapped_column(DateTime, default=None)


if settings.database_url.startswith("sqlite:///./"):
    Path(settings.database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
engine = create_engine(settings.database_url, connect_args={"check_same_thread": False} if "sqlite" in settings.database_url else {})
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def init_db():
    Base.metadata.create_all(engine)


def get_db():
    with SessionLocal() as s:
        yield s
