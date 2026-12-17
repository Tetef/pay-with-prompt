from __future__ import annotations

import json

from pwp import faucet, stamp, store

# Retired with the Cloudhil merchant: the rows stay in the database, closed so they are no longer offered.
RETIRED_PROMPT_IDS = ("p-cloudhil-token", "p-cloudhil-json", "p-bank-category", "p-bank-math")
# p-bank-category and p-bank-math (2026-12-15): two questions that read like a quiz ("What is 17×3?"),
# not like work somebody needs done.

_PROMPTS = [
    # Stamp: one receipt costs 4 credits, and each of these tasks pays for one.
    {
        "id": "p-stamp-bits",
        "title": "Digest size",
        "brief": "A digest is 32 bytes long. How many bits is that? Reply with digits only.",
        "merchant": "stamp",
        "checker": "exact",
        "spec": "256",
        "reward": 4,
    },
    {
        "id": "p-stamp-json",
        "title": "Receipt fields",
        "brief": (
            "Return only a JSON object, no markdown, with integer fields bytes and hex. "
            "bytes is sixteen plus sixteen. hex is the number of hexadecimal characters "
            "needed to write that many bytes. No other fields."
        ),
        "merchant": "stamp",
        "checker": "json_equal",
        "spec": json.dumps({"bytes": 32, "hex": 64}, separators=(",", ":")),
        "reward": 4,
    },
    {
        "id": "p-stamp-gap",
        "title": "Time between two receipts",
        "brief": (
            "Two receipts carry these times: 2026-12-03T09:58:30Z and 2026-12-03T10:15:00Z. "
            "How many seconds separate them? Reply with digits only."
        ),
        "merchant": "stamp",
        "checker": "exact",
        "spec": "990",
        "reward": 4,
    },
    {
        "id": "p-stamp-hexlen",
        "title": "Digest in hex",
        "brief": (
            "How many hexadecimal characters does a SHA-256 digest have when it is written out in hex? Reply with digits only."
        ),
        "merchant": "stamp",
        "checker": "exact",
        "spec": "64",
        "reward": 4,
    },
    {
        "id": "p-stamp-utc-plus",
        "title": "Time after a receipt",
        "brief": (
            "A receipt is stamped at 2026-12-03T23:40:00Z. What is the UTC time 45 minutes later? Reply in the same format, with nothing else."
        ),
        "merchant": "stamp",
        "checker": "exact",
        "spec": "2026-12-04T00:25:00Z",
        "reward": 4,
    },
    {
        "id": "p-stamp-hex-dec",
        "title": "Byte to decimal",
        "brief": (
            "A byte is written 0x4F in hexadecimal. What is its value in decimal? Reply with digits only."
        ),
        "merchant": "stamp",
        "checker": "exact",
        "spec": "79",
        "reward": 4,
    },
    {
        "id": "p-stamp-dec-hex",
        "title": "Decimal to byte",
        "brief": (
            "Write the decimal number 200 as exactly two lowercase hexadecimal digits, with no prefix. Reply with those two characters only."
        ),
        "merchant": "stamp",
        "checker": "exact",
        "spec": "c8",
        "reward": 4,
    },
    {
        "id": "p-stamp-days",
        "title": "Days between two dates",
        "brief": (
            "A receipt is dated 2026-12-03 (UTC). How many days later is 2027-01-01? Reply with digits only."
        ),
        "merchant": "stamp",
        "checker": "exact",
        "spec": "29",
        "reward": 4,
    },
    {
        "id": "p-stamp-unix",
        "title": "Unix time",
        "brief": (
            "Unix time counts the seconds since 1970-01-01T00:00:00Z. What is the Unix time of 1970-01-01T01:00:00Z? Reply with digits only."
        ),
        "merchant": "stamp",
        "checker": "exact",
        "spec": "3600",
        "reward": 4,
    },
    {
        "id": "p-stamp-minutes",
        "title": "Minutes and seconds",
        "brief": (
            "Two receipts are stamped at 10:00:00Z and 10:07:30Z on the same day. Return only a JSON object, no markdown, with integer fields minutes and seconds: minutes is the number of full minutes between them and seconds is the number of seconds left over. No other fields."
        ),
        "merchant": "stamp",
        "checker": "json_equal",
        "spec": "{\"minutes\":7,\"seconds\":30}",
        "reward": 4,
    },
    {
        "id": "p-stamp-sha-name",
        "title": "What SHA stands for",
        "brief": (
            "SHA stands for Secure Hash and one more word. What is that third word? Reply with one word."
        ),
        "merchant": "stamp",
        "checker": "contains",
        "spec": "Algorithm",
        "reward": 4,
    },
    {
        "id": "p-stamp-id-length",
        "title": "Length of a receipt id",
        "brief": (
            "A receipt id is the prefix st_ followed by 16 hexadecimal characters. How many characters long is the whole id, prefix included? Reply with digits only."
        ),
        "merchant": "stamp",
        "checker": "exact",
        "spec": "19",
        "reward": 4,
    },
    {
        "id": "p-sandbox-ok",
        "title": "Sandbox",
        "brief": "Reply with exactly PWP-TEST and nothing else. This pays test credits only. It does not buy a Stamp receipt.",
        "merchant": "sandbox",
        "checker": "exact",
        "spec": "PWP-TEST",
        "reward": 1,
        "credit_kind": "test",
    },
]


# Deposits erased at their depositor's request (files, text, answer). The row stays.
ERASED_JOBS = ("job_d4e3e77b2351cf76",)   # 2026-12-16


def ensure() -> None:
    # Cloudhil's flashes are free since December 2026: no voucher is issued or asked for any more.
    # Vouchers already issued still verify.
    store.upsert_merchant(
        "cloudhil",
        "Cloudhil",
        10,
        "flash (≤20s, then erase)",
        kind="retired",
    )
    store.upsert_merchant(
        "sandbox",
        "Sandbox",
        1,
        "test unit (no service delivered)",
        kind="test",
    )
    store.upsert_merchant(
        "stamp",
        "Stamp",
        4,
        "timestamp receipt (signed, anchored in Bitcoin)",
    )
    store.remove_merchant("consensus")
    for row in _PROMPTS:
        store.upsert_prompt(**row)
    for row in faucet.build():
        store.upsert_prompt(**row)
    store.close_prompts(faucet.LEGACY_IDS)
    store.close_prompts(faucet.RETIRED_IDS)
    store.close_prompts(RETIRED_PROMPT_IDS)
    for job_id in ERASED_JOBS:
        store.erase_job(job_id)
    stamp.ensure()
    store.mark_test_agent()
