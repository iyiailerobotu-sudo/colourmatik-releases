# colourMatik - keep the engine's port free (needs admin; run by Setup and by the
# updater, both times while the engine is stopped: Windows refuses to reserve a
# port that is in use).
#
# Where Windows hands out ports from low numbers (some PCs with Hyper-V, WSL or
# Docker), those programs reserve whole blocks at every start, and the engine
# could never open 8765 there. Reserving that one number keeps it free for a
# program that asks for it by name. PCs with the usual range need nothing.
function Test-Kept { [bool](netsh int ipv4 show excludedportrange protocol=tcp | Where-Object { $_ -match "^\s*8765\s+8765\s" }) }
try {
    $low = @(Get-NetTCPSetting -ErrorAction Stop | Where-Object { $_.DynamicPortRangeStartPort -gt 0 -and $_.DynamicPortRangeStartPort -le 8765 }).Count
    if ($low -and -not (Test-Kept)) {
        netsh int ipv4 add excludedportrange protocol=tcp startport=8765 numberofports=1 store=persistent | Out-Null
        if (Test-Kept) { Write-Host "==> Port 8765 is kept free for the engine." }
        else { Write-Host "(port 8765 could not be reserved: another program holds it. If the engine does not start, close Docker, WSL and virtual machines, then run Setup again)" }
    }
} catch { Write-Host "(could not look at the port range: $_)" }
exit 0
