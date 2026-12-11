# SARA AGENT PRO — Full Android Installation Guide (LLM, Voice, Heavy Tasking & Storage)

You can run **SARA AGENT PRO** on Android in two modes (and switch between them anytime inside the **⚙ Pro** tab):
1. **PC Link Mode (Wi-Fi / Personal Hotspot):** Connects live to your PC (`http://10.136.133.69:8000` or your Hotspot IP) for full GPU LLM (`qwen2.5:7b`), Piper Neural Voice, and PC workspace execution.
2. **100% Standalone On-Phone Mode (Termux + Local LLM + SQLite):** Installs the full Python FastAPI backend, SQLite (`sara.db` + `boss_sara.db`), and local Ollama LLM **directly on your Android phone** so SARA runs even when your PC is turned off.

---

## Part 1: Install the SARA AGENT PRO Android APK
1. Download **`sara-pocket-link.apk`** from GitHub Releases:
   `https://github.com/pinkmanx7/Sara/releases/latest/download/sara-pocket-link.apk`
2. Open the `.apk` file on your Android phone, allow installation from your browser if prompted, and tap **Install**.
3. Open **SARA AGENT PRO** — you will see the animated **SARA AGENT** splash screen followed by the 5 Pro tabs:
   - **💬 Chat** — Full Main Chatspace with multi-session history, tool calling, and mic input
   - **🎙 Voice** — Acoustic Core Voice Assistant with Hands-Free mode & spoken replies
   - **⚡ Heavy** — Heavy Boss Tasking queue, PC/Phone Projects & Tasks, and Reminders
   - **⚔ Guild** — Stylish live PC ↔ Phone instant chat channel
   - **⚙ Pro** — PC Link / Termux Node switcher, Offline Data Storage Backup, and Phone Telemetry

---

## Part 2: Install Full SARA Backend, LLM & Storage Directly on Android (Termux)
If you want your phone to run the **entire SARA backend + local LLM + SQLite storage** independently without a PC:

### Step 1: Install Termux (from F-Droid / GitHub, NOT Play Store)
Download and install **Termux** from `https://f-droid.org/packages/com.termux/`.

### Step 2: Install System Packages, Python & Git
Open Termux and run:
```bash
pkg update -y && pkg upgrade -y
pkg install -y python git clang cmake openssl libffi sqlite
```

### Step 3: Clone SARA AGENT & Install Python Dependencies
```bash
git clone https://github.com/pinkmanx7/Sara.git ~/Sara
cd ~/Sara
pip install --upgrade pip
pip install -r requirements.txt
```

### Step 4: Install Local On-Phone LLM (Ollama / llama.cpp via Termux)
Run a lightweight local model directly on your phone's RAM (e.g., `qwen2.5:1.5b` or `qwen2.5:3b` for 6–12 GB RAM phones):
```bash
pkg install -y ollama
ollama serve &
ollama pull qwen2.5:1.5b
ollama pull nomic-embed-text
```
*(Optional: configure `.env` with `OLLAMA_MODEL=qwen2.5:1.5b` so SARA uses the fast mobile model automatically.)*

### Step 5: Start SARA AGENT Backend on Your Phone
```bash
cd ~/Sara
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
*(Tip: Install **Termux:Boot** if you want SARA's background scheduler & reminders to auto-start whenever your phone reboots.)*

### Step 6: Connect SARA AGENT PRO APK to Your On-Phone Node
1. Open **SARA AGENT PRO** on your Android phone.
2. Go to **⚙ Pro → On-Phone Termux Node** (sets URL to `http://127.0.0.1:8000`).
3. Paste your `X-Sara-Phone-Token` (check `http://127.0.0.1:8000/api/phone/status` in Termux) and tap **Connect Live**.
4. You now have **Main Chatspace, Voice Agent, Heavy Tasking, Boss DB, and SQLite Storage** running 100% locally on your phone!
