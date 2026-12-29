"""The page of the module prompt-quota, and the documents that lead to it."""
import html
from pathlib import Path

from fastapi.testclient import TestClient

from pwp.app import app

REPO = "https://github.com/Tetef/prompt-quota"


def test_the_page_opens_in_both_languages_with_the_sentence_for_an_agent():
    with TestClient(app) as client:
        for path, lead, sentence in (
            ("/free-quota", "A free quota, then a prompt", f"With {REPO}, give each visitor of my API 20 free calls a day"),
            ("/fr/free-quota", "Un quota gratuit, puis un prompt", f"Avec {REPO}, donne à chaque visiteur de mon API 20 appels gratuits par jour"),
        ):
            res = client.get(path)
            page = html.unescape(res.text)
            assert res.status_code == 200 and f"<h1>{lead}</h1>" in page and sentence in page, path
            assert "app = quota.mcp(mcp)" in page and "voucher" not in page.lower()
            assert path in client.get("/sitemap.xml").text
            merchants = html.unescape(client.get(path.replace("free-quota", "merchants")).text)
            assert f'href="{path}"' in merchants and sentence in merchants
        assert "free-quota" in client.get("/llms.txt").text and REPO in client.get("/llms-full.txt").text


def test_the_documents_for_agents_name_the_module_and_the_relay():
    root = Path(__file__).resolve().parents[1]
    guide, rules = (root / "merchant.md").read_text(encoding="utf-8"), (root / "AGENTS.md").read_text(encoding="utf-8")
    assert "prompt-quota/main/AGENTS.md" in guide and REPO in rules
    assert "`RELAY_CAP`" in guide and "`RELAY_CAP`" in rules
