"""Minimal OpenTimestamps client: standard library only, written from the format.

stamp(digest)   -> bytes of a standard detached .ots proof (pending attestations)
upgrade(proof)  -> the same proof, with the Bitcoin attestation once a calendar has it
bitcoin_block() -> height of the Bitcoin block the proof commits to, or None

The public calendars are free and need no account. They commit thousands of
digests in one Bitcoin transaction, a few hours after submission. A proof made
here is checked with the official tools (`ots verify`, `ots info`), without us.

Format (opentimestamps.org, python-opentimestamps): a file is the magic, a version
byte, the hash op and the file digest, then a tree. At each node: zero or more
`ff <item>`, then one last item; an item is an attestation (00, 8-byte tag,
varbytes payload) or an operation followed by the subtree of its result.
"""

from __future__ import annotations

import hashlib
import os
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait

MAGIC = bytes.fromhex("004f70656e54696d657374616d7073000050726f6f6600bf89e2e884e89294")
VERSION = b"\x01"
OP_SHA256 = 0x08
PENDING = bytes.fromhex("83dfe30d2ef90c8e")
BITCOIN = bytes.fromhex("0588960d73d71901")
AGGREGATORS = (
    "https://a.pool.opentimestamps.org",
    "https://b.pool.opentimestamps.org",
    "https://a.pool.eternitywall.com",
    "https://ots.btc.catallaxy.com",
)
# Only these calendars are asked for an upgrade, whatever a stored proof says.
_CALENDAR = re.compile(
    r"^https://[a-z0-9-]+(\.[a-z0-9-]+)*\.calendar\.(opentimestamps\.org|eternitywall\.com|catallaxy\.com)$"
)
MAX_RESPONSE = 10000
MAX_MSG = 4096
TIMEOUT = 5
_HEADERS = {"Accept": "application/vnd.opentimestamps.v1", "User-Agent": "paywithprompt-stamp"}
_UNARY = {0x02, 0x03, 0x08, 0x67, 0xF2, 0xF3}
_BINARY = {0xF0, 0xF1}


class BadProof(ValueError):
    pass


