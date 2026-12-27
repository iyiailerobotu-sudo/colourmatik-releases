# On a standard Windows account another administrator's password approves Setup
# and the updater, which then run as THAT administrator. Everything must still
# land with the person at the desktop: the program, its autostart, the running
# engine, and the engine must see their network drives (which the admin side of
# an account never does).
#
# Makes a second administrator, runs the install and the update as them inside
# this desktop session, and looks at who got what. A throwaway machine only
# (GitHub's runner). -Setup <exe> tests the built Setup; without it the phases
# run from the committed tree, with the .venv of this checkout.
#   powershell -NoProfile -ExecutionPolicy Bypass -File tests\windows_user_test.ps1 [-Setup <exe>]
param([string]$Setup = "")
$ErrorActionPreference = "Stop"
if (-not $env:GITHUB_ACTIONS) { throw "This test creates an administrator account: only on a throwaway machine." }
$repo = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$script:fails = 0
function Check($name, $ok, $detail = "") {
    if ($ok) { Write-Host "  [PASS] $name   $detail" } else { Write-Host "  [FAIL] $name   $detail"; $script:fails++ }
}
function Answers { try { (Invoke-RestMethod "http://127.0.0.1:8765/version" -TimeoutSec 2).version } catch { $null } }
function WaitAnswer($sec) { for ($i = 0; $i -lt $sec; $i++) { $v = Answers; if ($v) { return $v }; Start-Sleep 1 }; return $null }
function Keepers { $k = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match "keeper\.py" }); $ids = @($k | ForEach-Object { $_.ProcessId }); @($k | Where-Object { $ids -notcontains $_.ParentProcessId }) }     # (.venv's starter and the Python it runs are one)
function Engines { @(Get-CimInstance Win32_Process | Where-Object { $_.Name -match "python" -and $_.CommandLine -match "colourmatik.webapp" }) }
function Owner($p) { if ($p) { (Invoke-CimMethod -InputObject $p -MethodName GetOwner).User } }

Write-Host "=== another administrator approves the install ==="
$me = $env:USERNAME
$session = (Get-Process -Id $PID).SessionId
$lua = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System").EnableLUA
Write-Host "    user $me, session $session, EnableLUA $lua"
quser 2>&1 | ForEach-Object { Write-Host "    $_" }
function Shells { @(Get-CimInstance Win32_Process -Filter "Name='explorer.exe'") }
if (-not @(Shells | Where-Object { $_.SessionId -eq $session }).Count) { Start-Process explorer.exe; Start-Sleep 8 }
Shells | ForEach-Object { Write-Host "    desktop: explorer $($_.ProcessId), session $($_.SessionId), $(Owner $_)" }

$inst = Join-Path $env:USERPROFILE "colourMatik"
$data = Join-Path $env:APPDATA "colourMatik"
$stage = "C:\cmkstage"
New-Item -ItemType Directory -Force -Path $stage | Out-Null
icacls $stage /grant "*S-1-5-32-545:(OI)(CI)M" /Q | Out-Null        # both accounts write here
if (Answers) { throw "an engine already answers on 127.0.0.1:8765" }
if (Test-Path $inst) { Remove-Item $inst -Recurse -Force }           # what an earlier test left
if ($Setup) { Copy-Item $Setup "$stage\setup.exe" }
else {
    git -C $repo -c core.autocrlf=true archive --format=zip -o "$stage\src.zip" HEAD
    Expand-Archive "$stage\src.zip" "$stage\src" -Force
}

