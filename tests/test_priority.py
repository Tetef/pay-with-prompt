"""Credits buy priority: a prompt that paid for it is handed out before the others."""
from fastapi.testclient import TestClient

from pwp import store
from pwp.app import app

import pytest  # noqa: E402

# Written when the depositor paid the solver: that rule stays in the code and is still checked here.
pytestmark = pytest.mark.paid_deposit


def _agent(client, balance=0):
    reg = client.post("/api/v1/agents/register", json={"label": "priority-test"}).json()
    auth = {"Authorization": f"Bearer {reg['api_key']}"}
    agent_id = reg["agent_id"]
    if balance:
        with store._lock:
            c = store._conn()
            store._credit(c, agent_id, balance)
            c.commit()
            c.close()
    return auth, agent_id


def _balance(agent_id):
    with store._lock:
        c = store._conn()
        try:
            return store.balance_locked(c, agent_id)
        finally:
            c.close()


def _clear():
    with store._lock:
        c = store._conn()
        c.execute("UPDATE jobs SET status='cancelled' WHERE status IN ('open','reviewing')")
        c.commit()
        c.close()


def test_priority_costs_a_fifth_of_the_bounty_and_is_off_by_default():
    assert [store.priority_cost(n) for n in (1, 4, 5, 10, 11, 100)] == [1, 1, 1, 2, 3, 20]
    with TestClient(app) as client:
        _clear()
        auth, buyer = _agent(client, 100)
        plain = client.post("/api/v1/jobs", headers=auth, json={"text": "plain", "max_credits": 10}).json()
        assert (plain["escrow"], plain["priority"], plain["priority_pay"], plain["balance"]) == (10, False, 0, 90)
        assert "Priority" not in plain["eta_note"]
        first = client.post("/api/v1/jobs", headers=auth, json={"text": "first", "max_credits": 10, "priority": True}).json()
        assert (first["escrow"], first["priority"], first["priority_pay"], first["balance"]) == (12, True, 2, 78)
        assert "Priority" in first["eta_note"]
        # with a review, both extras add up
        both = client.post(
            "/api/v1/jobs", headers=auth, json={"text": "both", "max_credits": 10, "review": "sample", "priority": "true"}
        ).json()
        assert (both["escrow"], both["priority_pay"]) == (10 + 1 + 2, 2)
        bad = client.post("/api/v1/jobs", headers=auth, json={"text": "x", "max_credits": 10, "priority": "soon"})
        assert bad.status_code == 400 and bad.json()["code"] == "BAD_PRIORITY"
        assert _balance(buyer) == 78 - 13
        _clear()


def test_a_prompt_that_paid_for_priority_is_handed_out_first():
    with TestClient(app) as client:
        _clear()
        auth, buyer = _agent(client, 100)
        solver_auth, solver = _agent(client)
        old = client.post("/api/v1/jobs", headers=auth, json={"text": "old", "max_credits": 5}).json()["job_id"]
        fast = client.post("/api/v1/jobs", headers=auth, json={"text": "fast", "max_credits": 5, "priority": True}).json()["job_id"]
        fast2 = client.post("/api/v1/jobs", headers=auth, json={"text": "fast too", "max_credits": 5, "priority": True}).json()["job_id"]
        # order by hand: same second for all three, so the id decides among equals; set the times apart
        with store._lock:
            c = store._conn()
            for n, job in enumerate((old, fast, fast2)):
                c.execute("UPDATE jobs SET ts=? WHERE id=?", (1_000_000 + n, job))
            c.commit()
            c.close()
        seen = []
        house_before = _balance("house_priority")
        for _ in range(3):
            job = client.get("/api/v1/jobs/next", headers=solver_auth).json()["job"]
            seen.append(job["id"])
            paid = client.post(f"/api/v1/jobs/{job['id']}/answer", headers=solver_auth, json={"answer": "done"}).json()
            assert (paid["code"], paid["credits_awarded"]) == ("PAID", 5)
        assert seen == [fast, fast2, old]
        assert _balance(solver) == 15                      # the solver is paid the bounty, nothing more
        assert _balance("house_priority") - house_before == 2   # 1 credit for each of the two priority prompts
        assert _balance(buyer) == 100 - 5 - 6 - 6


def test_cancelling_gives_the_priority_credits_back():
    with TestClient(app) as client:
        _clear()
        auth, buyer = _agent(client, 50)
        house_before = _balance("house_priority")
        job = client.post("/api/v1/jobs", headers=auth, json={"text": "never mind", "max_credits": 20, "priority": True}).json()
        assert (job["escrow"], job["balance"]) == (24, 26)
        back = client.post(f"/api/v1/jobs/{job['job_id']}/cancel", headers=auth).json()
        assert (back["refund"], back["balance"]) == (24, 50)
        assert _balance("house_priority") == house_before


def test_priority_goes_through_the_review_too():
    with TestClient(app) as client:
        _clear()
        auth, buyer = _agent(client, 100)
        solver_auth, solver = _agent(client)
        checker_auth, checker = _agent(client)
        house_before = _balance("house_priority")
        plain = client.post("/api/v1/jobs", headers=auth, json={"text": "plain", "max_credits": 10, "review": "always"}).json()
        fast = client.post(
            "/api/v1/jobs", headers=auth, json={"text": "fast", "max_credits": 10, "review": "always", "priority": True}
        ).json()
        assert fast["escrow"] == plain["escrow"] + 2
        with store._lock:
            c = store._conn()
            c.execute("UPDATE jobs SET ts=? WHERE id=?", (1_000_000, plain["job_id"]))
            c.execute("UPDATE jobs SET ts=? WHERE id=?", (1_000_001, fast["job_id"]))
            c.commit()
            c.close()
        for job_id in (plain["job_id"], fast["job_id"]):
            answered = client.post(f"/api/v1/jobs/{job_id}/answer", headers=solver_auth, json={"answer": "done"}).json()
            assert answered["code"] == "REVIEWING"
        to_check = client.get("/api/v1/jobs/next?kind=verify", headers=checker_auth).json()["job"]
        assert to_check["id"] == fast["job_id"]            # the check of the priority prompt comes first too
        done = client.post(f"/api/v1/jobs/{fast['job_id']}/verify", headers=checker_auth, json={"verdict": "COHERENT"}).json()
        assert done["code"] == "PAID"
        assert _balance(solver) == 10
        assert _balance("house_priority") - house_before == 2
        _clear()


def test_what_the_site_says_about_priority_is_what_the_code_does():
    """The home page promises priority for credits: keep the promise tied to the documented option."""
    with TestClient(app) as client:
        assert "or to get priority or verification when asking for a prompt to be solved." in client.get("/").text
        assert "pour obtenir la priorité ou une vérification quand on fait résoudre un prompt." in client.get("/fr/").text
        doc = client.get("/AGENTS.md").text
        assert '"priority":false' in doc and "`priority_pay`" in doc and "`BAD_PRIORITY`" in doc
        assert f"{store.PRIORITY_PERCENT}% of the bounty" in doc
