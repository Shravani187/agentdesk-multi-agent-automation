"""MCP server: lets any MCP client (Claude Desktop, Cursor, another agent) work the sales pipeline.

Run over stdio:  python -m app.mcp_server
Over HTTP:       mounted by the API at /mcp (streamable HTTP), protected by the owner token.
"""
from mcp.server.fastmcp import FastMCP

from . import service

mcp = FastMCP("AgentDesk", instructions="Tools for a freelancer's lead-to-proposal pipeline. Proposals are only sent after approve_proposal.")


@mcp.tool()
def list_leads(status: str | None = None) -> list[dict]:
    """List leads, newest first. Optional status filter: new, running, awaiting_approval, sent, followed_up, spam, rejected."""
    return service.list_leads(status)


@mcp.tool()
def get_lead(lead_id: int) -> dict:
    """Full lead details: message, triage labels, research notes, quote, proposal draft, review and agent trace."""
    return service.get_lead(lead_id)


@mcp.tool()
def create_lead(name: str, email: str, message: str, company: str = "", website: str = "") -> dict:
    """Add a new lead (for example from an email or a call note)."""
    return service.create_lead(name, email, message, company, website, source="mcp")


@mcp.tool()
def run_agents(lead_id: int) -> dict:
    """Run the triage -> research -> writer -> reviewer agents on a lead and return the result."""
    return service.run_pipeline(lead_id)


@mcp.tool()
def approve_proposal(lead_id: int, edited_proposal: str | None = None) -> dict:
    """Human approval step: send the proposal and schedule a follow-up. Optionally replace the text first."""
    return service.approve(lead_id, edited_proposal)


@mcp.tool()
def pipeline_stats() -> dict:
    """Counts by status, open pipeline value (USD) and scheduled follow-ups."""
    return service.stats()


@mcp.resource("agentdesk://catalog")
def catalog() -> str:
    """Service catalog and pricing rules used by the writer agent."""
    from .catalog import SERVICES, describe
    return "\n".join(describe(k) for k in SERVICES)


if __name__ == "__main__":
    from .db import init_db
    init_db()
    mcp.run()
