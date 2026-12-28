# SARA AGENT MK-VI — Android Companion

Minimal OLED Matte (`#05080F`, Cyan `#38BDF8`, Emerald `#34D399`) companion app synced live with the desktop SARA MK-VI backend over Wi-Fi / Hotspot LAN (`WebSocket` + REST + token/proxy hardening).

## UI/UX Designs

| MK-VI Concept | Live Rendered Companion |
|:---:|:---:|
| ![Mobile Concept](../docs/images/sara-mk6-mobile-concept.jpg) | ![Mobile Live](../docs/images/sara-mk6-mobile-live.png) |

## Included MK-VI Screens & Features
- **Main Chatspace & Voice Core (`en-US` / `ta-IN`):** Low-latency voice commands + quick command chips (`/tasks`, `/usd→inr`, `/web`, `/git`, `/phone`).
- **Online Safety & Security Shield:** Scans suspicious URLs, lookalike phishing domains, and SMS OTP/UPI/AnyDesk scam lures offline via `/api/safety/*`.
- **Money Basics (`50/30/20`) & Finance Logger:** Live Needs/Wants/Savings split, 5Y SIP projection, and expense logging synced with PC.
- **Model Monitor & 10 GB Storage Guard (`Node` Tab):** Live `tok/s` speed pill, PC GPU/RAM ticker, One-Tap **Hot Backup PC**, **AES-256 Vault**, **Eco-Mic + RAM**, and **Deep Sweep**.
- **Guild PC ↔ Phone Live Channel:** Direct command & message channel (`⚔ GUILD`) over WebSocket.

## Test & Capacitor Sync
```powershell
npm test
npm run cap:sync
```
