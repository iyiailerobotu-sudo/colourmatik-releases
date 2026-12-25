# colourMatik - one-click installer for Windows 10/11 (x64).
# Run via install-windows.cmd (double-click) for the full install, or with
# -Phase <name> to run one stage (used by colourMatik-windows-setup.exe so its
# progress bar can advance stage by stage): prereqs | code | engine | panel | effect | autostart
# Installs the program from the folder it runs in (Setup unpacks itself there):
# nothing is downloaded from GitHub.
# by Sevki Bugra Ozbek - catheadai.com
param([string]$Phase = "all")
$ErrorActionPreference = "Stop"

if ($Phase -eq "all") {
    Write-Host ""
    Write-Host "  +----------------------------------------------+"
    Write-Host "  |   colourMatik  -  installer (Windows)        |"
    Write-Host "  |   Sevki Bugra Ozbek | catheadai.com          |"
    Write-Host "  +----------------------------------------------+"
    Write-Host ""

    # --- self-elevate (the effect goes into Program Files) -------------------
    $IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
               ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $IsAdmin) {
        Write-Host "==> Requesting administrator rights (for the Premiere plug-ins folder)..."
        Start-Process powershell -Verb RunAs -ArgumentList @(
            "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$($MyInvocation.MyCommand.Path)`"")
        exit 0
    }
}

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

# Stop the engine on purpose: keeper.stop first, so its keeper (engine-hidden.vbs)
# leaves instead of starting it again.
function Stop-Engine {
    $data = @(Join-Path $env:APPDATA "colourMatik")
    # (a Setup before 2.0.1 could leave a keeper in the administrator's account)
    $other = Join-Path $AdminAppData "colourMatik"
    if (-not $User.IsMe -and (Test-Path $other)) { $data += $other }
    foreach ($d in $data) {
        New-Item -ItemType Directory -Force -Path $d | Out-Null
        New-Item -ItemType File -Force -Path (Join-Path $d "keeper.stop") | Out-Null
    }
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match "colourmatik" -and $_.Name -match "python|pythonw" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep 1
}

function Phase-Prereqs {
    # The engine's own Python travels in Setup (runtime\): nothing to install.
    # ffmpeg comes with the engine's packages (imageio-ffmpeg) either way.
    if (Test-Path (Join-Path $Root "runtime\python.exe")) {
        Write-Host "==> The engine's Python is bundled - nothing to download."
        return
    }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "winget (App Installer) is required. Install 'App Installer' from the Microsoft Store, then re-run."
    }
    # (no git: the program comes from Setup itself, and updates from the release)
    Write-Host "==> Installing prerequisites (Python 3.11, ffmpeg)..."
    foreach ($id in @("Python.Python.3.11", "Gyan.FFmpeg")) {
        winget install -e --id $id --accept-source-agreements --accept-package-agreements 2>$null | Out-Null
    }
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}

function Phase-Code {
    # The program comes from the folder this script runs in - the copy Setup
    # unpacked from itself (or a source folder someone downloaded). Nothing is
    # fetched from GitHub here: a Setup carries everything it installs.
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
        # Over the previous version, in place: .venv, old models and slot
        # files are not part of the program and are left alone.
        Get-ChildItem $Root -Force | Where-Object { $_.Name -ne "runtime" } |
            ForEach-Object { Copy-Item $_.FullName $InstallDir -Recurse -Force }
        # The bundled runtime only when it changed (about 280 MB).
        if (Test-Path (Join-Path $rtSrc "python.exe")) {
            $rtDst = Join-Path $InstallDir "runtime"
            $newId = ((Get-Content (Join-Path $rtSrc "RUNTIME_ID") -Raw -ErrorAction SilentlyContinue) + "").Trim()
            $oldId = ((Get-Content (Join-Path $rtDst "RUNTIME_ID") -Raw -ErrorAction SilentlyContinue) + "").Trim()
            if ($newId -ne $oldId -or -not (Test-Path (Join-Path $rtDst "python.exe"))) {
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
    Write-Host "==> Installing the colourMatik effect..."
    try {
        powershell -NoProfile -ExecutionPolicy Bypass -File "$InstallDir\windows\install-effect.ps1"
    } catch {
        Write-Warning "Effect install failed ($_). You can re-run windows\install-effect.ps1 later."
    }
}

function Phase-Autostart {
    Write-Host "==> Making the engine start automatically at login..."
    $Ws = New-Object -ComObject WScript.Shell
    $Lnk = $Ws.CreateShortcut((Join-Path $User.Startup "colourMatik Engine.lnk"))
    $Lnk.TargetPath = Join-Path $InstallDir "windows\engine-hidden.vbs"
    $Lnk.WorkingDirectory = $InstallDir
    $Lnk.Save()
    # ...and in the Start menu, to start it by hand: Premiere's panel cannot start
    # programs on Windows, so its "Start engine" points here.
    $Menu = $Ws.CreateShortcut((Join-Path $User.Programs "colourMatik Engine.lnk"))
    $Menu.TargetPath = Join-Path $InstallDir "windows\engine-hidden.vbs"
    $Menu.WorkingDirectory = $InstallDir
    $Menu.Description = "Start the colourMatik engine"
    $Menu.Save()
    # start it now, silently
    # An old engine process holding port 8765 silently kills every newer one at
    # bind - a machine can look "fully installed" while an ancient engine keeps
    # serving (seen in the field: disk at 1.6.6, port answering 0.2.0).
    # keeper.stop first (Stop-Engine): the keeper (engine-hidden.vbs) restarts an
    # engine that stops, and must leave instead. The keeper started below takes over
    # (it hands itself to the person at the desktop: start-for-user.ps1).
    Stop-Engine
    Start-Process wscript -ArgumentList "`"$InstallDir\windows\engine-hidden.vbs`"" -WindowStyle Hidden
}

switch ($Phase) {
    "prereqs"   { Phase-Prereqs }
    "code"      { Phase-Code }
    "engine"    { Phase-Engine }
    "panel"     { Phase-Panel }
    "effect"    { Phase-Effect }
    "autostart" { Phase-Autostart }
    "all" {
        Phase-Prereqs
        Phase-Code
        # Install the quick, reliable UI parts (panel + effect) BEFORE the slow,
        # network-heavy engine/AI download, and never let a failure in one stop the
        # rest - a flaky connection during the multi-GB model download must not
        # leave the user with no panel.
        try { Phase-Panel }  catch { Write-Warning "Panel install issue ($_) - re-run windows\install-panel.ps1." }
        Phase-Effect
        try { Phase-Engine } catch { Write-Warning "Engine/AI setup didn't finish ($_). The panel + effect ARE installed; re-run Setup to finish the engine download." }
        Phase-Autostart
        Write-Host ""
        Write-Host "==> All done!"
        Write-Host "    Final step: RESTART Premiere Pro, then open  Window > UXP Plugins > colourMatik."
        Write-Host "    Pick a REFERENCE clip and a TARGET clip, and click Match."
        Write-Host ""
        if ([Environment]::UserInteractive -and -not $env:COLOURMATIK_SILENT) {
            try { Read-Host "Press Enter to close" } catch {}
        }
    }
    default { throw "Unknown -Phase '$Phase'" }
}
