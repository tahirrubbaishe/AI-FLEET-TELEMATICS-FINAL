<#
Phase C7 - Fleet-AI backend supervisor (keep-alive).

Watches the port rather than a child process: `venv\Scripts\python.exe` is a launcher stub that
spawns the real interpreter as its child, so "wait for the process we started" is not a reliable
signal that the server died. Every $PollSeconds the supervisor asks whether anything is listening on
$Port; when nothing is, it clears any half-exited copy of our own uvicorn, starts a fresh one and
waits for the port to come up. Nothing is ever restarted while the portal is answering.

backend_auto.log holds the supervisor's decisions; uvicorn's own output goes to
backend_uvicorn.out.log / .err.log, with the previous crash preserved as *.previous before a restart.

Stop with stop_backend_auto.bat (supervisor first, then the server - otherwise the supervisor
simply starts uvicorn again).
#>
param(
    [string]$BindAddress = '127.0.0.1',
    [int]$Port = 3001,
    [int]$PollSeconds = 10,
    [int]$StartTimeoutSeconds = 40,
    [int]$FailedStartStreak = 3,
    [int]$BackoffSeconds = 120
)

$ErrorActionPreference = 'Stop'
$repo = $PSScriptRoot
$python = Join-Path $repo 'venv\Scripts\python.exe'
$log = Join-Path $repo 'backend_auto.log'
$outLog = Join-Path $repo 'backend_uvicorn.out.log'
$errLog = Join-Path $repo 'backend_uvicorn.err.log'
$pidFile = Join-Path $repo 'backend_auto.pid'

function Write-Log([string]$Message) {
    Add-Content -Path $log -Value ('[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message)
}

function Test-PortListening {
    [bool](Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
}

function Get-StaleFleetAiProcess {
    # Our own interpreter copies that survived a crash with the port already closed. Matched by
    # command line so a listener belonging to another application is never touched.
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object {
            $_.CommandLine -like '*uvicorn app.main:app*' -and $_.CommandLine -like "*--port $Port *"
        }
}

Set-Location $repo
Set-Content -Path $pidFile -Value $PID -NoNewline

if (-not (Test-Path $python)) {
    Write-Log "FATAL: $python not found - wrong repo copy or the venv is missing"
    Write-Output "backend_supervisor: no python at $python (see $log)"
    exit 1
}

if (Test-PortListening) {
    # Never duel with a server that is already up; a second uvicorn would just fail to bind and
    # the portal would flicker for whoever is logged in.
    Write-Log ('port {0} already has a listener; supervisor exits without starting a second server' -f $Port)
    exit 0
}

Write-Log ('supervisor started (pid {0}, watching {1}:{2} every {3}s)' -f $PID, $BindAddress, $Port, $PollSeconds)
$failures = 0

while ($true) {
    if (Test-PortListening) {
        Start-Sleep -Seconds $PollSeconds
        continue
    }

    Get-StaleFleetAiProcess | ForEach-Object {
        Write-Log ('clearing stale pid {0}; port {1} is closed' -f $_.ProcessId, $Port)
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 2

    foreach ($file in @($outLog, $errLog)) {
        if (Test-Path $file) { Move-Item -Path $file -Destination ($file + '.previous') -Force }
    }

    Write-Log ('port {0} is down - starting uvicorn on {1}:{0}' -f $Port, $BindAddress)
    $arguments = @(
        '-X', 'faulthandler', '-m', 'uvicorn', 'app.main:app',
        '--host', $BindAddress, '--port', $Port, '--log-level', 'info'
    )
    Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $repo `
        -NoNewWindow -RedirectStandardOutput $outLog -RedirectStandardError $errLog | Out-Null

    $cameUp = $false
    $deadline = (Get-Date).AddSeconds($StartTimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-PortListening) { $cameUp = $true; break }
        Start-Sleep -Seconds 1
    }

    if ($cameUp) {
        $failures = 0
        Write-Log 'uvicorn is listening'
    }
    else {
        $failures++
        Write-Log ('uvicorn did not bind port {0} within {1}s (failed start {2}); see {3}' -f `
                   $Port, $StartTimeoutSeconds, $failures, $errLog)
        if ($failures -ge $FailedStartStreak) {
            Write-Log ('backing off {0}s after {1} failed starts' -f $BackoffSeconds, $failures)
            Start-Sleep -Seconds $BackoffSeconds
            $failures = 0
        }
    }

    Start-Sleep -Seconds $PollSeconds
}
