# Behaviour test of the Windows engine keeper (windows\keeper.py) on a
# real Windows machine: it starts the engine, only one keeper runs per user, a
# killed engine comes back by itself, keeper.stop makes the keeper leave, and
# the updater's hand-over (stop, kill, start a new keeper at once) ends with one
# keeper and a serving engine. Uses the real port 8765 - not on a PC whose own
# engine is running. Run from the repo root, after creating .venv:
#   powershell -NoProfile -ExecutionPolicy Bypass -File tests\windows_keeper_test.ps1
# (.github/workflows/windows-keeper-test.yml runs it, by hand only.)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$pyw = Join-Path $root ".venv\Scripts\pythonw.exe"; $keeper = Join-Path $root "windows\keeper.py"
$data = Join-Path $env:APPDATA "colourMatik"
$stop = Join-Path $data "keeper.stop"
$script:fails = 0

function Check($name, $ok, $detail = "") {
    if ($ok) { Write-Host "  [PASS] $name   $detail" } else { Write-Host "  [FAIL] $name   $detail"; $script:fails++ }
}
function Answers { try { (Invoke-RestMethod "http://127.0.0.1:8765/version" -TimeoutSec 2).version } catch { $null } }
function WaitAnswer($sec) { for ($i = 0; $i -lt $sec; $i++) { $v = Answers; if ($v) { return $v }; Start-Sleep 1 }; return $null }
function WaitSilent($sec) { for ($i = 0; $i -lt $sec; $i++) { if (-not (Answers)) { return $true }; Start-Sleep 1 }; return $false }
function Keepers { $k = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match "keeper\.py" }); $ids = @($k | ForEach-Object { $_.ProcessId }); @($k | Where-Object { $ids -notcontains $_.ParentProcessId }) }     # (.venv's starter and the Python it runs are one)
function Engines { @(Get-CimInstance Win32_Process | Where-Object { $_.Name -match "python" -and $_.CommandLine -match "colourmatik.webapp" }) }
function StartKeeper { Start-Process $pyw -ArgumentList ('-I "' + $keeper + '"') -WorkingDirectory $root }
function StartOld { Start-Process wscript -ArgumentList ('"' + (Join-Path $root "windows\engine-hidden.vbs") + '"') }
function KillEngines { Engines | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } }
function StopFile { New-Item -ItemType Directory -Force -Path $data | Out-Null; New-Item -ItemType File -Force -Path $stop | Out-Null }

Write-Host "=== Windows engine keeper ==="
if (Answers) { throw "an engine already answers on 127.0.0.1:8765 - run this on a machine without one" }

# A PC whose Windows hands out ports from low numbers: Setup keeps 8765 free there
# (install-effect.ps1; only its port part runs here), and the engine can still open it.
$e = Get-Content (Join-Path $root "windows\install-effect.ps1") -Raw
$part = [scriptblock]::Create($e.Substring($e.IndexOf("try {"), $e.IndexOf("# 1) Premiere Pro") - $e.IndexOf("try {")))
function Kept { [bool](netsh int ipv4 show excludedportrange protocol=tcp | Where-Object { $_ -match "^\s*8765\s+8765\s" }) }
& $part; $usual = Kept
netsh int ipv4 set dynamicport tcp start=1024 num=60000 | Out-Null
& $part; $low = Kept
Check "port 8765 is kept free where Windows would hand it out, and only there" (-not $usual -and $low) "(usual PC: $usual, low range: $low)"
netsh int ipv4 set dynamicport tcp start=49152 num=16384 | Out-Null

StartKeeper
$v = WaitAnswer 150
Check "the keeper starts the engine" ([bool]$v) "(version $v)"

StartKeeper
Start-Sleep 60          # hands over to the desktop user, waits 30 s for the lock, leaves
$n = @(Keepers).Count
Check "a second keeper leaves: one keeper per user" ($n -eq 1) "($n keepers)"

$before = (Engines | Select-Object -First 1).ProcessId
KillEngines
$down = WaitSilent 20
$v = WaitAnswer 150
$after = (Engines | Select-Object -First 1).ProcessId
Check "a killed engine comes back by itself" ($down -and [bool]$v -and $after -and $after -ne $before) "(down $down, pid $before -> $after, version $v)"

StopFile
KillEngines
Start-Sleep 20
$n = @(Keepers).Count; $v = Answers
Check "keeper.stop: the keeper leaves instead of restarting the engine" ($n -eq 0 -and -not $v) "($n keepers, engine $v)"

