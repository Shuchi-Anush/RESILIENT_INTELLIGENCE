"""Build the local client from the same transport as the RI CLI, without installing anything."""
from pathlib import Path
from tempfile import TemporaryDirectory
from shutil import copyfile
import subprocess
import sys
import tomllib

root = Path(__file__).resolve().parents[1]
out = Path(sys.argv[1]).resolve(strict=True)
version = tomllib.loads((root / "backend/pyproject.toml").read_text(encoding="utf8"))["project"]["version"]
if list(out.glob("ri_local_client-*.whl")):
    raise SystemExit("Use a fresh output directory")
with TemporaryDirectory(dir=out) as tmp:
    stage = Path(tmp)
    package = stage / "src/ri_client"
    package.mkdir(parents=True)
    copyfile(root / "delivery/client.py", package / "__init__.py")
    copyfile(root / "backend/cli.py", package / "_transport.py")
    copyfile(root / "LICENSE", stage / "LICENSE")
    (stage / "pyproject.toml").write_text(f'''[project]
name = "ri-local-client"
version = "{version}"
description = "RESILIENT INTELLIGENCE local snapshot client"
requires-python = ">=3.12,<3.13"
license-files = ["LICENSE"]

[build-system]
requires = ["uv_build==0.13.15"]
build-backend = "uv_build"

[tool.uv.build-backend]
module-name = "ri_client"
''', encoding="utf8")
    subprocess.run(["uv", "build", "--offline", "--wheel", "--out-dir", str(out), tmp], check=True)
