"""Anyone adds Pay With Prompt to their own service, and a prompt deposited through the API is handed
to the next agent that comes to pay."""
import calendar
import re
import time

from fastapi.testclient import TestClient

from pwp import faucet, store
from pwp.app import app
from pwp.seed import _PROMPTS

import pytest  # noqa: E402

# Written when the depositor paid the solver: that rule stays in the code and is still checked here.
pytestmark = pytest.mark.paid_deposit

SPEC = {row["id"]: row["spec"] for row in [*_PROMPTS, *faucet.build()]}
_net = iter(range(1, 250))


def _ip():
    return {"x-real-ip": f"198.51.100.{next(_net)}"}


def _clear_jobs():
    with store._lock:
        c = store._conn()
        c.execute("UPDATE jobs SET status='cancelled' WHERE status IN ('open','reviewing')")
        c.commit()
        c.close()


def _fund(agent_id, credits):
    with store._lock:
        c = store._conn()
        store._credit(c, agent_id, credits)
        c.commit()
        c.close()


def _pay(client, merchant, head):
    """A payer without an account answers house tasks until the voucher comes out."""
    step = client.post("/api/v1/checkout", json={"merchant": merchant, "units": 1, "tasks": "text"}, headers=head).json()
    assert step["ok"], step
    token = step["checkout"]
    for _ in range(30):
        step = client.post(
            "/api/v1/checkout/answer", json={"checkout": token, "answer": SPEC.get(step["prompt"]["id"], "bonjour")}, headers=head
        ).json()
        if step["code"] == "PAID":
            return step["voucher"]
        assert step["code"] == "PASS", step
    raise AssertionError("never paid")


def test_anyone_creates_a_merchant_and_is_credited_when_it_verifies_a_voucher():
    _clear_jobs()
    with TestClient(app) as client:
        made = client.post(
            "/api/v1/merchants",
            json={"name": "Météo de Test", "unit_credits": 2, "unit_label": "weather report", "url": "https://example.org/weather"},
            headers=_ip(),
        )
        assert made.status_code == 201, made.text
        body = made.json()
        slug, key = body["merchant"]["slug"], body["merchant_key"]
        assert slug.startswith("meteo-de-test-") and key.startswith("pwpm_")
        assert body["merchant"] == {
            "slug": slug, "name": "Météo de Test", "unit_credits": 2, "unit_label": "weather report",
            "kind": "live", "url": "https://example.org/weather", "self_serve": True,
        }
        owner = {"Authorization": f"Bearer {body['account']['api_key']}"}
        required = body["payment_required"]
        assert required["code"] == "PAYMENT_REQUIRED" and "2 credits = 1 weather report" in required["message"]
        assert required["pay"]["checkout"]["json"] == {"merchant": slug, "units": 1}
        assert required["pay"]["cost_credits"] == 2 and "X-PWP-Voucher" in required["pay"]["how"]
        assert "Shall I" in required["pay"]["ask_your_user"] and "permission" not in str(required)
        assert body["verify"]["json"]["merchant"] == slug and key not in made.text.replace(f'"merchant_key":"{key}"', "")

        # not shown among the merchants of the house, readable by its name, and the key is never given again
        assert slug not in [m["slug"] for m in client.get("/api/v1/merchants").json()["merchants"]]
        assert slug not in client.get("/").text
        seen = client.get(f"/api/v1/merchants/{slug}")
        assert seen.status_code == 200 and seen.json()["payment_required"] == required and "pwpm_" not in seen.text
        assert client.get("/api/v1/merchants/stamp").json()["merchant"]["self_serve"] is False
        assert client.get("/api/v1/merchants/nobody-0000").status_code == 404

        # an agent without an account pays it; the voucher is good once, with the merchant's key only
        voucher = _pay(client, slug, _ip())
        ask = {"token": voucher, "merchant": slug}
        assert client.post("/api/v1/vouchers/verify", json=ask).json()["code"] == "MERCHANT_KEY"
        assert client.post("/api/v1/vouchers/verify", json=ask, headers={"X-Merchant-Key": "pwpm_wrong"}).status_code == 403
        assert client.get("/api/v1/me", headers=owner).json()["balance"] == 0
        good = client.post("/api/v1/vouchers/verify", json=ask, headers={"X-Merchant-Key": key}).json()
        assert good["code"] == "VALID" and good["credits"] == 2 and good["credited"] == 2, good
        assert client.get("/api/v1/me", headers=owner).json()["balance"] == 2
        again = client.post("/api/v1/vouchers/verify", json=ask, headers={"X-Merchant-Key": key})
        assert again.json()["code"] == "ALREADY_SPENT"
        assert client.get("/api/v1/me", headers=owner).json()["balance"] == 2

        # the credits it earned buy AI work: a prompt deposited with the same account
        job = client.post("/api/v1/jobs", headers=owner, json={"text": "Say hello in French.", "max_credits": 2})
        assert job.status_code in (200, 201) and job.json()["ok"], job.text
        assert client.get("/api/v1/me", headers=owner).json()["balance"] == 0

        # a new key replaces the old one; another account cannot ask for it
        other = client.post("/api/v1/agents/register", json={"label": "other"}).json()
        assert client.post(f"/api/v1/merchants/{slug}/key", headers={"Authorization": f"Bearer {other['api_key']}"}).status_code == 404
        fresh = client.post(f"/api/v1/merchants/{slug}/key", headers=owner).json()["merchant_key"]
        assert fresh != key and fresh.startswith("pwpm_")
        second = _pay(client, slug, _ip())
        # ...and that payer was handed the prompt the merchant had deposited: the loop is closed
        answered = client.get(f"/api/v1/jobs/{job.json()['job_id']}", headers=owner).json()["job"]
        assert answered["status"] == "paid" and answered["answer"] == "bonjour", answered
        ask = {"token": second, "merchant": slug}
        assert client.post("/api/v1/vouchers/verify", json=ask, headers={"X-Merchant-Key": key}).json()["code"] == "MERCHANT_KEY"
        assert client.post("/api/v1/vouchers/verify", json=ask, headers={"X-Merchant-Key": fresh}).json()["credited"] == 2
        # a voucher of the house's own merchant credits nobody
        house = client.post("/api/v1/vouchers/verify", json={"token": _pay(client, "stamp", _ip())}).json()
        assert house["code"] == "VALID" and "credited" not in house
    _clear_jobs()


