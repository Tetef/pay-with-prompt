"""An agent that deposits a prompt gets its answer in one more call: the request waits for it."""

from __future__ import annotations

import json
import threading
import time
import unittest

from fastapi.testclient import TestClient

from pwp import seed, store, waiting
from pwp.app import app


def setUpModule():
    store.init()
    seed.ensure()


class WaitingTests(unittest.TestCase):
    def setUp(self):
        self._ctx = TestClient(app)
        self.client = self._ctx.__enter__()
        self.key = self._account("depositor")
        self.solver = self._account("solver")

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def _account(self, label):
        return {"Authorization": "Bearer " + store.register(label)["api_key"]}

    def _deposit(self):
        res = self.client.post("/api/v1/jobs", json={"text": "Classify: charged twice."}, headers=self.key)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def _solve_in(self, job_id, seconds):
        """The solver answers while the depositor's request is held."""
        agent = store.agent_from_key(self.solver["Authorization"].split()[1])["id"]
        timer = threading.Timer(seconds, store.answer_job, (agent, job_id, "billing"))
        timer.start()
        self.addCleanup(timer.join)

    def _timed(self, call):
        start = time.monotonic()
        out = call()
        return out, time.monotonic() - start

    def _mcp(self, arguments):
        res = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "read_answer", "arguments": arguments}},
            headers={"Accept": "application/json, text/event-stream", **self.key},
        )
        return json.loads(res.json()["result"]["content"][0]["text"])

    def test_the_deposit_says_how_to_wait(self):
        body = self._deposit()
        self.assertEqual(body["read"]["method"], "GET")
        self.assertTrue(body["read"]["url"].endswith(f"/api/v1/jobs/{body['job_id']}?wait=25"))
        self.assertIn("not checked", body["read"]["how"])

    def test_the_request_returns_as_soon_as_the_answer_is_there(self):
        job_id = self._deposit()["job_id"]
        self._solve_in(job_id, 0.5)
        res, took = self._timed(lambda: self.client.get(f"/api/v1/jobs/{job_id}?wait=25", headers=self.key))
        self.assertEqual((res.json()["job"]["status"], res.json()["job"]["answer"]), ("paid", "billing"))
        self.assertLess(took, 6)

    def test_read_answer_waits_too(self):
        job_id = self._deposit()["job_id"]
        self._solve_in(job_id, 0.5)
        body, took = self._timed(lambda: self._mcp({"job_id": job_id, "wait_seconds": 20}))
        self.assertEqual(body["job"]["answer"], "billing")
        self.assertLess(took, 6)

    def test_still_open_after_the_time_asked(self):
        job_id = self._deposit()["job_id"]
        res, took = self._timed(lambda: self.client.get(f"/api/v1/jobs/{job_id}?wait=1", headers=self.key))
        self.assertEqual(res.json()["job"]["status"], "open")
        self.assertGreaterEqual(took, 0.9)
        body, took = self._timed(lambda: self._mcp({"job_id": job_id, "wait_seconds": 1}))
        self.assertEqual(body["job"]["status"], "open")
        self.assertGreaterEqual(took, 0.9)

    def test_nothing_is_held_without_a_reason(self):
        job_id = self._deposit()["job_id"]
        stranger = self._account("stranger")
        for path, head in (
            (f"/api/v1/jobs/{job_id}", self.key),               # did not ask to wait
            (f"/api/v1/jobs/{job_id}?wait=-3", self.key),
            (f"/api/v1/jobs/{job_id}?wait=25", stranger),       # not its prompt
            ("/api/v1/jobs/job_unknown?wait=25", self.key),
        ):
            _, took = self._timed(lambda: self.client.get(path, headers=head))
            self.assertLess(took, 0.8, path)
        self.assertEqual(self.client.get(f"/api/v1/jobs/{job_id}?wait=25").status_code, 401)
        held, waiting._waiters = waiting._waiters, waiting.WAITERS_MAX  # as many requests as the service holds
        try:
            _, took = self._timed(lambda: self.client.get(f"/api/v1/jobs/{job_id}?wait=25", headers=self.key))
        finally:
            waiting._waiters = held
        self.assertLess(took, 0.8)
        self.assertEqual(waiting._waiters, 0)

    def test_the_mcp_address_opened_like_a_page_says_what_it_is(self):
        page = self.client.get("/mcp")
        self.assertEqual(page.status_code, 200)
        self.assertTrue(page.headers["content-type"].startswith("text/plain"))
        for words in ("claude mcp add --transport http", "/mcp", 'section "Token user"', "next session"):
            self.assertIn(words, page.text)
        stream = self.client.get("/mcp", headers={"Accept": "text/event-stream"})
        self.assertTrue(stream.headers["content-type"].startswith("text/event-stream"))


if __name__ == "__main__":
    unittest.main()
