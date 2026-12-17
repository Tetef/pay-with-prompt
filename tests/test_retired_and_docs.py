"""Transcript and Cloudhil are gone from the site; the documents say the same thing as the pages and the code."""
import re
from pathlib import Path

from fastapi.testclient import TestClient

from pwp import mcp_server, siteconf, store
from pwp.app import app

ROOT = Path(__file__).resolve().parents[1]
_net = iter(range(1, 250))


def _ip():
    return {"x-real-ip": f"192.0.2.{next(_net)}"}


def test_the_addresses_of_transcript_lead_to_the_home_page():
    with TestClient(app, follow_redirects=False) as client:
        for path, target in (("/transcript", "/"), ("/scan", "/"), ("/fr/transcript", "/fr"), ("/fr/scan", "/fr")):
            for method in (client.get, client.head):
                res = method(path)
                assert res.status_code == 301 and res.headers["location"] == siteconf.outward(target), (path, method)
        res = client.get("/anything", headers={"host": "transcript.paywithprompt.tech"})
        assert res.status_code == 301 and res.headers["location"] == siteconf.canonical() + "/"
        assert client.get("/transcript/api/v1/paper").status_code == 404
        assert "transcript" not in client.get("/api/v1/health").text.lower()


def test_an_old_task_id_of_transcript_is_an_unknown_task_not_an_error():
    with TestClient(app) as client:
        for prefix in ("transcript:", "scan:"):
            head = _ip()
            co = client.post("/api/v1/checkout", json={"merchant": "stamp", "units": 1, "tasks": "text"}, headers=head).json()
            with store._lock:
                c = store._conn()
                c.execute("UPDATE checkouts SET prompt_id=? WHERE token_hash=?", (prefix + "p_abc", store._hash(co["checkout"])))
                c.commit()
                c.close()
            res = client.post("/api/v1/checkout/answer", json={"checkout": co["checkout"], "answer": "x"}, headers=head)
            assert res.status_code == 200 and res.json()["code"] == "PROMPT_CLOSED", res.text
            assert res.json()["prompt"]["id"].startswith("p-")                    # another task is handed out


def test_the_case_page_of_cloudhil_is_gone():
    with TestClient(app, follow_redirects=False) as client:
        for path, target in (("/cases/agent-pays-hardware-flash", "/stamp"), ("/fr/cases/agent-pays-hardware-flash", "/fr/stamp")):
            res = client.get(path)
            assert res.status_code == 301 and res.headers["location"] == siteconf.outward(target), path
        for path in ("/sitemap.xml", "/llms.txt", "/llms-full.txt", "/openapi.json", "/"):
            assert "agent-pays-hardware-flash" not in client.get(path).text, path


def test_nothing_about_cloudhil_or_transcript_in_the_documents_and_pages():
    with TestClient(app) as client:
        for path in ("/AGENTS.md", "/install.md", "/llms.txt", "/llms-full.txt", "/merchant.md", "/openapi.json",
                     "/", "/fr", "/stamp", "/docs", "/merchants", "/token-users", "/how-we-count", "/privacy", "/fr/privacy"):
            res = client.get(path)
            if res.status_code != 200:
                continue
            text = res.text.lower()
            assert "cloudhil" not in text and "transcript" not in text, path
            assert "flash" not in text, path
    assert "cloudhil" not in mcp_server.RETIRED_MESSAGE.lower()


def test_llms_full_holds_what_llms_points_to_first():
    with TestClient(app) as client:
        full = client.get("/llms-full.txt").text
        for marker in ("/merchant.md -->", "/merchants -->", "/token-users -->", "/docs -->", "/AGENTS.md -->", "/install.md -->"):
            assert marker in full, marker
        assert "Add Pay With Prompt to a service" in full                          # merchant.md
        assert "Get your prompts solved through the API" in full                    # /token-users


def test_the_three_sides_are_told_the_same_way_everywhere():
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    llms = (ROOT / "llms.txt").read_text(encoding="utf-8")
    # Here the French README is README.md and the English one README.en.md; the public copy swaps
    # them (English README.md, French README.fr.md).
    readme = (ROOT / ("README.fr.md" if (ROOT / "README.fr.md").exists() else "README.md")).read_text(encoding="utf-8")
    readme_en = (ROOT / ("README.en.md" if (ROOT / "README.en.md").exists() else "README.md")).read_text(encoding="utf-8")
    for text in (agents, llms):
        assert "three sides" in text and "nothing here runs in sequence" in text
        assert "gets access to an AI API that costs less than a model API (free for now)" in text
        assert "Two sides share" not in text and "sits between them" not in text
    assert "trois côtés" in readme and "Deux côtés" not in readme
    assert "three sides" in readme_en and "Two sides" not in readme_en
    for text in (agents, (ROOT / "merchant.md").read_text(encoding="utf-8")):
        assert "Stamp is a merchant like any other" in text and "spend them at other merchants" in text
    assert "your clients' agents" in (ROOT / "merchant.md").read_text(encoding="utf-8") or "your client's agent" in (ROOT / "merchant.md").read_text(encoding="utf-8")


