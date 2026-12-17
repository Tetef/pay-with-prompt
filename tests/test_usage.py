"""Weekly count of outside users: numbers only, ours left out, loopback only."""

from __future__ import annotations

import json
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
_LIST.write_text('[[exclude]]\nip = "203.0.113.200"\nreason = "ours"\n', encoding="utf-8")
os.environ["USAGE_EXCLUSIONS"] = str(_LIST)

from fastapi.testclient import TestClient  # noqa: E402

from pwp import faucet, seed, store, usagecount  # noqa: E402
from pwp.app import app  # noqa: E402

OUTSIDE = "198.51.100.61"
OTHER = "198.51.100.62"
OURS = "203.0.113.200"


_MATH = {
    "id": "p-test-math", "title": "Arithmetic check", "brief": "What is 17×3? Reply with digits only.",
    "merchant": "", "checker": "exact", "spec": "51", "reward": 5,
}
_ANSWERS = {row["id"]: row["spec"] for row in [*seed._PROMPTS, *faucet.build(), _MATH]}


def _pay(client, ip):
    head = {"x-real-ip": ip} if ip else {}
    co = client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1}, headers=head)
    assert co.status_code == 200, co.text
    body = co.json()
    answer = _ANSWERS[body["prompt"]["id"]]
    done = client.post("/api/v1/checkout/answer", json={"checkout": body["checkout"], "answer": answer}, headers=head)
    assert done.json()["code"] == "PAID", done.text


