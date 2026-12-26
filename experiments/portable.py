"""Replay the measured E2 procedure from the sealed source subset without Git."""
import json
from pathlib import Path
import re
import runpy
from unittest.mock import patch
from zipfile import ZipFile

import e2


def bundled(origin):
    assets = Path(__file__).resolve().parents[1] / "scripts"
    spec = json.loads((assets / "review-source.json").read_bytes())
    assert spec["revision"] == e2.REVISION and len(spec["sources"]) == 10
    with ZipFile(assets / "review-source.zip") as archive:
        assert sorted(archive.namelist()) == sorted(spec["sources"])
        files = {p: archive.read(p) for p in spec["sources"]}
    assert e2.inventory(files) == spec["sources"]
    for name, data in files.items():
        assert re.fullmatch(r"(ri|tests)/\w+\.py", name)
        path = origin / name
        path.parent.mkdir(exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
    return files


if __name__ == "__main__":
    with patch.object(e2, "checkout", bundled):
        runpy.run_path(str(Path(__file__).with_name("measured.py")), run_name="__main__")
