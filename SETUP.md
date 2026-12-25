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
- `APP_PIN` — a short PIN for the family dashboard and elder device login
- `APP_SECRET` — a long random string used to sign login cookies

## Run the app
With `.venv` activated:

```powershell
uvicorn app.main:app --reload
```

Open `http://localhost:8000` in your browser. Press `Ctrl+C` in the terminal to stop the server.

## Run tests
```powershell
pytest
```
