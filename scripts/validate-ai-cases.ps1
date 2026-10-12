param(
    [string[]]$CasePath,
    [string]$PythonPath = 'python',
    [switch]$Phase1,
    [switch]$CheckFiles,
    [switch]$Json
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
if ($Phase1 -and $CasePath) { throw 'Phase1 和 CasePath 请只选一种。' }
if ($Phase1) {
    $CasePath = @('guides', 'follow-ups', 'accounts', 'images', 'errors', 'concurrency') |
        ForEach-Object { Join-Path $repoRoot "tests\fixtures\ai_evaluation\phase1\$_.json" }
}
if (-not $CasePath) { $CasePath = @(Join-Path $repoRoot 'tests\fixtures\ai_evaluation\case-template.json') }
$savedPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONUTF8 = '1'
    $env:PYTHONPATH = (Join-Path $repoRoot 'src') + [IO.Path]::PathSeparator + $savedPythonPath
    $arguments = @('-m', 'genshin_assistant.ai.evaluation', 'validate') + $CasePath
    if ($CheckFiles) { $arguments += '--check-files' }
    if ($Json) { $arguments += '--json' }
    & $PythonPath @arguments
    if ($LASTEXITCODE -ne 0) { throw "评测案例未通过，退出码：$LASTEXITCODE" }
} finally { $env:PYTHONPATH = $savedPythonPath }
