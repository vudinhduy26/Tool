@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
if exist ".venv-tngh\" (
    ".venv-tngh\Scripts\python.exe" app.py
) else (
    python app.py
)
if errorlevel 1 pause
