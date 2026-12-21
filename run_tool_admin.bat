@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
if exist ".venv-tngh\" (
    ChayTool.bat
    exit /b
)
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; Start-Process -FilePath 'pythonw.exe' -ArgumentList 'app.py' -WorkingDirectory $pwd.Path -Verb RunAs"
if errorlevel 1 pause
