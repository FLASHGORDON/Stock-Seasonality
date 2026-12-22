# Run the Windows app from this source folder (no build): installs its packages, starts it at login and starts it now.
#
#   powershell -ExecutionPolicy Bypass -File windows\install.ps1
#
# Undo with windows\uninstall.ps1. Needs uv (https://docs.astral.sh/uv/).
$ErrorActionPreference = "Stop"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $Root

Write-Host "1/3  Packages (uv sync --group app)"
uv sync --group app
if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }
$Py = Join-Path $Root ".venv\Scripts\python.exe"
$Pyw = Join-Path $Root ".venv\Scripts\pythonw.exe"

Write-Host "2/3  Start at login"
& $Py -m seasonality.desktop_windows --login on
if ($LASTEXITCODE -ne 0) { throw "couldn't turn on start at login" }

Write-Host "3/3  Starting Stock Seasonality"
Start-Process -FilePath $Pyw -ArgumentList "-m", "seasonality.desktop_windows" -WorkingDirectory $Root

Write-Host ""
Write-Host "Running. Look for its icon by the clock (it may be under the ^ arrow); the widget opens at the top right."
Write-Host "Dashboard: http://127.0.0.1:8060"
