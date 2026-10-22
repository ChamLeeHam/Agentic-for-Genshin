param(
    [Parameter(Mandatory=$true)][string]$PublishDirectory,
    [Parameter(Mandatory=$true)][string]$PythonPath,
    [string]$OutputDirectory = 'D:\Downloads\outputs\native-stream-ui-checks'
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$publish = [IO.Path]::GetFullPath($PublishDirectory)
$outRoot = [IO.Path]::GetFullPath($OutputDirectory)
foreach ($path in @($publish,$outRoot)) {
    if ([IO.Path]::GetPathRoot($path) -ne 'D:\' -or $path -eq 'D:\') { throw 'Use dedicated test directories on D:.' }
}
# This probe must use a fresh UI-only build, never an installed app's runtime/data.
if ((Test-Path -LiteralPath (Join-Path $publish 'runtime.json')) -or (Test-Path -LiteralPath (Join-Path $publish 'backend'))) {
    throw 'Use a fresh UI-only publish directory without runtime.json or backend.'
}
New-Item -ItemType Directory -Path $outRoot -Force | Out-Null
$data = Join-Path $outRoot ('fixture-' + [Guid]::NewGuid().ToString('N'))
$env:TEMP = $env:TMP = Join-Path $outRoot 'temp'
New-Item -ItemType Directory -Path $env:TEMP -Force | Out-Null
$env:PYTHONUTF8 = '1'
@{data_dir=$data;workbook=(Join-Path $repoRoot 'assets/塔罗牌.xlsx');python_path=$PythonPath;service_script=(Join-Path $repoRoot 'tests/fixtures/native_stream_service.py')} |
    ConvertTo-Json | Set-Content -LiteralPath (Join-Path $publish 'runtime.json') -Encoding utf8
$report = Join-Path $outRoot 'stream-ui.json'
if (Test-Path -LiteralPath $report) { throw 'Use a fresh output directory for each UI check.' }
$process = Start-Process -FilePath (Join-Path $publish '原神小助手.exe') -WorkingDirectory $publish -ArgumentList @('--offline-preview','--open-ai','--ai-stream-ui-probe',$report) -WindowStyle Hidden -PassThru
if (!$process.WaitForExit(55000)) {
    $null=$process.CloseMainWindow()
    throw 'UI stream probe did not finish; see the isolated test window.'
}
if ($process.ExitCode -ne 0 -or !(Test-Path -LiteralPath $report)) { throw 'UI stream probe failed.' }
$result = Get-Content -LiteralPath $report -Raw | ConvertFrom-Json
if (!$result.passed) { throw 'UI stream assertions failed.' }
$result | ConvertTo-Json -Compress
