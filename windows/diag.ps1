# colourMatik - one-paste diagnostic + repair (Windows).
#   It comes with the program - Win+R -> powershell -> paste:
#   powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\colourMatik\windows\diag.ps1"
# Prints where every copy of the panel lives and what version it is, installs the
# current one, restarts a stale engine, and leaves a report on the Desktop.
# ASCII-only on purpose: Windows PowerShell 5.1 reads a script without a BOM
# as ANSI and mangles anything non-ASCII.

$ErrorActionPreference = "Continue"
$lines = New-Object System.Collections.Generic.List[string]
function Say([string]$s) { Write-Host $s; $lines.Add($s) | Out-Null }

Say "=== colourMatik DIAG $(Get-Date -Format s) ==="

# -- engine ---------------------------------------------------------------
try {
    $v = (Invoke-RestMethod "http://127.0.0.1:8765/version" -TimeoutSec 3).version
    Say ("engine        : " + $v)
} catch { Say "engine        : NOT RUNNING" }

# -- install dir ----------------------------------------------------------
$inst = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
if (Test-Path (Join-Path $inst "version.json")) {
    $iv = (Get-Content (Join-Path $inst "version.json") -Raw | ConvertFrom-Json).version
    Say ("install dir   : " + $inst + "  version " + $iv)
} else { Say ("install dir   : " + $inst + "  (no version.json)") }

# -- every panel copy on this machine --------------------------------------
$uxp = Join-Path $env:APPDATA "Adobe\UXP"
# Machine-wide UXP roots: when the agent runs ELEVATED it installs here, and no
# per-user cleanup ever touches them - the last hiding place a 1.2.0 can live.
$machineRoots = @()
foreach ($pfBase in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:ProgramData)) {
    if (-not $pfBase) { continue }
    foreach ($sub in @("Common Files\Adobe\UXP\PluginsStorage", "Common Files\Adobe\UXP\Plugins\External", "Adobe\UXP\PluginsStorage", "Adobe\UXP\Plugins\External")) {
        $mr = Join-Path $pfBase $sub
        if (Test-Path $mr) { $machineRoots += $mr }
    }
}
Say "--- panel copies ---"
$found = @()
foreach ($root in (@((Join-Path $uxp "Plugins\External"), (Join-Path $uxp "PluginsStorage")) + $machineRoots)) {
    if (-not (Test-Path $root)) { continue }
    Get-ChildItem $root -Recurse -Directory -Filter "com.colourmatik*" -ErrorAction SilentlyContinue |
    ForEach-Object {
        $mj = Join-Path $_.FullName "main.js"
        $ver = "?"
        if (Test-Path $mj) {
            $m = Select-String -Path $mj -Pattern 'LOCAL_VERSION = "([^"]+)"' | Select-Object -First 1
            if ($m) { $ver = $m.Matches[0].Groups[1].Value }
        }
        Say ("  " + $_.FullName.Replace($env:APPDATA, "%APPDATA%") + "  -> v" + $ver)
        $found += $_
    }
}
if (-not $found) { Say "  (none found)" }

# -- manifest sanity ---------------------------------------------------------
# Informational only. (An earlier theory blamed ".exe" in launchProcess for
# the invisible panel; Premiere's own UXP logs on the field machine showed no
# manifest rejection at all - the real blocker was a stale SYSTEM registration,
# see below. The panel does not need ".exe": it never launches processes.)
Say "--- manifest check ---"
$mfRoots = @((Join-Path $uxp "Plugins\External"))
foreach ($mr0 in $machineRoots) { $mfRoots += $mr0 }
foreach ($mfRoot in $mfRoots) {
    foreach ($mfp in (Get-ChildItem $mfRoot -Recurse -Filter "manifest.json" -ErrorAction SilentlyContinue)) {
        try {
            $mm = Get-Content $mfp.FullName -Raw | ConvertFrom-Json
            if ($mm.id -notlike "com.colourmatik*") { continue }
            $ext = @()
            try { $ext = @($mm.requiredPermissions.launchProcess.extensions) } catch {}
            $flag = ""
            if ($ext -contains ".exe") { $flag = "  <-- .exe present (not needed; current builds ship without it)" }
            Say ("  v" + $mm.version + " launchProcess.extensions = [" + ($ext -join ", ") + "]" + $flag)
        } catch { Say ("  unreadable manifest: " + $mfp.FullName) }
    }
}

