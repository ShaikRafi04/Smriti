# Progress
| Date | Task | Tool | Result | Notes / next |
|---|---|---|---|---|
| 2026-12-25 | Step 1 | Antigravity | Pass | Sarvam TTS `bulbul:v3` (`speaker: shubh`, `target_language_code`) worked in hi-IN, te-IN, kn-IN; all 3 WAVs sound good. |
| 2026-12-25 | B1 | Antigravity | Pass | Project skeleton, `requirements.txt`, `SETUP.md`, `.gitignore`, `.env.example`, `pytest.ini`, hello page, and `test_hello_page_loads` passing. Next: B2 (`languages.py` and `sarvam.py`). |
| 2026-12-25 | B2 | Antigravity | Pass | Added `app/languages.py` (`hi-IN`, `te-IN`, `kn-IN`, default `kn-IN`, 5 spoken lines, `format_reminder`, 10 elder UI labels), `app/sarvam.py` (`speak` with `bulbul:v3`/`shubh`/`language_code` + SHA-256 disk cache, `transcribe` with `saaras:v4`/`transcribe`, 20s timeout, 1 retry on 429/5xx/network, no retry on 403/422, key-safe `SarvamError`), `scripts/speak_reminders.py`, and mocked tests (`42 passed`). Next: run `scripts/speak_reminders.py` by hand to confirm `language_code` live, then B3. |
| 2026-12-25 | B3 | Antigravity | Pass | Added `classify()` in `app/sarvam.py` (`sarvam-105b-conversations`, `temperature=0`, exact PRD 10 prompt, strict exact-label check, always returns `"unclear"` on empty/error/unexpected output), temp endpoints `/test`, `/api/test/speak`, `/api/test/listen` (2 MB limit -> 413, no disk save) in `app/main.py`, voice-loop test UI (`elder.html`, `app.js`, `style.css`), and mocked tests (`93 passed`). Next: test `/test` live in hi-IN, te-IN, kn-IN, then B4. |
| 2026-12-26 | B4 | OpenCode (DeepSeek) | Pass | Added pure state machine `app/doses.py` (7 states, `FINAL_STATES`, `Kolkata` timezone, `DoseTimings` defaults 5/10/30 min + 3 attempts, `advance_dose`, `apply_reply`, `is_ready_to_prompt`, plus `mark_prompted` to record announced prompts and schedule 5-minute retries); SQLite helpers `app/db.py` (schema, default settings language `kn-IN`, medication CRUD, idempotent daily doses via `UNIQUE(medicine_id, due_at)`, demo dose, today's/next due dose, save state). Tests in `tests/test_doses.py` and `tests/test_db.py` (`163 passed`), mocked only. Next: B5 API and PIN. |
| 2026-12-26 | B5 | Antigravity | Pass | Added signed HttpOnly (`samesite="lax"`) HMAC-SHA256 PIN cookie auth (`POST /api/login` using `APP_PIN`/`APP_SECRET` from `.env` + `hmac.compare_digest`), protected family & elder routes (`GET/PUT /api/settings`, `GET/POST/DELETE /api/medicines`, `GET /api/today`, `POST /api/demo/{medicine_id}`, `GET /api/next`, `GET /api/doses/{id}/audio`, `POST /api/doses/{id}/reply` with 2 MB/413, final/overdue/409, empty/missing/400, 60/hr in-memory cap/429, audio discarded immediately), `db.advance_today_doses` helper, and kept B3 `/test` routes untouched. Tests in `tests/test_api.py` (`204 passed`), mocked only. Next: B6 elder page / family dashboard UI. |
| 2026-12-26 | B6 | Antigravity | Pass | Added `GET /family` route (and `/` quick links to `/family` and `/test`, keeping `/test` untouched) in `app/main.py`; created English Family Dashboard (`app/static/family.html`, `app/static/family.js`, dashboard styles in `app/static/style.css`) with PIN login gate, settings (`kn-IN`/`hi-IN`/`te-IN` + optional `elder_phone`), medicine add/list/Remind now/Remove, Today's doses with 10s auto-refresh while logged in, colored badges + text labels for all 7 statuses, `heard_text`, visual alert highlight and safe `tel:` Call now button (hidden when `elder_phone` is empty), loading/empty/error states, and required footer. Added `test_family_page_serves_family_html` in `tests/test_api.py` (`205 passed`). Next: elder page UI (`B7`). |
| 2026-12-26 | Bugfixes | OpenCode (DeepSeek) | Pass | Fixed four bugs with failing-first tests: `GET /api/next` now calls `mark_prompted` and saves before returning (5-min retries, 3 attempts max); `"taken"` accepted from `unclear` (`TAKEN_ALLOWED_FROM` + PRD 5 table); removing a medicine deletes its non-final doses but keeps final ones; `medicines.created_at` added with migration for existing `smriti.db`, medicines added after their time start tomorrow (`created_at` compared to the minute), and Remind now still works. `pytest`: 215 passed. |
| 2026-12-27 | B7 | Antigravity | Pass | Added `GET /elder` serving new elder page (`app/static/elder.html`, `app/static/elder.js`, elder styles in `app/static/style.css`) with PIN gate, Start autoplay unlock, 5s polling of `/api/next?include_labels=1`, high-contrast giant buttons (`>=96px`) using `ui_labels`, full speak → record (10s auto-stop, dynamic MIME) → reply → confirmation-audio loop, error/retry UI, and required footer. Kept `/test` unbroken by serving inline `TEST_HTML` with `/static/app.js`. Added `/elder` link on `/`. Moved `mark_prompted()` from `/api/next` to `GET /api/doses/{id}/audio` (validates before TTS, saves after TTS succeeds so errors don't burn attempts; 409 for final/exhausted/overdue). Added PIN-protected `GET /api/doses/{id}/confirmation-audio?status=...` (validates `taken`/`later`/`not_taken`/`unclear`, 400 otherwise). Added/updated tests in `tests/test_api.py` (`239 passed`). Next: test `/elder` live in hi-IN, te-IN, kn-IN, then B8 deploy. |

## Voice test results (PRD 10)
| Language | What was said | Heard as | Label | Correct? |
|---|---|---|---|---|
| Hindi (hi-IN) | Have you taken the medicine? (question) | (matched spoken phrase) | unclear | Yes |
| Hindi (hi-IN) | Yes, I have taken it | (matched spoken phrase) | taken | Yes |
| Hindi (hi-IN) | I haven't taken it | (matched spoken phrase) | not_taken | Yes |
| Telugu (te-IN) | Have you taken the medicine? (question) | (matched spoken phrase) | unclear | Yes |
| Telugu (te-IN) | Yes, I have taken it | (matched spoken phrase) | taken | Yes |
| Telugu (te-IN) | I haven't taken it | (matched spoken phrase) | not_taken | Yes |
| Kannada (kn-IN) | Have you taken the medicine? (question) | (matched spoken phrase) | unclear | Yes |
| Kannada (kn-IN) | Yes, I have taken it | (matched spoken phrase) | taken | Yes |
| Kannada (kn-IN) | I haven't taken it | (matched spoken phrase) | not_taken | Yes |
| Hindi (hi-IN) | I'll take it later | Heard correctly | later | Yes |
| Telugu (te-IN) | I'll take it later | Heard correctly | later | Yes |
| Kannada (kn-IN) | I'll take it later | Heard correctly | later | Yes |
| Hindi (hi-IN) | Remind me after food | Heard correctly | later | Yes |
| Telugu (te-IN) | Remind me after food | Heard correctly | later | Yes |
| Kannada (kn-IN) | Remind me after food | Heard correctly | later | Yes |
| Hindi (hi-IN) | I don't remember | Heard correctly | unclear | Yes |
| Telugu (te-IN) | I don't remember | Heard correctly | unclear | Yes |
| Kannada (kn-IN) | I don't remember | Heard correctly | unclear | Yes |
| Hindi (hi-IN) | I took yesterday's, not today's | Heard correctly | not_taken | Yes |
| Telugu (te-IN) | I took yesterday's, not today's | Heard correctly | not_taken | Yes |
| Kannada (kn-IN) | I took yesterday's, not today's | Heard correctly | not_taken | Yes |
| All Three | (stayed silent) | Silence | unclear | Yes |