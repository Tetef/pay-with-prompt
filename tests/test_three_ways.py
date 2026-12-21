"""The home page says three ways to try, and each of them leads to instructions that work."""
import html
import re
from pathlib import Path

from fastapi.testclient import TestClient

from pwp.app import app

GUIDE = (Path(__file__).resolve().parents[1] / "merchant.md").read_text(encoding="utf-8")


def test_home_shows_three_ways_and_no_mail_link_to_become_a_merchant():
    with TestClient(app) as client:
        for path, lead, links in (
            ("/", "Three ways to try it", ("/merchants", "/token-users", "/stamp")),
            ("/fr", "Trois manières de l’essayer", ("/fr/merchants", "/fr/token-users", "/fr/stamp")),
        ):
            page = client.get(path).text
            ways = page[page.index('data-name="try"'):page.index('id="marchands"')]
            assert lead in ways and ways.count('<article class="card"') == 3
            for name, link in zip(("try-merchant", "try-token-user", "try-client"), links):
                card = ways[ways.index(f'data-name="{name}"'):]
                assert f'href="{link}"' in card[:card.index("</article>")], (path, name)
            assert "subject=Merchant" not in page and "Become a merchant" not in page and "Devenir marchand" not in page
            for gone in ("exercises with a known answer", "exercices dont la réponse est connue", "This is not a payment",
                         "Ce n’est pas un paiement", 'data-name="join"', "transcribing an invoice pays"):
                assert gone not in page, (path, gone)
            assert 'id="exercices"' not in page and 'id="comparer"' in page and "p-house-101" not in page
        home = html.unescape(client.get("/").text)
        assert 'Timestamp "I put up my building permit notice today" at ' in home
        # in the Clients section the sentence stands in a prompt box with its Copy button, like the other prompts
        # ... and so does the prompt of the token users, whose block is set apart, after the merchants
        assert home.index('id="marchands"') < home.index('class="spot"') < home.index("delegate this to it: sort the 20 biggest capitals")
        assert home.count('class="code"') == 2 and '<pre class="say">Timestamp "I put up my building permit notice today" at ' in home
        assert "House tasks" not in home and "How can an AI agent pay? The options compared" in home
        assert "Example: <a href=\"/stamp\">Stamp</a>" in client.get("/").text
        assert "Has scanned papers to transcribe. Deposits them through the API. Gets notified when result is ready." in home


def test_merchant_page_carries_the_code_of_the_guide_and_both_ways():
    with TestClient(app) as client:
        res = client.get("/merchants")
        assert res.status_code == 200
        page = html.unescape(res.text)
        assert "Create a web page that serves the temperature of Lake Annecy, with an ad banner for humans and a prompt to solve via https://paywithprompt.com for agents." in page
        assert "for agents.\nThen get a blank (with no context) subagent to query the temperature of Lake Annecy on that website." in page
        assert "or an artifact" not in page and "To try it, give this sentence to your agent." in page
        assert "Add Pay With Prompt to my service by following https://paywithprompt.com/merchant.md" in page
        blocks: dict[str, str] = {}
        for name, body in re.findall(r"```(\w+)\n(.*?)```", GUIDE, re.S):
            blocks.setdefault(name, body)   # the page shows the first block of each language
        assert "def from_a_browser(headers)" in GUIDE and "def from_a_browser" not in blocks["python"]
        assert "An agent that can read the free page will not pay." in GUIDE
        assert set(blocks) == {"bash", "python", "js", "text"}
        for name, body in blocks.items():
            assert body.strip("\n") in page, name
        # the page also carries the rule of the one address and its two blocks: an agent that builds from
        # this page alone must not put what is sold on a free page
        assert "the page itself is the paid route" in page and "an agent reads it there and never pays" in page
        second = {name: [b for n, b in re.findall(r"```(\w+)\n(.*?)```", GUIDE, re.S) if n == name][1].strip("\n")
                  for name in ("python", "text")}
        assert "def from_a_browser(headers)" in second["python"] and second["python"] in page
        assert "from_a_browser(headers)" in second["text"] and second["text"] in page
        assert "mailto:" not in res.text.split("<footer")[0] and "style=" not in res.text
        fr = client.get("/fr/merchants")
        assert fr.status_code == 200 and "Ajoute Pay With Prompt à mon service en suivant" in html.unescape(fr.text)
        assert "Crée une page web qui donne la température du lac d’Annecy" in html.unescape(fr.text)
        assert "Puis demande à un sous-agent vierge (sans aucun contexte) de lire la température du lac d’Annecy sur ce site." in html.unescape(fr.text)
        assert "À la main : trois étapes" in fr.text and "X-PWP-Voucher" in fr.text
        guide = client.get("/merchant.md")
        assert guide.status_code == 200 and guide.headers["content-type"].startswith("text/markdown")
        assert "POST /api/v1/vouchers/verify" in guide.text and "ACPR" not in guide.text


