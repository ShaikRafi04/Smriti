import re

import pytest
from fastapi.testclient import TestClient

from app import main

STATIC_DIR = main.STATIC_DIR


@pytest.fixture(scope="module")
def client():
    return TestClient(main.app)


def test_privacy_page_loads_without_auth(client):
    resp = client.get("/privacy")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    body = resp.text
    assert "Privacy notice" in body
    assert "Sarvam" in body
    assert "A reminder aid only. Not medical advice." in body


@pytest.mark.parametrize("path", ["/login", "/elder", "/family"])
def test_ui_pages_load_with_privacy_link(client, path):
    resp = client.get(path)
    assert resp.status_code == 200
    assert 'href="/privacy"' in resp.text
    assert "A reminder aid only. Not medical advice." in resp.text


@pytest.mark.parametrize(
    "filename",
    ["login.html", "elder.html", "family.html", "privacy.html"],
)
def test_html_is_csp_compatible_and_uses_local_scripts(filename):
    html = (STATIC_DIR / filename).read_text(encoding="utf-8")
    # No inline event handlers (onclick=, onload=, ...), inline style attributes,
    # inline <style> blocks or inline script bodies. External scripts must be same-origin.
    assert not re.search(r"<[^>]+\son[a-z]+\s*=", html, re.IGNORECASE)
    assert not re.search(r"\sstyle\s*=", html, re.IGNORECASE)
    assert not re.search(r"<style\b", html, re.IGNORECASE)
    for match in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.IGNORECASE | re.DOTALL):
        attrs, body = match.group(1), match.group(2)
        assert body.strip() == ""
        assert re.search(r'\bsrc="/static/[^"]+\.js"', attrs)
    assert not re.search(r"<script\b[^>]*\bsrc\s*=\s*['\"]https?://", html, re.IGNORECASE)
    assert not re.search(r"javascript:", html, re.IGNORECASE)


def test_dashboard_contains_account_privacy_controls():
    html = (STATIC_DIR / "family.html").read_text(encoding="utf-8")
    for marker in (
        'id="export-data-link"',
        'id="password-form"',
        'id="current-password"',
        'id="new-password"',
        'id="confirm-new-password"',
        'id="delete-account-form"',
        'id="delete-password"',
        'id="delete-confirm"',
    ):
        assert marker in html
    js = (STATIC_DIR / "family.js").read_text(encoding="utf-8")
    for endpoint in (
        "/api/account/password",
        "/api/account",
        "AbortController",
        "sessionGeneration",
    ):
        assert endpoint in js
