# colourMatik - run by the updater after it has stopped the engine: put a new
# bundled runtime in place (fetch-latest.ps1 stages it as runtime.new, because
# Windows cannot replace files a running engine holds) and move .venv onto it.
# Before that, what else needs the engine stopped: its port is kept free.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root
powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "windows\keep-port.ps1")
$new = Join-Path $Root "runtime.new"
if (Test-Path (Join-Path $new "python.exe")) {
    # The old one is moved aside whole, never deleted in place: a rename either
    # works or changes nothing, while a delete that met a locked file half way
    # left an engine that could not start. Files can stay locked for a moment
    # after the engine is killed, so try for a while.
    if (Test-Path "runtime.old") { Remove-Item "runtime.old" -Recurse -Force -ErrorAction SilentlyContinue }
    $moved = $false
    for ($i = 0; $i -lt 15 -and -not $moved; $i++) {
        try {
            if ((Test-Path "runtime") -and -not (Test-Path "runtime.old")) { Rename-Item "runtime" "runtime.old" }
            if (-not (Test-Path "runtime")) { Rename-Item $new "runtime"; $moved = $true }
        } catch { Start-Sleep 1 }
    }
    if ($moved) {
        Remove-Item "runtime.old" -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host "==> Engine runtime updated"
    } else {
        if (-not (Test-Path "runtime") -and (Test-Path "runtime.old")) { Rename-Item "runtime.old" "runtime" }
        Write-Host "==> The old engine runtime is still in use - keeping it this time."
        exit 0
    }
}
if (Test-Path "runtime\python.exe") {
    & (Join-Path $Root "windows\setup.ps1")
}
