"""Stamp looks like a site of its own, and is tried by giving one sentence to an agent."""
import re

from fastapi.testclient import TestClient

from pwp.app import app


def _pages(client):
    return {path: client.get(path).text for path in ("/stamp", "/fr/stamp")}


def test_stamp_has_its_own_look():
    with TestClient(app) as client:
        for path, text in _pages(client).items():
            assert 'href="/static/stamp.css' in text and 'data-service="stamp"' in text, path
            # nothing of the look of Pay With Prompt: its style sheet, its fonts, its script, its menu, its picture
            for foreign in ("/static/style.css", "/fonts/", "/static/site.js", 'class="nav"', "og.png", "/favicon.svg"):
                assert foreign not in text, (path, foreign)
            assert "style=" not in text and "<style" not in text, path          # the policy allows neither
            assert re.findall(r"<script[^>]*>", text) == ['<script src="/static/stamp.js?v=3" defer>'], path
            assert 'href="/static/stamp-favicon.svg"' in text
        css = client.get("/static/stamp.css")
        assert css.status_code == 200 and "url(" not in css.text and "@import" not in css.text
        assert client.get("/static/stamp-favicon.svg").status_code == 200
        script = client.get("/static/stamp.js").text
        assert "fetch(" not in script and "clipboard" in script              # it only copies the sentence


def test_stamp_is_tried_by_an_agent_not_by_hand():
    with TestClient(app) as client:
        pages = _pages(client)
        en, fr = pages["/stamp"], pages["/fr/stamp"]
        assert "To try it, give this to your agent" in en
        assert re.search(r'<p class="say" id="prompt-text">Timestamp "I put up my building permit notice today" at [a-z./]+</p>', en)
        assert "Pour l’essayer, donnez ceci à votre agent" in fr
        assert re.search(r'<p class="say" id="prompt-text">Horodate « J’ai affiché mon permis de construire aujourd’hui » sur [a-z./]+</p>', fr)
        for path, text in pages.items():
            # no trial by hand: no form, no field, no shell commands to copy
            for manual in ("<input", "<textarea", "<form", "curl ", "stamp-try", "sha256sum"):
                assert manual not in text, (path, manual)
            # what the agent that reads the page needs, in the page itself
            assert "/stamp/api/v1/receipts</code>" in text and "HTTP 402" in text and "pwpv_" in text, path
            assert 'id="essai"' in text                                          # links to the trial still land
        # a test agent asked whether the quotation marks are part of the text: the page says they are not
        assert "between the quotation marks, without the marks" in en and "entre les guillemets, sans les guillemets" in fr
        assert "What a receipt does not say" in en and "Ce qu’un reçu ne dit pas" in fr

