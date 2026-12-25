from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app import main, sarvam
from app.main import app


def test_hello_page_loads():
    client = TestClient(app)
    response = client.get("/")
    assert response.status_code == 200
    assert "Smriti" in response.text
    assert "Not medical advice" in response.text


def test_test_page_serves_elder_html():
    client = TestClient(app)
    response = client.get("/test")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Not medical advice" in response.text
    assert "hi-IN" in response.text
    assert "te-IN" in response.text
    assert "kn-IN" in response.text


@pytest.mark.parametrize("lang", ["hi-IN", "te-IN", "kn-IN"])
def test_api_test_speak_returns_wav(monkeypatch, lang):
    fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    speak_mock = MagicMock(return_value=fake_wav)
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    client = TestClient(app)
    response = client.get("/api/test/speak", params={"lang": lang})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("audio/wav")
    assert response.content == fake_wav
    assert speak_mock.call_count == 1
    called_text, called_lang = speak_mock.call_args.args
    assert isinstance(called_text, str) and called_text.strip()
    assert called_lang == lang


def test_api_test_speak_defaults_to_kn_in(monkeypatch):
    fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    speak_mock = MagicMock(return_value=fake_wav)
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    client = TestClient(app)
    response = client.get("/api/test/speak")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("audio/wav")
    assert speak_mock.call_args.args[1] == "kn-IN"


def test_api_test_speak_rejects_invalid_lang(monkeypatch):
    speak_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    client = TestClient(app)
    response = client.get("/api/test/speak", params={"lang": "en-US"})

    assert response.status_code == 400
    speak_mock.assert_not_called()


def test_api_test_speak_returns_502_on_sarvam_error(monkeypatch):
    speak_mock = MagicMock(side_effect=sarvam.SarvamError("Sarvam unavailable"))
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    client = TestClient(app)
    response = client.get("/api/test/speak", params={"lang": "hi-IN"})

    assert response.status_code == 502
    assert "Sarvam unavailable" in response.json()["detail"]


def test_api_test_listen_happy_path(monkeypatch):
    fake_audio = b"webm-sample-bytes"
    transcribe_mock = MagicMock(return_value="हाँ, ले ली")
    classify_mock = MagicMock(return_value="taken")
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)
    monkeypatch.setattr(main.sarvam, "classify", classify_mock)

    client = TestClient(app)
    response = client.post(
        "/api/test/listen",
        files={"file": ("reply.webm", fake_audio, "audio/webm")},
        data={"lang": "hi-IN"},
    )

    assert response.status_code == 200
    assert response.json() == {"transcript": "हाँ, ले ली", "label": "taken"}
    transcribe_mock.assert_called_once_with(fake_audio, "reply.webm", "audio/webm", "hi-IN")
    classify_mock.assert_called_once_with("हाँ, ले ली")


def test_api_test_listen_rejects_file_over_2mb(monkeypatch):
    oversized = b"x" * (2 * 1024 * 1024 + 1)
    transcribe_mock = MagicMock()
    classify_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)
    monkeypatch.setattr(main.sarvam, "classify", classify_mock)

    client = TestClient(app)
    response = client.post(
        "/api/test/listen",
        files={"file": ("big.webm", oversized, "audio/webm")},
        data={"lang": "kn-IN"},
    )

    assert response.status_code == 413
    transcribe_mock.assert_not_called()
    classify_mock.assert_not_called()


def test_api_test_listen_rejects_empty_file(monkeypatch):
    transcribe_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)

    client = TestClient(app)
    response = client.post(
        "/api/test/listen",
        files={"file": ("empty.webm", b"", "audio/webm")},
        data={"lang": "kn-IN"},
    )

    assert response.status_code == 400
    transcribe_mock.assert_not_called()


def test_api_test_listen_rejects_invalid_lang(monkeypatch):
    transcribe_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)

    client = TestClient(app)
    response = client.post(
        "/api/test/listen",
        files={"file": ("reply.webm", b"abc", "audio/webm")},
        data={"lang": "fr-FR"},
    )

    assert response.status_code == 400
    transcribe_mock.assert_not_called()


def test_api_test_listen_returns_502_on_transcribe_error(monkeypatch):
    transcribe_mock = MagicMock(side_effect=sarvam.SarvamError("STT failed"))
    classify_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)
    monkeypatch.setattr(main.sarvam, "classify", classify_mock)

    client = TestClient(app)
    response = client.post(
        "/api/test/listen",
        files={"file": ("reply.webm", b"abc", "audio/webm")},
        data={"lang": "te-IN"},
    )

    assert response.status_code == 502
    assert "STT failed" in response.json()["detail"]
    classify_mock.assert_not_called()
