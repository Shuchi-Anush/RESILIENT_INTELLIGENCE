"""Read local Git coordinates and map source changes onto a committed Graphify graph."""
from __future__ import annotations

from difflib import unified_diff
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from graphify.prs import _index_file_communities
from ri.config import local_workspace_path
from ri.graphify_product import GraphifyProductError, GraphSnapshot, SnapshotIdentity
from ri.project_intelligence import _regular_source, _source_bytes
from ri.project_source import plain_path


_HASH = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_REF = re.compile(r"refs/heads/(?:[^\\/:*?\"<>|\x00-\x20]+/)*[^\\/:*?\"<>|\x00-\x20]+")
_NATIVE_HEAD = "import sys; from graphify.watch import _git_head; print(_git_head(sys.argv[1]) or '')"


class GitStatus(BaseModel):
    state: Literal["available", "not_repository", "unavailable", "unsupported"]
    reason: str | None = None
    subdirectory: str | None = None
    branch: str | None = None
    head: str | None = None
    detached: bool = False
    unborn: bool = False


class ChangedPath(BaseModel):
    path: str
    change: Literal["added", "modified", "removed"]
    in_committed_graph: bool


class ChangeDiff(BaseModel):
    path: str
    change: Literal["added", "modified", "removed", "unchanged"]
    managed_sha256: str | None = None
    origin_sha256: str | None = None
    added_lines: int = 0
    removed_lines: int = 0
    truncated: bool = False
    diff_lines: list[str] = []


class ChangeImpact(BaseModel):
    snapshot: SnapshotIdentity
    files: list[ChangedPath]
    changed_file_count: int
    matched_file_count: int
    nodes_in_changed_files: int
    communities: list[int]
    community_count: int
    truncated: bool


def _metadata(path: Path, byte_limit: int) -> bytes | None:
    try:
        path = plain_path(path)
    except FileNotFoundError:
        return None
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > byte_limit:
        raise ValueError("Git metadata file is not a bounded regular file")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError("Git metadata changed while opening")
        value = stream.read(byte_limit + 1)
        after = os.fstat(stream.fileno())
        if len(value) != info.st_size or after.st_mtime_ns != info.st_mtime_ns:
            raise ValueError("Git metadata changed during the read")
    return value


def _locate_repo(origin: Path, roots: tuple[Path, ...]) -> Path | None:
    for candidate in (origin, *origin.parents):
        if not any(candidate.is_relative_to(root) for root in roots):
            break
        try:
            (candidate / ".git").lstat()
        except FileNotFoundError:
            continue
        return candidate
    return None


def _revision(metadata: Path, ref: str) -> bytes | None:
    loose = _metadata(metadata / ref, 256)
    if loose is not None:
        return loose.strip()
    packed = _metadata(metadata / "packed-refs", 2 * 1024 * 1024) or b""
    ref_as_bytes = ref.encode("utf-8")
    for line in packed.splitlines():
        commit, _, name = line.partition(b" ")
        if name == ref_as_bytes:
            return commit
    return None


def _git_executable() -> Path | None:
    executable = shutil.which("git")
    if executable:
        return Path(executable)
    if os.name == "nt" and os.environ.get("ProgramFiles"):
        fallback = Path(os.environ["ProgramFiles"]) / "Git/cmd/git.exe"
        if fallback.is_file():
            return fallback
    return None


