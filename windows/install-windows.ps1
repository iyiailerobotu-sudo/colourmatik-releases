# colourMatik - the steps of Setup (colourMatik-windows-setup.exe) on Windows 10/11
# x64, one per call so its progress bar can move between them:
#   install-windows.ps1 -Phase code | panel | effect | engine | autostart
# Installs the program from the folder it runs in (Setup unpacks itself there,
# with admin rights): nothing is downloaded.
# by Sevki Bugra Ozbek - catheadai.com
param([Parameter(Mandatory = $true)][ValidateSet("code", "panel", "effect", "engine", "autostart")][string]$Phase)
$ErrorActionPreference = "Stop"

# --- where the code lives (same rule for every phase) -------------------------
$Self = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $Self

# The person at the desktop, who is not always the one whose password gave Setup
# its admin rights (desktop-user.ps1): everything per-user goes to them. The
# phases' own scripts and Python inherit these.
. (Join-Path $Self "desktop-user.ps1")
$User = Get-DesktopUser
$AdminAppData = $env:APPDATA
if (-not $User.IsMe) {
    Write-Host "==> Installing for $($User.Name)"
    $env:USERPROFILE = $User.Profile; $env:APPDATA = $User.AppData; $env:LOCALAPPDATA = $User.LocalAppData
}
if (Test-Path (Join-Path $Root ".git")) { $InstallDir = $Root }   # real checkout -> in place
else { $InstallDir = Join-Path $env:USERPROFILE "colourMatik" }

# Stop the engine on purpose: keeper.stop first, so its keeper (keeper.py) leaves
# instead of starting it again.
function Stop-Engine {
    $data = @(Join-Path $env:APPDATA "colourMatik")
    # (a Setup before 2.0.1 could leave a keeper in the administrator's account)
    $other = Join-Path $AdminAppData "colourMatik"
    if (-not $User.IsMe -and (Test-Path $other)) { $data += $other }
    foreach ($d in $data) {
        New-Item -ItemType Directory -Force -Path $d | Out-Null
        New-Item -ItemType File -Force -Path (Join-Path $d "keeper.stop") | Out-Null
    }
    # (the keeper of 1.9 and older, resting because its engine did not start, looks
    # at keeper.stop only after up to five minutes)
    Get-CimInstance Win32_Process -Filter "Name='wscript.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match "colourmatik" -and $_.CommandLine -match "engine-hidden" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match "colourmatik" -and $_.CommandLine -notmatch "keeper\.py" -and $_.Name -match "python" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    # wait for the keeper to leave: it holds keeper.lock, and runs on the files
    # that are about to be replaced
    foreach ($d in $data) {
        $lock = Join-Path $d "keeper.lock"
        for ($i = 0; $i -lt 30 -and (Test-Path $lock); $i++) {
            try { [IO.File]::Open($lock, "Open", "Write", "Read").Close(); break } catch { Start-Sleep -Milliseconds 500 }
        }
    }
    Start-Sleep 1
}

