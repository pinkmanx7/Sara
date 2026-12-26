# SARA AGENT — 10 GB Storage Management, Auto-Backup & Multi-PC Install Guide

## 1. How to Manage SARA Around a ~10 GB Storage Budget

SARA's core code, UI, Android bundle, and personal SQLite database use **under 350 MB** (`app/` + `static/` + `models/` + `data/`). Most disk space comes from AI model weights and optional fine-tuning folders:

| Component | Recommended Lean Size | What to Keep / Prune |
|---|---|---|
| **Runtime App + UI + Personal Data** | ~15–50 MB | `jarvis.db`, `jarvis_boss.db`, compressed backups (`data/backups/`, rotated to last 7) |
| **Voice Models (Piper EN + TA)** | ~130–310 MB | Keep `en_US-kristin-medium.onnx` + `ta_IN-google-medium.onnx` |
| **Embedding Model (`nomic-embed-text`)** | ~274 MB | Required for hybrid vector memory search |
| **Primary Local LLM (Pick ONE)** | **1.9 GB** (`qwen2.5:3b`) or **4.7 GB** (`qwen2.5:7b`) | Remove duplicate Modelfiles or extra LLMs (`ollama rm <unused_model>`) |
| **Fine-Tuning Bloat (Optional)** | **~10.2 GB** on dev PC (`.venv-train` 6.0 GB + `training/` 4.2 GB) | Safe to archive externally or delete once training finishes |
| **Node / Android Build Caches** | ~12–25 MB (`node_modules`) | Delete `android-app/android/.gradle` / `build` between APK builds if short on space |
| **Total Lean Install** | **~2.5 GB to ~5.3 GB** | Leaves ~4.7–7.5 GB free inside a 10 GB budget |

Use **Settings → System & Security → 10 GB Storage Guard & Backup Vault** (or Android **Pro → Storage & Auto-Backup**) to click **Prune & Vacuum** anytime (`POST /api/system/storage/prune`), which trims old screenshots/logs and compacts SQLite WAL files.

---

## 2. Always-On Safe Backup & Restore

- **Automatic 24-Hour Hot Backups:** SARA's `BackgroundScheduler` automatically snapshots `jarvis.db` + `jarvis_boss.db` using SQLite's online `Connection.backup()` API into `D:\SARA\data\backups\sara_backup_YYYYMMDD_HHMMSS.zip` with SHA-256 verification and keeps the latest 7 archives automatically.
- **Keep Personal Data Off Public GitHub:** `data/*.db` and `data/backups/` are ignored in `.gitignore` so your private tasks, memories, finance ledger, and pairing tokens stay strictly on your devices / encrypted drive.
- **One-Click Restore:** Copy any `sara_backup_*.zip` to the target PC's `data/backups/` folder and restore from **Settings → System & Security** (`POST /api/system/backup/restore`).

---

## 3. How to Install SARA AGENT on Another Windows PC

1. Install **Python 3.12+**, **Git for Windows**, and **Ollama** (`https://ollama.com`).
2. Copy your latest `D:\SARA\data\backups\sara_backup_*.zip` to a USB drive or private folder on the new PC (optional, to bring all memories, finance, Plane works, and tasks).
3. Run the 1-command portable installer in PowerShell:
   ```powershell
   git clone https://github.com/pinkmanx7/Sara.git D:\SARA
   cd D:\SARA
   powershell -ExecutionPolicy Bypass -File .\scripts\install_sara_pc.ps1 -InstallDir "D:\SARA" -BackupZip "E:\sara_backup_latest.zip"
   ```
   *(Pass `-LightModel` on 8 GB RAM / tight-storage laptops to pull `qwen2.5:3b` ~1.9 GB instead of `qwen2.5:7b` ~4.7 GB.)*
4. Pair your Android phone via **Settings → Phone Sync → Scan QR** in **SARA AGENT PRO**.