def _native_head(
    scratch: Path, executable: Path, raw_head: bytes, ref: str | None, expected: bytes,
) -> str:
    # The native resolver sees only projected HEAD/ref records. Original repository
    # config, hooks, objects, index, remotes and environment overrides stay out.
    with TemporaryDirectory(prefix="git-", dir=local_workspace_path(scratch)) as staging:
        target = Path(staging) / ".git"
        (target / "objects").mkdir(parents=True)
        (target / "refs").mkdir()
        (target / "HEAD").write_bytes(raw_head)
        if ref is not None:
            destination = target / ref
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(expected + b"\n")
        if len(expected) == 64:
            (target / "config").write_text(
                "[core]\nrepositoryformatversion = 1\n[extensions]\nobjectFormat = sha256\n",
                encoding="ascii",
            )
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(
            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
            GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0", GIT_ALLOW_PROTOCOL="",
            GIT_CEILING_DIRECTORIES=str(scratch),
            PATH=str(executable.parent) + os.pathsep + env.get("PATH", ""),
        )
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", _NATIVE_HEAD, staging], cwd=staging,
            env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=12, check=True,
        )
        resolved = result.stdout.strip()
        if resolved != expected:
            raise ValueError("Native Graphify could not resolve the copied Git ref")
        return resolved.decode("ascii")


def git_status(origin: Path, roots: tuple[Path, ...], scratch: Path) -> GitStatus:
    repo = _locate_repo(origin, roots)
    if repo is None:
        return GitStatus(state="not_repository", reason="No Git repository in the authorized source ancestry")
    try:
        metadata = plain_path(repo / ".git")
        if not metadata.is_dir():
            return GitStatus(state="unsupported", reason="Linked worktree metadata is outside this local probe")
        try:
            (metadata / "reftable").lstat()
        except FileNotFoundError:
            pass
        else:
            return GitStatus(state="unsupported", reason="Reftable metadata is outside this local probe")
        raw = _metadata(metadata / "HEAD", 1024)
        if raw is None:
            raise ValueError("Git HEAD is missing")
        ref = None
        if raw.startswith(b"ref: "):
            ref = raw[5:].strip().decode("utf-8")
            if not _REF.fullmatch(ref) or any(part in {".", ".."} for part in ref.split("/")):
                raise ValueError("Git HEAD does not identify a local branch")
        commit = _revision(metadata, ref) if ref is not None else raw.strip()
        if commit is not None and not _HASH.fullmatch(commit):
            raise ValueError("Git HEAD contains an invalid object identity")
        branch = ref.removeprefix("refs/heads/") if ref else None
        subdirectory = origin.relative_to(repo).as_posix()
        if commit is None:
            return GitStatus(state="available", subdirectory=subdirectory, branch=branch, unborn=True)
        git = _git_executable()
        if git is None:
            return GitStatus(state="unavailable", reason="No local Git executable is installed")
        head = _native_head(scratch, git, raw, ref, commit)
        if _metadata(metadata / "HEAD", 1024) != raw or (ref and _revision(metadata, ref) != commit):
            raise ValueError("Git ref changed during the read")
        return GitStatus(state="available", subdirectory=subdirectory, branch=branch, head=head, detached=ref is None)
    except (OSError, ValueError, subprocess.SubprocessError):
        return GitStatus(state="unavailable", reason="Local Git metadata could not be read safely. Retry after repository updates")


def _impact(snapshot: GraphSnapshot, delta: dict[str, list[str]], limit: int) -> ChangeImpact:
    changes = {path: change for change, paths in delta.items() for path in paths}
    rows = []
    for node in json.loads(snapshot.raw)["nodes"]:
        source = node.get("source_file")
        if not isinstance(source, str) or not source:
            continue
        path = Path(source)
        if path.is_absolute():
            path = path.relative_to(snapshot.root)
        name = path.as_posix()
        if name in changes:
            rows.append({**node, "source_file": name})
    file_communities, file_count = _index_file_communities(rows)
    # Snapshot paths are project-relative. Graphify's PR suffix matcher is for
    # paths from separate repos and could join two same-named source files here.
    community_ids = sorted({community for values in file_communities.values() for community in values})
    paths = sorted(changes)
    return ChangeImpact(
        snapshot=snapshot.identity, changed_file_count=len(paths), matched_file_count=len(file_count),
        nodes_in_changed_files=sum(file_count.values()), community_count=len(community_ids),
        communities=community_ids[:limit],
        files=[ChangedPath(path=path, change=changes[path], in_committed_graph=path in file_count)
               for path in paths[:limit]],
        truncated=len(paths) > limit or len(community_ids) > limit,
    )