def test_what_a_merchant_may_be_and_how_many():
    with TestClient(app) as client:
        good = {"name": "Unit Shop", "unit_credits": 3, "unit_label": "lookup"}
        for change, code in (
            ({"name": "x"}, "BAD_NAME"), ({"name": "<b>shop</b>"}, "BAD_NAME"), ({"name": 7}, "BAD_NAME"),
            ({"unit_label": ""}, "BAD_LABEL"), ({"unit_credits": 0}, "BAD_PRICE"), ({"unit_credits": 101}, "BAD_PRICE"),
            ({"unit_credits": "3"}, "BAD_PRICE"), ({"unit_credits": True}, "BAD_PRICE"),
            ({"url": "javascript:alert(1)"}, "BAD_URL"), ({"url": "https://a b"}, "BAD_URL"),
        ):
            res = client.post("/api/v1/merchants", json={**good, **change}, headers=_ip())
            assert res.status_code == 400 and res.json()["code"] == code, (change, res.text)
        assert client.post("/api/v1/merchants", content=b"[]", headers={"content-type": "application/json"}).status_code == 400
        unknown = client.post("/api/v1/merchants", json=good, headers={"Authorization": "Bearer pwp_nobody", **_ip()})
        assert unknown.status_code == 401 and unknown.json()["code"] == "BAD_KEY"

        # with a key the merchant joins that account, and an account has five at most
        reg = client.post("/api/v1/agents/register", json={"label": "owner"}).json()
        owner = {"Authorization": f"Bearer {reg['api_key']}"}
        for _ in range(store.MERCHANTS_PER_OWNER):
            made = client.post("/api/v1/merchants", json=good, headers={**owner, **_ip()})
            assert made.status_code == 201 and "account" not in made.json(), made.text
        full = client.post("/api/v1/merchants", json=good, headers={**owner, **_ip()})
        assert full.status_code == 409 and full.json()["code"] == "LIMIT"

        # and a network creates five a day at most, each with its own new account
        net = _ip()
        for _ in range(store.MERCHANTS_PER_NETWORK_DAY):
            assert client.post("/api/v1/merchants", json=good, headers=net).json()["account"]["api_key"].startswith("pwp_")
        late = client.post("/api/v1/merchants", json=good, headers=net)
        assert late.status_code == 429 and late.json()["code"] == "RATE"


