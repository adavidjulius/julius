@echo off
REM Julius CLI Windows CMD Launcher
setlocal

set "SCRIPT_DIR=%~dp0"
set "JULIUS_REPO_ROOT=%SCRIPT_DIR%"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
if exist "%USERPROFILE%\.julius\runtime\node\node.exe" (
    set "PATH=%USERPROFILE%\.julius\runtime\node;%USERPROFILE%\.julius\runtime\bin;%PATH%"
)
if exist "%SCRIPT_DIR%.venv\Scripts\python.exe" (
    if exist "%SCRIPT_DIR%.venv\pyvenv.cfg" (
        set "PYTHON_BIN=%SCRIPT_DIR%.venv\Scripts\python.exe"
    ) else (
        set "PYTHON_BIN=python"
    )
) else if defined VIRTUAL_ENV (
    if exist "%VIRTUAL_ENV%\Scripts\python.exe" (
        set "PYTHON_BIN=%VIRTUAL_ENV%\Scripts\python.exe"
    ) else (
        set "PYTHON_BIN=python"
    )
) else (
    set "PYTHON_BIN=python"
)

set "JULIUS_PYTHON_EXE=%PYTHON_BIN%"
"%PYTHON_BIN%" "%SCRIPT_DIR%run_agent.py" %*
exit /b %ERRORLEVEL%
