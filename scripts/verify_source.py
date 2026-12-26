"""Verify sealed source bytes. Run from the product root after checking the archive digest."""
from hashlib import file_digest
from pathlib import Path
import json

root = Path(__file__).resolve().parents[1]
manifest = json.loads((root / 'source-manifest.json').read_bytes())
if not manifest:
    raise SystemExit("Missing manifest entries")
for name, expected in manifest.items():
    path = root / name
    if not path.is_file() or path.resolve() != path or not path.resolve().is_relative_to(root):
        raise SystemExit(f"Unexpected source path {name}")
    with path.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != expected:
            raise SystemExit(f"Source differs at {name}")
print(f"Verified {len(manifest)} listed source files. Unlisted files are outside this check.")

