# Market Mirror: archive non-runtime documents and obsolete source/update exports.
# Default is preview. Use -Apply to move the listed files outside the project.
[CmdletBinding(SupportsShouldProcess=$true)]
param([string]$Root = $PSScriptRoot, [switch]$Apply)
$ErrorActionPreference = 'Stop'
$project = Get-Item -LiteralPath $Root -Force
if (-not $project.PSIsContainer -or ($project.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Select the real MarketMirror project directory, not a link.'
}
$Root = $project.FullName
foreach ($required in @('start.py','marketmirror','frontend','db','tests','README.md')) {
    if (-not (Test-Path -LiteralPath (Join-Path $Root $required))) { throw "Not the complete MarketMirror project: missing $required" }
}
$keep = @('README.md','README.txt','INSTALL.md','Installation.txt','INSTRUCTIONS.md','INSTRUCTIONS.txt','DATABASE.md','Database.txt','OPERATIONS.md','Operations.txt','Authenticator.txt','Email.txt','ServerSetup.txt','ModelReset.txt','SettingsSearch.txt','PreparedMarket.txt','TRACEABILITY.md','REFERENCES.md','LICENSE','LICENSE.md','LICENSE.txt','NOTICE','NOTICE.md','NOTICE.txt','COPYING','requirements.txt')
$docExt = @('.doc','.docx','.pdf','.ppt','.pptx','.odt','.odp','.drawio','.vsdx','.mmd','.puml','.dot','.md','.rst','.rtf','.txt')
$oldRootText = '^(?:IMPLEMENTATION_STATUS|VERIFICATION|FRONTEND|BACKEND|DESIGN|CHANGELOG|RELEASE_NOTES|UPDATE_NOTES|BUILD_DIAGRAMS|(?:Market[ _-]?Mirror|CSC68[67])(?:[ _-].*)?|contents[ _(-].*)\.(?:md|txt|rst)$'
$files = [System.Collections.Generic.List[System.IO.FileInfo]]::new()
function Add-Extra([System.IO.FileInfo]$File) {
    if ($File.Attributes -band [IO.FileAttributes]::ReparsePoint) { return }
    $files.Add($File)
}
function Scan-Docs([string]$Directory) {
    foreach ($item in Get-ChildItem -LiteralPath $Directory -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        if ($item.PSIsContainer) {
            if ($item.Name.StartsWith('.') -or $item.Name -in @('node_modules','__pycache__','runtime','data','models','backups','secrets','credentials','env','venv','logs','checkpoints','raw','downloads')) { continue }
            Scan-Docs $item.FullName
            continue
        }
        $rel = [IO.Path]::GetRelativePath($Root,$item.FullName).Replace('\','/')
        # Keep operational instructions, release gate and attribution at the docs root.
        # Preserve licensing/attribution files anywhere in the documentation tree.
        if ($item.Name -match '^(?:LICENSE|LICENCE|COPYING|NOTICE|ATTRIBUTION|THIRD[-_ ]PARTY|REFERENCES)(?:$|[._-])') { continue }
        if ($rel -match '^docs/[^/]+$' -and $item.Name -in $keep) { continue }
        if ($item.Name -match '^(?:\.env|env|secret|credential|password|token|private[-_]?key)(?:$|[._-])') { continue }
        # Move only document types or known diagram/verification assets, not arbitrary source.
        if ($item.Extension -in $docExt) { Add-Extra $item; continue }
        if ($rel -match '^docs/(?:diagrams|update-verification)/' -and $item.Extension -in @('.png','.jpg','.jpeg','.gif','.webp','.svg','.html','.htm','.xml','.json','.csv','.log','.css')) { Add-Extra $item }
    }
}
foreach ($item in Get-ChildItem -LiteralPath $Root -Force) {
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
    if ($item.PSIsContainer) {
        if ($item.Name -eq 'docs') { Scan-Docs $item.FullName }
        continue
    }
    if ($item.Name -in $keep -or $item.Name -eq 'contents.txt') { continue }
    if ($item.Extension -in @('.doc','.docx','.pdf','.ppt','.pptx','.odt','.odp','.drawio','.vsdx','.rtf') -or $item.Name -match $oldRootText -or $item.Name -match '^(?:MarketMirror-source|MarketMirror[-_].*(?:Update|Repair|Only)(?:\s*\(\d+\))?)\.zip$') { Add-Extra $item }
}
$ordered = @($files | Sort-Object FullName -Unique)
Write-Host "Project: $Root"
Write-Host "Mode: $(if ($Apply -and -not $WhatIfPreference) { 'ARCHIVE' } else { 'PREVIEW' })"
Write-Host "Files selected: $($ordered.Count)"
foreach ($file in $ordered) { Write-Host ([IO.Path]::GetRelativePath($Root,$file.FullName)) }
if (-not $Apply -or $WhatIfPreference -or $ordered.Count -eq 0) {
    Write-Host 'No files moved. Use -Apply after reviewing the list.'
    return
}
$archive = Join-Path $project.Parent.FullName ('MarketMirror-Removed-Docs-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8))
if (-not $PSCmdlet.ShouldProcess($Root,"Archive $($ordered.Count) selected files to $archive")) { return }
New-Item -ItemType Directory -Path $archive | Out-Null
$manifest = Join-Path $archive 'archive-manifest.txt'
Set-Content -LiteralPath $manifest -Value "Original project: $Root" -Encoding utf8
foreach ($file in $ordered) {
    # Recheck source; never follow links or overwrite existing archive contents.
    $current = Get-Item -LiteralPath $file.FullName -Force
    if ($current.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Source became a link: $($file.FullName)" }
    $relative = [IO.Path]::GetRelativePath($Root,$file.FullName)
    $destination = Join-Path $archive $relative
    $parent = Split-Path -Parent $destination
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    if (Test-Path -LiteralPath $destination) { throw "Archive collision: $destination" }
    Move-Item -LiteralPath $file.FullName -Destination $destination
    Add-Content -LiteralPath $manifest -Value $relative -Encoding utf8
}
Write-Host "Archived $($ordered.Count) files to: $archive"
Write-Host 'Database, program, tests, dependencies, models, credentials and market data were not changed.'
