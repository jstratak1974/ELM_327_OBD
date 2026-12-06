@echo off
setlocal
cd /d "%~dp0"
call install.bat
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m pip install "pyinstaller>=6,<7"
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m unittest -v test_obd
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed --name ELM327_Diagnostic_Studio --hidden-import serial.tools.list_ports --hidden-import serial.tools.list_ports_windows app.py
if errorlevel 1 goto fail
echo Built: %CD%\dist\ELM327_Diagnostic_Studio.exe
pause
exit /b 0
:fail
echo Build failed. Review the error messages above.
pause
exit /b 1