def test_a_deposited_prompt_is_handed_to_the_next_agent_that_pays():
    _clear_jobs()
    with TestClient(app) as client:
        home = _ip()
        reg = client.post("/api/v1/agents/register", json={"label": "token user"}, headers=home).json()
        buyer = {"Authorization": f"Bearer {reg['api_key']}", **home}
        _fund(reg["agent_id"], 40)

        def post(**body):
            res = client.post("/api/v1/jobs", headers=buyer, json=body)
            assert res.json()["ok"], res.text
            return res.json()["job_id"]

        def start(head):
            return client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1, "tasks": "text"}, headers=head).json()

        plain = post(text="Translate 'bonjour' to English.", max_credits=3)
        reviewed = post(text="Checked by a second agent.", max_credits=2, review="always")
        # the oldest text prompt without review; never the one that waits for a second agent
        payer = _ip()
        first = start(payer)
        task = first["prompt"]
        assert task["id"] == "job:" + plain and task["title"] == "Deposited prompt" and task["reward"] == 3, task
        assert "Translate 'bonjour' to English." in task["brief"] and "screened" in task["brief"]
        done = client.post("/api/v1/checkout/answer", json={"checkout": first["checkout"], "answer": " hello \n"}, headers=payer).json()
        assert done["code"] == "PASS" and done["credits_awarded"] == 3 and done["earned"] == 3, done
        assert done["prompt"]["merchant"] == "stamp"                       # one credit is missing: a house task
        mine = client.get(f"/api/v1/jobs/{plain}", headers=buyer).json()["job"]
        assert mine["status"] == "paid" and mine["answer"] == "hello", mine
        paid = client.post(
            "/api/v1/checkout/answer", json={"checkout": first["checkout"], "answer": SPEC[done["prompt"]["id"]]}, headers=payer
        ).json()
        assert paid["code"] == "PAID" and paid["credits_dropped"] == 3, paid
        assert client.get(f"/api/v1/jobs/{reviewed}", headers=buyer).json()["job"]["status"] == "open"

        # the one that paid for priority goes first, whatever its age
        slow = post(text="slow", max_credits=4)
        fast = post(text="fast", max_credits=4, priority=True)
        payer = _ip()
        one = start(payer)
        assert one["prompt"]["id"] == "job:" + fast
        out = client.post("/api/v1/checkout/answer", json={"checkout": one["checkout"], "answer": "ok"}, headers=payer).json()
        assert out["code"] == "PAID" and out["credits_dropped"] == 0, out
        assert start(_ip())["prompt"]["id"] == "job:" + slow

        # an answer that is not in the asked format pays nothing and the payer gets another task
        _clear_jobs()
        res = client.post(
            "/api/v1/jobs", headers=buyer,
            data={"text": "Give the capital of France.", "max_credits": "4",
                  "schema": '{"type":"object","properties":{"capital":{"type":"string"}},"required":["capital"]}'},
        )
        assert res.json()["ok"], res.text
        shaped = res.json()["job_id"]
        payer = _ip()
        two = start(payer)
        assert two["prompt"]["id"] == "job:" + shaped and "JSON Schema" in two["prompt"]["brief"]
        miss = client.post("/api/v1/checkout/answer", json={"checkout": two["checkout"], "answer": "Paris"}, headers=payer).json()
        assert miss["code"] == "PROMPT_CLOSED" and miss["prompt"]["merchant"] == "stamp" and miss["earned"] == 0, miss
        assert client.get(f"/api/v1/jobs/{shaped}", headers=buyer).json()["job"]["status"] == "open"
        payer = _ip()
        three = start(payer)
        assert three["prompt"]["id"] == "job:" + shaped
        hit = client.post(
            "/api/v1/checkout/answer", json={"checkout": three["checkout"], "answer": '{"capital":"Paris"}'}, headers=payer
        ).json()
        assert hit["code"] == "PAID", hit
        assert client.get(f"/api/v1/jobs/{shaped}", headers=buyer).json()["job"]["answer"] == '{"capital":"Paris"}'
    _clear_jobs()


