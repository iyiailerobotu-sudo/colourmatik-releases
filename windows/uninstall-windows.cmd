@echo off
rem colourMatik - uninstaller (Windows). Removes the panel, effect, autostart and engine.
rem Run as another administrator, %APPDATA% would be theirs: use the folders of
rem the person this program was installed for (it sits in their own folder).
for %%i in ("%~dp0..\..") do if /i not "%%~fi"=="%USERPROFILE%" if exist "%%~fi\AppData\Roaming\colourMatik" (
  set "APPDATA=%%~fi\AppData\Roaming"
  set "LOCALAPPDATA=%%~fi\AppData\Local"
  set "USERPROFILE=%%~fi"
)
echo ==^> Stopping the engine...
rem keeper.stop: the keeper (keeper.py) must not start it again.
if exist "%APPDATA%\colourMatik" type nul > "%APPDATA%\colourMatik\keeper.stop" 2>nul
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'colourmatik.webapp' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" 2>nul
rem ...and let it leave (it holds a file in the support folder removed below)
powershell -NoProfile -Command "for ($i = 0; $i -lt 20; $i++) { if (-not (Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'pythonw|wscript' -and $_.CommandLine -match 'windows.(keeper|engine-hidden)\.' })) { break }; Start-Sleep 1 }" 2>nul
echo ==^> Removing autostart...
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\colourMatik Engine.lnk" 2>nul
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\colourMatik Engine.lnk" 2>nul
echo ==^> Removing the Premiere panel...
rem Remove via Adobe's plugin agent first (that is how it was installed), then
rem clear any developer-mode copy left in Plugins\External.
for %%R in ("%ProgramFiles%" "%ProgramFiles(x86)%") do (
  if exist "%%~R\Common Files\Adobe\Adobe Desktop Common\RemoteComponents\UPI\UnifiedPluginInstallerAgent\UnifiedPluginInstallerAgent.exe" (
    "%%~R\Common Files\Adobe\Adobe Desktop Common\RemoteComponents\UPI\UnifiedPluginInstallerAgent\UnifiedPluginInstallerAgent.exe" /remove colourMatik >nul 2>&1
  )
)
for /d %%D in ("%APPDATA%\Adobe\UXP\Plugins\External\com.colourmatik.panel_*") do rmdir /s /q "%%D" 2>nul
powershell -NoProfile -Command "$r=Join-Path $env:APPDATA 'Adobe\UXP\PluginsInfo\v1\premierepro.json'; if(Test-Path $r){$j=Get-Content $r -Raw -Encoding UTF8|ConvertFrom-Json; $j.plugins=@($j.plugins|Where-Object{$_.pluginId -ne 'com.colourmatik.panel'}); [IO.File]::WriteAllText($r,($j|ConvertTo-Json -Depth 10),(New-Object Text.UTF8Encoding $false))}"
echo ==^> Removing the native effect + After Effects copies (needs admin)...
set "CMKF=%~dp0uninstall-effect-admin.ps1"
powershell -NoProfile -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File',([char]34+$env:CMKF+[char]34)"
echo ==^> Removing the After Effects CEP panel...
rmdir /s /q "%APPDATA%\Adobe\CEP\extensions\com.catheadai.colourmatik" 2>nul
rem The looks stay: a saved project points at its slot file, and a clip whose file
rem is gone shows no grade at all - also after installing colourMatik again.
echo ==^> Removing logs and temporary files (your looks stay)...
if exist "%APPDATA%\colourMatik" powershell -NoProfile -Command "Get-ChildItem -Force (Join-Path $env:APPDATA 'colourMatik') | Where-Object { $_.Name -notlike 'slot_*.cube' -and @('slots.jsonl','.next_slot','library') -notcontains $_.Name } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue"
rmdir "%APPDATA%\colourMatik" 2>nul
del "%LOCALAPPDATA%\colourMatik\engine.log" "%LOCALAPPDATA%\colourMatik\engine.log.old" "%LOCALAPPDATA%\colourMatik\setup.log" 2>nul
rmdir "%LOCALAPPDATA%\colourMatik" 2>nul
echo Done. Restart Premiere Pro to finish. (The colourMatik app folder was left in place.)
pause