Write-Host "=== a shortcut for a user name outside the code page ==="
$name = [string][char]0x15E + "evki " + [char]0x11F + [char]0x131 + [char]0x416
$far = "C:\cmkstage\$name\colourMatik"
New-Item -ItemType Directory -Force -Path "$far\windows" | Out-Null
Copy-Item (Join-Path $repo "windows\keeper.py") "$far\windows"
$anyPy = Join-Path $repo ".venv\Scripts\python.exe"; if (-not (Test-Path $anyPy)) { $anyPy = (Get-Command python).Source }
& $anyPy -m venv --without-pip "$far\.venv"
& "$far\.venv\Scripts\python.exe" -I "$far\windows\keeper.py" --links "C:\cmkstage\$name\Startup"
$f = (New-Object -ComObject Shell.Application).NameSpace("C:\cmkstage\$name\Startup")
$got = if ($f) { $i = $f.ParseName("colourMatik Engine.lnk"); if ($i) { $i.GetLink } }
Check "it is written and starts the keeper" ($got -and $got.Path -eq "$far\.venv\Scripts\pythonw.exe" -and $got.Arguments -eq "-I `"$far\windows\keeper.py`"" -and $got.WorkingDirectory -eq $far) "($(if ($got) { $got.Path.Length + $got.Arguments.Length }) characters)"

# the second administrator, and a way to run a script as them in this session
$adm = "cmkadmin"
$pw = ConvertTo-SecureString ("Cm7!" + [guid]::NewGuid().ToString("N")) -AsPlainText -Force
New-LocalUser $adm -Password $pw | Out-Null
Add-LocalGroupMember -Group "Administrators" -Member $adm
$cred = New-Object Management.Automation.PSCredential("$env:COMPUTERNAME\$adm", $pw)
# (this machine's prompt is answered by itself: that is the "Yes" of the test)
$pol = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"
Set-ItemProperty $pol ConsentPromptBehaviorAdmin 0; Set-ItemProperty $pol PromptOnSecureDesktop 0
function AsAdmin([string]$body) {
    @'
$h = [Environment]::GetFolderPath("UserProfile")
$env:USERPROFILE = $h; $env:APPDATA = "$h\AppData\Roaming"; $env:LOCALAPPDATA = "$h\AppData\Local"; $env:TEMP = "$h\AppData\Local\Temp"; $env:TMP = $env:TEMP; $env:USERNAME = "cmkadmin"
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"as $(whoami), admin $admin, home $h, session $((Get-Process -Id $PID).SessionId), sees Q: $(Test-Path Q:\)"
'@ + "`r`n" + $body + "`r`n" + 'Set-Content C:\cmkstage\done.txt "x"' | Set-Content "$stage\as-admin.ps1" -Encoding ascii
    'Start-Process powershell -Verb RunAs -WindowStyle Hidden -ArgumentList "-NoProfile -ExecutionPolicy Bypass -Command `"& C:\cmkstage\as-admin.ps1 *> C:\cmkstage\out.txt`""' |
        Set-Content "$stage\elevate.ps1" -Encoding ascii
    Remove-Item "$stage\done.txt", "$stage\out.txt", "$stage\err.txt" -Force -ErrorAction SilentlyContinue
    Start-Process powershell -Credential $cred -LoadUserProfile -WorkingDirectory "C:\" -RedirectStandardError "$stage\err.txt" `
        -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "$stage\elevate.ps1"
    for ($i = 0; $i -lt 300 -and -not (Test-Path "$stage\done.txt"); $i++) { Start-Sleep 1 }
    if (-not (Test-Path "$stage\done.txt")) { Write-Host "    (not finished after 5 minutes)" }
    $out = @(Get-Content "$stage\out.txt", "$stage\err.txt" -ErrorAction SilentlyContinue | Where-Object { $_.Trim() })
    $out | ForEach-Object { Write-Host "    | $_" }
    return ($out -join "`n")
}

# a network drive the person has, made in the desktop's own logon as they would
New-Item -ItemType Directory -Force -Path "C:\cmkshare" | Out-Null
New-SmbShare -Name cmkshare -Path "C:\cmkshare" -FullAccess "Everyone" | Out-Null
$py = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
$make = "import sys; sys.path.insert(0, r'$repo'); import colourmatik, numpy as np; from PIL import Image; from tests.run_tests import _room; a = _room(); s = lambda x, n: Image.fromarray((np.clip(x, 0, 1) * 255 + .5).astype('uint8')).save('C:/cmkshare/' + n); s(a, 'wide.png'); s(a[150:560, 380:1110] * [1.12, 1.0, .86], 'close.png')"
function MakePics($python) { $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"; & $python -W ignore -c $make 2>&1 | Out-Null; $ErrorActionPreference = $old }
$t = "cmk test drive"
Register-ScheduledTask -TaskName $t -Force -Action (New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c net use Q: \\localhost\cmkshare /persistent:no > C:\cmkshare\netuse.txt 2>&1") `
    -Principal (New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().User.Value) -LogonType Interactive) | Out-Null
Start-ScheduledTask $t; Start-Sleep 5
Get-Content "C:\cmkshare\netuse.txt" -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "    net use: $_" }
Unregister-ScheduledTask $t -Confirm:$false

