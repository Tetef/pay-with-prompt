"""Tell a depositor that its prompt is closed: one POST to the address it left, and nothing else.

The address is chosen by a stranger, so the request can only leave for the public internet:
https only, the name must resolve to public addresses only, the connection is made to the address
that was checked, redirects are not followed, and the answer is not read beyond its status.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import logging
import socket
import ssl
import threading
from urllib.parse import urlsplit

TIMEOUT = 5
MAX_URL = 300


def allowed(url: object) -> bool:
    """A notification address a depositor may leave: https, a host name, no credentials in it."""
    if not isinstance(url, str) or not 12 <= len(url) <= MAX_URL or any(ch.isspace() for ch in url):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return False
    if port not in (None, 443):
        return False
    try:
        return ipaddress.ip_address(parts.hostname).is_global
    except ValueError:
        return "." in parts.hostname


def _public_address(host: str) -> str | None:
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except OSError:
        return None
    if not found:
        return None
    try:
        if any(not ipaddress.ip_address(address).is_global for address in found):
            return None
    except ValueError:
        return None
    return sorted(found)[0]


def send(url: str, body: dict) -> bool:
    """One POST of a small JSON body. True when the address answered 2xx."""
    if not allowed(url):
        return False
    parts = urlsplit(url)
    host = parts.hostname or ""
    address = _public_address(host)
    if address is None:
        return False
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    data = json.dumps(body).encode()
    try:
        raw = socket.create_connection((address, 443), timeout=TIMEOUT)
        with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as tls:
            conn = http.client.HTTPSConnection(host, 443, timeout=TIMEOUT)
            conn.sock = tls
            conn.request(
                "POST", path, body=data,
                headers={"content-type": "application/json", "user-agent": "PayWithPrompt-notice/1", "connection": "close"},
            )
            status = conn.getresponse().status
        return 200 <= status < 300
    except (OSError, http.client.HTTPException, ValueError):
        return False


def later(url: str, body: dict) -> None:
    """Send without making anyone wait: the payment that closed the prompt goes on."""

    def run() -> None:
        try:
            send(url, body)
        except Exception:                                    # never let a stranger's address break a thread loudly
            logging.getLogger("uvicorn.error").exception("notice failed")

    threading.Thread(target=run, name="pwp-notice", daemon=True).start()
