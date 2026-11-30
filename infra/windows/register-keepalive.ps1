# Однократная регистрация задачи «WSL Algo Keepalive» под SERVER\zelenytunec.
# ВАЖНО: SYSTEM не видит WSL-дистрибутивы — они регистрируются на пользователя.
# Поэтому задача обязана работать с InteractiveToken от владельца дистрибутива,
# а Windows-сессия zelenytunec должна иметь AutoAdminLogon=1 (иначе AtLogOn
# не сработает до входа пользователя).
# Запуск: powershell -NoProfile -ExecutionPolicy Bypass -File register-keepalive.ps1
$ErrorActionPreference = 'Stop'
$task = 'WSL Algo Keepalive'
$script = 'C:\Users\zelenytunec\wsl\algo-keepalive.ps1'

Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
$action = New-ScheduledTaskAction -Execute 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
$triggers = @(
    New-ScheduledTaskTrigger -AtStartup,
    New-ScheduledTaskTrigger -AtLogOn -User 'SERVER\zelenytunec',
    New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration ([TimeSpan]::MaxValue)
)
$principal = New-ScheduledTaskPrincipal -UserId 'SERVER\zelenytunec' -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $task -Action $action -Trigger $triggers `
    -Principal $principal -Settings $settings -Force | Out-Null

# Старая SYSTEM-задача не работает (WSL_E_DISTRO_NOT_FOUND) — отключаем, не удаляем.
Disable-ScheduledTask -TaskName 'WSL Algo Boot' -ErrorAction SilentlyContinue | Out-Null
Get-ScheduledTaskInfo -TaskName $task | Format-List LastRunTime, LastTaskResult, NextRunTime
