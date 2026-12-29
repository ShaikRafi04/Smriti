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
│  • Auth (PBKDF2 + signed HttpOnly cookies + rate limits)                 │
│  • Dose scheduler, 5-min retry logic, 30-min missed cutoff               │
│  • SHA-256 server-side TTS cache & in-memory STT pipeline                │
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

All Sarvam API calls execute strictly on the backend; `SARVAM_API_KEY` is never exposed to clients.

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
- **Offline audio reliability (`Sync.kt`):** Pre-fetches Bulbul WAV reminders and validates RIFF/WAVE headers atomically before writing to local storage so reminders never fail mid-ring when Wi-Fi drops.
- **Authenticated background sync (`MainActivity.kt`, `Sync.kt`):** Flushes Android `CookieManager` immediately after web AJAX logins so background schedule and audio syncs stay authenticated.
- **Smart retry cancellation:** Automatically cancels queued 5-minute alarm retries as soon as a dose is answered, preventing nagging alarms after the elder replies.

---

## Security, Privacy & Safety

- **Zero audio retention:** Elder voice recordings are transcribed in memory and discarded immediately after classification—no raw audio is stored on disk or in the database. See `/privacy` (`app/static/privacy.html`).
- **Fail-safe classification:** Any malformed response, network error, or ambiguous spoken reply becomes `unclear` (triggering family review), never `taken`.
- **Account isolation & auth hardening:**
  - Salted PBKDF2 password hashing and signed `HttpOnly` session cookies.
  - Per-account multi-tenant isolation (each account accesses only its own medicines, settings, and doses).
  - Brute-force protection on failed login attempts and an hourly cap on voice uploads per account.
- **Server-only secrets:** `SARVAM_API_KEY` and `DATABASE_URL` live strictly in backend environment variables.

> **Disclaimer:** Smriti is a reminder aid, not a medical device or medical advice. Speech recognition and language models can still make mistakes; always verify critical medications directly.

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
│   ├── main.py              # FastAPI routes, auth, dose lifecycle & polling APIs
│   ├── db.py                # Neon Postgres (DATABASE_URL) + SQLite persistence layer
│   ├── sarvam.py            # Sarvam Bulbul, Saaras, and Sarvam 105B client + TTS cache
│   ├── languages.py         # Kannada, Hindi, and Telugu prompts & UI copy
│   └── static/              # Plain HTML/CSS/JS (/login, /family, /elder, privacy.html)
├── android/                 # Native Kotlin companion app (Gradle)
│   └── app/src/main/...     # MainActivity.kt, Alarms.kt, AlarmService.kt, Sync.kt
├── tests/
│   ├── test_api.py          # Auth, schedule, dose lifecycle & isolation tests
│   └── test_classify.py     # Fail-safe intent classification unit tests
├── SETUP.md                 # Environment variables, local run & deployment instructions
└── README.md
```

---

## Local Development & Testing

See **[SETUP.md](SETUP.md)** for full environment setup (`SARVAM_API_KEY`, optional `DATABASE_URL` for Neon Postgres, and virtual environment steps).

### Run the test suite
Tests run against local SQLite and mock external Sarvam calls (no API credits consumed):

```bash
pytest -q
```

### Build the Android companion APK
Requires Android Studio / JDK + Android SDK configured in `android/`:

```bash
cd android
./gradlew assembleDebug
# Output: android/app/build/outputs/apk/debug/app-debug.apk
```

---

## Known Limitations

- **Single shared account per family:** Both the family dashboard and the elder's device sign into the same account. Multi-caregiver invites and separate elder pairing codes are not implemented yet.
- **Web-only elder mode requires an open screen:** When using `/elder` in a mobile browser without the Android companion app, the tab must remain open with the screen awake. Use the native Android app for locked-screen and offline alarms.
- **Legacy PIN upgrade note:** Earlier shared-PIN demo data is cleared on first boot after upgrading; `APP_PIN` is no longer used.
- **Timezone:** All medicine schedules currently operate in India Standard Time (IST).
- **Database persistence:** Data persists across Render restarts when `DATABASE_URL` points to Neon Postgres; running without `DATABASE_URL` falls back to ephemeral local SQLite.
- **Voice evaluation scope:** Real-world testing across diverse elderly voices, regional dialects, and noisy home environments is still early.

---

## Roadmap

- **One-time pairing codes & multi-family access:** Link an elder's device without sharing login credentials and allow multiple family members to monitor the same schedule.
- **Automated PSTN phone calls:** Outbound voice calls for elders using basic feature phones without smartphones.
- **Expanded Indian language support:** Additional regional languages supported by Sarvam Bulbul and Saaras.
- **Elderly-voice evaluation & prosody tuning:** Broader field testing with older adults across noisy environments and code-switched medicine names.
- **Signed Play Store release & iOS companion.**
