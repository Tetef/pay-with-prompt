"""The notice to a depositor can only leave for the public internet."""
import socket
from unittest.mock import patch

from pwp import notice


def test_only_a_public_https_address_is_accepted():
    for good in ("https://example.org/hook", "https://example.org:443/a/b?c=d", "https://hooks.example.co.uk/x"):
        assert notice.allowed(good), good
    for bad in (
        "http://example.org/hook", "ftp://example.org/x", "https://localhost/x", "https://intranet/x",
        "https://127.0.0.1/x", "https://10.0.0.5/x", "https://192.168.1.10/x", "https://169.254.169.254/latest",
        "https://[::1]/x", "https://user:secret@example.org/x", "https://example.org:8443/x",
        "https://exa mple.org/x", "https://", "", None, 7, "https://example.org/" + "a" * 400,
    ):
        assert not notice.allowed(bad), bad


def test_a_name_that_points_inside_is_refused_when_sending():
    def answers(*addresses):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)) for address in addresses]

    with patch.object(socket, "create_connection", side_effect=AssertionError("no connection may be opened")):
        for inside in (("127.0.0.1",), ("10.1.2.3",), ("93.184.216.34", "192.168.0.1"), ()):
            with patch.object(socket, "getaddrinfo", return_value=answers(*inside)):
                assert notice.send("https://rebind.example.org/hook", {"event": "prompt.closed"}) is False
        with patch.object(socket, "getaddrinfo", side_effect=OSError("no such name")):
            assert notice.send("https://nowhere.example.org/hook", {}) is False
        assert notice.send("http://example.org/hook", {}) is False
