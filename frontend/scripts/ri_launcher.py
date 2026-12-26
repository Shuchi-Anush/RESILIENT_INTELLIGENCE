"""Local Windows launcher. Own the server process tree for its full lifetime."""

import argparse
from ctypes import POINTER, WinDLL, Structure, byref, c_size_t, c_ulonglong, c_longlong, create_unicode_buffer, get_last_error, sizeof
from ctypes import wintypes
import hashlib
from http.client import HTTPConnection, HTTPException
import json
from importlib.util import find_spec
import msvcrt
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep
from urllib.parse import urlsplit
from uuid import uuid4


FRONTEND = Path(__file__).resolve().parents[1]
BACKEND = FRONTEND.with_name("backend")
SCRIPT = Path(__file__).resolve()
KERNEL = WinDLL("kernel32", use_last_error=True)


def runtime_checks():
    sys.path.insert(0, str(BACKEND))
    try:
        from runtime_identity import EXTENDED_IMPORTS, qualified_site, verify_graphify
    finally:
        sys.path.pop(0)
    return EXTENDED_IMPORTS, qualified_site, verify_graphify


class BasicJobLimits(Structure):
    _fields_ = [
        ("process_time", c_longlong), ("job_time", c_longlong), ("flags", wintypes.DWORD),
        ("min_working_set", c_size_t), ("max_working_set", c_size_t), ("process_limit", wintypes.DWORD),
        ("affinity", c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD),
    ]


class JobLimits(Structure):
    _fields_ = [
        ("basic", BasicJobLimits), ("io_counters", c_ulonglong * 6),
        ("process_memory", c_size_t), ("job_memory", c_size_t),
        ("peak_process_memory", c_size_t), ("peak_job_memory", c_size_t),
    ]


def kernel(name, argtypes, restype):
    fn = getattr(KERNEL, name)
    fn.argtypes = argtypes
    fn.restype = restype
    return fn


def windows_error(action):
    raise OSError(get_last_error(), action)


