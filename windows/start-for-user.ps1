# colourMatik - called by engine-hidden.vbs when it runs with admin rights (Setup
# and the updater do): start the engine's keeper as the person at the desktop,
# with their everyday rights, exactly as a login does.
#
# Windows keeps separate drive letters for the everyday and the admin side of an
# account, so an engine started from Setup said "file not found" for every clip
# on a mapped network drive until the next login - and one started by another
# account's administrator worked in that account's folders.
#
# The Task Scheduler is Windows' own way from the admin side to the logged-in
# user's session: a task that runs once, now, and is removed again.
# Exit code: 0 = their keeper runs. 1 = it could not be started: the caller goes
# on by itself. 2 = the same, but the caller works in someone else's folders and
# must not (their engine starts at the next login).
$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $Here "desktop-user.ps1")
$user = Get-DesktopUser
$task = "colourMatik engine start"
function Keepers { @(Get-CimInstance Win32_Process -Filter "Name='wscript.exe'" | Where-Object { $_.CommandLine -match "engine-hidden" -and $_.CommandLine -match "/asuser" } | ForEach-Object { $_.ProcessId }) }
$started = $false
try {
    $before = Keepers
    $act = New-ScheduledTaskAction -Execute (Join-Path $env:SystemRoot "System32\wscript.exe") `
        -Argument ('"' + (Join-Path $Here "engine-hidden.vbs") + '" /handover') -WorkingDirectory (Split-Path -Parent $Here)
    $who = New-ScheduledTaskPrincipal -UserId $user.Sid -LogonType Interactive -RunLevel Limited
    # A task's defaults are wrong for an engine: not on battery, stopped after
    # three days, and at below-normal priority.
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 4
    Register-ScheduledTask -TaskName $task -Action $act -Principal $who -Settings $set -Force | Out-Null
    Start-ScheduledTask -TaskName $task
    for ($i = 0; $i -lt 40 -and -not $started; $i++) {
        Start-Sleep -Milliseconds 500
        $started = @(Keepers | Where-Object { $before -notcontains $_ }).Count -gt 0
    }
} catch { Write-Host "    (could not start the engine as $($user.Name): $($_.Exception.Message))" }
Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
if ($started) { exit 0 }
if ($user.AppData -eq $env:APPDATA) { exit 1 }
exit 2