class UsageTest(unittest.TestCase):
    def setUp(self):
        # Another test file sets its own list at import: the last import would win.
        os.environ["USAGE_EXCLUSIONS"] = str(_LIST)
        store.init()
        store.upsert_prompt(**_MATH)   # a task with a short known answer, kept in the tests only

    def test_totals_count_outside_networks_and_returns(self):
        with TestClient(app, client=("127.0.0.1", 50000)) as local:
            since = int(time.time()) - 15 * 86400
            base = local.get(f"/internal/usage-totals?since={since}").json()  # other tests share the database
            _pay(local, OUTSIDE)
            _pay(local, OTHER)
            _pay(local, OURS)       # listed address: not a user
            c = store._conn()       # a payment with no address (this machine): not a user
            c.execute(
                "INSERT INTO checkouts(id,ts,token_hash,merchant,units,cost,earned,fails,ip,status) "
                "VALUES('co_local',?, 'h-local','stamp',1,4,4,0,?,'paid')",
                (int(time.time()), store.CHECKOUT_NO_IP),
            )
            c.execute(
                "INSERT INTO attempts(ts,prompt_id,agent_id,passed,credits,earn_ip) VALUES(?,?,?,1,10,?)",
                (int(time.time()), "p-test-math", "co_local", store.CHECKOUT_NO_IP),
            )
            c.commit()
            c.close()
            # OUTSIDE was also active the week before.
            c = store._conn()
            c.execute(
                "INSERT INTO attempts(ts,prompt_id,agent_id,passed,credits,earn_ip) "
                "SELECT ts-7*86400, 'p-test-math', agent_id, 1, 5, earn_ip FROM attempts WHERE earn_ip=?",
                (OUTSIDE,),
            )
            c.commit()
            c.close()
            r = local.get(f"/internal/usage-totals?since={since}")
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            self.assertEqual(
                local.get("/internal/usage-totals", headers={"x-real-ip": OUTSIDE}).status_code, 404
            )
        last, last0 = data["weeks"][-1], base["weeks"][-1]
        self.assertEqual(data["users"] - base["users"], 2)
        self.assertEqual(data["returning"] - base["returning"], 1)
        self.assertEqual(last["users"] - last0["users"], 2)
        self.assertEqual(last["new_users"] - last0["new_users"], 1)
        self.assertEqual(last["excluded_actions"] - last0["excluded_actions"], 3)
        self.assertEqual(data["exclusion_files"], ["usage-exclusions.toml"])
        text = json.dumps(data)
        for secret in (OUTSIDE, OTHER, OURS, usagecount.fingerprint(OUTSIDE)):
            self.assertNotIn(secret, text)
        with TestClient(app) as remote:  # not a loopback peer
            self.assertEqual(remote.get("/internal/usage-totals").status_code, 404)

    def test_test_agents_are_left_out(self):
        with TestClient(app, client=("127.0.0.1", 50000)) as local:
            head = {"x-real-ip": "198.51.100.63"}
            reg = local.post("/api/v1/agents/register", json={"label": "qa"}, headers=head).json()
            auth = {"Authorization": f"Bearer {reg['api_key']}", **head}
            ok = local.post("/api/v1/prompts/p-test-math/submit", json={"answer": "51"}, headers=auth)
            self.assertTrue(ok.json()["passed"], ok.text)
            before = local.get("/internal/usage-totals").json()["users"]
            me = local.get("/api/v1/me", headers=auth).json()
            c = store._conn()
            c.execute("UPDATE agents SET is_test=1 WHERE prefix=?", (reg["api_key"][:12],))
            c.commit()
            c.close()
            after = local.get("/internal/usage-totals").json()["users"]
        self.assertEqual(before - after, 1, me)


    def test_merchant_totals_list_the_merchants_and_set_ours_apart(self):
        with TestClient(app, client=("127.0.0.1", 50000)) as local:
            base = local.get("/internal/merchant-totals").json()
            theirs = local.post(
                "/api/v1/merchants",
                json={"name": "Lake probe", "unit_credits": 2, "unit_label": "reading", "url": "https://lake.example/"},
                headers={"x-real-ip": "203.0.113.151"},
            )
            self.assertEqual(theirs.status_code, 201, theirs.text)
            mine = local.post(
                "/api/v1/merchants", json={"name": "Our test", "unit_credits": 2, "unit_label": "call"}, headers={"x-real-ip": OURS}
            )
            self.assertEqual(mine.status_code, 201, mine.text)
            slug = theirs.json()["merchant"]["slug"]
            payer = {"x-real-ip": "203.0.113.152"}
            step = local.post("/api/v1/checkout", json={"merchant": slug, "units": 1, "tasks": "text"}, headers=payer).json()
            token, voucher = step["checkout"], None
            for _ in range(6):   # one task is enough when it pays the price; a task worth less gives the next one
                step = local.post(
                    "/api/v1/checkout/answer",
                    json={"checkout": token, "answer": _ANSWERS.get(step["prompt"]["id"], "bonjour")},
                    headers=payer,
                ).json()
                if step["code"] == "PAID":
                    voucher = step["voucher"]
                    break
            self.assertTrue(voucher, step)
            spent = local.post(
                "/api/v1/vouchers/verify", json={"token": voucher, "merchant": slug},
                headers={"x-merchant-key": theirs.json()["merchant_key"]},
            )
            self.assertEqual(spent.json()["code"], "VALID", spent.text)
            r = local.get("/internal/merchant-totals")
            self.assertEqual(local.get("/internal/merchant-totals", headers={"x-real-ip": OUTSIDE}).status_code, 404)
        data = r.json()
        self.assertEqual(
            [data[k] - base[k] for k in ("created", "outside", "ours", "outside_paid_once")], [2, 1, 1, 1]
        )
        row = next(m for m in data["merchants"] if m["slug"] == slug)
        self.assertEqual((row["name"], row["url"], row["paid_calls"], row["outside"]), ("Lake probe", "https://lake.example/", 1, True))
        self.assertNotIn("203.0.113", r.text)
        self.assertNotIn("pwpm_", r.text)

    def test_contact_totals_count_each_step_for_outside_callers(self):
        paid, silent, wrong, idle, solver = (f"203.0.113.{n}" for n in (141, 142, 143, 144, 145))
        with TestClient(app, client=("127.0.0.1", 50000)) as local:
            since = int(time.time()) - 15 * 86400
            base = local.get(f"/internal/contact-totals?since={since}").json()  # other tests share the database
            _pay(local, paid)                                   # opens, answers, is paid
            _pay(local, OURS)                                   # listed address: nowhere
            opened = local.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1}, headers={"x-real-ip": silent})
            self.assertEqual(opened.status_code, 200, opened.text)   # opens and never answers
            co = local.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1}, headers={"x-real-ip": wrong}).json()
            bad = local.post(
                "/api/v1/checkout/answer",
                json={"checkout": co["checkout"], "answer": "not the answer"},
                headers={"x-real-ip": wrong},
            )
            self.assertEqual(bad.json()["code"], "FAIL", bad.text)   # answers wrong and stops
            reg = local.post("/api/v1/agents/register", json={"label": "idle"}, headers={"x-real-ip": idle})
            self.assertEqual(reg.status_code, 200, reg.text)         # takes a key and stops
            key = local.post("/api/v1/agents/register", json={"label": "solver"}, headers={"x-real-ip": solver}).json()
            auth = {"Authorization": f"Bearer {key['api_key']}", "x-real-ip": solver}
            ok = local.post("/api/v1/prompts/p-test-math/submit", json={"answer": "51"}, headers=auth)
            self.assertTrue(ok.json()["passed"], ok.text)            # takes a key and solves a prompt
            ours_key = local.post("/api/v1/agents/register", json={"label": "ours"}, headers={"x-real-ip": OURS})
            self.assertEqual(ours_key.status_code, 200, ours_key.text)
            r = local.get(f"/internal/contact-totals?since={since}")
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            self.assertEqual(
                local.get("/internal/contact-totals", headers={"x-real-ip": OUTSIDE}).status_code, 404
            )
        more = {name: data["period"][name] - base["period"][name] for name in usagecount.CONTACT_STEPS}
        self.assertEqual(
            more,
            {
                "checkout_started": 3, "checkout_answered": 2, "checkout_paid": 1,
                "agent_registered": 2, "agent_answered": 1, "agent_solved": 1, "agent_voucher": 0,
            },
        )
        last, last0 = data["weeks"][-1], base["weeks"][-1]
        self.assertEqual(last["checkout_started"] - last0["checkout_started"], 3)
        self.assertFalse(last["complete"])
        stopped = {name: data["stopped"][name] - base["stopped"][name] for name in data["stopped"]}
        self.assertEqual(
            stopped,
            {
                "checkout_started_not_answered": 1, "checkout_answered_not_paid": 1,
                "agent_registered_not_answered": 1, "agent_answered_not_solved": 0,
            },
        )
        by_status = {k: data["checkouts_by_status"].get(k, 0) - base["checkouts_by_status"].get(k, 0) for k in ("open", "paid")}
        self.assertEqual(by_status, {"open": 2, "paid": 1})
        text = json.dumps(data)
        for secret in (paid, silent, OURS, usagecount.fingerprint(paid), key["api_key"][:12]):
            self.assertNotIn(secret, text)
        with TestClient(app) as remote:  # not a loopback peer
            self.assertEqual(remote.get("/internal/contact-totals").status_code, 404)
        self.assertNotIn("/internal/contact-totals", app.openapi()["paths"])

    def test_relayed_actions_of_another_site(self):
        def send(client, ip, kind="chapitre", ref="ch01", **head):
            return client.post(
                "/internal/collect", json={"app": "cpm", "kind": kind, "ref": ref, "ip": ip}, headers=head
            )

        with TestClient(app, client=("127.0.0.1", 50000)) as local:
            self.assertEqual(send(local, OUTSIDE).status_code, 200)
            self.assertEqual(send(local, OUTSIDE).status_code, 200)            # same day: one line
            self.assertEqual(send(local, OUTSIDE, "simulation", "sim1").status_code, 200)
            self.assertEqual(send(local, OTHER).status_code, 200)
            self.assertEqual(send(local, OURS).status_code, 200)               # ours: kept, not counted
            self.assertEqual(send(local, OUTSIDE, "visite").status_code, 400)  # a visit is not a user
            self.assertEqual(send(local, OUTSIDE, ref="../x").status_code, 400)
            self.assertEqual(send(local, OUTSIDE, **{"x-real-ip": OUTSIDE}).status_code, 404)
            c = store._conn()
            dump = [tuple(r) for r in c.execute("SELECT * FROM usage_events")]
            c.execute(
                "INSERT INTO usage_events(app,day,ts,kind,ref,ident,ours) "
                "SELECT app,'old',ts-7*86400,kind,ref,ident,ours FROM usage_events WHERE kind='simulation'"
            )
            c.commit()
            c.close()
            data = local.get("/internal/usage-totals?app=cpm").json()
            self.assertEqual(local.get("/internal/usage-totals?app=nope").status_code, 404)
        self.assertEqual(len(dump), 4)
        self.assertNotIn(OUTSIDE, json.dumps(dump))
        self.assertEqual((data["users"], data["returning"]), (2, 1))
        self.assertEqual(data["weeks"][-1]["actions"], 3)
        self.assertEqual(data["weeks"][-1]["excluded_actions"], 1)

    def test_origin_check_says_whether_an_address_would_count(self):
        with TestClient(app, client=("127.0.0.1", 50000)) as local:
            def asked(ip):
                return local.get("/api/v1/usage/origin", headers={"x-real-ip": ip} if ip else {}).json()

            self.assertEqual(asked(OUTSIDE), {"counted": True})    # an unknown network
            self.assertEqual(asked(OURS), {"counted": False})      # a listed address
            self.assertEqual(asked(""), {"counted": False})        # this machine, not through nginx
            # The relayed form is for this machine only.
            self.assertEqual(local.get(f"/internal/origin?ip={OUTSIDE}").json(), {"counted": True})
            self.assertEqual(local.get(f"/internal/origin?ip={OURS}").json(), {"counted": False})
            self.assertEqual(local.get("/internal/origin").json(), {"counted": False})
            closed = local.get(f"/internal/origin?ip={OUTSIDE}", headers={"x-real-ip": OUTSIDE})
            self.assertEqual(closed.status_code, 404)
            self.assertNotIn("/api/v1/usage/origin", json.dumps(local.get("/openapi.json").json()))


if __name__ == "__main__":
    unittest.main()
