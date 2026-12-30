import base64
import hashlib
import json
import os
import time
from unittest.mock import MagicMock

import pytest
import requests

from app import sarvam

FAKE_API_KEY = "sk_test_super_secret_key_12345"
SAMPLE_WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "


def _mock_response(status_code=200, json_data=None, text=""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    if json_data is not None:
        resp.json.return_value = json_data
    else:
        resp.json.side_effect = ValueError("No JSON body")
    return resp


@pytest.fixture
def isolated_env(monkeypatch, tmp_path):
    cache_dir = tmp_path / "cache"
    monkeypatch.setattr(sarvam, "CACHE_DIR", cache_dir)
    monkeypatch.setenv("SARVAM_API_KEY", FAKE_API_KEY)
    return cache_dir


def test_speak_happy_path_and_cache_hit(isolated_env, monkeypatch):
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        b64 = base64.b64encode(SAMPLE_WAV).decode("ascii")
        return _mock_response(200, {"audios": [b64]})

    monkeypatch.setattr(requests, "post", fake_post)

    first = sarvam.speak("नमस्ते।", "hi-IN")
    assert first == SAMPLE_WAV
    assert len(calls) == 1

    url, kwargs = calls[0]
    assert url == "https://api.sarvam.ai/text-to-speech"
    assert kwargs["timeout"] == 20
    assert kwargs["headers"]["api-subscription-key"] == FAKE_API_KEY
    assert kwargs["json"] == {
        "text": "नमस्ते।",
        "language_code": "hi-IN",
        "model": "bulbul:v3",
        "speaker": "shubh",
    }

    # Verify cache filename uses SHA-256 of (text, lang, speaker, model).
    expected_key = hashlib.sha256(
        json.dumps(
            ["नमस्ते।", "hi-IN", "shubh", "bulbul:v3"],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    cached_file = isolated_env / f"{expected_key}.wav"
    assert cached_file.is_file()
    assert cached_file.read_bytes() == SAMPLE_WAV

    # Second call must be a cache hit and not call requests.post.
    second = sarvam.speak("नमस्ते।", "hi-IN")
    assert second == SAMPLE_WAV
    assert len(calls) == 1


def test_speak_cache_key_differs_by_language(isolated_env, monkeypatch):
    call_count = 0

    def fake_post(url, **kwargs):
        nonlocal call_count
        call_count += 1
        audio = f"AUDIO-{kwargs['json']['language_code']}".encode("utf-8")
        return _mock_response(200, {"audios": [base64.b64encode(audio).decode("ascii")]})

    monkeypatch.setattr(requests, "post", fake_post)

    hi_audio = sarvam.speak("test", "hi-IN")
    kn_audio = sarvam.speak("test", "kn-IN")
    assert hi_audio != kn_audio
    assert call_count == 2


def test_speak_validates_language_and_text_length(isolated_env, monkeypatch):
    post_mock = MagicMock()
    monkeypatch.setattr(requests, "post", post_mock)

    with pytest.raises(ValueError):
        sarvam.speak("hello", "en-IN")

    with pytest.raises(ValueError):
        sarvam.speak("", "hi-IN")

    with pytest.raises(ValueError):
        sarvam.speak("a" * 2501, "hi-IN")

    post_mock.assert_not_called()


def test_transcribe_happy_path(isolated_env, monkeypatch):
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return _mock_response(200, {"transcript": "हाँ, ले ली"})

    monkeypatch.setattr(requests, "post", fake_post)

    result = sarvam.transcribe(SAMPLE_WAV, "reply.wav", "audio/wav", "hi-IN")
    assert result == "हाँ, ले ली"
    assert len(calls) == 1

    url, kwargs = calls[0]
    assert url == "https://api.sarvam.ai/speech-to-text"
    assert kwargs["timeout"] == 20
    assert kwargs["headers"] == {"api-subscription-key": FAKE_API_KEY}
    assert kwargs["files"] == {"file": ("reply.wav", SAMPLE_WAV, "audio/wav")}
    assert kwargs["data"] == {
        "model": "saaras:v4",
        "mode": "transcribe",
        "language_code": "hi-IN",
    }


def test_transcribe_validates_language_and_audio(isolated_env, monkeypatch):
    post_mock = MagicMock()
    monkeypatch.setattr(requests, "post", post_mock)

    with pytest.raises(ValueError):
        sarvam.transcribe(SAMPLE_WAV, "a.wav", "audio/wav", "en-US")

    with pytest.raises(ValueError):
        sarvam.transcribe(b"", "a.wav", "audio/wav", "kn-IN")

    post_mock.assert_not_called()


@pytest.mark.parametrize("status_code", [429, 500, 502, 503])
def test_retries_once_on_429_and_5xx_then_succeeds(isolated_env, monkeypatch, status_code):
    responses = [
        _mock_response(status_code, text="temporary issue"),
        _mock_response(200, {"transcript": "ಹೌದು, ತಗೊಂಡೆ"}),
    ]
    post_mock = MagicMock(side_effect=responses)
    monkeypatch.setattr(requests, "post", post_mock)

    result = sarvam.transcribe(SAMPLE_WAV, "reply.wav", "audio/wav", "kn-IN")
    assert result == "ಹೌದು, ತಗೊಂಡೆ"
    assert post_mock.call_count == 2


@pytest.mark.parametrize("status_code", [429, 500, 503])
def test_stops_after_one_retry_on_persistent_429_or_5xx(isolated_env, monkeypatch, status_code):
    post_mock = MagicMock(return_value=_mock_response(status_code, text=f"err {FAKE_API_KEY}"))
    monkeypatch.setattr(requests, "post", post_mock)

    with pytest.raises(sarvam.SarvamError) as exc_info:
        sarvam.transcribe(SAMPLE_WAV, "reply.wav", "audio/wav", "te-IN")

    assert post_mock.call_count == 2
    assert FAKE_API_KEY not in str(exc_info.value)


@pytest.mark.parametrize("exc_cls", [requests.Timeout, requests.ConnectionError])
def test_retries_once_on_network_or_timeout_error(isolated_env, monkeypatch, exc_cls):
    b64 = base64.b64encode(SAMPLE_WAV).decode("ascii")
    post_mock = MagicMock(
        side_effect=[
            exc_cls(f"boom {FAKE_API_KEY}"),
            _mock_response(200, {"audios": [b64]}),
        ]
    )
    monkeypatch.setattr(requests, "post", post_mock)

    audio = sarvam.speak("సరే", "te-IN")
    assert audio == SAMPLE_WAV
    assert post_mock.call_count == 2


def test_network_error_after_retry_hides_api_key(isolated_env, monkeypatch):
    post_mock = MagicMock(side_effect=requests.Timeout(f"timeout with {FAKE_API_KEY}"))
    monkeypatch.setattr(requests, "post", post_mock)

    with pytest.raises(sarvam.SarvamError) as exc_info:
        sarvam.speak("ಸರಿ", "kn-IN")

    assert post_mock.call_count == 2
    assert FAKE_API_KEY not in str(exc_info.value)
    assert exc_info.value.__cause__ is None


@pytest.mark.parametrize("status_code", [403, 422])
def test_does_not_retry_on_403_or_422_and_hides_api_key(isolated_env, monkeypatch, status_code):
    post_mock = MagicMock(
        return_value=_mock_response(status_code, text=f"Invalid request for key {FAKE_API_KEY}")
    )
    monkeypatch.setattr(requests, "post", post_mock)

    with pytest.raises(sarvam.SarvamError) as exc_info:
        sarvam.speak("नमस्ते", "hi-IN")

    assert post_mock.call_count == 1
    assert FAKE_API_KEY not in str(exc_info.value)
    assert str(status_code) in str(exc_info.value)


def test_missing_api_key_raises_clean_error_for_uncached_calls(isolated_env, monkeypatch):
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.setattr(requests, "post", MagicMock())

    with pytest.raises(sarvam.SarvamError) as exc_info:
        sarvam.speak("नमस्ते", "hi-IN")
    assert "SARVAM_API_KEY" in str(exc_info.value)


def test_retry_uses_backoff_sleep_between_attempts(isolated_env, monkeypatch):
    sleep_mock = MagicMock()
    monkeypatch.setattr(sarvam.time, "sleep", sleep_mock)
    post_mock = MagicMock(
        side_effect=[
            _mock_response(429, text="slow down"),
            _mock_response(200, {"transcript": "haan"}),
        ]
    )
    monkeypatch.setattr(requests, "post", post_mock)

    assert sarvam.transcribe(SAMPLE_WAV, "reply.wav", "audio/wav", "hi-IN") == "haan"
    assert post_mock.call_count == 2
    sleep_mock.assert_called_once_with(sarvam.RETRY_BASE_DELAY_SECONDS)


def test_422_error_does_not_echo_upstream_body(isolated_env, monkeypatch):
    sensitive = "private transcript about a medicine"
    post_mock = MagicMock(
        return_value=_mock_response(422, text=f"detail: {sensitive} {FAKE_API_KEY}")
    )
    monkeypatch.setattr(requests, "post", post_mock)

    with pytest.raises(sarvam.SarvamError) as exc_info:
        sarvam.speak("नमस्ते", "hi-IN")
    message = str(exc_info.value)
    assert "422" in message
    assert sensitive not in message
    assert FAKE_API_KEY not in message
    assert post_mock.call_count == 1


def test_cleanup_tts_cache_removes_only_old_wav_files(isolated_env, monkeypatch):
    cache_dir = isolated_env
    cache_dir.mkdir(parents=True, exist_ok=True)
    old = cache_dir / "old.wav"
    recent = cache_dir / "recent.wav"
    other = cache_dir / "keep.txt"
    old.write_bytes(b"old")
    recent.write_bytes(b"new")
    other.write_text("keep")
    now = time.time()
    old_time = now - 40 * 24 * 3600
    for path in (old, recent, other):
        os.utime(path, (old_time if path is old else now, old_time if path is old else now))

    removed = sarvam.cleanup_tts_cache(max_age_days=30, cache_dir=cache_dir)
    assert removed == 1
    assert not old.exists()
    assert recent.exists()
    assert other.exists()


def test_tts_cache_can_be_disabled_with_env(isolated_env, monkeypatch):
    monkeypatch.setenv("SMRITI_TTS_CACHE", "0")
    b64 = base64.b64encode(SAMPLE_WAV).decode("ascii")
    post_mock = MagicMock(return_value=_mock_response(200, {"audios": [b64]}))
    monkeypatch.setattr(requests, "post", post_mock)

    assert sarvam.speak("नमस्ते", "hi-IN") == SAMPLE_WAV
    assert sarvam.speak("नमस्ते", "hi-IN") == SAMPLE_WAV
    assert post_mock.call_count == 2
    assert not isolated_env.exists() or list(isolated_env.glob("*.wav")) == []
