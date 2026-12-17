"""Stamp: the first merchant an agent can try in two minutes.

An agent sends the SHA-256 of a file or of an answer and pays with one voucher.
It gets a receipt: the digest, the time, and a signature. The digest is also sent
to public OpenTimestamps calendars, which commit it to the Bitcoin blockchain; the
proof (a standard .ots file) is then verifiable without this service.

Only digests are kept. No file, no text, no name ever reaches this server.
"""

from __future__ import annotations

import re
import secrets
import sqlite3
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from pwp import ots, store

MERCHANT = "stamp"
# Stamp is a merchant like the others: the credits it is paid accumulate on its own internal
# account, and it can spend them at other merchants (store.redeem on this account).
ACCOUNT = "house_stamp"
ACCOUNT_NAME = "Stamp"
UNIT_CREDITS = 4
STATEMENT = "pwp.stamp/1"
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_RECEIPT_ID = re.compile(r"^st_[0-9a-f]{16}$")
# A pending proof is asked again from the calendars at most this often.
UPGRADE_EVERY = 900


def _init(c: sqlite3.Connection) -> None:
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS stamp_receipts (
          id TEXT PRIMARY KEY,
          ts INTEGER NOT NULL,
          sha256 TEXT NOT NULL,
          signature TEXT NOT NULL,
          voucher_id TEXT NOT NULL UNIQUE,
          proof BLOB,
          anchored INTEGER NOT NULL DEFAULT 0,
          block INTEGER,
          checked INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    c.execute("CREATE INDEX IF NOT EXISTS stamp_receipts_sha ON stamp_receipts(sha256)")
    c.execute("CREATE TABLE IF NOT EXISTS stamp_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")


def ensure_account(c: sqlite3.Connection) -> None:
    """Stamp's account, made once. It starts with the credits of the vouchers Stamp has already
    been paid (no credit is offered). Called inside the transaction that records a receipt, so a
    receipt is never counted twice."""
    _init(c)
    if c.execute("INSERT OR IGNORE INTO stamp_meta(key,value) VALUES('account',?)", (ACCOUNT,)).rowcount:
        c.execute("INSERT OR IGNORE INTO stamp_meta(key,value) VALUES('account_name',?)", (ACCOUNT_NAME,))
        row = c.execute(
            "SELECT COALESCE(SUM(v.credits),0) AS s FROM stamp_receipts r JOIN vouchers v ON v.id=r.voucher_id"
        ).fetchone()
        c.execute(
            "INSERT INTO wallets(agent_id,balance) VALUES(?,0) ON CONFLICT(agent_id) DO NOTHING", (ACCOUNT,)
        )
        store._credit(c, ACCOUNT, int(row["s"]))


def ensure() -> None:
    with store._lock:
        c = store._conn()
        try:
            ensure_account(c)
            c.commit()
        finally:
            c.close()


def _key(c: sqlite3.Connection) -> Ed25519PrivateKey:
    """The merchant's signing key. Made once, kept in the service's own database."""
    row = c.execute("SELECT value FROM stamp_meta WHERE key='ed25519'").fetchone()
    if row:
        return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(row["value"]))
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    c.execute("INSERT OR IGNORE INTO stamp_meta(key,value) VALUES('ed25519',?)", (raw.hex(),))
    row = c.execute("SELECT value FROM stamp_meta WHERE key='ed25519'").fetchone()
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(row["value"]))


def _public_hex(key: Ed25519PrivateKey) -> str:
    return key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    ).hex()


def iso(ts: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def statement(receipt_id: str, digest: str, ts: int) -> str:
    """The exact text that is signed. Four lines, no trailing newline."""
    return f"{STATEMENT}\n{receipt_id}\n{digest}\n{iso(ts)}"


def public_key() -> dict:
    with store._lock:
        c = store._conn()
        try:
            _init(c)
            key = _key(c)
            c.commit()
        finally:
            c.close()
    return {"algorithm": "ed25519", "public_key": _public_hex(key), "statement": STATEMENT}


def verify_signature(public_hex: str, receipt_id: str, digest: str, time_iso: str, signature: str) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_hex)).verify(
            bytes.fromhex(signature), f"{STATEMENT}\n{receipt_id}\n{digest}\n{time_iso}".encode()
        )
        return True
    except Exception:
        return False


def _view(row: sqlite3.Row, public_hex: str) -> dict:
    anchored = bool(row["anchored"])
    return {
        "id": row["id"],
        "sha256": row["sha256"],
        "time": iso(int(row["ts"])),
        "signature": row["signature"],
        "public_key": public_hex,
        "statement": statement(row["id"], row["sha256"], int(row["ts"])),
        "bitcoin": {
            "status": "anchored" if anchored else ("pending" if row["proof"] else "not_submitted"),
            "block": row["block"],
            "proof": f"/stamp/api/v1/receipts/{row['id']}.ots" if row["proof"] else None,
        },
    }


