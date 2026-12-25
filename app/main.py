from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

STATIC_DIR = Path(__file__).resolve().parent / "static"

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
