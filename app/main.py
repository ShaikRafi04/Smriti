from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from app import sarvam
from app.languages import DEFAULT_LANGUAGE, format_reminder, validate_language

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB
SAMPLE_MEDICINE_NAME = "Demo"

app = FastAPI(title="Smriti")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

HELLO_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Smriti</title>
  <link rel="stylesheet" href="/static/style.css">
</head>
<body>
  <main class="container">
    <h1>Smriti</h1>
    <p>Hello! Smriti voice medicine reminder skeleton is running.</p>
  </main>
  <footer>A reminder aid only. Not medical advice.</footer>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def hello() -> str:
    return HELLO_HTML


@app.get("/test")
def test_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "elder.html", media_type="text/html")


@app.get("/api/test/speak")
def api_test_speak(lang: str = Query(DEFAULT_LANGUAGE)) -> Response:
    try:
        validate_language(lang)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    text = format_reminder(lang, SAMPLE_MEDICINE_NAME)
    try:
        audio_bytes = sarvam.speak(text, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    return Response(content=audio_bytes, media_type="audio/wav")


@app.post("/api/test/listen")
async def api_test_listen(
    file: UploadFile = File(...),
    lang: str = Form(DEFAULT_LANGUAGE),
) -> dict[str, str]:
    try:
        validate_language(lang)
    except ValueError as exc:
        await file.close()
        raise HTTPException(status_code=400, detail=str(exc)) from None

    try:
        audio_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await file.close()

    if len(audio_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Audio file exceeds the 2 MB limit.")
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio file is empty.")

    filename = file.filename or "reply.webm"
    content_type = file.content_type or "audio/webm"

    try:
        transcript = sarvam.transcribe(audio_bytes, filename, content_type, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    label = sarvam.classify(transcript)
    return {"transcript": transcript, "label": label}
