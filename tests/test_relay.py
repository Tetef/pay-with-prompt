"""A merchant's own server opens a payment for one of its visitors: an MCP tool has no other way to ask."""
from fastapi.testclient import TestClient

from pwp import store
from pwp.app import app
from test_merchants import SPEC, _clear_jobs, _ip

VISITOR = "a" * 32


def _merchant(client, name, price=1):
    made = client.post("/api/v1/merchants", json={"name": name, "unit_credits": price, "unit_label": "pack of calls"}, headers=_ip()).json()
    return made["merchant"]["slug"], made["merchant_key"]


def _open(client, slug, key, payer=VISITOR, head=None, **more):
    return client.post("/api/v1/checkout", json={"merchant": slug, "units": 1, "tasks": "text", "payer": payer, **more},
                       headers={**(head or {}), **({"x-merchant-key": key} if key else {})})


def _pay(client, step):
    token = step["checkout"]
    for _ in range(30):
        out = client.post("/api/v1/checkout/answer", json={"checkout": token, "answer": SPEC[step["prompt"]["id"]]}).json()
        if out["code"] != "PASS":
            return out
        step = out
    raise AssertionError("never paid")


def test_payer_needs_the_key_of_that_merchant_and_a_label():
    with TestClient(app) as client:
        slug, key = _merchant(client, "Relay one")
        other, other_key = _merchant(client, "Relay two")
        for bad in (None, "pwpm_wrong", other_key):
            res = _open(client, slug, bad)
            assert (res.status_code, res.json()["code"]) == (403, "MERCHANT_KEY")
        assert _open(client, "stamp", key).json()["code"] == "MERCHANT_KEY"       # a house merchant has no key
        for payer in ("short", "x" * 129, 5, {}):
            assert _open(client, slug, key, payer=payer).json()["code"] == "BAD_PAYER"
        assert _open(client, slug, key).json()["code"] == "OPEN"


def test_each_visitor_has_its_own_limits_and_the_server_is_not_the_payer():
    _clear_jobs()
    with TestClient(app) as client:
        slug, key = _merchant(client, "Relay three")
        head = _ip()
        first = [_open(client, slug, key, payer=c * 32, head=head).json() for c in "bcdefghijk"]   # ten at once: over the 8 a minute of a network
        assert all(step["code"] == "OPEN" for step in first), first
        assert len({step["prompt"]["id"] for step in first}) == 1                  # a new network for each visitor
        paid = _pay(client, first[0])
        assert paid["code"] == "PAID"
        verified = client.post("/api/v1/vouchers/verify", json={"token": paid["voucher"], "merchant": slug}, headers={"x-merchant-key": key}).json()
        assert (verified["code"], verified["credited"]) == ("VALID", 1)
        again = _open(client, slug, key, payer="b" * 32, head=head).json()
        assert again["prompt"]["id"] != first[0]["prompt"]["id"]                   # the same visitor gets another task
        # what the visitors earn does not use up the day of the server's own network
        own = client.post("/api/v1/checkout", json={"merchant": slug, "units": 1, "tasks": "text"}, headers=head).json()
        assert own["code"] == "OPEN"


def test_one_merchant_has_a_ceiling_for_all_its_visitors(monkeypatch):
    _clear_jobs()
    with TestClient(app) as client:
        slug, key = _merchant(client, "Relay four")
        monkeypatch.setattr(store, "RELAY_DAILY_CAP", 4)
        early = _open(client, slug, key, payer="l" * 32).json()
        spent = 0
        for c in "mnopq":
            step = _open(client, slug, key, payer=c * 32)
            if step.status_code != 200:
                break
            out = _pay(client, step.json())
            if out["code"] != "PAID":
                step = None
                break
            spent += out["earned"]
        assert 0 < spent <= 4
        monkeypatch.setattr(store, "RELAY_DAILY_CAP", spent)
        refused = _open(client, slug, key, payer="r" * 32)
        assert (refused.status_code, refused.json()["code"]) == (429, "RELAY_CAP")
        assert "without payer" in refused.json()["message"]
        assert _pay(client, early)["code"] == "RELAY_CAP"                          # a payment opened before counts too


def test_a_relayed_visitor_is_counted_as_itself_unless_the_server_is_ours(monkeypatch):
    from pwp import usagecount
    seen = {}
    monkeypatch.setattr(usagecount, "totals", lambda *a: seen.update(events=a[3]) or {})
    _clear_jobs()
    with TestClient(app) as client:
        slug, key = _merchant(client, "Relay five")
        for c in "st":
            assert _pay(client, _open(client, slug, key, payer=c * 32, head={"x-real-ip": "93.184.216.34"}).json())["code"] == "PAID"
    store.usage_totals(0, 2**40)
    relayed = {(who, address) for _, who, address, *_ in seen["events"] if address == "93.184.216.34"}
    assert len({who for who, _ in relayed}) == 2
    with store._lock:
        c = store._conn()
        rows = [r["ip"] for r in c.execute("SELECT ip FROM checkouts WHERE relay_ip='93.184.216.34'")]
        c.close()
    assert rows and all(ip.startswith("payer:") and "s" * 32 not in ip for ip in rows)
