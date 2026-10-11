param(
    [string]$PythonPath = 'python',
    [string[]]$CasePath,
    [string[]]$CaseId,
    [string]$RetryFailed,
    [string]$ReportPath = 'D:\Downloads\outputs\ai-evaluation-replay\回放报告.json',
    [string]$WorkDirectory,
    [switch]$SingleAgent
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
if ($CaseId -and $RetryFailed) { throw '指定案例和失败重跑只能选一种。' }
if (-not $CasePath) {
    $CasePath = @('guides', 'follow-ups', 'accounts', 'images', 'errors', 'concurrency') |
        ForEach-Object { Join-Path $repoRoot "tests\fixtures\ai_evaluation\phase1\$_.json" }
}
if (-not $WorkDirectory) { $WorkDirectory = Join-Path (Split-Path -Parent ([IO.Path]::GetFullPath($ReportPath))) 'temp' }
$savedPythonPath = $env:PYTHONPATH
$savedUtf8 = $env:PYTHONUTF8
try {
    $env:PYTHONPATH = (Join-Path $repoRoot 'src') + [IO.Path]::PathSeparator + $savedPythonPath
    $env:PYTHONUTF8 = '1'
    $replayArguments = @('-m', 'genshin_assistant.ai.evaluation', 'replay') + $CasePath
    foreach ($case in $CaseId) { $replayArguments += @('--case', $case) }
    if ($RetryFailed) { $replayArguments += @('--retry-failed', $RetryFailed) }
    if ($SingleAgent) { $replayArguments += '--single-agent' }
    $replayArguments += @('--output', $ReportPath, '--work-dir', $WorkDirectory)
    & $PythonPath @replayArguments
    if ($LASTEXITCODE -ne 0) { throw "回放未完整执行，请查看报告或提示，退出码：$LASTEXITCODE" }
} finally {
    $env:PYTHONPATH = $savedPythonPath
    $env:PYTHONUTF8 = $savedUtf8
}
