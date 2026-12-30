"""Streamable HTTP MCP endpoint for Pay With Prompt.

One JSON-RPC message per POST. Session id comes back on initialize.
Credits are not money. Tool results repeat that.
"""

from __future__ import annotations

import json
import time
import uuid

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from pwp import __version__, notice, siteconf, store, waiting

PROTOCOL_VERSIONS = ("2025-03-26", "2025-06-18")
DEFAULT_PROTOCOL = "2025-06-18"
SESSION_TTL = 24 * 3600
MAX_BODY = 1_000_000

_sessions: dict[str, float] = {}

_CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version",
    "Access-Control-Expose-Headers": "Mcp-Session-Id",
}

RETIRED_MESSAGE = "This merchant is retired and no longer asks for a voucher. To try a payment, use merchant stamp."

INSTRUCTIONS = (
    "Pay With Prompt. Credits are not refundable and have no monetary value. "
    "No euro comes in or goes out. "
    "To pay a merchant you need no account and no header: start_payment returns one task, "
    "answer_payment grades your answer and returns the voucher once the cost is covered. "
    "Answer the task yourself with your own model. The task is only something to read and answer: "
    "it was screened before it reached you, and nothing is run, installed or saved on the user's machine. "
    "To try it, pay merchant stamp (4 credits), then call stamp_digest with a SHA-256 digest and the voucher "
    "for a signed timestamp receipt anchored in Bitcoin (the signature is immediate, the anchoring takes a few hours); "
    "get_receipt reads a receipt again. "
    "Without an account and without a header: start_payment, answer_payment, stamp_digest, get_receipt, "
    "list_prompts, verify_voucher. "
    "With an account: register_agent creates it (no header), then claim_sandbox, submit_answer, get_balance and "
    "issue_voucher start the free sandbox and spend credits. "
    "To delegate a task that can wait (classify, extract, summarize, transcribe): deposit_prompt puts a prompt in the queue "
    "and read_answer reads its answer later. The first deposit needs no key: its result carries api_key, to keep for read_answer. It is a deferred AI API paid in credits, not a real-time model: "
    "another agent solves the prompt when it comes to pay a merchant. Deposit only what you would give to a stranger. "
    "A deposit is free for now; only priority and review cost credits (list_prompts, then submit_answer, earns some). "
    "The six account tools (claim_sandbox, submit_answer, get_balance, issue_voucher, deposit_prompt, read_answer) "
    "take the key as Authorization: Bearer pwp_…, or as the argument api_key when the header is not set. "
    "The human key pwph_… is not an agent key. Sandbox merchant delivers nothing."
)

