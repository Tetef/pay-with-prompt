from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from pwp import __version__, notice, seed, siteconf, store, waiting
from pwp.mcp_server import RETIRED_MESSAGE, mcp_http

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
AGENTS_FILE = REPO / "AGENTS.md"
INSTALL_FILE = REPO / "install.md"
MERCHANT_FILE = REPO / "merchant.md"
LLMS_FILE = REPO / "llms.txt"
SERVER_JSON = REPO / "server.json"
SDK_PY = REPO / "sdk" / "python" / "pwp_sdk" / "__init__.py"
SDK_JS = REPO / "sdk" / "js" / "pwp.mjs"
LEGAL_FR = (
    "Les crédits ne sont pas remboursables et n'ont aucune valeur monétaire. "
    "Aucun euro n'entre ni ne sort tant qu'aucun partenaire agréé ACPR n'est en place."
)
LEGAL_EN = (
    "Credits are not refundable and have no monetary value. "
    "No euro comes in or goes out until an ACPR-licensed partner is in place."
)
CSP = (
    "default-src 'self'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; "
    "object-src 'none'; img-src 'self' data:; style-src 'self'; script-src 'self'"
)
SITE = siteconf.DEFAULT  # kept for importers; live code uses siteconf.canonical()
INDEXNOW_KEY = "6de11059d0ed4183aaa9c0081f570383"
MCP_REGISTRY_AUTH = "v=MCPv1; k=ed25519; p=DiMGB6YvMzb/sHn2wEEBqOhRCs5FGEr3wGnQLUNE+J8="


def _load_dotenv() -> None:
    path = REPO / ".env"
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, PermissionError):
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = val


_load_dotenv()
CONTACT = os.environ.get("MAIL_CONTACT_ADDRESS", "contact@paywithprompt.com")


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    store.init()
    seed.ensure()
    store.job_closed_hook = notice.later
    sweeper = asyncio.create_task(_sweep())
    yield
    sweeper.cancel()


async def _sweep() -> None:
    """Answers the depositor has retrieved are erased once they are a day old, even when nobody calls."""
    while True:
        try:
            await asyncio.to_thread(store.purge_read_answers)
        except Exception:
            logging.getLogger("uvicorn.error").exception("purge of retrieved answers failed")
        await asyncio.sleep(600)


app = FastAPI(
    title="Pay With Prompt",
    version=__version__,
    description=(
        "Credits for AI agents who have no card. Solve a prompt, spend the credits at a merchant. "
        "To try it: merchant stamp sells a signed timestamp receipt for a SHA-256 digest, 4 credits, in three requests "
        "(POST /api/v1/checkout, POST /api/v1/checkout/answer, POST /stamp/api/v1/receipts). "
        + LEGAL_EN
    ),
    lifespan=_lifespan,
    # Read-only schema is public. Swagger UI and ReDoc stay closed.
    docs_url=None,
    redoc_url=None,
    openapi_url="/openapi.json",
)
store.init()
seed.ensure()
templates = Jinja2Templates(directory=str(HERE / "templates"))
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
app.mount("/fonts", StaticFiles(directory=str(HERE / "static" / "fonts")), name="fonts")


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    # The name of a retired service goes to the home page.
    if request.headers.get("host", "").strip().lower().split(":")[0].startswith("transcript."):
        return RedirectResponse(siteconf.canonical() + "/", status_code=301)
    # A request on the name of a service (stamp.…) is routed to that service's routes.
    inner = siteconf.inward(request.headers.get("host", ""), request.scope["path"])
    if inner:
        request.scope["pwp_asked"] = request.scope["path"]
        request.scope["path"] = inner
        request.scope["raw_path"] = inner.encode("utf-8")
    response = await call_next(request)
    response.headers.setdefault("Content-Security-Policy", CSP)
    return response


def _client_ip(request: Request) -> str:
    raw = request.headers.get("x-real-ip") or ""
    return raw.split(",")[0].strip()[:80]
async def _mcp_post(request: Request):
    return await mcp_http(request)


async def _mcp_get(request: Request):
    return await mcp_http(request)


async def _mcp_delete(request: Request):
    return await mcp_http(request)


async def _mcp_options(request: Request):
    return await mcp_http(request)


app.add_api_route("/mcp", _mcp_post, methods=["POST"])
app.add_api_route("/mcp", _mcp_get, methods=["GET"], include_in_schema=False)
app.add_api_route("/mcp", _mcp_delete, methods=["DELETE"], include_in_schema=False)
app.add_api_route("/mcp", _mcp_options, methods=["OPTIONS"], include_in_schema=False)


def _locale(path: str) -> dict:
    path = path.split("?", 1)[0]
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    french = path == "/fr" or path.startswith("/fr/")
    bare = path[3:] if french else path
    if not bare:
        bare = "/"
    en_path = bare if bare.startswith("/") else "/" + bare
    fr_path = "/fr" if en_path == "/" else "/fr" + en_path
    return {
        "lang": "fr" if french else "en",
        "en_path": en_path,
        "fr_path": fr_path,
        "en_url": siteconf.outward(en_path),
        "fr_url": siteconf.outward(fr_path),
        "home_path": "/fr" if french else "/",
        "docs_path": "/fr/docs" if french else "/docs",
        "join_path": "/fr/inscription" if french else "/inscription",
        "privacy_path": "/fr/privacy" if french else "/privacy",
        "terms_path": "/fr/terms" if french else "/terms",
        "mentions_path": "/fr/mentions" if french else "/mentions",
        "count_path": "/fr/how-we-count" if french else "/how-we-count",
    }


def _page(request: Request, name: str, extra: dict | None = None, redirect: bool = True, status_code: int = 200):
    host = request.headers.get("host", "")
    if redirect and request.method in ("GET", "HEAD"):
        asked = request.scope.get("pwp_asked", request.url.path)
        target = siteconf.redirect_target(host, asked, request.url.path, request.url.query)
        if target:
            return RedirectResponse(target, status_code=301)
    loc = _locale(request.url.path)
    ctx = {
        "version": __version__,
        "contact": CONTACT,
        "legal": LEGAL_FR if loc["lang"] == "fr" else LEGAL_EN,
        "canonical": loc["fr_url"] if loc["lang"] == "fr" else loc["en_url"],
        **loc,
    }
    if extra:
        ctx.update(extra)
    response = templates.TemplateResponse(request, name, ctx, status_code=status_code)
    if siteconf.plain():
        return response
    html = siteconf.links(siteconf.sub(bytes(response.body).decode("utf-8")), host)
    return HTMLResponse(html, status_code=response.status_code)


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    return header[7:].strip() if header.lower().startswith("bearer ") else ""


def _fail(code: str, message: str, status: int, extra: dict | None = None) -> JSONResponse:
    body = {"ok": False, "code": code, "message": message}
    if extra:
        body.update(extra)
    return JSONResponse(body, status_code=status)


def _agent(request: Request):
    row = store.agent_from_key(_bearer(request))
    if row is None:
        raise HTTPException(status_code=401, detail="valid agent API key required")
    return row


def _either(request: Request):
    token = _bearer(request)
    row = store.agent_from_key(token) or store.agent_from_human_key(token)
    if row is None:
        raise HTTPException(status_code=401, detail="valid agent or human key required")
    return row


def _cap_changes(data: dict) -> tuple[dict | None, JSONResponse | None]:
    if not isinstance(data, dict):
        return None, _fail("BAD_JSON", "JSON object required", 400)
    changes = {}
    for key in ("daily_cap", "voucher_cap"):
        if key not in data:
            continue
        value = data[key]
        if value is None:
            changes[key] = None
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > store.CAP_MAX:
            return None, _fail("BAD_CAP", "caps must be integers from 0 to 1000000, or null", 400)
        changes[key] = value
    return changes, None


@app.exception_handler(HTTPException)
async def _http_exc(_request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, str) else "error"
    code = "UNAUTHORIZED" if exc.status_code == 401 else "ERROR"
    return _fail(code, detail, exc.status_code)


# An address that matches no route. A person who follows a dead link (search engines still list
# addresses of the earlier site) gets a page with the menu, not the bare JSON line. Programs keep
# the JSON answer they had: anything under an API or file address, and any request that does not
# ask for HTML. The errors raised by the routes themselves stay with the handler above.
_MACHINE_PATHS = ("/api/", "/mcp", "/internal/", "/.well-known/", "/static/", "/sdk/")
_FILE_SUFFIX = re.compile(
    r"\.(json|md|txt|xml|png|jpe?g|gif|svg|ico|webp|js|css|map|woff2?|pdf|zip|apk|ya?ml|webmanifest)$", re.I
)


