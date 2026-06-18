$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$notifyScript = Join-Path $scriptDir "notify_add_position.ps1"

# Keep the original task name so an installed task is updated instead of duplicated.
$taskName = "Nasdaq100AddPositionNotify"

$action = New-ScheduledTaskAction `
  -Execute "powershell.exe" `
  -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$notifyScript`"" `
  -WorkingDirectory $scriptDir

# 22:05 China time usually has fresh QDII estimates and catches US pre/open movement.
$trigger = New-ScheduledTaskTrigger -Daily -At 22:05

$settings = New-ScheduledTaskSettingsSet `
  -AllowStartIfOnBatteries `
  -DontStopIfGoingOnBatteries `
  -StartWhenAvailable

$principal = New-ScheduledTaskPrincipal `
  -UserId "$env:USERDOMAIN\$env:USERNAME" `
  -LogonType Interactive `
  -RunLevel Limited

Register-ScheduledTask `
  -TaskName $taskName `
  -Action $action `
  -Trigger $trigger `
  -Settings $settings `
  -Principal $principal `
  -Description "Send email and desktop popup when Nasdaq-100 or gold ETF add-position signal is triggered." `
  -Force | Out-Null

Write-Host "已创建/更新定时任务：$taskName"
Write-Host "每天运行时间：22:05"
Write-Host "提醒脚本：$notifyScript"
