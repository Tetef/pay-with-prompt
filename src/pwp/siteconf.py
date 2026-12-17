"""Canonical public address of the service (config/site.toml, PWP_CANONICAL overrides)."""
from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT = "https://paywithprompt.com"
# Hard-coded name found in served files and templates; replaced by the canonical one on output.
LEGACY = "https://paywithprompt.com"
CONFIG = Path(__file__).resolve().parent.parent.parent / "config" / "site.toml"

_canonical = DEFAULT
_aliases: list[str] = [DEFAULT]

# The services that have a name of their own (config/site.toml, [services]). Inside the
# application their routes keep their prefix (/stamp/...). On its own name a service
# drops the prefix: these are the paths it answers there, besides its page at "/" and "/fr".
SERVICES = {
    "stamp": ("/api/v1/receipts", "/api/v1/key", "/r/", "/verify.py"),
}
_services: dict[str, str] = {}
_live = False
_service_url: re.Pattern | None = None


def _norm(url: str) -> str:
    return url.strip().rstrip("/")


def load() -> None:
    global _canonical, _aliases
    canonical, aliases = DEFAULT, [DEFAULT]
    names: dict[str, str] = {}
    live = False
    try:
        data = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
        canonical = _norm(str(data.get("canonical") or canonical))
        aliases = [_norm(str(a)) for a in data.get("aliases", aliases)]
        table = data.get("services") or {}
        names = {name: str(table[name]) for name in SERVICES if table.get(name)}
        live = table.get("live") is True
    except (OSError, tomllib.TOMLDecodeError, AttributeError, TypeError):
        pass
    env = os.environ.get("PWP_CANONICAL", "").strip()
    if env:
        canonical = _norm(env)
    set_site(canonical, aliases)
    set_services(names, live)


def set_site(canonical: str, aliases: list[str]) -> None:
    global _canonical, _aliases
    _canonical = _norm(canonical)
    _aliases = [_norm(a) for a in aliases]
    _compile()


def set_services(names: dict[str, str], live: bool) -> None:
    """Names of the services. `live`: they are served, so links and documents use them."""
    global _services, _live
    _services = {name: _norm(url) for name, url in names.items() if name in SERVICES and url}
    _live = bool(live and _services)
    _compile()


def _compile() -> None:
    global _service_url
    _service_url = None
    if _live:
        names = "|".join(re.escape(name) for name in _services)
        _service_url = re.compile(re.escape(_canonical) + r"(/fr)?/(" + names + r")(?![\w-])(?!\.\w)")


def live() -> bool:
    return _live


def services() -> dict:
    return {**_services, "live": _live}


def canonical() -> str:
    return _canonical


def sub(text: str) -> str:
    """Replace the hard-coded name by the canonical one (no-op with the default setting)."""
    if _canonical != LEGACY:
        text = text.replace(LEGACY, _canonical)
    if _service_url is not None:
        text = _service_url.sub(lambda m: _services[m.group(2)] + (m.group(1) or ""), text)
    return text


def plain() -> bool:
    """True when `sub` and `links` change nothing."""
    return _canonical == LEGACY and not _live


def _host(url: str) -> str:
    return (urlsplit(url).netloc or url).lower()


def _split(path: str) -> tuple[bool, str]:
    """(French?, path without the language prefix)."""
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    if path == "/fr":
        return True, "/"
    if path.startswith("/fr/"):
        return True, path[3:]
    return False, path or "/"


def service_of_path(path: str) -> str | None:
    """The service an internal path belongs to (/stamp/..., /fr/stamp...), or None."""
    bare = _split(path)[1]
    for name in SERVICES:
        if bare == "/" + name or bare.startswith("/" + name + "/"):
            return name
    return None


def service_of_host(host_header: str) -> str | None:
    host = (host_header or "").strip().lower()
    for name, url in _services.items():
        if host == _host(url):
            return name
    return None


def known_host(host_header: str) -> bool:
    host = (host_header or "").strip().lower()
    return bool(host) and host in {_host(u) for u in (_canonical, *_aliases, *_services.values())}


def inward(host_header: str, path: str) -> str | None:
    """Internal path of a request made on the name of a service; None: use the path as it is."""
    name = service_of_host(host_header)
    if name is None:
        return None
    french, bare = _split(path)
    prefix = ("/fr" if french else "") + "/" + name
    if bare == "/":
        return prefix
    if any(bare.startswith(p) for p in SERVICES[name]):
        return prefix + bare
    return None


def outward(path: str) -> str:
    """Public address of an internal path."""
    if _live:
        name = service_of_path(path)
        if name in _services:
            french, bare = _split(path)
            rest = ("/fr" if french else "") + bare[len(name) + 1:]
            return _services[name] + (rest or "/")
    return _canonical + path


_HREF = re.compile(r'href="(/(?!/)[^"?#]*)([^"]*)"')
_SHARED = ("/static/", "/fonts/", "/favicon.")


def links(html: str, host_header: str) -> str:
    """Root-relative links of a page, as they must read on the name that serves it."""
    if not _live or not known_host(host_header):
        return html
    here = service_of_host(host_header)

    def fix(match: re.Match) -> str:
        path, tail = match.group(1), match.group(2)
        if path.startswith(_SHARED):
            return match.group(0)
        name = service_of_path(path)
        if name not in _services:
            name = None
        url = outward(path)
        if name == here:
            url = url[len(_services[name] if name else _canonical):] or "/"
        return f'href="{url}{tail}"'

    return _HREF.sub(fix, html)


def _trim(path: str) -> str:
    return path.rstrip("/") or "/"


def redirect_target(host_header: str, asked: str, path: str, query: str) -> str | None:
    """Where a page asked on a known name really lives, or None (right place, or unknown host).

    `asked` is the path as requested, `path` the internal one."""
    if not known_host(host_header):
        return None
    want = outward(path)
    parts = urlsplit(want)
    if parts.netloc.lower() == host_header.strip().lower() and _trim(parts.path) == _trim(asked):
        return None
    return want + ("?" + query if query else "")

load()
