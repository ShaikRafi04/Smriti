# Open questions
Agents stop and write here instead of guessing.

| # | Question | Status |
|---|---|---|
| 1 | May code be written before kickoff? | Ask on Discord |
| 2 | What must the final submission contain, and by what time on Dec 30? | Ask on Discord |
| 3 | Does a recording from the elder's phone work with speech-to-text? | Test in B3 |
| 4 | Which voice sounds clearest in Hindi, Telugu and Kannada? | Listen on Day 1 |
| 5 | Translate API model and field names | Check docs if P1 |
| 6 | PRD §3 says "Not doing: accounts" and §8 defines one shared PIN (`APP_PIN`); README says "One family per deployment". The new request (login page, many customers) replaces that model. Confirm we should update PRD/README/SETUP and drop the shared PIN. Should the elder device log in with the same account, or with a separate linking code (as README "Next" suggests)? | Answered 2026-12-29: replace shared PIN with accounts; elder signs in with the same account. Update docs in accounts task. |
| 7 | Login details: what identifies a user (email, username or phone), password rules, and can anyone self-register on the public link? Does each account own only its own medicines, settings and doses, or can several family members share one elder profile? What should happen to existing `smriti.db` demo rows and `APP_PIN`? | Answered 2026-12-29: email + password, open self sign-up, separate medicines/settings/doses per account. Handle old demo rows/PIN in accounts task. |
| 8 | Persistence: the app already uses local SQLite (`smriti.db`); data resets because Render's free web service has an ephemeral filesystem (lost on spin-down/restart/redeploy). Which persistent database should we use: Render Postgres, Neon/Supabase Postgres, Turso, or a paid Render persistent disk (free Render services cannot attach a disk)? | Answered 2026-12-29: Neon Postgres. |
| 9 | Rule 8 requires approval for new dependencies. Postgres needs a driver such as `psycopg[binary]`; Turso needs `libsql-client`. Which is approved, and do you already have the database URL/credentials? Should SQLite remain the local/test database? | Answered 2026-12-29: `psycopg[binary]` approved; SQLite stays local/test database. |
| 10 | These are two separate tasks and AGENTS rule 1 says one task per session. Do them together in one session, or split into (A) accounts/login and (B) persistent database? (Accounts alone still lose data on restart until B is done.) | Answered 2026-12-29: split. Persistent database was done first; accounts/login is next. |
