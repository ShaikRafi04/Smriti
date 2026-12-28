# AGENTS.md: rules for every coding tool

Read this, docs/PRD.md (only the sections your task names) and docs/PROGRESS.md before editing.

## Project
Smriti: a Hindi, Telugu and Kannada voice medicine reminder for an elder, with a family dashboard.
Python 3.11+, FastAPI, SQLite, plain HTML/CSS/JS. No frontend framework, no build step for the web app.
Exception: the optional Android app in android/ is Kotlin with Gradle (see docs/ANDROID.md).

## Rules
1. One task per session. Change only the files the task lists.
2. All Sarvam calls live in app/sarvam.py. The browser never sees the API key.
3. Never commit .env, the database, audio files or real personal or health data.
4. A dose becomes "taken" ONLY on a clear yes from the elder. Any doubt or error = "unclear".
5. No medical advice: never suggest, change or explain medicines or doses.
6. Do not guess Sarvam parameters. Check docs.sarvam.ai (index: https://docs.sarvam.ai/llms.txt).
7. Tests never call the real API. Mock app/sarvam.py.
8. No new dependency outside requirements.txt without asking.
9. Never delete or weaken a test to make it pass.
10. Hindi, Telugu and Kannada are all required. All spoken text and language codes live in app/languages.py; never hard-code one language elsewhere.
11. If the docs conflict or are unclear, write it in docs/QUESTIONS.md and stop.

## Done means
`pytest` passes, you listed how to check it by hand, and docs/PROGRESS.md has a new line.