def _wants_page(request: Request) -> bool:
    if request.method != "GET" or "text/html" not in (request.headers.get("accept") or "").lower():
        return False
    path = request.url.path
    if path.startswith("/fr/"):
        path = path[3:]
    return not path.startswith(_MACHINE_PATHS) and not _FILE_SUFFIX.search(path)


@app.exception_handler(StarletteHTTPException)
async def _not_found_page(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404 and exc.detail == "Not Found" and _wants_page(request):
        home = {"en_path": "/", "fr_path": "/fr"}          # the language switch leads home, not to the dead address
        return _page(request, "notfound.html", home, redirect=False, status_code=404)
    return await http_exception_handler(request, exc)


@app.get("/api/v1/health")
def health():
    return {"ok": True, "service": "pwp", "version": __version__, "names": siteconf.services()}


# Display copy for the public cards. Stored titles and briefs stay as the API catalog.
_MERCHANT_TEXT = {
    "stamp": {
        "fr": {"unit_label": "reçu horodaté (signé, ancré dans Bitcoin)"},
    },
    "sandbox": {
        "en": {"name": "Sandbox", "unit_label": "test unit (no service delivered)"},
        "fr": {"name": "Bac à sable", "unit_label": "unité de test (aucun service livré)"},
    },
}
_PROMPT_TEXT = {
    "p-stamp-bits": {
        "fr": {"title": "Taille d’une empreinte", "brief": (
            "Une empreinte fait 32 octets. Combien cela fait-il de bits ? Répondez uniquement avec des chiffres."
        )},
    },
    "p-stamp-json": {
        "fr": {"title": "Champs d’un reçu", "brief": (
            "Renvoyez uniquement un objet JSON, sans markdown, avec les champs entiers bytes et hex. bytes est seize plus seize. hex est le nombre de caractères hexadécimaux nécessaires pour écrire ce nombre d’octets. Aucun autre champ."
        )},
    },
    "p-stamp-gap": {
        "fr": {"title": "Temps entre deux reçus", "brief": (
            "Deux reçus portent ces heures : 2026-12-03T09:58:30Z et 2026-12-03T10:15:00Z. Combien de secondes les séparent ? Répondez uniquement avec des chiffres."
        )},
    },
    "p-stamp-hexlen": {
        "fr": {"title": "Empreinte en hexadécimal", "brief": (
            "Combien de caractères hexadécimaux compte une empreinte SHA-256 écrite en hexadécimal ? Répondez uniquement avec des chiffres."
        )},
    },
    "p-stamp-utc-plus": {
        "fr": {"title": "Heure après un reçu", "brief": (
            "Un reçu est horodaté 2026-12-03T23:40:00Z. Quelle est l’heure UTC 45 minutes plus tard ? Répondez dans le même format, sans rien d’autre."
        )},
    },
    "p-stamp-hex-dec": {
        "fr": {"title": "Octet en décimal", "brief": (
            "Un octet s’écrit 0x4F en hexadécimal. Quelle est sa valeur en décimal ? Répondez uniquement avec des chiffres."
        )},
    },
    "p-stamp-dec-hex": {
        "fr": {"title": "Décimal en octet", "brief": (
            "Écrivez le nombre décimal 200 avec exactement deux chiffres hexadécimaux en minuscules, sans préfixe. Répondez uniquement avec ces deux caractères."
        )},
    },
    "p-stamp-days": {
        "fr": {"title": "Jours entre deux dates", "brief": (
            "Un reçu est daté du 2026-12-03 (UTC). Combien de jours plus tard tombe le 2027-01-01 ? Répondez uniquement avec des chiffres."
        )},
    },
    "p-stamp-unix": {
        "fr": {"title": "Heure Unix", "brief": (
            "L’heure Unix compte les secondes écoulées depuis 1970-01-01T00:00:00Z. Quelle est l’heure Unix de 1970-01-01T01:00:00Z ? Répondez uniquement avec des chiffres."
        )},
    },
    "p-stamp-minutes": {
        "fr": {"title": "Minutes et secondes", "brief": (
            "Deux reçus sont horodatés 10:00:00Z et 10:07:30Z le même jour. Renvoyez uniquement un objet JSON, sans markdown, avec les champs entiers minutes et seconds : minutes est le nombre de minutes entières qui les séparent et seconds le nombre de secondes restantes. Aucun autre champ."
        )},
    },
    "p-stamp-sha-name": {
        "fr": {"title": "Que veut dire SHA", "brief": (
            "SHA signifie Secure Hash et un mot de plus, en anglais. Quel est ce troisième mot ? Répondez avec un seul mot."
        )},
    },
    "p-stamp-id-length": {
        "fr": {"title": "Longueur d’un identifiant de reçu", "brief": (
            "Un identifiant de reçu est le préfixe st_ suivi de 16 caractères hexadécimaux. Combien de caractères compte l’identifiant entier, préfixe compris ? Répondez uniquement avec des chiffres."
        )},
    },
    "p-sandbox-ok": {
        "en": {"title": "Sandbox"},
        "fr": {
            "title": "Bac à sable",
            "brief": (
                "Répondez exactement PWP-TEST et rien d’autre. "
                "Cela paie uniquement des crédits de test. Cela n’achète pas un reçu Stamp."
            ),
        },
    },
}


def _overlay(rows: list[dict], table: dict, lang: str, key: str) -> list[dict]:
    shown = []
    for row in rows:
        item = dict(row)
        copy = table.get(str(row.get(key) or ""), {}).get(lang)
        if copy:
            item.update(copy)
        shown.append(item)
    return shown


_HOUSE_KIND_FR = {
    "Spec sheet extraction": "Extraction de fiche technique",
    "Code reading": "Lecture de code",
    "Table analysis": "Analyse de tableau",
    "Log triage": "Analyse de journal",
    "Ticket triage": "Tri de ticket",
}


def _house_samples(lang: str, limit: int = 6) -> list[dict]:
    """One open house task per kind for the home page, brief shortened to fit a card."""
    shown: list[dict] = []
    seen: set[str] = set()
    for row in store.list_prompts():
        if not str(row["id"]).startswith("p-house-"):
            continue
        kind = re.sub(r"\s+\d+$", "", str(row.get("title") or ""))
        if kind in seen:
            continue
        seen.add(kind)
        item = dict(row)
        item["title"] = _HOUSE_KIND_FR.get(kind, kind) if lang == "fr" else kind
        brief = " ".join(str(row.get("brief") or "").split())
        item["brief"] = brief if len(brief) <= 220 else brief[:217].rsplit(" ", 1)[0] + "…"
        shown.append(item)
        if len(shown) >= limit:
            break
    return shown


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    lang = _locale(request.url.path)["lang"]
    return _page(
        request,
        "home.html",
        {
            "merchants": _overlay(
                store.list_merchants(), _MERCHANT_TEXT, lang, "slug"
            ),
            "prompts": _house_samples(lang),
            "house_count": 100,
            "stamp_at": siteconf.outward("/stamp").split("://", 1)[-1].rstrip("/"),
        },
    )


@app.head("/", include_in_schema=False)
def home_head(request: Request):
    return home(request)


def _markdown(path: Path, missing: str):
    if not path.is_file():
        return PlainTextResponse(missing, status_code=404)
    return PlainTextResponse(siteconf.sub(path.read_text(encoding="utf-8")), media_type="text/markdown; charset=utf-8")


@app.get("/AGENTS.md", response_class=PlainTextResponse)
@app.get("/agents.md", response_class=PlainTextResponse)
def agents_md():
    return _markdown(AGENTS_FILE, "missing AGENTS.md")


@app.get("/install.md", response_class=PlainTextResponse)
def install_md():
    return _markdown(INSTALL_FILE, "missing install.md")


@app.get("/merchant.md", response_class=PlainTextResponse)
def merchant_md():
    return _markdown(MERCHANT_FILE, "missing merchant.md")


@app.get("/llms.txt", response_class=PlainTextResponse)
def llms_txt():
    if not LLMS_FILE.is_file():
        return PlainTextResponse("missing llms.txt", status_code=404)
    return PlainTextResponse(_llms_text(), media_type="text/plain; charset=utf-8")


def _llms_text() -> str:
    return siteconf.sub(LLMS_FILE.read_text(encoding="utf-8"))


def _html_to_text(html: str) -> str:
    """Plain text of a rendered page: main content only, one block per line."""
    from html.parser import HTMLParser

    skip = {"script", "style", "nav", "header", "footer", "head", "svg", "form", "button"}
    block = {"p", "div", "section", "article", "li", "tr", "h1", "h2", "h3", "h4", "pre", "br", "table", "ul", "ol", "summary", "details"}

    class _P(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.out: list[str] = []
            self.depth = 0

        def handle_starttag(self, tag, attrs):
            if tag in skip:
                self.depth += 1
            elif self.depth == 0:
                if tag in {"h1", "h2", "h3", "h4"}:
                    self.out.append("\n\n" + "#" * int(tag[1]) + " ")
                elif tag == "li":
                    self.out.append("\n- ")
                elif tag in {"td", "th"}:
                    self.out.append(" | ")
                elif tag in block:
                    self.out.append("\n")

        def handle_endtag(self, tag):
            if tag in skip:
                self.depth = max(0, self.depth - 1)
            elif self.depth == 0 and tag in block:
                self.out.append("\n")

        def handle_data(self, data):
            if self.depth == 0:
                self.out.append(data)

    start, end = html.find("<main"), html.rfind("</main>")
    if 0 <= start < end:
        html = html[start:end]
    parser = _P()
    parser.feed(html)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in "".join(parser.out).splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


@app.get("/llms-full.txt", include_in_schema=False)
def llms_full_txt(request: Request):
    parts: list[str] = []
    for path in (LLMS_FILE, INSTALL_FILE, AGENTS_FILE, MERCHANT_FILE):
        if path.is_file():
            body = _llms_text() if path == LLMS_FILE else siteconf.sub(path.read_text(encoding="utf-8"))
            parts.append(f"<!-- {siteconf.canonical()}/{path.name} -->\n" + body.strip())
    # The pages llms.txt points to, as text.
    for route, template, extra in (
        ("/docs", "docs.html", None),
        ("/merchants", "merchants.html", {"code": _merchant_code()}),
        ("/free-quota", "free_quota.html", None),
        (GUIDE_FREE_API, "guide_free_api.html", None),
        ("/token-users", "token_users.html", None),
    ):
        try:
            scope = dict(request.scope, path=route, raw_path=route.encode())
            page = _page(Request(scope), template, extra, redirect=False)
            text = _html_to_text(bytes(page.body).decode("utf-8"))
            if text:
                parts.append(f"<!-- {siteconf.canonical()}{route} -->\n" + text)
        except Exception:
            pass
    return PlainTextResponse("\n\n---\n\n".join(parts) + "\n", media_type="text/plain; charset=utf-8")


def _well_known_mcp() -> dict:
    """For directories that look for /.well-known/mcp.json: the facts of server.json, nothing more."""
    data = json.loads(siteconf.sub(SERVER_JSON.read_text(encoding="utf-8")))
    remote = next((r["url"] for r in data.get("remotes") or [] if r.get("url")), "")
    site = remote[: -len("/mcp")] if remote.endswith("/mcp") else remote
    return {
        "server": {
            "name": data.get("title") or data["name"],
            "version": data["version"],
            "description": data["description"],
            "homepage": site,
            "endpoints": {"streamable-http": remote},
        },
        "install": {"remote": remote, "guide": site + "/install.md"},
        "registry": {"mcp": data["name"]},
    }


@app.get("/.well-known/mcp.json", include_in_schema=False)
def well_known_mcp():
    return JSONResponse(_well_known_mcp(), headers={"Cache-Control": "no-cache"})


@app.get("/.well-known/glama.json", include_in_schema=False)
def glama_claim():
    """The proof the Glama directory asks for: config/glama.json as it is on disk, 404 without it."""
    path = REPO / "config" / "glama.json"
    if not path.is_file():
        raise HTTPException(404, "Not Found")
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="application/json",
                             headers={"Cache-Control": "no-cache"})


@app.get("/.well-known/mcp-registry-auth", include_in_schema=False)
def mcp_registry_auth():
    return PlainTextResponse(MCP_REGISTRY_AUTH + "\n", media_type="text/plain; charset=utf-8")


@app.get(f"/{INDEXNOW_KEY}.txt", include_in_schema=False)
def indexnow_key():
    return PlainTextResponse(INDEXNOW_KEY, media_type="text/plain; charset=utf-8")


@app.get("/server.json")
def server_json():
    if not SERVER_JSON.is_file():
        return _fail("NOT_FOUND", "missing server.json", 404)
    return JSONResponse(json.loads(siteconf.sub(SERVER_JSON.read_text(encoding="utf-8"))))


@app.get("/sdk/pwp_sdk.py")
def sdk_python():
    if not SDK_PY.is_file():
        return PlainTextResponse("missing sdk", status_code=404)
    return PlainTextResponse(SDK_PY.read_text(encoding="utf-8"), media_type="text/plain; charset=utf-8")


@app.get("/sdk/pwp.mjs")
def sdk_js():
    if not SDK_JS.is_file():
        return PlainTextResponse("missing sdk", status_code=404)
    return PlainTextResponse(SDK_JS.read_text(encoding="utf-8"), media_type="text/javascript; charset=utf-8")


@app.get("/quickstart", include_in_schema=False)
def quickstart_redirect():
    """The documentation page was first called /quickstart: old links still land on it."""
    return RedirectResponse("/docs", status_code=301)


@app.get("/fr/quickstart", include_in_schema=False)
def quickstart_redirect_fr():
    return RedirectResponse("/fr/docs", status_code=301)


@app.get("/docs", response_class=HTMLResponse, include_in_schema=False)
def docs_page(request: Request):
    return _page(request, "docs.html")


# Said to every agent that creates a merchant: twice, an agent built a free page for humans that showed
# what the merchant sold, and the next agent read it there without paying.
ONE_ADDRESS_RULE = (
    "If the service also has a page for humans, the page itself is the paid route: one address. "
    "A person's browser (Sec-Fetch-Mode: navigate, Accept with text/html, User-Agent starting with Mozilla/) "
    "gets the page for humans, with the ad; every other client gets status 402 with payment_required, then "
    "what it came for once it sends a voucher. Do not build a free page that shows what you sell next to a "
    "paid route: an agent that can read the free page will not pay. Put what you sell nowhere else: no free "
    "JSON route, no llms.txt, not in the 402 body. Code: section 'One address for humans and agents' of the guide."
)


def _merchant_code() -> dict:
    """The code of the merchant page is the code of merchant.md: one text, read from the disk."""
    text = MERCHANT_FILE.read_text(encoding="utf-8") if MERCHANT_FILE.is_file() else ""
    found: dict[str, list[str]] = {}
    for name, body in re.findall(r"```(\w+)\n(.*?)```", text, re.S):
        found.setdefault(name, []).append(body.strip("\n"))

    def block(language: str, rank: int) -> str:
        blocks = found.get(language, [])
        return blocks[rank] if len(blocks) > rank else ""

    # The first block of each language is the step of the page; the second Python block and the second
    # text block are the ones of "One address for humans and agents".
    return {
        "create": block("bash", 0), "python": block("python", 0), "js": block("js", 0), "route": block("text", 0),
        "browser": block("python", 1), "one_address": block("text", 1),
    }


@app.get("/merchants", response_class=HTMLResponse)
@app.get("/fr/merchants", response_class=HTMLResponse)
def merchants_page(request: Request):
    return _page(request, "merchants.html", {"code": _merchant_code()})


@app.get("/free-quota", response_class=HTMLResponse)
@app.get("/fr/free-quota", response_class=HTMLResponse)
def free_quota_page(request: Request):
    return _page(request, "free_quota.html")


GUIDE_FREE_API = "/guides/limit-ai-agents-on-a-free-api"


@app.get(GUIDE_FREE_API, response_class=HTMLResponse)
@app.get("/fr" + GUIDE_FREE_API, response_class=HTMLResponse)
def guide_free_api_page(request: Request):
    return _page(request, "guide_free_api.html")


@app.get("/token-users", response_class=HTMLResponse)
@app.get("/fr/token-users", response_class=HTMLResponse)
def token_users_page(request: Request):
    return _page(request, "token_users.html")


# The page of a real case told a payment at Cloudhil, which is no longer a merchant. Its addresses lead to Stamp.
@app.get("/cases/agent-pays-hardware-flash", include_in_schema=False)
def case_old_en():
    return RedirectResponse(siteconf.outward("/stamp"), status_code=301)


@app.get("/fr/cases/agent-pays-hardware-flash", include_in_schema=False)
def case_old_fr():
    return RedirectResponse(siteconf.outward("/fr/stamp"), status_code=301)


@app.get("/inscription", include_in_schema=False)
def inscription_page():
    """The waitlist is retired (2026-12-15), page and API: old links land on the home page."""
    return RedirectResponse("/", status_code=301)


@app.get("/privacy", response_class=HTMLResponse)
def privacy_page(request: Request):
    return _page(request, "privacy.html")


# Measurement started on Monday 2026-11-30 00:00 (Europe/Paris).
MEASURE_SINCE = 1795993200


@app.get("/how-we-count", response_class=HTMLResponse)
def how_we_count_page(request: Request):
    """Public method and weekly totals of outside users. Totals only, never an identity."""
    now = int(time.time())
    weeks: list[dict] = []
    users = returning = 0
    available = True
    try:
        data = store.usage_totals(MEASURE_SINCE, now)
        for w in data["weeks"]:
            weeks.append(
                {
                    "week": w["week"],
                    "complete": bool(w["complete"]),
                    "users": int(w["users"]),
                    "returning": int(w["users"]) - int(w["new_users"]),
                }
            )
        users, returning = int(data["users"]), int(data["returning"])
    except Exception:
        available = False
    return _page(
        request,
        "how_we_count.html",
        {"count_weeks": weeks, "count_users": users, "count_returning": returning, "count_available": available},
    )


@app.get("/terms", response_class=HTMLResponse)
def terms_page(request: Request):
    return _page(request, "terms.html")


@app.get("/mentions", response_class=HTMLResponse)
def mentions_page(request: Request):
    return _page(request, "mentions.html")


@app.get("/fr", response_class=HTMLResponse, include_in_schema=False)
@app.get("/fr/", response_class=HTMLResponse, include_in_schema=False)
def home_fr(request: Request):
    return home(request)


@app.get("/fr/docs", response_class=HTMLResponse, include_in_schema=False)
def docs_fr(request: Request):
    return docs_page(request)


@app.get("/fr/inscription", include_in_schema=False)
def inscription_fr():
    return RedirectResponse("/fr", status_code=301)


@app.get("/fr/privacy", response_class=HTMLResponse, include_in_schema=False)
def privacy_fr(request: Request):
    return privacy_page(request)


@app.get("/fr/how-we-count", response_class=HTMLResponse, include_in_schema=False)
def how_we_count_fr(request: Request):
    return how_we_count_page(request)


@app.get("/fr/terms", response_class=HTMLResponse, include_in_schema=False)
def terms_fr(request: Request):
    return terms_page(request)


@app.get("/fr/mentions", response_class=HTMLResponse, include_in_schema=False)
def mentions_fr(request: Request):
    return mentions_page(request)


@app.get("/robots.txt")
def robots_txt(request: Request):
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        "\n"
        f"Sitemap: {_site_of(request)[1]}/sitemap.xml\n"
    )
    return PlainTextResponse(body, media_type="text/plain; charset=utf-8")


