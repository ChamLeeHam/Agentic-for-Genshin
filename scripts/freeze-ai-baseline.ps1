param(
    [string]$PythonPath = 'python',
    [Parameter(Mandatory=$true)][string]$ReplayReport,
    [Parameter(Mandatory=$true)][string]$QualityReport,
    [Parameter(Mandatory=$true)][string]$Label,
    [Parameter(Mandatory=$true)][string]$OutputPath
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$savedPythonPath=$env:PYTHONPATH
$savedUtf8=$env:PYTHONUTF8
try {
    $env:PYTHONPATH=(Join-Path $repoRoot 'src')+[IO.Path]::PathSeparator+$savedPythonPath
    $env:PYTHONUTF8='1'
    & $PythonPath -m genshin_assistant.ai.evaluation baseline --report $ReplayReport --quality $QualityReport --label $Label --output $OutputPath
    if ($LASTEXITCODE -ne 0) { throw "基线未冻结，退出码：$LASTEXITCODE" }
} finally {
    $env:PYTHONPATH=$savedPythonPath
    $env:PYTHONUTF8=$savedUtf8
}
