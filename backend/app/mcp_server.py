"""MCP server: lets any MCP client (Claude Desktop, Cursor, another agent) work the caller's own pipeline.

stdio:  python -m app.mcp_server  (workspace: MCP_WORKSPACE_EMAIL, default the demo workspace)
HTTP:   mounted by the API at /mcp (streamable HTTP). Requires 'Authorization: Bearer <login token>' and an allowed Host.
Every tool goes through the same service layer as the dashboard, so validation, spam blocks and approval rules
can't be bypassed here.
"""
import os

from mcp.server.fastmcp import Context, FastMCP
from sqlalchemy import select

from . import service
from .auth import workspace_from
from .config import settings
from .db import SessionLocal, Workspace

mcp = FastMCP("AgentDesk", instructions="Tools for a freelancer's lead-to-proposal pipeline. Proposals are only sent after approve_proposal, "
                                        "which re-validates the draft and refuses spam or blocked drafts.")


def _ws(ctx: Context) -> int:
    try:
        req = ctx.request_context.request
    except (ValueError, AttributeError, LookupError):  # called outside an MCP request (stdio or in-process)
        req = None
    if req is not None:  # HTTP transport: the token decides the workspace
        ws = workspace_from(req.headers.get("authorization", ""))
        if ws is None:
            raise PermissionError("Missing or invalid token")
        return ws
    email = os.environ.get("MCP_WORKSPACE_EMAIL", settings.demo_email)  # stdio: local, trusted process
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).where(Workspace.email == email))
        if not ws:
            raise PermissionError(f"No workspace for {email}")
        return ws.id


@mcp.tool()
def list_leads(ctx: Context, status: str | None = None) -> list[dict]:
    """List your leads, newest first. Optional status: new, running, awaiting_approval, blocked, sent, followed_up, spam, rejected."""
    return service.list_leads(_ws(ctx), status)


@mcp.tool()
def get_lead(lead_id: int, ctx: Context) -> dict:
    """Full details of one of your leads: message, triage, budget/pricing facts, proposal, review and agent trace."""
    return service.get_lead(_ws(ctx), lead_id)


@mcp.tool()
def create_lead(name: str, email: str, message: str, ctx: Context, company: str = "", website: str = "") -> dict:
    """Add a new lead (for example from an email or a call note)."""
    if not (2 <= len(name) <= 120 and "@" in email and 10 <= len(message) <= 3000):
        raise ValueError("name 2-120 chars, a valid email and a 10-3000 char message are required")
    return service.create_lead(_ws(ctx), name, email, message, company, website, source="mcp")


@mcp.tool()
def run_agents(lead_id: int, ctx: Context, fresh: bool = False, instructions: str = "") -> dict:
    """Run triage -> research -> writer -> reviewer on a lead. fresh=True bypasses cached replies; instructions (e.g. 'shorter')
    guide the writer. Refused for sent, followed-up, spam or rejected leads."""
    return service.run_pipeline(_ws(ctx), lead_id, fresh, instructions[:500])


@mcp.tool()
def approve_proposal(lead_id: int, ctx: Context, edited_proposal: str | None = None) -> dict:
    """Send the proposal (simulated in the demo) and schedule one follow-up. The text is re-validated: drafts with
    critical issues, spam and already-sent leads are refused."""
    try:
        return service.approve(_ws(ctx), lead_id, edited_proposal)
    except service.Invalid as e:
        raise ValueError(f"{e} Issues: " + "; ".join(i["message"] for i in e.issues))


@mcp.tool()
def pipeline_stats(ctx: Context) -> dict:
    """Your counts by status, firm-quote value (not revenue) and scheduled follow-ups."""
    return service.stats(_ws(ctx))


@mcp.resource("agentdesk://catalog")
def catalog() -> str:
    """Service catalog and pricing rules used by the writer agent."""
    from .catalog import SERVICES, describe
    return "\n".join(describe(k) for k in SERVICES)


if __name__ == "__main__":
    from .db import init_db
    init_db()
    mcp.run()
