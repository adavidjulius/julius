@echo off
:: Julius Agent — Windows Quick Installer (double-click or run from CMD)
:: Automatically bypasses PowerShell execution policy restrictions.
:: Usage: setup.bat [/NoBrowser] [/NoVerify] [/SkipWizard] [-NoBrowser] [-PythonPath ...]
setlocal

set "SCRIPT_DIR=%~dp0"
set "PS1=%SCRIPT_DIR%install.ps1"

:: Build PowerShell argument list by forwarding flags safely without delayed expansion mangling '!'
set "PS_ARGS=-NoProfile -ExecutionPolicy Bypass -File "%PS1%""

:parse
if "%~1"=="" goto run_ps
if /I "%~1"=="/NoBrowser"  ( set "PS_ARGS=%PS_ARGS% -NoBrowser"  & shift & goto parse )
if /I "%~1"=="-NoBrowser"  ( set "PS_ARGS=%PS_ARGS% -NoBrowser"  & shift & goto parse )
if /I "%~1"=="/NoVerify"   ( set "PS_ARGS=%PS_ARGS% -NoVerify"   & shift & goto parse )
if /I "%~1"=="-NoVerify"   ( set "PS_ARGS=%PS_ARGS% -NoVerify"   & shift & goto parse )
if /I "%~1"=="/SkipWizard" ( set "PS_ARGS=%PS_ARGS% -SkipWizard" & shift & goto parse )
if /I "%~1"=="-SkipWizard" ( set "PS_ARGS=%PS_ARGS% -SkipWizard" & shift & goto parse )
set "PS_ARGS=%PS_ARGS% %1"
shift
goto parse

:run_ps
:: Prefer pwsh (PowerShell 7+), fall back to Windows PowerShell 5.1
where pwsh >nul 2>&1
if %ERRORLEVEL%==0 (
    set "PS_EXE=pwsh"
) else (
    set "PS_EXE=powershell.exe"
)

echo [Julius] Launching installer with execution policy bypass...
echo [Julius] Running: %PS_EXE% %PS_ARGS%
echo.

%PS_EXE% %PS_ARGS%
set "EXIT_CODE=%ERRORLEVEL%"

if %EXIT_CODE%==0 (
    echo.
    echo [Julius] Installation finished successfully!
) else (
    echo.
    echo [Julius] Installation exited with code %EXIT_CODE%.
    echo          Check the output above for details.
    echo %CMDCMDLINE% | find /I "/c" >nul 2>&1 && pause
)

endlocal & exit /b %EXIT_CODE%