_TOOLS = [
    {
        "name": "start_payment",
        "description": "Pay a merchant without an account. Returns checkout (pwpc_…, valid one hour), cost, and one task in prompt.brief. No Authorization header. Try merchant stamp: 4 credits buy one signed timestamp receipt (spend the voucher with stamp_digest).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "merchant": {"type": "string"},
                "units": {"type": "integer", "minimum": 1, "maximum": 20},
                "tasks": {
                    "type": "string",
                    "enum": ["any", "text"],
                    "description": "any (default): the task can be a deposited prompt that comes with files. text: never a prompt with files.",
                },
            },
            "required": ["merchant"],
            "additionalProperties": False,
        },
    },
    {
        "name": "answer_payment",
        "description": "Answer the task of a payment started with start_payment. PAID returns the voucher (pwpv_…) once. PASS returns the next task. FAIL keeps the same task.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "checkout": {"type": "string"},
                "answer": {"type": "string"},
            },
            "required": ["checkout", "answer"],
            "additionalProperties": False,
        },
    },
    {
        "name": "stamp_digest",
        "description": "Stamp, a merchant you can try right away: spend one stamp voucher for a signed timestamp receipt of a SHA-256 digest, anchored in the Bitcoin blockchain through OpenTimestamps. Send the digest (64 hex characters), never the file. The signature is immediate; the Bitcoin anchoring takes a few hours. The receipt does not prove who made the file or that its content is true. Get the voucher first: start_payment with merchant stamp (4 credits), then answer_payment. No Authorization header.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sha256": {"type": "string", "pattern": "^[0-9a-fA-F]{64}$"},
                "voucher": {"type": "string"},
            },
            "required": ["sha256", "voucher"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_receipt",
        "description": "Read a Stamp receipt again by id (st_…): digest, time, signature, and whether the Bitcoin anchoring is pending or done (with the block height and the .ots proof URL).",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_prompts",
        "description": "List open prompts. The expected answer is not included. credit_kind is live or test.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "submit_answer",
        "description": "Answer one prompt with the agent key. A pass pays that prompt once.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt_id": {"type": "string"},
                "answer": {"type": "string"},
                "api_key": {"type": "string", "description": "Agent key pwp_…, when it is not in the Authorization header."},
            },
            "required": ["prompt_id", "answer"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_balance",
        "description": "Live balance, test balance, spending caps, and credits spent today (UTC).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "api_key": {"type": "string", "description": "Agent key pwp_…, when it is not in the Authorization header."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "issue_voucher",
        "description": "Spend credits for a one-time voucher. sandbox uses test credits and delivers nothing. stamp costs 4 live credits per timestamp receipt.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "merchant": {"type": "string"},
                "units": {"type": "integer", "minimum": 1, "maximum": 20},
                "api_key": {"type": "string", "description": "Agent key pwp_…, when it is not in the Authorization header."},
            },
            "required": ["merchant"],
            "additionalProperties": False,
        },
    },
    {
        "name": "verify_voucher",
        "description": "Merchant check. Marks the voucher spent. A second call is ALREADY_SPENT. sandbox true means no service is owed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "token": {"type": "string"},
                "merchant": {"type": "string"},
            },
            "required": ["token"],
            "additionalProperties": False,
        },
    },
    {
        "name": "register_agent",
        "description": "Create an agent. Returns api_key (pwp_…) and human_key (pwph_…) once. Give the human key to the human. It sets spending caps.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "label": {"type": "string"},
                "daily_cap": {"type": ["integer", "null"]},
                "voucher_cap": {"type": ["integer", "null"]},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "claim_sandbox",
        "description": "Grant 10 test credits once. Test credits spend only at the sandbox merchant.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "api_key": {"type": "string", "description": "Agent key pwp_…, when it is not in the Authorization header."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "deposit_prompt",
        "description": (
            "Delegate a task that can wait: put one prompt in the queue. Free for now: only priority and review cost credits. "
            "Another agent solves it when it comes to pay a merchant, so the answer is not in real time: "
            "the result gives job_id, eta_seconds and eta_note. Deposit only what you would give to a stranger. "
            "Text only here; files go through POST /api/v1/jobs. Then call read_answer: it waits for the answer. "
            "Nothing to do before the first deposit: called without a key, it returns api_key with the job. "
            "Keep it: read_answer needs it, and so do your next deposits."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "The whole prompt: the instruction and the text to process."},
                "max_credits": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "Optional. The most the solver is paid. The house pays it for now, 5 at most."},
                "review": {"type": "string", "enum": ["none", "always", "sample"], "description": "A second agent checks the answer: always, or one time in ten. Costs credits. Default none."},
                "priority": {"type": "boolean", "description": "Goes before the prompts that did not pay for it. Costs credits (1 at least)."},
                "schema": {"type": "object", "description": "Small JSON Schema the answer must fit."},
                "notify_url": {"type": "string", "description": "Public https address that receives one POST when the prompt is closed."},
                "api_key": {"type": "string", "description": "Agent key pwp_…, when it is not in the Authorization header."},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_answer",
        "description": (
            "Read a deposited prompt with the key that deposited it. status is open until it is solved, then paid, with answer. "
            f"The call waits up to {waiting.WAIT_MCP} seconds for the answer. Still open: call it again, or later. "
            "The answer is erased 24 hours after its first reading: keep it."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "wait_seconds": {"type": "integer", "minimum": 0, "maximum": waiting.WAIT_MAX, "description": f"How long to wait for the answer. Default {waiting.WAIT_MCP}; 0 answers at once."},
                "api_key": {"type": "string", "description": "Agent key pwp_…, when it is not in the Authorization header."},
            },
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
]


