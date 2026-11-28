# Build EPUBLibrarian.exe + installer on Windows, from a fresh clone.
#   powershell -ExecutionPolicy Bypass -File build\build_windows.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

if (-not (Test-Path ".venv-build")) { py -3 -m venv .venv-build }
& .\.venv-build\Scripts\python.exe -m pip install --upgrade pip
& .\.venv-build\Scripts\python.exe -m pip install -e ".[build]"
& .\.venv-build\Scripts\python.exe build\build.py

Write-Host ""
Write-Host "Application : release\dist\EPUBLibrarian\EPUBLibrarian.exe"
Write-Host "Portable    : release\EPUBLibrarian-*-windows-portable.zip"
Write-Host "Installeur  : release\EPUBLibrarian-Setup-*.exe (si Inno Setup est installe)"
