@echo off
powershell -NoProfile -Command "Start-Process -FilePath 'cmd.exe' -ArgumentList '/k \"cd /d %~dp0 && python app.py\"' -Verb RunAs"
