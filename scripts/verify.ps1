param([Parameter(Mandatory)] [string]$Run, [Parameter(ValueFromRemainingArguments)] [string[]]$Tests)
$ErrorActionPreference='Stop'
if ($Run -notmatch '^[a-z0-9_-]+$') {throw "Invalid run name"}
New-Item -ItemType Directory -Force "$PSScriptRoot/../receipts" | Out-Null
if (Test-Path "$PSScriptRoot/../receipts/$Run.log") {throw "Choose a fresh run name"}
Set-Location "$PSScriptRoot/../backend"
$case = (New-Item -ItemType Directory "tmp/$Run").FullName
$env:RI_DATA_DIR="$case/data"
$env:RI_DATABASE_PATH="$case/data/db.sqlite"
$env:RI_REDIS_ENABLED="0"
$env:RI_DATABASE_URL=$null
$env:RI_REDIS_URL=$null
$env:GRAPHIFY_OUT="graphify-out"
$env:GRAPHIFY_NO_AUTO_REFRESH="1"
$env:GRAPHIFY_BACKEND="none"
$env:GRAPHIFY_ALLOW_LOCAL_PROVIDERS="0"
$env:GRAPHIFY_QUERY_LOG_DISABLE="1"
$env:PYTHONDONTWRITEBYTECODE="1"
$env:MPLCONFIGDIR="$case/mpl"
$env:USERPROFILE=$case
$env:HOME=$case
$env:TEMP=$case
$env:TMP=$case
$env:GIT_OPTIONAL_LOCKS="0"
$env:GIT_CEILING_DIRECTORIES=$case
$testPython = if ($env:RI_TEST_PYTHON) { (Resolve-Path -LiteralPath $env:RI_TEST_PYTHON).Path } else { "./.venv/Scripts/python.exe" }
& $testPython -IB -m pytest -p no:cacheprovider --basetemp "$case/cases" -q -ra --tb=short @Tests *> "../receipts/$Run.log"
$code=$LASTEXITCODE
Get-Content "../receipts/$Run.log" -Tail 16
exit $code
