"""Exercise real STDIO discovery, query receipts and failures against the managed RI service."""
import asyncio
import json
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main(project):
    script = Path(__file__).resolve().parents[1] / "backend/cli.py"
    config = StdioServerParameters(command=sys.executable, args=["-IB",str(script),"mcp",project])
    async with stdio_client(config) as streams, ClientSession(*streams) as client:
        await client.initialize()
        tools = await client.list_tools()
        assert sorted(t.name for t in tools.tools) == ["ri_context", "ri_snapshot"]
        print([t.name for t in tools.tools])
        guide = await client.call_tool("ri_snapshot", {})
        assert not guide.is_error
        info = json.loads(guide.content[0].text)
        print(info)
        assert info["project_id"] == project and info["health"] == "ready"
        pin = {k:info["snapshot"][k] for k in ("snapshot_hash","snapshot_sequence")}
        for op, name, extra, fail in [
            ("summary", "", {}, False),
            ("evidence", "ri_live_pipeline_livegraphifypipeline_reconcile_live:calls:ri_live_pipeline_run_graphify_update@ri%2Flive_pipeline.py", {}, False),
            ("def", "run_graphify_update", {}, False),
            ("def", "../outside", {}, True),
            ("def", "zzMissingXYZ", {}, True),
            ("def", "run_graphify_update", {"snapshot_sequence":999999}, True),
            ("summary", "", {"snapshot_hash":"x"}, True),
            ("summary", "extra", {}, True),
            ("pr_review", "", {}, True),
        ]:
            args = dict(pin, operation=op, name=name)
            args.update(extra)
            res = await client.call_tool("ri_context",args)
            print(op,name,res.is_error,res.content[0].text[:260],flush=True)
            assert res.is_error == fail
            if not fail:
                data = json.loads(res.content[0].text)
                assert data["snapshot"] == info["snapshot"]
                assert data["project_id"] == project
                if op=="evidence":
                    item = data["data"]["assertion"]
                    assert item["evidence_id"] == name and item["source_locations"] == ["L293"]
                    assert item["source_file"] == "ri/live_pipeline.py" and data["data"]["direct"]
                if op=="def":
                    assert data["data"]["outcome"] == "ok" and "live_pipeline.py" in data["data"]["text"]
        print("MCP passed")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
