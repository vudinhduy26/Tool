@echo off
rem Chi doc: khong bam, khong go phim vao game. Ket qua la mot file KetQua-Sandbox-....txt nam canh file nay.
if not exist "%~dp0TNGH-Tool.exe" (
    echo Khong thay TNGH-Tool.exe. Hay giai nen ca goi ZIP ra mot thu muc roi bam dup lai file nay.
    pause
    exit /b 1
)
start "" "%~dp0TNGH-Tool.exe" --kiem-tra-sandbox