def process_identity(pid, *, allow_access_denied=False):
    """Return the executable and actual creation FILETIME for a running PID."""
    open_process = kernel("OpenProcess", [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE)
    handle = open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        err = get_last_error()
        if err == 87:  # ERROR_INVALID_PARAMETER, PID no longer exists
            return None
        if err == 5 and allow_access_denied:
            return {"pid": pid, "access_denied": True}
        windows_error("Cannot inspect process ownership")
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        get_times = KERNEL.GetProcessTimes
        get_times.argtypes = [wintypes.HANDLE, *(POINTER(wintypes.FILETIME) for _ in range(4))]
        get_times.restype = wintypes.BOOL
        if not get_times(handle, *(byref(item) for item in times)):
            windows_error("Cannot verify process creation time")
        if times[1].dwHighDateTime or times[1].dwLowDateTime:
            return None
        image = create_unicode_buffer(32768)
        length = wintypes.DWORD(len(image))
        query = kernel("QueryFullProcessImageNameW", [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                       POINTER(wintypes.DWORD)], wintypes.BOOL)
        if not query(handle, 0, image, byref(length)):
            windows_error("Cannot verify process executable")
        return {"pid": pid, "created_filetime": (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime,
                "executable": os.path.normcase(image.value)}
    finally:
        kernel("CloseHandle", [wintypes.HANDLE], wintypes.BOOL)(handle)


def owned_job():
    """Assign the supervisor to a kill-on-close job before spawning anything."""
    create = kernel("CreateJobObjectW", [wintypes.LPVOID, wintypes.LPCWSTR], wintypes.HANDLE)
    handle = create(None, None)
    if not handle:
        windows_error("Cannot create launcher job")
    limits = JobLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    set_limits = kernel("SetInformationJobObject", [wintypes.HANDLE, wintypes.INT, wintypes.LPVOID,
                        wintypes.DWORD], wintypes.BOOL)
    current = kernel("GetCurrentProcess", [], wintypes.HANDLE)()
    assign = kernel("AssignProcessToJobObject", [wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL)
    if not set_limits(handle, 9, byref(limits), sizeof(limits)) or not assign(handle, current):
        windows_error("Cannot establish owned Windows process tree")
    # The supervisor retains the non-inheritable handle for its lifetime.
    return handle


def plain_path(path):
    for item in (path, *path.parents):
        if item.exists() or item.is_symlink():
            info = item.lstat()
            if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"Linked launcher path is unsupported: {item}")
    return path


def save(path, payload):
    temp = path.with_suffix(".pending")
    temp.write_text(json.dumps(payload, indent=2), encoding="utf8")
    temp.replace(path)


def case_path(name):
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name):
        raise ValueError("RuntimeName must contain 1–40 alphanumeric, underscore or hyphen characters")
    return plain_path(BACKEND / "runtime" / name)


def inputs(frontend):
    for name in (".nvmrc", "package.json", "package-lock.json", "next.config.ts", "next-env.d.ts",
                 "tsconfig.json", "postcss.config.mjs", "eslint.config.mjs"):
        path = frontend / name
        if path.is_file():
            yield plain_path(path)
    for directory in ("src", "public"):
        source = frontend / directory
        if not source.exists():
            continue
        for parent, dirs, files in source.walk(follow_symlinks=False):
            for name in dirs + files:
                path = plain_path(parent / name)
                if path.is_file():
                    yield path


def fingerprint(frontend):
    return {path.relative_to(frontend).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in inputs(frontend)}


def child_env(spec, case):
    env = os.environ.copy()
    for name in ("RI_LAUNCH_CONFIG", "RI_DATABASE_URL", "RI_VERIFICATION_ROOT", "PYTHONPATH",
                 "GRAPHIFY_API_KEY", "RI_REDIS_URL", "RI_IMPORT_ROOTS", "RI_OLLAMA_MODEL", "RI_OLLAMA_PORT"):
        env.pop(name, None)
    for name in ("corpus", "data", "projects", "tmp", "cfg", "cache", "mpl", "home"):
        plain_path(case / name).mkdir(exist_ok=True)
    env.update(
        HOME=str(case / "home"), USERPROFILE=str(case / "home"), RI_CODEBASE_PATH=str(case / "corpus"),
        RI_DATA_DIR=str(case / "data"), RI_DATABASE_PATH=str(case / "data/ri_ledger.db"),
        RI_PROJECTS_DIR=str(case / "projects"), RI_BACKEND_DIR=str(BACKEND),
        RI_API_BACKEND_URL=f"http://127.0.0.1:{spec['backend_port']}",
        RI_PYTHON_BIN=sys.executable, RI_GRAPHIFY_DIR=str(Path(sys.prefix) / "Lib/site-packages"),
        PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", GRAPHIFY_BACKEND="none",
        GRAPHIFY_ALLOW_LOCAL_PROVIDERS="0", GRAPHIFY_QUERY_LOG_DISABLE="1", GRAPHIFY_OUT="graphify-out",
        GRAPHIFY_NO_AUTO_REFRESH="1", TEMP=str(case / "tmp"), TMP=str(case / "tmp"),
        XDG_CONFIG_HOME=str(case / "cfg"), XDG_CACHE_HOME=str(case / "cache"),
        MPLCONFIGDIR=str(case / "mpl"), MPLBACKEND="Agg", GIT_OPTIONAL_LOCKS="0",
        GIT_CEILING_DIRECTORIES=str(case), NO_PROXY="127.0.0.1,localhost", RI_LAUNCH_BUILD="1",
        RI_REDIS_ENABLED="1" if spec["redis"] else "0", NEXT_TELEMETRY_DISABLED="1",
    )
    if spec["redis"]:
        env["RI_REDIS_URL"] = spec["redis"]
    if spec.get("ollama_model"):
        env["RI_OLLAMA_MODEL"] = spec["ollama_model"]
        env["RI_OLLAMA_PORT"] = str(spec.get("ollama_port", 11434))
        env["OLLAMA_NO_CLOUD"] = "1"
    corpus = case / "corpus"
    roots = [plain_path(Path(root).absolute()) for root in spec["import_roots"]]
    if any(not root.is_dir() or os.pathsep in str(root) for root in roots):
        raise ValueError("Each approved import root must be an existing directory with an unambiguous path")
    if spec["seed"] != "none":
        if not any(corpus.iterdir()):
            if spec["seed"] == "sample":
                source = BACKEND / "graphify-runtime-recon/corpus"
                for name in ("sample.py", "sample2.py"):
                    shutil.copyfile(source / name, corpus / name)
            else:
                source = BACKEND / "ri"
                for file in source.glob("*.py"):
                    shutil.copyfile(plain_path(file), corpus / file.name)
            (corpus / ".graphifyignore").write_text("!*\n", encoding="utf8")
        roots.append(corpus)
    env["RI_IMPORT_ROOTS"] = os.pathsep.join(map(str, roots))
    return env


class Launch:
    def __init__(self, case, spec):
        self.case = case
        self.spec = spec
        self.statefile = case / "launcher-state.json"
        self.logs = plain_path(case / "launches" / spec["id"])
        self.logs.mkdir(parents=True)
        self.processes = {}
        self.state = {
            "id": spec["id"], "phase": "starting", "supervisor": process_identity(os.getpid()),
            "python": sys.executable, "python_base": sys._base_executable,
            "node": spec["node"], "profile": spec["profile"],
            "logs": str(self.logs), "children": {}, "data_dir": str(case / "data"),
            "projects_dir": str(case / "projects"),
            "backend_url": f"http://127.0.0.1:{spec['backend_port']}",
            "frontend_url": f"http://127.0.0.1:{spec['frontend_port']}",
        }
        self.stop = self.logs / "stop-requested"
        self.deadline = monotonic() + spec["timeout"]
        self.publish()

    def publish(self, **values):
        self.state.update(values)
        save(self.statefile, self.state)

    def spawn(self, name, argv, cwd, env):
        with (self.logs / f"{name}.log").open("xb") as log:
            process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                       stdout=log, stderr=subprocess.STDOUT, shell=False)
        self.processes[name] = process
        self.state["children"][name] = process_identity(process.pid)
        self.publish()
        return process

    def check(self, completing=None):
        if self.stop.exists():
            raise InterruptedError("Shutdown requested")
        if monotonic() >= self.deadline:
            raise TimeoutError("Launcher startup deadline exceeded")
        for name, process in self.processes.items():
            if name != completing and process.poll() is not None:
                raise RuntimeError(f"{name} exited with code {process.returncode}")

    def ready(self, url):
        address = urlsplit(url)
        while True:
            self.check()
            request = HTTPConnection("127.0.0.1", address.port, timeout=1.5)
            try:
                request.request("GET", address.path)
                if 200 <= request.getresponse().status < 400:
                    return
            except (OSError, HTTPException):
                pass
            finally:
                request.close()
            sleep(0.2)

    def production(self, node, next_cli, env):
        # Build in a disposable location so Next cannot modify accepted source
        # configuration files or a running deployment's existing .next output.
        build = plain_path(FRONTEND / "tmp" / "ri-015-builds" / self.spec["id"])
        build.mkdir(parents=True)
        expected = fingerprint(FRONTEND)
        for name in expected:
            dest = build / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(FRONTEND / name, dest)
        if fingerprint(build) != expected:
            raise RuntimeError("Frontend source changed during staging")
        process = self.spawn("build", [node, next_cli, "build", str(build)], build, env)
        while process.poll() is None:
            self.check(completing="build")
            sleep(0.2)
        if process.returncode != 0:
            raise RuntimeError(f"Next build exited with code {process.returncode}")
        if fingerprint(FRONTEND) != expected:
            raise RuntimeError("Frontend source changed during production build")
        build_id = build / ".next/BUILD_ID"
        if not build_id.is_file() or not build_id.read_text(encoding="utf8").strip():
            raise RuntimeError("Next did not generate a production build identity")
        self.state["build_id"] = build_id.read_text(encoding="utf8").strip()
        self.state["bundle_dir"] = str(build)
        self.state["build_input_sha256"] = hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
        self.processes.pop("build")
        process.stdin.close()
        return build

    def run(self, job):
        target_phase = "stopped"
        try:
            env = child_env(self.spec, self.case)
            node = self.spec["node"]
            next_cli = str(FRONTEND / "node_modules/next/dist/bin/next")
            check_ports(self.spec["backend_port"], self.spec["frontend_port"])
            origin = self.production(node, next_cli, env) if self.spec["mode"] == "prod" else FRONTEND
            check_ports(self.spec["backend_port"], self.spec["frontend_port"])
            self.spawn("backend", [sys.executable, "-I", "-B", str(SCRIPT), "backend", str(self.spec["backend_port"])],
                       BACKEND, env)
            self.ready(self.state["backend_url"] + "/api/status")
            mode = "start" if self.spec["mode"] == "prod" else "dev"
            self.spawn("frontend", [node, str(FRONTEND / "scripts/next-supervised.cjs"), next_cli, mode, str(origin),
                                    "--hostname", "127.0.0.1", "--port", str(self.spec["frontend_port"])], origin, env)
            self.ready(self.state["frontend_url"] + "/")
            self.publish(phase="ready")
            self.deadline = float("inf")
            while not self.stop.exists():
                self.check()
                sleep(0.2)
        except InterruptedError:
            pass
        except Exception as exc:
            target_phase = "failed"
            self.state["error"] = str(exc)
        finally:
            for process in reversed(list(self.processes.values())):
                if process.stdin and not process.stdin.closed:
                    process.stdin.close()
            deadline = monotonic() + 12
            while live_members(job) > 1 and monotonic() < deadline:
                sleep(0.2)
            extra_members = live_members(job)
            if extra_members > 1:
                self.publish(phase="forced_shutdown", remaining_job_members=extra_members - 1)
                terminate = kernel("TerminateJobObject", [wintypes.HANDLE, wintypes.UINT], wintypes.BOOL)
                if not terminate(job, 1):
                    windows_error("Cannot terminate owned job")
            self.publish(phase=target_phase, child_exit_codes={name: p.poll() for name, p in self.processes.items()})


