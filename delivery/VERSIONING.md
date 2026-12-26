# RI release policy

Current internal release candidate **1.0.0-rc.1**. First stable target **1.0.0**. The earlier 0.3.0 was an internal development baseline. It was never an official GitHub Release. Do not tag or publish the historical line or this RC.

## Authoritative identity

Use [SemVer 2.0.0](https://semver.org/spec/v2.0.0.html). The authoritative value is project.version in [backend/pyproject.toml](../backend/pyproject.toml). RI uses stable X.Y.Z or X.Y.Z-rc.N with positive numbered candidates. No build suffix is needed. Public tags add a leading v. Never reuse a published version for different bytes.

| Value | Meaning |
| --- | --- |
| 1.0.0-rc.1 | Product and OpenAPI info version, CLI, capabilities product_version, frontend, web manifest name and local development extension version |
| 1.0.0rc1 | [Python normalized distribution version](https://packaging.python.org/en/latest/specifications/version-specifiers/) in uv.lock and the wheel. The SDK reports SemVer. |
| 1.0.0.1 | [Chromium numeric extension version](https://developer.chrome.com/docs/extensions/reference/manifest/version). version_name carries RI SemVer. The last field orders RC 1–65534 before stable 65535. The proposed stable encoding is 1.0.0.65535. |
| v1 | Local API protocol. The integer version field remains 1. It is independent of the product version. |

VS Code is a local development adapter. A [Marketplace prerelease](https://code.visualstudio.com/api/working-with-extensions/publishing-extension) requires separate packaging and review. A commit identifies history, the manifest identifies source bytes, a BUILD_ID identifies a local production bundle and a qualification ID identifies an execution. None determines model, grammar, extractor, database or export compatibility.

## Intended public compatibility starting at 1.0.0

The release owner must enumerate supported surfaces before the stable tag. The baseline includes root launcher commands and exit semantics, documented CLI JSON, REST v1 project guide and context fields and errors, local MCP tool names and input contracts, and supported export descriptors. If accepted for publication, the Python contract is Snapshot.current and Snapshot.read. Internal modules, diagnostic strings, browser layout, previews and experimental adapters are not stable API. Check named fields and tolerate additive metadata.

- Patch increments correct compatible behavior. Minor increments add compatible functions or announce deprecations. Major increments cover removals, changed required inputs, incompatible output meaning or changed identity, freshness and permission guarantees. Mark deprecated contracts in the changelog before removal.
- Never interpret missing evidence as proof. Both hash and sequence identify snapshot context. Stale reads must not be represented as current. Preserve explicit evidence dependencies and distinguish system from valid time.
- Preserve database bindings and file-format identities separately. An incompatible schema or extractor requires an explicit migration plan and separate qualification. A version bump is never permission to rewrite data.

## Candidate, promotion and rollback

1. Edit the authority first. Align only product metadata in npm, uv, extensions, client, citation, notes and documentation. Verify dependency identities separately. Run uv lock --check, CLI version and contract checks, production launch and applicable browser, persistence and rollback gates. Verify the source manifest and release metadata with .github/scripts/verify-ri-release.py.
2. Keep each tested snapshot immutable. New corrective work after sealing requires another candidate and affected verification. Record test scope by artifact hash. A prerelease pass never creates a stable release.
3. After agreed scope qualification prepare the stable version change, update all representations, rebuild and qualify those exact bytes. Require human acceptance, disclosure approval of all reachable content and workflow authorization. Use reviewed main, a non-forced update, verified remote tree and successful commit-linked CI. Only then create the annotated stable tag, attach only approved checksummed assets, download and verify them. Never publish a private qualification archive.
4. Before upgrades record current launcher status, source manifest, project IDs, versions, original paths, snapshot sequences and hashes. Stop via the root launcher and preserve the matching installation and protected state. Test upgrades using disposable data first. Install into an empty location with matching prerequisites. Do not move an existing bound project by copying its database. A fresh import is new knowledge state.
5. For rollback stop the new process, confirm port release, return to the preserved matching installation and registry at their original paths, verify hashes and check project identity, current source, history and memory. If bindings disagree, stop and request a supported migration. After publication use a reviewed forward fix or new patch release. Never overwrite old release assets, move a tag or force-push.
