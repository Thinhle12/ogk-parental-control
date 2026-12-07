# Build dist\ogk-agent\{ogk-agent.exe, ogk-helper.exe}. Run from Code\agent.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$py = ".venv\Scripts\python.exe"
& $py -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging\ogk-agent.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Write-Host ""
Write-Host "Build OK: $(Resolve-Path dist\ogk-agent)"
Write-Host "Next steps (Administrator PowerShell):"
Write-Host '  1. Copy-Item -Recurse dist\ogk-agent "C:\Program Files\OGK"'
Write-Host '  2. & "C:\Program Files\OGK\ogk-agent.exe" install'
Write-Host '  3. & "C:\Program Files\OGK\ogk-agent.exe" enroll --server https://<server> --code <ma-ghep-doi> --windows-user <tai-khoan-tre> --ca <ca.pem>'