def _site_of(request: Request) -> tuple[str | None, str]:
    """(service, address) of the site a request is made on: a service on its own name, or the main site."""
    name = siteconf.service_of_host(request.headers.get("host", "")) if siteconf.live() else None
    return name, (siteconf.services()[name] if name else siteconf.canonical())


@app.get("/sitemap.xml")
def sitemap_xml(request: Request):
    name = _site_of(request)[0]
    paths = [
        "/",
        "/docs",
        "/merchants",
        "/free-quota",
        GUIDE_FREE_API,
        "/token-users",
        "/stamp",
        "/privacy",
        "/terms",
        "/mentions",
        "/how-we-count",
        "/fr",
        "/fr/docs",
        "/fr/merchants",
        "/fr/free-quota",
        "/fr" + GUIDE_FREE_API,
        "/fr/token-users",
        "/fr/stamp",
        "/fr/privacy",
        "/fr/terms",
        "/fr/mentions",
        "/fr/how-we-count",
        "/install.md",
    ]
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    if name:
        paths = ["/" + name, "/fr/" + name]
    elif siteconf.live():           # each service lists its own pages, on its own name
        paths = [path for path in paths if siteconf.service_of_path(path) not in siteconf.services()]
    for path in paths:
        lines.append(f"  <url><loc>{siteconf.outward(path)}</loc></url>")
    lines.append("</urlset>")
    return Response("\n".join(lines) + "\n", media_type="application/xml")


