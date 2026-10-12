param(
    [string]$RouterDirectory = 'D:\Apps\ngrok\native\verification-router',
    [string]$CaddyPath = 'D:\Apps\Caddy\v2.11.7\caddy.exe'
)
$ErrorActionPreference = 'Stop'
$routerRoot = [IO.Path]::GetFullPath($RouterDirectory)
$caddyExe = [IO.Path]::GetFullPath($CaddyPath)
if ([IO.Path]::GetPathRoot($routerRoot) -ne 'D:\') { throw 'Router files must be on D:.' }
$routerMutex = New-Object System.Threading.Mutex($false, 'Local\GenshinNgrokVerificationRouterStart')
if (-not $routerMutex.WaitOne(30000)) { $routerMutex.Dispose(); throw 'Verification router startup is already in progress.' }
try {
    $routerSettings = Get-Content -LiteralPath (Join-Path $routerRoot 'settings.json') -Raw | ConvertFrom-Json
    $routerHost = [string]$routerSettings.host
    if ($routerHost -notmatch '^[a-zA-Z0-9.-]+$' -or $routerHost -notmatch '\.') { throw 'Invalid public verification host.' }
    $routerListeners = @(Get-NetTCPConnection -LocalPort 18730 -State Listen -ErrorAction SilentlyContinue)
    if ($routerListeners.Count -gt 0) {
        foreach ($routerListener in $routerListeners) {
            $routerOwner = Get-CimInstance Win32_Process -Filter "ProcessId=$($routerListener.OwningProcess)"
            if ($routerOwner.ExecutablePath -ne $caddyExe -or $routerOwner.CommandLine -notlike "*$routerRoot*") { throw 'Port 18730 belongs to another process.' }
        }
        Write-Output 'Verification router is already running.'
        return
    }
    $env:MYS_PUBLIC_HOST = $routerHost
    $env:XDG_DATA_HOME = Join-Path $routerRoot 'data'
    $env:XDG_CONFIG_HOME = Join-Path $routerRoot 'config'
    $env:TEMP = $env:TMP = Join-Path $routerRoot 'temp'
    New-Item -ItemType Directory -Path $env:TEMP -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $routerRoot 'logs') -Force | Out-Null
    $routerConfig = Join-Path $routerRoot 'Caddyfile'
    & $caddyExe validate --config $routerConfig --adapter caddyfile
    if ($LASTEXITCODE -ne 0) { throw 'Caddy verification routing configuration is invalid.' }
    $routerArgs = @('run','--config',('"'+$routerConfig+'"'),'--adapter','caddyfile')
    $routerChild = Start-Process -FilePath $caddyExe -ArgumentList $routerArgs -WorkingDirectory $routerRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $routerRoot 'logs\stdout.log') -RedirectStandardError (Join-Path $routerRoot 'logs\stderr.log') -PassThru
    Set-Content -LiteralPath (Join-Path $routerRoot 'caddy.pid') -Value $routerChild.Id -Encoding ascii
    for ($routerAttempt = 0; $routerAttempt -lt 30; $routerAttempt++) {
        if ($routerChild.HasExited) { throw 'Verification router exited during startup.' }
        if (Get-NetTCPConnection -LocalPort 18730 -State Listen -ErrorAction SilentlyContinue) { Write-Output 'Verification router is ready on 127.0.0.1:18730.'; return }
        Start-Sleep -Milliseconds 200
    }
    throw 'Verification router did not become ready.'
} finally { $routerMutex.ReleaseMutex(); $routerMutex.Dispose() }
