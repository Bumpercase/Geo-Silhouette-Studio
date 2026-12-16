$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root '.venv\Scripts\python.exe'
$work = Join-Path $root 'work'
$logs = Join-Path $work 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$stdout = Join-Path $logs 'server.log'
$stderr = Join-Path $logs 'server-error.log'
$pidFile = Join-Path $work 'server.pid'
$url = 'http://127.0.0.1:8765'

# Reuse an already-running V4 server rather than starting a second copy.
try {
    $health = Invoke-RestMethod -Uri "$url/api/health" -TimeoutSec 2
    if ($health.studio_version -like '4.0.0*') {
        Start-Process $url
        Write-Host 'Geo-Silhouette Studio V4 is already running.'
        exit 0
    }
    throw 'Port 8765 is occupied by a different application.'
} catch {
    if ($_.Exception.Message -like '*occupied by a different application*') { throw }
}

$arguments = @('-m','uvicorn','server:app','--host','127.0.0.1','--port','8765','--no-access-log')
$proc = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $root `
    -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
Set-Content -LiteralPath $pidFile -Value $proc.Id -Encoding ascii

$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    try {
        $health = Invoke-RestMethod -Uri "$url/api/health" -TimeoutSec 2
        if ($health.studio_version -like '4.0.0*') { $ready = $true; break }
    } catch { }
    try { $proc.Refresh() } catch { }
    if ($proc.HasExited) { break }
}

if (-not $ready) {
    Write-Host 'The V4 server did not become ready. Recent server output:' -ForegroundColor Red
    if (Test-Path $stderr) { Get-Content $stderr -Tail 35 }
    if (Test-Path $stdout) { Get-Content $stdout -Tail 35 }
    throw 'Server startup failed. Review work\logs\server.log and server-error.log.'
}
Start-Process $url
Write-Host 'Geo-Silhouette Studio V4 is running independently of this launcher window.' -ForegroundColor Green
Write-Host "Logs: $logs"