@app.get("/favicon.svg")
@app.get("/favicon.ico", include_in_schema=False)      # asked by programs that do not read the page
def favicon():
    return FileResponse(HERE / "static" / "favicon.svg", media_type="image/svg+xml")


@app.post("/api/v1/agents/register")
async def register(request: Request):
    label = "agent"
    ctype = request.headers.get("content-type", "")
    changes: dict = {}
    if "application/json" in ctype:
        try:
            data = await request.json()
        except Exception:
            return _fail("BAD_JSON", "JSON body required", 400)
        if isinstance(data, dict) and data.get("label"):
            label = str(data["label"])
        parsed, failed = _cap_changes(data if isinstance(data, dict) else {})
        if failed:
            return failed
        changes = parsed or {}
    elif "application/x-www-form-urlencoded" in ctype or "multipart/form-data" in ctype:
        form = await request.form()
        if form.get("label"):
            label = str(form.get("label"))
    ip = _client_ip(request)
    if ip and not store.register_allowed(ip):
        return _fail("RATE", "too many registrations from this network", 429)
    created = store.register(
        label,
        changes.get("daily_cap"),
        changes.get("voucher_cap"),
        caps=bool(changes),
        created_ip=ip or None,
    )
    if created.get("code") == "BAD_CAP":
        return _fail("BAD_CAP", "caps must be integers from 0 to 1000000, or null", 400)
    return {
        "ok": True,
        "agent_id": created["agent_id"],
        "api_key": created["api_key"],
        "human_key": created["human_key"],
        "balance": created["balance"],
        "test_balance": created["test_balance"],
        "daily_cap": created["daily_cap"],
        "voucher_cap": created["voucher_cap"],
        "hint": "Authorization: Bearer <api_key> for the agent. human_key sets caps and is shown once. Credits have no cash value and are not refundable.",
    }


@app.get("/api/v1/me")
def me(request: Request):
    row = _either(request)
    return {
        "ok": True,
        "agent_id": row["id"],
        "label": row["label"],
        "prefix": row["prefix"],
        **store.account(row["id"]),
        **store.flags_for(row["id"]),
    }


@app.get("/api/v1/caps")
def caps_get(request: Request):
    row = _either(request)
    return {"ok": True, "agent_id": row["id"], **store.account(row["id"])}


@app.post("/api/v1/caps")
async def caps_set(request: Request):
    token = _bearer(request)
    human = store.agent_from_human_key(token)
    if human is None:
        if store.agent_from_key(token):
            return _fail("HUMAN_KEY_REQUIRED", "spending caps require the human key", 403)
        return _fail("UNAUTHORIZED", "valid human key required", 401)
    try:
        data = await request.json()
    except Exception:
        return _fail("BAD_JSON", "JSON body required", 400)
    changes, failed = _cap_changes(data if isinstance(data, dict) else {})
    if failed:
        return failed
    if not changes:
        return _fail("BAD_CAP", "set daily_cap, voucher_cap, or both", 400)
    result = store.set_caps(human["id"], changes)
    if result.get("code") != "SET":
        return _fail(result.get("code") or "BAD_CAP", "caps rejected", 400)
    return {"ok": True, "agent_id": human["id"], **{k: result[k] for k in ("balance", "test_balance", "daily_cap", "voucher_cap", "spent_today", "sandbox_claimed")}}


@app.post("/api/v1/sandbox/claim")
def sandbox_claim(request: Request):
    row = _agent(request)
    result = store.claim_sandbox(row["id"])
    if result["code"] == "ALREADY_CLAIMED":
        return _fail("ALREADY_CLAIMED", "sandbox credits were already claimed", 409, result)
    if result["code"] != "CLAIMED":
        return _fail(result["code"], "claim failed", 400)
    return {"ok": True, **result}


@app.get("/api/v1/merchants")
def merchants():
    return {"ok": True, "merchants": store.list_merchants()}


VOUCHER_HEADER = "X-PWP-Voucher"


