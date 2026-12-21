# Dung lai ban EXE onedir co Frida: .\build_exe.ps1
# Them -Setup de tao Setup.exe (khong can Admin) bang Inno Setup: .\build_exe.ps1 -Setup -Compiler 'C:\...\ISCC.exe'
param([switch]$Setup, [string]$Compiler = 'ISCC.exe')
# Khong dung ErrorActionPreference=Stop: PowerShell 5.1 coi stderr cua pip/PyInstaller la loi. Kiem tra bang LASTEXITCODE.
Set-Location $PSScriptRoot -ErrorAction Stop
$venv = '.venv-exe'
if (!(Test-Path "$venv\Scripts\python.exe")) {
    & py.exe -3.12-64 -m venv $venv
    if ($LASTEXITCODE) { throw 'Khong tao duoc venv Python 3.12 x64' }
}
& "$venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r exe\requirements.lock
if ($LASTEXITCODE) { throw 'pip install that bai' }
& "$venv\Scripts\python.exe" -I exe\build.py
if ($LASTEXITCODE) { throw 'Build that bai' }
if ($Setup) {
    $sha = (git rev-parse --short HEAD)
    & $Compiler /Q "/DAppSha=$sha" exe\setup.iss
    if ($LASTEXITCODE) { throw 'Inno Setup that bai' }
}
Get-ChildItem .build-exe\*.zip, .build-exe\*.exe -ErrorAction SilentlyContinue | Select-Object Name, Length
