import contextlib
import json
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from . import llm, service
from .auth import hash_password, token_for, verify_password, workspace_from
from .catalog import BUSINESS
from .config import settings
from .db import SessionLocal, Workspace, init_db, now
from .mcp_server import mcp

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT.parent / "frontend" / "dist"
REPORT = ROOT.parent / "finetune" / "report.json"
REPORT_V2 = ROOT.parent / "finetune" / "report_v2.json"
SEED = json.loads((ROOT / "seed_leads.json").read_text(encoding="utf-8"))


def demo_ws() -> int:
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).where(Workspace.email == settings.demo_email))
        if not ws:
            ws = Workspace(name="Demo workspace (shared)", email=settings.demo_email, password_hash=hash_password(settings.demo_password),
                           is_demo=True, follow_up_days=settings.follow_up_days)
            db.add(ws)
            db.commit()
        return ws.id


def seed():
    ws = demo_ws()
    if service.list_leads(ws):
        return
    for i, lead in enumerate(SEED):
        created = service.create_lead(ws, **lead, source="seed")
        if i < len(SEED) - 2:  # leave the newest two untouched so visitors can run the agents themselves
            with contextlib.suppress(Exception):
                service.run_pipeline(ws, created["id"])


def scheduler(stop: threading.Event):
    """Runs once at startup (catch-up for follow-ups missed while the instance slept), then every N seconds.
    Free hosting sleeps when idle: nothing runs while asleep, and missed follow-ups are sent on the next wake-up."""
    while True:
        with contextlib.suppress(Exception):
            service.run_due_tasks()
        if stop.wait(settings.scheduler_seconds):
            return


@contextlib.asynccontextmanager
async def lifespan(_):
    init_db()
    demo_ws()
    if settings.seed_demo:
        threading.Thread(target=seed, daemon=True).start()
    stop = threading.Event()
    threading.Thread(target=scheduler, args=(stop,), daemon=True).start()
    async with mcp.session_manager.run():
        yield
    stop.set()


app = FastAPI(title="AgentDesk API", version="2.0.0", lifespan=lifespan)


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.url.path.startswith("/api/") and int(request.headers.get("content-length") or 0) > settings.max_body_bytes:
        return JSONResponse({"detail": "Request body too large."}, status_code=413)
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'")
    if request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])  # token auth (no cookies), so no CSRF surface


def owner(authorization: str = Header(default="")) -> int:
    ws = workspace_from(authorization)
    if ws is None:
        raise HTTPException(401, "Please log in again.")
    with SessionLocal() as db:
        if not db.get(Workspace, ws):
            raise HTTPException(401, "Please log in again.")
    return ws


_hits: dict[str, deque] = defaultdict(deque)


def rate_limit(request: Request):
    """shortcut: in-memory per-IP limit, resets on restart; use Redis if scaled out."""
    ip, t = request.client.host if request.client else "?", time.time()
    q = _hits[ip]
    while q and t - q[0] > 60:
        q.popleft()
    if len(q) >= settings.public_rate_per_min:
        raise HTTPException(429, "Too many requests. Please wait a minute.")
    q.append(t)


def errors(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except service.NotFound as e:
        raise HTTPException(404, str(e))
    except service.Conflict as e:
        raise HTTPException(409, str(e))
    except service.Invalid as e:
        raise HTTPException(422, {"message": str(e), "issues": e.issues})


class Login(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class Register(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)


class LeadIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    company: str = Field(default="", max_length=160)
    website: str = Field(default="", max_length=300)
    message: str = Field(min_length=10, max_length=3000)


class Approve(BaseModel):
    proposal: str | None = Field(default=None, max_length=6000)


class Run(BaseModel):
    fresh: bool = False
    instructions: str = Field(default="", max_length=500)


class AutomationIn(BaseModel):
    follow_up_enabled: bool | None = None
    follow_up_days: float | None = Field(default=None, ge=0.5, le=30)


class Validate(BaseModel):
    proposal: str = Field(max_length=6000)


@app.get("/api/health")
def health():
    from .triage import _local_model
    triage = "fine-tuned" if settings.triage_backend in ("auto", "local") and _local_model() else "llm" if settings.llm_api_key else "rules"
    return {"ok": True, "llm_error": llm.last_error, "llm": llm.status() if settings.llm_api_key else None, "triage": triage,
            "email_delivery": "smtp" if settings.email_delivery == "smtp" and settings.smtp_host else "simulated"}


@app.post("/api/auth/login")
def login(body: Login):
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).where(Workspace.email == body.email))
        if not ws or not verify_password(body.password, ws.password_hash):
            raise HTTPException(401, "Wrong email or password.")
        return {"token": token_for(ws.id), "workspace": {"name": ws.name, "is_demo": ws.is_demo}}


