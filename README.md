# Smriti

**Voice medicine reminders in Hindi, Telugu and Kannada that tell family when to call.**

Built for the Sarvam Year-End Hackathon (Track: Call Family More).

**Live:** https://smriti-luel.onrender.com
The free server sleeps when unused, so the first load can take up to a minute.

## The problem
An alarm rings and gets dismissed, and the family still doesn't know whether the medicine was taken. Smriti asks the question aloud, listens to the answer and shows the family what happened.

## How it works
1. The family adds medicines and times on the dashboard and picks the elder's language.
2. The elder's page, kept open on a phone, speaks the reminder.
3. The elder taps **Speak** and answers in their own words.
4. The dose becomes **taken**, **later**, **not taken** or **unclear**. With no "taken" after 30 minutes it is **missed**.
5. When a dose is not taken, unclear or missed, the dashboard offers **Call now** (if a phone number is saved).

## Sarvam products
| Product | Model | Used for |
|---|---|---|
| Bulbul | `bulbul:v3` | Speaking the reminder and confirmation |
| Saaras | `saaras:v4` | Turning the reply into text |
| Sarvam 105B | `sarvam-105b-conversations` | Classifying the reply |

## Safety choices
- A failed or unexpected classification becomes "unclear", never "taken".
- Voice recordings are processed and not saved by the app.
- PIN login with a limit on wrong attempts, and an hourly cap on voice uploads.
- The Sarvam key stays on the server.

Smriti is a reminder aid, not medical advice. A speech or language model can still make mistakes.

## Try it
1. Open `/elder` on a phone, sign in, tap **Start** and allow the microphone.
2. Open `/family` on another device and sign in.
3. Press **Remind now**, then answer on the phone.

The PIN is not published here. Please add made-up data only.

One reply we tested: "कल लिया था, आज नहीं लिया" (I took it yesterday, not today) was classified **not taken**.

## Architecture
Browser → FastAPI → Sarvam APIs, with SQLite locally/tests and Neon Postgres in production (`DATABASE_URL`). Plain HTML, CSS and JavaScript.

## Run locally
See [SETUP.md](SETUP.md). Run tests with `pytest`; they do not call the real Sarvam API.

## Limits
- **One family per deployment.** There are no accounts: everyone with the PIN sees the same data.
- The elder page must stay open with the screen on. A web page cannot ring once it is closed.
- With `DATABASE_URL` set to Neon Postgres, data survives Render restarts; without it, local SQLite resets on Render restarts.
- Times are in India time.
- Voice testing so far is limited and not done with a wide range of elderly speakers.

## Next
Family accounts with a code to link the elder's phone, reminders that ring with the app closed, and phone calls for elders without smartphones.
