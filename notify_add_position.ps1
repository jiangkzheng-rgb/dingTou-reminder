$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$strategyScript = Join-Path $scriptDir "monitor_strategy.py"
$emailConfigPath = Join-Path $scriptDir "email_config.json"
$notifyLog = Join-Path $scriptDir "notify.log"
$resultPath = Join-Path $scriptDir "last_monitor_result.json"

$output = & python $strategyScript
$exitCode = $LASTEXITCODE
$output | Set-Content -Path $resultPath -Encoding UTF8
$result = $output | ConvertFrom-Json

$timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
"[$timestamp] $($result.subject) should_notify=$($result.should_notify)" |
  Add-Content -Path $notifyLog -Encoding UTF8

if ($exitCode -ne 10) {
  exit 0
}

$title = "资产买入提醒"
$lines = @($result.subject)
foreach ($item in $result.notifyResults) {
  $lines += "$($item.label)：额外补仓 $([math]::Round($item.extraBuy)) 元，安全分 $($item.score)/100"
}
$message = ($lines -join "`n")

try {
  $shell = New-Object -ComObject WScript.Shell
  $shell.Popup($message, 25, $title, 0x40) | Out-Null
} catch {
  "[$timestamp] desktop popup failed: $($_.Exception.Message)" | Add-Content -Path $notifyLog -Encoding UTF8
}

if (-not (Test-Path $emailConfigPath)) {
  exit 0
}

$emailConfig = Get-Content -Path $emailConfigPath -Encoding UTF8 | ConvertFrom-Json
if (-not $emailConfig.enabled) { exit 0 }
if ([string]::IsNullOrWhiteSpace($emailConfig.sender_email) -or [string]::IsNullOrWhiteSpace($emailConfig.sender_auth_code)) {
  "[$timestamp] email skipped: sender_email or sender_auth_code is empty" | Add-Content -Path $notifyLog -Encoding UTF8
  exit 0
}

try {
  $mail = New-Object System.Net.Mail.MailMessage
  $mail.From = $emailConfig.sender_email
  $mail.To.Add($emailConfig.recipient_email)
  $mail.Subject = $result.subject
  $mail.Body = $result.body
  $mail.BodyEncoding = [System.Text.Encoding]::UTF8
  $mail.SubjectEncoding = [System.Text.Encoding]::UTF8

  $smtp = New-Object System.Net.Mail.SmtpClient($emailConfig.smtp_server, [int]$emailConfig.smtp_port)
  $smtp.EnableSsl = $true
  $smtp.Credentials = New-Object System.Net.NetworkCredential($emailConfig.sender_email, $emailConfig.sender_auth_code)
  $smtp.Send($mail)
  "[$timestamp] email sent to $($emailConfig.recipient_email)" | Add-Content -Path $notifyLog -Encoding UTF8
} catch {
  "[$timestamp] email failed: $($_.Exception.Message)" | Add-Content -Path $notifyLog -Encoding UTF8
}
