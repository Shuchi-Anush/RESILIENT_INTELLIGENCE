#requires -Version 7.0
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot 'backend/.venv/Scripts/python.exe'
if (!$args.Count -or $args[0] -in @('help','--help','-h')) {
    Write-Output @'
RESILIENT INTELLIGENCE | local Windows workspace
  .\ri.ps1 --version                         Show the RI product version
  .\ri.ps1 install [--offline]                Prepare locked project dependencies
  .\ri.ps1 start [--import-root DIR]         Start at http://127.0.0.1:3000
  .\ri.ps1 status                            Verify both servers and proxy
  .\ri.ps1 stop                              Stop only this managed launch
  .\ri.ps1 start --help                      Local model and import options
  .\ri.ps1 cli --help                        Discover project commands
Import a source folder under repositories/ by default. Use the same root on restart.
'@
    exit 0
}
if ($args[0] -eq 'install') { $python = 'D:\Python312\python.exe' }
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Missing $python. Check the Python 3.12.16 prerequisite and run .\ri.ps1 install."
}
if ($args[0] -in @('install','start','status','stop')) {
    & $python -IB "$PSScriptRoot/scripts/windows.py" @args
} else {
    if ($args[0] -eq 'cli') { $args = @($args | Select-Object -Skip 1) }
    & $python -EBs "$PSScriptRoot/backend/cli.py" @args
}
exit $LASTEXITCODE
