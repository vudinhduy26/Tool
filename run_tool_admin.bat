@echo off
powershell -NoProfile -Command "Start-Process -FilePath 'pythonw' -ArgumentList '\"%~dp0app.py\"' -WorkingDirectory '%~dp0' -Verb RunAs"
