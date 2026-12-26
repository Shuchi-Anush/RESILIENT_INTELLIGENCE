# Run from the proposed product root with a Linux Docker engine.
$ErrorActionPreference = 'Stop'
$project = 'ri-fixtures-' + [guid]::NewGuid().ToString('N').Substring(0,12)
$compose = @('compose', '-p', $project, '-f', "$PSScriptRoot/services.yaml")
$old = $env:RI_EPHEMERAL_PG_KEY
try {
    $env:RI_EPHEMERAL_PG_KEY = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
    & docker @compose --parallel 1 build check
    if ($LASTEXITCODE) { throw 'Service probe image build failed' }
    & docker @compose up --no-build --abort-on-container-exit --exit-code-from check
    if ($LASTEXITCODE) { throw 'Service probe failed' }
} finally {
    & docker @compose down
    $cleanup = $LASTEXITCODE
    $env:RI_EPHEMERAL_PG_KEY = $old
    if ($cleanup) { Write-Warning "Check isolated project $project for containers still running" }
}
