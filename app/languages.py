"""Language codes, spoken lines, and elder-page UI labels for hi-IN, te-IN, and kn-IN."""

SUPPORTED_LANGUAGES: tuple[str, ...] = ("hi-IN", "te-IN", "kn-IN")
DEFAULT_LANGUAGE: str = "kn-IN"

SPOKEN_LINES: dict[str, dict[str, str]] = {
    "hi-IN": {
        "reminder": "नमस्ते। {name} दवा लेने का समय हो गया है। क्या आपने ले ली?",
        "taken": "ठीक है, धन्यवाद।",
        "later": "ठीक है, थोड़ी देर बाद फिर याद दिलाऊँगा।",
        "unclear": "माफ़ कीजिए, समझ नहीं आया। फिर से बताइए।",
        "not_taken": "ठीक है, घरवालों के लिए इसे नोट कर रहा हूँ।",
    },
    "te-IN": {
        "reminder": "నమస్కారం. {name} మందు వేసుకునే సమయం అయింది. వేసుకున్నారా?",
        "taken": "సరే, ధన్యవాదాలు.",
        "later": "సరే, కొద్దిసేపటి తర్వాత మళ్ళీ గుర్తు చేస్తాను.",
        "unclear": "క్షమించండి, అర్థం కాలేదు. మళ్ళీ చెప్పండి.",
        "not_taken": "సరే, ఇంట్లో వాళ్ళకి తెలిసేలా గుర్తు పెడతాను.",
    },
    "kn-IN": {
        "reminder": "ನಮಸ್ಕಾರ. {name} ಔಷಧಿ ತಗೊಳ್ಳುವ ಸಮಯ ಆಯ್ತು. ತಗೊಂಡ್ರಾ?",
        "taken": "ಸರಿ, ಧನ್ಯವಾದಗಳು.",
        "later": "ಸರಿ, ಸ್ವಲ್ಪ ಹೊತ್ತಿನ ನಂತರ ನೆನಪಿಸುತ್ತೇನೆ.",
        "unclear": "ಕ್ಷಮಿಸಿ, ಅರ್ಥ ಆಗಲಿಲ್ಲ. ಮತ್ತೊಮ್ಮೆ ಹೇಳಿ.",
        "not_taken": "ಸರಿ, ಮನೆಯವರಿಗೆ ತಿಳಿಯುವಂತೆ ಗುರುತಿಸುತ್ತೇನೆ.",
    },
}

UI_LABELS: dict[str, dict[str, str]] = {
    "hi-IN": {
        "start": "शुरू करें",
        "speak": "बोलें",
        "stop": "रोकें",
        "answer": "“बोलें” दबाकर जवाब दें",
        "retry": "फिर कोशिश करें",
        "waiting": "समय का इंतज़ार है",
        "speaking": "बोल रहा हूँ…",
        "listening": "सुन रहा हूँ…",
        "thinking": "समझ रहा हूँ…",
        "done": "हो गया",
        "error": "कुछ गड़बड़ हुई",
    },
    "te-IN": {
        "start": "ప్రారంభించండి",
        "speak": "మాట్లాడండి",
        "stop": "ఆపండి",
        "answer": "“మాట్లాడండి” నొక్కి జవాబు చెప్పండి",
        "retry": "మళ్ళీ ప్రయత్నించండి",
        "waiting": "సమయం కోసం వేచి ఉంది",
        "speaking": "మాట్లాడుతున్నాను…",
        "listening": "వింటున్నాను…",
        "thinking": "అర్థం చేసుకుంటున్నాను…",
        "done": "అయిపోయింది",
        "error": "ఏదో తప్పు జరిగింది",
    },
    "kn-IN": {
        "start": "ಪ್ರಾರಂಭಿಸಿ",
        "speak": "ಮಾತನಾಡಿ",
        "stop": "ನಿಲ್ಲಿಸಿ",
        "answer": "“ಮಾತನಾಡಿ” ಒತ್ತಿ ಉತ್ತರಿಸಿ",
        "retry": "ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ",
        "waiting": "ಸಮಯಕ್ಕಾಗಿ ಕಾಯುತ್ತಿದೆ",
        "speaking": "ಮಾತನಾಡುತ್ತಿದ್ದೇನೆ…",
        "listening": "ಕೇಳುತ್ತಿದ್ದೇನೆ…",
        "thinking": "ಅರ್ಥ ಮಾಡಿಕೊಳ್ಳುತ್ತಿದ್ದೇನೆ…",
        "done": "ಆಯಿತು",
        "error": "ಏನೋ ತಪ್ಪಾಯಿತು",
    },
}


def validate_language(lang: str) -> str:
    """Validate that lang is one of hi-IN, te-IN, or kn-IN."""
    if not isinstance(lang, str) or lang not in SUPPORTED_LANGUAGES:
        allowed = ", ".join(SUPPORTED_LANGUAGES)
        raise ValueError(f"Unsupported language code: {lang!r}. Expected one of: {allowed}.")
    return lang


def get_spoken_line(lang: str, key: str) -> str:
    """Return a spoken line template for the given language and line key."""
    validate_language(lang)
    return SPOKEN_LINES[lang][key]


def format_reminder(lang: str, name: str, note: str | None = None) -> str:
    """Insert medicine name (and optional note after name) into the reminder line."""
    validate_language(lang)
    clean_name = name.strip() if isinstance(name, str) else ""
    if not clean_name:
        raise ValueError("Medicine name cannot be empty.")

    clean_note = note.strip() if isinstance(note, str) else ""
    spoken_name = f"{clean_name}, {clean_note}" if clean_note else clean_name
    return SPOKEN_LINES[lang]["reminder"].format(name=spoken_name)


def get_ui_labels(lang: str) -> dict[str, str]:
    """Return a copy of the elder-page UI labels for the given language."""
    validate_language(lang)
    return dict(UI_LABELS[lang])
