# Smriti

**Voice medicine reminders in Hindi, Telugu and Kannada that tell family when to call.**

Built for the Sarvam Year-End Hackathon (Track: Call Family More).

**Live:** https://smriti-luel.onrender.com

The free Render service sleeps when unused, so the first load can take up to a minute.

## The problem

An alarm rings and gets dismissed, and the family still doesn't know whether the medicine was taken. Smriti asks the question aloud in the elder's language, listens to the answer and shows the family what happened.

## Features

- **Voice reminders** in Hindi (`hi-IN`), Telugu (`te-IN`) and Kannada (`kn-IN`).
- **Elder page** (`/elder`): large high-contrast buttons, spoken reminder, voice recording, spoken confirmation, and safe fallback to `unclear` whenever speech recognition or classification is uncertain.
- **Family dashboard** (`/family`): add or remove medicines, set times and the elder's phone number, see today's doses with status and heard text, trigger **Remind now**, and call the elder on not-taken, unclear or missed doses.
- **Accounts and privacy controls** (`/login`, `/privacy`): email/password accounts, per-account data isolation, data export, password change, and account deletion.
- **Android app** (`android/`): optional thin WebView shell that schedules closed-app voice alarms, syncs schedules and reminder WAVs in the background, and retries reminders until answered.
- **Production hardening**: revocable DB-backed sessions, CSRF protection, CSP/security headers, upload validation, rate limits, retention cleanup, hidden API docs, and health checks.

## How it works

1. The family creates an account and adds medicines and times on the Family Dashboard, then chooses the elder's language.
2. On `/elder`, the phone speaks the reminder (or the Android app speaks the saved reminder audio at medicine time).
3. The elder taps **Speak** and answers in their own words.
4. The reply is transcribed and classified as **taken**, **later**, **not taken**, or **unclear**. A dose becomes **missed** if it is still not taken after 30 minutes.
5. When a dose is not taken, unclear or missed, the dashboard offers **Call now** if `elder_phone` is saved.

A dose is marked **taken** only on a clear yes from the elder. Doubt, silence or errors always become **unclear**.

## Sarvam products

| Product | Model | Used for |
|---|---|---|
| Bulbul | `bulbul:v3` | Speaking reminders and confirmations |
| Saaras | `saaras:v4` | Turning recorded replies into text |
| Sarvam 105B | `sarvam-105b-conversations` | Classifying a reply into one of the four labels |

All Sarvam HTTP calls live in [`app/sarvam.py`](app/sarvam.py). The browser and Android app never see the Sarvam API key.

## Architecture

```text
Browser (/login, /elder, /family, /privacy)
   │ HTTPS, HttpOnly session cookie
   ▼
FastAPI (app/main.py) ──► SQLite locally/tests, Neon Postgres in production (app/db.py)
   │
   └──► Sarvam APIs: TTS, speech-to-text, reply classification (app/sarvam.py)

Android app (android/) ──► WebView + JobScheduler sync + AlarmService
```

- **Backend:** Python 3.11+, FastAPI, SQLite locally/tests and Postgres in production (`DATABASE_URL`), plain HTML/CSS/JS in `app/static/`.
- **Android:** Kotlin with Gradle, minimum SDK 26, no extra third-party libraries beyond the existing Android template dependencies (`android/`).
- **CI:** GitHub Actions runs the mocked backend tests and browser JavaScript syntax checks (`.github/workflows/ci.yml`).

## Safety and privacy

- A failed, empty or unexpected classification becomes **unclear**, never **taken**.
- Smriti is a reminder aid only, **not medical advice**. It never suggests, changes or explains medicines or doses.
- Voice recordings are processed in memory for the request and are not saved as files.
- Passwords are stored only as salted PBKDF2 hashes. Session cookies are `HttpOnly`, `SameSite=Lax`, and `Secure` on HTTPS; sessions are database-backed, expire, and are revoked on logout or account deletion.
- Each account owns only its own medicines, settings and doses. Unsafe requests require same-origin CSRF checks, and responses send CSP and security headers. API docs endpoints (`/docs`, `/redoc`, `/openapi.json`) are disabled.
- Account data can be exported or deleted from the dashboard. Dose history older than 90 days and expired sessions are purged on startup.
- Cached TTS WAV files are plaintext on disk for up to 30 days (`0600` permissions); set `SMRITI_TTS_CACHE=0` to disable caching.
- Get permission before recording or filming anyone. Do not enter real personal or health data on a public demo link; self sign-up is open.

## Quick start (local)

Requirements: Python 3.11+ and a virtual environment. See [SETUP.md](SETUP.md) for Windows details.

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

`APP_SECRET` must be at least 32 characters or auth endpoints fail closed with HTTP 500. Run the app:

