# Connecting Plane & Adding New Apps / Features to SARA AGENT

SARA AGENT (`D:\SARA`) includes a native **Plane Web App Bridge & Local Clone** (`app/services/plane_bridge.py`) plus a clean 5-layer extension pattern so you can connect any external app, API, or agent capability without breaking security or the Android companion.

---

## Part 1 — Step-by-Step: Connect Plane Web App (`app.plane.so` or Self-Hosted)

SARA supports **two modes** out of the box:
1. **Local Clone Mode (Default, 100% Offline):** Works even with zero internet or no Plane server running. Every SARA task can be imported, created, tracked (`backlog -> todo -> in_progress -> done`), and auto-categorized into 8 smart buckets (`Engineering`, `Bug & Fixes`, `Voice & AI`, `Mobile & APK`, `UI & Design`, `Security & Firewall`, `Ops & Release`, `Personal`).
2. **Live Plane API Mode:** Bi-directionally pulls remote Plane issues and pushes new local work items to your Plane workspace.

### Step 1: Get Your Plane Credentials
1. Log in to Plane (`https://app.plane.so` or your self-hosted Plane Docker instance, e.g. `http://192.168.1.50`).
2. Open **Profile Settings -> Personal Access Tokens -> Generate New Token** and copy your API key (`X-API-Key`).
3. Copy your **Workspace Slug** from the URL (`https://app.plane.so/<workspace-slug>/...`).
4. Open your target project -> **Project Settings** and copy its **Project UUID**.

### Step 2: Link Plane Inside SARA Settings
1. Open SARA in your browser (`http://127.0.0.1:8000`).
2. Go to **Settings & Specs -> Plane Link** (`#stab-plane`).
3. Fill in:
   - **Plane Base URL:** `https://api.plane.so` (HTTPS for cloud, or `http://127.0.0.1/...` / LAN IP for local self-hosted Docker).
   - **Workspace Slug:** your workspace slug.
   - **Project UUID:** your project ID.
   - **Plane API Key:** your token (stored locally in SQLite `settings` table).
4. Click **Save & Sync Plane**.

### Step 3: Manage & Categorize Works (Web, Voice, Chat & Android)
- **Web Dashboard (`Projects & Tasks` -> `Plane Work Clone & Categorizer`):**
  - Type a work item (e.g., `"Fix Android APK hotspot sync bug"`) -> SARA automatically tags it (`Mobile & APK` / `Bug & Fixes`), assigns sequence ID (`SARA-1`, `SARA-2`...), and updates state.
  - Click **Auto-Categorize** to import unlinked tasks and re-classify every work item across the 8 categories.
  - Click **Sync Plane** to pull/push against your remote Plane project.
- **Voice or Chat Commands:**
  - `"add plane work Harden firewall proxy rules"`
  - `"categorize my works"`
  - `"sync plane"`
  - `"list plane works"`
- **Android Companion (`Heavy / Ops` tab -> `Plane Categorized Works`):**
  - Add, categorize, and sync Plane works live from your phone over Wi-Fi/Hotspot.

---

## Part 2 — Step-by-Step: Add Any New App or Feature to SARA AGENT

Whenever you want to connect another tool (Notion, Linear, GitHub Enterprise, Home Assistant, n8n, custom REST API, etc.), follow this exact 5-step architecture in `D:\SARA`:

### Step 1: Add Persistence Schema (`D:\SARA\app\db.py`)
Add your new table and indexes inside `SCHEMA_SQL` in `app/db.py` (using `CREATE TABLE IF NOT EXISTS ...`). SQLite auto-migrates cleanly on server startup without wiping existing Boss data.

### Step 2: Build a Safe Service Adapter (`D:\SARA\app\services\<app_name>.py`)
- Put all external HTTP calls and business logic in its own module under `app/services/`.
- Validate outbound URLs (`https://...` or private RFC1918/loopback hosts only) to block SSRF.
- Include an **offline local fallback** so SARA stays functional when offline or if the external service is unreachable.

### Step 3: Expose REST Endpoints (`D:\SARA\app\routers\sections.py` or a new router)
- Add Pydantic request models (`BaseModel`) and FastAPI routes under `/api/<app_name>/*`.
- Notice that `app/main.py` automatically enforces `PhoneProxySecurityMiddleware` on LAN/phone traffic and localhost-only rules where needed.

### Step 4: Register an LLM Tool & Deterministic Command (`D:\SARA\app\tools.py` + `D:\SARA\app\llm.py`)
1. In `app/tools.py`:
   - Add a JSON tool schema entry in `OLLAMA_TOOLS_SCHEMA`.
   - Classify its safety tier in `LEVEL1_TOOLS` (read-only), `LEVEL2_TOOLS` (normal edits/tasks), or `LEVEL3_TOOLS` (destructive/external actions requiring explicit approval in the Security Vault).
   - Add execution logic inside `ToolExecutor._dispatch()`.
2. In `app/llm.py`:
   - Add a fast regex/keyword handler in `_try_direct_command()` so voice/chat triggers run in <20ms deterministically without waiting on a large LLM round-trip.

### Step 5: Sync Desktop UI, Android UI & Tests
1. **Desktop UI (`D:\SARA\static\index.html` + `D:\SARA\static\app.js`):** Add minimal monochrome cards matching the dark HUD aesthetic and bump the cache query version (`?v=proXX`).
2. **Android Companion (`D:\SARA\android-app\www\index.html` + `app.js`):** Mirror key actions under the mobile tabs, then run `npm run cap:sync` inside `D:\SARA\android-app`.
3. **Tests & Self-Check Harness:**
   - Add backend tests in `D:\SARA\tests\test_jarvis.py` (`python -m unittest discover -s tests -v`).
   - Add Android smoke tests in `D:\SARA\android-app\tests\test_android_app.mjs` (`npm test`).
   - Run `/api/pro/harness/run` (or **Pro Studio -> Run Harness**) to verify 100% pass rate before pushing to `main` and `android-app-release`.
