# Security guidance

RI's verified profile is a local loopback Windows application. Use authorized disposable checkouts and isolated SQLite. Keep backend and frontend bound to loopback. Do not add proxy exposure, import credentials, store client secrets in corpus paths, or treat generated graph text as trusted commands.

Validate archive and manifest SHA-256 before executing release code. Pin dependencies and preserve upstream notices. Keep historic ledger versions and caches at their matching roots. Treat local logs, screenshots, project data and raw recovery packages as private.

Before release, assign a maintainer and a private reporting channel. Use the approved private channel for suspected vulnerabilities and give the candidate version, OS, sanitized error and affected workflow. Avoid public reproduction material containing private data. Review source integrity, allowlist, access model and release checks when fixing a confirmed defect.
