@echo off
setlocal
cd /d "%~dp0"
title Shardbox - Distributed File Storage
py -3 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 (
    py -3 run.py
    goto finish
)
python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 (
    python run.py
    goto finish
)
echo Python 3.10 or newer is required. Install Python from https://www.python.org/downloads/
echo Select Add Python to PATH during setup. Then run Start.bat again.
:finish
echo.
pause