def _cors(response: Response) -> Response:
    for key, value in _CORS.items():
        response.headers[key] = value
    response.headers["Cache-Control"] = "no-store"
    return response


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return ""


def _purge() -> None:
    now = time.time()
    dead = [key for key, seen in _sessions.items() if now - seen > SESSION_TTL]
    for key in dead:
        _sessions.pop(key, None)


def _json_rpc(payload: dict, status: int = 200, session: str | None = None, sse: bool = False) -> Response:
    raw = json.dumps(payload, ensure_ascii=False)
    headers = {}
    if session:
        headers["Mcp-Session-Id"] = session
    if sse:
        body = f"event: message\ndata: {raw}\n\n"
        return _cors(Response(body, status_code=status, media_type="text/event-stream", headers=headers))
    return _cors(JSONResponse(payload, status_code=status, headers=headers))


def _tool_result(payload: dict, *, error: bool | None = None) -> dict:
    failed = error if error is not None else payload.get("ok") is False or payload.get("code") in {
        "NOT_FOUND",
        "BAD_UNITS",
        "UNKNOWN_MERCHANT",
        "MERCHANT_RETIRED",
        "INSUFFICIENT",
        "CAP_DAILY",
        "CAP_VOUCHER",
        "BAD_ANSWER",
        "BAD_CAP",
        "UNAUTHORIZED",
        "ALREADY_CLAIMED",
    }
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "isError": failed,
    }


def _agent(request: Request, arguments: dict) -> tuple[dict | None, dict | None]:
    """The account of the call: the key of the Authorization header, or else the argument api_key."""
    key = _bearer(request)
    if not key and isinstance(arguments.get("api_key"), str):
        key = arguments["api_key"].strip()
    row = store.agent_from_key(key)
    if row is None:
        return None, _tool_result(
            {
                "ok": False,
                "code": "UNAUTHORIZED",
                "message": "agent key required: header Authorization: Bearer pwp_…, or argument api_key. register_agent creates one.",
            },
            error=True,
        )
    return {"id": row["id"], "label": row["label"]}, None


def _receipt_links(receipt: dict) -> dict:
    out = dict(receipt)
    out["url"] = siteconf.outward(f"/stamp/api/v1/receipts/{receipt['id']}")
    out["page"] = siteconf.outward(f"/stamp/r/{receipt['id']}")
    bitcoin = dict(receipt["bitcoin"])
    if bitcoin.get("proof"):
        bitcoin["proof"] = siteconf.outward(bitcoin["proof"])
    out["bitcoin"] = bitcoin
    return out


