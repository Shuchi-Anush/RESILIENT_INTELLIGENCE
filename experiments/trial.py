"""Isolated research run receipts for the recovery candidate. No network or shared ledgers."""
import ctypes
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import shutil
import sys

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent / "backend"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def save(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True, allow_nan=False)
        f.write("\n")


def memory():
    if os.name == "nt":
        buf = (ctypes.c_ulonglong * 8)(64)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(buf)):
            raise OSError("Cannot check free memory")
        return {"total_bytes": buf[1], "free_bytes": buf[2]}
    return {}


def prepare(name, *, smoke=False):
    if not __debug__ or not sys.flags.dont_write_bytecode:
        raise RuntimeError("Run with -B and assertions enabled")
    resources = memory()
    minimum = {"e1": 0.75, "e2": 1.0}[name] if smoke else 2.5
    if resources.get("free_bytes", 3 << 30) < minimum * 1024**3:
        raise RuntimeError(f"Need {minimum} GiB available RAM. Retry without competing workloads.")
    stamp = datetime.now(timezone.utc)
    work = HERE / "runs" / (name + stamp.strftime("-%y%m%d%H%M%S%f"))
    if not work.resolve().is_relative_to(HERE):
        raise RuntimeError("Refusing redirected run path")
    work.mkdir(parents=True)
    print(work, flush=True)
    for folder in ("origin", "data", "empty", "tmp", "mpl", "home"):
        (work / folder).mkdir()
    for key in list(os.environ):
        if key.startswith(("RI_", "GRAPHIFY_", "OLLAMA_")) or key == "PYTHONPATH":
            os.environ.pop(key)
    os.environ.update(
        RI_PROJECTS_DIR=str(work/"p"), RI_IMPORT_ROOTS=str(work/"origin"),
        RI_DATA_DIR=str(work/"data"), RI_DATABASE_PATH=str(work/"data/default.db"),
        RI_CODEBASE_PATH=str(work/"empty"), RI_REDIS_ENABLED="0",
        GRAPHIFY_BACKEND="none", GRAPHIFY_ALLOW_LOCAL_PROVIDERS="0",
        GRAPHIFY_QUERY_LOG_DISABLE="1", GRAPHIFY_NO_AUTO_REFRESH="1",
        GRAPHIFY_OUT="graphify-out", GIT_OPTIONAL_LOCKS="0",
        PYTHONDONTWRITEBYTECODE="1", TEMP=str(work/"tmp"), TMP=str(work/"tmp"),
        HOME=str(work/"home"), USERPROFILE=str(work/"home"),
        XDG_CACHE_HOME=str(work/"tmp"), XDG_CONFIG_HOME=str(work/"tmp"),
        MPLCONFIGDIR=str(work/"mpl"), OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    # Preserve RI's storage confinement. No edits to code or overrides of path validation.
    manifest = {}
    assets = [p for p in (BACKEND / "ri").rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    assets.extend(BACKEND / n for n in ("runtime_identity.py", "uv.lock", "pyproject.toml", "boot.py"))
    for path in sorted(assets):
        relative = path.relative_to(BACKEND)
        copy = work / relative
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, copy)
        assert digest(path) == digest(copy)
        manifest[relative.as_posix()] = digest(copy)
    save(work / "source.json", manifest)
    sys.path.insert(0, str(work))
    os.chdir(work)
    from ri.live_pipeline import resolve_graphify_runtime
    from runtime_identity import qualified_site, verify_graphify
    from graphify.cache import _AST_CACHE_SCHEMA
    verify_graphify(qualified_site())
    runtime = resolve_graphify_runtime()
    assert runtime["version"] == "0.9.133" and _AST_CACHE_SCHEMA == 71
    save(work / "run.json", {
        "smoke": smoke, "start_utc": stamp.isoformat(), "argv": sys.orig_argv, "os": platform.platform(),
        "cpu": platform.processor(), "logical_cores": os.cpu_count(), "memory": resources,
        "python": sys.version, "base_python_sha256": digest(Path(sys._base_executable)),
        "executable_sha256": digest(Path(sys.executable)), "runtime": runtime, "schema": _AST_CACHE_SCHEMA,
        "source_manifest_sha256": digest(work / "source.json"),
        "scripts": {p.name: digest(p) for p in HERE.glob("*.py")},
        "hash_seed": os.environ.get("PYTHONHASHSEED", "random")})
    return work


