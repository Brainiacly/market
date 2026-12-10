# /reset-models.ps1
[CmdletBinding()]
param([switch]$Apply)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (!(Test-Path '.venv/Scripts/python.exe')) { throw 'Existing Python environment not found. Install dependencies first.' }
if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { throw 'Stop Market Mirror (Ctrl+C) before resetting models.' }
$py = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if ($Apply) {
    Write-Host 'This archives and removes ALL current model versions and forecasts, including any approved model. Market data and admin accounts stay intact.'
    if ((Read-Host 'Type RESET MODELS to proceed') -cne 'RESET MODELS') { throw 'Cancelled; nothing reset.' }
    & $py -m marketmirror.model_reset --apply
} else { & $py -m marketmirror.model_reset }
if ($LASTEXITCODE -ne 0) { throw 'Reset did not complete. Review the error and any recovery archive before retrying.' }
