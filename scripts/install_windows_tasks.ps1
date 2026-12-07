# Registers two Windows scheduled tasks for the current user (no admin needed):
#   "FinanceHub App"         - starts the web app at log on and keeps it running (http://127.0.0.1:8600)
#   "FinanceHub Daily Sync"  - pulls bank data, imports ./inbox files and writes an encrypted backup every morning
# Run from the repo folder:   powershell -ExecutionPolicy Bypass -File scripts\install_windows_tasks.ps1
# Remove later with:          Unregister-ScheduledTask -TaskName "FinanceHub App","FinanceHub Daily Sync"
param([string]$SyncTime = "6:30AM")

$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) { throw "No virtual environment at $root\.venv - follow the README setup first." }
$me = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited

# 1. App at log on, restarted if it stops
$app = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$root\run_app.pyw`"" -WorkingDirectory $root
$appSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "FinanceHub App" -Action $app -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $me) `
    -Settings $appSettings -Principal $principal -Description "Local finance app on http://127.0.0.1:8600" -Force | Out-Null

# 2. Daily sync; runs late if the PC was off/asleep at the scheduled time
$sync = New-ScheduledTaskAction -Execute "$root\sync_daily.cmd" -WorkingDirectory $root
$syncSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -WakeToRun -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
Register-ScheduledTask -TaskName "FinanceHub Daily Sync" -Action $sync -Trigger (New-ScheduledTaskTrigger -Daily -At $SyncTime) `
    -Settings $syncSettings -Principal $principal -Description "Bank sync, inbox import, encrypted backup" -Force | Out-Null

Start-ScheduledTask -TaskName "FinanceHub App"
Write-Host "Installed. App: http://127.0.0.1:8600   Sync log: data\sync.log   App log: data\app.log"