# what 2.0.1 and older leave behind: a login shortcut to the VBScript, and an
# updater that ends by starting it
$start = Join-Path ([Environment]::GetFolderPath("Startup")) "colourMatik Engine.lnk"
if (Test-Path $start) { Remove-Item $start -Force }     # (CreateShortcut would build on the new one)
$w = (New-Object -ComObject WScript.Shell).CreateShortcut($start); $w.TargetPath = Join-Path $root "windows\engine-hidden.vbs"; $w.Save()
StartOld
$v = WaitAnswer 150
Check "the updater of 2.0.1 starts the new keeper; it clears keeper.stop and starts the engine" ([bool]$v -and @(Keepers).Count -eq 1 -and -not (Test-Path $stop)) "(version $v, stop file left: $(Test-Path $stop))"
$l = (New-Object -ComObject WScript.Shell).CreateShortcut($start)
Check "the old login shortcut now starts the new keeper" ($l.TargetPath -eq $pyw -and $l.Arguments -eq "-I `"$keeper`"" -and $l.WorkingDirectory -eq $root) "($($l.TargetPath) | $($l.Arguments) | $($l.WorkingDirectory); files: $((Get-ChildItem (Split-Path $start) -Force).Name -join ', '))"
$shown = @(Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and ($_.Name -match "python|wscript|cmd") } | ForEach-Object { "$($_.Name) '$($_.MainWindowTitle)'" })
Check "no window is on the screen" ($shown.Count -eq 0) "($($shown -join ', '))"

# another program's Python settings on this computer
StopFile; KillEngines; Start-Sleep 5
$env:PYTHONHOME = "C:\nowhere"; $env:PYTHONPATH = "C:\nowhere"
Start-Process $pyw -ArgumentList ('-I "' + $keeper + '" --asuser') -WorkingDirectory $root
Remove-Item Env:PYTHONHOME, Env:PYTHONPATH
$v = WaitAnswer 150
Check "another program's PYTHONHOME does not stop the engine" ([bool]$v) "(version $v)"

# "Start engine" on an engine that is stuck (here: its process is suspended)
Add-Type -Namespace W -Name N -MemberDefinition '[DllImport("ntdll.dll")] public static extern int NtSuspendProcess(IntPtr h);'
$stuck = @(Engines)
$stuck | ForEach-Object { [void][W.N]::NtSuspendProcess((Get-Process -Id $_.ProcessId).Handle) }
$note = [IO.File]::Open((Join-Path $data "keeper.lock"), "Open", "Read", "ReadWrite"); $r = New-Object IO.StreamReader($note); $txt = $r.ReadToEnd(); $r.Close()
Check "the keeper notes which engine it runs" ($txt -match "^(\d+) \d+$" -and @($stuck | ForEach-Object { "$($_.ProcessId)" }) -contains $Matches[1]) "($txt)"
$t0 = Get-Date
do { StartKeeper; for ($i = 0; $i -lt 110 -and -not (Answers); $i++) { Start-Sleep 1 } } while (-not (Answers) -and ((Get-Date) - $t0).TotalSeconds -lt 420)
$v = Answers
$left = @(Engines | ForEach-Object { $_.ProcessId } | Where-Object { @($stuck | ForEach-Object { $_.ProcessId }) -contains $_ }).Count
Check "a stuck engine is ended and replaced" ([bool]$v -and $left -eq 0) ("(after {0:N0} s, {1} of the old left)" -f ((Get-Date) - $t0).TotalSeconds, $left)

# a note about an engine that is gone, with a number that now belongs to another program
$other = Start-Process notepad -PassThru
StopFile; KillEngines; Start-Sleep 8
[IO.File]::WriteAllText((Join-Path $data "keeper.lock"), "$($other.Id) 1000000000")
StartKeeper
$v = WaitAnswer 150
Check "another program is never ended for an old note" ([bool]$v -and -not $other.HasExited) "(version $v, ended $($other.HasExited))"
$other | Stop-Process -Force

# whoever writes keeper.stop is obeyed also when they could not end the engine themselves
StopFile
$quiet = WaitSilent 30; Start-Sleep 5
Check "keeper.stop alone ends the engine too" ($quiet -and @(Engines).Count -eq 0 -and @(Keepers).Count -eq 0) "($(@(Engines).Count) engines, $(@(Keepers).Count) keepers)"
StartKeeper; [void](WaitAnswer 150)

# the updater's way: keeper.stop, kill the engine, start a new keeper at once
StopFile
KillEngines
StartKeeper
$v = WaitAnswer 150
Start-Sleep 5
$n = @(Keepers).Count
Check "update hand-over: one keeper, engine serving" ($n -eq 1 -and [bool]$v -and -not (Test-Path $stop)) "($n keepers, version $v)"

StopFile
KillEngines
Start-Sleep 5
netsh int ipv4 delete excludedportrange protocol=tcp startport=8765 numberofports=1 store=persistent | Out-Null
if ($script:fails) { Write-Host "FAILED: $($script:fails)"; exit 1 }
Write-Host "ALL KEEPER CHECKS PASSED"
