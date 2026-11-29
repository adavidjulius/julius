<#
.SYNOPSIS
    Julius Agent — Native Windows PowerShell Installer

.DESCRIPTION
    Zero-prerequisite cross-platform installer for Windows.
    Matches the macOS/Linux installer experience: provisions Python 3.10+/.venv,
    installs core dependencies, provisions Node.js 22 LTS if needed, compiles the
    TypeScript React Ink TUI, registers the global `julius` command, fonts, and
    User PATH, verifies core health, and launches the interactive setup wizard.

.PARAMETER NoVerify
    Skip post-install environment verification.

.PARAMETER NoBrowser
    Skip browser checks during automated / CI installs.

.PARAMETER SkipWizard
    Skip interactive AI provider setup wizard.

.PARAMETER PythonPath
    Specify custom Python executable path.

.PARAMETER InstallDir
    Target installation directory (default: ~/.julius/app).

.EXAMPLE
    .\install.ps1
    .\install.ps1 -SkipWizard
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

# Force UTF-8 I/O so box-drawing characters, Braille spinners, and ANSI colors render cleanly
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# ── Self-elevate past restrictive execution policy ────────────────────────────
if (-not $env:JULIUS_BYPASSED) {
    $currentPolicy = Get-ExecutionPolicy
    $scriptPath = $MyInvocation.MyCommand.Definition
    if (($currentPolicy -eq 'Restricted' -or $currentPolicy -eq 'AllSigned') -and $scriptPath -and (Test-Path $scriptPath)) {
        $env:JULIUS_BYPASSED = '1'
        $forwardArgs = [System.Collections.Generic.List[string]]@(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$scriptPath`""
        )
        if ($NoVerify)   { $forwardArgs.Add('-NoVerify') }
        if ($NoBrowser)  { $forwardArgs.Add('-NoBrowser') }
        if ($SkipWizard) { $forwardArgs.Add('-SkipWizard') }
        if ($PythonPath) { $forwardArgs.Add('-PythonPath'); $forwardArgs.Add("`"$PythonPath`"") }
        if ($InstallDir) { $forwardArgs.Add('-InstallDir'); $forwardArgs.Add("`"$InstallDir`"") }
        $psExe = if (Get-Command pwsh -ErrorAction SilentlyContinue) { 'pwsh' } else { 'powershell.exe' }
        $proc = Start-Process -FilePath $psExe -ArgumentList $forwardArgs -NoNewWindow -Wait -PassThru
        exit $proc.ExitCode
    }
}

$ErrorActionPreference = "Stop"

# ── Colors & Terminal Hygiene ─────────────────────────────────────────────────
$ESC = [char]27
$BELL = [char]7
$COLOR_RESET  = "$ESC[0m"
$COLOR_BOLD   = "$ESC[1m"
$COLOR_DIM    = "$ESC[2m"
$COLOR_RED    = "$ESC[31m"
$COLOR_GREEN  = "$ESC[32m"
$COLOR_YELLOW = "$ESC[33m"
$COLOR_CYAN   = "$ESC[36m"
$COLOR_JULIUS = "$ESC[38;2;200;184;150m" # Brand Gold #C8B896

$IsInteractiveOut = (-not [Console]::IsOutputRedirected)
$IsCI = (($env:CI -and $env:CI -ne "0" -and $env:CI -ne "false") -or $env:GITHUB_ACTIONS)

function Restore-ConsoleCursor {
    if ($IsInteractiveOut) {
        [Console]::Write("$ESC[?25h$ESC[0m$ESC]22;default$BELL")
    }
}

function Print-JuliusBanner {
    param([string]$Subtitle = "Autonomous AI Copilot — Installer")
    $cols = 80
    try {
        $w = $Host.UI.RawUI.WindowSize.Width
        if ($w -gt 0) { $cols = $w }
    } catch { }

    $out = "`n$COLOR_BOLD$COLOR_JULIUS"
    if ($cols -lt 52) {
        $out += "  ━━━  J U L I U S  ━━━`n"
    } else {
        $out += @"
  ╔═════╗ ╔╗   ╔╗ ╔╗      ╔═════╗ ╔╗   ╔╗ ╔═════╗
  ╚══╗  ║ ║║   ║║ ║║      ╚═╗ ╔═╝ ║║   ║║ ║ ╔═══╝
     ║  ║ ║║   ║║ ║║        ║ ║   ║║   ║║ ║ ╚═══╗
     ║  ║ ║║   ║║ ║║        ║ ║   ║║   ║║ ╚═══╗ ║
  ╔══╝  ║ ║╚═══╝║ ║╚════╗ ╔═╝ ╚═╗ ║╚═══╝║ ╔═══╝ ║
  ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝
"@
    }
    $out += $COLOR_RESET
    if ($Subtitle) {
        $out += "$COLOR_JULIUS  $Subtitle$COLOR_RESET`n`n"
    } else {
        $out += "`n"
    }
    [Console]::Write($out)
}

# ── Resolve Workspace & Acquire Repository If Missing ─────────────────────────
$RepoUrl = if ($env:JULIUS_REPO_URL) { $env:JULIUS_REPO_URL } else { "https://github.com/adavidjulius/julius" }

$ScriptDir = $PSScriptRoot
if (-not $ScriptDir -and $MyInvocation.MyCommand.Definition) {
    $ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
}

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

if (-not (Test-Path (Join-Path $TargetDir "run_agent.py"))) {
    [Console]::Write("  ${COLOR_DIM}Downloading Julius repository from $RepoUrl...${COLOR_RESET}`n")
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
            $CloneUrl = "https://${Token}@github.com/adavidjulius/julius.git"
            if (Invoke-GitQuiet @("clone", "--depth", "1", $CloneUrl, $TargetDir)) {
                $Cloned = $true
                Invoke-GitQuiet @("-C", $TargetDir, "remote", "set-url", "origin", "https://github.com/adavidjulius/julius.git") | Out-Null
            }
        } else {
            if (Invoke-GitQuiet @("clone", "--depth", "1", $RepoUrl, $TargetDir)) {
                $Cloned = $true
            } elseif ([Environment]::UserInteractive -and (-not [Console]::IsInputRedirected)) {
                [Console]::Write("${COLOR_YELLOW}[!] Private repository authentication required.${COLOR_RESET}`n")
                $PromptedToken = Read-Host "Enter GitHub Personal Access Token (or press Enter for SSH fallback)"
                if ($PromptedToken) {
                    $CloneUrl = "https://${PromptedToken}@github.com/adavidjulius/julius.git"
                    if (Invoke-GitQuiet @("clone", "--depth", "1", $CloneUrl, $TargetDir)) {
                        $Cloned = $true
                        Invoke-GitQuiet @("-C", $TargetDir, "remote", "set-url", "origin", "https://github.com/adavidjulius/julius.git") | Out-Null
                    }
                } else {
                    if (Invoke-GitQuiet @("clone", "--depth", "1", "git@github.com:adavidjulius/julius.git", $TargetDir)) {
                        $Cloned = $true
                    }
                }
            }
        }
    }

    if (-not $Cloned -and (-not (Test-Path (Join-Path $TargetDir "run_agent.py")))) {
        $TempBase = [System.IO.Path]::GetTempPath()
        $ZipPath = Join-Path $TempBase "julius-main.zip"
        try {
            if ($Token) {
                $Headers = @{ Authorization = "Bearer $Token"; Accept = "application/vnd.github+json" }
                Invoke-RestMethod -Uri "https://api.github.com/repos/adavidjulius/julius/zipball/main" -Headers $Headers -OutFile $ZipPath
            } else {
                Invoke-RestMethod -Uri "https://github.com/adavidjulius/julius/archive/refs/heads/main.zip" -OutFile $ZipPath
            }
            $ExtractDir = Join-Path $TempBase "julius-extracted"
            if (Test-Path $ExtractDir) { Remove-Item $ExtractDir -Recurse -Force -ErrorAction SilentlyContinue }
            Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force
            $ExtractedSub = Get-ChildItem $ExtractDir | Select-Object -First 1
            Copy-Item -Path (Join-Path $ExtractedSub.FullName "*") -Destination $TargetDir -Recurse -Force
            Remove-Item $ZipPath -Force -ErrorAction SilentlyContinue
            Remove-Item $ExtractDir -Recurse -Force -ErrorAction SilentlyContinue
        } catch {
            [Console]::Write("${COLOR_RED}[X] Failed to download repository archive: $_${COLOR_RESET}`n")
        }
    }

    if (-not (Test-Path (Join-Path $TargetDir "run_agent.py"))) {
        [Console]::Write("${COLOR_RED}[X] Could not acquire Julius repository. Set GITHUB_TOKEN or check network/access.${COLOR_RESET}`n")
        exit 1
    }
}

# Remove Windows Mark-of-the-Web (Zone.Identifier) from downloaded .ps1 launchers
Get-ChildItem -Path $TargetDir -Filter "*.ps1" -File -ErrorAction SilentlyContinue | ForEach-Object {
    Unblock-File -Path $_.FullName -ErrorAction SilentlyContinue
}

# ── Print Banner ──────────────────────────────────────────────────────────────
if ($IsInteractiveOut) {
    Print-JuliusBanner "Autonomous AI Copilot — Installer"
}

# ── Progress Bar Engine (Matches macOS / Linux install.sh) ────────────────────
$InstallLog = Join-Path $TargetDir ".install.log"
[System.IO.File]::WriteAllText($InstallLog, "", [System.Text.UTF8Encoding]::new($false))

$SPINNERS = @("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
$BAR_FILLED = "████████████████████████████████████████"
$BAR_EMPTY  = "░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░"
$BAR_WIDTH  = 28
$script:SpinCount = 0

function Render-ProgressBar {
    param(
        [int]$Pct,
        [string]$Desc,
        [int]$SpinIdx = 0
    )
    if (-not $IsInteractiveOut) { return }
    if ($Pct -gt 100) { $Pct = 100 }
    if ($Pct -lt 0) { $Pct = 0 }

    $filled = [int][Math]::Floor(($Pct * $BAR_WIDTH) / 100)
    $empty  = $BAR_WIDTH - $filled
    $spin   = $SPINNERS[$SpinIdx % $SPINNERS.Count]
    $fStr   = $BAR_FILLED.Substring(0, $filled)
    $eStr   = $BAR_EMPTY.Substring(0, $empty)
    $pctStr = "{0,3}" -f $Pct
    $descPad = $Desc.PadRight(42)

    [Console]::Write("`r  $COLOR_JULIUS$spin$COLOR_RESET [$COLOR_JULIUS$fStr$COLOR_DIM$eStr$COLOR_RESET] $COLOR_JULIUS$pctStr%$COLOR_RESET  $descPad$ESC[K")
}

# Shared synchronized state across step runspaces
$IsolatedRuntimeNode = Join-Path $HOME ".julius\runtime\node"
$IsolatedRuntimeBin  = Join-Path $HOME ".julius\runtime\bin"
foreach ($rtDir in @($IsolatedRuntimeNode, $IsolatedRuntimeBin)) {
    if (Test-Path $rtDir) {
        $procPaths = ($env:PATH -split ';') | ForEach-Object { $_.TrimEnd('\').ToLowerInvariant() }
        if ($procPaths -notcontains $rtDir.TrimEnd('\').ToLowerInvariant()) {
            $env:PATH = "$rtDir;$env:PATH"
        }
    }
}

$Ctx = [hashtable]::Synchronized(@{
    TargetDir           = $TargetDir
    VenvDir             = Join-Path $TargetDir ".venv"
    VenvPython          = Join-Path $TargetDir ".venv\Scripts\python.exe"
    TuiDir              = Join-Path $TargetDir "src\tui_ts"
    IsolatedRuntimeNode = $IsolatedRuntimeNode
    IsolatedRuntimeBin  = $IsolatedRuntimeBin
    InstallLog          = $InstallLog
    PythonPath          = $PythonPath
    NoVerify            = [bool]$NoVerify
    SkipVerifyEnv       = ($env:JULIUS_SKIP_VERIFY -eq "1")
    UvBin               = ""
    ResolvedCmd         = ""
    ResolvedArgs        = @()
    ActiveNode          = ""
    GlobalCmdPath       = Join-Path $HOME ".local\bin\julius.cmd"
    LocalAppData        = $env:LOCALAPPDATA
    HomeDir             = $HOME
    ProcessorArch       = $env:PROCESSOR_ARCHITECTURE
})

function Invoke-InstallStep {
    param(
        [int]$StartPct,
        [int]$EndPct,
        [string]$Desc,
        [int]$TimeoutSec,
        [scriptblock]$StepBody
    )

    $curPct = $StartPct
    $startTime = [DateTime]::UtcNow
    $timedOut = $false
    $failed = $false
    $failMsg = ""

    if ($IsInteractiveOut) {
        [Console]::Write("$ESC[?25l")
    } else {
        [Console]::Write("  -> $Desc`n")
    }

    $ps = [powershell]::Create()
    $wrapped = @"
`$ErrorActionPreference = 'Stop'
`$ctx = `$args[0]
try {
    & {
        $($StepBody.ToString())
    } *>> `$ctx.InstallLog
} catch {
    "ERROR: `$_" | Out-File -FilePath `$ctx.InstallLog -Append -Encoding utf8
    throw
}
"@
    [void]$ps.AddScript($wrapped).AddArgument($Ctx)
    $handle = $ps.BeginInvoke()

    while (-not $handle.IsCompleted) {
        $elapsed = ([DateTime]::UtcNow - $startTime).TotalSeconds
        if ($TimeoutSec -gt 0 -and $elapsed -ge $TimeoutSec) {
            $timedOut = $true
            try { $ps.Stop() } catch { }
            break
        }
        if ($curPct -lt ($EndPct - 1)) {
            $curPct++
        }
        $script:SpinCount++
        Render-ProgressBar -Pct $curPct -Desc $Desc -SpinIdx $script:SpinCount
        Start-Sleep -Milliseconds 60
    }

    try {
        [void]$ps.EndInvoke($handle)
        if ($ps.HadErrors -and $ps.Streams.Error.Count -gt 0) {
            $failed = $true
            $failMsg = $ps.Streams.Error[0].ToString()
        }
    } catch {
        $failed = $true
        $failMsg = $_.Exception.Message
    } finally {
        $ps.Dispose()
    }

    if ($timedOut -or $failed) {
        Restore-ConsoleCursor
        $statusLabel = if ($timedOut) { "timeout after ${TimeoutSec}s" } else { "error" }
        [Console]::Write("`n`n$COLOR_RED$COLOR_BOLD[X] Failed during step: $Desc ($statusLabel)$COLOR_RESET`n")
        if ($failMsg) {
            [Console]::Write("$COLOR_RED    $failMsg$COLOR_RESET`n")
        }
        [Console]::Write("${COLOR_YELLOW}Last 25 lines of installation log ($InstallLog):$COLOR_RESET`n")
        if (Test-Path $InstallLog) {
            Get-Content -Path $InstallLog -Tail 25 -ErrorAction SilentlyContinue | ForEach-Object {
                [Console]::Write("    $_`n")
            }
        }
        [Console]::Write("`n${COLOR_RED}Installer aborted. Please check errors above.$COLOR_RESET`n`n")
        exit 1
    }

    while ($curPct -lt $EndPct) {
        $curPct++
        $script:SpinCount++
        Render-ProgressBar -Pct $curPct -Desc $Desc -SpinIdx $script:SpinCount
        Start-Sleep -Milliseconds 12
    }
}

# ── Step Definitions (Parity with macOS / Linux install.sh) ───────────────────

$Step1_Python = {
    $resolvedPython = ""
    $resolvedCmd = ""
    $resolvedArgs = @()

    $explicitPy = $null
    if ($ctx.PythonPath) {
        if (Test-Path $ctx.PythonPath) {
            $explicitPy = $ctx.PythonPath
        } else {
            $cmdObj = Get-Command $ctx.PythonPath -ErrorAction SilentlyContinue
            if ($cmdObj) { $explicitPy = $cmdObj.Source }
        }
    }

    if ($explicitPy) {
        $resolvedPython = $explicitPy
        $resolvedCmd = $explicitPy
    } else {
        $candidateSpecs = @(
            @{ Display = "py.exe -3.13"; Cmd = "py.exe"; Args = @("-3.13") },
            @{ Display = "py.exe -3.12"; Cmd = "py.exe"; Args = @("-3.12") },
            @{ Display = "py.exe -3.11"; Cmd = "py.exe"; Args = @("-3.11") },
            @{ Display = "py.exe -3.10"; Cmd = "py.exe"; Args = @("-3.10") },
            @{ Display = "py.exe -3";    Cmd = "py.exe"; Args = @("-3") },
            @{ Display = "python.exe";   Cmd = "python.exe"; Args = @() },
            @{ Display = "python3.exe";  Cmd = "python3.exe"; Args = @() },
            @{ Display = "python3";      Cmd = "python3"; Args = @() }
        )
        foreach ($spec in $candidateSpecs) {
            try {
                $prevPref = $ErrorActionPreference
                $ErrorActionPreference = "Continue"
                $verOut = & $spec.Cmd @($spec.Args) -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
                $ErrorActionPreference = $prevPref
                if ($LASTEXITCODE -eq 0 -and $verOut) {
                    $ver = [version]$verOut.Trim()
                    if ($ver.Major -eq 3 -and $ver.Minor -ge 10) {
                        $resolvedPython = $spec.Display
                        $resolvedCmd = $spec.Cmd
                        $resolvedArgs = $spec.Args
                        break
                    }
                }
            } catch {
                continue
            }
        }
    }

    $uvCmd = Get-Command uv.exe -ErrorAction SilentlyContinue
    if (-not $uvCmd) { $uvCmd = Get-Command uv -ErrorAction SilentlyContinue }
    $uvBin = if ($uvCmd) { $uvCmd.Source } elseif (Test-Path (Join-Path $ctx.IsolatedRuntimeBin "uv.exe")) { Join-Path $ctx.IsolatedRuntimeBin "uv.exe" } else { "" }

    if (-not $resolvedPython -and -not $uvBin) {
        New-Item -ItemType Directory -Path $ctx.IsolatedRuntimeBin -Force | Out-Null
        $env:UV_INSTALL_DIR = $ctx.IsolatedRuntimeBin
        $env:UV_NO_MODIFY_PATH = "1"
        Invoke-RestMethod "https://astral.sh/uv/install.ps1" | Invoke-Expression
        if (Test-Path (Join-Path $ctx.IsolatedRuntimeBin "uv.exe")) {
            $uvBin = Join-Path $ctx.IsolatedRuntimeBin "uv.exe"
            $env:PATH = "$($ctx.IsolatedRuntimeBin);$env:PATH"
        }
    }

    if (-not $resolvedPython -and -not $uvBin) {
        throw "Python 3.10+ not found and automatic uv provisioning failed. Install Python 3.12 via: winget install Python.Python.3.12"
    }

    $ctx.UvBin = $uvBin
    $ctx.ResolvedCmd = $resolvedCmd
    $ctx.ResolvedArgs = $resolvedArgs

    $venvCfg = Join-Path $ctx.VenvDir "pyvenv.cfg"
    if ((Test-Path $ctx.VenvDir) -and ((-not (Test-Path $ctx.VenvPython)) -or (-not (Test-Path $venvCfg)))) {
        Write-Output "Detected incomplete virtual environment (missing pyvenv.cfg or python.exe); rebuilding..."
        try {
            $venvPrefix = $ctx.VenvDir.ToLowerInvariant()
            Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
                ($_.ExecutablePath -and $_.ExecutablePath.ToLowerInvariant().StartsWith($venvPrefix)) -or
                ($_.CommandLine -and $_.CommandLine.ToLowerInvariant().Contains($venvPrefix))
            } | ForEach-Object {
                Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
            }
            Start-Sleep -Milliseconds 300
        } catch { }
        Remove-Item -Path $ctx.VenvDir -Recurse -Force -ErrorAction SilentlyContinue
    }

    if ((-not (Test-Path $ctx.VenvPython)) -or (-not (Test-Path $venvCfg))) {
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        if ($uvBin -and -not $resolvedPython) {
            & $uvBin venv --seed --python 3.12 $ctx.VenvDir 2>&1
        } else {
            & $resolvedCmd @resolvedArgs -m venv $ctx.VenvDir 2>&1
        }
        $ec = $LASTEXITCODE
        $ErrorActionPreference = $prevPref
        if ($ec -ne 0 -or -not (Test-Path $ctx.VenvPython) -or -not (Test-Path $venvCfg)) {
            throw "Failed to create valid virtual environment (missing pyvenv.cfg) at $($ctx.VenvDir)."
        }
    }

    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $venvProbe = & $ctx.VenvPython -c "import sys; print(sys.prefix)" 2>&1
    $probeExit = $LASTEXITCODE
    $ErrorActionPreference = $prevPref
    if ($probeExit -ne 0) {
        throw "Virtual environment health check failed ($venvProbe)."
    }
    Write-Output "Python runtime ready: $($ctx.VenvPython)"
}

$Step2_Deps = {
    $reqFile = Join-Path $ctx.TargetDir "requirements-core.txt"
    if (-not (Test-Path $reqFile)) { $reqFile = Join-Path $ctx.TargetDir "requirements.txt" }
    if (-not (Test-Path $reqFile)) {
        Write-Output "No requirements file found, skipping."
        return
    }

    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    if ($ctx.UvBin) {
        & $ctx.UvBin pip install --python $ctx.VenvPython -r $reqFile 2>&1
        $ec = $LASTEXITCODE
    } else {
        & $ctx.VenvPython -m pip install --upgrade pip setuptools wheel --quiet 2>&1
        & $ctx.VenvPython -m pip install -r $reqFile 2>&1
        $ec = $LASTEXITCODE
    }
    $ErrorActionPreference = $prevPref
    if ($ec -ne 0) {
        throw "Python dependency installation failed with exit code $ec."
    }
}

$Step3_NodeTui = {
    function Test-Node20Plus([string]$nodeExe) {
        if (-not $nodeExe -or -not (Test-Path $nodeExe)) { return $false }
        try {
            $prevPref = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            $v = & $nodeExe -v 2>$null
            $ErrorActionPreference = $prevPref
            if ($v -match '^v(\d+)\.') { return ([int]$Matches[1] -ge 20) }
        } catch { }
        return $false
    }

    $activeNode = ""
    $isoNode = Join-Path $ctx.IsolatedRuntimeNode "node.exe"
    if (Test-Node20Plus $isoNode) {
        $activeNode = $isoNode
    } else {
        $sysNode = Get-Command node.exe -ErrorAction SilentlyContinue
        if (-not $sysNode) { $sysNode = Get-Command node -ErrorAction SilentlyContinue }
        if ($sysNode -and (Test-Node20Plus $sysNode.Source)) {
            $activeNode = $sysNode.Source
        }
    }

    if (-not $activeNode) {
        $winArch = if ($ctx.ProcessorArch -eq "ARM64") { "win-arm64" } else { "win-x64" }
        $nodeDist = "node-v22.14.0-$winArch"
        $nodeUrl = "https://nodejs.org/dist/v22.14.0/$nodeDist.zip"
        $nodeZip = Join-Path ([System.IO.Path]::GetTempPath()) "$nodeDist.zip"
        $nodeExt = Join-Path ([System.IO.Path]::GetTempPath()) "julius-node-extract"
        Invoke-RestMethod -Uri $nodeUrl -OutFile $nodeZip
        if (Test-Path $nodeExt) { Remove-Item $nodeExt -Recurse -Force -ErrorAction SilentlyContinue }
        Expand-Archive -Path $nodeZip -DestinationPath $nodeExt -Force
        New-Item -ItemType Directory -Path $ctx.IsolatedRuntimeNode -Force | Out-Null
        Copy-Item -Path (Join-Path $nodeExt "$nodeDist\*") -Destination $ctx.IsolatedRuntimeNode -Recurse -Force
        Remove-Item $nodeZip -Force -ErrorAction SilentlyContinue
        Remove-Item $nodeExt -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-Node20Plus $isoNode) { $activeNode = $isoNode }
    }

    if (-not $activeNode) {
        throw "Unable to provision Node.js 20+ for TypeScript TUI."
    }

    $ctx.ActiveNode = $activeNode
    $nodeDir = Split-Path -Parent $activeNode
    $procPaths = ($env:PATH -split ';') | ForEach-Object { $_.TrimEnd('\').ToLowerInvariant() }
    if ($procPaths -notcontains $nodeDir.TrimEnd('\').ToLowerInvariant()) {
        $env:PATH = "$nodeDir;$env:PATH"
    }

    if (Test-Path $ctx.TuiDir) {
        $npmExe = Join-Path $nodeDir "npm.cmd"
        if (-not (Test-Path $npmExe)) {
            $npmCmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
            if (-not $npmCmd) { $npmCmd = Get-Command npm -ErrorAction SilentlyContinue }
            if ($npmCmd) { $npmExe = $npmCmd.Source }
        }
        if (-not $npmExe -or -not (Test-Path $npmExe)) {
            throw "npm not found alongside Node.js ($nodeDir)."
        }

        Push-Location $ctx.TuiDir
        try {
            $prevPref = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            & $npmExe install --no-audit --no-fund 2>&1
            $ec1 = $LASTEXITCODE
            & $npmExe run build 2>&1
            $ec2 = $LASTEXITCODE
            $ErrorActionPreference = $prevPref
            if ($ec1 -ne 0 -or $ec2 -ne 0) {
                throw "TypeScript TUI build failed (npm install=$ec1, build=$ec2)."
            }
        } finally {
            Pop-Location
        }
    }

    if (-not (Test-Path (Join-Path $ctx.TuiDir "dist\index.js"))) {
        throw "TypeScript TUI compilation failed (src/tui_ts/dist/index.js not found)."
    }
}

$Step4_CommandsFontsPath = {
    $localBin = Join-Path $ctx.HomeDir ".local\bin"
    New-Item -ItemType Directory -Path $localBin -Force | Out-Null

    $launcherCmdTarget = Join-Path $ctx.TargetDir "julius.cmd"
    $globalCmdPath = Join-Path $localBin "julius.cmd"
    $globalCmdContent = "@echo off`r`ncall `"$launcherCmdTarget`" %*`r`nexit /b %ERRORLEVEL%`r`n"
    [System.IO.File]::WriteAllText($globalCmdPath, $globalCmdContent, [System.Text.Encoding]::ASCII)

    $launcherShTarget = (Join-Path $ctx.TargetDir "julius") -replace '\\', '/'
    $globalShPath = Join-Path $localBin "julius"
    $globalShContent = "#!/usr/bin/env bash`nexec `"$launcherShTarget`" `"`$@`"`n"
    [System.IO.File]::WriteAllText($globalShPath, $globalShContent, [System.Text.UTF8Encoding]::new($false))

    # Install Julius fonts (non-fatal)
    $fontSrc = Join-Path $ctx.TargetDir "assets\fonts"
    if (-not (Test-Path $fontSrc)) { $fontSrc = Join-Path $ctx.TargetDir "docs\fonts" }
    if (Test-Path $fontSrc) {
        try {
            $winUserFonts = Join-Path $ctx.LocalAppData "Microsoft\Windows\Fonts"
            New-Item -ItemType Directory -Path $winUserFonts -Force | Out-Null
            $fontReg = "HKCU:\Software\Microsoft\Windows NT\CurrentVersion\Fonts"
            if (-not (Test-Path $fontReg)) { New-Item -Path $fontReg -Force | Out-Null }
            Get-ChildItem -Path (Join-Path $fontSrc "*") -Include "Julius-*.ttf","Julius-*.otf" -File -ErrorAction SilentlyContinue | ForEach-Object {
                $dest = Join-Path $winUserFonts $_.Name
                Copy-Item $_.FullName $dest -Force
                New-ItemProperty -Path $fontReg -Name "$($_.BaseName) (TrueType)" -Value $dest -PropertyType String -Force | Out-Null
            }
        } catch {
            Write-Output "Font installation note: $_"
        }
    }

    # Idempotently persist PATH in Windows User environment
    $userPathRaw = [Environment]::GetEnvironmentVariable("Path", "User")
    $userEntries = @()
    if ($userPathRaw) {
        $userEntries = @($userPathRaw -split ';' | Where-Object { $_ -and $_.Trim() -ne "" })
    }

    $pathsToEnsure = @($localBin)
    if (Test-Path $ctx.IsolatedRuntimeNode) { $pathsToEnsure += $ctx.IsolatedRuntimeNode }
    if (Test-Path $ctx.IsolatedRuntimeBin)  { $pathsToEnsure += $ctx.IsolatedRuntimeBin }

    $changedUserPath = $false
    foreach ($dirToAdd in $pathsToEnsure) {
        $normTarget = $dirToAdd.TrimEnd('\').ToLowerInvariant()
        $existsInUser = $false
        foreach ($entry in $userEntries) {
            if ($entry.TrimEnd('\').ToLowerInvariant() -eq $normTarget) {
                $existsInUser = $true
                break
            }
        }
        if (-not $existsInUser) {
            $userEntries = @($dirToAdd) + $userEntries
            $changedUserPath = $true
        }
        $procEntries = ($env:PATH -split ';') | ForEach-Object { $_.TrimEnd('\').ToLowerInvariant() }
        if ($procEntries -notcontains $normTarget) {
            $env:PATH = "$dirToAdd;$env:PATH"
        }
    }

    if ($changedUserPath) {
        [Environment]::SetEnvironmentVariable("Path", ($userEntries -join ';'), "User")
    }
    Write-Output "Global launcher ready: $globalCmdPath"
}

$Step5_Verify = {
    if ($ctx.NoVerify -or $ctx.SkipVerifyEnv) { return }

    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $env:PYTHONPATH = $ctx.TargetDir
    & $ctx.VenvPython -c "import src.agent_config; import src.web_agent; import src.providers.router; from src.platform_compat import get_platform_name; print('Platform:', get_platform_name())" 2>&1
    $ec = $LASTEXITCODE
    $ErrorActionPreference = $prevPref
    if ($ec -ne 0) {
        throw "Core Python module verification failed."
    }

    if (-not (Test-Path (Join-Path $ctx.TuiDir "dist\index.js"))) {
        throw "Compiled TypeScript TUI missing at src/tui_ts/dist/index.js."
    }

    $resolved = Get-Command julius -ErrorAction SilentlyContinue
    if (-not $resolved) {
        throw "Global 'julius' command not found in PATH after registration."
    }
}

# ── Execute Deterministic Pipeline (Exact Parity With macOS/Linux) ───────────
try {
    Invoke-InstallStep 0  20  "Provisioning Python 3.12 runtime..."    180 $Step1_Python
    Invoke-InstallStep 20 55  "Installing core dependencies..."         600 $Step2_Deps
    Invoke-InstallStep 55 80  "Provisioning Node 22 & compiling TUI..." 600 $Step3_NodeTui
    Invoke-InstallStep 80 92  "Configuring CLI commands & fonts..."      60 $Step4_CommandsFontsPath
    Invoke-InstallStep 92 100 "Running core health verification..."      60 $Step5_Verify

    Render-ProgressBar -Pct 100 -Desc "Core installation complete" -SpinIdx $script:SpinCount
} finally {
    Restore-ConsoleCursor
}

if ($IsInteractiveOut) {
    [Console]::Write("`n`n")
}

# ── Direct Handoff Into Interactive Setup Wizard ──────────────────────────────
if ((-not $SkipWizard) -and (-not $IsCI) -and [Environment]::UserInteractive -and (-not [Console]::IsInputRedirected)) {
    $env:JULIUS_REPO_ROOT = $TargetDir
    $env:JULIUS_PYTHON_EXE = $Ctx.VenvPython
    $env:PYTHONIOENCODING = "utf-8"
    $env:PYTHONUNBUFFERED = "1"
    & $Ctx.VenvPython (Join-Path $TargetDir "run_agent.py") --setup --from-installer
    exit $LASTEXITCODE
}

[Console]::Write("${COLOR_GREEN}Installation Complete!${COLOR_RESET}`n")
[Console]::Write("  Launch Julius anywhere: ${COLOR_JULIUS}julius${COLOR_RESET}`n")
[Console]::Write("  Run setup wizard:       ${COLOR_JULIUS}julius --setup${COLOR_RESET}`n`n")
