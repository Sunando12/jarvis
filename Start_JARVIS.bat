@echo off
title J.A.R.V.I.S. Assistant
cd /d "%~dp0"
echo ==================================================
echo   Starting J.A.R.V.I.S. Interactive Assistant...
echo ==================================================
python main.py
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo J.A.R.V.I.S. exited with error code %ERRORLEVEL%.
    pause
)
