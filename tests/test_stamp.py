"""Stamp: a signed timestamp receipt for a digest, paid with one voucher. No network here."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("PWP_DATA", tempfile.mkdtemp(prefix="pwp-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from pwp import ots, stamp, store  # noqa: E402
from pwp.app import app  # noqa: E402
from pwp.seed import _PROMPTS  # noqa: E402

EXAMPLE = (ROOT / "tests" / "data" / "incomplete.txt.ots").read_bytes()
SPEC = {row["id"]: row["spec"] for row in _PROMPTS}
_ip = iter(range(10, 250))


def _calendar(digest: bytes) -> bytes:
    """What one calendar answers: its own nonce, a hash, then a pending attestation."""
    uri = b"https://alice.btc.calendar.opentimestamps.org"
    return b"\xf0\x04cal1\x08\x00" + ots.PENDING + bytes([len(uri) + 1, len(uri)]) + uri


def _voucher(client, head):
    co = client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1}, headers=head).json()
    assert co["ok"] and co["cost"] == 4 and co["prompt"]["merchant"] == "stamp", co
    done = client.post(
        "/api/v1/checkout/answer", json={"checkout": co["checkout"], "answer": SPEC[co["prompt"]["id"]]}, headers=head
    ).json()
    assert done["code"] == "PAID", done
    return done["voucher"]


STAMP_ROWS = [row for row in _PROMPTS if row["merchant"] == "stamp"]
NEW_IDS = [
    "p-stamp-hexlen", "p-stamp-utc-plus", "p-stamp-hex-dec", "p-stamp-dec-hex", "p-stamp-days",
    "p-stamp-unix", "p-stamp-minutes", "p-stamp-sha-name", "p-stamp-id-length",
]


class StampPromptsTest(unittest.TestCase):
    def test_twelve_prompts_each_worth_one_receipt(self):
        self.assertEqual(len(STAMP_ROWS), 12)
        self.assertEqual(len({row["id"] for row in STAMP_ROWS}), 12)
        self.assertTrue(set(NEW_IDS) <= {row["id"] for row in STAMP_ROWS})
        for row in STAMP_ROWS:
            self.assertEqual(row["reward"], 4, row["id"])
            self.assertEqual(row["checker"] in {"exact", "json_equal", "contains"}, True, row["id"])

    def test_each_expected_answer_passes_its_own_checker(self):
        from pwp.grade import check

        for row in STAMP_ROWS:
            self.assertTrue(check(row["checker"], row["spec"], row["spec"]), row["id"])
            self.assertFalse(check(row["checker"], row["spec"], "no idea"), row["id"])
            self.assertNotIn(row["spec"].casefold(), row["brief"].casefold(), row["id"])

    def test_known_answers(self):
        expected = {
            "p-stamp-hexlen": "64", "p-stamp-utc-plus": "2026-12-04T00:25:00Z", "p-stamp-hex-dec": "79",
            "p-stamp-dec-hex": "c8", "p-stamp-days": "29", "p-stamp-unix": "3600",
            "p-stamp-sha-name": "Algorithm", "p-stamp-id-length": "19",
        }
        for pid, answer in expected.items():
            self.assertEqual(SPEC[pid], answer, pid)
        self.assertEqual(json.loads(SPEC["p-stamp-minutes"]), {"minutes": 7, "seconds": 30})

    def test_facts_behind_the_answers(self):
        from datetime import date, datetime, timedelta, timezone

        self.assertEqual(int(SPEC["p-stamp-hex-dec"]), 0x4F)
        self.assertEqual(SPEC["p-stamp-dec-hex"], format(200, "02x"))
        self.assertEqual(int(SPEC["p-stamp-days"]), (date(2027, 1, 1) - date(2026, 12, 3)).days)
        self.assertEqual(int(SPEC["p-stamp-unix"]), int(datetime(1970, 1, 1, 1, tzinfo=timezone.utc).timestamp()))
        later = datetime(2026, 12, 3, 23, 40) + timedelta(minutes=45)
        self.assertEqual(SPEC["p-stamp-utc-plus"], later.strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertEqual(json.loads(SPEC["p-stamp-minutes"]), dict(zip(("minutes", "seconds"), divmod(450, 60))))
        self.assertEqual(int(SPEC["p-stamp-hexlen"]), len(hashlib.sha256(b"").hexdigest()))
        self.assertEqual(int(SPEC["p-stamp-id-length"]), len("st_") + 16)

    def test_the_catalog_serves_them_in_both_languages(self):
        with TestClient(app) as client:
            ids = {p["id"] for p in client.get("/api/v1/prompts").json()["prompts"]}
            self.assertTrue(set(NEW_IDS) <= ids)
        from pwp.app import _PROMPT_TEXT

        for row in STAMP_ROWS:
            self.assertIn("fr", _PROMPT_TEXT[row["id"]], row["id"])

    def test_one_network_can_pay_with_each_of_them(self):
        # Straight on the store: the HTTP route allows only eight payments per minute per network.
        seen = set()
        for _ in range(len(STAMP_ROWS)):
            co = store.create_checkout("stamp", 1, ip="198.51.100.249")
            self.assertEqual(co["code"], "OPEN", co)
            pid = co["prompt"]["id"]
            seen.add(pid)
            done = store.answer_checkout(co["checkout"], SPEC[pid])
            self.assertEqual(done["code"], "PAID", done)
        self.assertEqual(seen, {row["id"] for row in STAMP_ROWS})


class StampTest(unittest.TestCase):
    def setUp(self):
        self._ctx = TestClient(app)
        self.client = self._ctx.__enter__()
        self.head = {"x-real-ip": f"198.51.100.{next(_ip)}"}
        self.digest = hashlib.sha256(os.urandom(16)).hexdigest()

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def _stamp(self, calendar=True):
        voucher = _voucher(self.client, self.head)
        answer = (lambda url, body: _calendar(body)) if calendar else (lambda url, body: None)
        with patch("pwp.ots._http", side_effect=answer):
            r = self.client.post("/stamp/api/v1/receipts", json={"sha256": self.digest, "voucher": voucher})
        self.assertEqual(r.status_code, 201, r.text)
        return voucher, r.json()["receipt"]

    def test_pay_then_receipt_signed_and_pending(self):
        voucher, receipt = self._stamp()
        self.assertEqual(receipt["sha256"], self.digest)
        self.assertEqual(receipt["bitcoin"]["status"], "pending")
        self.assertEqual(receipt["statement"].split("\n"), ["pwp.stamp/1", receipt["id"], self.digest, receipt["time"]])
        key = self.client.get("/stamp/api/v1/key").json()
        self.assertEqual(key["public_key"], receipt["public_key"])
        self.assertTrue(stamp.verify_signature(key["public_key"], receipt["id"], self.digest, receipt["time"], receipt["signature"]))
        self.assertFalse(stamp.verify_signature(key["public_key"], receipt["id"], "0" * 64, receipt["time"], receipt["signature"]))
        # The proof is a standard .ots file for the caller's own digest.
        blob = self.client.get(f"/stamp/api/v1/receipts/{receipt['id']}.ots")
        self.assertEqual(blob.status_code, 200)
        digest, _ = ots.read(blob.content)
        self.assertEqual(digest.hex(), self.digest)
        self.assertEqual(ots.pending_calendars(blob.content), ["https://alice.btc.calendar.opentimestamps.org"])
        # A voucher works once.
        again = self.client.post("/stamp/api/v1/receipts", json={"sha256": self.digest, "voucher": voucher})
        self.assertEqual(again.status_code, 402)
        self.assertEqual(again.json()["voucher"], "ALREADY_SPENT")
        found = self.client.get(f"/stamp/api/v1/receipts?sha256={self.digest}").json()
        self.assertEqual([r["id"] for r in found["receipts"]], [receipt["id"]])
        page = self.client.get(f"/stamp/r/{receipt['id']}")
        self.assertEqual(page.status_code, 200)
        self.assertIn(self.digest, page.text)
        # the receipt wears the look of Stamp, not the one of Pay With Prompt
        self.assertIn('href="/static/stamp.css', page.text)
        self.assertNotIn("/static/style.css", page.text)
        self.assertEqual(self.client.get(f"/fr/stamp/r/{receipt['id']}").status_code, 200)

    def test_no_voucher_is_402_with_the_way_to_pay(self):
        r = self.client.post("/stamp/api/v1/receipts", json={"sha256": self.digest})
        self.assertEqual(r.status_code, 402)
        body = r.json()
        self.assertEqual(body["code"], "PAYMENT_REQUIRED")
        self.assertEqual(body["pay"]["checkout"]["json"], {"merchant": "stamp", "units": 1})
        bad = self.client.post("/stamp/api/v1/receipts", json={"sha256": self.digest, "voucher": "pwpv_nope"})
        self.assertEqual((bad.status_code, bad.json()["voucher"]), (402, "NOT_FOUND"))

    def test_bad_digest_does_not_spend_the_voucher(self):
        voucher = _voucher(self.client, self.head)
        for digest in ("abc", "g" * 64, "", "a" * 63):
            r = self.client.post("/stamp/api/v1/receipts", json={"sha256": digest, "voucher": voucher})
            self.assertEqual((r.status_code, r.json()["code"]), (400, "BAD_DIGEST"))
        with patch("pwp.ots._http", return_value=None):
            ok = self.client.post("/stamp/api/v1/receipts", json={"sha256": self.digest.upper(), "voucher": voucher})
        self.assertEqual(ok.status_code, 201, ok.text)
        self.assertEqual(ok.json()["receipt"]["sha256"], self.digest)

    def test_a_voucher_of_another_merchant_is_refused(self):
        # A voucher issued for another merchant (the sandbox) is not accepted by Stamp.
        reg = self.client.post("/api/v1/agents/register", json={"label": "qa"}, headers=self.head).json()
        auth = {"Authorization": f"Bearer {reg['api_key']}", **self.head}
        self.client.post("/api/v1/sandbox/claim", headers=auth)
        paid = self.client.post("/api/v1/redeem", json={"merchant": "sandbox", "units": 1}, headers=auth).json()
        self.assertEqual(paid["code"], "ISSUED", paid)
        r = self.client.post("/stamp/api/v1/receipts", json={"sha256": self.digest, "voucher": paid["voucher"]})
        self.assertEqual((r.status_code, r.json()["voucher"]), (402, "MERCHANT_MISMATCH"))

    def test_calendars_down_still_gives_a_receipt_and_retries_later(self):
        _, receipt = self._stamp(calendar=False)
        self.assertEqual(receipt["bitcoin"], {"status": "not_submitted", "block": None, "proof": None})
        self.assertEqual(self.client.get(f"/stamp/api/v1/receipts/{receipt['id']}.ots").status_code, 404)
        with patch("pwp.stamp.UPGRADE_EVERY", 0), patch("pwp.ots._http", side_effect=lambda url, body: _calendar(body)):
            later = self.client.get(f"/stamp/api/v1/receipts/{receipt['id']}").json()["receipt"]
        self.assertEqual(later["bitcoin"]["status"], "pending")

    def test_upgrade_reports_the_bitcoin_block(self):
        _, receipt = self._stamp()
        # Put the official example proof in place of ours, and answer its upgrade
        # the way the calendar does: ops that end with a Bitcoin attestation.
        _, tree = ots.read(EXAMPLE)
        c = store._conn()
        c.execute("UPDATE stamp_receipts SET proof=? WHERE id=?", (EXAMPLE, receipt["id"]))
        c.commit()
        c.close()
        calls = []

        def calendar(url, body):
            calls.append(url)
            return b"\x08\x00" + ots.BITCOIN + b"\x03\xe8\x94\x1a"

        with patch("pwp.stamp.UPGRADE_EVERY", 0), patch("pwp.ots._http", side_effect=calendar):
            got = self.client.get(f"/stamp/api/v1/receipts/{receipt['id']}").json()["receipt"]
        self.assertEqual(got["bitcoin"]["status"], "anchored")
        self.assertEqual(got["bitcoin"]["block"], 428648)
        self.assertTrue(calls[0].startswith("https://alice.btc.calendar.opentimestamps.org/timestamp/"))
        with patch("pwp.ots._http", side_effect=AssertionError("anchored proofs are not asked again")):
            self.assertEqual(self.client.get(f"/stamp/api/v1/receipts/{receipt['id']}").status_code, 200)
            blob = self.client.get(f"/stamp/api/v1/receipts/{receipt['id']}.ots").content
        self.assertEqual(ots.bitcoin_block(blob), 428648)
        self.assertEqual(ots.write(*ots.read(blob)), blob)

    def test_pages_and_unknown_receipts(self):
        for path in ("/stamp", "/fr/stamp"):
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertIn("/static/stamp.js", page.text)
            self.assertIn('data-name="agent-prompt"', page.text)
        self.assertIn("ots verify", self.client.get("/stamp/verify.py").text)
        self.assertEqual(self.client.get("/stamp/r/st_0000000000000000").status_code, 404)
        self.assertEqual(self.client.get("/stamp/api/v1/receipts/st_0000000000000000").status_code, 404)
        self.assertEqual(self.client.get("/stamp/api/v1/receipts?sha256=zz").status_code, 400)
        self.assertIn("/stamp", self.client.get("/sitemap.xml").text)
        merchants = {m["slug"]: m for m in self.client.get("/api/v1/merchants").json()["merchants"]}
        self.assertEqual(merchants["stamp"]["unit_credits"], 4)

    def test_mcp_three_calls_from_nothing_to_a_receipt(self):
        head = {"Accept": "application/json, text/event-stream", **self.head}
        init = self.client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "pytest", "version": "0"}},
            },
            headers=head,
        )
        head["Mcp-Session-Id"] = init.headers.get("mcp-session-id")

        def call(name, arguments):
            r = self.client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
                headers=head,
            )
            result = r.json()["result"]
            return result.get("isError", False), json.loads(result["content"][0]["text"])

        failed, start = call("start_payment", {"merchant": "stamp"})
        self.assertFalse(failed, start)
        failed, paid = call("answer_payment", {"checkout": start["checkout"], "answer": SPEC[start["prompt"]["id"]]})
        self.assertEqual(paid["code"], "PAID", paid)
        with patch("pwp.ots._http", side_effect=lambda url, body: _calendar(body)):
            failed, done = call("stamp_digest", {"sha256": self.digest, "voucher": paid["voucher"]})
        self.assertFalse(failed, done)
        self.assertEqual(done["receipt"]["sha256"], self.digest)
        self.assertTrue(done["receipt"]["bitcoin"]["proof"].startswith("https://paywithprompt.com/stamp/"))
        failed, again = call("get_receipt", {"id": done["receipt"]["id"]})
        self.assertEqual(again["receipt"]["signature"], done["receipt"]["signature"])
        failed, refused = call("stamp_digest", {"sha256": self.digest, "voucher": paid["voucher"]})
        self.assertTrue(failed)
        self.assertEqual(refused["code"], "PAYMENT_REQUIRED")


class OtsFormatTest(unittest.TestCase):
    def test_official_example_roundtrips_byte_for_byte(self):
        digest, tree = ots.read(EXAMPLE)
        self.assertEqual(ots.write(digest, tree), EXAMPLE)
        self.assertEqual(ots.pending_calendars(EXAMPLE), ["https://alice.btc.calendar.opentimestamps.org"])
        self.assertIsNone(ots.bitcoin_block(EXAMPLE))

    def test_garbage_and_foreign_calendars_are_refused(self):
        for bad in (b"", b"nope", EXAMPLE[:-3], EXAMPLE + b"\x00"):
            with self.assertRaises(ots.BadProof):
                ots.read(bad)
        evil = b"https://evil.example"
        proof = ots.write(b"\x11" * 32, {"msg": b"\x11" * 32, "ops": [], "atts": [(ots.PENDING, bytes([len(evil)]) + evil)]})
        self.assertEqual(ots.pending_calendars(proof), [])
        with patch("pwp.ots._http", side_effect=AssertionError("must not be called")):
            self.assertEqual(ots.upgrade(proof), proof)

    def test_stamp_hides_the_digest_behind_a_nonce(self):
        sent = []

        def calendar(url, body):
            sent.append((url, body))
            return _calendar(body) if "opentimestamps.org" in url else None

        digest = hashlib.sha256(b"x").digest()
        with patch("pwp.ots._http", side_effect=calendar):
            proof = ots.stamp(digest)
        self.assertEqual(len(sent), 4)
        self.assertTrue(all(url.endswith("/digest") and len(body) == 32 and body != digest for url, body in sent))
        self.assertEqual(ots.read(proof)[0], digest)
        with patch("pwp.ots._http", return_value=None):
            self.assertIsNone(ots.stamp(digest))


if __name__ == "__main__":
    unittest.main()
