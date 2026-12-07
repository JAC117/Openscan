@echo off
title Openscan Launcher
cd /d "%~dp0"

where py >nul 2>&1
if %errorlevel%==0 (
    py -3 openscan.py %*
) else (
    python openscan.py %*
)

if %errorlevel% neq 0 (
    echo.
    echo [Openscan] Exited with error code %errorlevel%.
    pause
)
