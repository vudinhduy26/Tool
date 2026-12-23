@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
set "PY=python.exe"
for /f "delims=" %%G in ('git rev-parse --path-format^=absolute --git-common-dir 2^>nul') do if exist "%%G\..\.venv-tngh\Scripts\python.exe" set "PY=%%G\..\.venv-tngh\Scripts\python.exe"
if exist "%~dp0.venv-tngh\Scripts\python.exe" set "PY=%~dp0.venv-tngh\Scripts\python.exe"
"%PY%" -B -X utf8 probe_panel.py %*
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