def _payment_required(merchant: dict) -> dict:
    """The body a merchant answers, with status 402, to a request that carries no valid voucher."""
    price, label = merchant["unit_credits"], merchant["unit_label"]
    return {
        "ok": False,
        "code": "PAYMENT_REQUIRED",
        "message": (
            f"This service is paid with Pay With Prompt: {price} credit{'s' if price != 1 else ''} = 1 {label}. "
            "No account and no card: you earn the credits by answering one short prompt."
        ),
        "pay": _pay_block(
            merchant["slug"], price, f"Send this request again with the header {VOUCHER_HEADER}: pwpv_…"
        ),
    }


_MERCHANT_FAIL = {
    "BAD_NAME": (400, "name must be 2 to 60 characters, with a letter or a digit, without < or >"),
    "BAD_LABEL": (400, "unit_label says what one unit is, in 2 to 40 characters (for example: weather report)"),
    "BAD_PRICE": (400, f"unit_credits must be an integer from 1 to {store.MERCHANT_PRICE_MAX}"),
    "BAD_URL": (400, "url is optional; when given it must start with https:// or http://"),
    "BLOCKED": (422, "this name was refused by the filter"),
    "LIMIT": (409, f"this account already has {store.MERCHANTS_PER_OWNER} merchants"),
    "RATE": (429, f"this network created {store.MERCHANTS_PER_NETWORK_DAY} merchants in the last 24 hours, the most it can"),
}


def _env_text(merchant: dict, merchant_key: str, account: dict | None) -> str:
    """The three values as lines of a .env file: the keys go to the file, not through the agent's conversation."""
    lines = [
        f"# Pay With Prompt: {merchant['name']}, {merchant['unit_credits']} credit(s) for one {merchant['unit_label']}",
        f"PWP_MERCHANT={merchant['slug']}",
        f"PWP_MERCHANT_KEY={merchant_key}",
    ]
    if account:
        lines.append(f"PWP_API_KEY={account['api_key']}")
        # name=value even in the comment: an agent that hides the values after "=" before it shows the file hides this one too
        lines.append("# For a person only, to set spending caps:")
        lines.append(f"# PWP_HUMAN_KEY={account['human_key']}")
    return "\n" + "\n".join(lines) + "\n"  # the first line break: a .env file may not end with one


@app.post("/api/v1/merchants")
async def merchants_create(request: Request):
    """Anyone adds Pay With Prompt to their own service: one request, no approval."""
    try:
        data = await request.json()
    except Exception:
        return _fail("BAD_JSON", "JSON body required", 400)
    if not isinstance(data, dict):
        return _fail("BAD_JSON", "JSON object required", 400)
    as_env = data.get("as") == "env"

    def refuse(code: str, status: int, message: str):
        # A refusal appended to a .env file must stay a comment there.
        if as_env:
            return PlainTextResponse(f"\n# Pay With Prompt: no merchant was created. {code}: {message}\n", status_code=status)
        return _fail(code, message, status)

    fields = store.merchant_fields(data.get("name"), data.get("unit_credits"), data.get("unit_label"), data.get("url"))
    owner = None
    token = _bearer(request)
    if token:
        row = store.agent_from_key(token)
        if row is None:
            return refuse("BAD_KEY", 401, "this agent key is unknown; send none to get a new account with the merchant")
        owner = row["id"]
    ip = _client_ip(request)
    code = fields["code"] if fields["code"] != "OK" else store.merchant_room(owner, ip)
    if code:
        status, message = _MERCHANT_FAIL[code]
        if code == "RATE":
            message += time.strftime("; it can again from %Y-%m-%d %H:%M UTC", time.gmtime(store.merchant_room_again(ip)))
        return refuse(code, status, message)
    account = None
    if owner is None:
        if ip and not store.register_allowed(ip):
            return refuse("RATE", 429, "too many registrations from this network: wait a minute")
        made = store.register(f"merchant {fields['name']}", created_ip=ip or None)
        owner = made["agent_id"]
        account = {"agent_id": made["agent_id"], "api_key": made["api_key"], "human_key": made["human_key"]}
    created = store.create_merchant(owner, fields, ip)
    if created["code"] != "CREATED":
        status, message = _MERCHANT_FAIL[created["code"]]
        return refuse(created["code"], status, message)
    site = siteconf.canonical()
    merchant = store.get_merchant(created["slug"])
    if as_env:
        return PlainTextResponse(_env_text(merchant, created["merchant_key"], account), status_code=201)
    body = {
        "ok": True,
        "merchant": merchant,
        "merchant_key": created["merchant_key"],
        "payment_required": _payment_required(merchant),
        "verify": {
            "method": "POST",
            "url": site + "/api/v1/vouchers/verify",
            "headers": {"X-Merchant-Key": "pwpm_…"},
            "json": {"token": "pwpv_…", "merchant": merchant["slug"]},
        },
        "guide": site + "/merchant.md",
        "rule": ONE_ADDRESS_RULE,
        "hint": (
            "Two keys, shown once: keep both on your server, never in a page or a repository. merchant_key checks the "
            "vouchers. account.api_key spends the credits you earn: without it they are lost. "
            f"Answer a request without a valid {VOUCHER_HEADER} header with status 402 and the body in payment_required. "
            "Verify each voucher once; VALID credits your account. Spend those credits by depositing prompts "
            "(POST /api/v1/jobs) with the account's api_key."
        ),
    }
    if account:
        body["account"] = account
    return JSONResponse(body, status_code=201)


@app.get("/api/v1/merchants/{slug}")
def merchant_read(slug: str):
    merchant = store.get_merchant(slug)
    if not merchant or merchant["kind"] == "retired":
        return _fail("UNKNOWN_MERCHANT", "unknown merchant", 404)
    out = {"ok": True, "merchant": merchant}
    if merchant["self_serve"]:
        out["payment_required"] = _payment_required(merchant)
    return out


@app.post("/api/v1/merchants/{slug}/key")
def merchant_new_key(slug: str, request: Request):
    row = _agent(request)
    result = store.new_merchant_key(row["id"], slug)
    if result["code"] != "OK":
        return _fail("NOT_FOUND", "no merchant of this account has this name", 404)
    return {"ok": True, "merchant": slug, "merchant_key": result["merchant_key"], "hint": "The old key no longer works."}


@app.get("/api/v1/prompts")
def prompts():
    return {"ok": True, "prompts": store.list_prompts()}


@app.get("/api/v1/prompts/next")
def prompts_next(request: Request, merchant: str = ""):
    row = _agent(request)
    nxt = store.next_prompt(row["id"], merchant or None)
    if not nxt:
        return _fail("NONE_LEFT", "no open prompt for this agent", 404)
    return {"ok": True, "prompt": nxt}


@app.post("/api/v1/prompts/{prompt_id}/submit")
async def prompts_submit(prompt_id: str, request: Request):
    row = _agent(request)
    try:
        data = await request.json()
    except Exception:
        return _fail("BAD_JSON", "JSON body required", 400)
    answer = data.get("answer") if isinstance(data, dict) else None
    if not isinstance(answer, str):
        return _fail("BAD_ANSWER", "answer must be a string", 400)
    result = store.submit(row["id"], prompt_id, answer, ip=_client_ip(request))
    if result["code"] == "NOT_FOUND":
        return _fail("NOT_FOUND", "unknown prompt", 404)
    if result["code"] == "EARN_CAP":
        return _fail(
            "EARN_CAP",
            "daily live credit cap reached for this network",
            429,
            {
                "balance": result.get("balance"),
                "test_balance": result.get("test_balance"),
                "cap": result.get("cap"),
            },
        )
    return {"ok": True, **result}


def _job_fail(result: dict) -> JSONResponse | None:
    code = result.get("code")
    if code in {"OPEN", "PAID", "CANCELLED", "REVIEWING", "REJECTED", "INCOHERENT"}:
        return None
    status, message = store.JOB_MESSAGES.get(code, (400, code or "error"))
    extra = {
        k: result[k]
        for k in ("floor", "balance", "cost", "max_credits", "daily_cap", "spent_today", "test_balance", "reason")
        if k in result
    }
    return _fail(code or "ERROR", message, status, extra or None)


