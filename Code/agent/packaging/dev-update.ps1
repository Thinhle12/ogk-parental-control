# Dev loop, VM side: download the agent built by dev-publish.ps1 and swap it in. Run as Administrator.
#   .\dev-update.ps1 -Server http://192.168.1.116:8000
# Pairing data (C:\ProgramData\OGK) is kept: no need to enroll again.
param([Parameter(Mandatory)][string]$Server)
$ErrorActionPreference = "Stop"
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not (New-Object Security.Principal.WindowsPrincipal $id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this in an elevated (Administrator) PowerShell."
}
$install = "C:\Program Files\OGK"
# ProgramData always exists; $env:TEMP can point at another user's missing profile in an elevated shell.
$tmp = Join-Path $env:ProgramData "ogk-update"
if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
New-Item -ItemType Directory -Force $tmp | Out-Null
$zip = Join-Path $tmp "ogk-agent.zip"
Invoke-WebRequest "$($Server.TrimEnd('/'))/ogk-agent.zip" -OutFile $zip -UseBasicParsing
Expand-Archive $zip -DestinationPath (Join-Path $tmp "new") -Force
$svc = Get-Service OGKAgent -ErrorAction SilentlyContinue
if ($svc) {
    Stop-Service OGKAgent -Force -NoWait -ErrorAction SilentlyContinue
    for ($i = 0; $i -lt 30 -and (Get-Service OGKAgent).Status -ne "Stopped"; $i++) { Start-Sleep 1 }
}
# A stuck service process or a helper would keep the old files locked.
Get-Process ogk-agent, ogk-helper -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep 2
if (Test-Path $install) { Remove-Item -Recurse -Force $install }
New-Item -ItemType Directory -Force $install | Out-Null
Copy-Item -Recurse -Force (Join-Path $tmp "new\*") $install   # contents, never the folder itself
if (-not (Test-Path (Join-Path $install "ogk-agent.exe"))) { throw "Copy failed: $install\ogk-agent.exe is missing." }
if (-not $svc) { & (Join-Path $install "ogk-agent.exe") install }
$started = $false
for ($i = 0; $i -lt 5 -and -not $started; $i++) {
    try { Start-Service OGKAgent; $started = $true } catch { Write-Host "Start failed ($($_.Exception.Message)); retrying..."; Start-Sleep 3 }
}
if (-not $started) { throw "OGKAgent did not start. Check: Get-Service OGKAgent; Get-Content C:\ProgramData\OGK\logs\agent.log -Tail 30" }
Start-Sleep 5
& (Join-Path $install "ogk-agent.exe") status
Remove-Item -Recurse -Force $tmp
