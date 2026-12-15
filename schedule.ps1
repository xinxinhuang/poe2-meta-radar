# Creates (or with -Remove, deletes) the Windows task that checks whether a collection is due.
# It checks at logon and every 15 minutes while the user is logged in. The app itself starts
# the first run of the day once 6 hours have passed since the previous run, then offers
# slots 6 hours apart, at most three in that day.
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$name = 'POE2 Meta Radar'

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    "Removed '$name'."
    return
}

$python = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $python)) { throw "Not found: $python" }

$action = New-ScheduledTaskAction -Execute $python -Argument '-m radar scheduled-tick' -WorkingDirectory $PSScriptRoot
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$checks = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 15)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RunOnlyIfNetworkAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName $name -Action $action -Trigger @($atLogon, $checks) -Settings $settings -Force `
    -Description 'Collects PoE2 game data and prices for POE2 Meta Radar.' | Out-Null
"Scheduled '$name' to check on logon and every 15 minutes; the first run of the day starts once 6 hours have passed since the previous run, then every 6 hours, at most 3 times a day."
