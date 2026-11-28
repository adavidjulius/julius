<#
.SYNOPSIS
    Julius Agent — Native Windows PowerShell Installer

.DESCRIPTION
    Zero-prerequisite cross-platform installer for Windows.
    Sets up the local Python virtual environment, installs core dependencies,
    compiles the TypeScript React Ink TUI, provisions Playwright browsers,
    and verifies the setup.

.PARAMETER NoVerify
    Skip post-install environment verification.

.PARAMETER NoBrowser
    Skip Playwright Chromium browser provisioning.

.PARAMETER SkipWizard
    Skip interactive AI provider setup wizard.

.PARAMETER PythonPath
    Specify custom Python executable path.

.PARAMETER InstallDir
    Target installation directory (default: ~/.julius/app).

.EXAMPLE
    .\install.ps1
    .\install.ps1 -NoBrowser
    powershell -ExecutionPolicy Bypass -File install.ps1
#>

#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$NoVerify,
    [switch]$NoBrowser,
    [switch]$SkipWizard,
    [string]$PythonPath = "",
    [string]$InstallDir = ""
)

# ── Self-elevate past restrictive execution policy ────────────────────────────
# When the process-level execution policy blocks .ps1 files, automatically
# relaunch THIS script with -ExecutionPolicy Bypass and exit so the user
# never has to type a long command themselves.
if (-not $env:JULIUS_BYPASSED) {
    $currentPolicy = Get-ExecutionPolicy
    if ($currentPolicy -eq 'Restricted' -or $currentPolicy -eq 'AllSigned') {
        $env:JULIUS_BYPASSED = '1'
        $scriptPath = $MyInvocation.MyCommand.Definition
        # Rebuild the original argument list from bound parameters
        $forwardArgs = [System.Collections.Generic.List[string]]@(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$scriptPath`""
        )
        if ($NoVerify)   { $forwardArgs.Add('-NoVerify') }
        if ($NoBrowser)  { $forwardArgs.Add('-NoBrowser') }
        if ($SkipWizard) { $forwardArgs.Add('-SkipWizard') }
        if ($PythonPath) { $forwardArgs.Add('-PythonPath'); $forwardArgs.Add("`"$PythonPath`"") }
        if ($InstallDir) { $forwardArgs.Add('-InstallDir'); $forwardArgs.Add("`"$InstallDir`"") }
        # Prefer pwsh (PowerShell 7+), fall back to Windows PowerShell 5.1
        $psExe = if (Get-Command pwsh -ErrorAction SilentlyContinue) { 'pwsh' } else { 'powershell.exe' }
        $proc = Start-Process -FilePath $psExe -ArgumentList $forwardArgs -NoNewWindow -Wait -PassThru
        exit $proc.ExitCode
    }
}

$ErrorActionPreference = "Stop"

$RepoUrl = if ($env:JULIUS_REPO_URL) { $env:JULIUS_REPO_URL } else { "https://github.com/adavidjulius/julius" }

$ScriptDir = $PSScriptRoot
if (-not $ScriptDir -and $MyInvocation.MyCommand.Definition) {
    $ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
}

# Determine target workspace directory
$TargetDir = ""
if ($ScriptDir -and (Test-Path (Join-Path $ScriptDir "run_agent.py"))) {
    $TargetDir = $ScriptDir
} elseif ($InstallDir) {
    $TargetDir = $InstallDir
} elseif ($env:JULIUS_HOME) {
    $TargetDir = $env:JULIUS_HOME
} else {
    $TargetDir = Join-Path $HOME ".julius\app"
}

if (-not (Test-Path $TargetDir)) {
    New-Item -ItemType Directory -Path $TargetDir -Force | Out-Null
}
Set-Location $TargetDir

function Write-Step($num, $total, $title) {
    Write-Host "`n[$num/$total] $title" -ForegroundColor Cyan
}

function Write-Ok($msg) {
    Write-Host "  [OK] $msg" -ForegroundColor Green
}

function Write-Info($msg) {
    Write-Host "  -> $msg" -ForegroundColor Gray
}

function Write-Warn($msg) {
    Write-Host "  [!] $msg" -ForegroundColor Yellow
}

function Write-Err($msg) {
    Write-Host "  [X] $msg" -ForegroundColor Red
}

function Print-Banner {
    $esc = [char]27
    $brand = "$esc[1;38;2;200;184;150m"
    $dim = "$esc[2m"
    $reset = "$esc[0m"

    Write-Host @"
$brand
  ╔═════╗ ╔╗   ╔╗ ╔╗      ╔═════╗ ╔╗   ╔╗ ╔═════╗
  ╚══╗  ║ ║║   ║║ ║║      ╚═╗ ╔═╝ ║║   ║║ ║ ╔═══╝
     ║  ║ ║║   ║║ ║║        ║ ║   ║║   ║║ ║ ╚═══╗
     ║  ║ ║║   ║║ ║║        ║ ║   ║║   ║║ ╚═══╗ ║
  ╔══╝  ║ ║╚═══╝║ ║╚════╗ ╔═╝ ╚═╗ ║╚═══╝║ ╔═══╝ ║
  ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝
$reset$brand
  Autonomous AI Copilot — Native Windows Installer
$reset
"@
}

Print-Banner

$TotalSteps = 6

# ── 0. Acquire Repository If Missing ─────────────────────────────────────────
if (-not (Test-Path (Join-Path $TargetDir "run_agent.py"))) {
    Write-Info "Repository files not found in $TargetDir. Fetching from $RepoUrl..."
    $Token = if ($env:GITHUB_TOKEN) { $env:GITHUB_TOKEN } elseif ($env:GH_TOKEN) { $env:GH_TOKEN } else { "" }
    $Cloned = $false
    $HasGit = $null -ne (Get-Command git -ErrorAction SilentlyContinue)

    if ($HasGit) {
        function Invoke-GitQuiet {
            param([string[]]$GitArgs)
            $prevPref = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            try {
                & git @GitArgs 2>$null
                return ($LASTEXITCODE -eq 0)
            } finally {
                $ErrorActionPreference = $prevPref
            }
        }

        if ($Token) {
            Write-Info "Cloning via GitHub token..."
            $CloneUrl = "https://${Token}@github.com/adavidjulius/julius.git"
            if (Invoke-GitQuiet @("clone", "--depth", "1", $CloneUrl, $TargetDir)) {
                $Cloned = $true
                Invoke-GitQuiet @("-C", $TargetDir, "remote", "set-url", "origin", "https://github.com/adavidjulius/julius.git") | Out-Null
            }
        } else {
            if (Invoke-GitQuiet @("clone", "--depth", "1", $RepoUrl, $TargetDir)) {
                $Cloned = $true
            } else {
                if ([Environment]::UserInteractive) {
                    Write-Warn "Repository requires authentication."
                    $PromptedToken = Read-Host "Enter GitHub Personal Access Token (or press Enter for SSH fallback)"
                    if ($PromptedToken) {
                        $CloneUrl = "https://${PromptedToken}@github.com/adavidjulius/julius.git"
                        if (Invoke-GitQuiet @("clone", "--depth", "1", $CloneUrl, $TargetDir)) {
                            $Cloned = $true
                            Invoke-GitQuiet @("-C", $TargetDir, "remote", "set-url", "origin", "https://github.com/adavidjulius/julius.git") | Out-Null
                        }
                    } else {
                        Write-Info "Attempting SSH clone..."
                        if (Invoke-GitQuiet @("clone", "--depth", "1", "git@github.com:adavidjulius/julius.git", $TargetDir)) {
                            $Cloned = $true
                        }
                    }
                }
            }
        }
    }

    if (-not $Cloned -and (-not (Test-Path (Join-Path $TargetDir "run_agent.py")))) {
        Write-Info "Attempting archive download..."
        $TempBase = [System.IO.Path]::GetTempPath()
        $ZipPath = Join-Path $TempBase "julius-main.zip"
        try {
            if ($Token) {
                $Headers = @{
                    Authorization = "Bearer $Token"
                    Accept = "application/vnd.github+json"
                }
                Invoke-RestMethod -Uri "https://api.github.com/repos/adavidjulius/julius/zipball/main" -Headers $Headers -OutFile $ZipPath
            } else {
                Invoke-RestMethod -Uri "https://github.com/adavidjulius/julius/archive/refs/heads/main.zip" -OutFile $ZipPath
            }
            $ExtractDir = Join-Path $TempBase "julius-extracted"
            if (Test-Path $ExtractDir) {
                Remove-Item $ExtractDir -Recurse -Force -ErrorAction SilentlyContinue
            }
            Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force
            $ExtractedSub = Get-ChildItem $ExtractDir | Select-Object -First 1
            Copy-Item -Path (Join-Path $ExtractedSub.FullName "*") -Destination $TargetDir -Recurse -Force
            Remove-Item $ZipPath -Force -ErrorAction SilentlyContinue
            Remove-Item $ExtractDir -Recurse -Force -ErrorAction SilentlyContinue
        } catch {
            Write-Err "Failed to download repository archive: $_"
        }
    }

    if (-not (Test-Path (Join-Path $TargetDir "run_agent.py"))) {
        Write-Err "Could not acquire Julius repository. Set GITHUB_TOKEN or check network/access."
        exit 1
    }
}

# ── 1. Locate Python 3.10+ ──────────────────────────────────────────────────
Write-Step 1 $TotalSteps "Checking Python environment"

$ResolvedPython = ""
$ResolvedCmd = ""
$ResolvedArgs = @()

$ExplicitPy = $null
if ($PythonPath) {
    if (Test-Path $PythonPath) {
        $ExplicitPy = $PythonPath
    } else {
        $cmdObj = Get-Command $PythonPath -ErrorAction SilentlyContinue
        if ($cmdObj) { $ExplicitPy = $cmdObj.Source }
    }
}

if ($ExplicitPy) {
    $ResolvedPython = $ExplicitPy
    $ResolvedCmd = $ExplicitPy
} else {
    $CandidateSpecs = @(
        @{ Display = "py.exe -3.13"; Cmd = "py.exe"; Args = @("-3.13") },
        @{ Display = "py.exe -3.12"; Cmd = "py.exe"; Args = @("-3.12") },
        @{ Display = "py.exe -3.11"; Cmd = "py.exe"; Args = @("-3.11") },
        @{ Display = "py.exe -3.10"; Cmd = "py.exe"; Args = @("-3.10") },
        @{ Display = "py.exe -3";    Cmd = "py.exe"; Args = @("-3") },
        @{ Display = "python.exe";   Cmd = "python.exe"; Args = @() },
        @{ Display = "python3.exe";  Cmd = "python3.exe"; Args = @() },
        @{ Display = "python3";      Cmd = "python3"; Args = @() }
    )

    foreach ($spec in $CandidateSpecs) {
        try {
            $cmd = $spec.Cmd
            $cmdArgs = $spec.Args
            $prevPref = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            $versionOutput = & $cmd @cmdArgs -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
            $ErrorActionPreference = $prevPref
            if ($LASTEXITCODE -eq 0 -and $versionOutput) {
                $ver = [version]$versionOutput.Trim()
                if ($ver.Major -eq 3 -and $ver.Minor -ge 10) {
                    $ResolvedPython = $spec.Display
                    $ResolvedCmd = $cmd
                    $ResolvedArgs = $cmdArgs
                    break
                }
            }
        } catch {
            continue
        }
    }
}

if (-not $ResolvedPython) {
    Write-Err "Python 3.10 or higher not found."
    Write-Host "Please install Python from https://www.python.org/downloads/ or via winget:" -ForegroundColor Yellow
    Write-Host "  winget install Python.Python.3.12" -ForegroundColor White
    exit 1
}

Write-Ok "Found Python: $ResolvedPython"

# ── 2. Create Virtual Environment (.venv) ────────────────────────────────────
Write-Step 2 $TotalSteps "Configuring Python virtual environment (.venv)"

$VenvDir = Join-Path $TargetDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Info "Creating virtual environment at $VenvDir..."
    & $ResolvedCmd @ResolvedArgs -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) {
        Write-Err "Failed to create virtual environment."
        exit 1
    }
}
Write-Ok "Virtual environment ready at $VenvDir"

# ── 3. Upgrade pip, setuptools, wheel & Install Core Dependencies ─────────────
Write-Step 3 $TotalSteps "Installing core Python dependencies"
& $VenvPython -m pip install --upgrade pip setuptools wheel --quiet
if ($LASTEXITCODE -ne 0) {
    Write-Warn "pip/setuptools upgrade exited with code $LASTEXITCODE; continuing with existing pip."
}

$ReqFile = Join-Path $TargetDir "requirements-core.txt"
if (-not (Test-Path $ReqFile)) {
    $ReqFile = Join-Path $TargetDir "requirements.txt"
}

if (Test-Path $ReqFile) {
    & $VenvPython -m pip install -r $ReqFile
    if ($LASTEXITCODE -ne 0) {
        Write-Err "pip install failed."
        exit 1
    }
    Write-Ok "Python dependencies installed successfully"
} else {
    Write-Warn "No requirements file found, skipping."
}

# ── 4. Provision Node.js & Compile TypeScript React Ink TUI ──────────────────
Write-Step 4 $TotalSteps "Building TypeScript React Ink TUI"

$TuiDir = Join-Path $TargetDir "src\tui_ts"
if (Test-Path $TuiDir) {
    $NpmCmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if (-not $NpmCmd) {
        $NpmCmd = Get-Command npm -ErrorAction SilentlyContinue
    }
    if (-not $NpmCmd) {
        Write-Warn "npm not found in PATH. Please install Node.js 20+ to compile the TUI."
    } else {
        Write-Info "Installing npm dependencies in src/tui_ts..."
        Push-Location $TuiDir
        try {
            & $NpmCmd.Source install --no-audit --no-fund
            if ($LASTEXITCODE -ne 0) {
                Write-Warn "npm install exited with code $LASTEXITCODE."
            } else {
                Write-Info "Compiling React Ink TUI..."
                & $NpmCmd.Source run build
                if ($LASTEXITCODE -ne 0) {
                    Write-Warn "npm run build exited with code $LASTEXITCODE."
                }
            }
            if (Test-Path (Join-Path $TuiDir "dist\index.js")) {
                Write-Ok "TypeScript TUI compiled successfully (@julius/tui)"
            } else {
                Write-Warn "TUI compilation did not generate dist/index.js."
            }
        } finally {
            Pop-Location
        }
    }
}

# ── 5. Playwright Browser Provisioning ───────────────────────────────────────
Write-Step 5 $TotalSteps "Setting up Playwright browser engine"
if ($NoBrowser -or $env:JULIUS_SKIP_BROWSER -eq "1") {
    Write-Info "Skipping browser download (--NoBrowser specified)."
} else {
    Write-Info "Installing Chromium browser for web interactions..."
    & $VenvPython -m playwright install chromium
    if ($LASTEXITCODE -ne 0) {
        Write-Warn "Playwright browser installation exited with code $LASTEXITCODE."
    } else {
        Write-Ok "Chromium browser engine ready"
    }
}

# ── 6. Environment & Configuration Check ─────────────────────────────────────
Write-Step 6 $TotalSteps "Verifying installation"
$EnvFile = Join-Path $TargetDir ".env"
$EnvExample = Join-Path $TargetDir ".env.example"

if (-not (Test-Path $EnvFile) -and (Test-Path $EnvExample)) {
    Copy-Item $EnvExample $EnvFile
    Write-Ok "Created .env configuration from .env.example"
}

if (-not $NoVerify -and ($env:JULIUS_SKIP_VERIFY -ne "1")) {
    $VerifyCmd = "import src.agent_config; import src.web_agent; import src.providers.router; from src.platform_compat import get_platform_name; print('Platform:', get_platform_name())"
    & $VenvPython -c $VerifyCmd
    if ($LASTEXITCODE -eq 0) {
        Write-Ok "Core imports verified successfully"
    } else {
        Write-Warn "Core verification test failed."
    }
}

Write-Host "`nInstallation Complete!" -ForegroundColor Green
Write-Host "----------------------------------------------------" -ForegroundColor Gray
Write-Host "Launch Julius CLI / TUI:     .\julius.cmd  or  .\julius.ps1" -ForegroundColor White
Write-Host "----------------------------------------------------`n" -ForegroundColor Gray