function Phase-Code {
    # The program comes from the folder this script runs in: the copy Setup
    # unpacked from itself.
    $same = (Test-Path $InstallDir) -and
            ((Resolve-Path $InstallDir).Path.TrimEnd('\') -eq (Resolve-Path $Root).Path.TrimEnd('\'))
    if ($same) {
        Write-Host "==> Using colourMatik in: $InstallDir"
    } else {
        Write-Host "==> Placing colourMatik in $InstallDir"
        New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
        $rtSrc = Join-Path $Root "runtime"
        # A running engine holds the files of the runtime and .venv it runs on,
        # and Windows cannot replace them: stop it first (Phase-Autostart starts
        # it again).
        if (Test-Path $rtSrc) { Stop-Engine }
        # Over the previous version, in place: .venv and slot files are
        # not part of the program and are left alone. (An install being moved to
        # its user has them in the source folder: start-for-user.ps1.)
        Get-ChildItem $Root -Force | Where-Object { $_.Name -notlike "runtime*" -and $_.Name -notlike ".venv*" } |
            ForEach-Object { Copy-Item $_.FullName $InstallDir -Recurse -Force }
        # The bundled runtime only when it changed (about 280 MB).
        if (Test-Path (Join-Path $rtSrc "python.exe")) {
            $rtDst = Join-Path $InstallDir "runtime"
            $newId = ((Get-Content (Join-Path $rtSrc "RUNTIME_ID") -Raw -ErrorAction SilentlyContinue) + "").Trim()
            $oldId = ((Get-Content (Join-Path $rtDst "RUNTIME_ID") -Raw -ErrorAction SilentlyContinue) + "").Trim()
            if ($newId -ne $oldId -or -not (Test-Path (Join-Path $rtDst "python.exe")) -or -not (Test-Path (Join-Path $rtDst "pythonw.exe"))) {
                Write-Host "==> Placing the engine's Python ($newId)"
                # beside the old one first, then swapped: see switch-runtime.ps1
                foreach ($d in @("$rtDst.new", "$rtDst.old")) { if (Test-Path $d) { Remove-Item $d -Recurse -Force } }
                Copy-Item $rtSrc "$rtDst.new" -Recurse -Force
                for ($i = 0; Test-Path $rtDst; $i++) {
                    try { Rename-Item $rtDst "runtime.old" }
                    catch { if ($i -ge 15) { throw "The old engine is still in use. Restart Windows and run Setup again." }; Start-Sleep 1 }
                }
                Rename-Item "$rtDst.new" "runtime"
                Remove-Item "$rtDst.old" -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }
    # Verify the folder really holds the program, and say which version.
    $vf = Join-Path $InstallDir "version.json"
    if (Test-Path $vf) {
        $vv = (Get-Content $vf -Raw | ConvertFrom-Json).version
        Write-Host "==> colourMatik is now $vv"
    } else {
        throw "Placing the program failed - $InstallDir has no version.json."
    }
}

function Phase-Engine {
    Set-Location $InstallDir
    Write-Host "==> Setting up the engine"
    powershell -NoProfile -ExecutionPolicy Bypass -File "$InstallDir\windows\setup.ps1"
    if ($LASTEXITCODE -ne 0) { throw "engine setup failed" }
}

function Phase-Panel {
    Write-Host "==> Installing the Premiere panel..."
    powershell -NoProfile -ExecutionPolicy Bypass -File "$InstallDir\windows\install-panel.ps1"
}

function Phase-Effect {
    powershell -NoProfile -ExecutionPolicy Bypass -File "$InstallDir\windows\keep-port.ps1"
    Write-Host "==> Installing the colourMatik effect..."
    try {
        powershell -NoProfile -ExecutionPolicy Bypass -File "$InstallDir\windows\install-effect.ps1"
    } catch {
        Write-Warning "Effect install failed ($_). You can re-run windows\install-effect.ps1 later."
    }
}

function Phase-Autostart {
    Write-Host "==> Making the engine start automatically at login..."
    # (in the Start menu too, to start it by hand: Premiere's panel cannot start
    # programs on Windows, so its "Start engine" points there)
    $scripts = Join-Path $InstallDir ".venv\Scripts"; $keeper = Join-Path $InstallDir "windows\keeper.py"
    & "$scripts\python.exe" -I $keeper --links $User.Startup $User.Programs
    if ($LASTEXITCODE -ne 0) { Write-Warning "Could not write the engine's shortcuts." }
    # Before 2.0.1 these went to the administrator who typed the password: there,
    # their next login would start an old engine on the port this one needs. Left
    # alone when that administrator edits too.
    if (-not $User.IsMe -and -not (Test-Path (Join-Path $AdminAppData "Adobe\Premiere Pro")) -and -not (Test-Path (Join-Path $AdminAppData "Adobe\After Effects"))) {
        foreach ($d in @("Programs", "Programs\Startup")) {
            Remove-Item (Join-Path $AdminAppData "Microsoft\Windows\Start Menu\$d\colourMatik Engine.lnk") -Force -ErrorAction SilentlyContinue
        }
    }
    # start it now, silently
    # An old engine process holding port 8765 silently kills every newer one at
    # bind - a machine can look "fully installed" while an ancient engine keeps
    # serving (seen in the field: disk at 1.6.6, port answering 0.2.0).
    # keeper.stop first (Stop-Engine): the keeper restarts an engine that stops, and
    # must leave instead. The keeper started below takes over (it hands itself to the
    # person at the desktop: start-for-user.ps1).
    Stop-Engine
    if (-not (Test-Path "$scripts\pythonw.exe")) { throw "$scripts\pythonw.exe is missing. An antivirus program may have removed it: allow it there, then run Setup again." }
    Start-Process "$scripts\pythonw.exe" -ArgumentList "-I `"$keeper`"" -WorkingDirectory $InstallDir
}

switch ($Phase) {
    "code"      { Phase-Code }
    "engine"    { Phase-Engine }
    "panel"     { Phase-Panel }
    "effect"    { Phase-Effect }
    "autostart" { Phase-Autostart }
}