Say "--- UXP registries (per-user) ---"
$regDir = Join-Path $uxp "PluginsInfo\v1"
if (Test-Path $regDir) {
    Get-ChildItem $regDir -Filter "*.json" | ForEach-Object {
        try {
            $j = Get-Content $_.FullName -Raw | ConvertFrom-Json
            $ours = @($j.plugins | Where-Object { $_.pluginId -like "com.colourmatik*" })
            foreach ($p in $ours) { Say ("  " + $_.Name + " : " + $p.pluginId + " v" + $p.versionString + " path=" + $p.path) }
            if (-not $ours) { Say ("  " + $_.Name + " : no colourMatik entry") }
        } catch { Say ("  " + $_.Name + " : UNREADABLE (" + $_.Exception.Message + ")") }
    }
} else { Say "  (no PluginsInfo dir)" }

# The SYSTEM PluginsInfo registry is the one Premiere loads FIRST (written by
# Adobe's agent when a .ccx installs elevated; token $systemPlugins resolves to
# C:\Program Files\Common Files\Adobe\UXP\Plugins). An entry here claims the
# plugin id even when its folder is gone - Premiere then logs "failed to
# create/initialize plugin" and never loads ANY other copy of the same id.
# THIS was the weeks-long invisible-panel bug on the field machine.
Say "--- UXP registries (SYSTEM - Premiere trusts these first) ---"
$sysRegDirs = @()
foreach ($pfBase in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:ProgramData)) {
    if (-not $pfBase) { continue }
    foreach ($sub in @("Common Files\Adobe\UXP\PluginsInfo\v1", "Adobe\UXP\PluginsInfo\v1")) {
        $r = Join-Path $pfBase $sub
        if (Test-Path $r) { $sysRegDirs += $r }
    }
}
if ($sysRegDirs) {
    foreach ($sr in $sysRegDirs) {
        Get-ChildItem $sr -Filter "*.json" -ErrorAction SilentlyContinue | ForEach-Object {
            try {
                $j = Get-Content $_.FullName -Raw | ConvertFrom-Json
                $ours = @($j.plugins | Where-Object { $_.pluginId -like "com.colourmatik*" })
                foreach ($p in $ours) {
                    $mark = ""
                    $resolved = $p.path -replace '\$systemPlugins', (Join-Path (Split-Path (Split-Path $sr -Parent) -Parent) "Plugins") -replace '/', '\'
                    if (-not (Test-Path $resolved)) { $mark = "  <-- STALE: folder is GONE, this entry BLOCKS the panel" }
                    Say ("  " + $_.FullName + " : " + $p.pluginId + " v" + $p.versionString + " path=" + $p.path + $mark)
                }
                if (-not $ours) { Say ("  " + $_.FullName + " : no colourMatik entry") }
            } catch { Say ("  " + $_.FullName + " : UNREADABLE (" + $_.Exception.Message + ")") }
        }
    }
} else { Say "  (none found)" }

# Wrong ownership of these two folders makes Adobe's agent refuse EVERY
# install with status -198 (it validates ownership before touching them).
# An elevated cleanup session is exactly what leaves them owned by
# BUILTIN\Administrators instead of the user.
Say "--- folder ownership (must belong to the user, not Administrators) ---"
foreach ($ownPath in @((Join-Path $env:APPDATA "Adobe\UXP"), (Join-Path $env:APPDATA "Adobe\UPI"))) {
    if (Test-Path $ownPath) {
        try { Say ("  " + $ownPath + "  owner: " + (Get-Acl $ownPath).Owner) } catch {}
    }
}

# -- Adobe plugin agent -------------------------------------------------------
$upia = $null
foreach ($r in @($env:ProgramFiles, ${env:ProgramFiles(x86)})) {
    if (-not $r) { continue }
    $p = Join-Path $r "Common Files\Adobe\Adobe Desktop Common\RemoteComponents\UPI\UnifiedPluginInstallerAgent\UnifiedPluginInstallerAgent.exe"
    if (Test-Path $p) { $upia = $p; break }
}
Say "--- plugin agent ---"
if ($upia) {
    (& $upia /list all 2>&1 | Select-String "colourMatik") | ForEach-Object { Say ("  " + $_) }
} else { Say "  (agent not installed)" }

