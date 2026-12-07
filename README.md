<div align="center">

# SARA // MK-IV — Tactical Voice & Agentic HUD

**Local-First AI Command Center for Voice Interaction, Autonomous Background Tasks, Phone SMS/Notification Sync, Projects & Semantic Memory**

![Python](https://img.shields.io/badge/Python-3.12-0055FF?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Uvicorn-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![Ollama](https://img.shields.io/badge/Local_AI-Ollama_%2B_QLoRA-1D2B3D?style=for-the-badge)
![Voice](https://img.shields.io/badge/Voice-Piper_Neural_TTS-0041C8?style=for-the-badge)
![Security](https://img.shields.io/badge/Shield-CSP_%2B_Rate_Limit-15803D?style=for-the-badge)

[Visual Tour](#visual-tour) • [Key Features](#key-features) • [Architecture](#architecture) • [Quick Start](#quick-start) • [Phone Sync](#phone-bridge-sms--notifications) • [Fine-Tuning](#qlora-fine-tuning-pipeline) • [Tests](#tests--benchmarks)

<br />

<img src="docs/images/sara-command-hud.png" alt="SARA MK-IV Tactical Voice & Agentic HUD" width="100%" />

</div>

---

## Overview

**SARA AGENT (`SARA // MK-IV`)** is a privacy-first, local-first AI assistant and personal command center built with **FastAPI**, **SQLite (WAL + FTS5 + vector recall)**, **Piper Neural TTS**, and **Ollama** — wrapped in a custom **Google Stitch Tactical Voice & Agentic HUD**.

Unlike cloud-only assistants, SARA keeps your conversations, semantic memory, tasks, reminders, phone messages, and workspace tools on your own machine, while running a **persistent background scheduler** that continues firing reminders and executing queued jobs even when every browser tab is closed.

---

## Visual Tour

### 1. Tactical Voice & Agentic HUD (`Command HUD`)
The primary workspace centers around the **Acoustic Core** orb with live equalizer feedback, `CODE_AGENT`, `PHONE_SYNC`, and `REMINDERS` status telemetry, a `Ctrl+K` Quick Capture bar, and live **Active Tasks**, **Today's Reminders**, and **Agent Execution Log** cards.

<img src="docs/images/sara-command-hud.png" alt="SARA Command HUD" width="100%" />

- **Acoustic Core & Voice Standby:** Click **Start Listening** (or press `Ctrl+M`) for hands-free voice commands, or toggle **Hands-Free** and **Auto-Speak / Manual Read** modes.
- **Quick Capture (`Ctrl+K`):** Instantly parse natural-language tasks and reminders (e.g., `"Remind me to call Alex tomorrow 5pm"` or `"Fix bug urgent"`).
- **Live Telemetry:** Real-time **IST Clock**, **SHIELD: ACTIVE** indicator, due-reminder counter, and Phone Sync readiness.

---

### 2. Split HUD + Collapsible `Chatspace` Rail
Click **Open Chatspace** from the top bar to reveal the side-by-side conversational rail without leaving the Voice HUD.

<img src="docs/images/sara-hud-chatspace.png" alt="SARA HUD with Chatspace Rail" width="100%" />

- **Quick Command Chips:** One-click shortcuts for `/tasks`, `/usd to inr`, `/phone sms`, and `/gmail`.
- **Multi-Session History:** Switch between conversations or start a `+ New Chat` while preserving project context.
- **Tool-Calling & Approval Gate:** Safe read tools run automatically; sensitive actions (shell commands, file writes, outbound messages) surface a clear confirmation prompt.

---

### 3. `Projects & Tasks` Command View
Organize multi-project backlogs, filter by status (`All`, `Todo`, `In Progress`, `Issues / Blocked`, `Completed`), and track completion percentages across your workspace.

<img src="docs/images/sara-projects-tasks.png" alt="SARA Projects and Tasks View" width="100%" />

---

## Key Features

| Capability | Description |
|---|---|
| **Stitch Voice & Agentic HUD** | Dark tactical Tailwind UI (`Titillium Web`, `PT Sans`, `Red Hat Mono`) with blurred SARA portrait backdrop, SVG acoustic core, and collapsible Chatspace rail (`static/index.html`, `static/app.js`). |
| **Neural Voice Core (Piper + Mic)** | Local neural TTS (`models/voice/en_US-hfc_male-medium.onnx`) with configurable pitch, speaking cadence, hands-free mode, and speech-to-text transcription (`app/services/voice.py`). |
| **Persistent Background Scheduler** | `BackgroundScheduler` polls every 10s in the FastAPI lifespan to trigger due reminders, run scheduled background jobs, send Windows toast notifications, and push phone alerts — even when all browser tabs are closed (`app/services/scheduler.py`). |
| **Phone Bridge (SMS & Notifications)** | Token-authenticated LAN webhook (`/api/phone/webhook`) and outbound queue (`/api/phone/outbound`) with optional `ntfy` push notifications (`app/routers/phone.py`, `app/services/phone_bridge.py`). |
| **Real-Time Currency & Tools** | Built-in live currency conversion (e.g. USD to INR), project/task CRUD, workspace file search, reminders, habits, daily briefings, and local fallback responses (`app/tools.py`). |
| **Hybrid Semantic Memory** | SQLite WAL database (`data/sara.db`) combining **FTS5 full-text search** and **cached `numpy` vector similarity** (`nomic-embed-text` + n-gram fallback) (`app/services/memory.py`). |
| **Google Workspace Integration** | Optional OAuth sync for **Google Calendar** reminders and **Gmail** workflows (`app/routers/google.py`, `app/services/google_workspace.py`). |
| **Security Shield Middleware** | Enforces local-only CORS origins, strict `Content-Security-Policy`, `X-Frame-Options: DENY`, payload size caps (2 MB JSON / 15 MB uploads), sliding-window rate limits, constant-time token checks, and global crash interception (`app/security.py`). |

---

## Architecture

```mermaid
flowchart LR
    UI["Stitch Voice & Agentic HUD<br/>(static/index.html + app.js)"] --> Shield["Security Shield Middleware<br/>(CSP, Rate Limits, Size Caps)"]
    Shield --> API["FastAPI Routers<br/>(assistant, projects, phone, google, sections)"]
    API --> Agent["JarvisAgent + ToolExecutor<br/>(Ollama / Local Fallback)"]
    API --> Memory["MemoryService<br/>(SQLite FTS5 + Vector Index)"]
    API --> Scheduler["BackgroundScheduler<br/>(10s Tick, Reminders, Toast, Jobs)"]
    API --> Phone["Phone Bridge<br/>(/api/phone/webhook + outbound + ntfy)"]
    Agent --> DB[("SQLite WAL<br/>data/sara.db")]
    Memory --> DB
    Scheduler --> DB
    Phone --> DB
```

---

## Quick Start

### 1. Prerequisites
- **Python 3.12+**
- **Ollama** (recommended for local LLM + embeddings):
  ```powershell
  ollama pull qwen2.5:7b
  ollama pull nomic-embed-text
  ```
- Install Python dependencies:
  ```powershell
  pip install -r requirements.txt
  ```

### 2. Launch SARA AGENT
Start using the launcher script:
```powershell
.\sara.bat
```
Or run Uvicorn directly:
```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Then open **http://127.0.0.1:8000** in your browser.

### 3. Run as a Persistent Windows Background Service (Optional)
To keep reminders, scheduled jobs, and Phone Bridge active even after closing your terminal or browser:
```powershell
.\install_background_service.bat
```

---

## Phone Bridge (SMS & Notifications)

1. Open **Settings → Phone Sync** in the SARA HUD.
2. Copy your local **Webhook URL** (`http://<LAN_IP>:8000/api/phone/webhook`), **Outbound Poller** (`http://<LAN_IP>:8000/api/phone/outbound`), and **`X-Sara-Phone-Token`** header.
3. On your Android phone (using **MacroDroid**, **Tasker**, or **Termux**), forward incoming SMS/notifications via `POST` to the Webhook URL with the `X-Sara-Phone-Token` header, and poll the Outbound URL for queued replies.
4. *(Optional)* Add an **`ntfy` Push Topic URL** in **Phone Sync** to receive instant mobile push alerts when background reminders fire.
5. You can rotate your pairing token anytime with one click (`Rotate Token`).

---

## QLoRA Fine-Tuning Pipeline

SARA includes a dedicated fine-tuning pipeline in `training/` to train custom local QLoRA adapters for tool calling, real-time currency queries, coding tasks, and conversational voice replies:

```powershell
# 1. Set up training environment
.\training\setup_train_env.ps1

# 2. Generate ChatML training dataset (training/data/sara_train.jsonl)
python training/prepare_sara_dataset.py

# 3. Train QLoRA adapter with Unsloth
python training/train_sara_qlora.py
```

---

## Tests & Benchmarks

Run the full test suite (14 tests covering API endpoints, Security Shield headers, Phone Bridge auth, currency conversion, persistent scheduler, TTS, and memory search):

```powershell
python -m unittest discover -s tests -v
```

Run the SQLite + memory performance benchmark:

```powershell
python bench/bench_jarvis.py --memories 5000 --tasks 2000
```

---

## Configuration

Copy `.env.example` to `.env` to tune runtime behavior:

| Variable | Default | Effect |
|---|---|---|
| `OLLAMA_KEEP_ALIVE` | `30m` | Keeps the local model resident in memory between prompts |
| `OLLAMA_NUM_CTX` | `4096` | KV cache context size |
| `OLLAMA_EMBED_TIMEOUT_SECONDS` | `10` | Embedding timeout before local n-gram fallback |
| `JARVIS_PREWARM` | `1` | Pre-loads chat & embedding models in the background on startup |
| `JARVIS_MEMORY_VECTOR_LIMIT` | `20000` | Maximum memories scanned for vector similarity recall |
