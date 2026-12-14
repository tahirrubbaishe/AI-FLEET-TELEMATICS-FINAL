<#
Phase C16 - register (or remove) the repetitive keep-alive task for the Fleet-AI backend.

Why this task exists: 'Fleet-AI Backend (auto-start)' is the C7 task, and its only trigger is
boot + 30s. It therefore starts the supervisor exactly once per boot and never looks again. When
the supervisor went away - which happened twice in 18 hours on 2026-10-28/29, each time a clean
stop with no traceback - nothing replaced it and the portal stayed dead until a human noticed.

This task is the layer that cannot be forgotten: Task Scheduler runs backend_keepalive.ps1 every
5 minutes for ever, as SYSTEM, whether or not anyone is logged in. The keep-alive asks /api/health
rather than just the socket, adopts a live server instead of restarting it, and refuses to touch a
listener that is not this repo's uvicorn.

Both tasks coexist: the boot task brings the backend up at start, this one keeps it up afterwards.
Overlap is impossible - MultipleInstances IgnoreNew plus the supervisor's own port check.

Requires an elevated shell. -Remove takes the task back out.
#>
param(
    [string]$TaskName = 'Fleet-AI Backend (keep-alive)',
    [string]$RepoRoot = $PSScriptRoot,
    [int]$IntervalMinutes = 5,
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output ("removed task '{0}'" -f $TaskName)
    exit 0
}

$probe = Join-Path $RepoRoot 'backend_keepalive.ps1'
if (-not (Test-Path $probe)) { throw "not found: $probe" }

$arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}" -Port 3001' -f $probe
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments -WorkingDirectory $RepoRoot

# Once + an indefinite repetition is how Task Scheduler spells "every N minutes for ever". The
# first run is 1 minute out so registration is verifiable immediately instead of after a reboot.
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -Hidden -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 3)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -User 'SYSTEM' -RunLevel Limited -Force | Out-Null

$task = Get-ScheduledTask -TaskName $TaskName
Write-Output ('task         : {0} [{1}]' -f $task.TaskName, $task.State)
Write-Output ('action       : {0} {1}' -f $action.Execute, $action.Arguments)
Write-Output ('trigger      : {0} at {1}, repetition {2} (blank interval = not repeating)' -f `
              $trigger.CimClass.CimClassName, $trigger.StartBoundary, $trigger.Repetition.Interval)
Write-Output ('runs as      : SYSTEM, hidden, IgnoreNew overlap, 3 min execution limit')
Write-Output ('first run due: {0}' -f (Get-ScheduledTaskInfo -TaskName $TaskName).NextRunTime)