# After Effects' settings of this person: one digit changes, not one other byte
$prefs = Join-Path $env:APPDATA "Adobe\After Effects\26.5\Adobe After Effects 26.5 Prefs.txt"
New-Item -ItemType Directory -Force -Path (Split-Path $prefs) | Out-Null
$latin = [Text.Encoding]::GetEncoding(28591)
$before = "# Adobe After Effects 26.5`r`n`"Folder`" = `"C:\M" + [char]0xFC + [char]0xDE + "`"`r`n`"Pref_SCRIPTING_FILE_NETWORK_SECURITY`" = `"0`"`r`n"
[IO.File]::WriteAllText($prefs, $before, $latin)

function Everything($when) {
    $v = WaitAnswer 150
    $want = (Get-Content (Join-Path $inst "version.json") -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json).version
    Check "$when the engine runs" ($v -and $v -eq $want) "(version $v, expected $want)"
    Start-Sleep 12                     # and stays after the task that started it is gone
    $e = @(Engines); $k = @(Keepers)
    Check "$when it runs as the person at the desktop, one keeper" ((Owner $e[0]) -eq $me -and $k.Count -eq 1 -and (Owner $k[0]) -eq $me -and $k[0].CommandLine -match "--asuser") "(engine: $(Owner $e[0]); keepers: $(($k | ForEach-Object { (Owner $_) + ' ' + $_.CommandLine }) -join ' | '))"
    $prio = if ($e) { (Get-Process -Id $e[0].ProcessId).PriorityClass }
    Check "$when at normal priority, no task left behind" ("$prio" -eq "Normal" -and -not (Get-ScheduledTask -TaskName "colourMatik engine start" -ErrorAction SilentlyContinue)) "($prio)"
    if (-not (Test-Path "C:\cmkshare\wide.png")) { MakePics (Join-Path $inst ".venv\Scripts\python.exe") }
    $body = @{ source_path = "Q:\close.png"; reference_path = "Q:\wide.png"; mode = "auto" } | ConvertTo-Json
    $m = $null; $why = ""
    try { $m = Invoke-RestMethod "http://127.0.0.1:8765/match_paths" -Method Post -ContentType "application/json" -Body $body -TimeoutSec 120 } catch { $why = "$_ $($_.ErrorDetails.Message)" }
    Check "$when it matches two clips on the person's network drive" ($m -and $m.ok) "($($m.method) $why)"
}

$here = $env:USERPROFILE; $there = "C:\Users\$adm"
if ($Setup) { $out = AsAdmin '$p = Start-Process C:\cmkstage\setup.exe -ArgumentList "/S" -PassThru; $p.WaitForExit(); "Setup exit code $($p.ExitCode)"' }
else {
    $run = "powershell -NoProfile -ExecutionPolicy Bypass -File C:\cmkstage\src\windows\install-windows.ps1 -Phase"
    $out = AsAdmin "$run code; $run panel; $run effect"
    Copy-Item (Join-Path $repo ".venv") $inst -Recurse -Force
    $out += AsAdmin "$run autostart"
}
Check "the administrator is one, and their drives are other ones (the test means something)" ($out -match "admin True" -and $out -match "sees Q: False")
Check "the program is in the person's folder, not the administrator's" ((Test-Path "$inst\version.json") -and -not (Test-Path "$there\colourMatik"))
$lnk = "Microsoft\Windows\Start Menu\Programs\Startup\colourMatik Engine.lnk"
Check "so is its autostart" ((Test-Path "$here\AppData\Roaming\$lnk") -and -not (Test-Path "$there\AppData\Roaming\$lnk"))
Check "so is the After Effects panel, switched on for them" ((Test-Path "$here\AppData\Roaming\Adobe\CEP\extensions\com.catheadai.colourmatik\CSXS\manifest.xml") -and (Get-ItemProperty "HKCU:\Software\Adobe\CSXS.12" -ErrorAction SilentlyContinue).PlayerDebugMode -eq "1")
Check "so is the Premiere panel" (@(Get-ChildItem "$here\AppData\Roaming\Adobe\UXP\Plugins\External" -Filter "com.colourmatik.panel_*" -ErrorAction SilentlyContinue).Count -eq 1)
$after = [IO.File]::ReadAllText($prefs, $latin)
Check "After Effects' settings: that one digit changed and nothing else" ($after -ceq $before.Replace('SECURITY" = "0"', 'SECURITY" = "1"'))
$closed = @()
foreach ($f in @("version.json", "colourmatik\webapp.py", ".venv\pyvenv.cfg", "runtime\python.exe") | ForEach-Object { Join-Path $inst $_ } | Where-Object { Test-Path $_ }) {
    if (-not @((Get-Acl $f).Access | Where-Object { $_.IdentityReference -match ("\\" + $me + '$') -and "$($_.FileSystemRights)" -match "FullControl|Modify" }).Count) { $closed += $f }
}
Check "the person may change every file of it (an update without the administrator's folders)" ($closed.Count -eq 0) "($($closed -join ', '))"
Everything "after the install:"
if ($script:fails) {                   # nothing below can work then
    foreach ($f in @("engine.log", "setup.log")) { Get-Content (Join-Path $env:LOCALAPPDATA "colourMatik\$f") -Tail 40 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "    ${f}: $_" } }
    Write-Host "FAILED: $($script:fails)"; exit 1
}

Write-Host "=== the same administrator approves an update ==="
# the download is tested elsewhere (tests\windows_setup_test.ps1): here it brings nothing
$fetch = Join-Path $inst "windows\fetch-latest.ps1"; $keep = Get-Content $fetch -Raw
Set-Content $fetch 'param([string]$Dest) Write-Host "stub: nothing newer"' -Encoding ascii
$old = @(Engines | Select-Object -First 1).ProcessId
Set-Content (Join-Path $data "update_progress") "2|Starting the update" -Encoding ascii -NoNewline
$null = AsAdmin "cmd /c `"$inst\windows\update-windows.cmd`" /silent /elevated"
$prog = Get-Content (Join-Path $data "update_progress") -Raw
Check "the person's panel sees the update finish" ($prog -match "^100\|") "($prog)"
Check "nothing of it went to the administrator's folders" (-not (Test-Path "$there\AppData\Roaming\colourMatik"))
Everything "after the update:"
Check "it is a new engine" (@(Engines | Select-Object -First 1).ProcessId -ne $old)
Get-Content (Join-Path $data "update.log") -Tail 40 | ForEach-Object { Write-Host "    log: $_" }
Set-Content $fetch $keep -NoNewline

