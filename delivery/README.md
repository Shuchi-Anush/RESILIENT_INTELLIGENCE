# RI local interfaces · 1.0.0

Use the root launcher and one explicitly selected project. Only use trusted local sources. See the release notes for the boundary between supported interfaces and experimental adapters. No host is configured automatically.

## Python client

From the root, use CPython 3.12.16 and uv 0.13.15. Create a fresh output folder outside the imported sources. The builder uses the bundled uv backend offline and copies the existing HTTP transport into the wheel. The package installs a reader, not the backend.

~~~powershell
$out = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))
D:\Python312\python.exe -IB delivery/build_client.py $out.FullName
uv venv --offline --python D:/Python312/python.exe "$out/client"
uv pip install --offline --no-index --python "$out/client/Scripts/python.exe" "$out/ri_local_client-1.0.0-py3-none-any.whl"
~~~

Use that environment with the running service. Supply an ID from the projects command.

~~~python
from ri_client import Snapshot

project = Snapshot.current(input("RI project ID: ").strip())
summary = project.read()
print(summary["snapshot"], summary["data"])
~~~

Each read pins the sequence and hash. Supported selectors include summary, research, architecture, report, query and evidence. Treat an exception as an unavailable result. Review Changes before selecting a newer snapshot. The package has no database fallback. Uninstall ri-local-client from that environment only.

## Agents and local Git

Start with the [RI context skill](../skills/ri-context/SKILL.md). Review and copy its directory only into an unused project-scoped skills location. Remove only that copy to undo. Host discovery is independent of the instructions.

For a host that supports pre-task commands, pass an explicitly selected RI_PROJECT_ID to the project Python interpreter with arguments -IB delivery/hooks/check.py. Require exit zero and the expected project. A failed check means no current context. The check never grants permission or blocks unrelated operations. Configure no global hooks. Remove the scoped command to disconnect.

The advisory post-commit example in hooks requires trusted RI_ROOT and RI_PROJECT_ID variables. Use only an isolated Git checkout with no existing hooks and an explicit command-scoped core.hooksPath. It is not a replacement for personal hooks. It checks the selected project's freshness, does not prove the checkout matches that project and never edits the ledger. Use the Changes view to refresh, or deliberately opt in to watch using the root CLI. Stop with unwatch. Merge preview compares projects, never merges source or writes shared knowledge.

## Local host prototypes

- Chromium: review browser/manifest.json, then load only the browser directory as an unpacked extension in a dedicated test profile. Select a project in the loopback RI tab and click the action. The active-tab permission covers that user gesture. The popup reads the current guide only on the exact RI origin. Test a changed source and an unrelated tab. Remove the unpacked extension to undo.
- VS Code: open the vscode directory using an isolated extension development host, with separate user-data and extensions directories. Run **RI: Inspect Local Snapshot** and provide the ID. It sends no editor contents. An unready, changed or mismatched response must never display a current pin. Close the development host to withdraw it. No VSIX or marketplace package is claimed.
- Desktop: use the local web interface. If the browser offers installation, a standalone window still requires the running root service. The web manifest is not an offline application guarantee. Remove the browser installation through its app manager.

Node contract probes run with `node delivery/contracts.cjs`. These use simulated host boundaries and do not establish native installation.

## Local data export

Use project-scoped export operations to generate and download a graph artifact while current. Cypher output is a structural script for manual review. Do not execute imported text automatically. It is not a ledger dump or database restore. Keep Work Memory, temporal records, original sources and any exports private.
