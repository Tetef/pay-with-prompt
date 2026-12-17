"""Stamp on a name of its own (config/site.toml, [services])."""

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

from pwp import app as appmod  # noqa: E402
from pwp import mcp_server, siteconf  # noqa: E402
from pwp.app import app  # noqa: E402

COM = "https://paywithprompt.com"
TECH = "https://paywithprompt.tech"
STAMP = "https://stamp.paywithprompt.tech"
MAIN_H, STAMP_H = "paywithprompt.tech", "stamp.paywithprompt.tech"
GONE_H = "transcript.paywithprompt.tech"   # a retired service: its name goes to the home page


class _Names(unittest.TestCase):
    live = True

    def setUp(self):
        self._saved = (siteconf.canonical(), list(siteconf._aliases), siteconf.services())
        siteconf.set_site(TECH, [COM])
        siteconf.set_services({"stamp": STAMP}, self.live)
        self._ctx = TestClient(app, follow_redirects=False)
        self.client = self._ctx.__enter__()

    def tearDown(self):
        self._ctx.__exit__(None, None, None)
        canonical, aliases, names = self._saved
        siteconf.set_site(canonical, aliases)
        live = names.pop("live")
        siteconf.set_services(names, live)

    def get(self, host, path, **kw):
        return self.client.get(path, headers={"host": host, "x-real-ip": "198.51.100.210", **kw})


