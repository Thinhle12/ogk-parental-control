# Dev loop, host side: build the agent, zip it and serve the zip to the VM. Run from anywhere.
#   powershell -File Code\agent\packaging\dev-publish.ps1          (build + serve on port 8000)
#   powershell -File Code\agent\packaging\dev-publish.ps1 -NoServe (build + zip only)
# Build output lives under %TEMP%, outside OneDrive, so OneDrive cannot lock it.
param([switch]$NoServe, [int]$Port = 8000)
$ErrorActionPreference = "Stop"
$agent = Split-Path $PSScriptRoot -Parent
$py = Join-Path $agent ".venv\Scripts\python.exe"
$root = Join-Path $env:TEMP "ogk-dev"
$out = Join-Path $root "serve"
New-Item -ItemType Directory -Force $out | Out-Null
Set-Location $agent
& $py -m PyInstaller --noconfirm --distpath (Join-Path $root "dist") --workpath (Join-Path $root "build") packaging\ogk-agent.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
$zip = Join-Path $out "ogk-agent.zip"
Compress-Archive -Path (Join-Path $root "dist\ogk-agent\*") -DestinationPath $zip -Force
Write-Host "Built $zip ($([int]((Get-Item $zip).Length / 1MB)) MB)"
if ($NoServe) { return }
$ips = Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object { $_.IPAddress -notlike "169.254.*" -and $_.IPAddress -ne "127.0.0.1" -and $_.InterfaceAlias -notmatch "VMware|VirtualBox|vEthernet|Loopback|WSL" } |
    ForEach-Object { $_.IPAddress }
Write-Host "In the VM (Administrator PowerShell), use the address the VM can reach (the LAN one):"
foreach ($ip in $ips) { Write-Host "  .\dev-update.ps1 -Server http://${ip}:$Port" }
& $py -m http.server $Port --directory $out
