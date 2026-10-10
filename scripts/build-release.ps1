param(
    [string]$PythonPath = 'python',
    [string]$DotnetPath = 'dotnet',
    [string]$OutputDirectory = 'D:\Apps\GenshinAssistantBuild\release',
    [string]$NugetCacheDirectory = '',
    [string]$PluginPackageDirectory = '',
    [switch]$SkipTests
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$buildRoot = [System.IO.Path]::GetFullPath($OutputDirectory)
if ([System.IO.Path]::GetPathRoot($buildRoot) -ne 'D:\') { throw 'Build output must be on drive D:.' }
if ($buildRoot -eq 'D:\') { throw 'Use a dedicated build directory.' }
New-Item -ItemType Directory -Path $buildRoot -Force | Out-Null
$taskTempDirectory = Join-Path $buildRoot 'temp'
New-Item -ItemType Directory -Path $taskTempDirectory -Force | Out-Null
$env:TEMP = $env:TMP = $taskTempDirectory
$env:PYTHONUTF8 = '1'
$env:PIP_CACHE_DIR = Join-Path $buildRoot 'pip-cache'
$env:PYINSTALLER_CONFIG_DIR = Join-Path $buildRoot 'pyinstaller-cache'
$env:DOTNET_CLI_HOME = Join-Path $buildRoot 'dotnet-home'
if (-not $NugetCacheDirectory) { $NugetCacheDirectory = Join-Path $buildRoot 'nuget-cache' }
if ([System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($NugetCacheDirectory)) -ne 'D:\') { throw 'NuGet cache must be on drive D:.' }
$env:NUGET_PACKAGES = $NugetCacheDirectory
Push-Location $repoRoot
try {
    if (-not $SkipTests) {
        & (Join-Path $PSScriptRoot 'test.ps1') -PythonPath $PythonPath
    }
    & $PythonPath -m PyInstaller --noconfirm packaging/assistant_service.spec --distpath "$buildRoot/backend-dist" --workpath "$buildRoot/backend-work"
    if ($LASTEXITCODE -ne 0) { throw 'Backend build failed.' }
    & $DotnetPath publish native_ui/GenshinAssistant.csproj -c Release -p:Platform=x64 "-p:BaseIntermediateOutputPath=$buildRoot/obj/" "-p:BaseOutputPath=$buildRoot/bin/" -o "$buildRoot/publish"
    if ($LASTEXITCODE -ne 0) { throw 'WinUI build failed.' }
    & $DotnetPath publish native_injector/GenshinAssistant.Injector.csproj -c Release "-p:BaseIntermediateOutputPath=$buildRoot/injector-obj/" "-p:BaseOutputPath=$buildRoot/injector-bin/" -o "$buildRoot/publish/injector"
    if ($LASTEXITCODE -ne 0) { throw 'Independent injector build failed.' }
    if ($PluginPackageDirectory) {
        $pluginSource = [System.IO.Path]::GetFullPath($PluginPackageDirectory)
        if ([System.IO.Path]::GetPathRoot($pluginSource) -ne 'D:\') { throw 'Plugin staging must be on D:.' }
        foreach ($name in @('manifest.json','FufuLauncher.UnlockerIsland.dll','LICENSE-AGPL-3.0.txt','plugin-source.zip','MinHook-source.zip','LICENSE-MinHook.txt','NOTICE.txt')) {
            if (-not (Test-Path -LiteralPath (Join-Path $pluginSource $name))) { throw "Plugin package is missing $name" }
        }
        $pluginManifest = Get-Content -LiteralPath (Join-Path $pluginSource 'manifest.json') -Raw | ConvertFrom-Json
        $pluginHash = (Get-FileHash -LiteralPath (Join-Path $pluginSource 'FufuLauncher.UnlockerIsland.dll') -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($pluginHash -ne $pluginManifest.dll_sha256) { throw 'Plugin DLL hash mismatch.' }
        if ((Get-AuthenticodeSignature -LiteralPath (Join-Path $pluginSource 'FufuLauncher.UnlockerIsland.dll')).Status -ne 'Valid') { throw 'Plugin signature must validate.' }
        if ((Get-FileHash -LiteralPath (Join-Path $pluginSource 'plugin-source.zip') -Algorithm SHA256).Hash.ToLowerInvariant() -ne $pluginManifest.source_archive_sha256) { throw 'Plugin source hash mismatch.' }
        if ((Get-FileHash -LiteralPath (Join-Path $pluginSource 'MinHook-source.zip') -Algorithm SHA256).Hash.ToLowerInvariant() -ne $pluginManifest.minhook_source_sha256) { throw 'MinHook source hash mismatch.' }
        $pluginTarget = Join-Path $buildRoot 'publish/Plugins/FuFuPlugin'
        New-Item -ItemType Directory -Path $pluginTarget -Force | Out-Null
        foreach ($name in @('manifest.json','FufuLauncher.UnlockerIsland.dll','LICENSE-AGPL-3.0.txt','plugin-source.zip','MinHook-source.zip','LICENSE-MinHook.txt','NOTICE.txt')) {
            Copy-Item -LiteralPath (Join-Path $pluginSource $name) -Destination $pluginTarget
        }
    }
    $backendTarget = Join-Path $buildRoot 'publish/backend'
    New-Item -ItemType Directory -Path $backendTarget -Force | Out-Null
    Get-ChildItem -LiteralPath "$buildRoot/backend-dist/assistant_service" | Copy-Item -Destination $backendTarget -Recurse -Force
    Copy-Item -LiteralPath "$repoRoot/assets/塔罗牌_UID模板.xlsx" -Destination "$buildRoot/publish/塔罗牌.xlsx"
    Copy-Item -LiteralPath "$repoRoot/docs/使用说明.md" -Destination "$buildRoot/publish/使用说明.md"
    Copy-Item -LiteralPath "$repoRoot/CHANGELOG.md" -Destination "$buildRoot/publish/CHANGELOG.md"
    Write-Output "Release directory: $buildRoot/publish"
} finally { Pop-Location }