class JobAccounting(Structure):
    _fields_ = [("times", c_longlong * 4), ("faults", wintypes.DWORD), ("total", wintypes.DWORD),
                ("active", wintypes.DWORD), ("terminated", wintypes.DWORD)]


def live_members(job):
    query = kernel("QueryInformationJobObject", [wintypes.HANDLE, wintypes.INT, wintypes.LPVOID, wintypes.DWORD,
                   wintypes.LPVOID], wintypes.BOOL)
    counts = JobAccounting()
    if not query(job, 1, byref(counts), sizeof(counts), None):
        windows_error("Cannot verify all owned descendants stopped")
    return counts.active


def supervise():
    spec = json.loads(os.environ["RI_LAUNCH_CONFIG"])
    case = case_path(spec["runtime"])
    case.mkdir(parents=True, exist_ok=True)
    with (case / "launcher.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("This runtime already has an active launcher") from exc
        run = Launch(case, spec)
        try:
            job = owned_job()
        except OSError as exc:
            run.publish(phase="failed", error=str(exc))
            raise
        run.run(job)


def backend(port):
    sys.path.insert(0, str(BACKEND))
    import uvicorn

    _, qualified_site, verify_graphify = runtime_checks()
    package = verify_graphify(qualified_site())
    print(json.dumps({"backend_python": sys.executable, "python_base": sys._base_executable,
                      "graphify": str(package), "uvicorn": uvicorn.__file__}), flush=True)
    instance = uvicorn.Server(uvicorn.Config("ri.product:create_product_app", factory=True, host="127.0.0.1",
                                             port=port, workers=1, timeout_graceful_shutdown=8))

    def graceful():
        os.read(sys.stdin.fileno(), 1)
        instance.should_exit = True

    Thread(target=graceful, daemon=True).start()
    instance.run()
    return 0 if instance.started else 1


def check_ports(*ports):
    if len(set(ports)) != len(ports) or any(port < 1024 or port > 65535 for port in ports):
        raise ValueError("Choose different loopback ports in 1024–65535")
    for port in ports:
        with socket.socket() as reservation:
            reservation.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                reservation.bind(("127.0.0.1", port))
            except OSError as exc:
                raise RuntimeError(f"Loopback port {port} is unavailable") from exc


def read_state(case):
    state_path = plain_path(case / "launcher-state.json")
    if state_path.is_file():
        return json.loads(state_path.read_bytes())
    return {}


def start(args):
    extended_imports, qualified_site, verify_graphify = runtime_checks()
    verify_graphify(qualified_site())
    features = {name: find_spec(name) is not None for name in extended_imports}
    if args.profile is None:
        args.profile = "extended" if all(features.values()) else "core"
    if any(present != (args.profile == "extended") for present in features.values()):
        raise RuntimeError(f"Python does not match the {args.profile} profile: {features}")
    pin = (FRONTEND / ".nvmrc").read_text(encoding="utf8").strip()
    package = json.loads((FRONTEND / "package.json").read_bytes())
    lock = json.loads((FRONTEND / "package-lock.json").read_bytes())
    if pin != package["engines"]["node"] or pin != lock["packages"][""]["engines"]["node"]:
        raise RuntimeError("Node declarations disagree across .nvmrc, package.json and package-lock.json")
    required = "v" + pin
    raw_node = args.node or shutil.which("node")
    if not raw_node:
        home = os.environ.get("NVM_HOME")
        if home:
            candidate = Path(home) / required / "node.exe"
            if candidate.is_file():
                raw_node = str(candidate)
    if not raw_node:
        raise RuntimeError(f"Select installed Node {required} with -NodeExe or activate it with NVM")
    node = str(Path(raw_node).resolve(strict=True))
    actual, executable = json.loads(subprocess.check_output(
        [node, "-p", "JSON.stringify([process.version,process.execPath])"],
        cwd=FRONTEND, text=True, encoding="utf-8", timeout=10,
    ))
    if actual != required:
        raise RuntimeError(f"Frontend expects Node {required}, found {actual}")
    node = str(Path(executable).resolve(strict=True))
    check_ports(args.backend_port, args.frontend_port)
    if args.redis:
        url = urlsplit(args.redis)
        if url.scheme != "redis" or url.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Launcher Redis must use a loopback redis:// URL")
    if args.ollama_model:
        import re as _re
        if not _re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,60}:[a-zA-Z0-9][a-zA-Z0-9_.-]{0,60}", args.ollama_model) or "cloud" in args.ollama_model.casefold():
            raise ValueError("Launcher Ollama model must be an explicitly tagged local model (e.g. qwen2:1.5b)")
        if not (1024 <= args.ollama_port <= 65535):
            raise ValueError("Launcher Ollama port must be in 1024–65535")
    case = case_path(args.runtime)
    spec = {**vars(args), "node": node, "id": uuid4().hex[:12]}
    env = dict(os.environ, RI_LAUNCH_CONFIG=json.dumps(spec))
    process = subprocess.Popen([sys.executable, "-I", "-B", str(SCRIPT), "supervise"], cwd=BACKEND, env=env,
                               creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = monotonic() + args.timeout + 18
    while monotonic() < deadline:
        state = read_state(case)
        if state.get("id") == spec["id"]:
            if state["phase"] == "ready":
                print(json.dumps(state, indent=2))
                print(f"To stop: .\\scripts\\stop-ri.ps1 -RuntimeName {args.runtime}")
                return
            if state["phase"] in {"failed", "stopped", "forced_shutdown"}:
                raise RuntimeError(f"{state['phase']}: {state.get('error', '')}. Logs: {state['logs']}")
        if process.poll() is not None:
            raise RuntimeError("Launcher exited before acquiring the runtime or starting the application")
        sleep(0.2)
    request_stop(case, spec["id"])
    raise TimeoutError("Launcher startup exceeded its deadline")


def _launcher_lock_free(case):
    lock_path = case / "launcher.lock"
    if not lock_path.exists():
        return True
    try:
        with lock_path.open("a+b") as lock:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        return True
    except OSError:
        return False


def request_stop(case, expected_id=None):
    state = read_state(case)
    if not state or state.get("phase") in {"stopped", "failed", "forced_shutdown", "interrupted"}:
        print("No active managed RI launch for this runtime.")
        return
    if expected_id and state["id"] != expected_id:
        raise RuntimeError("The runtime was taken by a different launcher")
    owner = state["supervisor"]
    identity = process_identity(owner["pid"], allow_access_denied=True)
    if identity != owner:
        if _launcher_lock_free(case) and state.get("phase") in {"starting", "ready"}:
            state["phase"] = "interrupted"
            state["note"] = "Recovered abandoned launcher state after supervisor exit."
            save(case / "launcher-state.json", state)
            print("Recovered abandoned RI launcher state; no process needed stopping.")
            return
        print("Launcher identity no longer matches. No process was stopped.")
        return
    stop = plain_path(case / "launches" / state["id"] / "stop-requested")
    if stop.parent.parent != case / "launches":
        raise RuntimeError("Invalid launcher ownership record")
    stop.touch()
    deadline = monotonic() + 18
    while monotonic() < deadline:
        if process_identity(owner["pid"], allow_access_denied=True) != owner:
            end = read_state(case)
            print(f"RI launcher completed shutdown with phase {end.get('phase')}. Logs: {state['logs']}")
            return
        sleep(0.2)
    raise TimeoutError("Owned launcher has not confirmed shutdown. No unrelated PID was terminated.")


def main():
    if sys.argv[1:] == ["supervise"]:
        supervise()
        return 0
    if sys.argv[1:2] == ["backend"]:
        return backend(int(sys.argv[2]))
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    launch = subcommands.add_parser("start")
    launch.add_argument("--runtime", required=True)
    launch.add_argument("--node", default="")
    launch.add_argument("--profile", choices=["core", "extended"])
    launch.add_argument("--mode", choices=["prod", "dev"], required=True)
    launch.add_argument("--backend-port", type=int, required=True)
    launch.add_argument("--frontend-port", type=int, required=True)
    launch.add_argument("--timeout", type=int, required=True)
    launch.add_argument("--seed", choices=["none", "sample", "realistic"], required=True)
    launch.add_argument("--redis", default="")
    launch.add_argument("--ollama-model", default="")
    launch.add_argument("--ollama-port", type=int, default=11434)
    launch.add_argument("--import-root", action="append", dest="import_roots", default=[])
    stop = subcommands.add_parser("stop")
    stop.add_argument("--runtime", required=True)
    args = parser.parse_args()
    if args.command == "start":
        start(args)
    else:
        request_stop(case_path(args.runtime))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1)