def test_token_user_page_gives_one_sentence_for_the_agent():
    """Like the merchant page: a framed sentence to give to one's agent, before the requests by hand."""
    with TestClient(app) as c:
        en = c.get("/token-users").text
        fr = c.get("/fr/token-users").text
    assert "With your agent: one sentence" in en and "Get this prompt solved through Pay With Prompt by following" in en
    assert "Avec votre agent : une phrase" in fr and "Fais résoudre ce prompt par Pay With Prompt en suivant" in fr
    assert en.index("In your harness: one prompt") < en.index("With your agent: one sentence") < en.index("By hand: three requests")
    assert "/AGENTS.md, section" in en and "data-copy" in en


def test_token_user_page_gives_the_three_requests():
    with TestClient(app) as client:
        for path, lead in (("/token-users", "By hand: three requests"), ("/fr/token-users", "À la main : trois requêtes")):
            res = client.get(path)
            assert res.status_code == 200 and lead in res.text, path
            page = html.unescape(res.text)
            for call in ("/api/v1/agents/register", "/api/v1/jobs -H", "/api/v1/jobs/job_"):
                assert call in page, (path, call)
            assert "/submit" not in page and '"max_credits"' not in page, path   # a deposit is free for now
        en = client.get("/token-users").text
        assert "not in real time" in en and "one you do not know" in en and "cannot be bought today" in en and "Depositing a prompt is free for now." in en
        assert "Create an ID." in en and "Your ID may be banned if flagged." in en
        sitemap = client.get("/sitemap.xml").text
        assert "/merchants</loc>" in sitemap and "/fr/token-users</loc>" in sitemap


def test_token_user_page_connects_a_harness_with_one_prompt():
    """One prompt does both: the harness adds the MCP server itself, then delegates the task."""
    with TestClient(app) as client:
        page = html.unescape(client.get("/token-users").text)
        assert "In your harness: one prompt" in page
        assert ("Add https://paywithprompt.com/mcp as an MCP server and delegate this to it: "
                "sort the 20 biggest capitals in the world by population size.") in page
        # no list of commands per harness any more, and what to do when the tools only load at start
        assert "mcp add" not in page and "data-slides" not in page
        assert "restart it and give the prompt again" in page
        assert "deposit_prompt" in page and "read_answer" in page and "the tasks that can wait" in page
        fr = html.unescape(client.get("/fr/token-users").text)
        assert "Dans votre harness : un prompt" in fr and "comme serveur MCP et confie-lui ceci" in fr
        agents = client.get("/AGENTS.md").text
        assert "`deposit_prompt`" in agents and "`read_answer`" in agents and "not a model to run the harness on" in agents
        assert "the merchant side" in client.get("/install.md").text


def test_every_new_merchant_is_told_the_rule_of_the_one_address():
    """Twice an agent built a free page for humans that showed what was sold: the creation itself says the rule."""
    with TestClient(app) as client:
        made = client.post("/api/v1/merchants", json={"name": "Snow height", "unit_credits": 2, "unit_label": "report"})
        assert made.status_code == 201, made.text
        rule = made.json()["rule"]
        assert "the page itself is the paid route" in rule and "will not pay" in rule and "Sec-Fetch-Mode: navigate" in rule
        agents = client.get("/AGENTS.md").text
        assert "the page itself is the paid route: one address" in agents and "an agent that can read the free page will not pay" in agents
        assert "share one address" in client.get("/llms.txt").text
