# colourMatik - Windows engine setup: the engine's environment (.venv) on the bundled Python.
#   powershell -ExecutionPolicy Bypass -File windows\setup.ps1
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root
# Another program's Python settings (PYTHONHOME alone stops this one from starting)
# and packages the user installed for themselves have no place in the engine's.
foreach ($v in @("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP")) { Remove-Item "Env:$v" -ErrorAction SilentlyContinue }
$env:PYTHONNOUSERSITE = "1"

# What earlier versions shipped and this one no longer has: an update copies over
# the old program and never took these away (the AI pack alone is 290 MB).
if (-not (Test-Path ".git")) {
    foreach ($gone in @("vendor\CanonCGT", "colourmatik-ae", "install.command", "notarize.sh", "NOTARIZE.md", "PLAN-ai-color-match.md",
                        "requirements-ai.txt", "colourmatik\canoncgt.py", "colourmatik\modflows.py", "colourmatik\neural.py",
                        "colourmatik-uxp\README.md", "windows\install-windows.cmd", "windows\colourMatik-Setup-Windows.cmd")) {
        if (Test-Path $gone) { Remove-Item $gone -Recurse -Force -ErrorAction SilentlyContinue }
    }
    if ((Test-Path "vendor") -and -not (Get-ChildItem "vendor" -Force)) { Remove-Item "vendor" -Force -ErrorAction SilentlyContinue }
}

# The engine's own Python, when Setup carried one (runtime\): its packages are
# already in it, so nothing is downloaded and pip never runs. .venv is a thin
# layer over it (--system-site-packages), rebuilt whenever the runtime changes -
# but never under a running engine, whose files Windows cannot replace: then
# the current .venv stays, and the updater moves it once it has stopped the
# engine (switch-runtime.ps1).
# A freshly installed engine is slow the first time it runs (every new library
# is checked as it is first loaded): one tiny match here, under Setup's
# progress bar, instead of in the user's first match.
$warm = "import colourmatik.webapp; import numpy as np, subprocess, imageio_ffmpeg, cv2; from colourmatik.match import match_shots; r = np.random.default_rng(0); match_shots(r.random((96, 128, 3)), r.random((96, 128, 3)), size=17); subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-version'], capture_output=True)"
# Run Python and only look at its exit code. Windows PowerShell 5.1 turns
# anything a program writes to stderr into a terminating error while
# $ErrorActionPreference is "Stop" - even with 2>$null - and colour-science
# warns about matplotlib on every import: the runner test died right here.
function Invoke-Py($py, $code) {
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { & $py -W ignore -c $code 2>&1 | Out-Null; return ($LASTEXITCODE -eq 0) }
    catch { return $false }
    finally { $ErrorActionPreference = $old }
}
function Warm-Up($py) {
    Write-Host "==> Preparing the engine (first run)"
    $null = Invoke-Py $py $warm
}

$rtPy = Join-Path $Root "runtime\python.exe"
$imports = "import fastapi, uvicorn, numpy, scipy, cv2, colour, imageio_ffmpeg, PIL"
if (Test-Path $rtPy) {
    $want = ((Get-Content (Join-Path $Root "runtime\RUNTIME_ID") -Raw -ErrorAction SilentlyContinue) + "").Trim()
    if (-not $want) { $want = "runtime" }
    $have = ((Get-Content ".venv\RUNTIME_ID" -Raw -ErrorAction SilentlyContinue) + "").Trim()
    $venvPy = ".\.venv\Scripts\python.exe"
    $ready = $false
    # (pythonw.exe runs the keeper: antivirus programs sometimes take it away)
    if ($want -eq $have -and (Test-Path $venvPy) -and (Test-Path ".\.venv\Scripts\pythonw.exe")) { $ready = Invoke-Py $venvPy $imports }
    if ($ready) { Write-Host "==> Engine environment ready (bundled runtime $want)."; Warm-Up $venvPy; return }
    # (this folder's engine: another user of the PC may be running their own)
    $running = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
                 Where-Object { $_.CommandLine -match "colourmatik.webapp" -and "$($_.ExecutablePath)".StartsWith("$Root\", "OrdinalIgnoreCase") }).Count -gt 0
    if ($running -and $have) {
        Write-Host "==> The engine is running on the bundled runtime; its environment moves when it restarts."
        return
    }
    if (-not $running) {
        # Built beside the old one and swapped in only when it starts: a failed
        # build must never leave no environment at all.
        Write-Host "==> Creating .venv on the bundled runtime ($want)"
        foreach ($d in @(".venv.new", ".venv.old")) { if (Test-Path $d) { Remove-Item $d -Recurse -Force } }
        & $rtPy -m venv --system-site-packages .venv.new
        if ($LASTEXITCODE -ne 0) { throw "Could not create the engine environment on the bundled runtime." }
        if (-not (Invoke-Py ".\.venv.new\Scripts\python.exe" $imports)) {
            Remove-Item ".venv.new" -Recurse -Force -ErrorAction SilentlyContinue
            throw "The engine environment on the bundled runtime does not start."
        }
        Set-Content ".venv.new\RUNTIME_ID" $want -Encoding ascii -NoNewline
        # a folder whose files are in use cannot be renamed: then nothing changed
        # (the engine's keeper, told to leave, may need a second to do it)
        for ($i = 0; Test-Path ".venv"; $i++) {
            try { Rename-Item ".venv" ".venv.old" } catch { if ($i -ge 15) { throw }; Start-Sleep 1 }
        }
        # antivirus can hold the freshly written folder for a moment
        for ($i = 0; -not (Test-Path ".venv"); $i++) {
            try { Rename-Item ".venv.new" ".venv" }
            catch {
                if ($i -ge 15) {
                    if (Test-Path ".venv.old") { Rename-Item ".venv.old" ".venv" }
                    throw "Could not put the engine environment in place ($_)."
                }
                Start-Sleep 1
            }
        }
        Remove-Item ".venv.old" -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host "==> Engine environment ready (bundled runtime, nothing downloaded)."
        Warm-Up $venvPy
        return
    }
    Write-Host "==> The engine is running on its old environment: refreshing that one now; it moves to the bundled runtime when the updater restarts it."
}

# Only an engine that is still running on the .venv of 1.8.5 or older comes here
# (it moves to the bundled runtime when the updater stops it, or with the next
# update). Its packages are refreshed with pip meanwhile.
if (-not (Test-Path ".venv\Scripts\python.exe")) { throw "The engine's Python is missing - run colourMatik Setup again." }
# Always "python -m pip", never pip.exe: on Windows pip.exe cannot replace itself,
# so "pip.exe install --upgrade pip" logged an ERROR on every update and pip never moved.
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install --quiet --upgrade pip

Write-Host "==> Installing base engine deps"
& $python -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Installing the engine's dependencies failed - see the messages above." }

# Prove the environment can actually start before declaring success - a silent
# pip failure used to leave a machine the installer called "complete" and the
# panel could never connect to.
if (-not (Invoke-Py $python "import fastapi, numpy, cv2")) { throw "The engine environment is incomplete (a dependency is missing)." }
Write-Host "==> Engine environment verified."
Warm-Up $python
