param(
    [string]$PythonPath = 'python',
    [Parameter(Mandatory=$true)][string]$Baseline,
    [Parameter(Mandatory=$true)][string]$Candidate,
    [string]$OutputPath = 'D:\Downloads\outputs\ai-evaluation-baseline\对比报告.json'
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$savedPythonPath=$env:PYTHONPATH
$savedUtf8=$env:PYTHONUTF8
try {
    $env:PYTHONPATH=(Join-Path $repoRoot 'src')+[IO.Path]::PathSeparator+$savedPythonPath
    $env:PYTHONUTF8='1'
    & $PythonPath -m genshin_assistant.ai.evaluation compare --baseline $Baseline --candidate $Candidate --output $OutputPath
    if ($LASTEXITCODE -notin @(0,1)) { throw "对比未完成，退出码：$LASTEXITCODE" }
    & $PythonPath (Join-Path $PSScriptRoot 'render-ai-comparison-report.py') $OutputPath --output ([IO.Path]::ChangeExtension($OutputPath,'.html'))
    if ($LASTEXITCODE -ne 0) { throw '对比阅读页生成失败。' }
} finally {
    $env:PYTHONPATH=$savedPythonPath
    $env:PYTHONUTF8=$savedUtf8
}
