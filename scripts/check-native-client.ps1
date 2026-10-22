param(
    [string]$DotnetPath = 'dotnet',
    [string]$PythonPath = '',
    [string]$OutputDirectory = 'D:\Downloads\outputs\native-client-checks'
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$outRoot = [IO.Path]::GetFullPath($OutputDirectory)
if ([IO.Path]::GetPathRoot($outRoot) -ne 'D:\' -or $outRoot -eq 'D:\') { throw 'Use a dedicated check directory on D:.' }
New-Item -ItemType Directory -Path $outRoot -Force | Out-Null
$env:TEMP = $env:TMP = Join-Path $outRoot 'temp'
New-Item -ItemType Directory -Path $env:TEMP -Force | Out-Null
$env:DOTNET_CLI_HOME = Join-Path $outRoot 'dotnet-home'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:PYTHONUTF8 = '1'
$project = Join-Path $repoRoot 'native_ui/checks/NativeClient/NativeClient.Checks.csproj'
& $DotnetPath build $project -c Release --nologo "-p:BaseIntermediateOutputPath=$outRoot/obj/" "-p:BaseOutputPath=$outRoot/bin/"
if ($LASTEXITCODE -ne 0) { throw 'NativeClient checks build failed.' }
$assembly = Join-Path $outRoot 'bin/Release/net8.0-windows/NativeClient.Checks.dll'
& $DotnetPath $assembly
if ($LASTEXITCODE -ne 0) { throw 'NativeClient protocol/lifecycle checks failed.' }
if ($PythonPath) {
    $data = Join-Path $outRoot ('service-' + [Guid]::NewGuid().ToString('N'))
    & $DotnetPath $assembly --service $PythonPath (Join-Path $repoRoot 'tests/fixtures/native_stream_service.py') --data-dir $data --workbook (Join-Path $repoRoot 'assets/塔罗牌.xlsx')
    if ($LASTEXITCODE -ne 0) { throw 'NativeClient Windows RAG stream/cancel checks failed.' }
} else {
    Write-Output 'Python RAG stream/cancel checks skipped; supply -PythonPath with the project environment to run them.'
}
