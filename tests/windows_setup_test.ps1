# Install the built Windows Setup silently and check the offline engine runtime:
# the engine starts on the bundled Python with nothing downloaded, an update with
# the same runtime leaves it alone, and a changed runtime is staged while the
# engine runs and put in place after the updater stops it.
#   powershell -NoProfile -ExecutionPolicy Bypass -File tests\windows_setup_test.ps1 -Setup <colourMatik-windows-setup.exe>
# Installs into the real user profile and uses port 8765: a clean machine only
# (.github/workflows/windows-setup.yml runs it on a fresh runner, by hand).
param([Parameter(Mandatory = $true)][string]$Setup, [string]$Old184 = "")
$ErrorActionPreference = "Stop"
$script:fails = 0
function Check($name, $ok, $detail = "") {
    if ($ok) { Write-Host "  [PASS] $name   $detail" } else { Write-Host "  [FAIL] $name   $detail"; $script:fails++ }
}
function Answers { try { (Invoke-RestMethod "http://127.0.0.1:8765/version" -TimeoutSec 2).version } catch { $null } }
function WaitAnswer($sec) { for ($i = 0; $i -lt $sec; $i++) { $v = Answers; if ($v) { return $v }; Start-Sleep 1 }; return $null }
function Keepers { $k = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match "keeper\.py" }); $ids = @($k | ForEach-Object { $_.ProcessId }); @($k | Where-Object { $ids -notcontains $_.ParentProcessId }) }     # (.venv's starter and the Python it runs are one)
function StopEngine {
    $d = Join-Path $env:APPDATA "colourMatik"; New-Item -ItemType Directory -Force -Path $d | Out-Null
    New-Item -ItemType File -Force -Path (Join-Path $d "keeper.stop") | Out-Null
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "colourmatik.webapp" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep 3
}

Write-Host "=== Windows Setup with the bundled engine runtime ==="
$Setup = (Resolve-Path $Setup).Path
Write-Host ("Setup: {0:N1} MB" -f ((Get-Item $Setup).Length / 1MB))
if (Answers) { throw "an engine already answers on 127.0.0.1:8765 - run this on a clean machine" }
$t0 = Get-Date
# Not -Wait: that waits for every process Setup starts, and Setup starts the
# engine's keeper, which runs for as long as the user is logged in.
$p = Start-Process -FilePath $Setup -ArgumentList "/S" -PassThru
$p.WaitForExit()
Write-Host ("Setup exit code {0}, {1:N0} s" -f $p.ExitCode, ((Get-Date) - $t0).TotalSeconds)
$inst = Join-Path $env:USERPROFILE "colourMatik"
$want = ((Get-Content (Join-Path $inst "version.json") -Raw | ConvertFrom-Json).version)
$rtId = ((Get-Content (Join-Path $inst "runtime\RUNTIME_ID") -Raw -ErrorAction SilentlyContinue) + "").Trim()
$venvId = ((Get-Content (Join-Path $inst ".venv\RUNTIME_ID") -Raw -ErrorAction SilentlyContinue) + "").Trim()
Check "the engine's Python is installed from Setup" (Test-Path (Join-Path $inst "runtime\python.exe")) "($rtId)"
Check ".venv sits on the bundled runtime" ($rtId -and $venvId -eq $rtId) "(venv $venvId)"
$cfg = Get-Content (Join-Path $inst ".venv\pyvenv.cfg") -Raw -ErrorAction SilentlyContinue
Check "pyvenv.cfg points at the runtime" ($cfg -match [regex]::Escape((Join-Path $inst "runtime"))) ""
$v = WaitAnswer 150
Check "the engine starts after a silent install" ($v -eq $want) "(version $v, expected $want)"
Check "one keeper runs it" (@(Keepers).Count -eq 1) "($(@(Keepers).Count) keepers)"
$login = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath("Startup")) "colourMatik Engine.lnk"))
Check "and starts at every login, without VBScript" ($login.TargetPath -eq (Join-Path $inst ".venv\Scripts\pythonw.exe") -and $login.Arguments -match "keeper\.py" -and (Test-Path ($login.IconLocation -replace ",\d+$"))) "($($login.TargetPath) $($login.Arguments); $($login.IconLocation))"