def create(digest: str, voucher: str) -> dict:
    """Spend one voucher for one receipt. The voucher is only spent for a valid digest."""
    digest = (digest or "").strip().lower()
    if not _DIGEST.match(digest):
        return {"code": "BAD_DIGEST"}
    if not isinstance(voucher, str) or not voucher.startswith("pwpv_"):
        return {"code": "PAYMENT_REQUIRED"}
    paid = store.verify(voucher, MERCHANT)
    if paid["code"] != "VALID":
        return {"code": "PAYMENT_REQUIRED", "voucher": paid["code"]}
    now = int(time.time())
    receipt_id = "st_" + secrets.token_hex(8)
    with store._lock:
        c = store._conn()
        try:
            ensure_account(c)
            key = _key(c)
            signature = key.sign(statement(receipt_id, digest, now).encode()).hex()
            c.execute(
                "INSERT INTO stamp_receipts(id,ts,sha256,signature,voucher_id) VALUES(?,?,?,?,?)",
                (receipt_id, now, digest, signature, paid["voucher_id"]),
            )
            # What the agent paid is Stamp's, in the same transaction as the receipt.
            store._credit(c, ACCOUNT, int(paid["credits"]))
            c.commit()
        finally:
            c.close()
    # Outside the lock: the calendars are on the network. A calendar that is down
    # never costs the receipt; the submission is tried again on the next read.
    _submit(receipt_id, digest)
    return {"code": "CREATED", "receipt": get(receipt_id, refresh=False)}


def _submit(receipt_id: str, digest: str) -> None:
    try:
        proof = ots.stamp(bytes.fromhex(digest))
    except Exception:
        proof = None
    if not proof:
        return
    with store._lock:
        c = store._conn()
        try:
            c.execute(
                "UPDATE stamp_receipts SET proof=?, checked=? WHERE id=? AND proof IS NULL",
                (proof, int(time.time()), receipt_id),
            )
            c.commit()
        finally:
            c.close()


def _refresh(row: sqlite3.Row) -> None:
    """Ask the calendars whether the digest is in a Bitcoin block yet."""
    now = int(time.time())
    if row["anchored"] or now - int(row["checked"] or 0) < UPGRADE_EVERY:
        return
    if not row["proof"]:
        with store._lock:
            c = store._conn()
            try:
                c.execute("UPDATE stamp_receipts SET checked=? WHERE id=?", (now, row["id"]))
                c.commit()
            finally:
                c.close()
        _submit(row["id"], row["sha256"])
        return
    try:
        proof = ots.upgrade(bytes(row["proof"]))
        block = ots.bitcoin_block(proof)
    except Exception:
        proof, block = bytes(row["proof"]), None
    with store._lock:
        c = store._conn()
        try:
            c.execute(
                "UPDATE stamp_receipts SET proof=?, anchored=?, block=?, checked=? WHERE id=?",
                (proof, 1 if block is not None else 0, block, now, row["id"]),
            )
            c.commit()
        finally:
            c.close()


def _row(receipt_id: str) -> tuple[sqlite3.Row | None, str]:
    with store._lock:
        c = store._conn()
        try:
            _init(c)
            key = _key(c)
            c.commit()
            row = c.execute("SELECT * FROM stamp_receipts WHERE id=?", (receipt_id,)).fetchone()
        finally:
            c.close()
    return row, _public_hex(key)


def get(receipt_id: str, *, refresh: bool = True) -> dict | None:
    if not _RECEIPT_ID.match(receipt_id or ""):
        return None
    row, pub = _row(receipt_id)
    if row is None:
        return None
    if refresh and not row["anchored"]:
        _refresh(row)
        row, pub = _row(receipt_id)
    return _view(row, pub)


def proof(receipt_id: str) -> bytes | None:
    if not _RECEIPT_ID.match(receipt_id or ""):
        return None
    row, _ = _row(receipt_id)
    if row is None or not row["proof"]:
        return None
    if not row["anchored"]:
        _refresh(row)
        row, _ = _row(receipt_id)
    return bytes(row["proof"])


def by_digest(digest: str, limit: int = 20) -> list[dict] | None:
    """Every receipt for one digest, oldest first: 'did this exist, and since when?'"""
    digest = (digest or "").strip().lower()
    if not _DIGEST.match(digest):
        return None
    with store._lock:
        c = store._conn()
        try:
            _init(c)
            key = _key(c)
            c.commit()
            rows = c.execute(
                "SELECT * FROM stamp_receipts WHERE sha256=? ORDER BY ts, id LIMIT ?", (digest, limit)
            ).fetchall()
        finally:
            c.close()
    pub = _public_hex(key)
    return [_view(r, pub) for r in rows]


def count() -> int:
    with store._lock:
        c = store._conn()
        try:
            _init(c)
            c.commit()
            return int(c.execute("SELECT COUNT(*) AS n FROM stamp_receipts").fetchone()["n"])
        finally:
            c.close()
