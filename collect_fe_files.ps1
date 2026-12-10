# MarketMirror source collector. PowerShell 7+. Produces text, never a ZIP.
param(
    [string]$Root = $PSScriptRoot
)

$ErrorActionPreference = 'Stop'
$Root = (Get-Item -LiteralPath $Root -Force).FullName
$Output = Join-Path $Root 'contents.txt'
$Temp = Join-Path $Root ('.collector-' + [guid]::NewGuid().ToString('N') + '.tmp')

$excludeDirs = @(
    '.git', '.github', '.venv', 'venv', 'env', '.env', '__pycache__',
    'node_modules', 'node', 'dist', 'build', 'coverage', 'htmlcov',
    '.vscode', '.idea', '.next', '.nuxt', '.vite', 'out', 'tmp', 'temp',
    '.cache', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.tox', '.nox',
    'runtime', 'data', 'raw', 'downloads', 'models', 'checkpoints', 'backups',
    'logs', 'test-results', 'artifacts', 'exports', 'secrets', 'credentials'
)
$extensions = @(
    '.py', '.pyi', '.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx',
    '.html', '.htm', '.css', '.scss', '.sql', '.ps1', '.psm1', '.psd1',
    '.bat', '.cmd', '.sh', '.json', '.toml', '.ini', '.cfg', '.conf',
    '.yaml', '.yml', '.xml', '.svg', '.md', '.rst', '.txt', '.csv',
    '.j2', '.jinja', '.jinja2', '.vue', '.svelte'
)
$specialNames = @('Dockerfile', 'Makefile', 'Procfile', '.coveragerc')
$instructions = @(
    'README.md', 'README.txt', 'INSTALL.md', 'INSTRUCTIONS.md',
    'INSTRUCTIONS.txt', 'Installation.txt', 'Database.txt', 'Operations.txt',
    'Authenticator.txt', 'Email.txt', 'ServerSetup.txt', 'ModelReset.txt',
    'SettingsSearch.txt', 'PreparedMarket.txt'
)

function Get-ProjectSource {
    param([string]$Directory)

    foreach ($item in (Get-ChildItem -LiteralPath $Directory -Force)) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        if ($item.PSIsContainer) {
            if ($item.Name -in $excludeDirs) { continue }
            if ($item.Name.StartsWith('.')) { continue }
            Get-ProjectSource -Directory $item.FullName
            continue
        }
        if ($item.Name -match '^(?:\.env|env)(?:$|[._-])') { continue }
        if ($item.Name -match '^(?:\.git|\.collector-|contents(?:$|[. _(-]))') { continue }
        if ($item.Name -match '^(?:credentials?|secrets?|passwords?|tokens?|private[-_]?keys?|service[-_]?accounts?|authenticator[-_]?secrets?)(?:$|[._-])') { continue }
        if ($item.Name -match '^(?:id_rsa|id_ed25519|\.netrc|\.npmrc|\.pypirc)(?:$|\.)') { continue }
        if ($item.Name -match '\.(?:log|bak|old|tmp|pem|key|pfx|p12)(?:$|\.)') { continue }
        if ($item.Extension -notin $extensions -and $item.Name -notin $specialNames) { continue }
        if ($item.Extension -eq '.csv' -and $item.Name -notmatch 'template|sample|fixture|example') { continue }
        $relative = [IO.Path]::GetRelativePath($Root, $item.FullName)
        if ($relative -match '(?:^|[\\/])docs[\\/]' -and $item.Name -notin $instructions) { continue }
        $item
    }
}

if ((Get-Item -LiteralPath $Root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'Project root cannot be a symbolic link or junction.'
}
if (Test-Path -LiteralPath $Output) {
    if ((Get-Item -LiteralPath $Output -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Output cannot be a symbolic link.'
    }
}
Write-Host "Target Root: $Root"
Write-Host "Target Output: $Output"
Write-Host 'Scanning files...'
$files = @(Get-ProjectSource -Directory $Root | Sort-Object FullName)
Write-Host "Files qualifying filter rules: $($files.Count)"
if ($files.Count -eq 0) { throw 'No matching files found.' }

$count = 0
$encoding = [System.Text.UTF8Encoding]::new($false, $true)
$writer = [System.IO.StreamWriter]::new($Temp, $false, $encoding)
try {
    foreach ($file in $files) {
        try {
            $content = [System.IO.File]::ReadAllText($file.FullName, $encoding)
            if ($content.Contains([char]0)) { continue }
        }
        catch {
            Write-Warning "Skipped unreadable file: $($file.FullName)"
            continue
        }
        $writer.WriteLine('========================================')
        $writer.WriteLine("FILE PATH: $($file.FullName)")
        $writer.WriteLine("FILENAME: $($file.Name)")
        $writer.WriteLine("SIZE_BYTES: $($file.Length)")
        $writer.WriteLine("EXTENSION: $($file.Extension)")
        $writer.WriteLine('----------------------------------------')
        $writer.WriteLine($content)
        $writer.WriteLine('')
        $count++
    }
}
finally {
    $writer.Dispose()
}
if ($count -eq 0) { throw 'No readable source files collected.' }
[System.IO.File]::Move($Temp, $Output, $true)
Write-Host "Collected $count files."
Write-Host "Done! Output saved to: $Output"
Write-Host 'Review source for embedded credentials before sharing.'
