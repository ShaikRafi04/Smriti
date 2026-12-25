"""Manual check script: generate one sample reminder WAV per language in cache/."""

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.languages import format_reminder
from app.sarvam import CACHE_DIR, SarvamError, speak

SAMPLES = [
    ("hi-IN", "सुबह की गोली", "खाना खाने के बाद"),
    ("te-IN", "ఉదయం మాత్ర", "భోజనం తర్వాత"),
    ("kn-IN", "ಬೆಳಗಿನ ಮಾತ್ರೆ", "ಊಟದ ನಂತರ"),
]


def main() -> int:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    had_error = False

    for lang, name, note in SAMPLES:
        text = format_reminder(lang, name, note)
        try:
            audio_bytes = speak(text, lang)
        except (SarvamError, ValueError) as exc:
            print(f"[{lang}] FAILED: {exc}")
            had_error = True
            continue

        out_path = CACHE_DIR / f"sample_{lang}.wav"
        out_path.write_bytes(audio_bytes)
        print(f"[{lang}] OK -> {out_path} ({len(audio_bytes):,} bytes)")

    return 1 if had_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
