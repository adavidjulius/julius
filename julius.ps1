<#
.SYNOPSIS
    Julius CLI PowerShell Runner

.DESCRIPTION
    Launches Julius CLI/TUI on native Windows using the virtual environment.
#>

$ScriptDir = $PSScriptRoot
if (-not $ScriptDir -and $MyInvocation.MyCommand.Definition) {
    $ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
}
if (-not $ScriptDir) {
    $ScriptDir = (Get-Location).Path
}

$VenvPy = Join-Path $ScriptDir ".venv\Scripts\python.exe"
$VenvCfg = Join-Path $ScriptDir ".venv\pyvenv.cfg"

if ((Test-Path $VenvPy) -and (Test-Path $VenvCfg)) {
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
$IsolatedNodeDir = Join-Path $HOME ".julius\runtime\node"
if (Test-Path (Join-Path $IsolatedNodeDir "node.exe")) {
    $env:PATH = "$IsolatedNodeDir$([System.IO.Path]::PathSeparator)$($env:PATH)"
}

$RunScript = Join-Path $ScriptDir "run_agent.py"
& $PythonBin $RunScript @args
exit $LASTEXITCODE
