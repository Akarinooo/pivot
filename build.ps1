# Builds Pivot.exe into dist\Pivot and puts a Pivot shortcut on the desktop and in the Start menu.
# Usage (from this folder):  powershell -ExecutionPolicy Bypass -File .\build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "1/4 Building the web app..."
Push-Location web
if (-not (Test-Path node_modules)) { npm install }
npm run build
Pop-Location

Write-Host "2/4 Drawing the icon..."
python make_icon.py

Write-Host "3/4 Packaging Pivot.exe (takes a few minutes)..."
python -m PyInstaller --noconfirm --clean --windowed --name Pivot --icon pivot.ico `
  --add-data "web/dist;web/dist" --add-data "core/index_universe.json;core" --add-data "core/slice_evidence.json;core" `
  --collect-all moomoo --collect-all curl_cffi --collect-all yfinance --collect-all webview --collect-all winotify `
  --hidden-import anthropic `
  --hidden-import uvicorn.logging --hidden-import uvicorn.loops.auto --hidden-import uvicorn.protocols.http.auto `
  --hidden-import uvicorn.protocols.websockets.auto --hidden-import uvicorn.lifespan.on `
  --exclude-module llvmlite --exclude-module numba --exclude-module pyarrow --exclude-module scipy `
  --exclude-module PIL --exclude-module matplotlib --exclude-module tkinter --exclude-module pytest `
  --exclude-module IPython --exclude-module jupyter `
  pivot_app.py

if (Test-Path .env) { Copy-Item .env dist\Pivot\.env -Force }

Write-Host "4/4 Creating shortcuts..."
$exe = Join-Path $PSScriptRoot "dist\Pivot\Pivot.exe"
$shell = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath("Desktop"), (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"))) {
  $lnk = $shell.CreateShortcut((Join-Path $dir "Pivot.lnk"))
  $lnk.TargetPath = $exe
  $lnk.WorkingDirectory = Split-Path $exe
  $lnk.IconLocation = "$exe,0"
  $lnk.Description = "Pivot portfolio analyzer"
  $lnk.Save()
}
Write-Host "Done. Double-click Pivot on your desktop."