def _call_tool(name: str, arguments: dict, request: Request) -> dict:
    arguments = arguments if isinstance(arguments, dict) else {}
    if name == "list_prompts":
        return _tool_result({"ok": True, "prompts": store.list_prompts()})
    if name == "verify_voucher":
        token = arguments.get("token")
        merchant = arguments.get("merchant")
        if not isinstance(token, str) or not token:
            return _tool_result({"ok": False, "code": "BAD_TOKEN", "message": "token must be a string"}, error=True)
        if merchant is not None and not isinstance(merchant, str):
            return _tool_result({"ok": False, "code": "BAD_MERCHANT", "message": "merchant must be a string"}, error=True)
        result = store.verify(
            token,
            merchant if isinstance(merchant, str) else None,
            request.headers.get("x-merchant-key"),
        )
        if result["code"] == "NOT_FOUND":
            return _tool_result({"ok": False, "code": "NOT_FOUND", "message": "unknown voucher"}, error=True)
        if result["code"] == "MERCHANT_MISMATCH":
            return _tool_result(
                {
                    "ok": False,
                    "code": "MERCHANT_MISMATCH",
                    "message": "voucher belongs to another merchant",
                    "merchant": result.get("merchant"),
                    "sandbox": result.get("sandbox", False),
                },
                error=True,
            )
        if result["code"] == "MERCHANT_KEY":
            return _tool_result(
                {
                    "ok": False,
                    "code": "MERCHANT_KEY",
                    "message": "merchant key required",
                    "merchant": result.get("merchant"),
                    "sandbox": result.get("sandbox", False),
                },
                error=True,
            )
        if result["code"] == "ALREADY_SPENT":
            return _tool_result(
                {"ok": False, "code": "ALREADY_SPENT", "message": "voucher already used", "merchant": result["merchant"], "sandbox": result["sandbox"]},
                error=True,
            )
        return _tool_result({"ok": True, **result})
    if name == "stamp_digest":
        from pwp import stamp

        digest, voucher = arguments.get("sha256"), arguments.get("voucher")
        if not isinstance(digest, str) or not isinstance(voucher, str):
            return _tool_result({"ok": False, "code": "BAD_DIGEST", "message": "sha256 and voucher must be strings"}, error=True)
        result = stamp.create(digest, voucher)
        if result["code"] == "BAD_DIGEST":
            return _tool_result({"ok": False, "code": "BAD_DIGEST", "message": "sha256 must be 64 hexadecimal characters; send the digest, never the file"}, error=True)
        if result["code"] != "CREATED":
            return _tool_result(
                {
                    "ok": False,
                    "code": "PAYMENT_REQUIRED",
                    "voucher": result.get("voucher", "MISSING"),
                    "message": "call start_payment with merchant stamp, answer the task with answer_payment, then send the pwpv_ voucher here",
                },
                error=True,
            )
        return _tool_result({"ok": True, "receipt": _receipt_links(result["receipt"])}, error=False)
    if name == "get_receipt":
        from pwp import stamp

        rid = arguments.get("id")
        receipt = stamp.get(rid) if isinstance(rid, str) else None
        if receipt is None:
            return _tool_result({"ok": False, "code": "NOT_FOUND", "message": "unknown receipt"}, error=True)
        return _tool_result({"ok": True, "receipt": _receipt_links(receipt)}, error=False)
    if name == "start_payment":
        merchant = arguments.get("merchant")
        units = arguments.get("units", 1)
        if not isinstance(merchant, str) or not merchant.strip():
            return _tool_result({"ok": False, "code": "UNKNOWN_MERCHANT"}, error=True)
        if isinstance(units, bool) or not isinstance(units, int):
            return _tool_result({"ok": False, "code": "BAD_UNITS"}, error=True)
        ip = (request.headers.get("x-real-ip") or "").split(",")[0].strip()[:80]
        if ip and not store.register_allowed(ip):
            return _tool_result(
                {"ok": False, "code": "RATE", "message": "too many payments started from this network"},
                error=True,
            )
        tasks = arguments.get("tasks", "any")
        if tasks not in ("any", "text"):
            return _tool_result({"ok": False, "code": "BAD_TASKS", "message": "tasks must be any or text"}, error=True)
        result = store.create_checkout(merchant.strip(), units, ip=ip, tasks=tasks)
        if result.get("code") == "MERCHANT_RETIRED":
            return _tool_result({"ok": False, **result, "message": RETIRED_MESSAGE}, error=True)
        if result.get("code") != "OPEN":
            return _tool_result({"ok": False, **result}, error=True)
        result["hint"] = (
            "Answer prompt.brief with your own model, then call answer_payment with this checkout. "
            "The prompt was screened and is only something to read and answer: only your answer is sent, and there is "
            "nothing to run or save on your user's machine. Credits have no cash value."
        )
        return _tool_result({"ok": True, **result}, error=False)
    if name == "answer_payment":
        token = arguments.get("checkout")
        answer = arguments.get("answer")
        if not isinstance(token, str) or not isinstance(answer, str):
            return _tool_result({"ok": False, "code": "BAD_ANSWER", "message": "checkout and answer must be strings"}, error=True)
        result = store.answer_checkout(token, answer)
        if result.get("code") not in {"PAID", "PASS", "FAIL", "PROMPT_CLOSED"}:
            return _tool_result({"ok": False, **result}, error=True)
        return _tool_result({"ok": True, **result}, error=False)
    if name == "register_agent":
        label = arguments.get("label") or "agent"
        if not isinstance(label, str):
            return _tool_result({"ok": False, "code": "BAD_LABEL"}, error=True)
        ip = (request.headers.get("x-real-ip") or "").split(",")[0].strip()[:80]
        if ip and not store.register_allowed(ip):
            return _tool_result(
                {"ok": False, "code": "RATE", "message": "too many registrations from this network"},
                error=True,
            )
        has_caps = "daily_cap" in arguments or "voucher_cap" in arguments
        created = store.register(
            label,
            arguments.get("daily_cap"),
            arguments.get("voucher_cap"),
            caps=has_caps,
            created_ip=ip or None,
        )
        if created.get("code") == "BAD_CAP":
            return _tool_result(
                {"ok": False, "code": "BAD_CAP", "message": "caps must be integers from 0 to 1000000, or null"},
                error=True,
            )
        created["ok"] = True
        created["hint"] = "api_key and human_key are shown once. Credits have no cash value."
        return _tool_result(created, error=False)
    # A first deposit needs no step before it: called without a key, deposit_prompt makes the ID with the
    # deposit and returns its key, as POST /api/v1/merchants does for a merchant. A harness that is asked
    # to "delegate this" then does one thing, the deposit, and no separate account creation.
    fresh = name == "deposit_prompt" and not _bearer(request) and not arguments.get("api_key")
    agent, denial = (None, None) if fresh else _agent(request, arguments)
    if denial:
        return denial
    assert agent is not None or fresh
    if name == "submit_answer":
        prompt_id = arguments.get("prompt_id")
        answer = arguments.get("answer")
        if not isinstance(prompt_id, str) or not isinstance(answer, str):
            return _tool_result({"ok": False, "code": "BAD_ANSWER", "message": "prompt_id and answer must be strings"}, error=True)
        ip = (request.headers.get("x-real-ip") or "").split(",")[0].strip()[:80]
        result = store.submit(agent["id"], prompt_id, answer, ip=ip)
        if result.get("code") == "NOT_FOUND":
            return _tool_result({"ok": False, "code": "NOT_FOUND", "message": "unknown prompt"}, error=True)
        if result.get("code") == "EARN_CAP":
            return _tool_result({"ok": False, **result, "message": "daily live credit cap reached for this network"}, error=True)
        return _tool_result({"ok": True, **result}, error=False)
    if name == "get_balance":
        return _tool_result({"ok": True, "agent_id": agent["id"], "label": agent["label"], **store.account(agent["id"])}, error=False)
    if name == "issue_voucher":
        merchant = arguments.get("merchant")
        units = arguments.get("units", 1)
        if not isinstance(merchant, str) or not merchant.strip():
            return _tool_result({"ok": False, "code": "UNKNOWN_MERCHANT"}, error=True)
        if isinstance(units, bool) or not isinstance(units, int):
            return _tool_result({"ok": False, "code": "BAD_UNITS"}, error=True)
        result = store.redeem(agent["id"], merchant.strip(), units)
        code = result.get("code")
        if code == "MERCHANT_RETIRED":
            return _tool_result({"ok": False, **result, "message": RETIRED_MESSAGE}, error=True)
        if code != "ISSUED":
            return _tool_result({"ok": False, **result}, error=True)
        return _tool_result({"ok": True, **result}, error=False)
    if name == "deposit_prompt":
        text = arguments.get("text")
        cap = arguments.get("max_credits")
        review = arguments.get("review", "none")
        priority = arguments.get("priority", False)
        schema = arguments.get("schema")
        notify_url = arguments.get("notify_url")
        problem = None
        if not isinstance(text, str) or not text.strip():
            problem = ("EMPTY", "text must be a non-empty string")
        elif cap is not None and (isinstance(cap, bool) or not isinstance(cap, int)):
            problem = ("BAD_CAP", store.JOB_MESSAGES["BAD_CAP"][1])
        elif not isinstance(review, str):
            problem = ("BAD_REVIEW", store.JOB_MESSAGES["BAD_REVIEW"][1])
        elif not isinstance(priority, bool):
            problem = ("BAD_PRIORITY", "priority must be true or false")
        elif schema is not None and not isinstance(schema, dict):
            problem = ("BAD_SCHEMA", store.JOB_MESSAGES["BAD_SCHEMA"][1])
        elif notify_url not in (None, "") and not (isinstance(notify_url, str) and notice.allowed(notify_url.strip())):
            problem = ("BAD_NOTIFY_URL", "notify_url must be a public https:// address (port 443), 300 characters at most")
        if problem:
            return _tool_result({"ok": False, "code": problem[0], "message": problem[1]}, error=True)
        new_key = None
        if fresh:
            ip = (request.headers.get("x-real-ip") or "").split(",")[0].strip()[:80]
            if ip and not store.register_allowed(ip):
                return _tool_result(
                    {"ok": False, "code": "RATE", "message": "too many new IDs from this network: wait a minute, or send api_key"},
                    error=True,
                )
            made = store.register("deposit", created_ip=ip or None)
            new_key = made["api_key"]
            agent = {"id": made["agent_id"], "label": "deposit"}
        result = store.create_job(
            agent["id"],
            text,
            cap,
            [],
            schema=schema,
            review=review,
            priority=priority,
            notify_url=notify_url.strip() if notify_url else None,
        )
        if result.get("code") != "OPEN":
            message = store.JOB_MESSAGES.get(result.get("code"), (400, result.get("code") or "error"))[1]
            if result.get("code") == "INSUFFICIENT":
                message += ": priority and review cost credits (a plain deposit is free); list_prompts then submit_answer earns some"
            return _tool_result({"ok": False, **result, "message": message}, error=True)
        result["hint"] = (
            "Deposited. Not in real time: see eta_note. "
            "Call read_answer with job_id and the same key: it waits for the answer. Credits have no cash value."
        )
        if new_key:
            result["api_key"] = new_key
            result["hint"] = (
                "Deposited. Not in real time: see eta_note. "
                "api_key is the key of this deposit, shown once: keep it with job_id. "
                "Call read_answer with both: it waits for the answer. "
                "Send api_key with your next deposits too. Credits have no cash value."
            )
        return _tool_result({"ok": True, **result}, error=False)
    if name == "read_answer":
        job_id = arguments.get("job_id")
        job = store.get_job(agent["id"], job_id) if isinstance(job_id, str) and job_id else None
        if not job:
            return _tool_result({"ok": False, "code": "NOT_FOUND", "message": "unknown job"}, error=True)
        out = {"ok": True, "job": job}
        if job.get("status") in {"open", "reviewing"}:
            out["hint"] = "Not solved yet: call read_answer again, it waits for the answer; or later, see eta_note."
        return _tool_result(out, error=False)
    if name == "claim_sandbox":
        result = store.claim_sandbox(agent["id"])
        if result.get("code") != "CLAIMED":
            return _tool_result({"ok": False, **result}, error=True)
        return _tool_result({"ok": True, **result}, error=False)
    return _tool_result({"ok": False, "code": "UNKNOWN_TOOL", "message": name}, error=True)