def _varuint(data: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    for _ in range(9):
        if pos >= len(data):
            raise BadProof("truncated")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    raise BadProof("varuint too long")


def _enc_varuint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _varbytes(data: bytes, pos: int, limit: int) -> tuple[bytes, int]:
    size, pos = _varuint(data, pos)
    if size > limit or pos + size > len(data):
        raise BadProof("bad length")
    return data[pos : pos + size], pos + size


def _apply(tag: int, arg: bytes, msg: bytes | None) -> bytes | None:
    """Result of one operation. None when the hash is not available here."""
    if msg is None:
        return None
    if tag == 0xF0:
        out = msg + arg
    elif tag == 0xF1:
        out = arg + msg
    elif tag == 0x08:
        out = hashlib.sha256(msg).digest()
    elif tag == 0x02:
        out = hashlib.sha1(msg).digest()
    elif tag == 0xF2:
        out = msg[::-1]
    elif tag == 0xF3:
        out = msg.hex().encode()
    else:  # ripemd160, keccak256: valid, but not computed
        return None
    return out if len(out) <= MAX_MSG else None


def _parse(data: bytes, pos: int, msg: bytes | None, depth: int = 0) -> tuple[dict, int]:
    """One node of the tree: {'msg', 'atts': [(tag, payload)], 'ops': [(tag, arg, node)]}."""
    if depth > 256:
        raise BadProof("too deep")
    node = {"msg": msg, "atts": [], "ops": []}
    while True:
        if pos >= len(data):
            raise BadProof("truncated")
        more = data[pos] == 0xFF
        if more:
            pos += 1
            if pos >= len(data):
                raise BadProof("truncated")
        tag = data[pos]
        pos += 1
        if tag == 0x00:
            if pos + 8 > len(data):
                raise BadProof("truncated")
            att = data[pos : pos + 8]
            payload, pos = _varbytes(data, pos + 8, 8192)
            node["atts"].append((att, payload))
        elif tag in _BINARY or tag in _UNARY:
            arg = b""
            if tag in _BINARY:
                arg, pos = _varbytes(data, pos, MAX_MSG)
                if not arg:
                    raise BadProof("empty argument")
            child, pos = _parse(data, pos, _apply(tag, arg, msg), depth + 1)
            node["ops"].append((tag, arg, child))
        else:
            raise BadProof(f"unknown tag {tag:#04x}")
        if not more:
            return node, pos


def _serialize(node: dict) -> bytes:
    items: list[bytes] = []
    for att, payload in sorted(set(node["atts"])):
        items.append(b"\x00" + att + _enc_varuint(len(payload)) + payload)
    seen: set[tuple[int, bytes]] = set()
    for tag, arg, child in sorted(node["ops"], key=lambda o: (o[0], o[1])):
        if (tag, arg) in seen:
            continue
        seen.add((tag, arg))
        head = bytes([tag]) + (_enc_varuint(len(arg)) + arg if tag in _BINARY else b"")
        items.append(head + _serialize(child))
    if not items:
        raise BadProof("empty node")
    return b"".join(b"\xff" + item for item in items[:-1]) + items[-1]


def _merge(into: dict, other: dict) -> None:
    into["atts"].extend(a for a in other["atts"] if a not in into["atts"])
    for tag, arg, child in other["ops"]:
        for t, a, mine in into["ops"]:
            if (t, a) == (tag, arg):
                _merge(mine, child)
                break
        else:
            into["ops"].append((tag, arg, child))


def _walk(node: dict):
    yield node
    for _, _, child in node["ops"]:
        yield from _walk(child)


def _tree(data: bytes, msg: bytes) -> dict:
    node, pos = _parse(data, 0, msg)
    if pos != len(data):
        raise BadProof("trailing bytes")
    return node


def read(proof: bytes) -> tuple[bytes, dict]:
    """(file digest, tree) of a detached SHA-256 .ots file. Raises BadProof."""
    head = len(MAGIC) + 2
    if not proof.startswith(MAGIC + VERSION + bytes([OP_SHA256])) or len(proof) < head + 33:
        raise BadProof("not a sha256 .ots file")
    digest = proof[head : head + 32]
    return digest, _tree(proof[head + 32 :], digest)


def write(digest: bytes, tree: dict) -> bytes:
    return MAGIC + VERSION + bytes([OP_SHA256]) + digest + _serialize(tree)


def _pending_uri(payload: bytes) -> str | None:
    try:
        uri, end = _varbytes(payload, 0, 1000)
        text = uri.decode("ascii")
    except (BadProof, UnicodeDecodeError):
        return None
    return text if end == len(payload) and _CALENDAR.match(text) else None


def _http(url: str, body: bytes | None) -> bytes | None:
    req = urllib.request.Request(url, data=body, headers=_HEADERS, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 - fixed https hosts
            if resp.status != 200:
                return None
            data = resp.read(MAX_RESPONSE + 1)
    except Exception:
        return None
    return data if 0 < len(data) <= MAX_RESPONSE else None


def _each(calls: list[tuple[str, bytes | None]]) -> list[bytes | None]:
    """Run the HTTP calls side by side; a slow calendar never holds the others."""
    if not calls:
        return []
    pool = ThreadPoolExecutor(max_workers=len(calls))
    try:
        futures = [pool.submit(_http, url, body) for url, body in calls]
        wait(futures, timeout=TIMEOUT + 2)
        return [f.result() if f.done() and not f.exception() else None for f in futures]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def stamp(digest: bytes) -> bytes | None:
    """Submit a 32-byte digest to the public calendars. None if none answered."""
    if len(digest) != 32:
        raise BadProof("digest must be 32 bytes")
    # Like the official client: a random nonce, so the calendar never sees the digest.
    nonce = os.urandom(16)
    committed = hashlib.sha256(digest + nonce).digest()
    inner = {"msg": committed, "atts": [], "ops": []}
    for answer in _each([(base + "/digest", committed) for base in AGGREGATORS]):
        if not answer:
            continue
        try:
            _merge(inner, _tree(answer, committed))
        except BadProof:
            continue
    if not inner["atts"] and not inner["ops"]:
        return None
    appended = {"msg": digest + nonce, "atts": [], "ops": [(OP_SHA256, b"", inner)]}
    return write(digest, {"msg": digest, "atts": [], "ops": [(0xF0, nonce, appended)]})


def upgrade(proof: bytes) -> bytes:
    """Ask each pending calendar for its Bitcoin attestation and merge what comes back."""
    digest, tree = read(proof)
    if bitcoin_block(proof) is not None:
        return proof
    targets = []
    for node in _walk(tree):
        if node["msg"] is None:
            continue
        for att, payload in node["atts"]:
            uri = _pending_uri(payload) if att == PENDING else None
            if uri:
                targets.append((node, f"{uri}/timestamp/{node['msg'].hex()}"))
    changed = False
    for (node, _), answer in zip(targets, _each([(url, None) for _, url in targets])):
        if not answer:
            continue
        try:
            _merge(node, _tree(answer, node["msg"]))
            changed = True
        except BadProof:
            continue
    return write(digest, tree) if changed else proof


def bitcoin_block(proof: bytes) -> int | None:
    """Lowest Bitcoin block height the proof commits to, None while pending."""
    _, tree = read(proof)
    heights = []
    for node in _walk(tree):
        for att, payload in node["atts"]:
            if att == BITCOIN:
                try:
                    height, end = _varuint(payload, 0)
                except BadProof:
                    continue
                if end == len(payload):
                    heights.append(height)
    return min(heights) if heights else None


def pending_calendars(proof: bytes) -> list[str]:
    _, tree = read(proof)
    out = []
    for node in _walk(tree):
        for att, payload in node["atts"]:
            uri = _pending_uri(payload) if att == PENDING else None
            if uri and uri not in out:
                out.append(uri)
    return out
