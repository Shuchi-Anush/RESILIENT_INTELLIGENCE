# Run on a trusted disposable Windows validation worker with the exact project runtimes.
# Run with reviewed source and preloaded private .cache packs for -Offline.
#requires -Version 7.0
param(
    [Parameter(Mandatory)] [string] $ProductRoot,
    [Parameter(Mandatory)] [string] $ExpectedManifest,
    [switch] $Offline
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Resolve-Path -LiteralPath $ProductRoot)
function Assert-ExitCode([string] $Step) {
    if ($LASTEXITCODE) { throw "$Step exited $LASTEXITCODE" }
}
if ($ExpectedManifest -notmatch '^[a-fA-F0-9]{64}$' -or
    (Get-FileHash -LiteralPath source-manifest.json).Hash -ne $ExpectedManifest) {
    throw 'Review the selected manifest before staging validation'
}
foreach ($folder in 'backend/.venv','backend/runtime','frontend/node_modules','frontend/.next','experiments/runs') {
    if (Test-Path -LiteralPath $folder) { throw "Choose a fresh staging checkout without $folder" }
}
$runtime = 'D:/Python312/python.exe'
& $runtime -IB scripts/verify_source.py
Assert-ExitCode 'Source verification'

if ($Offline) { .\ri.ps1 install --offline } else { .\ri.ps1 install }
Assert-ExitCode 'Frozen installation'
pwsh -NoProfile -File scripts/verify.ps1 release-contracts tests/test_project_research.py tests/test_recovery.py tests/test_guided.py tests/test_graphify_132_contract.py tests/test_unified_contract.py tests/test_offline_html.py
Assert-ExitCode 'Backend and contracts'
node scripts/unit.mjs
Assert-ExitCode 'Frontend unit'
$env:NEXT_TELEMETRY_DISABLED = '1'
$env:RI_LAUNCH_BUILD = '1'
$env:PYTHONHASHSEED = '0'
Push-Location frontend
try {
    node node_modules/eslint/bin/eslint.js src next.config.ts
    Assert-ExitCode 'Frontend lint'

}
finally { Pop-Location }
# The product launcher builds in a disposable directory and checks proxy readiness.
try {
    .\ri.ps1 start
    Assert-ExitCode 'Production build, type verification and health'
    .\ri.ps1 status
    Assert-ExitCode 'Managed process and proxy checks'
}
finally {
    .\ri.ps1 stop
    Assert-ExitCode 'Managed shutdown'
}
& ./backend/.venv/Scripts/python.exe -B experiments/e1.py --sizes 8 --trials 1
Assert-ExitCode 'Synthetic research smoke'
& ./backend/.venv/Scripts/python.exe -B experiments/portable.py --smoke
Assert-ExitCode 'Bundled corpus research smoke'
& $runtime -IB scripts/verify_source.py
Assert-ExitCode 'Post-run byte verification'
