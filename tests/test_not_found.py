"""A dead address: a page for a person, the same JSON as before for a program. And /favicon.ico answers."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("PWP_DATA", tempfile.mkdtemp(prefix="pwp-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from pwp.app import app  # noqa: E402

BROWSER = {"accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}


def test_a_dead_address_shows_a_page_to_a_person():
    with TestClient(app) as c:
        en = c.get("/pricing", headers=BROWSER)
        assert en.status_code == 404 and en.headers["content-type"].startswith("text/html")
        assert "Nothing at this address" in en.text and 'href="/stamp"' in en.text and 'href="/docs"' in en.text
        fr = c.get("/fr/tarifs.html", headers=BROWSER)
        assert fr.status_code == 404 and "Rien à cette adresse" in fr.text and 'href="/fr/stamp"' in fr.text
        assert 'href="/fr" hreflang="fr"' in en.text.replace("\n", " ") or 'href="/fr"' in en.text   # language switch leads home


def test_programs_keep_the_answers_they_had():
    with TestClient(app) as c:
        assert c.get("/pricing").json() == {"detail": "Not Found"}              # no HTML asked: as before
        for path in ("/api/v1/no-such-route", "/.well-known/nothing", "/logo.png", "/notes.md", "/sdk/nothing"):
            r = c.get(path, headers=BROWSER)                                     # API and file addresses: as before
            assert r.status_code == 404 and r.json() == {"detail": "Not Found"}, path
        assert c.post("/pricing", headers=BROWSER).json() == {"detail": "Not Found"}
        # an error raised by a route keeps the error format of the API, whoever asks
        r = c.get("/api/v1/payments/pwpc_unknown", headers=BROWSER)
        assert not r.headers["content-type"].startswith("text/html")


def test_the_icon_address_programs_ask_for_answers():
    with TestClient(app) as c:
        ico, svg = c.get("/favicon.ico"), c.get("/favicon.svg")
        assert ico.status_code == 200 and ico.headers["content-type"].startswith("image/svg+xml")
        assert ico.content == svg.content
