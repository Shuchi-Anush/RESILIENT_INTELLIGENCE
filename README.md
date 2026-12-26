# RESILIENT INTELLIGENCE

**Temporal Evidence Graph for Human-Centered Situation Awareness**

When a dependency disappears, which conclusions should you revisit? RI indexes a local repository, records the evidence behind its claims and shows how those claims change when you edit the source. Follow a call to its original line, remove one supporting path, then see why a claim survived or was withdrawn.

**[1.0.0 · stable](https://github.com/Shuchi-Anush/RESILIENT_INTELLIGENCE/releases/tag/v1.0.0)** · Windows x64 · local, single-user · no cloud account required

[Quick start](#quick-start) · [Tour](#tour) · [Interfaces](#interfaces) · [Research](#research) · [Release and contributions](#release-and-contributions)

![RI Knowledge showing a selected belief and the evidence supporting it in Pulse](showcase/knowledge.png)

## Quick start

Use PowerShell 7, CPython 3.12.16 at `D:\Python312\python.exe`, uv on PATH and Node 24.24.0 with npm 12.2.3. Start in the repository root or a fresh, short local path containing the verified source distribution. Check the archive and manifest against the separately received checksums before running any code. Keep at least 4 GiB each of available physical memory and commit headroom before building or starting.

```powershell
& D:\Python312\python.exe -IB scripts/verify_source.py
.\ri.ps1 install
.\ri.ps1 --version
.\ri.ps1 start
.\ri.ps1 status
```

Run each command separately and stop on errors. Use `install --offline` only with prefilled project caches for both uv and npm. The first start builds the application. Subsequent starts check the build inputs and outputs. Expect ready with owned, API and proxy checks true. Open [RI on this computer](http://127.0.0.1:3000).

**Try an evidence change.** Place a disposable copy of an authorized repository under `repositories/`. Import that folder from Overview and index it. Alternatively, create the bundled ten-file example using the CLI.

```powershell
$example = .\ri.ps1 example | ConvertFrom-Json
$project = $example.project
.\ri.ps1 guide $project
.\ri.ps1 ask $project 'Who calls run_graphify_update?'
.\ri.ps1 ask $project 'Who calls NoSuchRIFunctionXYZ?'
```

The first question uses a real symbol in the bundled source. Verify its citation in the original file. The second should yield no supported facts. Keep a copy of the original bytes outside the import directory. Edit a call in the disposable copy, check Changes, then try to export before refreshing. RI should refuse a current export. Refresh, inspect Research and Timeline, then restore the bytes and refresh once more. An identical file hash can return at a later sequence.

```powershell
.\ri.ps1 changes $project
.\ri.ps1 refresh $project
.\ri.ps1 research $project
.\ri.ps1 stop
.\ri.ps1 status
```

Keep ports 3000 and 8153 on loopback. RI assumes a trusted user and has no multi-user authentication. Do not expose it through a public proxy. Keep the source folder available at its original path. Restart from this same root to reopen projects. Never replace an existing registry with a fresh installation or copy a live database between installations.

## Tour

These screenshots document the internal 0.3.0 Pulse demonstration. Diagnostics shows that historical version. They are not a stable release acceptance run. The example bundled with the CLI is a separate corpus.

| Explore a call graph | Inspect a grounded answer |
| --- | --- |
| ![Explore](showcase/explore.png) | ![Ask RI](showcase/ask.png) |

| Start and investigate | Follow the evidence | Maintain and share |
| --- | --- | --- |
| [Overview](showcase/overview.png) · import and index | [Knowledge](showcase/knowledge.png) · support graph | [Revalidate](showcase/revalidate.png) · rules and previews |
| [Explore](showcase/explore.png) · structure | [Changes](showcase/changes.png) · source drift | [Academy](showcase/academy.png) · guided actions |
| [Ask RI](showcase/ask.png) · cited answers | [Evidence](showcase/evidence.png) · assertions | [Wiki](showcase/wiki.png) · repository guide |
| [Research](showcase/research.png) · compare work | [Timeline](showcase/timeline.png) · revisions | [Exports](showcase/exports.png) · offline handoff |

[Integrations](showcase/integrations.png) · [Diagnostics](showcase/diagnostics.png) · [Settings and licenses](showcase/settings.png)

## How knowledge changes

```mermaid
flowchart LR
  S[Authorized sources] --> I[Hashed inventory]
  I --> G[Structural analysis]
  G --> A[RI assertions]
  A --> B[Beliefs and explicit supports]
  B --> H[(Temporal ledger)]
  I --> D[Change detection]
  D --> T[Select dependent beliefs]
  B --> T
  T --> R[Revalidate and explain]
  R --> H
  H --> V[Web, CLI, API and agents]
```

A call edge describes structure. A support record explains which evidence a rule depends on. Losing one support need not invalidate the conclusion. System time records when RI recorded a state. Valid time describes when a claim applies, where known. Saved Work Memory remains separate from authoritative belief state.

- **IRON MAN** guides human augmentation. Check the evidence and retain the decision.
- **AMARAN** motivates reasoning under evolving uncertainty. An unsupported answer can remain unknown.
- **FUTURE GENERATIONS** motivates reconstructable knowledge. Revisions preserve what was previously supported.

## Interfaces

RI uses a shared FastAPI service and project-scoped SQLite ledgers. The Next.js, React and TypeScript frontend uses Tailwind CSS. Python dependencies are locked with uv and frontend dependencies with npm. Structural analysis uses a pinned native implementation described in [third-party notices](THIRD_PARTY_NOTICES.md). Optional local model selection cannot write authoritative beliefs.

| Channel | Entry point | Boundary |
| --- | --- | --- |
| Web | [Root launcher](ri.ps1) | Local browser, project selection and recovery |
| CLI | `.\ri.ps1 cli --help` | Calls the running service |
| REST | `GET /api/projects/v1/capabilities` | Discover product and protocol versions separately |
| Local MCP | `.\ri.ps1 mcp PROJECT_ID` | Read-only STDIO for one project |
| Agent guidance | [RI context skill](skills/ri-context/SKILL.md) | Opt in per project after review |
| Knowledge sharing | Wiki, reports, structured exports and interactive offline HTML | Snapshot artifacts, not a database restore |
| Local developer workflows | Review a known Git head, opt-in watch and merge preview | No hosted PR automation or automatic Git merge |

```powershell
Invoke-RestMethod http://127.0.0.1:8153/api/projects/v1/capabilities
Invoke-RestMethod "http://127.0.0.1:8153/api/projects/$project/v1/guide"
```

Configure a local MCP client using the selected project's Integrations screen. Call `ri_snapshot` first. Pass both returned snapshot fields to `ri_context` with operation `summary`. Refuse stale results, check the source and ask before refresh. The MCP transport is local. No published SDK, hosted connector, extension, native application or browser installation is required or claimed.

### Local distribution previews

The [client and host guide](delivery/README.md) covers offline wheel builds, a Python snapshot example, the opt-in advisory hook, the Chromium popup and the VS Code command. Extension tests simulate host calls. They do not certify installation. A standalone browser window still needs RI. Offline exports do not include an editable ledger.

See the [version policy](delivery/VERSIONING.md) for compatibility, upgrade and rollback, and the [release notes](release/RELEASE-NOTES.md) for supported scope.

## Research

**Harness for RI** covers the engineering tools, tests and independent checks. **Harness of RI** is the evidence and revalidation mechanism. **Harness by RI** is how humans and agents query the same committed knowledge.

In a recorded 15-rule review fixture, the unrelated change selected 0 of 15 existing evaluations. Removing a support selected 2 of 15. Rename and deletion selected 3 of 15 with one addition counted separately. These runs agreed with full recomputation. Agreement alone cannot prove rule correctness. Evaluation counts are not latency, token savings or universal performance results. See [experiment methodology](experiments/README.md) and [tests](backend/tests).

## Release and contributions

The product version comes from [Python project metadata](backend/pyproject.toml). Protocol v1, schema identity, dependency versions and production build IDs have independent meanings. Version 1.0.0 is the first stable release.

**Changes since the internal 0.3.0 baseline** include an installable local Python reader, opt-in status integrations and automated version checks. The earlier baseline already supported freshness enforcement and durable comparisons. See release notes (release/RELEASE-NOTES.md), changelog (release/CHANGELOG.md), verification (release/VERIFICATION.md) and security guidance (release/SECURITY.md) in the repository.

For a contribution, use a focused branch, a disposable fixture and tests for both success and refusal. Include the affected runtime profile and reproduction command. Exclude local projects, caches, credentials, student records and private research. Do not report suspected secrets in public issues.

**Next priorities** are reproducible cross-platform validation, safe historical access and independent evaluation on more corpora. [Container setup](containers/README.md) is experimental. See the [license](LICENSE) and [source credits](THIRD_PARTY_NOTICES.md).