class Live(_Names):
    def test_each_service_answers_at_the_root_of_its_name(self):
        for host, base, word in ((STAMP_H, STAMP, 'data-name="stamp-'),):
            for path, lang in (("/", "en"), ("/fr", "fr"), ("/fr/", "fr")):
                res = self.get(host, path)
                self.assertEqual(res.status_code, 200, host + path)
                self.assertIn(f'<html lang="{lang}"', res.text)
                self.assertIn(word, res.text)
                self.assertIn(f'<link rel="canonical" href="{base}{"/fr" if lang == "fr" else "/"}">', res.text)
                self.assertIn(f'hreflang="fr" href="{base}/fr"', res.text)

    def test_links_of_a_service_page(self):
        text = self.get(STAMP_H, "/").text
        self.assertIn(f'href="{TECH}/"', text)                      # home of the main site
        self.assertIn(f'href="{TECH}/privacy"', text)
        self.assertIn(f'href="{TECH}/mentions"', text)
        self.assertIn('href="/fr"', text)                           # its own French page
        self.assertIn('href="/verify.py"', text)
        self.assertIn('href="/api/v1/key"', text)
        self.assertIn('href="/static/stamp.css', text)              # shared files stay local
        self.assertIn('src="/static/stamp.js', text)
        self.assertIn(f"POST {STAMP}/api/v1/receipts", text)        # what an agent is told to call
        self.assertIn("at stamp.paywithprompt.tech</p>", text)      # the sentence to give to an agent
        self.assertNotIn('href="/stamp', text)
        self.assertNotIn(TECH + "/stamp", text)
        french = self.get(STAMP_H, "/fr").text
        self.assertIn(f'href="{TECH}/fr"', french)
        self.assertIn("sur stamp.paywithprompt.tech</p>", french)
        self.assertIn('href="/"', french)                           # language switch, English page

    def test_links_of_the_main_site(self):
        for path, stamp in (("/", STAMP + "/"), ("/fr", STAMP + "/fr")):
            text = self.get(MAIN_H, path).text
            self.assertIn(f'href="{stamp}"', text)
            self.assertNotIn("ranscript", text)                    # Transcript left the site
            self.assertIn(f'href="{stamp}#', text)                  # the "try it" button keeps its anchor
            self.assertNotIn('href="/stamp', text)
            self.assertNotIn('href="/fr/stamp', text)
            self.assertNotIn(TECH + "/stamp", text)
            self.assertIn('href="/docs"' if path == "/" else 'href="/fr/docs"', text)

    def test_old_addresses_of_the_pages_redirect(self):
        for host in (MAIN_H, "paywithprompt.com"):
            for path, target in (
                ("/stamp", STAMP + "/"),
                ("/fr/stamp", STAMP + "/fr"),
                ("/transcript", TECH + "/"),
                ("/scan", TECH + "/"),
                ("/fr/transcript", TECH + "/fr"),
                ("/fr/scan", TECH + "/fr"),
                ("/stamp?x=1&y=a", STAMP + "/?x=1&y=a"),
            ):
                res = self.get(host, path)
                self.assertEqual(res.status_code, 301, host + path)
                self.assertEqual(res.headers["location"], target)
        res = self.get(STAMP_H, "/stamp")                            # prefix left in by a client
        self.assertEqual((res.status_code, res.headers["location"]), (301, STAMP + "/"))
        for path in ("/", "/fr/transcript", "/api/v1/paper"):
            res = self.get(GONE_H, path)
            self.assertEqual((res.status_code, res.headers["location"]), (301, TECH + "/"), path)

    def test_pages_of_the_main_site_asked_on_a_service_name_go_home(self):
        for path in ("/docs", "/fr/privacy", "/terms"):
            res = self.get(STAMP_H, path)
            self.assertEqual((res.status_code, res.headers["location"]), (301, TECH + path))

    def test_api_answers_under_both_addresses(self):
        short = self.get(STAMP_H, "/api/v1/key")
        self.assertEqual(short.status_code, 200)
        for host, path in ((MAIN_H, "/stamp/api/v1/key"), (STAMP_H, "/stamp/api/v1/key"), ("paywithprompt.com", "/stamp/api/v1/key")):
            res = self.get(host, path)
            self.assertEqual(res.status_code, 200, host + path)
            self.assertEqual(res.json(), short.json())
        digest = "ab" * 32
        for host, path in ((STAMP_H, "/api/v1/receipts"), (MAIN_H, "/stamp/api/v1/receipts")):
            res = self.get(host, path + "?sha256=" + digest)
            self.assertEqual(res.status_code, 200, host + path)
            self.assertEqual(res.json()["receipts"], [])
        self.assertEqual(self.get(STAMP_H, "/verify.py").status_code, 200)
        self.assertEqual(self.get(STAMP_H, "/r/st_unknown").status_code, 404)
        self.assertEqual(self.get(MAIN_H, "/transcript/api/v1/paper").status_code, 404)   # no such route any more

    def test_payment_api_answers_on_a_service_name(self):
        # The Stamp page pays from the browser with same-origin requests.
        body = {"merchant": "stamp", "units": 1, "tasks": "text"}
        res = self.client.post("/api/v1/checkout", json=body, headers={"host": STAMP_H, "x-real-ip": "198.51.100.212"})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertTrue(res.json()["checkout"].startswith("pwpc_"))
        self.assertEqual(self.get(STAMP_H, "/api/v1/health").json()["names"], {"stamp": STAMP, "live": True})

    def test_every_route_of_a_service_is_reachable_on_its_name(self):
        seen = 0
        for route in app.routes:
            path = getattr(route, "path", "")
            name = siteconf.service_of_path(path)
            if not name:
                continue
            seen += 1
            concrete = path.replace("{receipt_id}", "x").replace("{page_token}", "x")
            self.assertNotIn("{", concrete, path)
            public = siteconf.outward(concrete)
            base = STAMP
            self.assertTrue(public.startswith(base + "/"), public)
            self.assertEqual(siteconf.inward(STAMP_H, public[len(base):]), concrete, path)
        self.assertGreaterEqual(seen, 8)

    def test_receipt_links_use_the_name(self):
        receipt = {"id": "st_abc", "bitcoin": {"status": "pending", "proof": "/stamp/api/v1/receipts/st_abc.ots"}}
        for links in (appmod._stamp_links(receipt), mcp_server._receipt_links(receipt)):
            self.assertEqual(links["url"], STAMP + "/api/v1/receipts/st_abc")
            self.assertEqual(links["page"], STAMP + "/r/st_abc")
            self.assertEqual(links["bitcoin"]["proof"], STAMP + "/api/v1/receipts/st_abc.ots")
        self.assertEqual(receipt["bitcoin"]["proof"], "/stamp/api/v1/receipts/st_abc.ots")

    def test_documents_name_the_services(self):
        for path in ("/AGENTS.md", "/llms.txt", "/install.md", "/llms-full.txt"):
            text = self.get(MAIN_H, path).text
            self.assertIn(STAMP, text, path)
            self.assertNotIn(TECH + "/stamp", text, path)
            self.assertNotIn(COM + "/", text, path)
        self.assertIn(STAMP + "/api/v1/receipts", self.get(MAIN_H, "/install.md").text)
        for path in ("/AGENTS.md", "/llms.txt", "/install.md", "/merchant.md", "/openapi.json"):
            self.assertNotIn("ranscript", self.get(MAIN_H, path).text, path)   # gone from the documents too
        self.assertEqual(self.get(MAIN_H, "/.well-known/mcp.json").json()["install"]["remote"], TECH + "/mcp")
        # The script keeps the main name: the API answers under both addresses.
        self.assertIn(f'BASE = "{TECH}"', self.get(STAMP_H, "/verify.py").text)

    def test_robots_and_sitemap_per_name(self):
        main = self.get(MAIN_H, "/sitemap.xml").text
        self.assertIn(f"<loc>{TECH}/docs</loc>", main)
        self.assertNotIn("stamp", main)
        self.assertNotIn("transcript", main)
        self.assertIn(f"Sitemap: {TECH}/sitemap.xml", self.get(MAIN_H, "/robots.txt").text)
        for host, base in ((STAMP_H, STAMP),):
            text = self.get(host, "/sitemap.xml").text
            self.assertEqual(text.count("<loc>"), 2)
            self.assertIn(f"<loc>{base}/</loc>", text)
            self.assertIn(f"<loc>{base}/fr</loc>", text)
            self.assertIn(f"Sitemap: {base}/sitemap.xml", self.get(host, "/robots.txt").text)

    def test_unknown_host_keeps_one_site(self):
        for host in ("127.0.0.1:8091", "testserver"):
            res = self.get(host, "/stamp")
            self.assertEqual(res.status_code, 200)
            self.assertIn('href="/fr/stamp"', res.text)


