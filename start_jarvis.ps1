<#
.SYNOPSIS
    Single unified startup script for Jarvis (wake word + Gemini STT/TTS + muse.ai VM).
    Uses a Windows Scheduled Task for background & auto-start so Jarvis survives IDE/chat restarts and laptop reboots.

.EXAMPLES
    .\start_jarvis.ps1                   # Check + run in foreground
    .\start_jarvis.ps1 -Background       # Register & start detached via Windows Task Scheduler
    .\start_jarvis.ps1 -Status           # Show whether Jarvis is running
    .\start_jarvis.ps1 -Stop             # Stop background Jarvis instance
    .\start_jarvis.ps1 -InstallStartup   # Auto-start silently every time Windows logs in
    .\start_jarvis.ps1 -UninstallStartup # Remove Windows login auto-start
#>
param(
    [switch]$Background,
    [switch]$Stop,
    [switch]$Status,
    [switch]$InstallStartup,
    [switch]$UninstallStartup,
    [int]$DelaySeconds = 0
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$PythonW = Join-Path $Root ".venv\Scripts\pythonw.exe"
$MainPy = Join-Path $Root "main.py"
$LogFile = Join-Path $Root "jarvis.log"
$PidFile = Join-Path $Root "jarvis.pid"
$StartupDir = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupDir "Jarvis.lnk"
$TaskName = "JarvisVoiceAssistant"

function Get-JarvisProcess {
    if (-not (Test-Path $PidFile)) {
        return $null
    }
    $raw = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if (-not $raw -or $raw.Trim() -notmatch '^\d+$') {
        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
        return $null
    }
    $procId = [int]$raw.Trim()
    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($proc -and $proc.ProcessName -match '^pythonw?$') {
        return $proc
    }
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    return $null
}

function Register-JarvisTask {
    if (-not (Test-Path $PythonW)) {
        throw "pythonw.exe not found at $PythonW"
    }
    $action = New-ScheduledTaskAction `
        -Execute $PythonW `
        -Argument "`"$MainPy`" --log-file `"$LogFile`"" `
        -WorkingDirectory $Root
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Days 0) `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $action `
        -Trigger $trigger `
        -Settings $settings `
        -Force | Out-Null

    if (Test-Path $ShortcutPath) {
        Remove-Item $ShortcutPath -Force -ErrorAction SilentlyContinue
    }
}

if ($InstallStartup) {
    Register-JarvisTask
    Write-Host "[OK] Auto-start Scheduled Task installed (survives app restarts & reboots): $TaskName"
    exit 0
}

if ($UninstallStartup) {
    $removed = $false
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        $removed = $true
    }
    if (Test-Path $ShortcutPath) {
        Remove-Item $ShortcutPath -Force
        $removed = $true
    }
    if ($removed) {
        Write-Host "[OK] Auto-start removed."
    } else {
        Write-Host "Auto-start was not configured."
    }
    exit 0
}

if ($Status) {
    $running = Get-JarvisProcess
    if ($running) {
        Write-Host "[RUNNING] Jarvis PID=$($running.Id) ($($running.ProcessName)) | Log: $LogFile"
    } else {
        Write-Host "[STOPPED] Jarvis is not running."
    }
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        Write-Host "[AUTO-START] Enabled via Scheduled Task '$TaskName' ($($task.State))"
    } elseif (Test-Path $ShortcutPath) {
        Write-Host "[AUTO-START] Enabled via Startup shortcut ($ShortcutPath)"
    } else {
        Write-Host "[AUTO-START] Disabled"
    }
    exit 0
}

if ($Stop) {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task -and $task.State -eq "Running") {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    }
    $running = Get-JarvisProcess
    if (-not $running) {
        Write-Host "Jarvis is not running."
        exit 0
    }
    Stop-Process -Id $running.Id -Force -ErrorAction SilentlyContinue
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    Write-Host "[OK] Stopped Jarvis (PID=$($running.Id))."
    exit 0
}

if (-not (Test-Path $Python)) {
    throw "Virtual environment not found at $Python"
}

$existing = Get-JarvisProcess
if ($existing) {
    Write-Host "Jarvis is already running (PID=$($existing.Id)). Use .\start_jarvis.ps1 -Stop to restart."
    exit 0
}

if ($DelaySeconds -gt 0) {
    Start-Sleep -Seconds $DelaySeconds
}

if ($Background) {
    Register-JarvisTask
    Start-ScheduledTask -TaskName $TaskName
    Start-Sleep -Seconds 2
    $running = Get-JarvisProcess
    if ($running) {
        Write-Host "[OK] Jarvis started independently via Windows Task Scheduler (PID=$($running.Id))."
    } else {
        Write-Host "[OK] Jarvis Scheduled Task triggered ($TaskName). Check .\start_jarvis.ps1 -Status"
    }
    Write-Host "     Survives Antigravity restarts and laptop reboots!"
    Write-Host "     Logs  : $LogFile"
    Write-Host "     Status: .\start_jarvis.ps1 -Status"
    Write-Host "     Stop  : .\start_jarvis.ps1 -Stop"
    exit 0
}

Write-Host "=== Starting Jarvis (Wake Word + Gemini STT/TTS + muse.ai) ==="
& $Python $MainPy --check
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "[!] Startup check failed. Fix the items above and run again." -ForegroundColor Red
    exit 1
}

Write-Host "Launching Jarvis in foreground (press Ctrl+C to stop)..."
& $Python $MainPy --log-file $LogFile
