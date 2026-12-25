# colourMatik - who is this for? Dot-source it, then call Get-DesktopUser.
#
# Setup and the updater run with admin rights, and on a standard account Windows
# asks for ANOTHER account's password to give them: from then on $env:USERPROFILE,
# %APPDATA% and HKCU belong to that administrator, not to the person whose
# Premiere this is. Until 2.0.1 the engine, its autostart and its data then went
# into the administrator's profile: it ran until the next restart and was gone.
#
# The person at the desktop owns the oldest explorer.exe (the taskbar) of the
# session this script runs in. ASCII only: Windows PowerShell 5.1 reads a script
# without a BOM as ANSI.
function Get-DesktopUser {
    $me = [Security.Principal.WindowsIdentity]::GetCurrent()
    $u = [pscustomobject]@{
        Sid = $me.User.Value; Name = $me.Name; IsMe = $true
        Profile = $env:USERPROFILE; AppData = $env:APPDATA; LocalAppData = $env:LOCALAPPDATA
        # (DoNotVerify: without it the answer for a folder that is not there is "")
        Programs = [Environment]::GetFolderPath("Programs", "DoNotVerify"); Startup = [Environment]::GetFolderPath("Startup", "DoNotVerify")
    }
    try {
        $session = (Get-Process -Id $PID).SessionId
        $shell = Get-CimInstance Win32_Process -Filter "Name='explorer.exe' AND SessionId=$session" -ErrorAction Stop |
                 Sort-Object CreationDate | Select-Object -First 1
        if (-not $shell) { return $u }
        $sid = (Invoke-CimMethod -InputObject $shell -MethodName GetOwnerSid -ErrorAction Stop).Sid
        if (-not $sid -or $sid -eq $u.Sid) { return $u }
        # Their folders as Windows itself has them, never C:\Users\<name>: renamed
        # accounts, rebuilt profiles (john.DESKTOP-8KQ2) and moved folders differ.
        $list = "Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$sid"
        $home1 = (Get-ItemProperty $list -ErrorAction Stop).ProfileImagePath
        if (-not $home1 -or -not (Test-Path -LiteralPath $home1)) { return $u }
        $vol = Get-ItemProperty "Registry::HKEY_USERS\$sid\Volatile Environment" -ErrorAction SilentlyContinue
        $dirs = Get-ItemProperty "Registry::HKEY_USERS\$sid\Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders" -ErrorAction SilentlyContinue
        $pick = { param($a, $b) if ($a) { [string]$a } else { $b } }
        $owner = Invoke-CimMethod -InputObject $shell -MethodName GetOwner
        $roaming = & $pick $vol.APPDATA (Join-Path $home1 "AppData\Roaming")
        $programs = & $pick $dirs.Programs (Join-Path $roaming "Microsoft\Windows\Start Menu\Programs")
        return [pscustomobject]@{
            Sid = $sid; Name = ($owner.Domain + "\" + $owner.User); IsMe = $false
            Profile = $home1; AppData = $roaming
            LocalAppData = & $pick $vol.LOCALAPPDATA (Join-Path $home1 "AppData\Local")
            Programs = $programs; Startup = & $pick $dirs.Startup (Join-Path $programs "Startup")
        }
    } catch { return $u }
}
