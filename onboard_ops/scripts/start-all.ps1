# Starts the mock enterprise APIs (8100), the OnboardMate API (8000) and the web app (5173)
# in three separate PowerShell windows. Ollama must already be running (it starts with Windows by default).
$root = Split-Path -Parent $PSScriptRoot
$py = "$root\backend\.venv\Scripts\python.exe"

Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\backend'; & '$py' -m uvicorn enterprise_mock.main:app --port 8100"
Start-Sleep -Seconds 3
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\backend'; & '$py' -m uvicorn app.main:app --port 8000"
Start-Sleep -Seconds 3
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\frontend'; npm run dev"
Start-Sleep -Seconds 5
Start-Process "http://localhost:5173"
Write-Host "OnboardMate is starting. API docs: http://localhost:8000/docs  Mock APIs: http://localhost:8100/docs"
