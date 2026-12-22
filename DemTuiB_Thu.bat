@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
rem BAN THU CHI DOC: xem bo dem 'Dung X/130' bang Frida. KHONG re chuot, KHONG bam, KHONG mua/huy.
net session >nul 2>&1 || (powershell.exe -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs" & exit /b)
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
set "PY=python"
if exist "%~dp0..\auto_tay_luyen\.venv-tngh\Scripts\python.exe" set "PY=%~dp0..\auto_tay_luyen\.venv-tngh\Scripts\python.exe"
"%PY%" dem_tui_b_thu.py %*
echo.
pause