# the vision model runs on this Windows with the bundled Python: two framings of
# one drawn room, one of them warmer (tests/run_tests.py _room)
$pics = Join-Path $env:TEMP "cmk-pics"; New-Item -ItemType Directory -Force -Path $pics | Out-Null
$make = "import sys; sys.path.insert(0, r'$(Split-Path $PSScriptRoot)'); import numpy as np; from PIL import Image; from tests.run_tests import _room; a = _room(); s = lambda x, n: Image.fromarray((np.clip(x, 0, 1) * 255 + .5).astype('uint8')).save(r'$pics' + '/' + n); s(a, 'wide.png'); s(a[150:560, 380:1110] * [1.12, 1.0, .86], 'close.png')"
$old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
& (Join-Path $inst ".venv\Scripts\python.exe") -W ignore -c $make 2>&1 | Out-Null
$ErrorActionPreference = $old
$body = @{ source_path = (Join-Path $pics "close.png"); reference_path = (Join-Path $pics "wide.png"); mode = "auto" } | ConvertTo-Json
$t0 = Get-Date
try { $m = Invoke-RestMethod "http://127.0.0.1:8765/match_paths" -Method Post -ContentType "application/json" -Body $body -TimeoutSec 120 } catch { $m = $null; Write-Host $_ }
Check "a match on this machine recognises the things in both shots" ($m -and $m.ok -and $m.method -eq "scene") ("({0}, {1}, {2:N1} s)" -f $m.method, $m.info.confidence, ((Get-Date) - $t0).TotalSeconds)

# what a 1.8.4 PC does with this Setup: its own, older unpacking script (the
# workflow puts the 1.8.4 program in $Old184)
if ($Old184 -and (Test-Path (Join-Path $Old184 "windows\fetch-latest.ps1"))) {
    & (Join-Path $Old184 "windows\fetch-latest.ps1") -Dest $Old184 -SetupExe $Setup
    $ov = (Get-Content (Join-Path $Old184 "version.json") -Raw | ConvertFrom-Json).version
    Check "1.8.4's own updater takes the new program out of this Setup" ($ov -eq $want -and (Test-Path (Join-Path $Old184 "colourmatik\scene.py"))) "(version $ov)"
} else { Check "the 1.8.4 program is here to update from" $false "($Old184)" }

# an update with the same runtime: the program is refreshed, the runtime left alone
$marker = Join-Path $inst "runtime\keep.marker"; Set-Content $marker "x"
& (Join-Path $inst "windows\fetch-latest.ps1") -Dest $inst -SetupExe $Setup
Check "an update with an unchanged runtime does not touch it" ((Test-Path $marker) -and -not (Test-Path (Join-Path $inst "runtime.new")))
Check "the running engine survived the update's copy" ([bool](Answers))

# an update with a changed runtime: staged while the engine runs, switched after it stops
Set-Content (Join-Path $inst "runtime\RUNTIME_ID") "older-runtime" -Encoding ascii -NoNewline
& (Join-Path $inst "windows\fetch-latest.ps1") -Dest $inst -SetupExe $Setup
Check "a changed runtime is staged as runtime.new while the engine runs" (Test-Path (Join-Path $inst "runtime.new\python.exe"))
StopEngine
# antivirus holds one file of the old runtime: nothing may be lost
$held = [IO.File]::Open((Join-Path $inst "runtime\LICENSE.txt"), "OpenOrCreate", "Read", "None")
$n0 = @(Get-ChildItem (Join-Path $inst "runtime") -Recurse -File).Count
powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $inst "windows\switch-runtime.ps1")
$n1 = @(Get-ChildItem (Join-Path $inst "runtime") -Recurse -File -ErrorAction SilentlyContinue).Count
$held.Close()
Check "a locked file during the switch leaves the old runtime whole" ($n1 -eq $n0 -and (Test-Path (Join-Path $inst "runtime.new\python.exe"))) "($n0 files before, $n1 after)"
& (Join-Path $inst "windows\switch-runtime.ps1")
$rtId2 = ((Get-Content (Join-Path $inst "runtime\RUNTIME_ID") -Raw) + "").Trim()
$venvId2 = ((Get-Content (Join-Path $inst ".venv\RUNTIME_ID") -Raw -ErrorAction SilentlyContinue) + "").Trim()
Check "after the engine stops, the new runtime is in place and .venv moved onto it" (
    $rtId2 -eq $rtId -and $venvId2 -eq $rtId -and -not (Test-Path (Join-Path $inst "runtime.new")) -and -not (Test-Path $marker)) "(runtime $rtId2, venv $venvId2)"