@app.post("/api/auth/register", dependencies=[Depends(rate_limit)])
def register(body: Register):
    if not settings.allow_registration:
        raise HTTPException(403, "Registration is closed.")
    with SessionLocal() as db:
        if db.scalar(select(Workspace).where(Workspace.email == body.email)):
            raise HTTPException(409, "An account with this email already exists.")
        ws = Workspace(name=body.name, email=body.email, password_hash=hash_password(body.password), follow_up_days=settings.follow_up_days)
        db.add(ws)
        db.commit()
        return {"token": token_for(ws.id), "workspace": {"name": ws.name, "is_demo": False}}


@app.get("/api/me")
def me(ws: int = Depends(owner)):
    with SessionLocal() as db:
        w = db.get(Workspace, ws)
        return {"name": w.name, "is_demo": w.is_demo, "follow_up_enabled": w.follow_up_enabled, "follow_up_days": w.follow_up_days,
                "webhook": {"configured": bool(w.webhook_hash), "hint": w.webhook_hint and w.webhook_hint + "…",
                            "rotated": w.webhook_rotated and w.webhook_rotated.isoformat()}}


@app.post("/api/leads/public", dependencies=[Depends(rate_limit)])
def public_lead(body: LeadIn, bg: BackgroundTasks):
    """Contact form on the demo site: creates a lead in the shared demo workspace and starts the agents."""
    ws = demo_ws()
    lead = service.create_lead(ws, **body.model_dump(), source="form")
    if not lead["duplicate"]:
        service.start_run(ws, lead["id"])
        bg.add_task(service.agents.run, lead["id"])
    return {"ok": True, "id": lead["id"], "duplicate": lead["duplicate"]}


@app.post("/api/hooks/lead", dependencies=[Depends(rate_limit)])
def webhook(body: LeadIn, bg: BackgroundTasks, request: Request, authorization: str = Header(default=""), x_webhook_token: str = Header(default="")):
    """Inbound webhook for n8n / Zapier / Make. Send the workspace's token in 'Authorization: Bearer whk_...' or 'X-Webhook-Token'.
    Tokens in the URL are refused so they don't end up in logs or browser history."""
    if "token" in request.query_params:
        raise HTTPException(400, "Send the webhook token in the Authorization or X-Webhook-Token header, not the URL.")
    ws = service.workspace_for_webhook(x_webhook_token or authorization.removeprefix("Bearer ").strip())
    if ws is None:
        raise HTTPException(403, "Invalid or missing webhook token.")
    lead = service.create_lead(ws, **body.model_dump(), source="webhook")
    if not lead["duplicate"]:
        service.start_run(ws, lead["id"])
        bg.add_task(service.agents.run, lead["id"])
    return {"ok": True, "id": lead["id"], "duplicate": lead["duplicate"]}


@app.post("/api/webhook/rotate")
def rotate(ws: int = Depends(owner)):
    token = errors(service.rotate_webhook, ws)
    return {"token": token, "note": "Copy it now: it won't be shown again. The previous token no longer works."}


@app.delete("/api/webhook")
def revoke(ws: int = Depends(owner)):
    service.revoke_webhook(ws)
    return {"ok": True}


@app.get("/api/leads")
def leads(status: str | None = None, ws: int = Depends(owner)):
    return service.list_leads(ws, status)


@app.post("/api/leads")
def add_lead(body: LeadIn, ws: int = Depends(owner)):
    return service.create_lead(ws, **body.model_dump(), source="manual")


@app.get("/api/leads/{lead_id}")
def lead(lead_id: int, ws: int = Depends(owner)):
    return errors(service.get_lead, ws, lead_id)


@app.post("/api/leads/{lead_id}/run")
def run(lead_id: int, bg: BackgroundTasks, body: Run | None = None, ws: int = Depends(owner)):
    body = body or Run()
    errors(service.start_run, ws, lead_id)  # claims the lead now, so double clicks get 409
    bg.add_task(service.agents.run, lead_id, body.fresh, body.instructions)
    return {"ok": True, "fresh": body.fresh}


