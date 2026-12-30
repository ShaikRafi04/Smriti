# Smriti

**Voice-first medicine reminders in Kannada, Hindi, and Telugu—with locked-screen Android alarms and one-tap family escalation.**

[![Live Demo](https://img.shields.io/badge/Live-smriti--luel.onrender.com-3a3fc4?style=flat-square)](https://smriti-luel.onrender.com)
[![Track](https://img.shields.io/badge/Sarvam_Hackathon-Call_Family_More-e8702a?style=flat-square)](#sarvam-ai-integration)
[![Backend](https://img.shields.io/badge/Backend-FastAPI_%2B_Neon_Postgres-0b4a1e?style=flat-square)](#architecture)
[![Mobile](https://img.shields.io/badge/Android-Native_Kotlin-171a3a?style=flat-square)](#native-android-companion)

**Live App:** [https://smriti-luel.onrender.com](https://smriti-luel.onrender.com) *(Render free tier sleeps when idle — allow ~30–60 seconds on the first load)*

**Demo Video:** *[Demo link](https://drive.google.com/file/d/1NMlHpV-hQvfwDbIJEsecBdkyqJ0NCl4z/view)*

**Setup Guide:** [SETUP.md](SETUP.md)

---

## The Problem

Most medicine reminder apps assume the person holding the phone reads English, taps small controls, and never dismisses a silent alarm by mistake. For aging parents living away from their children, an alarm rings, gets swiped away, and the family still has no idea whether the dose was actually taken.

**Smriti** closes that loop: it speaks the reminder aloud in the elder's own language, listens to their natural spoken reply, updates the family dashboard automatically, and tells the family **exactly when to call**.

---

## Key Features

- **Multilingual Voice Reminders:** Natural spoken reminders and confirmations in **Kannada (`kn-IN`)**, **Hindi (`hi-IN`)**, and **Telugu (`te-IN`)**.
- **Locked-Screen & Offline Android Companion:** Native Kotlin app rings and speaks aloud even when the screen is locked, the app is swiped away, or the phone is briefly offline.
- **High-Contrast Elder View (`/elder`):** Oversized, single-tap controls built for older eyes—no menus, forms, or English navigation required.
- **Live Family Dashboard (`/family`):** Add medicines, schedules (IST), language preferences, and the elder's phone number. Polls every 10 seconds with real-time dose status and the exact heard transcript.
- **Automatic Retries & Safety Escalation:** Unanswered doses retry every 5 minutes (up to 3 attempts) before marking **missed** at the 30-minute cutoff. Any `not_taken`, `unclear`, or `missed` dose surfaces an alert card with a one-tap **Call now** button.
- **Fail-Safe Intent Classification:** Ambiguous replies, background noise, or API errors always resolve to `unclear`—never falsely marked `taken`.
- **Account & Privacy Controls:** Email/password accounts, per-account data isolation, data export, password change, and account deletion from the dashboard, plus a privacy notice at `/privacy`.

---

## How It Works

1. **Schedule once (`/family`):** A family member signs in on the web dashboard, selects Kannada, Hindi, or Telugu, adds medicines and times (IST), and optionally saves the elder's phone number.
2. **Sync & pre-cache:** Smriti generates spoken reminder audio with Sarvam Bulbul (cached server-side by SHA-256) and syncs both schedules and validated WAV audio to the elder's Android phone.
3. **Spoken reminder at dose time:** The Android companion triggers an exact alarm (`AlarmManager`) and plays the reminder aloud over the alarm audio stream—even on a locked screen or offline. *(Web-only testing is also supported by keeping `/elder` open.)*
4. **One-tap voice reply:** Tapping **Reply** opens `/elder`. The elder taps **Speak** and answers naturally in their own words.
5. **Transcribe, classify & confirm:** Saaras transcribes the reply in memory (discarding the audio immediately), Sarvam 105B classifies it into `taken`, `later`, `not_taken`, or `unclear`, and Bulbul plays a brief spoken confirmation.
6. **Dashboard update or call prompt:** Within 10 seconds, `/family` displays the new status and heard transcript while Android cancels any pending 5-minute retries. If the dose is `not_taken`, `unclear`, or `missed`, the dashboard highlights **Call now**.

---

## Architecture

```text
┌──────────────────────┐        ┌──────────────────────────────────────────┐
│  Family Browser      │        │  Elder Device                            │
│  /family (Web UI)    │        │  • Native Kotlin Android App (Offline    │
│  • Schedules & IST   │        │    WAV cache + AlarmManager + Service)   │
│  • 10s live refresh  │        │  • /elder high-contrast voice UI         │
│  • Call now alerts   │        └────────────────────┬─────────────────────┘
└──────────┬───────────┘                             │ HTTPS + Session Cookie
           │ HTTPS + Session Cookie                  │
           ▼                                         ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                       FastAPI Backend (Render)                           │
│  • PBKDF2 auth + DB-backed revocable HttpOnly sessions + rate limits     │
│  • Dose scheduler, 5-min retry logic, 30-min missed cutoff               │
│  • SHA-256 server-side TTS cache & in-memory STT pipeline                │
│  • CSRF protection, CSP/security headers, upload validation, retention   │
└───────────────────┬────────────────────────────────────┬─────────────────┘
                    │                                    │
                    ▼                                    ▼
   ┌────────────────────────────────┐   ┌──────────────────────────────────┐
   │  Database                      │   │  Sarvam AI APIs (Server-side)    │
   │  • Neon Postgres (Production)  │   │  • Bulbul (bulbul:v3)            │
   │  • SQLite (Local dev & tests)  │   │  • Saaras (saaras:v4)            │
   └────────────────────────────────┘   │  • Sarvam 105B (conversations)   │
                                        └──────────────────────────────────┘
```

---

## Sarvam AI Integration

All Sarvam API calls execute strictly on the backend in [`app/sarvam.py`](app/sarvam.py); `SARVAM_API_KEY` is never exposed to clients.

| Product | Model | Endpoint & Configuration | Role in Smriti |
|---|---|---|---|
| **Bulbul** | `bulbul:v3` | `/text-to-speech` · speaker `shubh` · `kn-IN`, `hi-IN`, `te-IN` | Generates spoken medicine reminders and confirmation replies. Responses are SHA-256 cached on the server and synced to Android for offline playback. |
| **Saaras** | `saaras:v4` | `/speech-to-text` · mode `transcribe` · up to 10s audio | Transcribes the elder's spoken reply in memory (audio is discarded immediately) and surfaces the exact heard transcript on `/family`. |
| **Sarvam 105B** | `sarvam-105b-conversations` | `/v2/chat/completions` · `temperature: 0` | Classifies the multilingual transcript into `taken`, `later`, `not_taken`, or `unclear`. Defaults to `unclear` on any uncertainty or failure. |

**Tested real-world edge case:**

> Input: `"कल लिया था, आज नहीं लिया"` *(I took it yesterday, not today)* → Classified as **`not_taken`**.

---

## Native Android Companion

Browser tabs cannot reliably ring once closed or when a phone screen locks. The native Kotlin companion app in `android/` solves background delivery for real daily use:

- **Exact, locked-screen alarms (`Alarms.kt`, `AlarmService.kt`):** Schedules reminders via `AlarmManager.setAlarmClock` and plays audio through a foreground `AlarmService` on `USAGE_ALARM`, cutting through locked screens and background restrictions.
- **Offline audio reliability (`Sync.kt`, `Wav.kt`):** Pre-fetches Bulbul WAV reminders and validates RIFF/WAVE headers atomically before writing to local storage so reminders never fail mid-ring when Wi-Fi drops.
- **Authenticated background sync (`MainActivity.kt`, `Sync.kt`, `SyncJobService.kt`):** Flushes Android `CookieManager` immediately after web AJAX logins so background schedule and audio syncs stay authenticated. JobScheduler keeps schedules and cached audio fresh.
- **Hardened WebView & alarms (`WebSecurity.kt`, `MainActivity.kt`, `Alarms.kt`):** Enforces HTTPS (`SMRITI_BASE_URL` override), restricts navigation to the configured origin, validates alarm-open tokens, and cleans up cached alarms/audio on logout or `401`/account change.
- **Smart retry cancellation:** Automatically cancels queued 5-minute alarm retries as soon as a dose is answered, preventing nagging alarms after the elder replies.

See [docs/ANDROID.md](docs/ANDROID.md) for build, signing, and on-phone testing details.

---

## Security, Privacy & Safety

- **Zero audio retention:** Elder voice recordings are transcribed in memory and discarded immediately after classification—no raw audio is stored on disk or in the database. See `/privacy` (`app/static/privacy.html`).
- **Fail-safe classification:** Any malformed response, network error, or ambiguous spoken reply becomes `unclear` (triggering family review), never `taken`.
- **Account isolation & auth hardening:**
  - Salted PBKDF2 password hashing and DB-backed revocable `HttpOnly` session cookies (`SameSite=Lax`; `Secure` on HTTPS). Logout, password change, and account deletion revoke sessions.
  - Per-account multi-tenant isolation (each account accesses only its own medicines, settings, and doses).
  - Same-origin CSRF checks on unsafe requests, security headers/CSP, request size limits, upload MIME/duration validation, brute-force protection on failed login attempts, and hourly caps on voice uploads per account.
  - Account data export (`GET /api/account/export`), password change, and account deletion in the dashboard. Data older than 90 days and expired sessions are purged on startup.
  - API docs endpoints (`/docs`, `/redoc`, `/openapi.json`) are disabled in production.
- **TTS cache:** Spoken audio is cached in plaintext on disk for up to 30 days with restrictive permissions (`0700`/`0600`); set `SMRITI_TTS_CACHE=0` to disable caching.
- **Server-only secrets:** `SARVAM_API_KEY`, `DATABASE_URL`, and `APP_SECRET` live strictly in backend environment variables. `APP_SECRET` must be at least 32 characters; auth fails closed (`500`) otherwise.

> **Disclaimer:** Smriti is a reminder aid, not a medical device or medical advice. It never suggests, changes, or explains medicines or doses. Speech recognition and language models can still make mistakes; always verify critical medications directly.

---

## Try It Live

1. Open [https://smriti-luel.onrender.com/login](https://smriti-luel.onrender.com/login) and create an account *(open self sign-up; please use sample/non-sensitive data)*.
2. On **`/family`**, choose Kannada, Hindi, or Telugu, add a medicine (e.g., `BP Tablet, after food`), and optionally save a phone number to enable the **Call now** button.
3. Open **`/elder`** on a phone or second browser tab (signed into the same account), tap **Start**, and grant microphone permission.
4. Back on **`/family`**, click **Remind now** to trigger an immediate spoken reminder.
5. Tap **Speak** on `/elder`, reply naturally in the selected language, hear the Bulbul confirmation, and watch `/family` update automatically with the status and heard transcript.

---

## Repository Structure

```text
Smriti/
├── app/
│   ├── main.py              # FastAPI routes, auth, security middleware, validation
│   ├── db.py                # Neon Postgres (DATABASE_URL) + SQLite persistence layer
│   ├── sarvam.py            # Sarvam Bulbul, Saaras, and Sarvam 105B client + TTS cache
│   ├── doses.py             # Dose state machine
│   ├── languages.py         # Kannada, Hindi, and Telugu prompts & UI copy
│   └── static/              # Plain HTML/CSS/JS (/login, /family, /elder, /privacy)
├── android/                 # Native Kotlin companion app (Gradle) and unit tests
│   └── app/src/main/...     # MainActivity.kt, Alarms.kt, AlarmService.kt, Sync.kt, Schedule.kt, WebSecurity.kt, Wav.kt, SyncJobService.kt
├── tests/                   # Mocked backend, security, frontend static, and classification tests
├── docs/                    # PRD, ANDROID, PROGRESS, QUESTIONS
├── .github/workflows/ci.yml # CI: pytest + browser JS syntax checks
├── render.yaml              # Render Blueprint
├── SETUP.md                 # Environment variables, local run & deployment instructions
└── README.md
```

---

## Local Development & Testing

See **[SETUP.md](SETUP.md)** for full environment setup and manual verification steps.

### Quick start

Requirements: Python 3.11+ and a virtual environment.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` (never commit it):

```dotenv
SARVAM_API_KEY=your_real_key
APP_SECRET=<64-character random hex string>
COOKIE_SECURE=false
```

Generate a secret with:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Run locally:

```powershell
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`. Create an account on `/login`, open `/elder` on a phone/browser for the elder, and `/family` on another device for the family.

### Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `SARVAM_API_KEY` | Yes for voice/API calls | Server-side Sarvam API key |
| `APP_SECRET` | Yes | Signs session/cache keys; **minimum 32 characters** |
| `COOKIE_SECURE` | Production: `true` | Keep `false` locally on HTTP; if unset, enabled automatically for HTTPS requests |
| `DATABASE_URL` | Production: yes | Neon/Postgres connection string (use `?sslmode=require`); empty uses local `smriti.db` |
| `TRUST_PROXY_HEADERS` | Render: `true` | Trust `X-Forwarded-For` only behind a trusted reverse proxy |
| `PUBLIC_ORIGIN` | Optional | Canonical public origin, e.g. `https://smriti-luel.onrender.com` |
| `SMRITI_TTS_CACHE` | Optional (`1`) | Set `0` to disable the plaintext TTS disk cache |

### Run the test suite

Tests run against local SQLite and mock external Sarvam calls (no API credits consumed):

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Browser JavaScript syntax checks (Node):

```powershell
node --check app\static\login.js
node --check app\static\elder.js
node --check app\static\family.js
```

### Build the Android companion APK

Requires Android Studio / JDK + Android SDK configured in `android/`:

```powershell
cd android
.\gradlew.bat testDebugUnitTest assembleDebug
# Output: android\app\build\outputs\apk\debug\app-debug.apk
```

- Default server URL: `https://smriti-luel.onrender.com`; override with an HTTPS URL via `SMRITI_BASE_URL` (environment variable or Gradle property).
- Release signing uses `SMRITI_KEYSTORE`, `SMRITI_KEYSTORE_PASSWORD`, `SMRITI_KEY_ALIAS`, and `SMRITI_KEY_PASSWORD`; never commit keystores.
- Install the debug APK by copying it to the phone over USB/MTP, downloading it from Google Drive, serving it briefly over local Wi-Fi, or attaching it to a GitHub Release. On the phone, allow **Install unknown apps** for the browser/Files app. Debug APKs show a Play Protect warning; tap **Install anyway**.
- Closed-app alarm behavior (including lock-screen reply and audio playback) must be verified on a real phone with battery optimization set to unrestricted.

---

## Deploy on Render

The repository includes [`render.yaml`](render.yaml) configured for:

- Build: `pip install -r requirements.txt`
- Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Health check: `/health` (`{"ok": true}`, or `503` when storage is unavailable)
- `COOKIE_SECURE=true`, `TRUST_PROXY_HEADERS=true`
- Secrets set in the Render dashboard (`sync: false`): `SARVAM_API_KEY`, `APP_SECRET`, `DATABASE_URL`, optional `PUBLIC_ORIGIN`

Use a Neon Postgres connection string with `?sslmode=require` for `DATABASE_URL`. After deployment, confirm `/health`, `/privacy`, account export/password change/deletion, hidden docs returning `404`, and response security headers. See [SETUP.md](SETUP.md) for the full deployment and operations checklist.

> **Upgrade note:** Existing stateless cookies from the earlier shared-PIN version are rejected after this release, so signed-in users must sign in again once. Legacy shared-PIN settings/rows are removed on startup; `APP_PIN` is no longer used. If `APP_SECRET` is missing or shorter than 32 characters, auth endpoints fail closed with `500`.

---

## Known Limitations

- **Single shared account per family:** Both the family dashboard and the elder's device sign into the same account. Multi-caregiver invites and separate elder pairing codes are not implemented yet.
- **Web-only elder mode requires an open screen:** When using `/elder` in a mobile browser without the Android companion app, the tab must remain open with the screen awake. Use the native Android app for locked-screen and offline alarms.
- **Rate limits are in-memory per process:** Use a shared store (for example Redis) before running multiple workers or instances.
- **Database persistence:** Data persists across Render restarts when `DATABASE_URL` points to Neon Postgres; running without `DATABASE_URL` falls back to local SQLite and ephemeral storage on Render.
- **Timezone:** All medicine schedules currently operate in India Standard Time (IST).
- **Voice evaluation scope:** Real-world testing across diverse elderly voices, regional dialects, and noisy home environments is still early.
- **Public sign-up:** Self sign-up is open on the public deployment. Add invite controls and a formal privacy review before handling real personal or health data.

---

## Roadmap

- **One-time pairing codes & multi-family access:** Link an elder's device without sharing login credentials and allow multiple family members to monitor the same schedule.
- **Automated PSTN phone calls:** Outbound voice calls for elders using basic feature phones without smartphones.
- **Expanded Indian language support:** Additional regional languages supported by Sarvam Bulbul and Saaras.
- **Elderly-voice evaluation & prosody tuning:** Broader field testing with older adults across noisy environments and code-switched medicine names.
- **Invite-only sign-up and formal privacy review** before handling real personal or health data.
- **Signed Play Store release & iOS companion.**
