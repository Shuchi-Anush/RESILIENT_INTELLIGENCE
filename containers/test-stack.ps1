# Run after building both images in the recovery root. Creates a fresh volume per run.
$ErrorActionPreference = 'Stop'
$project = 'ri-smoke-' + [guid]::NewGuid().ToString('N').Substring(0,12)
$api = 'http://127.0.0.1:3001/api'

function Invoke-RecoveryCompose {
    & docker compose -p $project -f "$PSScriptRoot/../compose.yaml" @args
    if ($LASTEXITCODE) { throw "Compose returned $LASTEXITCODE for $project" }
}

function Get-RecoverySnapshot([string] $id) {
    $status = Invoke-RestMethod "$api/projects/$id/workspace/api/status" -TimeoutSec 15
    if ($status.status -ne 'ONLINE' -or $status.degraded -or $status.derived_pending -or
        $status.extractor_version -ne '0.9.133' -or $status.total_assertions -lt 1 -or !$status.corpus_id) {
        throw 'Missing healthy project snapshot'
    }
    $status | Select-Object corpus_id, extractor_version, total_assertions, total_beliefs, last_system_time
}

Write-Host "Isolated Compose smoke project $project"
try {
    Invoke-RecoveryCompose up --no-build --wait --wait-timeout 150
    $null = Invoke-WebRequest 'http://127.0.0.1:3001/' -TimeoutSec 20
    if ((Invoke-RestMethod "$api/projects" -TimeoutSec 10).projects.Count -ne 0) {
        throw 'Fixture requires a fresh volume'
    }
    $id = (Invoke-RestMethod "$api/projects" -TimeoutSec 45 -Method Post -ContentType application/json -Body '{"path":"/source"}').id
    $ops = "$api/projects/$id/operations"
    $op = Invoke-RestMethod $ops -TimeoutSec 20 -Method Post -ContentType application/json -Body '{"kind":"index"}'
    $expiry = [datetime]::UtcNow.AddMinutes(5)
    do {
        Start-Sleep -Seconds 2
        $op = Invoke-RestMethod "$ops/$($op.id)" -TimeoutSec 15
        if ([datetime]::UtcNow -ge $expiry) { throw 'Index timeout' }
    } while ($op.state -in 'queued','running')
    if ($op.state -ne 'succeeded') { throw "Index $($op.id) ended $($op.state)" }
    $before = Get-RecoverySnapshot $id
    Invoke-RecoveryCompose down --timeout 60
    Invoke-RecoveryCompose up --no-build --wait --wait-timeout 150
    $after = Get-RecoverySnapshot $id
    if (($before | ConvertTo-Json) -cne ($after | ConvertTo-Json)) { throw 'Project changed after restart' }
    [ordered]@{project=$project; id=$id; operation=$op.id; before=$before; after=$after} | ConvertTo-Json
} finally {
    Invoke-RecoveryCompose down --timeout 60
}
