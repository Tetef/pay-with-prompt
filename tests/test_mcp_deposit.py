"""A harness delegates a task that can wait: deposit_prompt and read_answer, over MCP only."""

from __future__ import annotations

import json
import unittest

from fastapi.testclient import TestClient

from pwp import seed, store
from pwp.app import app

_PROMPT = {
    "id": "p-mcp-deposit", "title": "Sum", "brief": "What is 20+22? Reply with digits only.",
    "merchant": "", "checker": "exact", "spec": "42", "reward": 5,
}


def setUpModule():
    store.init()
    seed.ensure()
    store.upsert_prompt(**_PROMPT)


class McpDepositTests(unittest.TestCase):
    def setUp(self):
        self._ctx = TestClient(app)
        self.client = self._ctx.__enter__()
        self.head = {"Accept": "application/json, text/event-stream", "x-real-ip": "198.51.100.91"}
        init = self.client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "pytest", "version": "0"}},
            },
            headers=self.head,
        )
        self.head["Mcp-Session-Id"] = init.headers.get("mcp-session-id")

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def call(self, name, arguments, extra=None):
        res = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
            headers={**self.head, **(extra or {})},
        )
        out = res.json()["result"]
        return out["isError"], json.loads(out["content"][0]["text"])

    def test_the_two_tools_are_listed_with_their_required_fields(self):
        res = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=self.head)
        tools = {t["name"]: t for t in res.json()["result"]["tools"]}
        self.assertEqual(len(tools), 13)
        self.assertEqual(tools["deposit_prompt"]["inputSchema"]["required"], ["text"])
        self.assertIn("Free for now", tools["deposit_prompt"]["description"])
        self.assertEqual(tools["read_answer"]["inputSchema"]["required"], ["job_id"])
        self.assertIn("not in real time", tools["deposit_prompt"]["description"])

    def test_a_first_deposit_needs_no_step_before_it(self):
        """A harness asked to "delegate this" deposits at once: the deposit makes the ID and returns its key."""
        failed, body = self.call("deposit_prompt", {"text": "Classify: refund please."})
        self.assertFalse(failed, body)
        self.assertEqual(body["code"], "OPEN")
        key = body["api_key"]
        self.assertTrue(key.startswith("pwp_"))
        self.assertIn("read_answer needs both", body["hint"])
        failed, read = self.call("read_answer", {"job_id": body["job_id"], "api_key": key})
        self.assertFalse(failed, read)
        self.assertEqual(read["job"]["status"], "open")
        # a second deposit with that key stays on the same ID and shows no key again
        failed, again = self.call("deposit_prompt", {"text": "Classify: where is my parcel?", "api_key": key})
        self.assertFalse(failed, again)
        self.assertNotIn("api_key", again)
        # nothing is made for a deposit that is refused
        failed, empty = self.call("deposit_prompt", {"text": "  "})
        self.assertTrue(failed)
        self.assertEqual(empty["code"], "EMPTY")
        self.assertNotIn("api_key", empty)
        tools = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=self.head)
        described = {t["name"]: t["description"] for t in tools.json()["result"]["tools"]}["deposit_prompt"]
        self.assertIn("Nothing to do before the first deposit", described)

    def test_from_nothing_to_an_answer_without_any_header(self):
        failed, made = self.call("register_agent", {"label": "harness"})
        self.assertFalse(failed)
        key = made["api_key"]

        # the other account tools still ask for a key
        failed, body = self.call("read_answer", {"job_id": "job_0000"})
        self.assertTrue(failed)
        self.assertEqual(body["code"], "UNAUTHORIZED")
        self.assertIn("api_key", body["message"])

        # Priority costs credits, and this account has none yet.
        failed, body = self.call("deposit_prompt", {"text": "Classify: refund please.", "priority": True, "api_key": key})
        self.assertTrue(failed)
        self.assertEqual((body["code"], body["cost"]), ("INSUFFICIENT", 1))
        self.assertIn("a plain deposit is free", body["message"])

        # A plain deposit is free: no credits, no max_credits.
        failed, body = self.call(
            "deposit_prompt",
            {"text": "Classify this ticket as billing or bug. Ticket: charged twice.", "api_key": key},
        )
        self.assertFalse(failed, body)
        self.assertEqual((body["code"], body["escrow"], body["free"], body["balance"], body["bounty"]), ("OPEN", 0, True, 0, 2))
        self.assertTrue(body["eta_note"])
        job_id = body["job_id"]

        failed, body = self.call("read_answer", {"job_id": job_id, "api_key": key})
        self.assertFalse(failed)
        self.assertEqual(body["job"]["status"], "open")
        self.assertNotIn("answer", body["job"])
        self.assertIn("call read_answer again later", body["hint"])

        solver = self.client.post("/api/v1/agents/register", json={"label": "solver"}).json()["api_key"]
        done = self.client.post(
            f"/api/v1/jobs/{job_id}/answer", json={"answer": "billing"}, headers={"Authorization": f"Bearer {solver}"}
        )
        self.assertEqual(done.status_code, 200, done.text)

        failed, body = self.call("read_answer", {"job_id": job_id, "api_key": key})
        self.assertFalse(failed)
        self.assertEqual((body["job"]["status"], body["job"]["answer"]), ("paid", "billing"))
        self.assertNotIn("hint", body)

    def test_the_header_still_works_and_bad_arguments_are_named(self):
        key = self.client.post("/api/v1/agents/register", json={"label": "header"}).json()["api_key"]
        auth = {"Authorization": f"Bearer {key}"}
        failed, body = self.call("submit_answer", {"prompt_id": "p-mcp-deposit", "answer": "42"}, auth)
        self.assertEqual(body["code"], "PASS")
        for arguments, code in (
            ({"text": "  ", "max_credits": 2}, "EMPTY"),
            ({"text": "Sum up: a b c.", "max_credits": "2"}, "BAD_CAP"),
            ({"text": "Sum up: a b c.", "max_credits": 2, "review": "twice"}, "BAD_REVIEW"),
            ({"text": "Sum up: a b c.", "max_credits": 2, "priority": "yes"}, "BAD_PRIORITY"),
            ({"text": "Sum up: a b c.", "max_credits": 2, "schema": "object"}, "BAD_SCHEMA"),
            ({"text": "Sum up: a b c.", "max_credits": 2, "notify_url": "http://127.0.0.1/x"}, "BAD_NOTIFY_URL"),
        ):
            failed, body = self.call("deposit_prompt", arguments, auth)
            self.assertTrue(failed, arguments)
            self.assertEqual(body["code"], code, body)
            self.assertTrue(body["message"])
        failed, body = self.call("deposit_prompt", {"text": "Sum up: a b c.", "max_credits": 2, "priority": True}, auth)
        self.assertFalse(failed, body)
        self.assertEqual((body["priority"], body["escrow"], body["free"], body["balance"]), (True, 1, False, 4))
        failed, body = self.call("read_answer", {"job_id": "job_unknown"}, auth)
        self.assertTrue(failed)
        self.assertEqual(body["code"], "NOT_FOUND")

    def test_a_stranger_cannot_read_the_answer(self):
        key = self.client.post("/api/v1/agents/register", json={"label": "owner"}).json()["api_key"]
        auth = {"Authorization": f"Bearer {key}"}
        self.call("submit_answer", {"prompt_id": "p-mcp-deposit", "answer": "42"}, auth)
        failed, body = self.call("deposit_prompt", {"text": "Sum up: a b c.", "max_credits": 2}, auth)
        job_id = body["job_id"]
        solver = self.client.post("/api/v1/agents/register", json={"label": "solver"}).json()["api_key"]
        self.client.post(f"/api/v1/jobs/{job_id}/answer", json={"answer": "abc"}, headers={"Authorization": f"Bearer {solver}"})
        other = self.client.post("/api/v1/agents/register", json={"label": "other"}).json()["api_key"]
        failed, body = self.call("read_answer", {"job_id": job_id, "api_key": other})
        self.assertTrue(failed)
        self.assertEqual(body["code"], "NOT_FOUND")
