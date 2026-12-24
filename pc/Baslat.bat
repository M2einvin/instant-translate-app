@echo off
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0anlik_ceviri.py"
) else (
    start "" pyw "%~dp0anlik_ceviri.py"
)