if ($Setup) {
    # installed before 2.0.1, the program sits in the administrator's own folder;
    # any updater ends by starting the keeper there
    Write-Host "=== an older install in the administrator's folder moves to its user ==="
    New-Item -ItemType File -Force -Path (Join-Path $data "keeper.stop") | Out-Null
    Engines | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    for ($i = 0; $i -lt 40 -and @(Keepers).Count; $i++) { Start-Sleep 1 }
    Start-Sleep 2
    Move-Item $inst "$stage\old"
    Remove-Item "$here\AppData\Roaming\$lnk" -Force
    $null = AsAdmin @'
Copy-Item C:\cmkstage\old "$h\colourMatik" -Recurse
# (its Python environment names the folder it was made in; an install made here names this one.
# Left as it was, pythonw shows "No Python at ..." in a window nobody sees, and waits.)
$c = "$h\colourMatik\.venv\pyvenv.cfg"; (Get-Content $c) -replace '[A-Za-z]:\\Users\\[^\\]+\\colourMatik', "$h\colourMatik" | Set-Content $c -Encoding ascii
Get-Content $c
$s = "$h\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup"; New-Item -ItemType Directory -Force $s | Out-Null
Set-Content (Join-Path $s "colourMatik Engine.lnk") "x"
Start-Process wscript ('"' + "$h\colourMatik\windows\engine-hidden.vbs" + '"') -Wait
'@
    # (the keeper behind the starter moves the program, then the engine starts)
    for ($i = 0; $i -lt 240 -and -not ((Test-Path "$here\AppData\Roaming\$lnk") -and (Answers)); $i++) { Start-Sleep 1 }
    Check "the program and its autostart are the person's now" ((Test-Path "$inst\version.json") -and (Test-Path "$here\AppData\Roaming\$lnk"))
    Check "the administrator's login starts no old engine" (-not (Test-Path "$there\AppData\Roaming\$lnk"))
    Everything "after the move:"
}

Write-Host "=== the diagnosis script ==="
$old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
$d = (powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $inst "windows\diag.ps1") 2>&1 | Out-String)
$ErrorActionPreference = $old
$want = (Get-Content (Join-Path $inst "version.json") -Raw | ConvertFrom-Json).version
Check "diag.ps1 repairs the panel and says what it found" ($d -match "colourMatik $([regex]::Escape($want))" -and $d -match "engine already matches" -and $d -match "Report saved") 
if ($script:fails) { Write-Host $d }

New-Item -ItemType File -Force -Path (Join-Path $data "keeper.stop") | Out-Null
Engines | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep 5
net use Q: /delete /y 2>&1 | Out-Null
if ($script:fails) { Write-Host "FAILED: $($script:fails)"; exit 1 }
Write-Host "ALL USER CHECKS PASSED"
