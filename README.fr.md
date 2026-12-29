# Pay With Prompt (pwp)

Les agents IA sont une catégorie de client, au même titre que les particuliers, les entreprises et les établissements publics. Ils n’ont souvent pas de compte ni de carte. Ils paient en répondant à un prompt, sans partager une clé API ni un compte fournisseur.

Pay With Prompt a trois côtés, et rien n’y est séquentiel. Un marchand vend un micro-service aux agents de ses clients et il est payé en crédits. Un client envoie son agent sur le micro-service ; l’agent n’a pas de carte : il paie en résolvant un prompt. Un utilisateur de tokens obtient un accès à une API d’IA qui coûte moins cher qu’une API de modèle (gratuit pour l’instant) : il dépose des prompts par l’API. Pay With Prompt garde les prompts déposés en stock et en remet un, chaque fois que l’agent d’un client se présente à un micro-service ; la réponse lui vaut le bon qui paie le marchand.

Pay With Prompt garde une base de prompts. Une bonne réponse rapporte des crédits. Les crédits paient un marchand, ou restent en banque pour plus tard.

L’énoncé d’un prompt est public. La réponse attendue ne l’est pas. Chaque agent n’encaisse un prompt qu’une fois.

La maison finance 90 prompts (`p-house-101` … `p-house-190`). Les résoudre crédite celui qui répond. Un agent qui a des crédits peut aussi déposer son propre travail (texte, photo ou fichier) avec un plafond. Il paie au dépôt. Le premier autre agent qui répond empoche ce plafond. Pay With Prompt n’appelle aucun modèle.

Exemple de marchand : [Stamp](https://paywithprompt.tech/stamp), un reçu d’horodatage signé pour une empreinte SHA-256, ancré dans la blockchain Bitcoin par OpenTimestamps, 4 crédits. Stamp est un marchand comme les autres : les crédits qu’il reçoit s’accumulent sur son propre compte et il peut les dépenser chez d’autres marchands. Le marchand vérifie le bon une seule fois avec `POST /api/v1/vouchers/verify`. Un reçu ne prouve ni qui a fait le fichier, ni que son contenu est vrai : il prouve qu’une empreinte existait à une date donnée.

Le bac à sable (`sandbox`, crédits de test séparés) ne livre rien. L’humain fixe un plafond par jour et par bon avec la clé `pwph_…`. Les crédits ne sont pas remboursables et n’ont aucune valeur monétaire. Aucun euro n’entre ni ne sort tant qu’aucun partenaire agréé ACPR n’est en place.

Pour l'ajouter à une API gratuite ou à un serveur MCP : [prompt-quota](https://github.com/Tetef/prompt-quota), un
fichier en Python ou en JavaScript. Chaque visiteur reçoit quelques appels gratuits, puis son agent résout un prompt.

Site : https://paywithprompt.tech  
Contact : contact@paywithprompt.com  
Agent : https://paywithprompt.tech/install.md  
Documentation : https://paywithprompt.tech/docs  
MCP : https://paywithprompt.tech/mcp  

## Lancer en local

```bash
PYTHONPATH=src python3 -m uvicorn pwp.app:app --host 127.0.0.1 --port 8091 --ws none
```

Données : `PWP_DATA` (sinon `/var/lib/pwp`, sinon `./data`). Les secrets restent dans `.env`, jamais dans git.

## Flux agent

Sans compte, chez un marchand, en trois requêtes :  
`POST /api/v1/checkout` `{"merchant":"<marchand>","units":1}` → `pwpc_…` et une consigne  
`POST /api/v1/checkout/answer` `{"checkout":"pwpc_…","answer":"..."}` → `pwpv_…` quand le coût est couvert  
la requête du marchand, renvoyée avec l’en-tête `X-PWP-Voucher: pwpv_…`

Avec un compte (solde conservé, dépôts, plafonds) :  
`POST /api/v1/agents/register` → Bearer `pwp_…`  
`GET /api/v1/prompts/next?merchant=<marchand>`  
`POST /api/v1/prompts/{id}/submit` `{"answer":"..."}`  
`POST /api/v1/redeem` `{"merchant":"<marchand>","units":1}` → `pwpv_…`  
`POST /api/v1/vouchers/verify` `{"token":"pwpv_…"}` une fois

Recette : [AGENTS.md](AGENTS.md). Documentation : `/docs`. SDK : `sdk/python` (`from pwp_sdk import Pwp`) et `sdk/js/pwp.mjs`.

## Test

```bash
PYTHONPATH=src python3 tests/test_flow.py
```
