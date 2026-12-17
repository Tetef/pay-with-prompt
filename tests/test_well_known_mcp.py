"""/.well-known/mcp.json: what open MCP directories look for on the domain before they list a server."""

from __future__ import annotations

import json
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


class WellKnownMcp(unittest.TestCase):
    def setUp(self):
        self._saved = (siteconf.canonical(), list(siteconf._aliases))
        siteconf.set_site(TECH, [COM])
        self._ctx = TestClient(app, follow_redirects=False)
        self.client = self._ctx.__enter__()

    def tearDown(self):
        self._ctx.__exit__(None, None, None)
        siteconf.set_site(*self._saved)

    def test_it_repeats_server_json_under_the_canonical_name(self):
        entry = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
        for host in ("paywithprompt.tech", "paywithprompt.com"):   # never redirected: machines read it
            res = self.client.get("/.well-known/mcp.json", headers={"host": host, "x-real-ip": "198.51.100.202"})
            self.assertEqual(res.status_code, 200, host)
            self.assertTrue(res.headers["content-type"].startswith("application/json"))
            got = res.json()
            self.assertEqual(got["server"]["version"], entry["version"])
            self.assertEqual(got["server"]["description"], entry["description"])
            self.assertEqual(got["server"]["endpoints"], {"streamable-http": TECH + "/mcp"})
            self.assertEqual(got["server"]["homepage"], TECH)
            self.assertEqual(got["install"], {"remote": TECH + "/mcp", "guide": TECH + "/install.md"})
            self.assertEqual(got["registry"], {"mcp": entry["name"]})
        guide = self.client.get("/install.md", headers={"host": "paywithprompt.tech", "x-real-ip": "198.51.100.202"})
        self.assertEqual(guide.status_code, 200)


if __name__ == "__main__":
    unittest.main()
