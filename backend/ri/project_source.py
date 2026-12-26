"""Copy authorized source into an RI-managed corpus without writing to its origin."""
import hashlib
import os
from pathlib import Path
import stat

from graphify.detect import FileType, _is_ignored, _is_noise_dir, _is_sensitive, _load_dir_own_ignore, classify_file

_MAX_FILES = 5000
_MAX_ENTRIES = 40000
_MAX_BYTES = 64 * 1024 * 1024
_MAX_FILE_BYTES = 2 * 1024 * 1024
_EXCLUDED_DIRS = {".git", ".hg", ".svn", ".aws", ".ssh", ".agents", ".codex", ".cursor", ".venv",
                  "node_modules", "graphify-out", "graphify-presentation", "workspace", "archives", "__pycache__"}
_CONTROL = {".gitignore", ".graphifyignore", ".graphifyrc"}
_METADATA = {"license", "license-mit", "notice", "dockerfile", "makefile", "readme"}
_PRIVATE_NAMES = {".npmrc", ".netrc", ".pypirc", "credentials.json", "secrets.json", "secrets.yaml", "secrets.yml"}


def linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def plain_path(path: Path) -> Path:
    """Reject linked ancestors before reading an operator-configured directory."""
    if not path.is_absolute() or path.drive.startswith("\\\\") or ".." in path.parts:
        raise ValueError("Use a local absolute directory path")
    for entry in reversed((path, *path.parents)):
        if linked(entry.lstat()):
            raise ValueError("Linked paths and reparse points are unsupported")
    return path.resolve(strict=True)


def authorized_origin(path: Path, roots: tuple[Path, ...], project_root: Path) -> Path:
    source = plain_path(path)
    if not source.is_dir() or not any(source.is_relative_to(root) for root in roots):
        raise ValueError("Source directory is outside the configured import roots")
    if project_root.is_relative_to(source) or source.is_relative_to(project_root):
        raise ValueError("Source directory overlaps the managed project store")
    return source


def _read_file(path: Path, source: Path, before) -> bytes:
    if not path.resolve(strict=True).is_relative_to(source):
        raise ValueError("Source escaped the authorized directory during import")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise ValueError("Source was replaced during import. Retry after editing finishes")
        value = stream.read(_MAX_FILE_BYTES + 1)
    after = path.lstat()
    if (linked(after) or len(value) > _MAX_FILE_BYTES or
            (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) !=
            (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)):
        raise ValueError("Source changed during import. Retry after editing finishes")
    return value


def collect_source(source: Path, destination: Path | None = None) -> dict[str, str]:
    """Inventory code and docs using the same pinned ignore/classification helpers."""
    source = plain_path(source)
    if destination is not None:
        destination.mkdir()
    hashes = {}
    size = scanned = 0
    stack = [(source, [])]
    while stack:
        directory, inherited = stack.pop()
        if plain_path(directory) != directory:
            raise ValueError("Source directory moved during import")
        for name in _CONTROL:
            control = directory / name
            try:
                info = control.lstat()
            except FileNotFoundError:
                continue
            if linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_FILE_BYTES:
                raise ValueError(f"Unsafe Graphify or Git control file: {control.relative_to(source).as_posix()}")
        patterns = inherited + _load_dir_own_ignore(directory)
        with os.scandir(directory) as listing:
            for entry in listing:
                scanned += 1
                if scanned > _MAX_ENTRIES:
                    raise ValueError("Source inventory exceeds 40,000 directory entries")
                path = Path(entry.path)
                # Windows DirEntry.stat omits the link count and file identity.
                info = path.lstat()
                if linked(info) or entry.name.lower() in _EXCLUDED_DIRS:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    if not _is_noise_dir(entry.name, directory) and not _is_ignored(path, source, patterns):
                        stack.append((path, patterns))
                    continue
                name = entry.name.lower()
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or name in _PRIVATE_NAMES or
                        name.startswith(".env") or _is_sensitive(path)):
                    continue
                if name not in _CONTROL and (_is_ignored(path, source, patterns) or (
                        name not in _METADATA and classify_file(path) not in {FileType.CODE, FileType.DOCUMENT})):
                    continue
                if info.st_size > _MAX_FILE_BYTES:
                    raise ValueError(f"Source file exceeds 2 MiB: {path.relative_to(source).as_posix()}")
                value = _read_file(path, source, info)
                size += len(value)
                if len(hashes) >= _MAX_FILES or size > _MAX_BYTES:
                    raise ValueError("Import exceeds 5,000 files or 64 MiB")
                relative = path.relative_to(source)
                hashes[relative.as_posix()] = hashlib.sha256(value).hexdigest()
                if destination is not None:
                    target = destination / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as output:
                        output.write(value)
    return hashes
