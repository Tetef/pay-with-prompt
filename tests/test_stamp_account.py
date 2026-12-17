"""Stamp is a merchant like the others: what it is paid accumulates on its own account, and that
account can spend the credits at other merchants."""
from unittest.mock import patch

from fastapi.testclient import TestClient

from pwp import stamp, store
from pwp.app import app
from pwp.seed import _PROMPTS

SPEC = {row["id"]: row["spec"] for row in _PROMPTS}
_n = iter(range(10, 250))


def _voucher(client) -> str:
    head = {"x-real-ip": f"198.51.100.{next(_n)}"}
    co = client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1}, headers=head).json()
    done = client.post(
        "/api/v1/checkout/answer", json={"checkout": co["checkout"], "answer": SPEC[co["prompt"]["id"]]}, headers=head
    ).json()
    assert done["code"] == "PAID", done
    return done["voucher"]


def _balance() -> int:
    return store.account(stamp.ACCOUNT)["balance"]


def test_a_paid_receipt_credits_the_account_of_stamp_once():
    with TestClient(app) as client, patch.object(stamp, "_submit"):
        before = _balance()
        voucher = _voucher(client)
        assert _balance() == before                                        # the voucher alone pays nothing
        res = client.post("/stamp/api/v1/receipts", json={"sha256": "ab" * 32, "voucher": voucher})
        assert res.status_code == 201, res.text
        assert _balance() == before + stamp.UNIT_CREDITS
        # the same voucher again: refused, no second credit
        again = client.post("/stamp/api/v1/receipts", json={"sha256": "cd" * 32, "voucher": voucher})
        assert again.status_code == 402
        assert _balance() == before + stamp.UNIT_CREDITS


def test_stamp_is_still_listed_and_has_no_owner():
    with TestClient(app) as client:
        rows = {m["slug"]: m for m in client.get("/api/v1/merchants").json()["merchants"]}
        assert rows["stamp"]["kind"] == "live"
        assert "cloudhil" not in rows                                       # retired merchants are not listed
        assert client.get("/api/v1/merchants/stamp").json()["merchant"]["self_serve"] is False


def test_the_account_of_stamp_spends_its_credits_at_another_merchant():
    with TestClient(app) as client, patch.object(stamp, "_submit"):
        store.upsert_merchant("shop-for-stamp", "Shop", 2, "unit")
        client.post("/stamp/api/v1/receipts", json={"sha256": "ef" * 32, "voucher": _voucher(client)})
        before = _balance()
        assert before >= 4
        issued = store.redeem(stamp.ACCOUNT, "shop-for-stamp", 1)
        assert issued["code"] == "ISSUED", issued
        assert _balance() == before - 2
        assert store.verify(issued["voucher"], "shop-for-stamp")["code"] == "VALID"


def test_the_starting_balance_is_the_credits_of_the_vouchers_already_cashed_and_is_computed_once():
    with TestClient(app) as client, patch.object(stamp, "_submit"):
        client.post("/stamp/api/v1/receipts", json={"sha256": "01" * 32, "voucher": _voucher(client)})
        with store._lock:
            c = store._conn()
            total = c.execute(
                "SELECT COALESCE(SUM(v.credits),0) FROM stamp_receipts r JOIN vouchers v ON v.id=r.voucher_id"
            ).fetchone()[0]
            # as if the account had never been made
            c.execute("DELETE FROM stamp_meta WHERE key IN ('account','account_name')")
            c.execute("DELETE FROM wallets WHERE agent_id=?", (stamp.ACCOUNT,))
            c.commit()
            c.close()
        stamp.ensure()
        assert _balance() == total > 0
        stamp.ensure()
        assert _balance() == total                                          # once
