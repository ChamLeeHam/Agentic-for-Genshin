$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$gitRoot = & git -C $repoRoot rev-parse --show-toplevel
if ($LASTEXITCODE -ne 0) { throw 'This script must be inside the Git repository.' }
if ([System.IO.Path]::GetFullPath($gitRoot).TrimEnd('\', '/') -ne
    [System.IO.Path]::GetFullPath($repoRoot).TrimEnd('\', '/')) {
    throw 'The script directory does not match the Git repository root.'
}
$hook = Join-Path $repoRoot '.githooks\pre-push'
if (-not (Test-Path -LiteralPath $hook -PathType Leaf)) {
    throw 'The pre-push hook is missing.'
}
$currentPath = & git -C $repoRoot config --get core.hooksPath
if ($LASTEXITCODE -notin @(0, 1)) { throw 'Cannot read the current hooks configuration.' }
if ($currentPath -and $currentPath -ne '.githooks') {
    throw 'A different hooks directory is already configured. Integrate the hooks before changing it.'
}
if (-not $currentPath) {
    $legacyHook = & git -C $repoRoot rev-parse --git-path hooks/pre-push
    if ($LASTEXITCODE -ne 0) { throw 'Cannot locate the existing Git hooks.' }
    if (-not [System.IO.Path]::IsPathRooted($legacyHook)) {
        $legacyHook = Join-Path $repoRoot $legacyHook
    }
    if (Test-Path -LiteralPath $legacyHook -PathType Leaf) {
        throw 'An existing pre-push hook was found. Integrate it before changing the hooks directory.'
    }
}
& git -C $repoRoot config --local core.hooksPath .githooks
if ($LASTEXITCODE -ne 0) { throw 'Cannot enable the local branch guard.' }
Write-Output 'Local branch guard enabled: push to feature branches, then merge main through a GitHub pull request.'