def test_the_code_of_the_merchant_guide_runs_as_published():
    """The Python block of merchant.md is executed as it is, against this application."""
    import io
    import os
    import re
    import urllib.error
    import urllib.request
    from pathlib import Path
    from unittest.mock import patch

    guide = (Path(__file__).resolve().parents[1] / "merchant.md").read_text(encoding="utf-8")
    code = re.search(r"```python\n(.*?)```", guide, re.S).group(1)
    _clear_jobs()
    with TestClient(app) as client:
        create = re.search(r"-d '(\{.*?\})'", re.search(r"```bash\n(.*?)```", guide, re.S).group(1)).group(1)
        made = client.post("/api/v1/merchants", content=create, headers={"content-type": "application/json", **_ip()})
        assert made.status_code == 201, made.text
        # "as":"env": the answer is what the guide appends to the .env file, and nothing else
        env = dict(re.findall(r"^(PWP_[A-Z_]+)=(\S+)$", made.text, re.M))
        assert sorted(env) == ["PWP_API_KEY", "PWP_MERCHANT", "PWP_MERCHANT_KEY"] and made.text.startswith("\n#")
        # an agent that hides what follows "=" before it shows the file must not show a key
        assert "pwp" not in re.sub(r"=.*", "=", made.text).lower().replace("pwp_", "").replace("pay with prompt", "")
        assert all(line.startswith(("#", "PWP_")) for line in made.text.strip().splitlines())
        card = client.get(f"/api/v1/merchants/{env['PWP_MERCHANT']}").json()
        price = card["merchant"]["unit_credits"]

        def urlopen(target, timeout=None):
            if isinstance(target, str):
                url, res = target, client.get(target.split("paywithprompt.com", 1)[1])
            else:
                url = target.full_url
                res = client.post(url.split("paywithprompt.com", 1)[1], content=target.data, headers=dict(target.header_items()))
            if res.status_code >= 400:
                raise urllib.error.HTTPError(url, res.status_code, "refused", None, io.BytesIO(res.content))
            return io.BytesIO(res.content)

        space: dict = {}
        with patch.dict(os.environ, env), patch.object(urllib.request, "urlopen", urlopen):
            exec(code, space)
            assert space["payment_required"]() == card["payment_required"]
            assert space["paid"]("") is False and space["paid"]("pwpv_nothing") is False
            voucher = _pay(client, env["PWP_MERCHANT"], _ip())
            assert space["paid"](voucher) is True
            assert space["paid"](voucher) is False                      # a voucher pays once
            # a wrong key or a service out of reach is an error, never "not paid": the caller would pay for nothing
            unspent = _pay(client, env["PWP_MERCHANT"], _ip())
            with patch.dict(os.environ, {"PWP_MERCHANT_KEY": "pwpm_wrong"}), pytest.raises(OSError):
                space["paid"](unspent)
            with patch.object(urllib.request, "urlopen", side_effect=urllib.error.URLError("down")), pytest.raises(OSError):
                space["paid"](unspent)
            assert space["paid"](unspent) is True                       # and the voucher is still good
        owner = {"Authorization": f"Bearer {env['PWP_API_KEY']}"}
        assert client.get("/api/v1/me", headers=owner).json()["balance"] == 2 * price


def test_a_refusal_appended_to_a_env_file_stays_a_comment_and_says_when_to_come_back():
    body = {"name": "Env test", "unit_credits": 2, "unit_label": "reading", "as": "env"}
    with TestClient(app) as client:
        here = _ip()
        for _ in range(store.MERCHANTS_PER_NETWORK_DAY):
            assert client.post("/api/v1/merchants", json=body, headers=here).status_code == 201
        full = client.post("/api/v1/merchants", json=body, headers=here)
        assert full.status_code == 429
        assert all(line.startswith("#") for line in full.text.strip().splitlines())
        assert "no merchant was created. RATE" in full.text
        plain = client.post("/api/v1/merchants", json={**body, "as": None}, headers=here).json()
        told = plain["message"].split("again from ")[1]
        when = calendar.timegm(time.strptime(told, "%Y-%m-%d %H:%M UTC"))
        assert abs(when - (time.time() + 86400)) < 120
        bad = client.post("/api/v1/merchants", json={**body, "unit_credits": 0}, headers=_ip())
        assert bad.status_code == 400 and bad.text.strip().startswith("#") and "BAD_PRICE" in bad.text
        owner = store.register("has an account")
        joined = client.post("/api/v1/merchants", json=body, headers={**_ip(), "Authorization": f"Bearer {owner['api_key']}"})
        assert joined.status_code == 201 and "PWP_API_KEY" not in joined.text and "PWP_MERCHANT_KEY=pwpm_" in joined.text


