param(
    [Parameter(Mandatory=$true)][string]$PythonPath,
    [Parameter(Mandatory=$true)][string]$DotnetPath,
    [Parameter(Mandatory=$true)][string]$CompilerPath,
    [Parameter(Mandatory=$true)][string]$CompiledReleaseDirectory,
    [Parameter(Mandatory=$true)][string]$NugetCacheDirectory,
    [string]$BuildDirectory='D:\Apps\GenshinAssistantBuild\user-installer',
    [string]$ArtifactDirectory='D:\Apps\原神小助手下载包',
    [string]$ReleaseVersion='2026.10.10.1'
)
$ErrorActionPreference='Stop'
$repo=Split-Path -Parent $PSScriptRoot
foreach($path in @($BuildDirectory,$ArtifactDirectory,$NugetCacheDirectory)) {
    if([IO.Path]::GetPathRoot([IO.Path]::GetFullPath($path)) -ne 'D:\'){throw 'Build, caches and downloads must stay on D:.'}
}
if($ReleaseVersion -notmatch '^\d+\.\d+\.\d+\.\d+$'){throw 'Use a four-part numeric Windows release version.'}
if(-not(Test-Path -LiteralPath (Join-Path $CompiledReleaseDirectory 'backend\assistant_service.exe'))){throw 'Build the frozen release first.'}
$payload=Join-Path $BuildDirectory 'payload'
if(Test-Path -LiteralPath $payload){throw 'Use a new build directory: staging never replaces an existing release.'}
New-Item -ItemType Directory -Force -Path $BuildDirectory,$ArtifactDirectory,(Join-Path $BuildDirectory 'temp') | Out-Null
$env:TEMP=$env:TMP=Join-Path $BuildDirectory 'temp'
$env:PYTHONUTF8='1'
$env:DOTNET_CLI_HOME=Join-Path $BuildDirectory 'dotnet-home'
$env:DOTNET_CLI_TELEMETRY_OPTOUT='1'
$env:DOTNET_SKIP_FIRST_TIME_EXPERIENCE='1'
$env:DOTNET_GENERATE_ASPNET_CERTIFICATE='false'
$env:NUGET_PACKAGES=$NugetCacheDirectory
Push-Location $repo
try {
    & $DotnetPath build native_ui/checks/RuntimePaths/RuntimePaths.Checks.csproj -c Release "-p:BaseIntermediateOutputPath=$BuildDirectory/checks-obj/" -o (Join-Path $BuildDirectory 'checks-publish')
    if($LASTEXITCODE -ne 0){throw 'Runtime path check build failed.'}
    & $DotnetPath (Join-Path $BuildDirectory 'checks-publish/RuntimePaths.Checks.dll') (Join-Path $BuildDirectory 'path-checks')
    if($LASTEXITCODE -ne 0){throw 'Per-user runtime path checks failed.'}
    & $DotnetPath publish native_ui/GenshinAssistant.csproj -c Release -p:Platform=x64 "-p:BaseIntermediateOutputPath=$BuildDirectory/ui-obj/" "-p:BaseOutputPath=$BuildDirectory/ui-bin/" -o (Join-Path $BuildDirectory 'ui-publish')
    if($LASTEXITCODE -ne 0){throw 'User installer UI build failed.'}
    & $PythonPath (Join-Path $PSScriptRoot 'create-user-payload.py') --ui (Join-Path $BuildDirectory 'ui-publish') --compiled $CompiledReleaseDirectory --output $payload --version $ReleaseVersion
    if($LASTEXITCODE -ne 0){throw 'Clean distribution staging failed.'}
    & $CompilerPath "/DPayloadDir=$payload" "/DReleaseVersion=$ReleaseVersion" "/DArtifactDir=$ArtifactDirectory" (Join-Path $repo 'packaging/user-installer.iss')
    if($LASTEXITCODE -ne 0){throw 'Installer compilation failed.'}
    $installer=Join-Path $ArtifactDirectory "原神小助手_用户安装包_${ReleaseVersion}_x64.exe"
    $hash=(Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $([IO.Path]::GetFileName($installer))" | Set-Content -LiteralPath ($installer+'.sha256.txt') -Encoding utf8
    Copy-Item -LiteralPath (Join-Path $repo 'docs/用户安装版说明.md') -Destination (Join-Path $ArtifactDirectory '用户安装版说明.md')
    Get-Item -LiteralPath $installer | Select-Object FullName,Length
    Write-Output "SHA256: $hash"
} finally {Pop-Location}
