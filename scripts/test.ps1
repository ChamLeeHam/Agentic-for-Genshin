param([string]$PythonPath = 'python')
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot
try {
    & $PythonPath -m unittest discover -s tests -t . -v
    if ($LASTEXITCODE -ne 0) { throw 'Python regression tests failed.' }
} finally { Pop-Location }
