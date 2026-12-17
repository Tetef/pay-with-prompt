"""The top menu names the three sides, not the example services."""
import re

from fastapi.testclient import TestClient

from pwp.app import app


def _menu(text):
    nav = text[text.index('<header class="nav">'):text.index("</header>")]
    return re.findall(r"<li><a href=\"([^\"]+)\"[^>]*>([^<]+)</a></li>", nav)


def test_menu_has_token_users_and_no_example_service():
    with TestClient(app) as client:
        en = _menu(client.get("/").text)
        assert [label for _href, label in en] == ["How it works", "Merchants", "Token users", "Clients", "Docs"]
        assert ("/#client", "Clients") in en
        assert ("/token-users", "Token users") in en and ("/merchants", "Merchants") in en and ("/docs", "Docs") in en
        fr = _menu(client.get("/fr").text)
        assert [label for _href, label in fr] == ["Principe", "Marchands", "Utilisateurs de tokens", "Clients", "Documentation"]
        assert ("/fr#client", "Clients") in fr
        assert ("/fr/token-users", "Utilisateurs de tokens") in fr and ("/fr/merchants", "Marchands") in fr and ("/fr/docs", "Documentation") in fr
        home = client.get("/").text
        assert "Connect my agent" not in home and "Brancher mon agent" not in client.get("/fr").text
        assert 'id="client"' in home and "Clients: try Stamp, a micro-service that uses Pay With Prompt" in home
        assert 'id="depot"' in home and "Token users: get your prompts solved" in home
        assert "A token user gets access to an AI API that costs less than a model API (free for now)." in home
        assert "It gets access to an AI API that costs less than a model API (free for now)." in home
        french = client.get("/fr").text
        assert "Un utilisateur de tokens obtient un accès à une API d’IA qui coûte moins cher qu’une API de modèle (gratuit pour l’instant)." in french
        assert "Il obtient un accès à une API d’IA qui coûte moins cher qu’une API de modèle (gratuit pour l’instant)." in french
        # Stamp is the example, reachable from the page itself
        assert 'href="/stamp"' in home and "ranscript" not in home
