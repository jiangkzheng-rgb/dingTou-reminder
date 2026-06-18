$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonScript = Join-Path $scriptDir "fund_reminder.py"
$pythonExe = "python"
$taskName = "Nasdaq100FundReminder"

$action = New-ScheduledTaskAction `
  -Execute $pythonExe `
  -Argument "`"$pythonScript`"" `
  -WorkingDirectory $scriptDir

# 21:30 China time is before the US market open in standard time and is a useful
# moment to check QDII estimate updates. Add another trigger manually if needed.
$trigger = New-ScheduledTaskTrigger -Daily -At 21:30

$settings = New-ScheduledTaskSettingsSet `
  -AllowStartIfOnBatteries `
  -DontStopIfGoingOnBatteries `
  -StartWhenAvailable

Register-ScheduledTask `
  -TaskName $taskName `
  -Action $action `
  -Trigger $trigger `
  -Settings $settings `
  -Description "Check Southern Nasdaq-100 QDII fund valuation and write local alerts." `
  -Force | Out-Null

Write-Host "已创建定时任务：$taskName"
Write-Host "脚本位置：$pythonScript"
Write-Host "每天运行时间：21:30"
