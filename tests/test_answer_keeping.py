"""The answer to a deposited prompt is kept until its depositor retrieves it, then erased within 24 hours."""
import time

import pytest
from fastapi.testclient import TestClient

from pwp import store
from pwp.app import app

_net = iter(range(1, 250))


@pytest.fixture(autouse=True, scope="module")
def _no_empty_upload_folders():
    """Depositing a prompt makes its folder; another test file expects the folder of uploads to be empty."""
    yield
    uploads = store.data_root() / "uploads"
    if uploads.exists():
        for folder in uploads.iterdir():
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()


def _ip():
    return {"x-real-ip": f"203.0.113.{next(_net)}"}


def _clear_jobs():
    with store._lock:
        c = store._conn()
        c.execute("UPDATE jobs SET status='cancelled' WHERE status IN ('open','reviewing')")
        c.commit()
        c.close()


def _agent(client, label, credits=0):
    reg = client.post("/api/v1/agents/register", json={"label": label}, headers=_ip()).json()
    if credits:
        with store._lock:
            c = store._conn()
            store._credit(c, reg["agent_id"], credits)
            c.commit()
            c.close()
    return reg["agent_id"], {"Authorization": f"Bearer {reg['api_key']}"}


def _row(job_id):
    with store._lock:
        c = store._conn()
        row = c.execute("SELECT status, answer, answer_read_at, text FROM jobs WHERE id=?", (job_id,)).fetchone()
        c.close()
    return dict(row)


def _paid_job(client, buyer, text="Say hello in French.", answer="Bonjour"):
    """A deposited prompt answered by a payer without an account."""
    _clear_jobs()
    made = client.post("/api/v1/jobs", headers=buyer, json={"text": text, "max_credits": 4}).json()
    assert made["ok"], made
    head = _ip()
    co = client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1}, headers=head).json()
    assert co["prompt"]["id"] == "job:" + made["job_id"], co
    done = client.post("/api/v1/checkout/answer", json={"checkout": co["checkout"], "answer": answer}, headers=head).json()
    assert done["code"] == "PAID", done
    return made["job_id"]


def test_first_reading_by_the_depositor_is_marked_and_the_answer_is_erased_a_day_later():
    with TestClient(app) as client:
        _, buyer = _agent(client, "keeper", 20)
        job = _paid_job(client, buyer)
        assert _row(job)["answer_read_at"] is None
        assert store.purge_read_answers(now=int(time.time()) + 10 * 86400) == 0      # never read: kept
        assert _row(job)["answer"] == "Bonjour"

        first = client.get(f"/api/v1/jobs/{job}", headers=buyer).json()["job"]
        assert first["status"] == "paid" and first["answer"] == "Bonjour"
        marked = _row(job)["answer_read_at"]
        assert marked is not None
        client.get(f"/api/v1/jobs/{job}", headers=buyer)
        assert _row(job)["answer_read_at"] == marked                                  # the first reading counts

        assert store.purge_read_answers(now=marked + 23 * 3600) == 0                  # not before 24 hours
        assert _row(job)["answer"] == "Bonjour"
        assert store.purge_read_answers(now=marked + 24 * 3600 + 1) == 1
        gone = _row(job)
        assert gone["answer"] is None and gone["status"] == "paid" and gone["text"] == "Say hello in French."
        again = client.get(f"/api/v1/jobs/{job}", headers=buyer).json()["job"]
        assert again["answer"] is None and again["answer_erased"] is True
        assert again["text"] == "Say hello in French."                               # the prompt stays
        assert store.purge_read_answers(now=marked + 30 * 86400) == 0                 # nothing left to erase


def test_a_prompt_never_read_keeps_its_answer_and_the_solver_does_not_start_the_clock():
    with TestClient(app) as client:
        _, buyer = _agent(client, "unread", 20)
        solver_id, solver = _agent(client, "solver")
        _clear_jobs()
        made = client.post("/api/v1/jobs", headers=buyer, json={"text": "Name one colour.", "max_credits": 3}).json()
        nxt = client.get("/api/v1/jobs/next", headers=solver).json()["job"]
        assert nxt["id"] == made["job_id"]
        assert client.post(f"/api/v1/jobs/{made['job_id']}/answer", headers=solver, json={"answer": "Blue"}).json()["code"] == "PAID"
        seen = client.get(f"/api/v1/jobs/{made['job_id']}", headers=solver).json()["job"]
        assert seen["answer"] == "Blue"
        assert _row(made["job_id"])["answer_read_at"] is None                         # the solver's reading is not the depositor's
        assert store.purge_read_answers(now=int(time.time()) + 365 * 86400) == 0
        assert _row(made["job_id"])["answer"] == "Blue"