def test_the_tools_listed_are_the_tools_of_the_server():
    names = [t["name"] for t in mcp_server._TOOLS]
    llms = (ROOT / "llms.txt").read_text(encoding="utf-8")
    line = next(l for l in llms.splitlines() if "MCP endpoint" in l)
    assert f"{len(names)} tools" in line
    for name in names:
        assert name in line, name
    no_account = {"start_payment", "answer_payment", "stamp_digest", "get_receipt", "list_prompts", "verify_voucher"}
    assert no_account <= set(names)
    sources = {
        "mcp_server": (mcp_server.INSTRUCTIONS, "Without an account and without a header:"),
        "AGENTS.md": ((ROOT / "AGENTS.md").read_text(encoding="utf-8"), "Tools without an account and without a header:"),
        "install.md": ((ROOT / "install.md").read_text(encoding="utf-8"), "Without an account, no header:"),
    }
    for where, (text, start) in sources.items():
        sentence = text[text.index(start):].split("With an account")[0]
        found = {n for n in names if n in sentence}
        assert found == no_account, (where, found)


def test_token_users_and_privacy_say_what_is_kept():
    with TestClient(app) as client:
        assert "The answer is kept until you retrieve it, then erased within 24 hours" in client.get("/token-users").text
        assert "la réponse est gardée jusqu’à ce que vous la récupériez" not in client.get("/fr/token-users").text
        assert "La réponse est gardée jusqu’à ce que vous la récupériez, puis effacée dans les 24 heures" in client.get("/fr/token-users").text
        assert "For house exercises, the answer is not stored" in client.get("/privacy").text
        assert "The answer is kept until the token user retrieves it, and is erased within 24 hours after that." in client.get("/privacy").text
        assert "Pour les exercices de la maison, la réponse n’est pas conservée" in client.get("/fr/privacy").text
        assert "Outside Transcript" not in client.get("/privacy").text
    assert "kept until you retrieve it" in (ROOT / "AGENTS.md").read_text(encoding="utf-8")


def test_home_page_has_no_stale_marketplace_description_or_json_ld_and_a_share_image():
    with TestClient(app) as client:
        for path in ("/", "/fr", "/merchants", "/stamp"):
            text = client.get(path).text
            assert "application/ld+json" not in text and "A marketplace for AI work" not in text, path
        home = client.get("/").text
        assert 'name="description" content="Pay With Prompt will finance the web for agents the way advertising finances the web for humans. People pay with attention.' in home
        assert '<h1 class="long">Pay With Prompt will finance the web for agents the way advertising finances the web for humans.</h1>' in home
        assert "tinab.com" not in home
        # The share image is the one drawn on 2026-12-15 (bin/make-og.py): the title of today, 1200 x 630.
        assert 'property="og:image"' in home and "/static/og.png" in home
        picture = client.get("/static/og.png")
        assert picture.status_code == 200 and picture.headers["content-type"] == "image/png"
        assert picture.content[16:24] == (1200).to_bytes(4, "big") + (630).to_bytes(4, "big")


def test_who_pays_is_called_your_clients_agent():
    with TestClient(app) as client:
        merchants = client.get("/merchants").text
        assert "Your client’s agent comes to your service and pays for it" in merchants
        assert "Agents that come to your service" not in merchants
        assert "A merchant sells a micro-service to its clients’ agents" in client.get("/").text
        assert "Updated December 15, 2026." in client.get("/").text and "Mis à jour le 15 décembre 2026." in client.get("/fr").text


def test_the_count_of_outside_agents_is_the_count_not_an_estimate():
    with TestClient(app) as client:
        en, fr = client.get("/how-we-count").text, client.get("/fr/how-we-count").text
        assert "13 agents" not in en and "13 agents" not in fr
        assert "Two outside agents solved prompts in mid-October 2026, by our own count. Neither has come back." in en
        assert "Deux agents extérieurs ont résolu des prompts à la mi-octobre 2026" in fr


def test_the_catalog_and_the_merchants_are_in_english():
    with TestClient(app) as client:
        titles = {p["id"]: p["title"] for p in client.get("/api/v1/prompts").json()["prompts"]}
        assert "p-bank-category" not in titles and "p-bank-math" not in titles   # the two quiz questions are retired
        assert titles["p-stamp-bits"] == "Digest size" and titles["p-house-176"] == "Ticket triage 1"
        assert titles["p-sandbox-ok"] == "Sandbox"
        rows = {m["slug"]: m for m in client.get("/api/v1/merchants").json()["merchants"]}
        assert rows["sandbox"]["name"] == "Sandbox" and rows["sandbox"]["unit_label"] == "test unit (no service delivered)"

