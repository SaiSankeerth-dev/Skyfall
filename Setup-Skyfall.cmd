@echo off
setlocal
title Skyfall Setup
echo Starting Skyfall one-click Windows setup...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
echo.
pause
