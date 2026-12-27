import pytest

from app import languages


def test_supported_languages_exact_set():
    assert set(languages.SUPPORTED_LANGUAGES) == {"hi-IN", "te-IN", "kn-IN"}
    assert languages.DEFAULT_LANGUAGE == "kn-IN"


@pytest.mark.parametrize("lang", ["hi-IN", "te-IN", "kn-IN"])
def test_validate_language_accepts_supported(lang):
    assert languages.validate_language(lang) == lang


@pytest.mark.parametrize("bad_lang", ["en-IN", "ta-IN", "hi", "kn-in", "", None, "fr-FR"])
def test_validate_language_rejects_unsupported(bad_lang):
    with pytest.raises(ValueError):
        languages.validate_language(bad_lang)


@pytest.mark.parametrize("lang", ["hi-IN", "te-IN", "kn-IN"])
def test_spoken_lines_have_all_five_keys(lang):
    expected_keys = {"reminder", "taken", "later", "unclear", "not_taken"}
    lines = languages.SPOKEN_LINES[lang]
    assert set(lines.keys()) == expected_keys
    for key in expected_keys:
        assert lines[key].strip()
    assert "{name}" in lines["reminder"]


def test_format_reminder_matches_prd_lines_without_note():
    assert (
        languages.format_reminder("hi-IN", "बीपी की गोली")
        == "नमस्ते। बीपी की गोली दवा लेने का समय हो गया है। क्या आपने ले ली?"
    )
    assert (
        languages.format_reminder("te-IN", "బీపీ మాత్ర")
        == "నమస్కారం. బీపీ మాత్ర మందు వేసుకునే సమయం అయింది. వేసుకున్నారా?"
    )
    assert (
        languages.format_reminder("kn-IN", "ಬಿಪಿ ಮಾತ್ರೆ")
        == "ನಮಸ್ಕಾರ. ಬಿಪಿ ಮಾತ್ರೆ ಔಷಧಿ ತಗೊಳ್ಳುವ ಸಮಯ ಆಯ್ತು. ತಗೊಂಡ್ರಾ?"
    )


def test_format_reminder_appends_note_after_name():
    hi = languages.format_reminder("hi-IN", "बीपी की गोली", "खाना खाने के बाद")
    assert "बीपी की गोली, खाना खाने के बाद" in hi
    assert hi.endswith("क्या आपने ले ली?")
    assert "{name}" not in hi

    te = languages.format_reminder("te-IN", "బీపీ మాత్ర", "భోజనం తర్వాత")
    assert "బీపీ మాత్ర, భోజనం తర్వాత" in te

    kn = languages.format_reminder("kn-IN", "ಬಿಪಿ ಮಾತ್ರೆ", "ಊಟದ ನಂತರ")
    assert "ಬಿಪಿ ಮಾತ್ರೆ, ಊಟದ ನಂತರ" in kn


def test_format_reminder_ignores_blank_note():
    with_none = languages.format_reminder("kn-IN", "ಬಿಪಿ ಮಾತ್ರೆ", None)
    with_spaces = languages.format_reminder("kn-IN", "ಬಿಪಿ ಮಾತ್ರೆ", "   ")
    assert with_none == with_spaces


def test_format_reminder_rejects_invalid_language_and_empty_name():
    with pytest.raises(ValueError):
        languages.format_reminder("en-IN", "BP tablet")
    with pytest.raises(ValueError):
        languages.format_reminder("hi-IN", "   ")


@pytest.mark.parametrize("lang", ["hi-IN", "te-IN", "kn-IN"])
def test_ui_labels_have_all_elder_screen_keys(lang):
    expected_keys = {
        "start",
        "speak",
        "stop",
        "retry",
        "waiting",
        "answer",
        "speaking",
        "listening",
        "thinking",
        "done",
        "error",
    }
    labels = languages.get_ui_labels(lang)
    assert set(labels.keys()) == expected_keys
    for key in expected_keys:
        assert labels[key].strip()

    # Returned dict should be a copy, not the module-level dict.
    labels["start"] = "MUTATED"
    assert languages.get_ui_labels(lang)["start"] != "MUTATED"


def test_get_ui_labels_rejects_invalid_language():
    with pytest.raises(ValueError):
        languages.get_ui_labels("en-US")


def test_get_spoken_line_validates_language_and_key():
    assert languages.get_spoken_line("hi-IN", "taken") == "ठीक है, धन्यवाद।"
    with pytest.raises(ValueError):
        languages.get_spoken_line("en-IN", "taken")
    with pytest.raises(KeyError):
        languages.get_spoken_line("hi-IN", "unknown_key")
