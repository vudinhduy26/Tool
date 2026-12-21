@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
powershell.exe -NoProfile -Command "try { & ([scriptblock]::Create(([IO.File]::ReadAllText((Join-Path $pwd 'CaiDat.bat')) -split '# POWERSHELL_START',3)[2])) } catch { Write-Host $_ -ForegroundColor Red; exit 1 }"
if errorlevel 1 (
    echo Cai dat that bai. Xem loi phia tren.
    pause
    exit /b 1
)
pause
exit /b 0
# POWERSHELL_START
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$venv = '.\.venv-tngh'
$python = "$venv\Scripts\python.exe"

function Test-Python($exe, $minor) {
    if (!$exe -or !(Test-Path -LiteralPath $exe -PathType Leaf)) { return $false }
    try {
        & $exe -I -c "import sys,struct,tkinter,pip,venv,ensurepip; sys.exit(0 if sys.version_info[:2]==(3,$minor) and struct.calcsize('P')==8 and tkinter.Tcl() else 1)" 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Find-Python {
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    foreach ($minor in 12,11) {
        $paths = @()
        foreach ($root in 'HKCU:', 'HKLM:') {
            $key = "$root\Software\Python\PythonCore\3.$minor\InstallPath"
            if (Test-Path $key) { $paths += (Get-Item $key).GetValue('ExecutablePath') }
        }
        $paths += "$env:LOCALAPPDATA\Programs\Python\Python3$minor\python.exe"
        if ($launcher) {
            try {
                $paths += & $launcher.Source "-3.$minor-64" -I -c 'import sys;print(sys.executable)' 2>$null
            } catch {}
        }
        $paths += (Get-Command python.exe -All -ErrorAction SilentlyContinue | Where-Object Source -NotMatch '\\WindowsApps\\').Source
        foreach ($exe in ($paths | Select-Object -Unique)) {
            if (Test-Python $exe $minor) { return $exe }
        }
    }
}

function Get-Installer($file) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -UseBasicParsing -Uri 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' -OutFile $file
    # SHA256 of the Authenticode-verified Python Software Foundation release.
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne '67B5635E80EA51072B87941312D00EC8927C4DB9BA18938F7AD2D27B328B95FB') {
        throw 'Sai SHA-256 của bộ cài Python. Đã hủy.'
    }
}

function Install-Python {
    if (Test-Path 'HKCU:\Software\Python\PythonCore\3.12') {
        throw 'Python 3.12 hiện có thiếu Tk/pip hoặc bị hỏng. Hãy sửa bằng Modify/Repair rồi chạy lại.'
    }
    Write-Host 'Đang tải và xác minh Python 3.12.10 x64...'
    $file = Join-Path $env:TEMP ("python-" + [guid]::NewGuid() + ".exe")
    try {
        Get-Installer $file
        $options = '/quiet InstallAllUsers=0 PrependPath=0 AppendPath=0 Include_launcher=0 AssociateFiles=0 Shortcuts=0 Include_test=0 Include_tcltk=1 Include_pip=1'
        $proc = Start-Process -FilePath $file -ArgumentList $options -Wait -PassThru
        if ($proc.ExitCode -eq 3010) { throw 'Hãy khởi động lại Windows rồi chạy lại CaiDat.bat.' }
        if ($proc.ExitCode) { throw "Cài Python thất bại, mã $($proc.ExitCode)." }
    } finally { Remove-Item -LiteralPath $file -ErrorAction SilentlyContinue }
}

function Run-Checked($message, [string[]]$parameters) {
    & $python -X utf8 @parameters
    if ($LASTEXITCODE -ne 0) { throw $message }
}

if (![Environment]::Is64BitOperatingSystem -or [Environment]::OSVersion.Version.Build -lt 19041) { throw 'WGC cần Windows 10 x64 build 19041 trở lên hoặc Windows 11 x64.' }
foreach ($file in 'app.py','requirements.txt','requirements-hook.txt','requirements-wgc.txt','weapon_skills.json','ChayTool.bat','templates/bag_title.png','templates/shop_title.png','templates/forge_title.png') {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Thiếu $file. Hãy giải nén đầy đủ thư mục tool." }
}
Write-Host 'Đang kiểm tra Python x64 và Tk...'
if (Test-Path $venv) {
    if (!(Test-Path "$venv\pyvenv.cfg") -or !((Test-Python $python 12) -or (Test-Python $python 11))) {
        throw 'Môi trường cũ không dùng được. Đổi tên .venv-tngh để sao lưu rồi chạy lại.'
    }
} else {
    $base = Find-Python
    if (!$base) { Install-Python; $base = Find-Python }
    if (!$base) { throw 'Không tìm thấy Python x64 có Tk và pip sau khi cài.' }
    Write-Host "Tạo môi trường riêng từ $base"
    & $base -I -m venv $venv
    if ($LASTEXITCODE) { throw 'Không tạo được .venv-tngh. Kiểm tra quyền ghi và độ dài đường dẫn.' }
}
if (!(Test-Path "$venv\Scripts\pythonw.exe")) { throw 'Thiếu pythonw.exe trong môi trường riêng.' }
Run-Checked 'Môi trường không cô lập.' @('-I','-c','import sys;sys.exit(sys.prefix == sys.base_prefix)')
Run-Checked 'Không cài đủ thư viện. Kiểm tra Internet, dung lượng và lỗi pip ở trên.' @('-I','-m','pip','--isolated','install','--disable-pip-version-check','--prefer-binary','-r','requirements.txt','-r','requirements-hook.txt','-r','requirements-wgc.txt')
Run-Checked 'Thư viện bị xung đột.' @('-I','-m','pip','check')
Write-Host 'Kiểm tra ba tab, Frida, WGC và tải mô hình OCR...'
$check = @"
import sys
sys.path.insert(0, '.')
import app, cv2, frida, onnxruntime, win32ui, win32event
from winrt.runtime import ApartmentType, init_apartment, uninit_apartment
from winrt.windows.foundation import AsyncStatus
from winrt.windows.graphics.capture import Direct3D11CaptureFramePool, GraphicsCaptureSession
from winrt.windows.graphics.capture.interop import create_for_window
from winrt.windows.graphics.directx import DirectXPixelFormat
from winrt.windows.graphics.directx.direct3d11.interop import create_direct3d11_device
from winrt.windows.graphics.imaging import SoftwareBitmap
from winrt.windows.storage.streams import Buffer
from PIL import Image
for name in ('bag','shop','forge'):
    with Image.open('templates/'+name+'_title.png') as image:
        image.verify()
if not app.weapon_skill_catalog():
    raise ValueError('weapon_skills.json')
import numpy as np
ocr = app.VietnameseOCREngine()
ocr.ensure_loaded()
sample = np.full((80, 320, 3), 255, dtype=np.uint8)
cv2.putText(sample, 'TNGH 123', (15,55), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0,0,0), 3)
ocr._engine(sample, use_det=True, use_cls=False, use_rec=False)
ocr._engine.recognize_txt([sample])
"@
Run-Checked 'Kiểm tra thất bại. Kiểm tra mạng tải OCR và Microsoft Visual C++ Redistributable x64 nếu lỗi DLL.' @('-I','-c',$check)
Write-Host 'Cài đặt thành công. Nháy đúp ChayTool.bat để mở tool.' -ForegroundColor Green
