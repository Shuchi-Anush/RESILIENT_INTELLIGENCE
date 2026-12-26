# Optional Linux Compose profile

Use a local Linux engine and PowerShell 7. Run from the extracted product root. Close the native demo and other heavy workloads first. The initial build needs approved image and package registry access or equivalent preloaded caches. It does not need API credentials or a model. The Python, Node and uv image tags are exact versions. Registry availability, image digests and Linux wheel availability require a real build. The app uses the vendor in the package, frozen Python lock and npm lock. The Windows venv and installed frontend tree never enter these images.

## SQLite and the local web app

Choose a reviewed disposable repository containing only authorized source. Omit the assignment to use the bundled historical RI comparison source. Keep the same host source and Compose project name on each restart. A different repository needs a different project name, since the container path is always `/source`. Never mount the entire workspace, a home directory, a historical corpus or a Docker socket.

```powershell
$env:RI_CONTAINER_SOURCE = (Resolve-Path -LiteralPath .\repositories\my-disposable-checkout).Path
docker compose config --quiet
docker compose --parallel 1 build
docker compose images
docker image inspect ri-recovery-api:0.9.133 ri-recovery-web:0.9.133 --format '{{.Id}}'
docker compose up --no-build --wait --wait-timeout 150
docker compose ps
Invoke-RestMethod http://127.0.0.1:3001/api/projects
docker stats --no-stream (docker compose ps -q)
```

Stop on any command failure. Open http://127.0.0.1:3001, import `/source`, index and wait for success. Edit the disposable checkout on the host and refresh from RI. The bind mount is read-only inside the API container. Web and API share a network namespace to preserve the local host and origin checks. Only the web and API ports are published, both on host loopback. Direct API traffic uses http://127.0.0.1:8154. Health probes cover the project registry and the complete proxy path. They do not certify indexing or knowledge correctness. No host Ollama, PostgreSQL or Redis is required.

Wait for queued work to finish. Stop both services together. The project-specific named volume stores all SQLite state and managed snapshots. Reuse the same images on restart. Do not run volume removal or attach a volume created by another Graphify version.

```powershell
docker compose stop --timeout 60
docker compose ps --all
docker compose up --no-build --wait --wait-timeout 150
Invoke-RestMethod http://127.0.0.1:3001/api/projects
docker compose down --timeout 60
```

If startup fails, inspect `docker compose logs --tail 80` locally for private information. Stop the stack and retain volumes and image IDs. Never replace a failing image with a different runtime pin just to make the build pass.

## Qualification

Run these serially after stopping the interactive stack. The first uses previously built local images, creates a distinct generated project and leaves its named volume available. It checks a proxied import and index, then compares the committed project status after container recreation. The second builds a dedicated test image and confines all three processes to one namespace with loopback only. It checks a real Redis cache hit and a PostgreSQL-backed single-corpus API bootstrap and reopen against private, ephemeral state. This does not switch project storage to PostgreSQL, qualify all ledger operations, migrate historical data or test host services.

```powershell
pwsh -NoProfile -File containers/test-stack.ps1
pwsh -NoProfile -File containers/test-services.ps1
```

The static config and script syntax receipt is [config-check.json](config-check.json). Linux execution requires separate successful build and run receipts. In particular, tagged images are not immutable digests. Record the exact resulting IDs and candidate source hashes together before distribution.
