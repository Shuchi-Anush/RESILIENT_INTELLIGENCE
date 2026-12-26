"""RI local clients use only the managed service. No file or ledger fallback."""
import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import sys
import time


def api(path, body=None):
    conn = HTTPConnection("127.0.0.1", 8153, timeout=45)
    try:
        conn.request("POST" if body is not None else "GET", "/api/projects" + path,
                     json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
        res = conn.getresponse()
        data = json.loads(res.read())
        if res.status >= 400:
            raise ValueError(f"HTTP {res.status}: {str(data.get('detail', 'request failed'))[:400]}")
        return data
    finally:
        conn.close()


def scope(project):
    if not re.fullmatch("[0-9a-f]{12}", project):
        raise ValueError("Invalid project id")
    return "/" + project


def wait(path, job):
    deadline = time.monotonic() + 240
    while job["state"] in ("queued", "running"):
        if time.monotonic() >= deadline:
            raise TimeoutError("Check job status before retrying")
        time.sleep(.25)
        job = api(path + "/" + job["id"])
    if job["state"] not in ("complete", "succeeded"):
        raise ValueError(job.get("error") or job["state"])
    return job


def pin(guide):
    if guide["health"] != "ready" or not guide["snapshot"]:
        raise ValueError("Index the project and check its health first")
    return {k: guide["snapshot"][k] for k in ("snapshot_sequence", "snapshot_hash")}


def read(project, binding, kind, **params):
    data = api(scope(project) + "/v1/context", dict(binding, kind=kind, **params))
    if data["project_id"] != project or any(data["snapshot"][k] != v for k, v in binding.items()):
        raise ValueError("Response identity mismatch")
    return data


def review(project, expected_head):
    """Read a disposable review checkout against an already indexed RI base."""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", expected_head):
        raise ValueError("Use a complete expected Git head")
    prefix = scope(project)
    expected = pin(api(prefix + "/v1/guide"))
    git = api(prefix + "/git")
    if git["state"] != "available" or git["head"] != expected_head:
        raise ValueError("Review checkout does not match the expected Git head")
    impact = api(prefix + "/change-impact")
    if any(impact["snapshot"][key] != value for key, value in expected.items()):
        raise ValueError("Committed project changed while preparing the review")
    if pin(api(prefix + "/v1/guide")) != expected or api(prefix + "/git")["head"] != expected_head:
        raise ValueError("Review identities changed. Read the current guide and Git head again")
    return {"project_id": project, "review_kind": "local_source_impact", "git_head": expected_head,
            "committed_snapshot": impact["snapshot"], "impact": impact}


def serve(project):
    from mcp.server.mcpserver import MCPServer
    from typing import Literal

    prefix = scope(project)
    server = MCPServer("RI local snapshot v1")

    @server.tool()
    def ri_snapshot() -> dict:
        """Read current project identity before requesting context. No refresh."""
        guide = api(prefix + "/v1/guide")
        return {key: guide[key] for key in ("version", "project_id", "snapshot", "health", "freshness", "next_step")}

    @server.tool()
    def ri_context(snapshot_hash: str, snapshot_sequence: int,
                   operation: Literal["summary", "research", "evidence", "query", "explain", "def", "affected",
                                      "callers", "callees", "path", "importers"], name: str = "", target: str = "") -> dict:
        """Read committed evidence or structural hints. Verify important claims against cited source."""
        binding = dict(snapshot_hash=snapshot_hash, snapshot_sequence=snapshot_sequence)
        if (not re.fullmatch("[a-f0-9]{64}", snapshot_hash) or snapshot_sequence < 1
                or (operation == "path") != bool(target) or (operation in {"summary", "research"}) == bool(name)):
            raise ValueError("Invalid snapshot or selector arity")
        for value in (name, target):
            if len(value) > 512 or re.search(r"(^[-/]|\\|\.\.|[\x00-\x1f]|^[a-zA-Z]:/|://)", value):
                raise ValueError("Use a bounded repository selector")
        if operation in {"summary", "research"}:
            result = read(project, binding, operation)
        elif operation == "evidence":
            result = read(project, binding, "evidence", evidence_id=name)
        else:
            result = read(project, binding, "query", query=dict(operation=operation, name=name, target=target or None))
            answer = result["data"]
            if answer["outcome"] != "ok" or not answer["text"].strip():
                raise ValueError("Unresolved selector: " + answer["outcome"])
        if result["freshness"] != "current" or len(json.dumps(result)) > 24000:
            raise ValueError("Source changed, unavailable or response too large. Refresh or narrow the request.")
        return result

    server.run(transport="stdio")


def main():
    parser = argparse.ArgumentParser(description="RI · inspect and refresh a local repository")
    import tomllib
    # The MCP host runs this file with -I, without the backend on sys.path.
    with Path(__file__).with_name("pyproject.toml").open("rb") as metadata:
        version = tomllib.load(metadata)["project"]["version"]
    parser.add_argument("--version", action="version", version=f"RESILIENT INTELLIGENCE {version}")
    commands = parser.add_subparsers(dest="command", required=True)
    for action in ("projects", "capabilities"):
        commands.add_parser(action)
    commands.add_parser("example", help="Create and index a private copy of the recorded RI repository subset")
    commands.add_parser("import").add_argument("directory", type=Path)
    for action in ("guide", "changes", "index", "refresh", "watch", "unwatch", "report",
                   "summary", "research", "architecture", "query", "review", "ask", "evidence", "mcp"):
        cmd = commands.add_parser(action)
        cmd.add_argument("project")
        if action == "query":
            cmd.add_argument("operation")
            cmd.add_argument("name", nargs="?")
            cmd.add_argument("target", nargs="?")
        if action == "ask":
            cmd.add_argument("question")
            cmd.add_argument("--ollama", action="store_true")
        if action == "evidence":
            cmd.add_argument("evidence_id")
        if action == "review":
            cmd.add_argument("expected_head")
    args = parser.parse_args()
    action = args.command
    if action == "projects":
        return api("")
    if action == "capabilities":
        return api("/v1/capabilities")
    if action == "example":
        import hashlib
        from zipfile import ZipFile
        from uuid import uuid4
        root = Path(__file__).resolve().parents[1]
        scripts = root / "scripts"
        manifest = json.loads((scripts / "review-source.json").read_bytes())
        target = root / "repositories" / ("review-" + uuid4().hex[:8])
        if not (root / "repositories").is_dir() or target.parent.resolve() != target.parent:
            raise ValueError("Start the service with its default local import directory first")
        api("/v1/capabilities")
        target.mkdir()
        with ZipFile(scripts / "review-source.zip") as archive:
            for name, entry in manifest["sources"].items():
                if not re.fullmatch(r"(ri|tests)/\w+\.py", name):
                    raise ValueError("Invalid review corpus path")
                content = archive.read(name)
                if hashlib.sha256(content).hexdigest() != entry["sha256"]:
                    raise ValueError("Review source hash mismatch")
                (target / name).parent.mkdir(exist_ok=True)
                with (target / name).open("xb") as output:
                    output.write(content)
        project = api("", {"path": str(target)})
        path = scope(project["id"]) + "/operations"
        wait(path, api(path, {"kind":"index"}))
        return dict(project=project["id"], directory=str(target), revision=manifest["revision"],
                    next="Read the report, then ask Who calls run_graphify_update?")
    if action == "import":
        return api("", {"path": str(args.directory.absolute())})
    prefix = scope(args.project)
    if action == "mcp":
        return serve(args.project)
    if action == "review":
        return review(args.project, args.expected_head)
    if action == "changes":
        return api(prefix + "/changes")
    if action in ("watch", "unwatch"):
        return api(prefix + "/watch/start", {"auto_reconcile": True}) if action == "watch" else api(prefix + "/watch/stop", {})
    if action in ("index", "refresh"):
        path = prefix + "/operations"
        return wait(path, api(path, {"kind": action}))
    guide = api(prefix + "/v1/guide")
    if action == "guide":
        return guide
    binding = pin(guide)
    if action == "ask":
        path = prefix + "/answers"
        result = wait(path, api(path, dict(question=args.question, provider="ollama" if args.ollama else "structural")))["result"]
        if not result["snapshot"] or any(result["snapshot"][k] != v for k, v in binding.items()):
            raise ValueError("Snapshot unavailable or changed. Recheck the guide.")
        return dict(project_id=args.project, **result)
    options = {}
    if action == "query":
        options["query"] = dict(operation=args.operation, name=args.name, target=args.target)
    if action == "evidence":
        options["evidence_id"] = args.evidence_id
    return read(args.project, binding, action, **options)


if __name__ == "__main__":
    try:
        value = main()
        if value is not None:
            print(json.dumps(value, indent=2))
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        sys.exit(1)
