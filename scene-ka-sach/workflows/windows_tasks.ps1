# Optional: run the dashboard + daemon at logon with Windows Task Scheduler (alternative to n8n).
# Run in an elevated PowerShell from the project folder:  powershell -ExecutionPolicy Bypass -File workflows\windows_tasks.ps1
$root = (Resolve-Path "$PSScriptRoot\..").Path
$py = Join-Path $root ".venv\Scripts\python.exe"
foreach ($t in @(@{n="SKS-Dashboard"; a="cli.py dashboard"}, @{n="SKS-Daemon"; a="cli.py daemon"})) {
  $action = New-ScheduledTaskAction -Execute $py -Argument $t.a -WorkingDirectory $root
  $trigger = New-ScheduledTaskTrigger -AtLogOn
  $settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5) -ExecutionTimeLimit 0
  Register-ScheduledTask -TaskName $t.n -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
  Write-Host "registered $($t.n)"
}
Write-Host "Use only ONE scheduler: either this daemon or n8n, not both."
