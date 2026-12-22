$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$PythonW = "C:\Users\hogri\AppData\Local\Python\pythoncore-3.12-64\pythonw.exe"
if (-not (Test-Path $PythonW)) { $PythonW = "pythonw.exe" }
$Launcher = Join-Path $Root "scripts\sara_launcher.pyw"

# 1. Single clean Startup VBScript launching pythonw.exe directly (no PowerShell/CMD flash)
$StartupDir = [Environment]::GetFolderPath("Startup")
$VbsPath = Join-Path $StartupDir "SARA_Agent_AutoStart.vbs"
$VbsContent = @"
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
If fso.FolderExists("$Root") And fso.FileExists("$Launcher") Then
    sh.CurrentDirectory = "$Root"
    sh.Run """$PythonW"" ""$Launcher"" --startup", 0, False
End If
"@
Set-Content -Path $VbsPath -Value $VbsContent -Encoding ASCII

# 2. Remove duplicate competing HKCU Run / ScheduledTask logon triggers so only ONE instance starts at boot
$RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
if (Get-ItemProperty -Path $RunKey -Name "SaraAgent" -ErrorAction SilentlyContinue) {
    Remove-ItemProperty -Path $RunKey -Name "SaraAgent" -ErrorAction SilentlyContinue
}
try {
    Unregister-ScheduledTask -TaskName "SARA_AGENT_Background" -Confirm:$false -ErrorAction SilentlyContinue
} catch {}

Write-Host "SARA Windows Single-Instance Boot Auto-Start configured cleanly:" -ForegroundColor Green
Write-Host "  Startup VBS : $VbsPath"
Write-Host "  Launcher    : $Launcher"
