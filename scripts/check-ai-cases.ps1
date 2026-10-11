param(
    [string]$PythonPath = 'python',
    [string[]]$CasePath,
    [string]$ReplayReport = 'D:\Downloads\outputs\ai-evaluation-replay\回放报告.json',
    [string]$OutputPath = 'D:\Downloads\outputs\ai-evaluation-replay\质量检查报告.json',
    [string]$ReviewTemplatePath = 'D:\Downloads\outputs\ai-evaluation-replay\人工复核模板.json',
    [string]$Reviews
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $CasePath) { $CasePath = @('guides','follow-ups','accounts','images','errors','concurrency') | ForEach-Object { Join-Path $repoRoot "tests\fixtures\ai_evaluation\phase1\$_.json" } }
$savedPythonPath=$env:PYTHONPATH
$savedUtf8=$env:PYTHONUTF8
try {
    $env:PYTHONPATH=(Join-Path $repoRoot 'src')+[IO.Path]::PathSeparator+$savedPythonPath
    $env:PYTHONUTF8='1'
    $checkArguments=@('-m','genshin_assistant.ai.evaluation','check')+$CasePath+@('--report',$ReplayReport,'--output',$OutputPath,'--review-template',$ReviewTemplatePath)
    if ($Reviews) { $checkArguments+=@('--reviews',$Reviews) }
    & $PythonPath @checkArguments
    if ($LASTEXITCODE -notin @(0,1)) { throw "行为检查未执行完成，退出码：$LASTEXITCODE" }
} finally {
    $env:PYTHONPATH=$savedPythonPath
    $env:PYTHONUTF8=$savedUtf8
}
