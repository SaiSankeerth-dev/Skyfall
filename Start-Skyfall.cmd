@echo off
setlocal
set "ROOT=%~dp0"
set "PY="
for %%P in (
    "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
) do (
    if not defined PY if exist %%P set "PY=%%~P"
)
if not defined PY set "PY=python"
"%PY%" "%ROOT%skyfall\main.py" %*
