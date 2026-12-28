# Playbook: what to do, in order

## Tools
| Tool | Job |
|---|---|
| Antigravity | Build features (B prompts) |
| OpenCode (DeepSeek) | Small fixes, tests, styling |
| Gemini Pro | Wording check in all three languages, README, video script |
| Claude free | Review on Day 4; bugs that failed twice |

One coding tool at a time. New chat per task. Commit before and after.

## Who does what
| Task | Day | AI | If it hits a limit or fails twice |
|---|---|---|---|
| B1 skeleton | 25 | Antigravity | OpenCode |
| B2 Sarvam client, languages | 25 | Antigravity | OpenCode |
| B3 listen and understand | 25 | Antigravity | Claude (debug) |
| B4 data and dose states | 26 | OpenCode | Antigravity |
| B5 API and PIN | 26 | Antigravity | OpenCode |
| B6 dashboard | 26 | Antigravity | OpenCode |
| B7 elder page | 27 | Antigravity | Claude (debug) |
| B8 deploy | 27 | Antigravity | Claude (debug) |
| Styling and small fixes | any | OpenCode | Antigravity |
| R1 code review | 28 | Claude free | Gemini Pro |
| B9 fix review findings | 28 | OpenCode | Antigravity |
| Wording check (also ask a real speaker) | 25 | Gemini Pro | Claude |
| G1 README and video script | 28 | Gemini Pro | Claude |

Testing on a phone, commits, posts, the video and submission are yours.

## Every task
1. Paste the header, then the task.
2. Run `pytest`, then try it yourself.
3. `git add .` , check `git status` shows no .env, `git commit -m "B3: ..."`, `git push`.
4. Fill in PROGRESS.md.

Header:
> Read AGENTS.md, docs/PRD.md sections {N} and docs/PROGRESS.md. Do only the task below. Write tests first where there is logic. Finish by telling me the exact commands and clicks to check it. I am a beginner.

## Step 1: first Sarvam test call (do this before anything else)
Open an EMPTY folder outside the project (for example `sarvam-test`) in Antigravity and paste:

> Help me make one test call to Sarvam text-to-speech in Python. I am a beginner on Windows. Use the `requests` library, not the SDK. Read the current docs at https://docs.sarvam.ai for the exact parameters.
>
> Set up a virtual environment with requests and python-dotenv. Create `.env` with an empty `SARVAM_API_KEY=` line and add `.env` to `.gitignore`.
>
> Then ASK ME FOR MY API KEY: tell me to paste it into the `.env` file and save, and WAIT until I reply "done". Do not ask me to type it in this chat, and never print, open for display, or hardcode it.
>
> Write `t.py` that uses model `bulbul:v3` to speak one short sentence each in Hindi (hi-IN), Telugu (te-IN) and Kannada (kn-IN), saving three WAV files. Run it and show the result. Stop after that.

Success: three WAV files that play clearly. If it fails, copy the error (never the key).

## Dec 24: preparation (no project code)
- [ ] Register on Luma, get the Sarvam API key, note your free credits
- [ ] Install Python 3.11+ (tick "Add to PATH"), Git, Antigravity, OpenCode; make a GitHub account
- [ ] Ask on Discord: may code be written before kickoff, what must be submitted, what time on Dec 30 does it close
- [ ] Do Step 1 (first Sarvam test call, above)

## Tool setup (Dec 24; no project code)
- **Antigravity:** install, sign in, later use File > Open Folder on your project.
- **OpenCode:** install from opencode.ai, run `opencode` in a terminal, type `/connect`, choose your DeepSeek provider, then `/models` to pick DeepSeek V4.1 Flash. If the menus differ, follow opencode.ai/docs.
- **Gemini Pro and Claude free:** use in the browser. Attach PRD.md; never paste .env.
- **Git, once:**
```
git config --global user.name "Your Name"
git config --global user.email "you@example.com"
```

## First push (when coding is allowed)
On github.com create a public repo named smriti with a README. Then:
```
git clone https://github.com/YOUR-USERNAME/smriti.git
cd smriti
```
Unzip the docs so AGENTS.md and the docs folder sit directly inside this folder. Then:
```
git add AGENTS.md docs
git commit -m "Add project docs"
git push
```
Git may open a browser to sign in. After B1 creates .env.example, copy it to .env and fill in the three values yourself.

## Dec 25 (Day 1): voice loop
**Start (you):** do the First push steps.

**B1 skeleton** (PRD 6, 7)
> Create the folder layout in PRD 6, requirements.txt, a venv setup guide, .gitignore (.env, *.db, v/, .venv/, cache/, __pycache__/), .env.example (SARVAM_API_KEY, APP_PIN, APP_SECRET), and a FastAPI app serving a hello page. One test that the page loads.

Check: `uvicorn app.main:app --reload`, open http://localhost:8000.

**B2 Sarvam client** (PRD 9, 11)
> Build app/languages.py (PRD 11) and app/sarvam.py with speak(text, lang) and transcribe(bytes, filename, content_type, lang), with timeout, one retry, audio caching and errors that never include the key. Add a script that speaks the reminder line in all three languages to files. Tests with requests mocked.

**B3 listen and understand** (PRD 9, 10, 12)
> Add classify(transcript) using the exact prompt and rules in PRD 10. Build a test page with a language selector that plays the reminder, records with MediaRecorder, uploads, and shows the transcript and label. Tests for classify with the chat call mocked.