class NotLive(_Names):
    live = False

    def test_nothing_changes_on_the_main_site(self):
        for path in ("/", "/stamp", "/fr/stamp", "/AGENTS.md", "/llms.txt", "/install.md", "/sitemap.xml", "/robots.txt"):
            res = self.get(MAIN_H, path)
            self.assertEqual(res.status_code, 200, path)
            # a house task of the home page names the address of Stamp's page, whatever the setting
            self.assertNotIn("stamp.paywithprompt", res.text.replace("Read https://stamp.paywithprompt.tech/.", ""), path)
        page = self.get(MAIN_H, "/stamp").text
        self.assertIn('href="/fr/stamp"', page)
        self.assertIn("at paywithprompt.tech/stamp</p>", page)      # until the name is served
        self.assertIn(f"POST {TECH}/stamp/api/v1/receipts", page)
        self.assertIn(f"<loc>{TECH}/stamp</loc>", self.get(MAIN_H, "/sitemap.xml").text)
        receipt = {"id": "st_abc", "bitcoin": {"status": "pending", "proof": "/stamp/api/v1/receipts/st_abc.ots"}}
        self.assertEqual(appmod._stamp_links(receipt)["page"], TECH + "/stamp/r/st_abc")
        self.assertEqual(self.get(MAIN_H, "/api/v1/health").json()["names"]["live"], False)

    def test_a_page_asked_on_a_name_goes_to_the_main_site(self):
        for host, path, target in (
            (STAMP_H, "/", TECH + "/stamp"),
            (STAMP_H, "/fr", TECH + "/fr/stamp"),
            (STAMP_H, "/docs", TECH + "/docs"),
        ):
            res = self.get(host, path)
            self.assertEqual((res.status_code, res.headers["location"]), (301, target), host + path)
        self.assertEqual(self.get(STAMP_H, "/api/v1/key").status_code, 200)


class NoNames(unittest.TestCase):
    def test_without_configuration_a_service_name_is_an_unknown_host(self):
        self.assertEqual(siteconf.services(), {"live": False})
        with TestClient(app, follow_redirects=False) as client:
            res = client.get("/", headers={"host": STAMP_H})
            self.assertEqual(res.status_code, 200)
            self.assertIn("Agents pay with work.", res.text)
            self.assertEqual(client.get("/api/v1/key", headers={"host": STAMP_H}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
