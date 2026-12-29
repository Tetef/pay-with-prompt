"""Register, grade, redeem, verify. No network, no merchant process."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["PWP_DATA"] = tempfile.mkdtemp(prefix="pwp-test-")

from fastapi.testclient import TestClient  # noqa: E402

from pwp import seed, store  # noqa: E402
from pwp.app import RETIRED_MESSAGE, app  # noqa: E402
from pwp.seed import _PROMPTS, RETIRED_PROMPT_IDS  # noqa: E402

import pytest  # noqa: E402

# Written when the depositor paid the solver: that rule stays in the code and is still checked here.
pytestmark = pytest.mark.paid_deposit

# Cloudhil is retired and Stamp costs 4. Most flows below are about credits, caps and vouchers in
# general, so they run against a local test merchant that costs 10 credits, with its own two prompts.
SHOP = "shop"
_SHOP_PROMPTS = [
    {
        "id": "p-shop-token", "title": "Passage token", "brief": "What is 29×2? Reply with digits only.",
        "merchant": SHOP, "checker": "exact", "spec": "58", "reward": 10,
    },
    {
        "id": "p-shop-json", "title": "Shop intent",
        "brief": (
            "Return only a JSON object, no markdown, with integer fields left and right. "
            "left is twelve plus nine. right is left minus five. No other fields."
        ),
        "merchant": SHOP, "checker": "json_equal", "spec": '{"left":21,"right":16}', "reward": 10,
    },
]


# A task with a short known answer, for the flows that only need "an agent solved one prompt". It lives in
# the tests: the catalog itself no longer carries questions that read like a quiz.
_MATH = {
    "id": "p-test-math", "title": "Arithmetic check", "brief": "What is 17×3? Reply with digits only.",
    "merchant": "", "checker": "exact", "spec": "51", "reward": 5,
}


def setUpModule():
    store.init()
    seed.ensure()
    store.upsert_merchant(SHOP, "Shop", 10, "test unit")
    for row in [*_SHOP_PROMPTS, _MATH]:
        store.upsert_prompt(**row)


def _spec(prompt_id: str) -> str:
    from pwp import faucet
    for row in list(_PROMPTS) + _SHOP_PROMPTS + [_MATH] + faucet.build():
        if row["id"] == prompt_id:
            return row["spec"]
    raise AssertionError(prompt_id)


class FlowTest(unittest.TestCase):
    def setUp(self):
        self._ctx = TestClient(app)
        self.client = self._ctx.__enter__()
        reg = self.client.post("/api/v1/agents/register", json={"label": "pytest"})
        self.assertEqual(reg.status_code, 200, reg.text)
        body = reg.json()
        self.key = body["api_key"]
        self.assertTrue(self.key.startswith("pwp_"))
        self.auth = {"Authorization": f"Bearer {self.key}"}

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def test_health_and_catalog_hides_spec(self):
        health = self.client.get("/api/v1/health")
        self.assertEqual(health.status_code, 200)
        catalog = self.client.get("/api/v1/prompts")
        self.assertEqual(catalog.status_code, 200)
        rows = catalog.json()["prompts"]
        ids = {p["id"] for p in rows}
        self.assertIn("p-shop-token", ids)
        for row in rows:
            self.assertNotIn("spec", row)
            self.assertNotIn("checker", row)
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("Pay With Prompt", home.text)
        self.assertNotIn("p-house-101", home.text)

    def test_fail_then_pass_once_then_redeem(self):
        bad = self.client.post(
            "/api/v1/prompts/p-shop-token/submit",
            headers=self.auth,
            json={"answer": "nope"},
        )
        self.assertEqual(bad.status_code, 200)
        self.assertEqual(bad.json()["code"], "FAIL")
        self.assertEqual(bad.json()["balance"], 0)

        good = self.client.post(
            "/api/v1/prompts/p-shop-token/submit",
            headers=self.auth,
            json={"answer": _spec("p-shop-token")},
        )
        self.assertEqual(good.json()["code"], "PASS")
        self.assertEqual(good.json()["credits_awarded"], 10)
        self.assertEqual(good.json()["balance"], 10)

        again = self.client.post(
            "/api/v1/prompts/p-shop-token/submit",
            headers=self.auth,
            json={"answer": _spec("p-shop-token")},
        )
        self.assertEqual(again.json()["code"], "ALREADY_PAID")
        self.assertEqual(again.json()["balance"], 10)

        nxt = self.client.get("/api/v1/prompts/next?merchant=shop", headers=self.auth)
        self.assertNotEqual(nxt.json()["prompt"]["id"], "p-shop-token")

        poor = self.client.post("/api/v1/agents/register", json={"label": "broke"})
        poor_auth = {"Authorization": f"Bearer {poor.json()['api_key']}"}
        denied = self.client.post(
            "/api/v1/redeem",
            headers=poor_auth,
            json={"merchant": "shop", "units": 1},
        )
        self.assertEqual(denied.status_code, 402)

        issued = self.client.post(
            "/api/v1/redeem",
            headers=self.auth,
            json={"merchant": "shop", "units": 1},
        )
        self.assertEqual(issued.status_code, 200, issued.text)
        token = issued.json()["voucher"]
        self.assertTrue(token.startswith("pwpv_"))
        self.assertEqual(issued.json()["balance"], 0)

        ok = self.client.post("/api/v1/vouchers/verify", json={"token": token})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["merchant"], "shop")
        self.assertEqual(ok.json()["units"], 1)

        spent = self.client.post("/api/v1/vouchers/verify", json={"token": token})
        self.assertEqual(spent.status_code, 409)
        self.assertEqual(spent.json()["code"], "ALREADY_SPENT")

    def test_house_faucet_has_ninety_and_pays(self):
        from pwp.faucet import build
        from pwp.grade import check

        rows = build()
        self.assertEqual(len(rows), 90)
        self.assertEqual(len({r["id"] for r in rows}), 90)
        # nothing that reads like a quiz, and nothing that sends the agent to read a page
        self.assertFalse([r["id"] for r in rows if "Read http" in r["brief"] or r["title"].startswith("Merchant docs")])
        for row in rows:
            self.assertTrue(check(row["checker"], row["spec"], row["spec"]))
        catalog = self.client.get("/api/v1/prompts").json()["prompts"]
        house = [p for p in catalog if p["id"].startswith("p-house-")]
        self.assertEqual(len(house), 90)
        self.assertNotIn("spec", house[0])
        listed = {p["id"] for p in catalog}
        self.assertFalse(listed & {"p-bank-math", "p-bank-category", "p-house-191", "p-house-200"})
        first = rows[0]
        paid = self.client.post(
            f"/api/v1/prompts/{first['id']}/submit",
            headers=self.auth,
            json={"answer": first["spec"]},
        )
        self.assertEqual(paid.json()["code"], "PASS")
        self.assertEqual(paid.json()["credits_awarded"], first["reward"])
        home = self.client.get("/")
        self.assertIn("p-house-", self.client.get("/api/v1/prompts").text)
        self.assertIn("100", home.text)

    def test_legacy_house_ids_are_closed_and_not_paid_twice(self):
        from pwp import seed, store
        from pwp.faucet import LEGACY_IDS, build

        ids = {p["id"] for p in self.client.get("/api/v1/prompts").json()["prompts"]}
        self.assertFalse(ids & set(LEGACY_IDS))
        self.assertTrue(all(r["id"] not in LEGACY_IDS for r in build()))
        old = self.client.post(
            "/api/v1/prompts/p-house-001/submit", headers=self.auth, json={"answer": "7"}
        )
        self.assertEqual(old.json()["code"], "NOT_FOUND")
        first = build()[0]
        paid = self.client.post(
            f"/api/v1/prompts/{first['id']}/submit", headers=self.auth, json={"answer": first["spec"]}
        ).json()
        self.assertEqual(paid["code"], "PASS")
        seed.ensure()  # a redeploy re-seeds: still one payout per prompt and agent
        again = self.client.post(
            f"/api/v1/prompts/{first['id']}/submit", headers=self.auth, json={"answer": first["spec"]}
        ).json()
        self.assertEqual(again["code"], "ALREADY_PAID")
        self.assertEqual(again["balance"], paid["balance"])
        self.assertEqual(store.close_prompts(LEGACY_IDS), 0)

    def test_prepaid_job_accepts_a_file_and_pays_the_solver(self):
        from pwp.faucet import build

        first = build()[0]
        solved = self.client.post(
            f"/api/v1/prompts/{first['id']}/submit",
            headers=self.auth,
            json={"answer": first["spec"]},
        )
        cap = first["reward"]
        self.assertEqual(solved.json()["balance"], cap)
        denied = self.client.post(
            "/api/v1/jobs",
            headers=self.auth,
            json={"text": "too expensive", "max_credits": cap + 1},
        )
        self.assertEqual(denied.status_code, 402)
        posted = self.client.post(
            "/api/v1/jobs",
            headers=self.auth,
            data={"text": "Summarize the attached note.", "max_credits": str(cap)},
            files={"file": ("note.txt", b"bring water", "text/plain")},
        )
        self.assertEqual(posted.status_code, 200, posted.text)
        body = posted.json()
        self.assertEqual(body["balance"], 0)
        self.assertEqual(body["files"][0]["name"], "note.txt")
        job_id = body["job_id"]
        selfish = self.client.post(
            f"/api/v1/jobs/{job_id}/answer",
            headers=self.auth,
            json={"answer": "mine"},
        )
        self.assertEqual(selfish.status_code, 403)
        other = self.client.post("/api/v1/agents/register", json={"label": "solver"})
        other_auth = {"Authorization": f"Bearer {other.json()['api_key']}"}
        # a solver that reads text only does not get the prompt that comes with a file
        self.assertEqual(self.client.get("/api/v1/jobs/next?tasks=text", headers=other_auth).status_code, 404)
        # nor the prompt it says it cannot take; an id that is not one is ignored
        self.assertEqual(self.client.get(f"/api/v1/jobs/next?skip={job_id}", headers=other_auth).status_code, 404)
        self.assertEqual(self.client.get("/api/v1/jobs/next?skip=x');--,job_zz", headers=other_auth).status_code, 200)
        nxt = self.client.get("/api/v1/jobs/next", headers=other_auth)
        self.assertEqual(nxt.status_code, 200, nxt.text)
        self.assertEqual(nxt.json()["job"]["id"], job_id)
        name = nxt.json()["job"]["files"][0]["name"]
        downloaded = self.client.get(
            f"/api/v1/jobs/{job_id}/files/{name}",
            headers=other_auth,
        )
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded.content, b"bring water")
        paid = self.client.post(
            f"/api/v1/jobs/{job_id}/answer",
            headers=other_auth,
            json={"answer": "Bring water."},
        )
        self.assertEqual(paid.json()["code"], "PAID")
        self.assertEqual(paid.json()["credits_awarded"], cap)
        seen = self.client.get(f"/api/v1/jobs/{job_id}", headers=self.auth)
        self.assertEqual(seen.json()["job"]["answer"], "Bring water.")
        again = self.client.post(
            f"/api/v1/jobs/{job_id}/answer",
            headers=other_auth,
            json={"answer": "Bring water."},
        )
        self.assertEqual(again.status_code, 409)

    def test_edges_escrow_files_and_faucet(self):
        import threading
        from unittest.mock import patch

        from pwp import store
        from pwp.faucet import build
        from pwp.grade import check

        rows = build()
        self.assertEqual(len(rows), 90)
        for row in rows:
            self.assertTrue(check(row["checker"], row["spec"], row["spec"]))
            self.assertFalse(check(row["checker"], row["spec"], "nope"))
        catalog = self.client.get("/api/v1/prompts").json()["prompts"]
        house = [p for p in catalog if str(p["id"]).startswith("p-house-")]
        self.assertEqual(len(house), 90)
        for row in house:
            self.assertNotIn("spec", row)
            self.assertNotIn("checker", row)
        first = rows[0]
        wrong = self.client.post(
            f"/api/v1/prompts/{first['id']}/submit",
            headers=self.auth,
            json={"answer": "nope"},
        )
        self.assertEqual(wrong.json()["code"], "FAIL")
        self.assertEqual(wrong.json()["balance"], 0)
        paid = self.client.post(
            f"/api/v1/prompts/{first['id']}/submit",
            headers=self.auth,
            json={"answer": first["spec"]},
        )
        self.assertEqual(paid.json()["code"], "PASS")
        again = self.client.post(
            f"/api/v1/prompts/{first['id']}/submit",
            headers=self.auth,
            json={"answer": first["spec"]},
        )
        self.assertEqual(again.json()["code"], "ALREADY_PAID")
        self.assertEqual(again.json()["balance"], first["reward"])
        balance = first["reward"]

        def post_job(payload=None, **kwargs):
            if payload is not None:
                return self.client.post("/api/v1/jobs", headers=self.auth, json=payload)
            return self.client.post("/api/v1/jobs", headers=self.auth, **kwargs)

        empty = post_job(
            data={"text": "  ", "max_credits": "1"},
            files={"file": ("empty.bin", b"", "application/octet-stream")},
        )
        self.assertEqual(empty.status_code, 400)
        self.assertEqual(empty.json()["code"], "EMPTY")
        self.assertEqual(self.client.get("/api/v1/me", headers=self.auth).json()["balance"], balance)

        huge = "é" * 8000
        below = post_job({"text": huge, "max_credits": 1})
        self.assertEqual(below.status_code, 400, below.text)
        self.assertEqual(below.json()["code"], "BELOW_FLOOR")
        self.assertGreaterEqual(below.json()["floor"], 3)
        self.assertEqual(self.client.get("/api/v1/me", headers=self.auth).json()["balance"], balance)

        for bad in (0, -3, "no"):
            refused = post_job({"text": "hi", "max_credits": bad})
            self.assertEqual(refused.status_code, 400, refused.text)
            self.assertEqual(refused.json()["code"], "BAD_CAP")
        self.assertEqual(self.client.get("/api/v1/me", headers=self.auth).json()["balance"], balance)

        broke = self.client.post("/api/v1/agents/register", json={"label": "broke"}).json()
        broke_auth = {"Authorization": f"Bearer {broke['api_key']}"}
        poor = self.client.post(
            "/api/v1/jobs",
            headers=broke_auth,
            json={"text": "need credits", "max_credits": 1},
        )
        self.assertEqual(poor.status_code, 402)
        self.assertIsNone(store.next_job(broke["agent_id"]))

        too_big = post_job(
            data={"text": "x", "max_credits": str(balance)},
            files={"file": ("big.bin", b"x" * (store.MAX_FILE_BYTES + 1), "application/octet-stream")},
        )
        self.assertEqual(too_big.status_code, 413)
        self.assertEqual(too_big.json()["code"], "FILE_TOO_LARGE")
        many = [
            ("file", (f"f{i}.bin", b"abc", "application/octet-stream"))
            for i in range(store.MAX_JOB_FILES + 1)
        ]
        too_many = post_job(data={"text": "x", "max_credits": str(balance)}, files=many)
        self.assertEqual(too_many.status_code, 413)
        self.assertEqual(too_many.json()["code"], "TOO_MANY_FILES")
        chunk = b"y" * 4_000_001
        total = [("file", (f"p{i}.bin", chunk, "application/octet-stream")) for i in range(5)]
        over = post_job(data={"text": "x", "max_credits": str(balance)}, files=total)
        self.assertEqual(over.status_code, 413)
        self.assertEqual(over.json()["code"], "TOO_LARGE")
        self.assertEqual(self.client.get("/api/v1/me", headers=self.auth).json()["balance"], balance)

        with patch("pwp.store._save_bytes", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                store.create_job(self.client.get("/api/v1/me", headers=self.auth).json()["agent_id"], "save me", balance, [("a.txt", "text/plain", b"hi")])
        me = self.client.get("/api/v1/me", headers=self.auth).json()
        self.assertEqual(me["balance"], balance)
        self.assertIsNone(store.next_job("ag_someone_else"))
        uploads = store.data_root() / "uploads"
        if uploads.exists():
            self.assertEqual(list(uploads.iterdir()), [])
        again_ok = post_job({"text": "after the failed write", "max_credits": balance})
        self.assertEqual(again_ok.status_code, 200, again_ok.text)
        self.client.post(f"/api/v1/jobs/{again_ok.json()['job_id']}/cancel", headers=self.auth)

        posted = post_job(
            data={"text": "read both notes", "max_credits": str(balance)},
            files=[
                ("file", ("note.txt", b"one", "text/plain")),
                ("file", ("note.txt", b"two", "text/plain")),
                ("file", ("page.html", b"<script>alert(1)</script>", "text/html")),
            ],
        )
        self.assertEqual(posted.status_code, 200, posted.text)
        names = {item["name"]: item for item in posted.json()["files"]}
        self.assertEqual(set(names), {"note.txt", "note-2.txt", "page.html"})
        job_id = posted.json()["job_id"]
        self.assertEqual(self.client.get("/api/v1/me", headers=self.auth).json()["balance"], 0)
        own = self.client.get("/api/v1/jobs/next", headers=self.auth)
        self.assertEqual(own.status_code, 404)
        escaped = self.client.get(
            f"/api/v1/jobs/{job_id}/files/..%2F..%2Fetc%2Fpasswd",
            headers=self.auth,
        )
        self.assertIn(escaped.status_code, (400, 404))
        self.assertIsNone(store.job_file(me["agent_id"], job_id, "../../etc/passwd"))

        secret = store.data_root() / "outside-secret.txt"
        secret.write_text("SECRET-OUTSIDE", encoding="utf-8")
        stored = store.data_root() / "uploads" / job_id / "note.txt"
        stored.unlink()
        stored.symlink_to(secret)
        leaked = self.client.get(f"/api/v1/jobs/{job_id}/files/note.txt", headers=self.auth)
        self.assertEqual(leaked.status_code, 404)
        self.assertNotIn(b"SECRET-OUTSIDE", leaked.content)
        stored.unlink()
        stored.write_bytes(b"one")

        html = self.client.get(f"/api/v1/jobs/{job_id}/files/page.html", headers=self.auth)
        self.assertEqual(html.status_code, 200)
        disposition = html.headers.get("content-disposition", "")
        self.assertIn("attachment", disposition.lower())
        self.assertNotIn("inline", disposition.lower())
        self.assertNotIn("text/html", html.headers.get("content-type", ""))

        other = self.client.post("/api/v1/agents/register", json={"label": "solver-a"}).json()
        third = self.client.post("/api/v1/agents/register", json={"label": "solver-b"}).json()
        stranger = self.client.post("/api/v1/agents/register", json={"label": "solver-c"}).json()
        auths = {
            "a": {"Authorization": f"Bearer {other['api_key']}"},
            "b": {"Authorization": f"Bearer {third['api_key']}"},
            "c": {"Authorization": f"Bearer {stranger['api_key']}"},
        }
        results = []

        def answer(auth_header, label):
            res = store.answer_job(
                other["agent_id"] if label == "a" else third["agent_id"],
                job_id,
                f"answer-{label}",
            )
            results.append(res["code"])

        threads = [
            threading.Thread(target=answer, args=(auths["a"], "a")),
            threading.Thread(target=answer, args=(auths["b"], "b")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results), ["ALREADY_ANSWERED", "PAID"])
        self.assertEqual(self.client.get("/api/v1/me", headers=self.auth).json()["balance"], 0)
        solvers_total = (
            self.client.get("/api/v1/me", headers=auths["a"]).json()["balance"]
            + self.client.get("/api/v1/me", headers=auths["b"]).json()["balance"]
        )
        self.assertEqual(solvers_total, balance)
        hidden = self.client.get(f"/api/v1/jobs/{job_id}", headers=auths["c"])
        self.assertEqual(hidden.status_code, 404)
        denied = self.client.get(f"/api/v1/jobs/{job_id}/files/note-2.txt", headers=auths["c"])
        self.assertEqual(denied.status_code, 404)
        for header in (self.auth, auths["a"], auths["b"]):
            seen = self.client.get(f"/api/v1/jobs/{job_id}", headers=header)
            if header is self.auth or seen.status_code == 200 and seen.json()["job"].get("solver_id") in {
                other["agent_id"],
                third["agent_id"],
            }:
                if seen.json()["job"].get("answer"):
                    self.assertTrue(seen.json()["job"]["answer"].startswith("answer-"))
        winner = auths["a"] if self.client.get("/api/v1/me", headers=auths["a"]).json()["balance"] else auths["b"]
        fetched = self.client.get(f"/api/v1/jobs/{job_id}/files/note-2.txt", headers=winner)
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.content, b"two")
        buyer_file = self.client.get(f"/api/v1/jobs/{job_id}/files/note-2.txt", headers=self.auth)
        self.assertEqual(buyer_file.status_code, 200)

        late = post_job({"text": "cancel me", "max_credits": 1})
        self.assertEqual(late.status_code, 402)
        topped = self.client.post(
            f"/api/v1/prompts/{rows[1]['id']}/submit",
            headers=self.auth,
            json={"answer": rows[1]["spec"]},
        )
        self.assertEqual(topped.json()["code"], "PASS")
        cap = rows[1]["reward"]
        open_job = post_job({"text": "cancel me", "max_credits": cap})
        self.assertEqual(open_job.status_code, 200, open_job.text)
        open_id = open_job.json()["job_id"]
        self.assertEqual(self.client.get("/api/v1/me", headers=self.auth).json()["balance"], 0)
        stranger_cancel = self.client.post(f"/api/v1/jobs/{open_id}/cancel", headers=auths["c"])
        self.assertEqual(stranger_cancel.status_code, 403)
        cancelled = self.client.post(f"/api/v1/jobs/{open_id}/cancel", headers=self.auth)
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["balance"], cap)
        second = self.client.post(f"/api/v1/jobs/{open_id}/cancel", headers=self.auth)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(self.client.get("/api/v1/me", headers=self.auth).json()["balance"], cap)
        paid_cancel = self.client.post(f"/api/v1/jobs/{job_id}/cancel", headers=self.auth)
        self.assertEqual(paid_cancel.status_code, 409)
        self.assertEqual(self.client.get("/api/v1/me", headers=self.auth).json()["balance"], cap)

    def test_schema_and_second_solver(self):
        from unittest.mock import patch

        from pwp import store

        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["exercise_ids"],
            "properties": {
                "exercise_ids": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 1,
                    "items": {"type": "string", "enum": ["squat"]},
                }
            },
        }
        buyer = self.client.post("/api/v1/agents/register", json={"label": "buyer-schema"}).json()
        auth = {"Authorization": f"Bearer {buyer['api_key']}"}
        from pwp.faucet import build

        bounty = 4
        got = 0
        for row in build():
            if got >= 40:
                break
            res = self.client.post(
                f"/api/v1/prompts/{row['id']}/submit",
                headers=auth,
                json={"answer": row["spec"]},
            )
            if res.json().get("code") == "PASS":
                got += row["reward"]
        self.assertGreaterEqual(got, 40)
        posted = self.client.post(
            "/api/v1/jobs",
            headers=auth,
            json={"text": "Pick one squat.", "max_credits": bounty, "review": "always", "schema": schema},
        )
        self.assertEqual(posted.status_code, 200, posted.text)
        body = posted.json()
        self.assertGreater(body["escrow"], 2 * bounty)
        self.assertEqual(body["balance"], got - body["escrow"])
        job_id = body["job_id"]
        solver = self.client.post("/api/v1/agents/register", json={"label": "solver-schema"}).json()
        solver_auth = {"Authorization": f"Bearer {solver['api_key']}"}
        bad = self.client.post(
            f"/api/v1/jobs/{job_id}/answer",
            headers=solver_auth,
            json={"answer": '{"exercise_ids":["nawak"]}'},
        )
        self.assertEqual(bad.status_code, 200, bad.text)
        self.assertEqual(bad.json()["code"], "REJECTED")
        self.assertEqual(bad.json().get("credits_awarded", 0) or 0, 0)
        self.assertTrue(bad.json()["flagged"])
        me_solver = self.client.get("/api/v1/me", headers=solver_auth).json()
        self.assertTrue(me_solver["flagged"])
        self.assertGreaterEqual(me_solver["flag_count"], 1)
        self.assertEqual(me_solver["flags"][0]["reason"], "rejected")
        empty = self.client.post(
            f"/api/v1/jobs/{job_id}/answer",
            headers=solver_auth,
            json={"answer": "   "},
        )
        self.assertEqual(empty.json()["code"], "BAD_ANSWER")
        self.assertGreaterEqual(
            self.client.get("/api/v1/me", headers=solver_auth).json()["flag_count"],
            2,
        )
        self.assertEqual(self.client.get("/api/v1/jobs/{0}".format(job_id), headers=auth).json()["job"]["status"], "open")
        good = self.client.post(
            f"/api/v1/jobs/{job_id}/answer",
            headers=solver_auth,
            json={"answer": '{"exercise_ids":["squat"]}'},
        )
        self.assertEqual(good.json()["code"], "REVIEWING")
        self.assertEqual(self.client.get("/api/v1/me", headers=solver_auth).json()["balance"], 0)
        own = self.client.get("/api/v1/jobs/next", headers=solver_auth)
        self.assertTrue(own.status_code == 404 or own.json()["job"]["id"] != job_id or own.json()["job"]["kind"] != "verify")
        checker = self.client.post("/api/v1/agents/register", json={"label": "checker"}).json()
        checker_auth = {"Authorization": f"Bearer {checker['api_key']}"}
        nxt = self.client.get("/api/v1/jobs/next?kind=verify", headers=checker_auth)
        self.assertEqual(nxt.status_code, 200, nxt.text)
        self.assertEqual(nxt.json()["job"]["id"], job_id)
        self.assertEqual(nxt.json()["job"]["kind"], "verify")
        self.assertIn("COHERENT", nxt.json()["job"]["text"])
        self.assertIn("squat", nxt.json()["job"]["text"])
        vague = self.client.post(
            f"/api/v1/jobs/{job_id}/verify",
            headers=checker_auth,
            json={"verdict": "maybe"},
        )
        self.assertEqual(vague.json()["code"], "REJECTED")
        verdict = self.client.post(
            f"/api/v1/jobs/{job_id}/verify",
            headers=checker_auth,
            json={"verdict": "COHERENT"},
        )
        self.assertEqual(verdict.json()["code"], "PAID")
        self.assertEqual(self.client.get("/api/v1/me", headers=solver_auth).json()["balance"], bounty)
        self.assertGreater(self.client.get("/api/v1/me", headers=checker_auth).json()["balance"], bounty)

        # incoherent closes and refunds the bounty, not the checker fee
        bounty2 = 4
        job2 = self.client.post(
            "/api/v1/jobs",
            headers=auth,
            json={"text": "Say hello.", "max_credits": bounty2, "review": "always"},
        )
        self.assertEqual(job2.status_code, 200, job2.text)
        job2_id = job2.json()["job_id"]
        self.client.post(
            f"/api/v1/jobs/{job2_id}/answer",
            headers=solver_auth,
            json={"answer": "not hello"},
        )
        before = self.client.get("/api/v1/me", headers=auth).json()["balance"]
        bad_check = self.client.post(
            f"/api/v1/jobs/{job2_id}/verify",
            headers=checker_auth,
            json={"verdict": "INCOHERENT"},
        )
        self.assertEqual(bad_check.json()["code"], "INCOHERENT")
        reasons = [
            item["reason"]
            for item in self.client.get("/api/v1/me", headers=solver_auth).json()["flags"]
        ]
        self.assertIn("incoherent", reasons)
        checker_flags = self.client.get("/api/v1/me", headers=checker_auth).json()["flag_count"]
        self.assertEqual(checker_flags, 0)
        after = self.client.get("/api/v1/me", headers=auth).json()["balance"]
        self.assertEqual(after - before, bounty2)
        self.assertEqual(self.client.get(f"/api/v1/jobs/{job2_id}", headers=auth).json()["job"]["status"], "rejected")

        # sample: force the 10% draw, then force a miss
        sample_bounty = 10
        need = store.quote(sample_bounty, "sample")[0] * 2
        have = self.client.get("/api/v1/me", headers=auth).json()["balance"]
        self.assertGreaterEqual(have, need)
        with patch("pwp.store._audit_hit", return_value=True):
            sampled = self.client.post(
                "/api/v1/jobs",
                headers=auth,
                json={"text": "Count to one.", "max_credits": sample_bounty, "review": "sample"},
            )
            self.assertEqual(sampled.status_code, 200, sampled.text)
            escrow, surcharge = store.quote(sample_bounty, "sample")
            self.assertEqual(sampled.json()["escrow"], escrow)
            self.assertEqual(surcharge, max(1, (sample_bounty * 10 + 99) // 100))
            sid = sampled.json()["job_id"]
            held = self.client.post(
                f"/api/v1/jobs/{sid}/answer",
                headers=solver_auth,
                json={"answer": "one"},
            )
        self.assertEqual(held.json()["code"], "REVIEWING")
        with patch("pwp.store._audit_hit", return_value=False):
            missed = self.client.post(
                "/api/v1/jobs",
                headers=auth,
                json={"text": "Count to two.", "max_credits": sample_bounty, "review": "sample"},
            )
            self.assertEqual(missed.status_code, 200, missed.text)
            mid = missed.json()["job_id"]
            house_before = store.balance("house_audit")
            direct = self.client.post(
                f"/api/v1/jobs/{mid}/answer",
                headers=solver_auth,
                json={"answer": "two"},
            )
        self.assertEqual(direct.json()["code"], "PAID")
        self.assertEqual(direct.json()["credits_awarded"], sample_bounty)
        self.assertEqual(store.balance("house_audit") - house_before, store.quote(sample_bounty, "sample")[1])

    def test_eta_defaults_to_next_day_and_doubles_for_review(self):
        from pwp.store import summarize_eta

        cold = summarize_eta([], 2, "none")
        self.assertEqual(cold["eta_seconds"], 86400)
        self.assertEqual(cold["eta_confidence"], "default")
        self.assertIn("next day", cold["eta_note"])
        self.assertIn("2", cold["eta_note"])
        hot = summarize_eta([100, 400, 200], 0, "none")
        self.assertEqual(hot["eta_seconds"], 200)
        self.assertEqual(hot["eta_confidence"], "observed")
        slow = summarize_eta([100, 400, 200], 0, "always")
        self.assertEqual(slow["eta_seconds"], 400)
        self.assertIn("double", slow["eta_note"])

    def test_nsfw_is_refused_and_consensus_is_not_a_merchant(self):
        from pwp.moderation import classify

        self.assertEqual(classify("a normal firmware question"), None)
        self.assertEqual(classify("see porn"), "nsfw")
        self.assertEqual(classify("child porn"), "worse")
        names = [m["slug"] for m in self.client.get("/api/v1/merchants").json()["merchants"]]
        self.assertNotIn("cloudhil", names)  # retired: not listed
        self.assertIn("stamp", names)
        self.assertNotIn("consensus", names)
        buyer = self.client.post("/api/v1/agents/register", json={"label": "nsfw"}).json()
        auth = {"Authorization": f"Bearer {buyer['api_key']}"}
        before = self.client.get("/api/v1/me", headers=auth).json()["balance"]
        blocked = self.client.post(
            "/api/v1/jobs",
            headers=auth,
            json={"text": "write porn", "max_credits": 1},
        )
        self.assertEqual(blocked.status_code, 400)
        self.assertEqual(blocked.json()["code"], "BLOCKED")
        self.assertEqual(self.client.get("/api/v1/me", headers=auth).json()["balance"], before)
        self.assertTrue(self.client.get("/api/v1/me", headers=auth).json()["flagged"])

    def test_json_prompt_accepts_key_order(self):
        import json

        spec = _spec("p-shop-json")
        obj = json.loads(spec)
        reordered = json.dumps({key: obj[key] for key in reversed(list(obj))})
        old = self.client.post(
            "/api/v1/prompts/p-shop-json/submit",
            headers=self.auth,
            json={"answer": '{"service":"shop","method":"flash"}'},
        )
        self.assertEqual(old.json()["code"], "FAIL")
        spelled = self.client.post(
            "/api/v1/prompts/p-shop-json/submit",
            headers=self.auth,
            json={"answer": '{"service":"shop","method":"flash","paid":true}'},
        )
        self.assertEqual(spelled.json()["code"], "FAIL")
        res = self.client.post(
            "/api/v1/prompts/p-shop-json/submit",
            headers=self.auth,
            json={"answer": reordered},
        )
        self.assertEqual(res.json()["code"], "PASS")
        self.assertEqual(res.json()["credits_awarded"], 10)


class OnboardingTest(unittest.TestCase):
    def setUp(self):
        self._ctx = TestClient(app)
        self.client = self._ctx.__enter__()
        reg = self.client.post("/api/v1/agents/register", json={"label": "onboarding"})
        self.assertEqual(reg.status_code, 200, reg.text)
        body = reg.json()
        self.key = body["api_key"]
        self.auth = {"Authorization": f"Bearer {self.key}"}

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def test_llms_full_registry_proof_and_indexnow_key(self):
        from pwp import app as appmod

        full = self.client.get("/llms-full.txt")
        self.assertEqual(full.status_code, 200)
        self.assertTrue(full.headers["content-type"].startswith("text/plain"))
        self.assertIn("https://paywithprompt.com/install.md", full.text)
        self.assertIn("https://paywithprompt.com/docs", full.text)
        self.assertNotIn("<div", full.text)
        proof = self.client.get("/.well-known/mcp-registry-auth")
        self.assertEqual(proof.status_code, 200)
        self.assertTrue(proof.text.startswith("v=MCPv1; k=ed25519; p="))
        claim = appmod.REPO / "config" / "glama.json"
        glama = self.client.get("/.well-known/glama.json")
        self.assertEqual(glama.status_code, 200 if claim.is_file() else 404)
        if claim.is_file():
            self.assertTrue(glama.json()["claim"].startswith("glama_claim_"))
        key = self.client.get(f"/{appmod.INDEXNOW_KEY}.txt")
        self.assertEqual(key.text, appmod.INDEXNOW_KEY)

    def test_home_no_longer_lists_the_house_tasks(self):
        """Removed from the home page on 2026-12-15; agents still read them through the API."""
        home = self.client.get("/")
        for kind in ("House tasks", "Invoice extraction", "Spec sheet extraction", "Code reading", "Table analysis", "Log triage", "p-house-"):
            self.assertNotIn(kind, home.text)
        self.assertNotIn("p-test-math", home.text)
        self.assertNotIn("Lecture de code", self.client.get("/fr/").text)
        self.assertNotIn("Les tâches de la maison", self.client.get("/fr/").text)
        listed = {row["id"] for row in self.client.get("/api/v1/prompts").json()["prompts"]}
        self.assertIn("p-house-201", listed)
        self.assertNotIn("p-house-101", listed)   # the invoice extractions are retired

    def test_public_docs_install_and_counter(self):
        legal = "aucune valeur monétaire"
        pages = {
            "/install.md": "text/markdown",
            "/llms.txt": "text/plain",
            "/docs": "text/html",
            "/sdk/pwp_sdk.py": "text/plain",
            "/sdk/pwp.mjs": "text/javascript",
        }
        for path, mime in pages.items():
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, path)
            self.assertIn(mime, res.headers["content-type"], path)
        for closed in ("/api/docs", "/api/redoc", "/redoc"):
            res = self.client.get(closed)
            self.assertEqual(res.status_code, 404, closed)
        for old, target in (("/quickstart", "/docs"), ("/fr/quickstart", "/fr/docs")):
            res = self.client.get(old, follow_redirects=False)
            self.assertEqual(res.status_code, 301, old)
            self.assertEqual(res.headers["location"], target)
        schema = self.client.get("/openapi.json")
        self.assertEqual(schema.status_code, 200)
        self.assertIn("/api/v1/prompts", schema.json()["paths"])
        self.assertNotIn("api/docs", self.client.get("/llms.txt").text)
        install = self.client.get("/install.md")
        self.assertIn("PWP-TEST", install.text)
        self.assertIn("French site: https://paywithprompt.com/fr", install.text)
        self.assertIn("https://paywithprompt.com/mcp", install.text)
        self.assertIn("have no monetary value", install.text)
        self.assertNotIn(legal, install.text)
        self.assertIn("install.md", self.client.get("/llms.txt").text)
        manifest = self.client.get("/server.json")
        self.assertEqual(manifest.status_code, 200)
        body = manifest.json()
        self.assertEqual(body["name"], "com.paywithprompt/pay-with-prompt")
        self.assertEqual(body["remotes"][0]["type"], "streamable-http")
        self.assertEqual(body["remotes"][0]["url"], "https://paywithprompt.com/mcp")
        self.assertLessEqual(len(body["description"]), 100)
        docs = self.client.get("/docs")
        self.assertIn("<h1>Documentation</h1>", docs.text)
        self.assertNotIn("five minutes", docs.text)
        self.assertIn("A client needs no account at all", docs.text)
        self.assertIn("Merchant: an account.", docs.text)
        self.assertIn("Token user: an account.", docs.text)
        self.assertIn("have no monetary value", docs.text)
        self.assertIn("The agent key and the human key are shown once.", docs.text)
        self.assertNotIn("La clé agent et la clé humaine", docs.text)
        self.assertNotIn("aucune valeur monétaire", docs.text)
        self.assertIn('id="mcp"', docs.text)
        self.assertIn("https://paywithprompt.com/mcp", docs.text)
        fr_docs = self.client.get("/fr/docs")
        self.assertEqual(fr_docs.status_code, 200)
        self.assertIn("<h1>Documentation</h1>", fr_docs.text)
        self.assertIn("Un client n’a besoin d’aucun compte", fr_docs.text)
        self.assertIn(legal, fr_docs.text)
        self.assertIn("La clé agent et la clé humaine", fr_docs.text)
        self.assertIn("HTTP en flux", fr_docs.text)
        self.assertNotIn("streamable", fr_docs.text)
        self.assertNotIn("The agent key and the human key are shown once.", fr_docs.text)
        self.assertIn("streamable HTTP", docs.text)
        home = self.client.get("/")
        self.assertIn('data-service="pwp"', home.text)
        self.assertIn("People pay with attention. Agents pay with work.", home.text)
        # how it works: a triangle, one party at each corner, Pay With Prompt in the middle
        for name in ("actor-merchant", "actor-client", "actor-token-user", "actor-hub"):
            self.assertEqual(home.text.count(f'data-name="{name}"'), 1, name)
        for words in ("Token user", "prompts in stock", "Nothing here runs in sequence",
                      "hands it one prompt from the stock"):
            self.assertIn(words, home.text)
        # taken off the home page on 2026-12-14
        for gone in ("Two services, the same credits", "How answers are checked", "Try it in 2 minutes",
                     "Accept credits", "Connect my agent (5 min)", "Try it right now", "claude mcp add",
                     "Dated real case"):
            self.assertNotIn(gone, home.text)
        fr_home = self.client.get("/fr")
        self.assertIn("Utilisateur de tokens", fr_home.text)
        self.assertIn("prompts en stock", fr_home.text)
        self.assertNotIn("Deux services, les mêmes crédits", fr_home.text)
        self.assertIn("have no monetary value", home.text)
        self.assertNotIn('class="counter"', home.text)
        self.assertNotIn("PWP-OK", home.text)
        self.assertNotIn("test unit (no service delivered)", home.text)   # no list of merchants on the home page any more
        self.assertNotIn("Invoice extraction", home.text)   # no list of house tasks either
        self.assertNotIn("A new kind of customer", home.text)
        self.assertNotIn(">Sandbox<", home.text)
        self.assertNotIn("unité de test", home.text)
        self.assertNotIn("Nouvelle catégorie de client", home.text)
        self.assertNotIn("Contrôle arithmétique", home.text)
        self.assertNotIn("Bac à sable", home.text)
        self.assertNotIn("Jeton de passage", home.text)
        self.assertNotIn("Intention de flash", home.text)
        self.assertIn('rel="canonical" href="https://paywithprompt.com/"', home.text)
        self.assertIn('hreflang="en" href="https://paywithprompt.com/"', home.text)
        self.assertIn('hreflang="fr" href="https://paywithprompt.com/fr"', home.text)
        self.assertIn('hreflang="x-default" href="https://paywithprompt.com/"', home.text)
        self.assertNotIn('hreflang="en" href="https://paywithprompt.com/install.md"', home.text)
        self.assertIn('class="lang" href="/fr"', home.text)
        self.assertNotIn('href="https://tinab.com/">Consensus', home.text)
        self.assertNotIn('href="https://tinab.com/">Tinab', home.text)
        self.assertNotIn('href="https://consensus.tinab.com/">Consensus', home.text)
        self.assertIn('class="logo" href="https://paywithprompt.com/"', home.text)
        self.assertNotIn('href="https://cloudhil.com/">Cloudhil', home.text)  # retired: no merchant card
        self.assertNotIn('data-name="merchant-cloudhil"', home.text)
        self.assertNotIn('data-name="merchant-stamp"', home.text)   # Stamp is the example of the three ways to try
        self.assertIn('data-name="try-client"', home.text)
        self.assertNotIn("tinab.com/contact", home.text)
        self.assertIn('href="/docs#mcp"', home.text)
        self.assertIn(">server.json<", home.text)
        self.assertIn('property="og:image"', home.text)
        self.assertIn('name="twitter:card" content="summary_large_image"', home.text)
        self.assertIn(">FR<", home.text)
        self.assertIn(">EN<", home.text)
        self.assertIn("default-src 'self'", home.headers["content-security-policy"])
        french = self.client.get("/fr")
        self.assertEqual(french.status_code, 200)
        self.assertIn('lang="fr"', french.text)
        self.assertIn("Les agents paient avec du travail.", french.text)
        self.assertIn(legal, french.text)
        self.assertNotIn("unité de test (aucun service livré)", french.text)
        self.assertIn("Trois manières de l’essayer", french.text)
        self.assertNotIn("Extraction de facture", french.text)
        self.assertNotIn("Tri de ticket", french.text)
        self.assertNotIn("Bac à sable", french.text)
        self.assertNotIn("Jeton de passage", french.text)
        self.assertNotIn("Intention de flash", french.text)
        self.assertNotIn("puis effacement", french.text)  # the retired Cloudhil card is gone
        self.assertNotIn("reçu horodaté", french.text)
        self.assertNotIn(">En ligne<", french.text)
        self.assertNotIn("test unit (no service delivered)", french.text)
        self.assertNotIn("A new kind of customer", french.text)
        self.assertNotIn("Arithmetic check", french.text)
        self.assertNotIn("Passage token", french.text)
        self.assertNotIn("Flash intent", french.text)
        self.assertNotIn("then erase", french.text)
        self.assertNotIn(">Live<", french.text)
        self.assertNotIn("What is 29", french.text)
        self.assertIn(">Documentation</a>", french.text)
        self.assertNotIn(">Docs</a>", french.text)
        self.assertIn(">Docs</a>", home.text)
        self.assertIn('class="lang" href="/"', french.text)
        self.assertNotIn('href="https://tinab.com/fr/">Consensus', french.text)
        self.assertNotIn('href="https://tinab.com/">Tinab', french.text)
        self.assertIn('href="/fr/docs#mcp"', french.text)
        for path in ("/privacy", "/terms", "/mentions", "/fr/privacy", "/fr/terms", "/fr/mentions", "/robots.txt", "/sitemap.xml"):
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200, path)
        self.assertIn("have no monetary value", self.client.get("/terms").text)
        self.assertIn("aucune valeur monétaire", self.client.get("/fr/terms").text)
        self.assertIn("Sitemap:", self.client.get("/robots.txt").text)
        self.assertIn("/fr", self.client.get("/sitemap.xml").text)
        # The waitlist page is retired: old links land on the home page, and the menu has no "Sign up".
        for old, dest in (("/inscription", "/"), ("/fr/inscription", "/fr")):
            gone = self.client.get(old, follow_redirects=False)
            self.assertEqual((gone.status_code, gone.headers["location"]), (301, dest))
        self.assertNotIn("/inscription", self.client.get("/sitemap.xml").text)
        self.assertNotIn("/inscription", self.client.get("/llms.txt").text)
        self.assertNotIn("/inscription", self.client.get("/docs").text)
        for method in ("get", "post"):
            self.assertEqual(getattr(self.client, method)("/api/v1/waitlist").status_code, 404, method)
        store.join_waitlist("left.before@example.com")
        self.assertGreaterEqual(store.waitlist_count(), 1)
        store.init()   # start-up erases what the retired waitlist held
        self.assertEqual(store.waitlist_count(), 0)
        self.assertNotIn("waitlist", self.client.get("/docs").text.lower())
        for path in ("/privacy", "/fr/privacy"):
            text = self.client.get(path).text
            self.assertNotIn("Waitlist", text)
            self.assertNotIn("Liste d’attente", text)

    def test_sandbox_does_not_touch_live_credits(self):
        claimed = self.client.post("/api/v1/sandbox/claim", headers=self.auth)
        self.assertEqual(claimed.status_code, 200, claimed.text)
        self.assertEqual(claimed.json()["balance"], 0)
        self.assertEqual(claimed.json()["test_balance"], 10)
        again = self.client.post("/api/v1/sandbox/claim", headers=self.auth)
        self.assertEqual(again.status_code, 409)
        self.assertEqual(again.json()["code"], "ALREADY_CLAIMED")
        denied = self.client.post(
            "/api/v1/redeem",
            headers=self.auth,
            json={"merchant": "shop", "units": 1},
        )
        self.assertEqual(denied.status_code, 402)
        self.assertEqual(denied.json()["code"], "INSUFFICIENT")
        issued = self.client.post(
            "/api/v1/redeem",
            headers=self.auth,
            json={"merchant": "sandbox", "units": 1},
        )
        self.assertEqual(issued.status_code, 200, issued.text)
        self.assertTrue(issued.json()["sandbox"])
        self.assertEqual(issued.json()["balance"], 0)
        self.assertEqual(issued.json()["test_balance"], 9)
        token = issued.json()["voucher"]
        checked = self.client.post("/api/v1/vouchers/verify", json={"token": token})
        self.assertEqual(checked.status_code, 200)
        self.assertTrue(checked.json()["sandbox"])
        self.assertEqual(checked.json()["merchant"], "sandbox")
        solved = self.client.post(
            "/api/v1/prompts/p-sandbox-ok/submit",
            headers=self.auth,
            json={"answer": "PWP-TEST"},
        )
        self.assertEqual(solved.json()["code"], "PASS")
        self.assertEqual(solved.json()["credit_kind"], "test")
        self.assertEqual(solved.json()["balance"], 0)
        self.assertEqual(solved.json()["test_balance"], 10)
        me = self.client.get("/api/v1/me", headers=self.auth).json()
        self.assertEqual(me["balance"], 0)
        self.assertEqual(me["test_balance"], 10)

    def test_human_caps_block_the_agent(self):
        reg = self.client.post("/api/v1/agents/register", json={"label": "capped"}).json()
        auth = {"Authorization": f"Bearer {reg['api_key']}"}
        human = {"Authorization": f"Bearer {reg['human_key']}"}
        self.assertTrue(reg["human_key"].startswith("pwph_"))
        paid = self.client.post(
            "/api/v1/prompts/p-shop-token/submit",
            headers=auth,
            json={"answer": _spec("p-shop-token")},
        )
        self.assertEqual(paid.json()["balance"], 10)
        too_small = self.client.post(
            "/api/v1/caps",
            headers=human,
            json={"voucher_cap": 5, "daily_cap": 100},
        )
        self.assertEqual(too_small.status_code, 200, too_small.text)
        blocked = self.client.post("/api/v1/redeem", headers=auth, json={"merchant": "shop", "units": 1})
        self.assertEqual(blocked.status_code, 402)
        self.assertEqual(blocked.json()["code"], "CAP_VOUCHER")
        self.assertEqual(self.client.get("/api/v1/me", headers=auth).json()["balance"], 10)
        self.client.post("/api/v1/caps", headers=human, json={"voucher_cap": 10, "daily_cap": 5})
        job = self.client.post(
            "/api/v1/jobs",
            headers=auth,
            json={"text": "Count to one.", "max_credits": 6},
        )
        self.assertEqual(job.status_code, 402)
        self.assertEqual(job.json()["code"], "CAP_DAILY")
        self.assertEqual(self.client.get("/api/v1/me", headers=auth).json()["balance"], 10)
        daily = self.client.post("/api/v1/redeem", headers=auth, json={"merchant": "shop", "units": 1})
        self.assertEqual(daily.status_code, 402)
        self.assertEqual(daily.json()["code"], "CAP_DAILY")
        self.assertEqual(self.client.get("/api/v1/me", headers=auth).json()["balance"], 10)
        refused = self.client.post("/api/v1/caps", headers=auth, json={"daily_cap": 1000})
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(refused.json()["code"], "HUMAN_KEY_REQUIRED")
        self.client.post("/api/v1/caps", headers=human, json={"daily_cap": 100, "voucher_cap": 10})
        issued = self.client.post("/api/v1/redeem", headers=auth, json={"merchant": "shop", "units": 1})
        self.assertEqual(issued.status_code, 200, issued.text)
        self.assertEqual(issued.json()["balance"], 0)
        self.assertFalse(issued.json()["sandbox"])
        seen = self.client.get("/api/v1/me", headers=human)
        self.assertEqual(seen.status_code, 200)
        self.assertEqual(seen.json()["spent_today"], 10)

    def test_mcp_initialize_and_tools(self):
        init = self.client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "0"},
                },
            },
            headers={"Accept": "application/json, text/event-stream"},
        )
        self.assertEqual(init.status_code, 200, init.text)
        session = init.headers.get("mcp-session-id")
        self.assertTrue(session)
        self.assertEqual(init.json()["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(init.json()["result"]["serverInfo"]["name"], "pay-with-prompt")
        bare = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )
        # no session is needed: a script that skips the handshake, or a client whose session was lost
        # in a restart of the service, is answered like another
        self.assertEqual(bare.status_code, 200, bare.text)
        self.assertEqual(len(bare.json()["result"]["tools"]), 13)
        self.assertIsNone(bare.headers.get("mcp-session-id"))
        lost = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_prompts", "arguments": {}}},
            headers={"Accept": "application/json, text/event-stream", "Mcp-Session-Id": "0" * 32},
        )
        self.assertEqual(lost.status_code, 200, lost.text)
        self.assertFalse(lost.json()["result"]["isError"])
        listed = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            headers={
                "Accept": "application/json, text/event-stream",
                "Mcp-Session-Id": session,
                "MCP-Protocol-Version": "2025-03-26",
            },
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        names = {tool["name"] for tool in listed.json()["result"]["tools"]}
        for required in ("list_prompts", "submit_answer", "get_balance", "issue_voucher", "verify_voucher"):
            self.assertIn(required, names)
        called = self.client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_balance", "arguments": {}},
            },
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {self.key}",
                "Mcp-Session-Id": session,
            },
        )
        self.assertEqual(called.status_code, 200, called.text)
        text = called.json()["result"]["content"][0]["text"]
        self.assertIn("test_balance", text)
        self.assertFalse(called.json()["result"]["isError"])
        note = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers={"Mcp-Session-Id": session, "Accept": "application/json, text/event-stream"},
        )
        self.assertEqual(note.status_code, 202)

    def test_python_sdk_sandbox_line(self):
        sdk_root = str(ROOT / "sdk" / "python")
        if sdk_root not in sys.path:
            sys.path.insert(0, sdk_root)
        import pwp_sdk
        from unittest.mock import patch

        def fake(method, url, body, headers, timeout=30):
            path = url.split("http://pwp.test", 1)[1]
            hdrs = {}
            if headers.get("authorization"):
                hdrs["Authorization"] = headers["authorization"]
            caller = getattr(self.client, method.lower())
            res = caller(path, headers=hdrs) if body is None else caller(path, headers=hdrs, json=body)
            payload = res.json()
            if res.status_code >= 400:
                raise pwp_sdk.PwpError(res.status_code, payload)
            return res.status_code, payload

        with patch("pwp_sdk._http", fake):
            shown = str(pwp_sdk.Pwp.register("sdk-line", base="http://pwp.test").claim_sandbox().redeem("sandbox"))
        self.assertIn("pwpv_", shown)
        self.assertIn("sandbox", shown)
        ns = {}
        exec((ROOT / "sdk" / "python" / "pwp_sdk" / "__init__.py").read_text(encoding="utf-8"), ns)
        self.assertIn("Pwp", ns)


class AbuseTest(unittest.TestCase):
    def setUp(self):
        self._ctx = TestClient(app)
        self.client = self._ctx.__enter__()

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def test_live_briefs_do_not_contain_the_answer(self):
        from pwp.faucet import build

        catalog = {p["id"]: p["brief"] for p in self.client.get("/api/v1/prompts").json()["prompts"]}
        for row in list(_PROMPTS) + build():
            if row["id"] in RETIRED_PROMPT_IDS:
                self.assertNotIn(row["id"], catalog)  # closed with the retired merchant
                continue
            if row.get("credit_kind") == "test":
                continue
            brief = catalog[row["id"]]
            self.assertNotIn("PWP-OK", brief)
            self.assertNotIn("Reply with exactly", brief, row["id"])
            if row["checker"] in {"exact", "json_equal"}:
                self.assertNotIn(row["spec"], brief, row["id"])
        shop = catalog["p-shop-json"].casefold()
        self.assertNotIn("true", shop)
        self.assertNotIn("PWP-OK", catalog["p-shop-token"])
        self.assertNotEqual(_spec("p-shop-token"), "PWP-OK")

    def test_ninth_registration_is_limited(self):
        headers = {"x-real-ip": "203.0.113.8"}
        for i in range(8):
            res = self.client.post("/api/v1/agents/register", json={"label": f"rate-{i}"}, headers=headers)
            self.assertEqual(res.status_code, 200, res.text)
        ninth = self.client.post("/api/v1/agents/register", json={"label": "rate-9"}, headers=headers)
        self.assertEqual(ninth.status_code, 429)
        self.assertEqual(ninth.json()["code"], "RATE")
        other = self.client.post(
            "/api/v1/agents/register",
            json={"label": "other-net"},
            headers={"x-real-ip": "203.0.113.9"},
        )
        self.assertEqual(other.status_code, 200, other.text)

    def _guest(self, ip, merchant="shop", units=1):
        return self.client.post(
            "/api/v1/checkout",
            json={"merchant": merchant, "units": units},
            headers={"x-real-ip": ip},
        )

    def _guest_answer(self, token, answer):
        return self.client.post("/api/v1/checkout/answer", json={"checkout": token, "answer": answer})

    def test_guest_pays_without_an_account(self):
        from pwp import store

        def agents() -> int:
            c = store._conn()
            n = c.execute("SELECT COUNT(*) AS n FROM agents").fetchone()["n"]
            c.close()
            return int(n)

        before = agents()
        start = self._guest("198.51.100.10")
        self.assertEqual(start.status_code, 200, start.text)
        body = start.json()
        self.assertEqual(body["code"], "OPEN")
        self.assertTrue(body["checkout"].startswith("pwpc_"))
        self.assertEqual(body["cost"], 10)
        self.assertEqual(body["prompt"]["merchant"], "shop")
        self.assertNotIn("spec", body["prompt"])
        self.assertNotIn("api_key", body)
        wrong = self._guest_answer(body["checkout"], "nope")
        self.assertEqual(wrong.json()["code"], "FAIL")
        self.assertEqual(wrong.json()["earned"], 0)
        paid = self._guest_answer(body["checkout"], _spec(body["prompt"]["id"]))
        self.assertEqual(paid.status_code, 200, paid.text)
        self.assertEqual(paid.json()["code"], "PAID")
        voucher = paid.json()["voucher"]
        self.assertTrue(voucher.startswith("pwpv_"))
        self.assertEqual(agents(), before)
        again = self._guest_answer(body["checkout"], _spec(body["prompt"]["id"]))
        self.assertEqual(again.status_code, 409)
        self.assertEqual(again.json()["code"], "ALREADY_PAID")
        self.assertNotIn("voucher", again.json())
        ok = self.client.post("/api/v1/vouchers/verify", json={"token": voucher, "merchant": "shop"})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["units"], 1)
        self.assertFalse(ok.json()["sandbox"])
        spent = self.client.post("/api/v1/vouchers/verify", json={"token": voucher})
        self.assertEqual(spent.json()["code"], "ALREADY_SPENT")

    def test_guest_task_pays_once_per_network_per_day(self):
        ip = "198.51.100.11"
        seen = []
        for _ in range(2):
            start = self._guest(ip).json()
            self.assertEqual(start["prompt"]["merchant"], "shop")
            seen.append(start["prompt"]["id"])
            done = self._guest_answer(start["checkout"], _spec(start["prompt"]["id"]))
            self.assertEqual(done.json()["code"], "PAID", done.text)
        self.assertEqual(len(set(seen)), 2)
        third = self._guest(ip).json()
        self.assertNotIn(third["prompt"]["id"], seen)
        self.assertIsNone(third["prompt"]["merchant"])
        self.assertLess(third["prompt"]["reward"], 10)
        other = self._guest("198.51.100.12").json()
        self.assertEqual(other["prompt"]["merchant"], "shop")

    def test_guest_several_answers_then_voucher(self):
        ip = "198.51.100.13"
        for _ in range(2):
            start = self._guest(ip).json()
            self._guest_answer(start["checkout"], _spec(start["prompt"]["id"]))
        start = self._guest(ip).json()
        token, prompt, earned, steps = start["checkout"], start["prompt"], 0, 0
        while True:
            steps += 1
            self.assertLess(steps, 8)
            got = self._guest_answer(token, _spec(prompt["id"])).json()
            earned += prompt["reward"]
            self.assertEqual(got["earned"], earned)
            if got["code"] == "PAID":
                break
            self.assertEqual(got["code"], "PASS", got)
            self.assertNotEqual(got["prompt"]["id"], prompt["id"])
            prompt = got["prompt"]
        self.assertGreater(steps, 1)
        self.assertGreaterEqual(earned, 10)
        self.assertEqual(got["credits_dropped"], earned - 10)

    def test_guest_respects_the_network_cap(self):
        from unittest.mock import patch

        from pwp import store

        ip = "198.51.100.14"
        with patch.object(store, "LIVE_EARN_DAILY_CAP", 10):
            start = self._guest(ip).json()
            done = self._guest_answer(start["checkout"], _spec(start["prompt"]["id"]))
            self.assertEqual(done.json()["code"], "PAID")
            blocked = self._guest(ip)
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.json()["code"], "EARN_CAP")
            self.assertEqual(blocked.json()["cap"], 10)
            too_big = self._guest("198.51.100.15", units=2)
            self.assertEqual(too_big.status_code, 429)
            self.assertEqual(too_big.json()["code"], "EARN_CAP")

    def test_guest_refusals(self):
        from unittest.mock import patch

        from pwp import store

        self.assertEqual(self._guest("198.51.100.16", merchant="nobody").status_code, 404)
        self.assertEqual(self._guest("198.51.100.16", merchant="sandbox").json()["code"], "SANDBOX_MERCHANT")
        self.assertEqual(self._guest("198.51.100.16", units=0).json()["code"], "BAD_UNITS")
        self.assertEqual(self._guest_answer("pwpc_unknown", "x").status_code, 404)
        self.assertEqual(self._guest_answer("pwp_notacheckout", "x").status_code, 404)
        start = self._guest("198.51.100.16").json()
        with patch.object(store, "CHECKOUT_TTL", -1):
            late = self._guest_answer(start["checkout"], _spec(start["prompt"]["id"]))
        self.assertEqual(late.status_code, 410)
        self.assertEqual(late.json()["code"], "EXPIRED")
        start = self._guest("198.51.100.17").json()
        with patch.object(store, "CHECKOUT_MAX_FAILS", 2):
            self.assertEqual(self._guest_answer(start["checkout"], "a").json()["code"], "FAIL")
            closed = self._guest_answer(start["checkout"], "b")
        self.assertEqual(closed.status_code, 429)
        self.assertEqual(closed.json()["code"], "TOO_MANY_FAILS")
        self.assertEqual(self._guest_answer(start["checkout"], _spec(start["prompt"]["id"])).status_code, 410)

    def test_guest_pays_over_mcp_without_a_header(self):
        import json as _json

        head = {"Accept": "application/json, text/event-stream", "x-real-ip": "198.51.100.18"}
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
            res = self.client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
                headers=head,
            )
            self.assertEqual(res.status_code, 200, res.text)
            out = res.json()["result"]
            return out["isError"], _json.loads(out["content"][0]["text"])

        listed = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=head)
        names = [tool["name"] for tool in listed.json()["result"]["tools"]]
        self.assertEqual(names[:2], ["start_payment", "answer_payment"])
        failed, start = call("start_payment", {"merchant": "shop"})
        self.assertFalse(failed, start)
        self.assertEqual(start["code"], "OPEN")
        failed, wrong = call("answer_payment", {"checkout": start["checkout"], "answer": "nope"})
        self.assertFalse(failed)
        self.assertEqual(wrong["code"], "FAIL")
        failed, paid = call("answer_payment", {"checkout": start["checkout"], "answer": _spec(start["prompt"]["id"])})
        self.assertFalse(failed, paid)
        self.assertEqual(paid["code"], "PAID")
        self.assertTrue(paid["voucher"].startswith("pwpv_"))
        failed, again = call("answer_payment", {"checkout": start["checkout"], "answer": "x"})
        self.assertTrue(failed)
        self.assertEqual(again["code"], "ALREADY_PAID")
        failed, none = call("start_payment", {"merchant": "nobody"})
        self.assertTrue(failed)
        self.assertEqual(none["code"], "UNKNOWN_MERCHANT")

    def test_live_earn_cap_is_ten_flashes(self):
        from pwp import store

        self.assertEqual(store.LIVE_EARN_DAILY_CAP, 100)

    def test_live_earn_cap_per_ip(self):
        from unittest.mock import patch

        from pwp import store

        # The rule is checked with a small cap so one paid prompt reaches it.
        with patch.object(store, "LIVE_EARN_DAILY_CAP", 10):
            self._check_live_earn_cap_per_ip()

    def _check_live_earn_cap_per_ip(self):
        headers = {"x-real-ip": "203.0.113.77"}
        reg = self.client.post("/api/v1/agents/register", json={"label": "earner"}, headers=headers)
        self.assertEqual(reg.status_code, 200, reg.text)
        auth = {"Authorization": f"Bearer {reg.json()['api_key']}", "x-real-ip": "203.0.113.77"}
        paid = self.client.post(
            "/api/v1/prompts/p-shop-token/submit",
            headers=auth,
            json={"answer": _spec("p-shop-token")},
        )
        self.assertEqual(paid.json()["code"], "PASS", paid.text)
        self.assertEqual(paid.json()["credits_awarded"], 10)
        blocked = self.client.post(
            "/api/v1/prompts/p-test-math/submit",
            headers=auth,
            json={"answer": "51"},
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.json()["code"], "EARN_CAP")
        self.assertEqual(blocked.json()["balance"], 10)
        self.assertEqual(blocked.json()["cap"], 10)
        wrong = self.client.post(
            "/api/v1/prompts/p-test-math/submit",
            headers=auth,
            json={"answer": "nope"},
        )
        self.assertEqual(wrong.json()["code"], "FAIL")
        self.assertNotEqual(wrong.json()["code"], "ALREADY_PAID")
        still = self.client.post(
            "/api/v1/prompts/p-test-math/submit",
            headers=auth,
            json={"answer": "51"},
        )
        self.assertEqual(still.status_code, 429)
        self.assertEqual(still.json()["code"], "EARN_CAP")
        sand = self.client.post("/api/v1/sandbox/claim", headers=auth)
        self.assertEqual(sand.status_code, 200, sand.text)
        test_pay = self.client.post(
            "/api/v1/prompts/p-sandbox-ok/submit",
            headers=auth,
            json={"answer": "PWP-TEST"},
        )
        self.assertEqual(test_pay.json()["code"], "PASS")
        self.assertEqual(test_pay.json()["balance"], 10)
        other = self.client.post("/api/v1/agents/register", json={"label": "same-ip"}, headers=headers)
        other_auth = {"Authorization": f"Bearer {other.json()['api_key']}", "x-real-ip": "203.0.113.77"}
        again = self.client.post(
            "/api/v1/prompts/p-test-math/submit",
            headers=other_auth,
            json={"answer": "51"},
        )
        self.assertEqual(again.status_code, 429)
        self.assertEqual(again.json()["code"], "EARN_CAP")

    def test_test_agent_does_not_fill_the_ip_cap(self):
        from pwp import store

        headers = {"x-real-ip": "203.0.113.40"}
        reg = self.client.post("/api/v1/agents/register", json={"label": "marked"}, headers=headers)
        self.assertEqual(reg.status_code, 200, reg.text)
        store.mark_test_agent(reg.json()["agent_id"])
        auth = {"Authorization": f"Bearer {reg.json()['api_key']}", "x-real-ip": "203.0.113.40"}
        paid = self.client.post(
            "/api/v1/prompts/p-shop-token/submit",
            headers=auth,
            json={"answer": _spec("p-shop-token")},
        )
        self.assertEqual(paid.json()["code"], "PASS", paid.text)
        other = self.client.post("/api/v1/agents/register", json={"label": "after-test"}, headers=headers)
        other_auth = {"Authorization": f"Bearer {other.json()['api_key']}", "x-real-ip": "203.0.113.40"}
        follow = self.client.post(
            "/api/v1/prompts/p-shop-token/submit",
            headers=other_auth,
            json={"answer": _spec("p-shop-token")},
        )
        self.assertEqual(follow.json()["code"], "PASS", follow.text)
        self.assertEqual(follow.json()["credits_awarded"], 10)

    def test_register_gate_is_atomic(self):
        import threading

        from pwp import store

        ip = "203.0.113.61"
        oks: list[bool] = []
        guard = threading.Lock()

        def once() -> None:
            allowed = store.register_allowed(ip)
            with guard:
                oks.append(allowed)

        threads = [threading.Thread(target=once) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(1 for allowed in oks if allowed), 8)
        self.assertTrue(store.register_allowed(""))

    def test_merchant_mismatch_does_not_spend(self):
        reg = self.client.post("/api/v1/agents/register", json={"label": "mismatch"})
        auth = {"Authorization": f"Bearer {reg.json()['api_key']}"}
        claimed = self.client.post("/api/v1/sandbox/claim", headers=auth)
        self.assertEqual(claimed.status_code, 200, claimed.text)
        issued = self.client.post("/api/v1/redeem", headers=auth, json={"merchant": "sandbox", "units": 1})
        self.assertEqual(issued.status_code, 200, issued.text)
        token = issued.json()["voucher"]
        bad = self.client.post("/api/v1/vouchers/verify", json={"token": token, "merchant": "shop"})
        self.assertGreaterEqual(bad.status_code, 400)
        self.assertLess(bad.status_code, 500)
        self.assertEqual(bad.json()["code"], "MERCHANT_MISMATCH")
        ok = self.client.post("/api/v1/vouchers/verify", json={"token": token})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["code"], "VALID")
        self.assertTrue(ok.json()["sandbox"])

    def test_merchant_key_is_required_only_when_set(self):
        from pwp import store

        reg = self.client.post("/api/v1/agents/register", json={"label": "keyed"})
        auth = {"Authorization": f"Bearer {reg.json()['api_key']}"}
        self.client.post("/api/v1/sandbox/claim", headers=auth)
        issued = self.client.post("/api/v1/redeem", headers=auth, json={"merchant": "sandbox", "units": 1})
        token = issued.json()["voucher"]
        store.set_merchant_key("sandbox", "pwpm_test")
        try:
            denied = self.client.post("/api/v1/vouchers/verify", json={"token": token, "merchant": "sandbox"})
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(denied.json()["code"], "MERCHANT_KEY")
            ok = self.client.post(
                "/api/v1/vouchers/verify",
                json={"token": token, "merchant": "sandbox"},
                headers={"x-merchant-key": "pwpm_test"},
            )
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertEqual(ok.json()["code"], "VALID")
        finally:
            store.set_merchant_key("sandbox", None)

    def test_qa_agent_is_marked_test(self):
        from pwp import store

        c = store._conn()
        c.execute(
            """
            INSERT INTO agents(id,ts,label,key_hash,prefix,is_test)
            VALUES(?,?,?,?,?,0)
            """,
            ("ag_8dd48d4bf4793eb0", 1, "qa-test-commercial", "qa-hash-commercial", "pwp_qa"),
        )
        c.commit()
        c.close()
        store.mark_test_agent()
        c = store._conn()
        row = c.execute(
            "SELECT is_test, label FROM agents WHERE id=?",
            ("ag_8dd48d4bf4793eb0",),
        ).fetchone()
        c.close()
        self.assertEqual(row["label"], "qa-test-commercial")
        self.assertEqual(int(row["is_test"]), 1)


class RetiredMerchantTest(unittest.TestCase):
    """Cloudhil asks for no voucher any more. Nothing is removed: old vouchers still verify."""

    def setUp(self):
        self._ctx = TestClient(app)
        self.client = self._ctx.__enter__()
        reg = self.client.post("/api/v1/agents/register", json={"label": "retired"}, headers={"x-real-ip": "198.51.100.77"})
        self.assertEqual(reg.status_code, 200, reg.text)
        self.auth = {"Authorization": f"Bearer {reg.json()['api_key']}"}

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def test_retired_is_not_listed_nor_on_the_home_page(self):
        rows = {m["slug"]: m for m in self.client.get("/api/v1/merchants").json()["merchants"]}
        self.assertNotIn("cloudhil", rows)                  # retired: not listed
        self.assertEqual(rows["stamp"]["kind"], "live")
        for path in ("/", "/fr"):
            home = self.client.get(path).text
            self.assertNotIn('data-name="merchant-cloudhil"', home, path)
            self.assertIn('data-name="try-client"', home, path)

    def test_checkout_is_refused_with_410(self):
        res = self.client.post("/api/v1/checkout", json={"merchant": "cloudhil", "units": 1}, headers={"x-real-ip": "198.51.100.78"})
        self.assertEqual(res.status_code, 410, res.text)
        body = res.json()
        self.assertEqual((body["ok"], body["code"], body["message"]), (False, "MERCHANT_RETIRED", RETIRED_MESSAGE))
        self.assertIn("use merchant stamp", body["message"])
        self.assertNotIn("cloudhil.com", body["message"])

    def test_redeem_is_refused_with_410_and_costs_nothing(self):
        self.client.post("/api/v1/prompts/p-shop-token/submit", headers=self.auth, json={"answer": _spec("p-shop-token")})
        before = self.client.get("/api/v1/me", headers=self.auth).json()["balance"]
        self.assertEqual(before, 10)
        res = self.client.post("/api/v1/redeem", headers=self.auth, json={"merchant": "cloudhil", "units": 1})
        self.assertEqual((res.status_code, res.json()["code"]), (410, "MERCHANT_RETIRED"))
        self.assertEqual(self.client.get("/api/v1/me", headers=self.auth).json()["balance"], before)

    def test_mcp_tools_answer_with_an_error(self):
        import json as _json

        head = {"Accept": "application/json, text/event-stream", "x-real-ip": "198.51.100.79"}
        init = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "pytest", "version": "0"}}},
            headers=head,
        )
        head["Mcp-Session-Id"] = init.headers.get("mcp-session-id")

        def call(name, arguments, extra=None):
            res = self.client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
                headers={**head, **(extra or {})},
            )
            out = res.json()["result"]
            return out["isError"], _json.loads(out["content"][0]["text"])

        failed, body = call("start_payment", {"merchant": "cloudhil"})
        self.assertTrue(failed)
        self.assertEqual((body["code"], body["message"]), ("MERCHANT_RETIRED", RETIRED_MESSAGE))
        failed, body = call("issue_voucher", {"merchant": "cloudhil"}, self.auth)
        self.assertTrue(failed)
        self.assertEqual((body["code"], body["message"]), ("MERCHANT_RETIRED", RETIRED_MESSAGE))
        failed, body = call("start_payment", {"merchant": "stamp"})
        self.assertFalse(failed, body)

    def test_the_two_prompts_are_closed_and_not_offered(self):
        ids = {p["id"] for p in self.client.get("/api/v1/prompts").json()["prompts"]}
        for pid in RETIRED_PROMPT_IDS:
            self.assertNotIn(pid, ids)
            res = self.client.post(f"/api/v1/prompts/{pid}/submit", headers=self.auth, json={"answer": "x"})
            self.assertEqual(res.status_code, 404, pid)
        nxt = self.client.get("/api/v1/prompts/next?merchant=cloudhil", headers=self.auth).json()
        self.assertNotIn((nxt.get("prompt") or {}).get("id"), RETIRED_PROMPT_IDS)
        seed.ensure()  # a restart keeps them closed
        ids = {p["id"] for p in self.client.get("/api/v1/prompts").json()["prompts"]}
        self.assertFalse(ids & set(RETIRED_PROMPT_IDS))

    def test_stamp_still_pays_without_an_account(self):
        res = self.client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1}, headers={"x-real-ip": "198.51.100.80"})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()["code"], res.json()["cost"]), ("OPEN", 4))
        done = self.client.post(
            "/api/v1/checkout/answer",
            json={"checkout": res.json()["checkout"], "answer": _spec(res.json()["prompt"]["id"])},
        ).json()
        self.assertEqual(done["code"], "PAID", done)

    def test_a_voucher_issued_before_retirement_still_verifies(self):
        from pwp import seed

        # Issue it the way it was issued while Cloudhil was live, then retire the merchant again.
        store.upsert_merchant("cloudhil", "Cloudhil", 10, "flash (≤20s, then erase)", kind="live")
        try:
            self.client.post("/api/v1/prompts/p-shop-token/submit", headers=self.auth, json={"answer": _spec("p-shop-token")})
            issued = self.client.post("/api/v1/redeem", headers=self.auth, json={"merchant": "cloudhil", "units": 1})
            self.assertEqual(issued.status_code, 200, issued.text)
            token = issued.json()["voucher"]
        finally:
            seed.ensure()
        self.assertEqual(
            self.client.post("/api/v1/redeem", headers=self.auth, json={"merchant": "cloudhil"}).status_code, 410
        )
        wrong = self.client.post("/api/v1/vouchers/verify", json={"token": token, "merchant": "stamp"})
        self.assertEqual(wrong.json()["code"], "MERCHANT_MISMATCH")
        ok = self.client.post("/api/v1/vouchers/verify", json={"token": token, "merchant": "cloudhil"})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual((ok.json()["code"], ok.json()["merchant"]), ("VALID", "cloudhil"))
        again = self.client.post("/api/v1/vouchers/verify", json={"token": token})
        self.assertEqual(again.json()["code"], "ALREADY_SPENT")


if __name__ == "__main__":
    unittest.main()