**Gate:** you get a correct label in Hindi, Telugu and Kannada (ask family or friends for the ones you don't speak). If recording fails, fix it today; nothing else matters.
Then run all the PRD 10 phrases by voice and note the results.
Post on X or LinkedIn, tag @SarvamAI and @SarvamForDevs, add the post and a leaderboard update.

## Dec 26 (Day 2): real product
**B4 data and states** (PRD 5, 7)
> Build db.py and doses.py. State changes are pure functions that take "now". Test every transition in PRD 5, including final states, 3 attempts, the 30-minute miss and one dose per medicine per day.

**B5 API and PIN** (PRD 8, 13)
> Add the routes in PRD 8, including the language setting, with tests: no cookie gives 401, final dose gives 409, big upload gives 413.

**B6 dashboard** (PRD 12)
> Build family.html: PIN, language selector, elder phone field, add and remove medicine, Call now button (PRD 3, 7), today's doses with status, heard text, Remind now, refresh every 10 s.

**Gate:** add medicine and see its dose. Post an update.

## Dec 27 (Day 3): elder page and deploy
**B7 elder page** (PRD 4, 5, 12)
> Replace the test page with elder.html: Start button unlocks audio, polls /api/next, speaks, records, shows each state, speaks the confirmation, handles microphone refusal and network errors.

**B8 deploy**
> Prepare deployment to a host with HTTPS (for example a Render web service). Give me click-by-click steps, the start command, and environment variables. Tell me if the free tier sleeps or wipes files, and seed two demo medicines when the database is empty.

Check the host's current free-tier terms yourself. The microphone needs HTTPS (or localhost).
**Gate:** full flow on a real phone from the live link, once in each language. Post an update. Then P1 items only if everything works.

## Dec 28 (Day 4): make it solid and tell the story
- Morning: watch a family member use it without helping. Fix the top 3 confusions.
- **R1** (Claude free): paste main.py, doses.py, sarvam.py, never .env.
> Review for: a dose wrongly marked taken, a leaked key, unprotected routes, crashes on bad audio. List only real bugs with fixes.
- **B9** (OpenCode): fix those, one at a time, each with a test.
- **G1** (Gemini):
> Using this PRD, write a README (problem, demo link, how Sarvam products are used, architecture, setup, limits) and a 2-minute video script. Claim nothing that is not in PROGRESS.md.

## Dec 29: buffer and SUBMIT
Luma shows the event ending Dec 30, 12:00 AM IST, which is the end of Dec 29. The website says submissions close Dec 30. Plan for the earlier time.

Morning: fix bugs only and record the video (draft it on Dec 28). No new features. **Submit by 6 PM.**

Video (about 2 min): 0:00 the real problem; 0:20 family adds a medicine; 0:40 phone speaks Kannada; 1:00 elder answers, dashboard updates; 1:15 switch to Hindi and Telugu; 1:30 the "unclear" case stays unconfirmed; then the family taps Call now on a missed dose; 1:45 Sarvam products used and what's next.

### Submission checklist (Dec 29)
- [ ] Follow the submission instructions from Discord
- [ ] Live link opens in a private window; give judges the demo PIN where the form allows
- [ ] Repo public, README complete, no secrets
- [ ] Video link opens without sign-in
- [ ] Final leaderboard update and product feedback form (+5)

## Android app (Dec 28)
Full design and code: docs/ANDROID.md. **Cutoff: if A1 does not speak on a locked phone by 12 noon, stop and keep the web app.**

**Do this yourself first:** in Android Studio create New Project > Empty Views Activity, name `Smriti`, package `com.smriti.app`, Kotlin, API 26, saved in `Smriti\android`. Run it once on your phone. Do not let an AI create the project. Close Android Studio's Git prompts; commit from PowerShell.

Use one AI tool at a time, a new chat per task, and commit after each.

**A1: alarm test** (Antigravity)
> Read AGENTS.md and docs/ANDROID.md sections 1, 6 to 11. The Android project already exists in android/. Copy the manifest and the four Kotlin files from the doc into it exactly, keeping the template's theme name if it differs. Create res/raw/test.wav as a 3-second beep using a small Python script. Add the temporary test line from section 11. Do not touch anything outside android/ and .gitignore. Run `gradlew.bat assembleDebug` inside android/, fix only build errors, and tell me how to run it on my phone.

Test: swipe the app away, lock the phone, wait one minute. **Pass = it beeps three times.**

**A0: server routes** (OpenCode, only after A1 passes)
> Read AGENTS.md and docs/ANDROID.md section 4. Write tests first. Add the PIN-protected GET /api/schedule and GET /api/medicines/{id}/audio. /elder?auto=1 already works, so skip item 3. Do not change dose rules. Run pytest.

Push, wait for Render to redeploy.

**A2: connect the live app** (Antigravity)
> Read docs/ANDROID.md sections 7 to 12. Set BASE_URL to https://smriti-luel.onrender.com, remove the temporary test line, build the debug APK and give me the section 12 test steps.

**A3: fix and release** (Gemini for errors, one file at a time)
> Here is the Logcat error and this one file. Fix only this error. [paste]

Run the section 14 checklist, then section 15 for the APK.

## When stuck
| Problem | Do |
|---|---|
| Same error twice | New chat in another tool with the error, file and expected result |
| Agent changed too much | `git restore .` (and delete stray new files), retry with a smaller task |
| 403 | Check the key in .env and restart the server |
| 422 | Compare your request with the docs page |
| No sound | Tap Start first; check the phone volume |
| Credits running low | Reuse cached audio; mock Sarvam while styling |
| Behind schedule | Drop P1, then styling. Keep all three languages, the video and the voice loop |
| Key got committed | Revoke it in the Sarvam dashboard at once and make a new one |
