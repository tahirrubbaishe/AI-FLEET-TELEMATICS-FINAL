<#
Phase C7 - register (or remove) the boot-time task that keeps the Fleet-AI backend alive.

Why a scheduled task: a console started by double-clicking start_backend_auto.bat dies with the
session, and the reported failure is the portal being dead after a host reboot. An OnStart trigger
running as the built-in SYSTEM account starts the supervisor during boot, before anyone logs in,
and needs no password stored anywhere.

Requires an elevated shell. -Remove takes the task back out.
#>
param(
    [string]$TaskName = 'Fleet-AI Backend (auto-start)',
    [string]$RepoRoot = $PSScriptRoot,
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output ("removed task '{0}'" -f $TaskName)
    exit 0
}

$bat = Join-Path $RepoRoot 'start_backend_auto.bat'
if (-not (Test-Path $bat)) { throw "not found: $bat" }

$action = New-ScheduledTaskAction -Execute $bat -WorkingDirectory $RepoRoot

# Delay 30s so PostgreSQL/Traccar/Caddy have a chance to come up first; the supervisor backs off on
# its own if the database is not ready, so this is only to reduce startup noise.
$trigger = New-ScheduledTaskTrigger -AtStartup
$trigger.Delay = 'PT30S'

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -User 'SYSTEM' -RunLevel Limited -Force | Out-Null

Get-ScheduledTask -TaskName $TaskName | Select-Object TaskName, State | Format-Table -AutoSize
Write-Output ("task '{0}' now starts {1} at boot (+30s delay)" -f $TaskName, $bat)
