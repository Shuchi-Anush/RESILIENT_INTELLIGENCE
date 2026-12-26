"""Windows entry point. Extend the product's job supervisor without forking it."""
import argparse
from contextlib import redirect_stdout
import hashlib
from http.client import HTTPConnection, HTTPException
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "frontend"
API = ROOT / "backend"
RUNTIME = "recovery133"
PORTS = (8153, 3000)
sys.path.insert(0, str(WEB / "scripts"))
import ri_launcher as managed
sys.path.pop(0)


def node_path():
    binary = shutil.which("node")
    version = (WEB / ".nvmrc").read_text().strip()
    if not binary:
        raise RuntimeError(f"Use Node {version} on PATH")
    info = subprocess.check_output([binary, "-p", "JSON.stringify([process.execPath,process.versions.node])"],
                                   cwd=WEB, timeout=15)
    path, actual = json.loads(info)
    if actual != version:
        raise RuntimeError(f"Expected Node {version}, found {actual}. Select the correct version and retry.")
    return Path(path).resolve(strict=True)


def install(offline):
    if sys.version_info[:3] != (3, 12, 16):
        raise RuntimeError("Use Python 3.12.16")
    node = node_path()
    npm = node.parent / "node_modules/npm/bin/npm-cli.js"
    if not npm.is_file() or not shutil.which("uv"):
        raise RuntimeError("Provide uv and a Node installation with bundled npm")
    cache = managed.plain_path(ROOT / ".cache")
    venv = managed.plain_path(API / ".venv")
    env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(venv), UV_CACHE_DIR=str(cache / "uv"),
               UV_LINK_MODE="copy", UV_CONCURRENT_BUILDS="1", UV_CONCURRENT_INSTALLS="2",
               npm_config_cache=str(cache / "npm"), npm_config_audit="false", npm_config_fund="false")
    options = ["--offline"] if offline else []
    if venv.exists() and not (venv / "Scripts/python.exe").is_file():
        raise RuntimeError("Incomplete backend environment. Preserve it and use a clean checkout.")
    subprocess.run(["uv", "--no-config", *options, "sync", "--frozen", "--no-python-downloads",
                    "--python", sys.executable, "--all-extras", *(["--check"] if venv.exists() else [])],
                   cwd=API, env=env, check=True)
    subprocess.run([venv / "Scripts/python.exe", "-IB", __file__, "verify-python"], check=True)
    if not managed.plain_path(WEB / "node_modules").exists():
        subprocess.run([node, npm, "ci", "--engine-strict", *options], cwd=WEB, env=env, check=True)
    subprocess.run([node, npm, "ls", "--all", "--offline"], cwd=WEB, env=env,
                   stdout=subprocess.DEVNULL, check=True)
    check_dependencies()
    print("Locked Extended environment and frontend package inventory verified. Run .\\ri.ps1 start")


