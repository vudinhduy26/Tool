@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; Start-Process -FilePath $env:ComSpec -ArgumentList '/d /k .\run_tool.bat' -WorkingDirectory $pwd.Path -Verb RunAs"
if errorlevel 1 pause
