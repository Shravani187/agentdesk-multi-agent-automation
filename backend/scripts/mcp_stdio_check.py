"""Protocol-level check of the local stdio MCP server (what Claude Desktop uses).
Spawns `python -m app.mcp_server`, lists tools and calls each one. Usage (from backend/): python scripts/mcp_stdio_check.py"""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

TMP = tempfile.mkdtemp()


async def main():
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{TMP}/stdio.db", "SEED_DEMO": "false", "LLM_API_KEY": "", "TRIAGE_BACKEND": "rules",
           "FETCH_WEBSITES": "false", "FX_SOURCE_URL": ""}
    # create the demo workspace in the temporary database first
    os.environ.update(env)
    from app.db import init_db
    from app.main import demo_ws
    init_db()
    demo_ws()
    params = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp_server"], env=env)
    results = []
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = {t.name for t in (await s.list_tools()).tools}
        results.append(("tools/list", tools == {"list_leads", "get_lead", "create_lead", "run_agents", "approve_proposal", "pipeline_stats"}, sorted(tools)))

        async def call(name, args):
            res = await s.call_tool(name, args)
            data = res.structuredContent.get("result", res.structuredContent) if res.structuredContent else (json.loads(res.content[0].text) if res.content and not res.isError else None)
            return res.isError, data, (res.content[0].text if res.content else "")

        err, lead, _ = await call("create_lead", {"name": "Stdio Test", "email": "stdio@example.com", "message": "Please build a simple one-page landing page for our bakery. Budget is $1,000 and we need it in 3 weeks."})
        results.append(("create_lead", not err and lead["source"] == "mcp", lead and lead["id"]))
        err, ran, _ = await call("run_agents", {"lead_id": lead["id"]})
        results.append(("run_agents", not err and ran["status"] == "awaiting_approval", ran and ran["status"]))
        err, got, _ = await call("get_lead", {"lead_id": lead["id"]})
        results.append(("get_lead", not err and got["facts"]["proposal_type"] == "quotation", got and got["facts"]["proposal_type"]))
        err, lst, _ = await call("list_leads", {})
        results.append(("list_leads", not err and any(l["id"] == lead["id"] for l in lst), len(lst or [])))
        err, _, text = await call("approve_proposal", {"lead_id": lead["id"], "edited_proposal": "Total $5. Reply."})
        results.append(("approve_proposal rejects invalid edit", err and "critical" in text, text[:80]))
        err, ok, _ = await call("approve_proposal", {"lead_id": lead["id"]})
        results.append(("approve_proposal", not err and ok["status"] == "sent", ok and ok["status"]))
        err, _, text = await call("approve_proposal", {"lead_id": lead["id"]})
        results.append(("duplicate approval refused", err, text[:80]))
        err, st, _ = await call("pipeline_stats", {})
        results.append(("pipeline_stats", not err and st["follow_ups_scheduled"] == 1, st))
        err, _, text = await call("get_lead", {"lead_id": 99999})
        results.append(("unknown lead id", err, text[:60]))
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  stdio {name}  {detail}")
    print(f"\n{sum(r[1] for r in results)}/{len(results)} stdio MCP checks passed")
    return all(r[1] for r in results)


sys.exit(0 if asyncio.run(main()) else 1)
