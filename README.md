<div align="center">

# SARA // MK-VI — Spatial Voice HUD, 6-Pillar AI Security & Mobile Companion

**Local-First AI Command Center with Holo/Stealth/Terminal Themes, MCP JSON-RPC Server, LLM Evaluation & Security Shield, Live RTX 4050 Model Monitoring, Money Basics & Offline Online Safety**

![Python](https://img.shields.io/badge/Python-3.12-0055FF?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-MCP_%2B_WS-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![Ollama](https://img.shields.io/badge/Model-sara--voice_%2B_Qwen2.5-1D2B3D?style=for-the-badge)
![Android](https://img.shields.io/badge/Android-Capacitor_MK--VI-34D399?style=for-the-badge&logo=android&logoColor=black)
![Security](https://img.shields.io/badge/Security_Review-Grade_A%2B_8%2F8-15803D?style=for-the-badge)

[System UI/UX](#1-system-app-uiux--mk-vi-spatial-hud) • [Android MK-VI](#2-android--mobile-mk-vi-companion) • [6 Engineering Pillars](#6-core-engineering-pillars) • [Quick Start](#quick-start) • [Fine-Tuning & Optimization](#qlora--fast-model-optimization) • [Tests](#tests--benchmarks)

<br />

<img src="docs/images/sara-command-hud.png" alt="SARA MK-VI Desktop System Command HUD" width="100%" />

</div>

---

## Visual Tour (System App & Android Companion Designs)

### 1. System App UI/UX — MK-VI Spatial HUD
Redesigned for high-signal clarity (`Command`, `Security & MCP`, `Model Monitor`, `Money Basics`, `Online Safety`, `Agents`, `Memory`, `Dev Studio`, `Settings`), featuring **3 selectable themes** (`Holo Cyan`, `Matte Stealth`, `Phosphor Terminal`), **Zen Focus Mode**, **Unified Junk & Cache Sweep**, and a compact 6-pillar live KPI strip.

<img src="docs/images/sara-mk6-desktop-concept.jpg" alt="SARA MK-VI System UI/UX Concept" width="100%" />

#### Security, LLM Eval, MCP Server & Online Safety (`#view-pillars`)
<img src="docs/images/sara-mk6-security-mcp.png" alt="Security Review, MCP Server, LLM Eval & Online Safety" width="100%" />

#### Live Model Monitoring & NVIDIA RTX 4050 Telemetry (`#view-monitor`)
<img src="docs/images/sara-mk6-model-monitor.png" alt="Model Monitoring and RTX 4050 Telemetry" width="100%" />

---

### 2. Android & Mobile MK-VI Companion (`android-app/`)
Synced OLED matte MK-VI design (`#05080F`, cyan `#38BDF8`, emerald `#34D399`) with live `tok/s` model telemetry, interactive **Online Safety URL/SMS Phishing Shield**, **Money Basics 50/30/20** planner, **Plane Categorizer**, **Guild Live PC↔Phone Chat**, and one-tap **Deep Sweep**.

| UI/UX Concept | Live Synced Mobile Screen |
|:---:|:---:|
| <img src="docs/images/sara-mk6-mobile-concept.jpg" alt="SARA MK-VI Mobile UI/UX Concept" width="320" /> | <img src="docs/images/sara-mk6-mobile-live.png" alt="SARA MK-VI Live Mobile Companion" width="460" /> |

---

## 6 Core Engineering Pillars

| Pillar | Capabilities & Endpoints |
|---|---|
| **1. `llm-evaluation`** | Automated scoring across replying (English & Tamil bilingual), code generation, tool selection, context recall, security, and safety (`POST /api/eval/run`, `GET /api/eval/history`, persisted in SQLite `llm_evaluations`). |
| **2. `llm-security-review`** | Prompt-injection & chat-template delimiter shield (`scan_prompt_injection`), API-key/token redactor (`redact_secrets`), indirect RAG/web sanitizer, zero raw shell tool schema, Level-3 confirmation firewall, AES-256-GCM vault (`GET /api/security/llm-review`, `POST /api/security/scan-prompt`). |
| **3. `mcp-server-development`** | Standards-compliant Model Context Protocol JSON-RPC 2.0 server (`app/mcp_server.py`) over **HTTP (`POST /mcp`)** and **stdio (`python -m app.mcp_server`)**, exposing 37 safe L1/L2 tools with Level-3 destructive isolation (`GET /api/mcp/info`). |
| **4. `model-monitoring`** | Per-inference telemetry instrumentation (`model_telemetry` table) tracking `tok/s`, `p50`/`p95` latency, error/fallback rates, and live Ollama `/api/ps` VRAM residency (`GET /api/monitoring/models`). |
| **5. `money-basics`** | Interactive **50/30/20** Needs/Wants/Savings planner, 6-month emergency fund runway calculator, compound/SIP wealth projection, and spend health checks (`GET /api/finance/money-basics`, `money_basics_advisor` LLM tool). |
| **6. `online-safety`** | Offline-first phishing URL & punycode/lookalike scanner, OTP/UPI/KYC/AnyDesk scam SMS analyzer, and zero-storage local password entropy analyzer (`POST /api/safety/check-url`, `POST /api/safety/check-message`, `POST /api/safety/password-hygiene`). |

---

## Key Desktop & Phone Features

- **Eco-Mic & Ultra-Low-RAM Daemon:** `sara_launcher.pyw` runs breakaway background service at ~73–80 MB idle RSS with `on_demand_eco` voice trigger (`Alt+Space`, `Ctrl+M`, or in-app `"voice"`).
- **Unified Junk, Log & Ollama Eviction Sweep:** `POST /api/system/cache-sweep` trims oversized logs, clears temp `.wav`/`.tmp`/old screenshots, vacuums SQLite WAL, unloads idle Whisper/Piper, and evicts Ollama VRAM (`keep_alive=0`).
- **Local Document & PDF Semantic RAG:** Private FTS5 + `nomic-embed-text` indexing for `.pdf`, `.md`, `.txt`, `.py`, `.csv`.
- **10 GB Storage Guard & Encrypted Vault:** Monitors active model/data footprint against a 10 GB budget with atomic hot-backups and AES-256-GCM archives.
- **Google Workspace & Plane Bridge:** Optional OAuth Gmail/Calendar sync and Plane cloud/local categorized work tracking.

---

## Quick Start

### 1. Prerequisites & Launch
```powershell
ollama pull qwen2.5:7b
ollama pull nomic-embed-text
pip install -r requirements.txt
ollama create sara-voice -f training\Modelfile.sara-voice
.\sara.bat
```
Open **http://127.0.0.1:8000** (or mobile companion at **http://127.0.0.1:8000/mobile**).

### 2. Android Companion Setup
See **[docs/ANDROID_PRO_SETUP.md](docs/ANDROID_PRO_SETUP.md)** or build directly from `android-app/`:
```powershell
cd android-app
npm test
npm run cap:sync
```

---

## QLoRA & Fast Model Optimization

- `training/prepare_sara_dataset.py` builds 2,050+ balanced ChatML tool-calling & security-refusal examples in `training/data/sara_train.jsonl`.
- `training/Modelfile.sara-voice` layers tuned fast parameters (`temperature 0.2`, `top_p 0.85`, `num_predict 384`, `num_ctx 4096`) directly onto `qwen2.5:7b` weights with **0 MB extra disk overhead**.
- Full QLoRA script for RTX 4050 (`6 GB` VRAM): `python training/train_sara_qlora.py`.

---

## Tests & Benchmarks

```powershell
# Desktop & API suite (31 tests)
python -m unittest discover -s tests -v

# Android Companion suite (3 tests)
cd android-app && npm test
```
