<#
Phase C7 - stop the supervised backend.

Order matters: the supervisor restarts uvicorn within seconds, so it is stopped first and only then
the server. Each process is matched by its own command line, so a listener on :3001 belonging to
some other application is reported and left alone rather than killed.
#>
param(
    [string]$RepoRoot = $PSScriptRoot,
    [int]$Port = 3001
)

$ErrorActionPreference = 'Stop'

function Get-CommandLine([int]$ProcessId) {
    (Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction SilentlyContinue).CommandLine
}

function Stop-FleetAiProcess([int]$ProcessId, [string]$MustMatch, [string]$Label) {
    $commandLine = Get-CommandLine -ProcessId $ProcessId
    if (-not $commandLine) {
        Write-Output ("{0}: pid {1} is already gone" -f $Label, $ProcessId)
        return
    }
    if ($commandLine -notlike "*$MustMatch*") {
        Write-Output ("{0}: SKIPPED pid {1} - command line does not look like ours (left running)" -f $Label, $ProcessId)
        return
    }
    Stop-Process -Id $ProcessId -Force
    Write-Output ("{0}: stopped pid {1}" -f $Label, $ProcessId)
}

$supervisorPidFile = Join-Path $RepoRoot 'backend_auto.pid'
if (Test-Path $supervisorPidFile) {
    $recorded = (Get-Content -Path $supervisorPidFile -Raw).Trim()
    if ($recorded -match '^\d+$') {
        Stop-FleetAiProcess -ProcessId ([int]$recorded) `
            -MustMatch 'backend_supervisor.ps1' -Label 'supervisor'
    }
    Remove-Item -Path $supervisorPidFile -Force -ErrorAction SilentlyContinue
}

# Any other copy of this supervisor still running (started from another shell) is stopped too.
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*backend_supervisor.ps1*' } |
    ForEach-Object { Stop-FleetAiProcess -ProcessId $_.ProcessId -MustMatch 'backend_supervisor.ps1' -Label 'supervisor' }

Start-Sleep -Seconds 1

$listeners = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
if (-not $listeners) {
    Write-Output ("uvicorn: nothing listening on {0}" -f $Port)
    exit 0
}

$listeners.OwningProcess | Select-Object -Unique | ForEach-Object {
    Stop-FleetAiProcess -ProcessId $_ -MustMatch 'uvicorn app.main:app' -Label 'uvicorn'
}
