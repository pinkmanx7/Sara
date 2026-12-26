# Running SARA in Background from Windows Startup to Shutdown (Low Memory & Independent)

## 1. Why Closing Antigravity Stopped Voice Commands Before
When a process starts inside an IDE/agent shell (`run_command`), Windows places it inside that host's **Job Object**. When you close Antigravity, Windows automatically kills child processes attached to that Job Object.

**Permanent Fix Applied:**
- `D:\SARA\scripts\sara_launcher.pyw` spawns `pythonw.exe` with `CREATE_BREAKAWAY_FROM_JOB | DETACHED_PROCESS | CREATE_NO_WINDOW`.
- `Startup\SARA_Agent_AutoStart.vbs` boots directly under Windows logon (`explorer.exe` / `wscript.exe`), completely independent of Antigravity — so SARA and its `"Hey SARA"` wake listener keep running from **Windows Startup to Shutdown**.

---

## 2. Three Ways to Run Boot-to-Shutdown on Windows
1. **Single-Instance Startup VBScript (Recommended & Active):**
   - `C:\Users\hogri\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\SARA_Agent_AutoStart.vbs`
   - Runs `pythonw.exe D:\SARA\scripts\sara_launcher.pyw --startup` silently with zero CMD/PowerShell windows.
2. **Windows Task Scheduler (`AtLogOn`, Highest Reliability):**
   - Trigger: *At log on* -> Action: `pythonw.exe D:\SARA\scripts\sara_launcher.pyw --startup` with *Run whether on battery* enabled & *Restart on failure (3 retries)*.
3. **One-Click Tray + `Alt+Space` Hotkey Shell (`scripts/sara_tray.pyw`):**
   - Press `Alt+Space` anywhere in Windows for instant command execution even while the main browser window is minimized or closed.

---

## 3. Low-Memory Optimization & Fast Voice Pipeline
- **Auto RAM Trim (`app/services/low_mem.py`):** Calls Python `gc.collect()` + Windows `EmptyWorkingSet` every 5 minutes in `BackgroundScheduler` (`POST /api/system/memory-optimize`) and sets `ollama_keep_alive = 5m` so 4.7 GB Ollama weights unload cleanly after idle use.
- **RMS Speech Gate:** `WakeWordListener` skips Whisper CPU work (`0%` inference load) whenever room microphone RMS is below your ambient threshold.
- **Fast Inside-App `"voice"` Command & Trainer:**
  - Say or type **`"voice"`** / **`"start voice"`** inside SARA → immediately switches to Voice HUD & starts active listening (`650ms` fast VAD silence trigger).
  - Use **Settings → Voice & Speech → Voice Command Trainer** (`POST /api/voice/train-command`) to bind custom spoken phrases to sub-10ms trained replies and UI navigation actions.
