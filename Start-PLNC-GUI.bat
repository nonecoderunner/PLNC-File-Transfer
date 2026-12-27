@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 "%~dp0plnc_gui.py"
) else (
    python "%~dp0plnc_gui.py"
)
if errorlevel 1 (
    echo.
    echo PLNC could not start. Install Python 3 with Tcl/Tk support.
    pause
)
endlocal