def routes(store) -> APIRouter:
    router = APIRouter(prefix="/api/projects", tags=["Local change intelligence"])

    @router.get("/{project_id}/git")
    def git(project_id: str) -> GitStatus:
        try:
            origin = store.original(project_id)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "The original source is not currently authorized or available") from exc
        return git_status(origin, store.import_roots, store.root)

    @router.get("/{project_id}/change-impact")
    def impact(project_id: str, limit: int = Query(100, ge=1, le=200)) -> ChangeImpact:
        if store.active(project_id):
            raise HTTPException(409, "Index operation in progress. Retry when it finishes")
        app = store.get_app(project_id)
        with app.state.operation_lock:
            try:
                snapshot = GraphSnapshot.load(app.state.ledger.get_binding(), clustered=True)
                delta = store.changes(project_id)
                result = _impact(snapshot, delta, limit)
                snapshot.confirm_source()
            except GraphifyProductError as exc:
                raise HTTPException(exc.status, str(exc)) from exc
            except (OSError, ValueError) as exc:
                raise HTTPException(409, "Local source changes could not be compared safely") from exc
        if store.active(project_id):
            raise HTTPException(409, "Project changed while calculating impact. Retry after indexing")
        return result

    @router.get("/{project_id}/change-diff")
    def change_diff(project_id: str, path: Annotated[str, Query(min_length=1, max_length=500)] if False else str = Query(min_length=1, max_length=500)) -> ChangeDiff:
        if store.active(project_id):
            raise HTTPException(409, "Index operation in progress. Retry when it finishes")
        try:
            origin_root = store.original(project_id)
            managed_root = store.corpus(project_id)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "Project source roots are currently unavailable") from exc
        if any(part in {".", ".."} for part in path.split("/")) or path.startswith("/") or any(c in path for c in '\\:<>"|?*\x00'):
            raise HTTPException(422, "Expected a safe repository-relative path")

        def read_side(root: Path) -> tuple[str | None, list[str] | None]:
            try:
                _regular_source(root, path)
            except HTTPException as exc:
                if exc.status_code == 404:
                    return None, None
                raise
            raw = _source_bytes(root, path, 128 * 1024)
            try:
                enc = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
                text = raw.decode(enc)
                if "\x00" in text:
                    raise HTTPException(415, "Binary file diff is unsupported")
            except UnicodeDecodeError as exc:
                raise HTTPException(415, "Diff preview supports UTF-8 and UTF-16 text files") from exc
            return sha256(raw).hexdigest(), text.replace("\r\n", "\n").replace("\r", "\n").splitlines()

        managed_sha, managed_lines = read_side(managed_root)
        origin_sha, origin_lines = read_side(origin_root)
        if managed_lines is None and origin_lines is None:
            raise HTTPException(404, "File not found in managed snapshot or original directory")
        if managed_lines is None:
            kind: Literal["added", "modified", "removed", "unchanged"] = "added"
        elif origin_lines is None:
            kind = "removed"
        elif managed_sha == origin_sha:
            kind = "unchanged"
        else:
            kind = "modified"
        raw_diff = list(
            unified_diff(
                managed_lines or [],
                origin_lines or [],
                fromfile=f"indexed/{path}",
                tofile=f"working/{path}",
                n=3,
                lineterm="",
            )
        )
        added = sum(1 for ln in raw_diff if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in raw_diff if ln.startswith("-") and not ln.startswith("---"))
        truncated = len(raw_diff) > 400
        return ChangeDiff(
            path=path,
            change=kind,
            managed_sha256=managed_sha,
            origin_sha256=origin_sha,
            added_lines=added,
            removed_lines=removed,
            truncated=truncated,
            diff_lines=raw_diff[:400],
        )

    return router
