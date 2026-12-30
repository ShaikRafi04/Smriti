# Smriti — Virtual Environment Setup Guide (Windows)

This project uses Python 3.11+ and a virtual environment named `.venv`.

## Option A: Using `uv` (recommended on this PC)
If Python isn't on your PATH and you have `uv` installed:

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

Activate the environment in PowerShell:
```powershell
.venv\Scripts\Activate.ps1
```

## Option B: Using standard Python
If Python 3.11+ is installed and added to PATH:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Configure environment variables
Copy `.env.example` to `.env`:

```powershell
Copy-Item .env.example .env
```

Open `.env` and fill in your own values (never commit `.env` or share it):
- `SARVAM_API_KEY` — your Sarvam API key
- `APP_SECRET` — a random secret of **at least 32 characters** used to sign session/cache keys (required; auth endpoints fail closed with 500 if missing or too short). Generate one with `python -c "import secrets; print(secrets.token_hex(32))"`.
- `COOKIE_SECURE` — keep `false` locally on `http://127.0.0.1:8000`; set to `true` in production over HTTPS (e.g., Render). If left unset, it defaults to `true` only for HTTPS requests (including `X-Forwarded-Proto: https`).
- `DATABASE_URL` — optional locally (leave empty to use `smriti.db`); set it to a Neon Postgres connection string in production so data survives Render restarts
- `TRUST_PROXY_HEADERS` — leave `false` locally; set `true` only behind a trusted reverse proxy (Render sets `X-Forwarded-For`) so rate limits see the real client IP
- `PUBLIC_ORIGIN` — optional canonical origin such as `https://smriti-luel.onrender.com`; used when proxy `Host` headers differ or strict Origin checks are needed
- `SMRITI_TTS_CACHE` — `1` by default (plaintext WAV cache, 30-day cleanup, `0700`/`0600` permissions); set `0` to disable caching

The shared `APP_PIN` is no longer used: create an email/password account on `/login` instead. Existing shared-PIN demo rows and settings are removed on the first start after upgrading. Existing local `.env` files with an old short `APP_SECRET` must be updated.

## Run the app
With `.venv` activated:

```powershell
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000` in your browser. Press `Ctrl+C` in the terminal to stop the server.

## Run tests
```powershell
pytest
```

## Deploy on Render (HTTPS)
Render gives your app an `https://...onrender.com` URL automatically, which mobile browsers require for microphone access.

### 1. Push your code to GitHub
Make sure `.env`, `*.db`, `cache/`, and `*.wav` are NOT committed (they are already listed in `.gitignore`). Run `git status` before pushing to double-check.

### 2. Create the service on Render (using `render.yaml`)
1. Go to [https://dashboard.render.com](https://dashboard.render.com) and sign in (or create a free account).
2. Click **New +** (top right) → **Blueprint**.
3. Connect your GitHub account if asked, then select your **Smriti** repository.
4. Render reads `render.yaml` automatically (`pip install -r requirements.txt`, `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, health check `/health`, and `COOKIE_SECURE=true`).
5. Create a free Postgres database on [Neon](https://neon.tech) and copy its connection string (it should look like `postgresql://user:password@host/dbname?sslmode=require`).
6. On the prompt for environment variables marked `sync: false`, fill in:
   - `SARVAM_API_KEY`: your real Sarvam API key
   - `APP_SECRET`: a long random secret string (you can generate one locally with `python -c "import secrets; print(secrets.token_hex(32))"`)
   - `DATABASE_URL`: your Neon Postgres connection string
7. Click **Apply** (or **Create Blueprint** / **Deploy**). If an old `APP_PIN` variable is still listed on Render, delete it; it is no longer used.

*(Alternative without Blueprint: **New +** → **Web Service** → pick your repo → Runtime: **Python** → Build Command: `pip install -r requirements.txt` → Start Command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT` → Instance Type: **Free** → add the environment variables below in **Environment** → **Advanced** → Health Check Path: `/health` → **Create Web Service**.)*

### 3. Environment variables to confirm on Render
In your service → **Environment**:
| Key | Value |
|---|---|
| `SARVAM_API_KEY` | your Sarvam API key |
| `APP_SECRET` | random string, at least 32 characters |
| `COOKIE_SECURE` | `true` |
| `DATABASE_URL` | Neon Postgres connection string (with `?sslmode=require`) |
| `TRUST_PROXY_HEADERS` | `true` on Render (already set by `render.yaml`) |
| `PUBLIC_ORIGIN` | optional canonical `https://...onrender.com` URL |
| `SMRITI_TTS_CACHE` | `1` (or `0` to disable the plaintext TTS disk cache) |

### 4. Verify the live site
1. Wait until the deploy status shows **Live** and open `https://<your-app>.onrender.com/health` — you should see `{"ok":true}`.
2. Open `https://<your-app>.onrender.com/login` and create an account with a made-up email and a password of at least 8 characters.
3. Open `https://<your-app>.onrender.com/family` and sign in with that account. Add a **demo** medicine only (do not enter real personal or health data on a public link).
4. Open `https://<your-app>.onrender.com/elder` on a phone over HTTPS, sign in with the same account, tap **Start**, allow the microphone, and test a reminder using **Remind now** from `/family`.
5. Confirm `/privacy` loads, the dashboard footer links to it, account **Export my data (JSON)** downloads a file, and **Change password** signs out another browser that used the old password.
6. Confirm `/docs`, `/redoc`, and `/openapi.json` return 404, and `/health` returns `{"ok":true}`.
7. In the browser developer tools, check responses include `Content-Security-Policy` and `Cache-Control: no-store`, and the session cookie is `HttpOnly`, `SameSite=Lax`, and `Secure` on HTTPS.
8. Do not enter real personal or health data on a public demo link; sign-up is open.

> **Good to know:** On Render's free plan, the server sleeps after ~15 minutes of inactivity (first load takes ~30–60 seconds). With `DATABASE_URL` set to Neon Postgres, medicines and doses persist across sleep, restarts and redeploys. Without `DATABASE_URL`, the app falls back to local SQLite (`smriti.db`) and data resets on Render restart. Open the page a minute before any live demo.

## Operations checklist
- **Secrets:** keep `SARVAM_API_KEY`, `APP_SECRET`, and `DATABASE_URL` only in Render/host environment variables. Rotating `APP_SECRET` invalidates all sessions (users sign in again) and existing TTS cache keys; never commit `.env`, keystores, or databases.
- **Backups:** enable Neon point-in-time recovery/backups and restrict database access. For local SQLite, copy `smriti.db` while the app is stopped (or use `sqlite3 .backup`). Test a restore before relying on it.
- **Retention:** startup purges dose rows/transcripts older than 90 days and expired/old-revoked sessions; old TTS cache WAVs are deleted after 30 days. Expired sessions are also removed on new session creation. This is a reminder aid, not a medical record system.
- **Monitoring:** Render uses `GET /health`, which checks database connectivity and returns `503` when storage is unavailable. Watch Render logs/health-check failures and Sarvam error rates; `SarvamError` messages never include API keys.
- **Limits:** rate limiters are in-memory per process. Run a single worker as configured, or move limits to a shared store before scaling horizontally. Login attempts are also capped per client host; `TRUST_PROXY_HEADERS=true` must only be used behind a trusted proxy.
- **Privacy/consent:** record only with permission, tell users what is sent to Sarvam AI, and review `/privacy` before collecting real health data. Account export/delete are available on the dashboard and via `/api/account/export` and `DELETE /api/account`.
