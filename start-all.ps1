# /start-all.ps1
# Market Mirror - launch the frontend, backend, and data worker.
# The existing start.py runs all mandatory tests before serving the app.
[CmdletBinding()]
param([switch]$NoBrowser)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$Python = Join-Path $Root '.venv\Scripts\python.exe'
$Launcher = Join-Path $Root 'start.py'
$Url = 'http://127.0.0.1:8000'
$BrowserJob = $null
$ExitCode = 1

Push-Location -LiteralPath $Root
try {
    if (-not (Test-Path -LiteralPath $Launcher -PathType Leaf)) {
        throw 'Place start-all.ps1 in the MarketMirror root folder, next to start.py.'
    }
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        if (Get-Command python -ErrorAction SilentlyContinue) { & python scripts/setup.py } elseif (Get-Command py -ErrorAction SilentlyContinue) { & py -3.13 scripts/setup.py } else { throw 'Install Python 3.12 or 3.13, then reopen PowerShell.' }
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $Python)) { throw 'Python setup failed; review the output.' }
    }
    # Upgrade existing environments when the dependency manifest changes.
    $Requirements = Join-Path $Root 'requirements.txt'
    $DependencyStamp = Join-Path $Root '.venv\marketmirror-requirements.sha256'
    $ManifestHash = (Get-FileHash -LiteralPath $Requirements -Algorithm SHA256).Hash
    $InstalledHash = if (Test-Path -LiteralPath $DependencyStamp) { (Get-Content -LiteralPath $DependencyStamp -Raw).Trim() } else { '' }
    if ($InstalledHash -ne $ManifestHash) {
        Write-Host 'Checking and updating Python dependencies...' -ForegroundColor Cyan
        & $Python -m pip install -r $Requirements
        if ($LASTEXITCODE -ne 0) { throw 'Dependency update failed; review the output.' }
        Set-Content -LiteralPath $DependencyStamp -Value $ManifestHash -Encoding ascii
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Root '.env') -PathType Leaf)) {
        throw 'Missing .env. Copy .env.example to .env and configure both MySQL accounts.'
    }
    & $Python -m scripts.update_env
    if ($LASTEXITCODE -ne 0) { throw 'Environment update failed.' }
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        throw 'Node.js is missing from PATH. Install Node.js 22 and reopen PowerShell.'
    }
    $NodeVersion = [version](& node -p 'process.versions.node')
    if ($LASTEXITCODE -ne 0 -or $NodeVersion.Major -ne 22 -or $NodeVersion -lt [version]'22.16.0') {
        throw "Node.js $NodeVersion is unsupported by package.json. Install a Node 22 release at least 22.16.0, reopen PowerShell, then rerun this script."
    }
    $NodeLock=Join-Path $Root 'package-lock.json'
    $NodeStamp=Join-Path $Root 'node_modules\marketmirror-lock.sha256'
    $NodeHash=(Get-FileHash -LiteralPath $NodeLock -Algorithm SHA256).Hash
    $PriorNodeHash=if(Test-Path $NodeStamp){(Get-Content $NodeStamp -Raw).Trim()}else{''}
    if ($PriorNodeHash -ne $NodeHash -or !(Test-Path (Join-Path $Root 'node_modules\c8\bin\c8.js'))) {
        & npm ci
        if ($LASTEXITCODE -ne 0) { throw 'npm ci failed.' }
        Set-Content $NodeStamp $NodeHash -Encoding ascii
    }
    if (-not (Get-Command mysql.exe -ErrorAction SilentlyContinue) -or -not (Get-Command mysqldump.exe -ErrorAction SilentlyContinue)) {
        $mysqlBin = Get-ChildItem 'C:\Program Files\MySQL' -Directory -Filter 'MySQL Server*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName 'bin' } | Where-Object { (Test-Path (Join-Path $_ 'mysql.exe')) -and (Test-Path (Join-Path $_ 'mysqldump.exe')) } | Select-Object -First 1
        if ($mysqlBin) { $env:Path = "$mysqlBin;$env:Path" }
    }
    & $Python -c "from pathlib import Path; from playwright.sync_api import sync_playwright; p=sync_playwright().start(); ok=all(Path(b.executable_path).is_file() for b in (p.chromium,p.firefox,p.webkit)); p.stop(); raise SystemExit(0 if ok else 1)"
    if ($LASTEXITCODE -ne 0) {
        & $Python -m playwright install chromium firefox webkit
        if ($LASTEXITCODE -ne 0) { throw 'Playwright browser installation failed.' }
    }
    & $Python -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'Python dependency compatibility check failed.' }
    # Do not open an unrelated or previously running server.
    if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
        throw 'Port 8000 is already in use. Stop the existing server before restarting.'
    }

    Write-Host "`n MARKET MIRROR - STARTUP VERIFICATION" -ForegroundColor Yellow
    Write-Host 'Running critical startup checks. Comprehensive automated tests run weekly.'
    Write-Host 'The frontend, API and data worker start only after the gate passes.'
    Write-Host "Website: $Url" -ForegroundColor Cyan
    Write-Host 'Press Ctrl+C to stop the server.'

    if (-not $NoBrowser) {
        # This job only watches readiness; it never starts or bypasses the server.
        $BrowserJob = Start-Job -ArgumentList $Url -ScriptBlock {
            param($Address)
            $Deadline = (Get-Date).AddMinutes(30)
            while ((Get-Date) -lt $Deadline) {
                try {
                    $Health = Invoke-RestMethod -Uri "$Address/api/health" -TimeoutSec 3 -ErrorAction Stop
                    if ($Health.status -eq 'ok') {
                        Start-Process -FilePath $Address
                        return
                    }
                } catch {
                    # The application is not ready yet.
                }
                Start-Sleep -Seconds 2
            }
        }
    }

    # Run in the foreground to retain output, exit status and Ctrl+C handling.
    & $Python -u $Launcher
    $ExitCode = $LASTEXITCODE
    if ($ExitCode -ne 0) {
        Write-Host "Startup or server failed (exit $ExitCode). Review the output above and runtime\quality\." -ForegroundColor Red
    }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    $ExitCode = 1
} finally {
    if ($null -ne $BrowserJob) {
        Stop-Job -Job $BrowserJob -ErrorAction SilentlyContinue
        Remove-Job -Job $BrowserJob -Force -ErrorAction SilentlyContinue
    }
    Pop-Location
}
exit $ExitCode