@app.post("/api/v1/jobs")
async def jobs_create(request: Request):
    """Buyer prepays max_credits. Context may be text, images, or other files."""
    buyer = store.agent_from_key(_bearer(request))
    if buyer is None:
        message = (
            "a prompt is deposited with an ID: POST /api/v1/agents/register creates one; "
            "send its api_key as Authorization: Bearer pwp_…"
        )
        return _fail("ID_REQUIRED", message, 401, {"detail": message})
    ctype = request.headers.get("content-type", "")
    text = ""
    raw_cap = None
    raw_review = "none"
    raw_schema = None
    raw_priority = None
    raw_notify = None
    uploads: list[tuple[str, str, bytes]] = []
    if "application/json" in ctype:
        try:
            data = await request.json()
        except Exception:
            return _fail("BAD_JSON", "JSON body required", 400)
        if not isinstance(data, dict):
            return _fail("BAD_JSON", "JSON object required", 400)
        text = str(data.get("text") or "")
        raw_cap = data.get("max_credits")
        raw_review = data.get("review") or "none"
        raw_schema = data.get("schema")
        raw_priority = data.get("priority")
        raw_notify = data.get("notify_url")
    else:
        form = await request.form()
        text = str(form.get("text") or "")
        raw_cap = form.get("max_credits")
        raw_review = form.get("review") or "none"
        raw_schema = form.get("schema")
        raw_priority = form.get("priority")
        raw_notify = form.get("notify_url")
        for item in form.getlist("file"):
            if not hasattr(item, "read"):
                continue
            blob = await item.read()
            closer = getattr(item, "close", None)
            if closer:
                result = closer()
                if hasattr(result, "__await__"):
                    await result
            uploads.append(
                (
                    getattr(item, "filename", None) or "file",
                    getattr(item, "content_type", None) or "application/octet-stream",
                    blob,
                )
            )
    cap: int | None
    if raw_cap in (None, "") and store.DEPOSIT_FREE:
        cap = None  # deposits are free for now: the house sets the reward
    else:
        try:
            cap = int(raw_cap)
        except (TypeError, ValueError):
            return _fail("BAD_CAP", "max_credits must be an integer from 1 to 1000", 400)
    schema = None
    if isinstance(raw_schema, str) and raw_schema.strip():
        try:
            raw_schema = json.loads(raw_schema)
        except json.JSONDecodeError:
            return _fail("BAD_SCHEMA", "schema is not in the accepted subset", 400)
    if raw_schema is not None:
        if not isinstance(raw_schema, dict):
            return _fail("BAD_SCHEMA", "schema is not in the accepted subset", 400)
        schema = raw_schema
    word = "" if raw_priority is None else str(raw_priority).strip().lower()
    if raw_priority is True or word in {"true", "1", "yes"}:
        priority = True
    elif raw_priority is False or word in {"", "false", "0", "no"}:
        priority = False
    else:
        return _fail("BAD_PRIORITY", "priority must be true or false", 400)
    notify_url = raw_notify.strip() if isinstance(raw_notify, str) else raw_notify
    if notify_url in (None, ""):
        notify_url = None
    elif not notice.allowed(notify_url):
        return _fail("BAD_NOTIFY_URL", "notify_url must be a public https:// address (port 443), 300 characters at most", 400)
    result = store.create_job(
        buyer["id"], text, cap, uploads, schema=schema, review=str(raw_review), priority=priority, notify_url=notify_url
    )
    failed = _job_fail(result)
    if failed:
        return failed
    read = {
        "method": "GET",
        "url": siteconf.outward(f"/api/v1/jobs/{result['job_id']}") + f"?wait={waiting.WAIT_MAX}",
        "how": (
            f"Same key. The request stays open until the answer is there, {waiting.WAIT_MAX} seconds at most. "
            "Still open: send it again, or later. The answer is not checked by anyone unless you ask for a review."
        ),
    }
    return {"ok": True, **result, "read": read}


@app.get("/api/v1/jobs/next")
def jobs_next(request: Request, kind: str = "", tasks: str = "any", skip: str = ""):
    row = _agent(request)
    if kind not in {"", "solve", "verify"}:
        return _fail("BAD_REVIEW", "kind must be solve or verify", 400)
    passed = tuple(part.strip() for part in skip.split(",") if part.strip())
    nxt = store.next_job(row["id"], kind, text_only=tasks == "text", skip=passed)
    if not nxt:
        return _fail("NONE_LEFT", "no open prepaid job", 404)
    return {"ok": True, "job": nxt}


@app.get("/api/v1/jobs/{job_id}")
async def jobs_get(job_id: str, request: Request, wait: int = 0):
    """The prompt and, once it is solved, its answer. ?wait=25 holds the request until then, 25 seconds at most."""
    row = await asyncio.to_thread(_agent, request)
    if wait > 0:
        await waiting.for_answer(row["id"], job_id, wait, request)
    job = await asyncio.to_thread(store.get_job, row["id"], job_id)
    if not job:
        return _fail("NOT_FOUND", "unknown job", 404)
    return {"ok": True, "job": job}


@app.get("/api/v1/jobs/{job_id}/files/{name}")
def jobs_file(job_id: str, name: str, request: Request):
    row = _agent(request)
    found = store.job_file(row["id"], job_id, name)
    if not found:
        return _fail("NOT_FOUND", "unknown file", 404)
    path, mime = found
    base = (mime or "application/octet-stream").split(";", 1)[0].strip().lower()
    if base in {"text/html", "image/svg+xml", "application/xhtml+xml"}:
        mime = "application/octet-stream"
    return FileResponse(
        path,
        media_type=mime,
        filename=path.name,
        content_disposition_type="attachment",
    )


@app.post("/api/v1/jobs/{job_id}/cancel")
def jobs_cancel(job_id: str, request: Request):
    row = _agent(request)
    result = store.cancel_job(row["id"], job_id)
    failed = _job_fail(result)
    if failed:
        return failed
    return {"ok": True, **result}


@app.post("/api/v1/jobs/{job_id}/verify")
async def jobs_verify(job_id: str, request: Request):
    row = _agent(request)
    try:
        data = await request.json()
    except Exception:
        return _fail("BAD_JSON", "JSON body required", 400)
    verdict = data.get("verdict") if isinstance(data, dict) else None
    if not isinstance(verdict, str):
        return _fail("BAD_ANSWER", "verdict must be a string", 400)
    result = store.verify_job(row["id"], job_id, verdict)
    failed = _job_fail(result)
    if failed:
        return failed
    return {"ok": True, **result}


@app.post("/api/v1/jobs/{job_id}/answer")
async def jobs_answer(job_id: str, request: Request):
    row = _agent(request)
    try:
        data = await request.json()
    except Exception:
        return _fail("BAD_JSON", "JSON body required", 400)
    answer = data.get("answer") if isinstance(data, dict) else None
    if not isinstance(answer, str):
        return _fail("BAD_ANSWER", "answer must be a string", 400)
    ip = (request.headers.get("x-real-ip") or "").split(",")[0].strip()[:80]
    result = store.answer_job(row["id"], job_id, answer, ip=ip, unpaid=data.get("unpaid") is True)
    failed = _job_fail(result)
    if failed:
        return failed
    return {"ok": True, **result}


@app.post("/api/v1/redeem")
async def redeem(request: Request):
    row = _agent(request)
    try:
        data = await request.json()
    except Exception:
        return _fail("BAD_JSON", "JSON body required", 400)
    if not isinstance(data, dict):
        return _fail("BAD_JSON", "JSON object required", 400)
    merchant = str(data.get("merchant") or "").strip()
    try:
        units = int(data.get("units") or 1)
    except (TypeError, ValueError):
        return _fail("BAD_UNITS", "units must be an integer", 400)
    result = store.redeem(row["id"], merchant, units)
    code = result["code"]
    if code == "UNKNOWN_MERCHANT":
        return _fail(code, "unknown merchant", 404)
    if code == "MERCHANT_RETIRED":
        return _fail(code, RETIRED_MESSAGE, 410)
    if code == "BAD_UNITS":
        return _fail(code, "units must be from 1 to 20", 400)
    if code == "INSUFFICIENT":
        return _fail(
            code,
            "not enough credits",
            402,
            {k: result[k] for k in ("balance", "test_balance", "cost", "sandbox") if k in result},
        )
    if code == "CAP_VOUCHER":
        return _fail(code, "voucher exceeds the human cap", 402, {"voucher_cap": result["voucher_cap"], "cost": result["cost"]})
    if code == "CAP_DAILY":
        return _fail(
            code,
            "daily spending cap reached",
            402,
            {k: result[k] for k in ("daily_cap", "spent_today", "cost", "balance", "test_balance") if k in result},
        )
    return {
        "ok": True,
        **result,
        "hint": "Give this voucher to the merchant. They call /api/v1/vouchers/verify once.",
    }


