import contextlib
import hmac
import json
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta
from pathlib import Path

import jwt
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field

from . import llm, service
from .config import settings
from .db import init_db, now
from .mcp_server import mcp

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT.parent / "frontend" / "dist"
REPORT = ROOT.parent / "finetune" / "report.json"
SEED = json.loads((ROOT / "seed_leads.json").read_text(encoding="utf-8"))


def seed():
    if service.list_leads():
        return
    for i, lead in enumerate(SEED):
        created = service.create_lead(**lead, source="seed")
        if i < len(SEED) - 2:  # leave the newest two untouched so visitors can run the agents themselves
            service.run_pipeline(created["id"])


def scheduler(stop: threading.Event):
    while not stop.wait(settings.scheduler_seconds):
        with contextlib.suppress(Exception):
            service.run_due_tasks()


@contextlib.asynccontextmanager
async def lifespan(_):
    init_db()
    if settings.seed_demo:
        threading.Thread(target=seed, daemon=True).start()
    stop = threading.Event()
    threading.Thread(target=scheduler, args=(stop,), daemon=True).start()
    async with mcp.session_manager.run():
        yield
    stop.set()


app = FastAPI(title="AgentDesk API", version="1.0.0", lifespan=lifespan)
@app.middleware("http")
async def security_headers(request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    return resp


app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def token() -> str:
    return jwt.encode({"sub": settings.owner_email, "exp": int(time.time()) + 7 * 86400}, settings.jwt_secret, algorithm="HS256")


def owner(authorization: str = Header(default="")):
    try:
        jwt.decode(authorization.removeprefix("Bearer "), settings.jwt_secret, algorithms=["HS256"])
    except Exception:
        raise HTTPException(401, "Please log in again.")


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


def errors(fn, *a):
    try:
        return fn(*a)
    except service.NotFound as e:
        raise HTTPException(404, str(e))
    except service.Conflict as e:
        raise HTTPException(409, str(e))


class Login(BaseModel):
    email: EmailStr
    password: str


class LeadIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    company: str = Field(default="", max_length=160)
    website: str = Field(default="", max_length=300)
    message: str = Field(min_length=10, max_length=3000)


class Approve(BaseModel):
    proposal: str | None = Field(default=None, max_length=6000)


@app.get("/api/health")
def health():
    from .triage import _local_model
    triage = "fine-tuned" if settings.triage_backend in ("auto", "local") and _local_model() else "llm" if settings.llm_api_key else "rules"
    return {"ok": True, "llm_error": llm.last_error, "llm": llm.model_name() if settings.llm_api_key else None, "triage": triage}


@app.post("/api/auth/login")
def login(body: Login):
    if body.email != settings.owner_email or not hmac.compare_digest(body.password, settings.owner_password):
        raise HTTPException(401, "Wrong email or password.")
    return {"token": token()}


@app.post("/api/leads/public", dependencies=[Depends(rate_limit)])
def public_lead(body: LeadIn, bg: BackgroundTasks):
    """Contact form on the owner's website: creates the lead and starts the agents automatically."""
    lead = service.create_lead(**body.model_dump(), source="form")
    bg.add_task(service.run_pipeline, lead["id"])
    return {"ok": True, "id": lead["id"]}


@app.post("/api/hooks/lead", dependencies=[Depends(rate_limit)])
def webhook(body: LeadIn, bg: BackgroundTasks, token: str = ""):
    """Inbound webhook for n8n / Zapier / Make / form tools: POST JSON with ?token=WEBHOOK_TOKEN."""
    if not hmac.compare_digest(token, settings.webhook_token):
        raise HTTPException(403, "Invalid webhook token.")
    lead = service.create_lead(**body.model_dump(), source="webhook")
    bg.add_task(service.run_pipeline, lead["id"])
    return {"ok": True, "id": lead["id"]}


@app.get("/api/leads", dependencies=[Depends(owner)])
def leads(status: str | None = None):
    return service.list_leads(status)


@app.post("/api/leads", dependencies=[Depends(owner)])
def add_lead(body: LeadIn):
    return service.create_lead(**body.model_dump(), source="manual")


@app.get("/api/leads/{lead_id}", dependencies=[Depends(owner)])
def lead(lead_id: int):
    return errors(service.get_lead, lead_id)


@app.post("/api/leads/{lead_id}/run", dependencies=[Depends(owner)])
def run(lead_id: int, bg: BackgroundTasks):
    current = errors(service.get_lead, lead_id)
    if current["status"] == "running":
        raise HTTPException(409, "The agents are already working on this lead.")
    bg.add_task(service.run_pipeline, lead_id)
    return {"ok": True}


@app.post("/api/leads/{lead_id}/approve", dependencies=[Depends(owner)])
def approve(lead_id: int, body: Approve):
    return errors(service.approve, lead_id, body.proposal)


@app.post("/api/leads/{lead_id}/reject", dependencies=[Depends(owner)])
def reject(lead_id: int):
    return errors(service.reject, lead_id)


@app.get("/api/outbox", dependencies=[Depends(owner)])
def outbox():
    return service.outbox()


@app.get("/api/stats", dependencies=[Depends(owner)])
def stats():
    return service.stats()


@app.post("/api/automation/run", dependencies=[Depends(owner)])
def run_automations(days_ahead: float = 0):
    """Run due follow-ups now. days_ahead lets the demo fast-forward time to see the automation fire."""
    return {"processed": service.run_due_tasks(now() + timedelta(days=min(max(days_ahead, 0), 30)))}


@app.get("/api/model", dependencies=[Depends(owner)])
def model_report():
    return json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {"available": False}


@app.get("/api/connect", dependencies=[Depends(owner)])
def connect_info(request: Request):
    base = str(request.base_url).rstrip("/")
    return {"webhook": f"{base}/api/hooks/lead?token={settings.webhook_token}", "mcp": f"{base}/mcp/"}


class MCPAuth:
    """Only the logged-in owner (Bearer JWT) can use the HTTP MCP endpoint."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            auth = dict(scope["headers"]).get(b"authorization", b"").decode()
            try:
                jwt.decode(auth.removeprefix("Bearer "), settings.jwt_secret, algorithms=["HS256"])
            except Exception:
                await send({"type": "http.response.start", "status": 401, "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body", "body": b'{"detail":"MCP needs Authorization: Bearer <login token>"}'})
                return
        await self.app(scope, receive, send)


mcp.settings.streamable_http_path = "/"
# DNS-rebinding protection targets unauthenticated local servers; this endpoint requires a Bearer token instead,
# and the public hostname (Render, custom domain) isn't known in advance.
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402
mcp.settings.transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
app.mount("/mcp", MCPAuth(mcp.streamable_http_app()))

if DIST.exists():
    app.mount("/", StaticFiles(directory=DIST, html=True), name="site")
