@echo off
chcp 65001 >nul
title GalVault Local Agent
cd /d "%~dp0"
echo Starting GalVault Local Agent...
python "%~dp0agent.py"
if errorlevel 1 (
    echo.
    echo [ERROR] GalVault Local Agent exited unexpectedly.
    pause
)