$menu = Join-Path ([Environment]::GetFolderPath("Programs")) "colourMatik Engine.lnk"
Check "Setup made the Start menu entry the panel points at" (Test-Path $menu)
Remove-Item $menu -Force -ErrorAction SilentlyContinue
function StartKeeper { Start-Process (Join-Path $inst ".venv\Scripts\pythonw.exe") -ArgumentList ('-I "' + (Join-Path $inst "windows\keeper.py") + '"') -WorkingDirectory $inst }
StartKeeper
$v = WaitAnswer 150
Check "the engine starts again on the switched runtime" ($v -eq $want) "(version $v)"
Check "the keeper puts a missing Start menu entry back" (Test-Path $menu)
StopEngine

# an engine that cannot start: its keeper waits longer and longer between tries,
# and must still leave at once when Setup or the updater asks
$app = Join-Path $inst "colourmatik\webapp.py"
Rename-Item $app "webapp.off"
StartKeeper
Start-Sleep 28
New-Item -ItemType File -Force -Path (Join-Path $env:APPDATA "colourMatik\keeper.stop") | Out-Null
Start-Sleep 5
Check "a keeper that is waiting leaves within seconds" (@(Keepers).Count -eq 0) "($(@(Keepers).Count) keepers)"
Rename-Item (Join-Path $inst "colourmatik\webapp.off") "webapp.py"

# uninstalling keeps the looks saved projects point at, and other makers' panels
$data = Join-Path $env:APPDATA "colourMatik"
Set-Content (Join-Path $data "slot_7.cube") "x"; Set-Content (Join-Path $data "update.log") "x"
$reg = Join-Path $env:APPDATA "Adobe\UXP\PluginsInfo\v1\premierepro.json"
New-Item -ItemType Directory -Force -Path (Split-Path $reg) | Out-Null
$oe = [string][char]0xD6 + "ther"
[IO.File]::WriteAllText($reg, ('{"plugins":[{"pluginId":"other.vendor","name":"' + $oe + '"},{"pluginId":"com.colourmatik.panel","name":"colourMatik"}]}'), (New-Object Text.UTF8Encoding $false))
$old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
cmd /c "`"$inst\windows\uninstall-windows.cmd`" < nul" 2>&1 | Out-Null
$ErrorActionPreference = $old
Check "uninstalling keeps the looks and removes the rest" ((Test-Path (Join-Path $data "slot_7.cube")) -and -not (Test-Path (Join-Path $data "update.log")) -and -not (Test-Path $menu)) "($((Get-ChildItem $data -Force | ForEach-Object Name) -join ', '))"
$bytes = [IO.File]::ReadAllBytes($reg); $txt = [Text.Encoding]::UTF8.GetString($bytes)
Check "uninstalling leaves other panels registered, in a file Premiere can read" ($bytes[0] -eq 123 -and $txt.Contains($oe) -and -not $txt.Contains("com.colourmatik.panel")) $txt

StopEngine
if ($script:fails) { Write-Host "FAILED: $($script:fails)"; exit 1 }
Write-Host "ALL SETUP CHECKS PASSED"
