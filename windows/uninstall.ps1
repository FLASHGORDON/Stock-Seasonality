# Stop the Windows app started from source (windows\install.ps1) and stop it starting at login. Your data (cache\,
# reports\ and .env in this folder) is kept.
#
#   powershell -ExecutionPolicy Bypass -File windows\uninstall.ps1
$ErrorActionPreference = "Stop"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "Stock Seasonality" -ErrorAction SilentlyContinue
Write-Host "Start at login: off"

# Only this checkout's copy: a python process running seasonality.desktop_windows from this folder's .venv.
$Venv = (Join-Path $Root ".venv").ToLower()
Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" |
  Where-Object { $_.CommandLine -like "*seasonality.desktop_windows*" -and $_.ExecutablePath -and $_.ExecutablePath.ToLower().StartsWith($Venv) } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "Stopped process $($_.ProcessId)" }
