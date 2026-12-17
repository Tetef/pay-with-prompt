"""Canonical name: substitution in served content, 301 for HTML pages on alias hosts only."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("PWP_DATA", tempfile.mkdtemp(prefix="pwp-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from pwp import siteconf  # noqa: E402
from pwp.app import app  # noqa: E402

COM = "https://paywithprompt.com"
TECH = "https://paywithprompt.tech"


class CanonicalTech(unittest.TestCase):
    def setUp(self):
        self._saved = (siteconf.canonical(), list(siteconf._aliases))
        siteconf.set_site(TECH, [COM])
        self._ctx = TestClient(app, follow_redirects=False)
        self.client = self._ctx.__enter__()

    def tearDown(self):
        self._ctx.__exit__(None, None, None)
        siteconf.set_site(*self._saved)

    def test_html_pages_redirect_from_alias(self):
        for path in ("/", "/stamp", "/fr/docs"):
            res = self.client.get(path, headers={"host": "paywithprompt.com"})
            self.assertEqual(res.status_code, 301, path)
            self.assertEqual(res.headers["location"], TECH + path)

    def test_query_string_is_kept(self):
        res = self.client.get("/stamp?x=1&y=a", headers={"host": "paywithprompt.com"})
        self.assertEqual(res.status_code, 301)
        self.assertEqual(res.headers["location"], TECH + "/stamp?x=1&y=a")

    def test_canonical_host_serves_tech_only(self):
        for path in ("/", "/stamp", "/docs", "/fr"):
            res = self.client.get(path, headers={"host": "paywithprompt.tech"})
            self.assertEqual(res.status_code, 200, path)
            self.assertIn(TECH, res.text)
            self.assertNotIn(COM, res.text, path)
            self.assertIn("contact@paywithprompt.com", res.text) if path == "/" else None

    def test_unknown_host_is_never_redirected(self):
        for host in ("127.0.0.1:8091", "testserver"):
            self.assertEqual(self.client.get("/", headers={"host": host}).status_code, 200)

    def test_everything_else_answers_on_both_hosts(self):
        for host in ("paywithprompt.com", "paywithprompt.tech"):
            h = {"host": host, "x-real-ip": "198.51.100.201"}
            for path in ("/llms.txt", "/AGENTS.md", "/install.md", "/server.json", "/api/v1/merchants",
                         "/stamp/verify.py", "/robots.txt", "/.well-known/mcp-registry-auth"):
                res = self.client.get(path, headers=h)
                self.assertEqual(res.status_code, 200, (host, path))
            res = self.client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1}, headers=h)
            self.assertNotIn(res.status_code, (301, 302, 307, 308), host)
            res = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=h)
            self.assertNotIn(res.status_code, (301, 302, 307, 308), host)

    def test_text_files_use_canonical_name(self):
        for path in ("/llms.txt", "/AGENTS.md", "/install.md", "/server.json", "/stamp/verify.py", "/llms-full.txt"):
            body = self.client.get(path, headers={"host": "paywithprompt.com"}).text
            self.assertIn(TECH, body, path)
            self.assertNotIn(COM, body, path)
        # the MCP registry namespace is not a URL and must not change
        self.assertIn("com.paywithprompt/pay-with-prompt", self.client.get("/server.json").text)

    def test_api_links_use_canonical_name(self):
        res = self.client.get("/robots.txt")
        self.assertIn(TECH + "/sitemap.xml", res.text)


class CanonicalDefault(unittest.TestCase):
    def test_default_is_com_and_never_redirects(self):
        self.assertEqual(siteconf.canonical(), COM)
        with TestClient(app, follow_redirects=False) as client:
            res = client.get("/", headers={"host": "paywithprompt.com"})
            self.assertEqual(res.status_code, 200)
            self.assertIn(COM, res.text)
            self.assertNotIn("paywithprompt.tech", client.get("/llms.txt").text)


if __name__ == "__main__":
    unittest.main()
