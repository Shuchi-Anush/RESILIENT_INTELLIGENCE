# Release verification

Read the selected source and archive hashes from closure-checkpoint.json. Build identifiers are local to the installation. Rebuild the ZIP from the root using the frozen archive timestamp.

```powershell
$record = Get-Content release/closure-checkpoint.json -Raw | ConvertFrom-Json
D:\Python312\python.exe -IB .github/scripts/rebuild-source.py . $record.archive --date 2026-12-26 --manifest-sha256 $record.manifest_sha256
if ((Get-FileHash $record.archive).Hash -ne $record.archive_sha256) { throw 'Archive differs' }
```

Use a fresh output path. Verify the source kit and client wheel against the published checksums. Never upload the working tree, raw receipts, historical data, caches or recordings. Review ancestry separately before any push. The Windows CI job requires a protected private runner and explicit dispatch. No hosted CI result is claimed.

## Verification scope

The historical internal 0.3.0 version-alignment build passed a managed Windows launch, proxy checks, 15 route captures, 13 frontend unit tests, positive and negative answer controls, local MCP reads, stale-pin refusal and graceful shutdown. Earlier canonical restart and freshness tests are distinct evidence. Hosted CI, independent acceptance of this build, publication and remote deployment remain separate decisions.

## Stable version verification

Product 1.0.0 has its own verification scope. The Windows launch, previous screenshots and prior tests above remain historical. Verify the CLI with both normal and isolated Python. The local client test checks identity, stale rejection and scoped exports. Check adapters with node delivery/contracts.cjs. Distinguish simulated hosts from an installed product. See the [version policy](../delivery/VERSIONING.md).

## Repeated download regression

Generate offline HTML, leave the download open, read the Wiki and regenerate the export. Verify identical bytes and snapshot. Change a supported file and require HTTP 409 on generation and download before refresh. After refresh verify the new snapshot and reject the old query pin. Restore and refresh, then verify restart persistence. Do not treat a locked destination as evidence of source drift.

## Research boundaries

In earlier engineering checks, three separate Python runs passed 43, 44 and 3 tests. Frontend units passed 13/13. Component-level delayed-response checks and FastAPI encoded-ID checks are distinct from browser acceptance. Graphify supplies structural extraction. On the recorded example the adapter reported 115 assertions (18 inferred), the raw graph 112 edges (18 inferred), and the clustered presentation 98 edges (12 inferred). These counts measure different representations.

RI tests cover evidence dependency changes, alternative support, stale revision rejection, temporal history, durable comparator receipts and independent ledger counts. The historical targeted / avoided / full counts were 5 / 176 / 181 on 0.9.129, 5 / 173 / 178 for one 0.9.132 edit, 11 / 700 / 711 for four transitions and 12 / 273 / 285 for the five-transition recovery experiment. They measure evaluation workload only. Report computation, persistence, full comparison and end-to-end timing separately. Parity needs independent expected outcomes. Agent cost and effectiveness remain unmeasured. Compare plain search, guidance, Graphify and RI with fixed tasks, revisions, model, budgets, permissions and cache, recording correctness, tokens, setup, tools and time.

## Eleven interfaces

1. Local client wheel installation is distinct from package index publication.
2. Standalone browser artifacts need independent offline browser acceptance.
3. Scoped structural exports have prior coverage. No unrestricted ledger export or graph database write.
4. Web and REST launch locally. Independent browser acceptance remains open.
5. Local Git review has prior coverage. Hosted PR integration is deferred.
6. Scoped skill use has prior coverage. Personal host configuration is excluded.
7. The lifecycle check is opt-in. Specific agent-host execution needs independent evidence.
8. Repository hooks and watchers have prior bounded tests. Merge automation is unqualified.
9. Host guards are deferred.
10. Local read-only STDIO MCP has prior tests. Remote MCP is deferred.
11. The browser and VS Code prototypes need real host checks. Marketplace distribution requires separate authorization. Desktop, mobile and PWA installation are unqualified.
