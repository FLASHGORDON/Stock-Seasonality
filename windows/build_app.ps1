# Build the Windows app: dist\Stock Seasonality\Stock Seasonality.exe, zipped as dist\Stock-Seasonality-<version>-windows-x64.zip.
#
#   powershell -ExecutionPolicy Bypass -File windows\build_app.ps1
#
# Needs uv (https://docs.astral.sh/uv/). Runs on Windows 10 or 11 (64-bit), which have the Microsoft Edge WebView2
# runtime the widget draws with. The .exe isn't code-signed, so SmartScreen asks to confirm it the first time it runs
# (More info -> Run anyway).
$ErrorActionPreference = "Stop"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $Root
$Version = (Select-String -Path pyproject.toml -Pattern '^version = "(.*)"' | Select-Object -First 1).Matches[0].Groups[1].Value
$Build = Join-Path $Root "build\windows"
$Venv = Join-Path $Build "venv"
$Py = Join-Path $Venv "Scripts\python.exe"
$App = Join-Path $Root "dist\Stock Seasonality"
$Zip = Join-Path $Root "dist\Stock-Seasonality-$Version-windows-x64.zip"

function Step($cmd) { & $cmd; if ($LASTEXITCODE -ne 0) { throw "failed (exit $LASTEXITCODE)" } }

Write-Host "1/4  Dependencies (Python 3.13 in build\windows\venv)"
$env:UV_PROJECT_ENVIRONMENT = $Venv
Step { uv sync --group app --no-dev --frozen --python-preference only-managed --python 3.13 }

Write-Host "2/4  Icon"
$Icon = Join-Path $Build "app.ico"
Step { & $Py windows\make_icon.py $Icon }

Write-Host "3/4  App folder (PyInstaller)"
if (Test-Path $App) { Remove-Item -Recurse -Force $App }
$env:SS_ICON = $Icon
Step { & $Py -m PyInstaller --noconfirm --clean --workpath (Join-Path $Build "pyinstaller") --distpath (Join-Path $Root "dist") windows\StockSeasonality.spec }

Write-Host "4/4  Zip"
if (Test-Path $Zip) { Remove-Item -Force $Zip }
Compress-Archive -Path $App -DestinationPath $Zip

$Size = "{0:N0} MB" -f ((Get-Item $Zip).Length / 1MB)
Write-Host ""
Write-Host "Built:"
Write-Host "  $App\Stock Seasonality.exe"
Write-Host "  $Zip  ($Size)"
