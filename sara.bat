@echo off
cd /d "%~dp0"
set PYW_EXE=C:\Users\hogri\AppData\Local\Python\pythoncore-3.12-64\pythonw.exe
if exist "%PYW_EXE%" (
  start "" "%PYW_EXE%" "%~dp0scripts\sara_launcher.pyw"
) else (
  start "" pythonw.exe "%~dp0scripts\sara_launcher.pyw"
)
exit /b 0
