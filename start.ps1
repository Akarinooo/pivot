# Starts Pivot (developer mode, in your browser): builds the web app if needed, then serves it at http://localhost:8000
# Usage (from this folder):  powershell -ExecutionPolicy Bypass -File .\start.ps1
# Add -Rebuild to force a fresh front-end build after editing files in web\src.
param([switch]$Rebuild)

Set-Location $PSScriptRoot

if (-not (Test-Path "web\node_modules")) {
    Write-Host "Installing front-end packages (first run only)..."
    Push-Location web; npm install; Pop-Location
}
if ($Rebuild -or -not (Test-Path "web\dist\index.html")) {
    Write-Host "Building the web app..."
    Push-Location web; npm run build; Pop-Location
}

Start-Process "http://localhost:8000"
Write-Host "Pivot running at http://localhost:8000  (close this window or press Ctrl+C to stop)"
python -m uvicorn server:app --port 8000
