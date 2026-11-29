# agent-dashboard installer for Windows: your own account, started at logon by Task Scheduler.
#   powershell -ExecutionPolicy Bypass -File install.ps1 [-Port 8787]
# Afterwards: agent-dashboard update | agent-dashboard uninstall
# Run from a checkout it installs that checkout; run on its own it fetches the repository below.
# The install with an account of its own (sudo sh install.sh) is for Linux and macOS only in v0.1.
param([int]$Port = 0)
$ErrorActionPreference = "Stop"

$RepoUrl = "https://github.com/taeckyung/agent-dashboard.git"  # the GitHub repository to fetch when run outside a checkout

$Python = $null
foreach ($version in "3.14", "3.13", "3.12") {
    try {
        & py "-$version" -c "import sys, venv" 2>$null
        if ($LASTEXITCODE -eq 0) { $Python = @("py", "-$version"); break }
    } catch { }
}
if (-not $Python) {
    Write-Error "agent-dashboard needs Python 3.12 or newer: install it from https://www.python.org/downloads/ (with the py launcher) and run this again."
    exit 1
}

$Base = Join-Path $env:LOCALAPPDATA "agent-dashboard"
New-Item -ItemType Directory -Force -Path $Base | Out-Null

$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Repo = ""
if ((Test-Path (Join-Path $Here "pyproject.toml")) -and (Test-Path (Join-Path $Here "agent_dashboard"))) {
    $Source = $Here
} elseif ($RepoUrl) {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Error "git is needed to fetch $RepoUrl"; exit 1 }
    $Source = Join-Path $Base "src"
    if (Test-Path $Source) { Remove-Item -Recurse -Force $Source }
    & git clone --depth 1 $RepoUrl $Source
    $Repo = $RepoUrl
} else {
    Write-Error "Run install.ps1 from a checkout of the repository (git clone, then install.ps1): no repository address is set in it yet."
    exit 1
}

$Venv = Join-Path $Base "venv"
& $Python[0] $Python[1] -m venv $Venv
$VenvPython = Join-Path $Venv "Scripts\python.exe"
& $VenvPython -m pip install --quiet --upgrade pip
& $VenvPython -m pip install --quiet $Source

$Finish = @("finish-install", "--source", $Source)
if ($Repo) { $Finish += @("--repo", $Repo) }  # PowerShell 5 drops empty arguments: pass --repo only with a value
if ($Port -gt 0) { $Finish += @("--port", "$Port") }
& (Join-Path $Venv "Scripts\agent-dashboard.exe") @Finish
