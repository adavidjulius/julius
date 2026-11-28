<#
.SYNOPSIS
    Start Julius Next-Gen TUI on Windows

.DESCRIPTION
    Launches the minimalist Julius TUI directly in Windows Terminal or PowerShell.
#>

$ScriptDir = $PSScriptRoot
if (-not $ScriptDir -and $MyInvocation.MyCommand.Definition) {
    $ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
}
if (-not $ScriptDir) {
    $ScriptDir = (Get-Location).Path
}
$VenvPy = Join-Path $ScriptDir ".venv\Scripts\python.exe"

if (Test-Path $VenvPy) {
    $PythonBin = $VenvPy
} elseif ($env:VIRTUAL_ENV -and (Test-Path "$env:VIRTUAL_ENV\Scripts\python.exe")) {
    $PythonBin = "$env:VIRTUAL_ENV\Scripts\python.exe"
} else {
    $PythonBin = "python.exe"
}

[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:JULIUS_REPO_ROOT = $ScriptDir
$env:JULIUS_PYTHON_EXE = $PythonBin
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUNBUFFERED = "1"

$RunScript = Join-Path $ScriptDir "run_agent.py"
& $PythonBin $RunScript @args
exit $LASTEXITCODE
