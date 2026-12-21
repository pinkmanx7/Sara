$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$PythonW = "C:\Users\hogri\AppData\Local\Python\pythoncore-3.12-64\pythonw.exe"
if (-not (Test-Path $PythonW)) { $PythonW = "pythonw.exe" }

# 1. Headless Windows Startup folder VBScript (works without Administrator privilege on every login)
$StartupDir = [Environment]::GetFolderPath("Startup")
$VbsPath = Join-Path $StartupDir "SARA_Agent_AutoStart.vbs"
$DataDir = Join-Path $Root "data"
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
$OutLog = Join-Path $DataDir "autostart.log"
$ErrLog = Join-Path $DataDir "autostart.err.log"
$VbsContent = @"
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "$Root"
cmd = "powershell -NoProfile -WindowStyle Hidden -Command ""if (-not (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue)) { Start-Process -FilePath '$PythonW' -ArgumentList '-m','uvicorn','app.main:app','--host','0.0.0.0','--port','8000' -WorkingDirectory '$Root' -WindowStyle Hidden -RedirectStandardOutput '$OutLog' -RedirectStandardError '$ErrLog' }"""
sh.Run cmd, 0, False
"@
Set-Content -Path $VbsPath -Value $VbsContent -Encoding ASCII

# 2. HKCU Run registry key so SARA wake-word daemon starts immediately when user logs into Windows
$RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
Set-ItemProperty -Path $RunKey -Name "SaraAgent" -Value "wscript.exe `"$VbsPath`""

# 3. Also register Scheduled Task if permitted
$TaskName = "SARA_AGENT_Background"
try {
    $Action = New-ScheduledTaskAction -Execute $PythonW -Argument "-m uvicorn app.main:app --host 0.0.0.0 --port 8000" -WorkingDirectory $Root
    $Trigger = New-ScheduledTaskTrigger -AtLogOn
    $Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 0)
    Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Runs SARA AGENT wake-word listener, voice engine & scheduler silently when Windows starts." -Force | Out-Null
} catch {
    Write-Host "ScheduledTask registration skipped (Startup VBS + HKCU Run active): $($_.Exception.Message)" -ForegroundColor Yellow
}

Write-Host "SARA Windows Boot Auto-Start configured:" -ForegroundColor Green
Write-Host "  Startup VBS : $VbsPath"
Write-Host "  HKCU Run    : SaraAgent"
