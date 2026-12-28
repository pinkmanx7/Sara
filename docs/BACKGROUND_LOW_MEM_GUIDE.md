# Running SARA in Background from Windows Startup to Shutdown (Low Memory & Independent)

## 1. Why Closing Antigravity Stopped Voice Commands Before
When a process starts inside an IDE/agent shell (`run_command`), Windows places it inside that host's **Job Object**. When you close Antigravity, Windows automatically kills child processes attached to that Job Object.

**Permanent Fix Applied:**
- `D:\SARA\scripts\sara_launcher.pyw` spawns `pythonw.exe` with `CREATE_BREAKAWAY_FROM_JOB | DETACHED_PROCESS | CREATE_NO_WINDOW`.
- `Startup\SARA_Agent_AutoStart.vbs` boots directly under Windows logon (`explorer.exe` / `wscript.exe`), completely independent of Antigravity — so SARA and its `"Hey SARA"` wake listener keep running from **Windows Startup to Shutdown**.

---

## 2. Four Ways to Run Boot-to-Shutdown on Windows
1. **Single-Instance Startup VBScript (Recommended & Active Default):**
   - `C:\Users\hogri\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\SARA_Agent_AutoStart.vbs`
   - Runs `pythonw.exe D:\SARA\scripts\sara_launcher.pyw --startup` silently with zero CMD/PowerShell windows and Eco-Mic (`wake_word_enabled=false`, zero 24/7 mic usage).
2. **Windows Task Scheduler (`-TaskScheduler`, Auto-Restart Service):**
   - Run `powershell -ExecutionPolicy Bypass -File D:\SARA\install_background_service.ps1 -TaskScheduler`
   - Registers `SARA_AGENT_Background` at logon with battery support + auto-restart on failure (3 retries).
3. **One-Click `Alt+Space` Hotkey Shell ([sara_tray.pyw](file:///D:/SARA/scripts/sara_tray.pyw)):**
   - Uses ~20 MB RAM and stays ready anywhere in Windows without holding the microphone open. Press `Alt+Space` anytime for instant commands.
4. **Native Windows Service Wrapper (NSSM):**
   - Install [NSSM](https://nssm.cc/) and point it to `python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1 --no-access-log` in `D:\SARA` if you need Session-0 boot before user login.

---

## 3. Eco-Mic & Low-Memory Optimization (Saves ~1 GB Private RAM)
- **Why full-time mic used high RAM:** Always-on wake mode keeps Windows `audiodg.exe` + `sounddevice` WASAPI stream open 24/7 AND pins `faster-whisper` (`~250–600 MB`) in RAM.
- **Eco-Mic On-Demand Default:** Continuous mic is OFF when idle (`mic_mode: "on_demand_eco"`). Activate voice anytime via `Alt+Space`, `Ctrl+M`, the **`"voice"`** command, or UI **Start Listening**.
- **90-Second Idle Voice Model Unload + WorkingSet Trim:** `unload_idle_voice_models()` clears Whisper & Piper/Kokoro caches after 90s idle + runs `gc.collect()` & Win32 `EmptyWorkingSet` (`POST /api/system/memory-optimize`), and `ollama_keep_alive` is set to `5m`.