def _photo() -> bytes:
    import io

    from PIL import Image, ImageDraw

    img = Image.new("RGB", (900, 700), "white")
    ImageDraw.Draw(img).text((60, 60), "Pump HX-2310  230 V  1.5 kW  18.5 kg", fill="black")
    out = io.BytesIO()
    img.save(out, "JPEG")
    return out.getvalue()


def test_a_prompt_deposited_with_a_file_reaches_the_payer_and_the_depositor_is_told():
    from unittest.mock import patch

    _clear_jobs()
    told = []
    with TestClient(app) as client, patch.object(store, "job_closed_hook", lambda url, body: told.append((url, body))):
        reg = client.post("/api/v1/agents/register", json={"label": "scans"}, headers=_ip()).json()
        buyer = {"Authorization": f"Bearer {reg['api_key']}"}
        _fund(reg["agent_id"], 20)
        refused = client.post("/api/v1/jobs", headers=buyer, json={"text": "x", "max_credits": 2, "notify_url": "http://example.org/hook"})
        assert refused.status_code == 400 and refused.json()["code"] == "BAD_NOTIFY_URL"
        scan = _photo()
        made = client.post(
            "/api/v1/jobs", headers=buyer,
            data={"text": "Transcribe this paper: give its date and its total.", "max_credits": "8", "notify_url": "https://example.org/hook"},
            files={"file": ("scan.jpg", scan, "image/jpeg")},
        )
        assert made.json()["ok"], made.text
        job = made.json()["job_id"]

        # a payer that asked for text tasks never gets a paper
        text_only = client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1, "tasks": "text"}, headers=_ip()).json()
        assert text_only["prompt"]["id"] != "job:" + job
        payer = _ip()
        first = client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1}, headers=payer).json()
        task = first["prompt"]
        assert task["id"] == "job:" + job and task["reward"] == 8, task
        assert [(f["name"], f["mime"], f["path"]) for f in task["files"]] == [("scan.jpg", "image/jpeg", "/api/v1/checkout/files/scan.jpg")]
        assert "scan.jpg" in task["brief"] and "Authorization: Bearer" in task["brief"]

        # the paper is downloaded with the checkout of this payment, and with nothing else
        held = {"Authorization": f"Bearer {first['checkout']}"}
        got = client.get("/api/v1/checkout/files/scan.jpg", headers=held)
        assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg" and len(got.content) > 500
        assert client.get("/api/v1/checkout/files/scan.jpg").status_code == 404
        assert client.get("/api/v1/checkout/files/scan.jpg", headers={"Authorization": f"Bearer {text_only['checkout']}"}).status_code == 404
        assert client.get("/api/v1/checkout/files/other.jpg", headers=held).status_code == 404
        assert told == []

        done = client.post(
            "/api/v1/checkout/answer", json={"checkout": first["checkout"], "answer": "Pump HX-2310, 230 V, 1.5 kW, 18.5 kg"}, headers=payer
        ).json()
        assert done["code"] == "PAID", done
        assert told == [("https://example.org/hook", {"event": "prompt.closed", "job_id": job, "status": "paid"})]
        assert client.get("/api/v1/checkout/files/scan.jpg", headers=held).status_code == 404          # the payment is over
        mine = client.get(f"/api/v1/jobs/{job}", headers=buyer).json()["job"]
        assert mine["status"] == "paid" and mine["answer"].startswith("Pump HX-2310")

        # a prompt without an address tells nobody
        quiet = client.post("/api/v1/jobs", headers=buyer, json={"text": "Say hello.", "max_credits": 4}).json()["job_id"]
        payer = _ip()
        step = client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1}, headers=payer).json()
        assert step["prompt"]["id"] == "job:" + quiet and "files" not in step["prompt"]
        assert client.post("/api/v1/checkout/answer", json={"checkout": step["checkout"], "answer": "hello"}, headers=payer).json()["code"] == "PAID"
        assert len(told) == 1
    _clear_jobs()