@app.post("/api/leads/{lead_id}/validate")
def validate_draft(lead_id: int, body: Validate, ws: int = Depends(owner)):
    from .validate import validate
    lead = errors(service.get_lead, ws, lead_id)
    return {"issues": validate(body.proposal, lead["facts"])}


@app.post("/api/leads/{lead_id}/approve")
def approve(lead_id: int, body: Approve, ws: int = Depends(owner)):
    return errors(service.approve, ws, lead_id, body.proposal)


@app.post("/api/leads/{lead_id}/reject")
def reject(lead_id: int, ws: int = Depends(owner)):
    return errors(service.reject, ws, lead_id)


@app.post("/api/leads/{lead_id}/cancel-follow-up")
def cancel_follow_up(lead_id: int, ws: int = Depends(owner)):
    return errors(service.cancel_follow_up, ws, lead_id)


@app.get("/api/outbox")
def outbox(ws: int = Depends(owner)):
    return service.outbox(ws)


@app.get("/api/stats")
def stats(ws: int = Depends(owner)):
    return service.stats(ws)


@app.get("/api/automation")
def automation(ws: int = Depends(owner)):
    return {**me(ws), "scheduled": service.scheduled(ws)}


@app.put("/api/automation")
def update_automation(body: AutomationIn, ws: int = Depends(owner)):
    return errors(service.automation_settings, ws, body.follow_up_enabled, body.follow_up_days)


@app.post("/api/automation/simulate")
def simulate(days_ahead: float = 0, ws: int = Depends(owner)):
    """DEMO SIMULATION: processes your follow-ups that would be due N days from now. The real clock is not changed."""
    days = min(max(days_ahead, 0), 30)
    return service.run_due_tasks(now() + timedelta(days=days), ws_id=ws) | {"simulated_days": days}


@app.get("/api/business")
def business(ws: int = Depends(owner)):
    from .fx import rates
    r = rates()
    return {"catalog_currency": BUSINESS["catalog_currency"], "deposit_percent": BUSINESS["deposit_percent"], "deposit_policy": BUSINESS["deposit_policy"],
            "supported_currencies": BUSINESS["supported_currencies"], "services": {k: {x: v[x] for x in ("name", "base", "per", "unit", "days")} for k, v in BUSINESS["services"].items()},
            "fx": r and {"as_of": r["as_of"], "source": r["source"]}}


@app.get("/api/model")
def model_report(ws: int = Depends(owner)):
    out = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {"available": False}
    if REPORT_V2.exists():
        out["v2"] = json.loads(REPORT_V2.read_text(encoding="utf-8"))
    out["deployment"] = ("This hosted demo triages leads with Groq models (or rules). The fine-tuned SmolLM2 model runs locally "
                         "(see finetune/classify.py); PyTorch doesn't fit the free hosting tier.")
    return out


@app.get("/api/connect")
def connect_info(request: Request, ws: int = Depends(owner)):
    base = str(request.base_url).rstrip("/")
    return {"webhook_url": f"{base}/api/hooks/lead", "mcp": f"{base}/mcp/"}


class MCPAuth:
    """Only a logged-in owner (Bearer JWT) can use the HTTP MCP endpoint; the token also selects the workspace."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and workspace_from(dict(scope["headers"]).get(b"authorization", b"").decode()) is None:
            await send({"type": "http.response.start", "status": 401, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"detail":"MCP needs Authorization: Bearer <login token>"}'})
            return
        await self.app(scope, receive, send)


from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

mcp.settings.streamable_http_path = "/"
hosts = [h.strip() for h in settings.public_hosts.split(",") if h.strip()]
mcp.settings.transport_security = TransportSecuritySettings(  # DNS-rebinding protection stays on, with this deployment's hostnames allowed
    enable_dns_rebinding_protection=True, allowed_hosts=hosts,
    allowed_origins=[f"https://{h}" for h in hosts if "*" not in h] + ["http://localhost:*", "http://127.0.0.1:*"])
app.mount("/mcp", MCPAuth(mcp.streamable_http_app()))

if DIST.exists():
    app.mount("/", StaticFiles(directory=DIST, html=True), name="site")