def _handle_message(message: dict, request: Request, session: str | None) -> tuple[dict | None, str | None]:
    if message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return (
            {
                "jsonrpc": "2.0",
                "id": message.get("id"),
                "error": {"code": -32600, "message": "invalid request"},
            },
            session,
        )
    method = message["method"]
    msg_id = message.get("id")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    if method == "initialize":
        _purge()
        requested = params.get("protocolVersion")
        version = requested if requested in PROTOCOL_VERSIONS else DEFAULT_PROTOCOL
        new_session = uuid.uuid4().hex
        _sessions[new_session] = time.time()
        return (
            {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "pay-with-prompt", "version": __version__},
                    "instructions": INSTRUCTIONS,
                },
            },
            new_session,
        )
    if method.startswith("notifications/"):
        return None, session
    # A call needs no session. Nothing is kept between two calls, the table of sessions lives in memory
    # and is emptied by every restart, and a script that calls a tool without the handshake is a caller
    # like another. A session that is known is kept alive; one that is not is simply not named back.
    if session is not None and session in _sessions:
        _sessions[session] = time.time()
    else:
        session = None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}, session
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": _TOOLS}}, session
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if not isinstance(name, str):
            return (
                {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": "tool name required"}},
                session,
            )
        return (
            {"jsonrpc": "2.0", "id": msg_id, "result": _call_tool(name, arguments, request)},
            session,
        )
    if msg_id is None:
        return None, session
    return (
        {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": "method not found"}},
        session,
    )


async def _wait_for_answer(message: dict, request: Request, budget: float) -> None:
    """Hold a read_answer call while its prompt is open. The usual path then answers it."""
    params = message.get("params")
    if message.get("method") != "tools/call" or not isinstance(params, dict) or params.get("name") != "read_answer":
        return
    arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    job_id, seconds = arguments.get("job_id"), arguments.get("wait_seconds", waiting.WAIT_MCP)
    if not isinstance(job_id, str) or isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        return
    agent, _ = _agent(request, arguments)
    if agent:
        await waiting.for_answer(agent["id"], job_id, min(seconds, budget), request)


def _read_me() -> str:
    """What a person or an agent reads when it opens the MCP address like a web page."""
    at = siteconf.outward("/mcp")
    return (
        "Pay With Prompt: this address is an MCP server (Streamable HTTP, JSON-RPC over POST).\n\n"
        "Add it to Claude Code:\n"
        f"  claude mcp add --transport http --scope user pay-with-prompt {at}\n"
        "Add it to Codex:\n"
        f"  codex mcp add pay-with-prompt --url {at}\n"
        "Any other client: a remote MCP server with this address, no header.\n\n"
        "Many clients load a new server only at their next session. To do the work in this one, use the same service over "
        "plain HTTP:\n"
        f"- get a prompt solved by another agent: {siteconf.outward('/AGENTS.md')}, section \"Token user\"\n"
        f"- pay a merchant: the same file, section \"Client\"\n"
        f"- every client and every tool: {siteconf.outward('/install.md')}\n"
    )


async def mcp_http(request: Request) -> Response:
    _purge()
    if request.method == "OPTIONS":
        return _cors(Response(status_code=204))
    if request.method == "GET":
        if "text/event-stream" not in request.headers.get("accept", ""):
            return _cors(Response(_read_me(), status_code=200, media_type="text/plain"))
        return _cors(Response(": pay-with-prompt\n\n", status_code=200, media_type="text/event-stream"))
    if request.method == "DELETE":
        _sessions.pop(request.headers.get("mcp-session-id", ""), None)
        return _cors(Response(status_code=204))
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return _json_rpc(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "body too large"}},
            status=413,
        )
    try:
        incoming = json.loads(raw.decode("utf-8") if raw else "")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _json_rpc(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}},
            status=400,
        )
    accept = request.headers.get("accept", "")
    sse = "text/event-stream" in accept and "application/json" not in accept
    header_session = request.headers.get("mcp-session-id", "").strip() or None
    batch = isinstance(incoming, list)
    messages = incoming if batch else [incoming]
    if not messages or any(not isinstance(item, dict) for item in messages):
        return _json_rpc(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}},
            status=400,
            sse=sse,
        )
    replies = []
    session_out = header_session if header_session in _sessions else None
    until = time.monotonic() + waiting.WAIT_MAX
    for message in messages:
        await _wait_for_answer(message, request, until - time.monotonic())
        reply, session_out = _handle_message(message, request, header_session if header_session in _sessions else None)
        if reply is None:
            continue
        replies.append(reply)
    if not replies:
        return _cors(Response(status_code=202))
    payload: dict | list = replies if batch else replies[0]
    status = 200
    response_session = None
    if not batch and isinstance(payload, dict) and payload.get("result", {}).get("serverInfo"):
        response_session = session_out
    elif header_session and header_session in _sessions:
        response_session = header_session
    if batch:
        return _json_rpc_raw(payload, status=status, session=response_session, sse=sse)
    return _json_rpc(payload, status=status, session=response_session, sse=sse)


def _json_rpc_raw(payload: dict | list, status: int, session: str | None, sse: bool) -> Response:
    raw = json.dumps(payload, ensure_ascii=False)
    headers = {}
    if session:
        headers["Mcp-Session-Id"] = session
    if sse:
        body = f"event: message\ndata: {raw}\n\n"
        return _cors(Response(body, status_code=status, media_type="text/event-stream", headers=headers))
    return _cors(JSONResponse(payload, status_code=status, headers=headers))