def check_dependencies():
    locked = json.loads((WEB / "package-lock.json").read_bytes())["packages"]
    packages = json.loads((WEB / "node_modules/.package-lock.json").read_bytes())["packages"]
    for name, meta in packages.items():
        if not name.startswith("node_modules/") or ".." in Path(name).parts or name not in locked:
            raise ValueError(f"Unexpected npm package path {name}")
        installed = json.loads(managed.plain_path(WEB / name / "package.json").read_bytes())
        if not (installed["version"] == meta["version"] == locked[name]["version"]
                and locked[name].get("integrity") == meta.get("integrity")):
            raise ValueError(f"Dependency differs from lock at {name}")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checksum(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def tree(path, ignored=()):
    """Hash every served file and dependency, refusing traversal through links."""
    entries = {}

    def visit(parent):
        with os.scandir(parent) as items:
            for item in items:
                if parent == path and item.name in ignored:
                    continue
                if item.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise ValueError(f"Unsupported linked build input {item.path}")
                if item.is_dir():
                    visit(Path(item.path))
                else:
                    entries[Path(item.path).relative_to(path).as_posix()] = digest(Path(item.path))

    visit(managed.plain_path(path))
    return checksum(entries)


def outputs(bundle):
    return checksum([tree(bundle, {".next"}), tree(bundle / ".next", {"cache", "trace", "trace-build"})])


class CachedLaunch(managed.Launch):
    def production(self, node, next_cli, env):
        check_dependencies()
        receipt = managed.plain_path(self.case / "production.json")
        inputs = checksum([managed.fingerprint(WEB), digest(Path(node)), tree(WEB / "node_modules"),
                           digest(Path(__file__)), digest(Path(managed.__file__)), env["RI_API_BACKEND_URL"]])
        if receipt.is_file():
            try:
                record = json.loads(receipt.read_bytes())
                owner = record["launch"]
                if record["inputs"] == inputs and re.fullmatch("[0-9a-f]{12}", owner):
                    bundle = managed.plain_path(WEB / "tmp/ri-015-builds" / owner)
                    if outputs(bundle) == record["outputs"]:
                        identity = (bundle / ".next/BUILD_ID").read_text().strip()
                        if identity and identity == record["build_id"]:
                            self.publish(build_id=identity, bundle_dir=str(bundle), build_reused=True,
                                         build_input_sha256=inputs, build_output_sha256=record["outputs"])
                            return bundle
            except (KeyError, TypeError, ValueError, OSError):
                # A partial or invalid receipt is a cache miss, never a usable build.
                pass
        bundle = super().production(node, next_cli, env)
        output = outputs(bundle)
        managed.save(receipt, {"launch": self.spec["id"], "build_id": self.state["build_id"],
                               "inputs": inputs, "outputs": output})
        self.publish(build_reused=False, build_input_sha256=inputs, build_output_sha256=output)
        return bundle


def status():
    state = managed.read_state(managed.case_path(RUNTIME))
    if not state:
        print('{"phase":"not_started"}')
        return 0
    details = {k: state[k] for k in ("id", "phase", "profile", "backend_url", "frontend_url", "build_id",
                                     "build_reused", "logs", "error", "child_exit_codes") if k in state}
    if state["phase"] == "ready":
        owners = [state["supervisor"], *[state["children"][key] for key in ("frontend", "backend")]]
        details["owned"] = all(managed.process_identity(p["pid"]) == p for p in owners)
        for port, name in zip(PORTS, ("api", "proxy")):
            connection = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                connection.request("GET", "/api/status")
                response = connection.getresponse()
                details[name] = response.status == 200 and isinstance(json.loads(response.read()), dict)
            except (OSError, ValueError, HTTPException):
                details[name] = False
            finally:
                connection.close()
        if not all(details[key] for key in ("owned", "api", "proxy")):
            details["phase"] = "unhealthy"
    print(json.dumps(details, indent=2))
    return int(details["phase"] not in {"ready", "stopped"})


def main():
    # Point both internal Windows subprocesses back at this entry point.
    managed.SCRIPT = Path(__file__).resolve()
    managed.Launch = CachedLaunch
    if sys.argv[1] in {"supervise", "backend"}:
        return managed.main()
    if sys.argv[1:] == ["verify-python"]:
        _, site, check = managed.runtime_checks()
        print(check(site()))
        return 0
    parser = argparse.ArgumentParser(prog=".\\ri.ps1")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("install").add_argument("--offline", action="store_true")
    commands.add_parser("status")
    commands.add_parser("stop")
    start = commands.add_parser("start")
    start.add_argument("--import-root", action="append", type=Path, default=[])
    start.add_argument("--ollama-model", default="")
    start.add_argument("--ollama-port", type=int, default=11434)
    start.add_argument("--redis", default="")
    args = parser.parse_args()
    if args.action == "install":
        install(args.offline)
        return 0
    if args.action == "status":
        return status()
    case = managed.case_path(RUNTIME)
    if args.action == "stop":
        before = managed.read_state(case)
        managed.request_stop(case)
        if before.get("phase") == "ready":
            state = managed.read_state(case)
            exits = state.get("child_exit_codes", {})
            if (state.get("id") != before["id"] or state["phase"] != "stopped" or state.get("remaining_job_members")
                    or exits.get("backend") != 0 or exits.get("frontend") not in {0, 130}):
                raise RuntimeError("Clean shutdown unconfirmed. Inspect launcher state and logs.")
            managed.check_ports(*PORTS)
        return status()
    if not args.import_root:
        folder = managed.plain_path(ROOT / "repositories")
        folder.mkdir(exist_ok=True)
        args.import_root.append(folder)
    args.import_roots = [str(managed.plain_path(p.absolute())) for p in args.import_root]
    del args.import_root
    args.node = str(node_path())
    args.runtime, args.mode, args.profile, args.seed = RUNTIME, "prod", "extended", "none"
    args.backend_port, args.frontend_port = PORTS
    args.timeout = 420
    print("Import roots:", *args.import_roots, flush=True)
    with redirect_stdout(io.StringIO()):
        managed.start(args)
    code = status()
    print("To stop: .\\ri.ps1 stop")
    return code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1)
