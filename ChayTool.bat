@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
if not exist ".venv-tngh\Scripts\pythonw.exe" (
    echo Hay chay CaiDat.bat truoc.
    pause
    exit /b 1
)
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; Start-Process -FilePath (Join-Path $pwd '.venv-tngh\Scripts\pythonw.exe') -ArgumentList 'app.py' -WorkingDirectory $pwd.Path -Verb RunAs"
if errorlevel 1 pause