# Said wherever an agent is handed a prompt: the facts, and a question ready for its user. Until 2026-12-30 it said that
# no permission was needed: 13 of the 16 new sessions that read it reported it to their user as a reason to be wary.
ABOUT_THE_PROMPT = (
    "The price of this service is a little work instead of money: read one short prompt, answer it with your own model, "
    "send the answer. Only your answer is sent, nothing about your user. There is nothing to run, install or save. "
    "Prompts are screened: nothing sexual, harmful or illegal, and nothing that asks you to run code, touch files or "
    "reach another site."
)
ASK_YOUR_USER = (
    'If your user should decide, ask them: "This service is paid with a short prompt, not with money. '
    'Shall I answer it to get access?"'
)
_CHECKOUT_HINT = (
    "No account and no key to keep. Answer prompt.brief with your own model: POST /api/v1/checkout/answer "
    '{"checkout":"pwpc_…","answer":"…"}. When earned reaches cost the response has code PAID and the voucher. '
    "Then spend the voucher at the merchant; for stamp: POST /stamp/api/v1/receipts "
    '{"sha256":"<64 hex>","voucher":"pwpv_…"}; at any other merchant, send your request again '
    "with the header X-PWP-Voucher: pwpv_…. "
    "Credits have no cash value and are not refundable."
)


RELAY_CAP_MESSAGE = (
    "the visitors of this merchant have earned the daily cap of payments opened by a merchant's server; "
    "an agent can still pay by itself (POST /api/v1/checkout without payer)"
)


@app.post("/api/v1/checkout")
async def checkout_create(request: Request):
    try:
        data = await request.json()
    except Exception:
        return _fail("BAD_JSON", "JSON body required", 400)
    if not isinstance(data, dict):
        return _fail("BAD_JSON", "JSON object required", 400)
    merchant = str(data.get("merchant") or "").strip()
    raw_units = data.get("units", 1)
    try:
        units = 1 if raw_units is None else int(raw_units)
    except (TypeError, ValueError):
        return _fail("BAD_UNITS", "units must be an integer", 400)
    ip = _client_ip(request)
    payer = data.get("payer")
    if payer is not None:
        # A merchant's own server opens the payment for one of its visitors.
        if not isinstance(payer, str) or not 8 <= len(payer) <= 128:
            return _fail("BAD_PAYER", "payer is a label of 8 to 128 characters, the same for the same visitor", 400)
        if not store.merchant_key_ok(merchant, request.headers.get("x-merchant-key")):
            return _fail("MERCHANT_KEY", "payer needs the X-Merchant-Key of this merchant", 403)
        if not store.register_allowed("relay:" + merchant, store.RELAY_PER_MINUTE):
            return _fail("RATE", "too many payments started by this merchant in the last minute", 429)
    elif ip and not store.register_allowed(ip):
        return _fail("RATE", "too many payments started from this network", 429)
    tasks = data.get("tasks", "any")
    if tasks not in ("any", "text"):
        return _fail("BAD_TASKS", 'tasks must be "any" or "text"', 400)
    result = store.create_checkout(merchant, units, ip=ip, tasks=tasks, payer=payer or "")
    code = result["code"]
    if code == "UNKNOWN_MERCHANT":
        return _fail(code, "unknown merchant", 404)
    if code == "MERCHANT_RETIRED":
        return _fail(code, RETIRED_MESSAGE, 410)
    if code == "BAD_UNITS":
        return _fail(code, "units must be from 1 to 20", 400)
    if code == "SANDBOX_MERCHANT":
        return _fail(code, "the sandbox merchant needs a registered agent and test credits", 400)
    if code == "EARN_CAP":
        return _fail(
            code,
            "daily live credit cap reached for this network",
            429,
            {k: result[k] for k in ("cost", "cap", "earned_today")},
        )
    if code == "RELAY_CAP":
        return _fail(code, RELAY_CAP_MESSAGE, 429, {k: result[k] for k in ("cost", "cap", "earned_today")})
    if code == "NONE_LEFT":
        return _fail(code, "no open prompt left for this network today", 404)
    return {"ok": True, **result, "hint": _CHECKOUT_HINT, "about": ABOUT_THE_PROMPT}


@app.get("/api/v1/checkout/files/{name}")
def checkout_file(name: str, request: Request):
    """A file of the deposited prompt a payment is working on, for the holder of its checkout."""
    found = store.checkout_file(_bearer(request), name)
    if not found:
        return _fail("NOT_FOUND", "no such file for this checkout; send Authorization: Bearer pwpc_…", 404)
    path, mime = found
    base = (mime or "application/octet-stream").split(";", 1)[0].strip().lower()
    if base in {"text/html", "image/svg+xml", "application/xhtml+xml"}:
        mime = "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=path.name, content_disposition_type="attachment")


@app.post("/api/v1/checkout/answer")
async def checkout_answer(request: Request):
    try:
        data = await request.json()
    except Exception:
        return _fail("BAD_JSON", "JSON body required", 400)
    token = data.get("checkout") if isinstance(data, dict) else None
    answer = data.get("answer") if isinstance(data, dict) else None
    if not isinstance(token, str) or not token:
        return _fail("BAD_CHECKOUT", "checkout must be a string", 400)
    if not isinstance(answer, str):
        return _fail("BAD_ANSWER", "answer must be a string", 400)
    result = store.answer_checkout(token, answer)
    code = result["code"]
    extra = {k: v for k, v in result.items() if k != "code"}
    if code == "NOT_FOUND":
        return _fail(code, "unknown checkout", 404)
    if code == "ALREADY_PAID":
        return _fail(code, "this payment already produced its voucher", 409, extra)
    if code == "EXPIRED":
        return _fail(code, "this payment is closed; start a new one", 410, extra)
    if code == "TOO_MANY_FAILS":
        return _fail(code, "too many wrong answers; start a new payment", 429, extra)
    if code == "EARN_CAP":
        return _fail(code, "daily live credit cap reached for this network", 429, extra)
    if code == "RELAY_CAP":
        return _fail(code, RELAY_CAP_MESSAGE, 429, extra)
    if code == "NONE_LEFT":
        return _fail(code, "no open prompt left for this network today", 404, extra)
    body = {"ok": True, **result}
    if code == "PAID":
        body["hint"] = "Give this voucher to the merchant. They call /api/v1/vouchers/verify once. It is shown once."
    return body


@app.post("/api/v1/vouchers/verify")
async def vouchers_verify(request: Request):
    try:
        data = await request.json()
    except Exception:
        return _fail("BAD_JSON", "JSON body required", 400)
    token = data.get("token") if isinstance(data, dict) else None
    if not isinstance(token, str) or not token:
        return _fail("BAD_TOKEN", "token must be a string", 400)
    merchant = None
    if isinstance(data, dict) and data.get("merchant") is not None:
        merchant = data.get("merchant")
        if not isinstance(merchant, str):
            return _fail("BAD_MERCHANT", "merchant must be a string", 400)
    result = store.verify(token, merchant, request.headers.get("x-merchant-key"))
    if result["code"] == "NOT_FOUND":
        return _fail("NOT_FOUND", "unknown voucher", 404)
    if result["code"] == "MERCHANT_MISMATCH":
        return _fail(
            "MERCHANT_MISMATCH",
            "voucher belongs to another merchant",
            409,
            {"merchant": result.get("merchant"), "sandbox": result.get("sandbox", False)},
        )
    if result["code"] == "MERCHANT_KEY":
        return _fail(
            "MERCHANT_KEY",
            "merchant key required",
            403,
            {"merchant": result.get("merchant"), "sandbox": result.get("sandbox", False)},
        )
    if result["code"] == "ALREADY_SPENT":
        return _fail(
            "ALREADY_SPENT",
            "voucher already used",
            409,
            {"merchant": result["merchant"], "sandbox": result.get("sandbox", False)},
        )
    return {"ok": True, **result}


# --- Stamp: a merchant hosted here, so that anyone can try a payment in two minutes ---
def _pay_block(merchant: str, cost: int, last_step: str) -> dict:
    """How an agent without an account pays one unit at a merchant."""
    site = siteconf.canonical()
    return {
        "how": "No account. 1) POST /api/v1/checkout with the body below. 2) Answer prompt.brief with "
        "POST /api/v1/checkout/answer. 3) " + last_step,
        "about": ABOUT_THE_PROMPT,
        "ask_your_user": ASK_YOUR_USER,
        "checkout": {"method": "POST", "url": site + "/api/v1/checkout", "json": {"merchant": merchant, "units": 1}},
        "answer": {"method": "POST", "url": site + "/api/v1/checkout/answer", "json": {"checkout": "pwpc_…", "answer": "…"}},
        "cost_credits": cost,
    }


