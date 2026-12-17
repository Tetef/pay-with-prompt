"""The public method page: both languages, key phrases, no identity, in the sitemap."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("PWP_DATA", tempfile.mkdtemp(prefix="pwp-test-"))
_LIST = Path(tempfile.mkdtemp(prefix="pwp-excl-")) / "usage-exclusions.toml"
_LIST.write_text("", encoding="utf-8")
os.environ["USAGE_EXCLUSIONS"] = str(_LIST)

from fastapi.testclient import TestClient  # noqa: E402

from pwp import seed, store  # noqa: E402
from pwp.app import app  # noqa: E402

import pytest  # noqa: E402

# Written when the depositor paid the solver: that rule stays in the code and is still checked here.
pytestmark = pytest.mark.paid_deposit

IP = "198.51.100.77"
_ANSWERS = {row["id"]: row["spec"] for row in seed._PROMPTS}


class HowWeCountTest(unittest.TestCase):
    def setUp(self):
        # Another test file sets its own list at import: the last import would win.
        os.environ["USAGE_EXCLUSIONS"] = str(_LIST)
        self._ctx = TestClient(app)
        self.client = self._ctx.__enter__()

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def test_pages_and_phrases(self):
        en = self.client.get("/how-we-count")
        fr = self.client.get("/fr/how-we-count")
        self.assertEqual(en.status_code, 200)
        self.assertEqual(fr.status_code, 200)
        for phrase in ("We count real outside users every week", "A simple visit does not count", "two different weeks", "Known limits"):
            self.assertIn(phrase, en.text)
        for phrase in ("Comment nous comptons", "Une simple visite ne compte pas", "deux semaines différentes", "Limites connues"):
            self.assertIn(phrase, fr.text)
        self.assertIn('href="/how-we-count"', en.text)
        self.assertIn('href="/fr/how-we-count"', fr.text)

    def test_no_inline_style_or_script_from_page(self):
        tpl = (ROOT / "src/pwp/templates/how_we_count.html").read_text(encoding="utf-8")
        self.assertNotIn("style=", tpl)
        self.assertNotIn("<script", tpl)

    def test_no_identity_or_address(self):
        head = {"x-real-ip": IP}
        co = self.client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1}, headers=head).json()
        done = self.client.post(
            "/api/v1/checkout/answer",
            json={"checkout": co["checkout"], "answer": _ANSWERS[co["prompt"]["id"]]},
            headers=head,
        )
        self.assertEqual(done.json()["code"], "PAID", done.text)
        fp = __import__("pwp.usagecount", fromlist=["x"]).fingerprint(IP)
        for path in ("/how-we-count", "/fr/how-we-count"):
            html = self.client.get(path).text
            self.assertIn("<table>", html)
            for secret in (IP, fp, co["checkout"], "net:", "agent:"):
                self.assertNotIn(secret, html)
        self.assertNotIn("No outside user measured so far", self.client.get("/how-we-count").text)

    def test_zero_says_so(self):
        real = store.usage_totals
        store.usage_totals = lambda since, now: {"weeks": [], "users": 0, "returning": 0}
        try:
            self.assertIn("No outside user measured so far", self.client.get("/how-we-count").text)
            self.assertIn("Aucun utilisateur extérieur mesuré à ce jour", self.client.get("/fr/how-we-count").text)
        finally:
            store.usage_totals = real

    def test_sitemap(self):
        sm = self.client.get("/sitemap.xml").text
        self.assertIn("/how-we-count</loc>", sm)
        self.assertIn("/fr/how-we-count</loc>", sm)


if __name__ == "__main__":
    unittest.main()