# ============================ REPAIR =========================================
Say ""
Say "=== REPAIR ==="
# The same script Setup and the updater use: it clears every stale copy and
# registration (per-user and SYSTEM), returns folder ownership, installs the
# panel through Adobe's agent and registers it. Needs admin rights.
$fix = Join-Path $inst "windows\install-panel.ps1"
if (Test-Path $fix) {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    $log = Join-Path $env:TEMP "colourmatik-panel-repair.txt"
    Remove-Item $log -Force -ErrorAction SilentlyContinue
    $q = { param($t) "'" + $t.Replace("'", "''") + "'" }
    $how = @{ FilePath = "powershell"; PassThru = $true; WindowStyle = "Hidden"
              ArgumentList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ('"& ' + (& $q $fix) + ' *> ' + (& $q $log) + '"')) }
    if (-not $isAdmin) { $how.Verb = "RunAs"; Say "  approve the Windows prompt to repair the panel..." }
    try {
        $p = Start-Process @how
        if (-not $p.WaitForExit(300000)) { Say "  the panel repair is taking unusually long - see $log" }
    } catch { Say ("  not repaired: " + $_.Exception.Message) }
    if (Test-Path $log) { Get-Content $log | Where-Object { $_.Trim() } | ForEach-Object { Say ("  " + $_) } }
    Say ""
    Say "NOW: quit Premiere completely and open it again."
} else {
    Say "The colourMatik folder has no panel - run colourMatik Setup again."
}

# -- engine repair ------------------------------------------------------------
# The smoking gun on the reported machine: install dir at 1.6.6 but the RUNNING
# engine answering 0.2.0 - a leftover process from the very first install held
# port 8765, so every newer engine died at bind and the ancient one kept
# serving (no /update_now endpoint -> the panel could only download files; and
# ancient matching code -> "everything is slow"). Kill anything matching, start
# the current engine, and wait until the version it ANSWERS matches the disk.
Say ""
Say "=== ENGINE REPAIR ==="
$diskVer = $null
if (Test-Path (Join-Path $inst "version.json")) {
    $diskVer = (Get-Content (Join-Path $inst "version.json") -Raw | ConvertFrom-Json).version
}
$liveVer = $null
try { $liveVer = (Invoke-RestMethod "http://127.0.0.1:8765/version" -TimeoutSec 3).version } catch {}
if ($diskVer -and $liveVer -ne $diskVer) {
    Say ("running engine v" + $liveVer + " != installed v" + $diskVer + " - restarting it")
    $data = Join-Path $env:APPDATA "colourMatik"      # the keeper must leave, not restart the old one
    New-Item -ItemType Directory -Force -Path $data | Out-Null
    New-Item -ItemType File -Force -Path (Join-Path $data "keeper.stop") | Out-Null
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match "colourmatik" -and $_.Name -match "python|pythonw" } |
        ForEach-Object { Say ("  killing pid " + $_.ProcessId); Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep 2
    $pyw = Join-Path $inst ".venv\Scripts\pythonw.exe"; $keeper = Join-Path $inst "windows\keeper.py"
    if ((Test-Path $pyw) -and (Test-Path $keeper)) { Start-Process $pyw -ArgumentList ('-I "' + $keeper + '"') -WorkingDirectory $inst; Say "  engine start requested" }
    else { Say ("  MISSING " + $pyw + " or " + $keeper + " - run colourMatik Setup again") }
    $ok = $null
    for ($i = 0; $i -lt 45; $i++) {
        Start-Sleep 2
        try {
            $nv = (Invoke-RestMethod "http://127.0.0.1:8765/version" -TimeoutSec 2).version
            if ($nv -eq $diskVer) { $ok = $nv; break }
        } catch {}
    }
    if ($ok) { Say ("  ENGINE NOW v" + $ok + " - all good") }
    else {
        Say "  the engine did not come up in 90 seconds. The end of its log:"
        Get-Content (Join-Path $env:LOCALAPPDATA "colourMatik\engine.log") -Tail 15 -ErrorAction SilentlyContinue | ForEach-Object { Say ("    " + $_) }
        Say "  ports Windows keeps for itself (8765 must not be inside one, unless it is marked with *):"
        netsh int ipv4 show excludedportrange protocol=tcp | Where-Object { $_ -match "\d" } | ForEach-Object { Say ("    " + $_.Trim()) }
    }
} elseif ($diskVer) {
    Say ("engine already matches the install (v" + $diskVer + ")")
}

$rep = Join-Path ([Environment]::GetFolderPath("Desktop")) "colourmatik-diag.txt"
$lines | Set-Content -Path $rep -Encoding UTF8
Say ""
Say ("Report saved to " + $rep + " - send a photo of THIS window if anything still looks wrong.")
