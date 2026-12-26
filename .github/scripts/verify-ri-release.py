"""Git tree integrity check. Install as .github/scripts/verify-ri-release.py."""
from hashlib import file_digest
import json
from pathlib import Path, PurePosixPath
import re
import subprocess


def main():
    root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip()).resolve()
    prefix = ""
    product = root
    manifest = product / "source-manifest.json"
    if product.resolve(strict=True) != product or manifest.resolve(strict=True) != manifest:
        raise SystemExit("Product and manifest must use physical paths")
    import tomllib
    version = tomllib.loads((root / "backend/pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    pkg = json.loads((root / "frontend/package.json").read_bytes())
    lock = json.loads((root / "frontend/package-lock.json").read_bytes())
    if not version == pkg["version"] == lock["version"] == lock["packages"][""]["version"]:
        raise SystemExit("RI product versions disagree")
    match = re.fullmatch(r"((?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))(?:-rc\.([1-9]\d*))?", version)
    if not match:
        raise SystemExit("Expected a stable release or numbered RI release candidate")
    core, rc = match.groups()
    def read(name):
        return json.loads((root / name).read_bytes())
    numeric = core + "." + (rc or "65535")
    browser = read("delivery/browser/manifest.json")
    if (browser["version_name"] != version or browser["version"] != numeric
            or any(int(n) > 65535 for n in numeric.split(".")) or rc == "65535"
            or read("delivery/vscode/package.json")["version"] != version):
        raise SystemExit("Local extension metadata differs")
    packages = tomllib.loads((root / "backend/uv.lock").read_text())["package"]
    if [p["version"] for p in packages if p["name"] == "resilient-intelligence-backend"] != [core + ("rc" + rc if rc else "")]:
        raise SystemExit("Unexpected Python lock identity")
    release = read("release/closure-checkpoint.json")
    if (release["version"] != version or release["archive"] != f"RI-{version}-source.zip"
            or f"version: {version}" not in (root / "release/CITATION.cff").read_text().splitlines()
            or version not in (root / "README.md").read_text(encoding="utf-8")):
        raise SystemExit("Distribution metadata differs")
    files = json.loads(manifest.read_bytes())
    from hashlib import sha256
    if (sha256(manifest.read_bytes()).hexdigest() != release["manifest_sha256"]
            or len(files) != release["files"] or
            any(version not in (root / path).read_text(encoding="utf-8")
                for path in ("release/CHANGELOG.md", "release/RELEASE-NOTES.md", "delivery/VERSIONING.md"))):
        raise SystemExit("Release record or notes do not identify this candidate")
    if not files or any(not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{64}", h) for h in files.values()):
        raise SystemExit("Invalid empty manifest or digest")
    paths = [prefix + s for s in files] + [prefix + manifest.name]
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", *sorted({p.split("/")[0] for p in paths})], cwd=root).decode().split("\0")[:-1]
    if set(paths) != set(tracked) or len(paths) != len({p.casefold() for p in paths}):
        raise SystemExit("Product index and source inventory disagree")
    for name, digest in files.items():
        rel = PurePosixPath(name)
        if (not rel.parts or rel.as_posix() != name or rel.is_absolute()
            or any(part in {".", "..", ".git", ".cache", "runtime", ".venv", "node_modules", ".next"}
                   or part.startswith(".env") or ":" in part or "\\" in part for part in rel.parts)
            or rel.suffix.lower() in {".db", ".sqlite", ".sqlite3", ".pem", ".key", ".pfx", ".pyc"}):
            raise SystemExit(f"Disallowed source inventory member: {name}")
        path = product / rel
        if path.resolve(strict=True) != path or not path.is_file():
            raise SystemExit(f"Nonphysical or missing source: {name}")
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise SystemExit(f"Product SHA-256 differs: {name}")
    print(f"Verified {len(files)} tracked product files and manifest inventory")


if __name__ == "__main__":
    main()
