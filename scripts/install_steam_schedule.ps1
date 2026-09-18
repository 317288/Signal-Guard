param(
    [Parameter(Mandatory=$true)][int]$AppId,
    [Parameter(Mandatory=$true)][string]$Product
)
$ErrorActionPreference = 'Stop'
if ($AppId -le 0 -or $Product -match '["\r\n]') { throw 'Invalid AppId or product name' }
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Create .venv first' }
$taskName = "SignalGuard-Steam-$AppId"
$runtimeName = if ($AppId -eq 431960) { 'steam-wallpaper-schinese-clean' } else { "steam-$AppId-zh" }
$dbPath = Join-Path $projectRoot "data\runtime\$runtimeName\signalguard.db"
$chromaPath = Join-Path $projectRoot "data\runtime\$runtimeName\chroma"
$action = New-ScheduledTaskAction -Execute $pythonPath -WorkingDirectory $projectRoot -Argument "-m signalguard.steam_collector --app-id $AppId --product `"$Product`" --db-path `"$dbPath`" --chroma-path `"$chromaPath`" --llm-mode ollama --group-size 20"
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Hours 12)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4)
# No elevation or stored account password. Runs when this user is logged on.
$existingTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existingTask) {
    # Upgrade only our action; preserve existing trigger, account and power policy.
    Set-ScheduledTask -TaskName $taskName -Action $action -ErrorAction Stop
    Enable-ScheduledTask -TaskName $taskName -ErrorAction Stop
} else {
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Description 'Public Steam reviews, full frozen round every 12 hours; SignalGuard independent worker' -ErrorAction Stop
}
Get-ScheduledTaskInfo -TaskName $taskName
