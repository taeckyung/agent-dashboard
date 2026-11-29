# install.ps1 for real, on a throwaway CI runner (Windows): install, the command on PATH, the logon task, the dashboard
# answering, update and uninstall. Never run it on a machine you care about.
#   powershell -ExecutionPolicy Bypass -File tests\ci\smoke_windows.ps1
$ErrorActionPreference = "Continue"
$Port = 18999
$Failed = $false
$Root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$Base = Join-Path $env:LOCALAPPDATA "agent-dashboard"
$Shim = Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps\agent-dashboard.cmd"

function Check($Name, [scriptblock]$Test) {
    $ok = $false
    try { $ok = [bool](& $Test) } catch { $ok = $false }
    if ($ok) { Write-Output "PASS $Name" } else { Write-Output "FAIL $Name"; $script:Failed = $true }
}

function Code($P) {  # curl.exe: Invoke-WebRequest in PowerShell 5.1 may throw on a 303 without a response to read
    $out = & curl.exe -s -o NUL -w "%{http_code}" "http://127.0.0.1:$P/" 2>$null
    if ($out -match "^\d+$") { return [int]$out }
    return 0
}

function WaitFor($P, $Want) {
    for ($i = 0; $i -lt 60; $i++) { if ((Code $P) -eq $Want) { return $true }; Start-Sleep -Seconds 1 }
    return $false
}

Write-Output "== install"
& powershell -ExecutionPolicy Bypass -File (Join-Path $Root "install.ps1") -Port $Port 2>&1 | Tee-Object -FilePath install.log
Check "the program is in a venv under LOCALAPPDATA" { Test-Path (Join-Path $Base "venv\Scripts\agent-dashboard.exe") }
Check "install.json records a user install" { (Get-Content (Join-Path $Base "install.json") | ConvertFrom-Json).mode -eq "user" }
Check "the command shim is in WindowsApps" { Test-Path $Shim }
Check "the command runs from the shim" { & $Shim --help | Select-String -Quiet "uninstall" }
Check "the logon task exists" { schtasks /Query /TN agent-dashboard | Out-Null; $LASTEXITCODE -eq 0 }
Check "the dashboard answers on 127.0.0.1 (303 to /setup)" { WaitFor $Port 303 }

Write-Output "== update"
& $Shim update 2>&1 | Tee-Object -FilePath update.log
Check "update finishes" { Select-String -Quiet -Path update.log -Pattern "^updated" }
Check "the dashboard answers after the update" { WaitFor $Port 303 }

Write-Output "== uninstall"
& $Shim uninstall 2>&1 | Tee-Object -FilePath uninstall.log
Check "the logon task is gone" { schtasks /Query /TN agent-dashboard 2>$null | Out-Null; $LASTEXITCODE -ne 0 }
Check "the command shim is gone" { -not (Test-Path $Shim) }
Check "the data folder stays" { Test-Path (Join-Path $env:USERPROFILE ".agent-dashboard") }

if ($Failed) { Write-Output "SOME CHECKS FAILED"; exit 1 }
Write-Output "ALL PASSED"
