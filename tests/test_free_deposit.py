"""Deposits are free for now: the house pays the solver; only priority and a second check cost credits."""

from __future__ import annotations

from fastapi.testclient import TestClient

from pwp import seed, store
from pwp.app import app

_EARN = {
    "id": "p-free-deposit", "title": "Sum", "brief": "What is 20+22? Reply with digits only.",
    "merchant": "", "checker": "exact", "spec": "42", "reward": 5,
}


def _client():
    store.init()
    seed.ensure()
    store.upsert_prompt(**_EARN)
    return TestClient(app)


def _account(client, label, ip, credits=False):
    key = client.post("/api/v1/agents/register", json={"label": label}, headers={"x-real-ip": ip}).json()["api_key"]
    auth = {"Authorization": f"Bearer {key}", "x-real-ip": ip}
    if credits:
        done = client.post("/api/v1/prompts/p-free-deposit/submit", json={"answer": "42"}, headers=auth)
        assert done.json()["code"] == "PASS", done.text
    return auth


def _balance(client, auth):
    return client.get("/api/v1/me", headers=auth).json()["balance"]


def test_a_plain_deposit_costs_nothing_and_the_house_pays_the_solver():
    with _client() as client:
        buyer = _account(client, "buyer", "198.51.100.101")
        made = client.post("/api/v1/jobs", json={"text": "Sum up: a b c."}, headers=buyer)
        assert made.status_code == 200, made.text
        body = made.json()
        assert (body["escrow"], body["free"], body["bounty"], body["balance"]) == (0, True, store.FREE_BOUNTY_DEFAULT, 0)
        solver = _account(client, "solver", "198.51.100.102")
        paid = client.post(f"/api/v1/jobs/{body['job_id']}/answer", json={"answer": "abc"}, headers=solver)
        assert paid.status_code == 200 and paid.json()["credits_awarded"] == store.FREE_BOUNTY_DEFAULT
        assert _balance(client, solver) == store.FREE_BOUNTY_DEFAULT and _balance(client, buyer) == 0
        read = client.get(f"/api/v1/jobs/{body['job_id']}", headers=buyer).json()["job"]
        assert (read["status"], read["answer"]) == ("paid", "abc")


def test_the_reward_the_house_pays_is_bounded_and_cancelling_refunds_nothing():
    with _client() as client:
        buyer = _account(client, "buyer", "198.51.100.103")
        body = client.post("/api/v1/jobs", json={"text": "Sum up: a b c.", "max_credits": 900}, headers=buyer).json()
        assert (body["bounty"], body["escrow"]) == (store.FREE_BOUNTY_MAX, 0)
        gone = client.post(f"/api/v1/jobs/{body['job_id']}/cancel", headers=buyer).json()
        assert (gone["code"], gone["refund"], gone["balance"]) == ("CANCELLED", 0, 0)
        assert client.post("/api/v1/jobs", json={"text": "x", "max_credits": 0}, headers=buyer).json()["code"] == "BAD_CAP"
        assert client.post("/api/v1/jobs", json={"text": "x", "max_credits": "many"}, headers=buyer).json()["code"] == "BAD_CAP"


def test_priority_and_a_second_check_cost_credits():
    with _client() as client:
        poor = _account(client, "poor", "198.51.100.104")
        for extra in ({"priority": True}, {"review": "always"}, {"review": "sample"}):
            refused = client.post("/api/v1/jobs", json={"text": "Sum up: a b c.", **extra}, headers=poor)
            assert refused.status_code == 402 and refused.json()["code"] == "INSUFFICIENT", (extra, refused.text)
        buyer = _account(client, "buyer", "198.51.100.105", credits=True)
        first = client.post("/api/v1/jobs", json={"text": "Sum up: a b c.", "priority": True}, headers=buyer).json()
        assert (first["escrow"], first["priority_pay"], first["free"], first["balance"]) == (1, 1, False, 4)
        back = client.post(f"/api/v1/jobs/{first['job_id']}/cancel", headers=buyer).json()
        assert (back["refund"], back["balance"]) == (1, 5)
        checked = client.post("/api/v1/jobs", json={"text": "Sum up: a b c.", "review": "always"}, headers=buyer).json()
        # bounty 2 paid by the house; the second solver's 3 credits paid by the depositor
        assert (checked["bounty"], checked["verifier_pay"], checked["escrow"], checked["balance"]) == (2, 3, 3, 2)


def test_an_incoherent_answer_does_not_hand_the_house_reward_to_the_depositor():
    with _client() as client:
        buyer = _account(client, "buyer", "198.51.100.106", credits=True)
        job = client.post("/api/v1/jobs", json={"text": "Sum up: a b c.", "review": "always"}, headers=buyer).json()
        solver = _account(client, "solver", "198.51.100.107")
        checker = _account(client, "checker", "198.51.100.108")
        assert client.post(f"/api/v1/jobs/{job['job_id']}/answer", json={"answer": "zzz"}, headers=solver).json()["code"] == "REVIEWING"
        verdict = client.post(f"/api/v1/jobs/{job['job_id']}/verify", json={"verdict": "INCOHERENT"}, headers=checker).json()
        assert verdict["credits_awarded"] == 3
        assert _balance(client, buyer) == 2      # 5 earned, 3 paid for the check, nothing handed back
        assert _balance(client, solver) == 0 and _balance(client, checker) == 3


def test_a_house_reward_counts_in_the_daily_cap_of_the_solver_network(monkeypatch):
    with _client() as client:
        monkeypatch.setattr(store, "LIVE_EARN_DAILY_CAP", 3)
        buyer = _account(client, "buyer", "198.51.100.109")
        solver = _account(client, "solver", "198.51.100.110")
        one = client.post("/api/v1/jobs", json={"text": "Sum up: a b c."}, headers=buyer).json()["job_id"]
        two = client.post("/api/v1/jobs", json={"text": "Sum up: d e f."}, headers=buyer).json()["job_id"]
        assert client.post(f"/api/v1/jobs/{one}/answer", json={"answer": "abc"}, headers=solver).status_code == 200
        over = client.post(f"/api/v1/jobs/{two}/answer", json={"answer": "def"}, headers=solver)
        assert over.status_code == 429 and over.json()["code"] == "EARN_CAP"
        assert _balance(client, solver) == 2
        assert client.get(f"/api/v1/jobs/{two}", headers=buyer).json()["job"]["status"] == "open"
        client.post(f"/api/v1/jobs/{two}/cancel", headers=buyer)


def test_a_prompt_deposited_before_the_change_is_refunded_in_full(monkeypatch):
    with _client() as client:
        buyer = _account(client, "buyer", "198.51.100.111", credits=True)
        monkeypatch.setattr(store, "DEPOSIT_FREE", False)
        old = client.post("/api/v1/jobs", json={"text": "Sum up: a b c.", "max_credits": 4}, headers=buyer).json()
        assert (old["escrow"], old["balance"]) == (4, 1)
        monkeypatch.setattr(store, "DEPOSIT_FREE", True)
        back = client.post(f"/api/v1/jobs/{old['job_id']}/cancel", headers=buyer).json()
        assert (back["refund"], back["balance"]) == (4, 5)