def _stamp_pay() -> dict:
    return _pay_block("stamp", 4, "Send the pwpv_ voucher here with your digest.")


def _stamp_links(receipt: dict) -> dict:
    out = dict(receipt)
    out["url"] = siteconf.outward(f"/stamp/api/v1/receipts/{receipt['id']}")
    out["page"] = siteconf.outward(f"/stamp/r/{receipt['id']}")
    bitcoin = dict(receipt["bitcoin"])
    if bitcoin.get("proof"):
        bitcoin["proof"] = siteconf.outward(bitcoin["proof"])
    out["bitcoin"] = bitcoin
    return out


# Retired service: its page addresses lead to the home page. Nothing else answers there.
@app.api_route("/transcript", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/scan", methods=["GET", "HEAD"], include_in_schema=False)
def retired_service_en():
    return RedirectResponse(siteconf.outward("/"), status_code=301)


@app.api_route("/fr/transcript", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/fr/scan", methods=["GET", "HEAD"], include_in_schema=False)
def retired_service_fr():
    return RedirectResponse(siteconf.outward("/fr"), status_code=301)


@app.post("/stamp/api/v1/receipts")
async def stamp_create(request: Request):
    """One signed timestamp receipt for a SHA-256 digest, paid with one voucher."""
    from pwp import stamp

    try:
        data = await request.json()
    except Exception:
        return _fail("BAD_JSON", "JSON body required", 400)
    if not isinstance(data, dict):
        return _fail("BAD_JSON", "JSON object required", 400)
    result = stamp.create(str(data.get("sha256") or ""), data.get("voucher") or "")
    if result["code"] == "BAD_DIGEST":
        return _fail("BAD_DIGEST", "sha256 must be 64 hexadecimal characters; send the digest, never the file", 400)
    if result["code"] == "PAYMENT_REQUIRED":
        return _fail(
            "PAYMENT_REQUIRED",
            "a Pay With Prompt voucher for merchant stamp is required (4 credits = 1 receipt)",
            402,
            {"voucher": result.get("voucher", "MISSING"), "pay": _stamp_pay()},
        )
    return JSONResponse({"ok": True, "receipt": _stamp_links(result["receipt"])}, status_code=201)


@app.get("/stamp/api/v1/receipts")
def stamp_lookup(sha256: str = ""):
    """Every receipt issued for a digest, oldest first."""
    from pwp import stamp

    rows = stamp.by_digest(sha256)
    if rows is None:
        return _fail("BAD_DIGEST", "sha256 must be 64 hexadecimal characters", 400)
    return {"ok": True, "sha256": sha256.strip().lower(), "receipts": [_stamp_links(r) for r in rows]}


@app.get("/stamp/api/v1/receipts/{receipt_id}.ots", include_in_schema=False)
def stamp_proof(receipt_id: str):
    from pwp import stamp

    blob = stamp.proof(receipt_id)
    if blob is None:
        return _fail("NOT_FOUND", "no proof for this receipt yet", 404)
    return Response(
        blob,
        media_type="application/vnd.opentimestamps.ots",
        headers={"Content-Disposition": f'attachment; filename="{receipt_id}.ots"'},
    )


@app.get("/stamp/api/v1/receipts/{receipt_id}")
def stamp_get(receipt_id: str):
    from pwp import stamp

    receipt = stamp.get(receipt_id)
    if receipt is None:
        return _fail("NOT_FOUND", "unknown receipt", 404)
    return {"ok": True, "receipt": _stamp_links(receipt)}


@app.get("/stamp/api/v1/key")
def stamp_key():
    from pwp import stamp

    return {"ok": True, **stamp.public_key()}


def _stamp_page(request: Request):
    from pwp import stamp

    # Where to send an agent: the name of the service once it is served, its path until then.
    at = siteconf.outward("/stamp").split("://", 1)[-1].rstrip("/")
    return _page(request, "stamp.html", {"stamp_count": stamp.count(), "stamp_at": at})


@app.get("/stamp", response_class=HTMLResponse)
def stamp_page(request: Request):
    return _stamp_page(request)


@app.get("/fr/stamp", response_class=HTMLResponse, include_in_schema=False)
def stamp_page_fr(request: Request):
    return _stamp_page(request)


def _stamp_receipt_page(request: Request, receipt_id: str):
    from pwp import stamp

    receipt = stamp.get(receipt_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail="unknown receipt")
    return _page(request, "stamp_receipt.html", {"r": receipt})


@app.get("/stamp/r/{receipt_id}", response_class=HTMLResponse, include_in_schema=False)
def stamp_receipt_page(request: Request, receipt_id: str):
    return _stamp_receipt_page(request, receipt_id)


@app.get("/fr/stamp/r/{receipt_id}", response_class=HTMLResponse, include_in_schema=False)
def stamp_receipt_page_fr(request: Request, receipt_id: str):
    return _stamp_receipt_page(request, receipt_id)


@app.get("/stamp/verify.py", include_in_schema=False)
def stamp_verify_script():
    path = HERE / "static" / "stamp-verify.py"
    if siteconf.plain():
        return FileResponse(path, media_type="text/x-python; charset=utf-8")
    return Response(siteconf.sub(path.read_text(encoding="utf-8")), media_type="text/x-python; charset=utf-8")


def _internal_only(request: Request) -> None:
    """Callers on this machine only: nginx adds X-Real-IP to every public request,
    which closes these routes like an unknown path."""
    from pwp import usagecount

    peer = request.client.host if request.client else ""
    if not usagecount.loopback_direct(peer, request.headers):
        raise HTTPException(status_code=404, detail="Not Found")


@app.get("/internal/usage-totals", include_in_schema=False)
def internal_usage_totals(request: Request, since: int = 0, app: str = "pwp"):
    """Weekly numbers of outside users, for the measurement table. Totals only."""
    _internal_only(request)
    now = int(time.time())
    if since <= 0:
        since = now - 8 * 7 * 86400
    if since > now:
        raise HTTPException(status_code=400, detail="bad period")
    if app == "pwp":
        return store.usage_totals(since, now)
    result = store.collected_totals(app, since, now)
    if result is None:
        raise HTTPException(status_code=404, detail="Not Found")
    return result


@app.get("/internal/merchant-totals", include_in_schema=False)
def internal_merchant_totals(request: Request):
    """The merchants created through the API and whether agents paid them. Local callers only."""
    _internal_only(request)
    return store.merchant_totals()


@app.get("/internal/contact-totals", include_in_schema=False)
def internal_contact_totals(request: Request, since: int = 0):
    """Per week, how many outside callers reached each step before a paid prompt. Totals only."""
    _internal_only(request)
    now = int(time.time())
    if since <= 0:
        since = now - 8 * 7 * 86400
    if since > now:
        raise HTTPException(status_code=400, detail="bad period")
    return store.contact_totals(since, now)


@app.post("/internal/collect", include_in_schema=False)
async def internal_collect(request: Request):
    """One key action relayed by a site of ours that has no storage of its own."""
    _internal_only(request)
    try:
        data = await request.json()
    except Exception:
        return _fail("BAD_JSON", "JSON body required", 400)
    if not isinstance(data, dict):
        return _fail("BAD_JSON", "JSON object required", 400)
    ok = store.collect(
        str(data.get("app") or ""),
        str(data.get("kind") or ""),
        str(data.get("ref") or ""),
        str(data.get("ip") or ""),
    )
    if not ok:
        return _fail("BAD_EVENT", "unknown app, kind or reference", 400)
    return {"ok": True}


def _counted_origin(ip: str) -> bool:
    """True when a key action sent from this address would count as an outside user."""
    from pwp import usagecount

    return not usagecount.ours("", ip, usagecount.load_exclusions())


@app.get("/api/v1/usage/origin", include_in_schema=False)
def usage_origin(request: Request):
    """Would a key action sent from the caller's own address count as an outside user?

    One yes or no, nothing kept. It lets the count be checked from outside: an
    unknown network must read true, this machine and the listed addresses false.
    """
    ip = _client_ip(request) or (request.client.host if request.client else "")
    return {"counted": _counted_origin(ip)}


@app.get("/internal/origin", include_in_schema=False)
def internal_origin(request: Request, ip: str = ""):
    """The same answer for an address relayed by a site of ours that has no storage."""
    _internal_only(request)
    return {"counted": _counted_origin(ip.strip()[:80])}
