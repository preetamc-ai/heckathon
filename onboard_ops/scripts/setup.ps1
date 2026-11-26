# OnboardMate one-time setup for Windows (PowerShell).
# Run from the project root:  powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

Write-Host "== Checking prerequisites ==" -ForegroundColor Cyan
py -3.14 --version
node --version
ollama --version

Write-Host "== Pulling Ollama models (one-time, ~5 GB) ==" -ForegroundColor Cyan
ollama pull llama3.1:8b
ollama pull nomic-embed-text

Write-Host "== Backend: virtual environment and packages ==" -ForegroundColor Cyan
Set-Location "$root\backend"
if (-not (Test-Path ".venv")) { py -3.14 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env" }

Write-Host "== Seeding mock enterprise data and demo users ==" -ForegroundColor Cyan
.\.venv\Scripts\python.exe -m enterprise_mock.seed --reset
.\.venv\Scripts\python.exe -m app.seed

Write-Host "== Building the FAISS policy index (needs Ollama running) ==" -ForegroundColor Cyan
.\.venv\Scripts\python.exe -m app.rag.store --rebuild

Write-Host "== Frontend packages ==" -ForegroundColor Cyan
Set-Location "$root\frontend"
npm install

Write-Host "Setup complete. Start everything with: .\scripts\start-all.ps1" -ForegroundColor Green
