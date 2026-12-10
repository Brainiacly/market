# Explicit destructive database rebuild. Never run from start-all.ps1.
[CmdletBinding(SupportsShouldProcess=$true)]param()
$ErrorActionPreference='Stop'
Push-Location $PSScriptRoot
try {
    $Python=Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (!(Test-Path $Python)) { throw 'Run setup first, then stop the server.' }
    if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { throw 'Stop Market Mirror before rebuilding.' }
    & $Python -c "from marketmirror.config import database_url; a=database_url(); b=database_url(True); assert a.database=='marketmirror' and b.database=='marketmirror_test' and a.host in ('localhost','127.0.0.1') and b.host==a.host and a.port==b.port==3306, 'SQL targets only the two standard local schemas'"
    if ($LASTEXITCODE -ne 0) {throw 'Database target check failed.'}
    if (!(Get-Command mysql.exe -ErrorAction SilentlyContinue) -or !(Get-Command mysqldump.exe -ErrorAction SilentlyContinue)) {
        $mysqlBin = Get-ChildItem 'C:\Program Files\MySQL' -Directory -Filter 'MySQL Server*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName 'bin' } | Where-Object { (Test-Path (Join-Path $_ 'mysql.exe')) -and (Test-Path (Join-Path $_ 'mysqldump.exe')) } | Select-Object -First 1
        if ($mysqlBin) { $env:Path = "$mysqlBin;$env:Path" }
    }
    if (!(Get-Command mysql.exe -ErrorAction SilentlyContinue) -or !(Get-Command mysqldump.exe -ErrorAction SilentlyContinue)) {throw 'Add MySQL bin folder to PATH.'}
    if (!$PSCmdlet.ShouldProcess('marketmirror and marketmirror_test','Archive, drop, recreate and replay')) {return}
    if ((Read-Host 'Type REBUILD MARKET MIRROR to continue') -cne 'REBUILD MARKET MIRROR') {throw 'Cancelled.'}
    & $Python -m scripts.rebuild_db prepare
    if ($LASTEXITCODE -ne 0) {throw 'Backup or replay preparation failed. No database deleted.'}
    $Manifest=Get-ChildItem runtime\backups\rebuild-*.json | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (!$Manifest) {throw 'Replay manifest missing.'}
    $sql=(Join-Path $PSScriptRoot 'db\recreate.sql').Replace('\','/')
    & mysql.exe --host=127.0.0.1 --port=3306 --user=root --password --execute="source $sql"
    if ($LASTEXITCODE -ne 0) {throw 'SQL rebuild failed. Keep archive and manifest; restore manually.'}
    & $Python -m scripts.rebuild_db replay --manifest $Manifest.FullName
    if ($LASTEXITCODE -ne 0) {throw 'Replay failed. Original files and backup remain available.'}
    Write-Host 'Rebuild finished. Start normally; train and approve a compatible candidate when ready.'
} finally {Pop-Location}
