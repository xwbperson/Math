@echo off
setlocal
cd /d "%~dp0"
where pyw >nul 2>&1
if %errorlevel%==0 (
    start "" pyw -3 -B "%~dp0cube_search.py"
    exit /b
)
where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw -B "%~dp0cube_search.py"
    exit /b
)
echo Python 3 with tkinter was not found. Install Python 3 and retry.
pause
