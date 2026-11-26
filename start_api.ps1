Set-Location $PSScriptRoot
if (Test-Path .env) {
    Get-Content -LiteralPath .env -Encoding UTF8 | ForEach-Object {
        if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
            [Environment]::SetEnvironmentVariable($matches[1],$matches[2].Trim().Trim('"').Trim("'"),'Process')
        }
    }
}
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path $python)) { throw 'Python virtual environment not found. Create .venv and install requirements as described in README.md.' }
& $python -m tools.run_api