```powershell
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`. Create an account on `/login`, open `/elder` on a phone/browser for the elder, and `/family` on another device for the family.

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `SARVAM_API_KEY` | Yes for voice/API calls | Server-side Sarvam API key |
| `APP_SECRET` | Yes | Signs session/cache keys; **minimum 32 characters** |
| `COOKIE_SECURE` | Production: `true` | Keep `false` locally on HTTP; if unset, enabled automatically for HTTPS requests |
| `DATABASE_URL` | Production: yes | Neon/Postgres connection string; empty uses local `smriti.db` |
| `TRUST_PROXY_HEADERS` | Render: `true` | Trust `X-Forwarded-For` only behind a trusted reverse proxy |
| `PUBLIC_ORIGIN` | Optional | Canonical public origin, e.g. `https://smriti-luel.onrender.com` |
| `SMRITI_TTS_CACHE` | Optional (`1`) | Set `0` to disable the plaintext TTS disk cache |

## Tests

Tests never call the real Sarvam API; `app/sarvam.py` is mocked.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Browser JavaScript syntax checks (Node):

```powershell
node --check app\static\login.js
node --check app\static\elder.js
node --check app\static\family.js
```

Android unit tests and debug APK:

```powershell
cd android
.\gradlew.bat testDebugUnitTest assembleDebug
```

## Android app

See [docs/ANDROID.md](docs/ANDROID.md) for build and phone testing details.

- Build output: `android\app\build\outputs\apk\debug\app-debug.apk`
- Default server URL: `https://smriti-luel.onrender.com`; override with an HTTPS URL via `SMRITI_BASE_URL` (environment variable or Gradle property).
- Release signing uses `SMRITI_KEYSTORE`, `SMRITI_KEYSTORE_PASSWORD`, `SMRITI_KEY_ALIAS`, and `SMRITI_KEY_PASSWORD`; never commit keystores.
- The app enforces HTTPS, same-origin WebView navigation, microphone permission only for the configured origin, authenticated alarm launch intents, WAV validation, and cleanup of cached alarms/audio on logout or `401`.
- Install the debug APK by copying it to the phone over USB/MTP, downloading it from Google Drive, serving it briefly over local Wi-Fi, or attaching it to a GitHub Release. On the phone, allow **Install unknown apps** for the browser/Files app. Debug APKs show a Play Protect warning; tap **Install anyway**.
- Closed-app alarm behavior (including lock-screen reply and audio playback) must be verified on a real phone with battery optimization set to unrestricted.

## Deploy on Render

The repository includes [`render.yaml`](render.yaml) configured for:

- Build: `pip install -r requirements.txt`
- Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Health check: `/health` (`{"ok": true}`, or `503` when storage is unavailable)
- `COOKIE_SECURE=true`, `TRUST_PROXY_HEADERS=true`
- Secrets set in the Render dashboard (`sync: false`): `SARVAM_API_KEY`, `APP_SECRET`, `DATABASE_URL`, optional `PUBLIC_ORIGIN`

Use a Neon Postgres connection string with `?sslmode=require` for `DATABASE_URL`. After deployment, confirm `/health`, `/privacy`, account export/password change/deletion, hidden docs returning `404`, and response security headers. See [SETUP.md](SETUP.md) for the full deployment and operations checklist.

> If upgrading from the old shared-PIN version: existing stateless cookies are rejected after this release, so signed-in users must sign in again. Existing shared-PIN demo rows/settings are removed on startup; `APP_PIN` is no longer used.

## Project layout

```text
app/
  main.py          FastAPI routes, auth, security middleware, validation
  db.py            SQLite/Postgres storage, sessions, accounts, retention
  doses.py         Dose state machine
  languages.py     Hindi/Telugu/Kannada text and UI labels
  sarvam.py        All Sarvam API calls, retries and TTS cache
  static/          login, elder, family, privacy pages and browser JS/CSS
tests/             Mocked backend, database, security and static tests
android/           Kotlin Android app and unit tests
docs/              PRD, setup/playbook, Android guide, progress, open questions
.github/workflows/ CI workflow
render.yaml        Render Blueprint
```

## Docs

- [SETUP.md](SETUP.md): local setup, Render deployment, manual and operations checks
- [docs/PRD.md](docs/PRD.md): product and technical spec
- [docs/ANDROID.md](docs/ANDROID.md): Android build, security notes and test checklist
- [docs/PROGRESS.md](docs/PROGRESS.md): change log
- [docs/QUESTIONS.md](docs/QUESTIONS.md): resolved/outstanding decisions

## Known limits

- **One account per family.** Multiple family members cannot share one elder profile yet; the elder signs in with the same account.
- The browser `/elder` page must stay open with the screen on. Use the Android app for reminders that ring with the app closed.
- Rate limits are in-memory per process; use a shared store (for example Redis) before running multiple workers or instances.
- Voice testing is limited and has not been done with a wide range of elderly speakers.
- Times use India time (`Asia/Kolkata`).
- Self sign-up is open on the public deployment. Add invite controls and a formal privacy review before handling real personal or health data.

## Next

Invite-only sign-up, shared family access/linking codes for the elder's device, and phone calls for elders without smartphones.
