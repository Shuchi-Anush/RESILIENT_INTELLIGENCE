"""Build a source-only RI archive from a verified product directory."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("product", type=Path)
    cli.add_argument("destination", type=Path)
    cli.add_argument("--manifest-sha256", required=True)
    cli.add_argument("--date", default="2026-12-26", help="Freeze this version's ZIP date")
    args = cli.parse_args()
    root = args.product.resolve(strict=True)
    manifest = root / "source-manifest.json"
    manifest_bytes = manifest.read_bytes()
    from hashlib import sha256
    if sha256(manifest_bytes).hexdigest() != args.manifest_sha256.lower():
        raise SystemExit("Source manifest identity differs")
    paths = json.loads(manifest_bytes)
    timestamp = (*map(int, args.date.split("-")), 0, 0, 0)
    contents = {"source-manifest.json": manifest_bytes}
    for name, value in paths.items():
        rel = PurePosixPath(name)
        path = root / rel
        if rel.as_posix() != name or rel.is_absolute() or any(p in ("..", ".") or ":" in p or "\\" in p for p in rel.parts):
            raise SystemExit(f"Invalid source path: {name}")
        if path.resolve(strict=True) != path or not path.is_relative_to(root):
            raise SystemExit(f"Source path redirected: {name}")
        data = path.read_bytes()
        if sha256(data).hexdigest() != value:
            raise SystemExit(f"Source changed: {name}")
        contents[name] = data
    with ZipFile(args.destination, "x") as archive:
        for name, data in sorted(contents.items()):
            info = ZipInfo(name, timestamp)
            info.create_system = 0
            archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=6)
    with ZipFile(args.destination) as archive:
        if set(archive.namelist()) != set(contents) or any(archive.read(p) != v for p, v in contents.items()):
            raise SystemExit("ZIP verification failed")
    with args.destination.open("rb") as stream:
        print(f"{file_digest(stream,'sha256').hexdigest()}  {args.destination.name}")


if __name__ == "__main__":
    main()
