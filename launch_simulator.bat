@echo off
title Openscan Standalone ECU Simulator
cd /d "%~dp0"

where py >nul 2>&1
if %errorlevel%==0 (
    py -3 openscan_sim.py %*
) else (
    python openscan_sim.py %*
)

if %errorlevel% neq 0 (
    echo.
    echo [Simulator] Exited with error code %errorlevel%.
    pause
)