def test_a_prompt_in_review_is_not_marked():
    with TestClient(app) as client:
        _, buyer = _agent(client, "reviewed", 40)
        _, solver = _agent(client, "solver2")
        _clear_jobs()
        made = client.post("/api/v1/jobs", headers=buyer, json={"text": "Name one fruit.", "max_credits": 3, "review": "always"}).json()
        assert made["ok"], made
        assert client.get("/api/v1/jobs/next?kind=solve", headers=solver).json()["job"]["id"] == made["job_id"]
        client.post(f"/api/v1/jobs/{made['job_id']}/answer", headers=solver, json={"answer": "Apple"})
        row = _row(made["job_id"])
        assert row["status"] == "reviewing"
        client.get(f"/api/v1/jobs/{made['job_id']}", headers=buyer)
        assert _row(made["job_id"])["answer_read_at"] is None
        assert store.purge_read_answers(now=int(time.time()) + 365 * 86400) == 0
        assert _row(made["job_id"])["answer"] == "Apple"
        _clear_jobs()


def test_a_solver_may_decline_the_reward_the_house_pays(monkeypatch):
    """The house solver answers for nothing: no credit, and no daily cap to stop it."""
    monkeypatch.setattr(store, "LIVE_EARN_DAILY_CAP", 1)   # any paid answer would be over the cap
    with TestClient(app) as client:
        net = {"x-real-ip": "198.51.100.231"}   # its own network: other files count registrations per address
        buy = client.post("/api/v1/agents/register", json={"label": "free deposit"}, headers={"x-real-ip": "198.51.100.232"}).json()
        buyer = {"Authorization": f"Bearer {buy['api_key']}"}
        reg = client.post("/api/v1/agents/register", json={"label": "house"}, headers=net).json()
        solver = {"Authorization": f"Bearer {reg['api_key']}", **net}
        _clear_jobs()
        made = client.post("/api/v1/jobs", headers=buyer, json={"text": "Name one planet."}).json()
        assert made["ok"] and made["free"], made
        capped = client.post(f"/api/v1/jobs/{made['job_id']}/answer", headers=solver, json={"answer": "Mars"})
        assert capped.status_code == 429 and capped.json()["code"] == "EARN_CAP"
        done = client.post(f"/api/v1/jobs/{made['job_id']}/answer", headers=solver, json={"answer": "Mars", "unpaid": True}).json()
        assert done["code"] == "PAID" and done["credits_awarded"] == 0 and done["balance"] == 0
        assert _row(made["job_id"])["status"] == "paid" and _row(made["job_id"])["answer"] == "Mars"


def test_a_deposit_is_erased_at_its_depositors_request():
    """Files, text and answer go; the row stays, and nobody can read the file any more."""
    with TestClient(app) as client:
        buy = client.post("/api/v1/agents/register", json={"label": "erase"}, headers={"x-real-ip": "198.51.100.233"}).json()
        buyer = {"Authorization": f"Bearer {buy['api_key']}"}
        sol = client.post("/api/v1/agents/register", json={"label": "erase solver"}, headers={"x-real-ip": "198.51.100.234"}).json()
        solver = {"Authorization": f"Bearer {sol['api_key']}", "x-real-ip": "198.51.100.234"}
        _clear_jobs()
        made = client.post("/api/v1/jobs", headers=buyer, data={"text": "Transcribe this paper."},
                           files={"file": ("paper.txt", b"a paper with a name on it", "text/plain")}).json()
        assert made["ok"], made
        job_id = made["job_id"]
        folder = store.data_root() / "uploads" / job_id
        assert (folder / "paper.txt").is_file()
        assert store.erase_job(job_id) is False                                   # an open deposit is not erased
        done = client.post(f"/api/v1/jobs/{job_id}/answer", headers=solver, json={"answer": "a name", "unpaid": True}).json()
        assert done["code"] == "PAID", done
        assert store.erase_job(job_id) is True
        assert not folder.exists()
        row = _row(job_id)
        assert row["status"] == "paid" and row["answer"] is None and row["text"] == store.ERASED_TEXT
        for auth in (buyer, solver):
            assert client.get(f"/api/v1/jobs/{job_id}/files/paper.txt", headers=auth).status_code == 404
            seen = client.get(f"/api/v1/jobs/{job_id}", headers=auth).json()["job"]
            assert seen["files"] == [] and not seen.get("answer") and "paper" not in seen["text"]
        assert store.erase_job(job_id) is False                                   # nothing left to erase
        assert store.erase_job("job_0000000000000000") is False and store.erase_job("../x") is False


def test_no_house_task_looks_like_somebodys_paper():
    from pwp import faucet

    rows = faucet.build()
    assert len(rows) == 90 and {r["id"] for r in rows}.isdisjoint(faucet.RETIRED_IDS)
    assert sum(r["title"].startswith("Spec sheet extraction") for r in rows) == 25
    for r in rows:
        low = r["brief"].lower()
        for word in ("invoice", "vat number", "my card", "inv-", "@"):
            assert word not in low, (r["id"], word)
