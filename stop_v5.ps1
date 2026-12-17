$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = (Join-Path $root '.venv\Scripts\python.exe').ToLowerInvariant()
$pidFile = Join-Path $root 'work\server.pid'
if (-not (Test-Path $pidFile)) { Write-Host 'No saved Studio server PID was found.'; exit 0 }
$id = 0
if (-not [int]::TryParse((Get-Content -LiteralPath $pidFile -Raw).Trim(), [ref]$id)) {
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
    Write-Host 'The saved server PID was invalid; removed the stale PID file.'
    exit 0
}
$target = Get-CimInstance Win32_Process -Filter "ProcessId = $id" -ErrorAction SilentlyContinue
if ($null -eq $target) {
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
    Write-Host 'The Studio server is already stopped.'
    exit 0
}
$exe = [string]$target.ExecutablePath
$cmd = [string]$target.CommandLine
if ($exe.ToLowerInvariant() -ne $python -or $cmd -notmatch 'uvicorn\s+server:app') {
    throw 'The saved PID no longer points to the Geo-Silhouette Studio server. It was not stopped.'
}
Stop-Process -Id $id -Force
Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
Write-Host 'Geo-Silhouette Studio server stopped.'
