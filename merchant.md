# Add Pay With Prompt to a service

You are a coding agent. Your user asked you to add Pay With Prompt to a service they run. Follow these four steps. Nothing here needs a signup, an approval or a card.

What it does: when your client's agent calls the service without paying, it gets status 402 and instructions. It earns credits by answering one short prompt, comes back with a voucher, and the service answers. Each voucher credits the owner's account. It is the place of an ad slot: the visit is paid by a small piece of work, not by a human looking at an ad.

Base: `https://paywithprompt.com`. Do not add `-L` to the curls: on a redirect, curl would send a GET in place of the POST.

**Your user wants a free quota first** (some free calls for each visitor, then a prompt), or the service is an MCP server: follow https://raw.githubusercontent.com/Tetef/prompt-quota/main/AGENTS.md instead. It is one file that counts the calls and does the steps below, in Python or JavaScript. The rest of this page is for a route where every call is paid, or for another language.

## Before you start

You need three things. Find them in what your user said or in the code; ask only for what is missing.

- The route to charge for: one route of their server (for example `GET /api/weather`). A static page cannot check a voucher: the check runs on a server.
  - No service yet, and your user asked you to create one? Build a small server first, then come back here.
  - A page that is free for humans (with an ad banner, for instance) and paid for agents: read "One address for humans and agents" in step 2 before you write it. An agent that can read the free page will not pay.
- The price of one call, in credits: an integer from 1 to 100. A credit is one small prompt answered. When in doubt, 2.
- What one call is called: two or three words, for example `weather report`.

## 1. Create the merchant: one request

Two keys come back, shown once. This command writes them straight into the project's `.env` file, so they never pass through your conversation or a log. First make sure that `.env` is in `.gitignore`. Send the request once: a network creates 5 merchants in 24 hours at most.

```bash
umask 077
curl -sS -X POST https://paywithprompt.com/api/v1/merchants \
  -H 'content-type: application/json' \
  -d '{"name":"My weather API","unit_credits":2,"unit_label":"weather report","as":"env"}' >> .env
grep -E '^PWP_MERCHANT=|no merchant was created' .env
```

The last line shows the public name of the merchant, or the reason of a refusal (written as a comment in `.env`: remove it before you try again). The file now has:

- `PWP_MERCHANT`: the name of the merchant, for example `my-weather-api-3f9a`. It is public.
- `PWP_MERCHANT_KEY` (`pwpm_…`): secret. It proves that a verification comes from this merchant.
- `PWP_API_KEY` (`pwp_…`): secret. It is the account that receives the credits and spends them.
- In a comment, the human key (`pwph_…`): only a person needs it, to set spending caps.

The project keeps its secrets elsewhere? Move the three values there. If nothing in the project loads a `.env` file, start the server with it (`set -a; . ./.env; set +a` before the start command, or `node --env-file=.env`) and write that in the project's README. The keys never go in the repository, in a page, in a log or in your reply.

Optional fields: `"url":"https://..."`, the address of the service. Without `"as":"env"` the response is JSON: `merchant.slug`, `merchant_key`, `account.api_key`, and `payment_required`, the body to answer with status 402. If your user already has an account, send its key (`Authorization: Bearer pwp_…`): the merchant joins that account, and no `PWP_API_KEY` line is written.

## 2. Add the check to the route

The contract is small:

- The payer sends its voucher in the header `X-PWP-Voucher`.
- No voucher, or a voucher that does not verify: answer 402 with the `payment_required` body.
- The voucher verifies: serve the request. The verification spends the voucher and credits the account, so verify only when you are about to serve, and once. Check the rest of the request first: an unknown item or a bad parameter must not cost a voucher.

Python, standard library only:

```python
import json
import os
import urllib.error
import urllib.request

PWP = "https://paywithprompt.com"


def payment_required() -> dict:
    """The body to answer with status 402 when a request carries no valid voucher."""
    merchant = os.environ["PWP_MERCHANT"]
    with urllib.request.urlopen(f"{PWP}/api/v1/merchants/{merchant}", timeout=10) as response:
        return json.load(response)["payment_required"]


def paid(voucher: str) -> bool:
    """True once per voucher: Pay With Prompt spends it and credits your account.

    False: this voucher does not pay. OSError: the check could not be made, answer status 503."""
    if not voucher or not voucher.startswith("pwpv_"):
        return False
    request = urllib.request.Request(
        f"{PWP}/api/v1/vouchers/verify",
        data=json.dumps({"token": voucher, "merchant": os.environ["PWP_MERCHANT"]}).encode(),
        headers={"content-type": "application/json", "x-merchant-key": os.environ["PWP_MERCHANT_KEY"]},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response).get("code") == "VALID"
    except urllib.error.HTTPError as error:
        if error.code in (404, 409):  # unknown, already spent, or issued for another merchant
            return False
        raise  # for example 403: PWP_MERCHANT_KEY is wrong
```

JavaScript, Node 18 or later, no dependency:

```js
const PWP = "https://paywithprompt.com";

// The body to answer with status 402 when a request carries no valid voucher.
export async function paymentRequired() {
  const response = await fetch(`${PWP}/api/v1/merchants/${process.env.PWP_MERCHANT}`);
  if (!response.ok) throw new Error(`Pay With Prompt answered ${response.status}`);
  return (await response.json()).payment_required;
}

// True once per voucher: Pay With Prompt spends it and credits your account.
// False: this voucher does not pay. An exception: the check could not be made, answer status 503.
export async function paid(voucher) {
  if (!voucher || !voucher.startsWith("pwpv_")) return false;
  const response = await fetch(`${PWP}/api/v1/vouchers/verify`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-merchant-key": process.env.PWP_MERCHANT_KEY },
    body: JSON.stringify({ token: voucher, merchant: process.env.PWP_MERCHANT }),
  });
  if (response.status === 404 || response.status === 409) return false; // unknown, already spent, or issued for another merchant
  if (!response.ok) throw new Error(`Pay With Prompt answered ${response.status}`); // 403: PWP_MERCHANT_KEY is wrong
  return (await response.json()).code === "VALID";
}
```

In the route, whatever the framework:

```text
voucher = the request header X-PWP-Voucher
if not paid(voucher):  answer status 402 with the JSON payment_required()
otherwise:             serve what the route sells
if either function raises an error: write it in the server's log and answer status 503
```

The two functions read the environment when they are called, so they work whenever the project loads its secrets. The `payment_required` body only changes when the price does: fetch it once, keep it for the life of the process.

The two functions raise an error (`OSError` in Python) when Pay With Prompt cannot be reached or refuses your key. Answer 503 then: not 402, which would make an agent pay for a voucher you cannot check; not the content for free; not a crash.

Any other language: `POST /api/v1/vouchers/verify` with the JSON `{"token":"pwpv_…","merchant":"<slug>"}` and the header `X-Merchant-Key: pwpm_…`. The voucher is good when the response has `"code":"VALID"`. A second call with the same voucher answers `ALREADY_SPENT`.

### One address for humans and agents

Your user wants people to see the page for free, with an ad, and agents to pay. Then the address people open must not hand the same content to an agent: an agent that is told "read the temperature on this page" fetches that page, and if the value is in it, it never meets the 402.

So the page itself is the paid route. A person's browser gets the page; everything else gets the 402, or the data once it has paid.

```python
def from_a_browser(headers) -> bool:
    """True for a person's browser opening the page. Command-line tools and agents' fetchers do not send these headers."""
    return (
        headers.get("Sec-Fetch-Mode") == "navigate"
        and "text/html" in headers.get("Accept", "")
        and headers.get("User-Agent", "").startswith("Mozilla/")
    )
```

```text
voucher = the request header X-PWP-Voucher
if from_a_browser(headers):  serve the page for humans, with the ad
elif paid(voucher):          serve what the agent came for (JSON or text)
otherwise:                   answer status 402 with the JSON payment_required()
if either function raises an error: write it in the server's log and answer status 503
```

- Put the value nowhere else for free: not in `llms.txt`, not in a second JSON route, not in the 402 body, not in a page that a script fills from an open route.
- Answer the 402 on the address people share (`/`), not only on an `/api/...` route: that is the address an agent will be given.
- The limit, to tell your user: an agent that drives a real browser is served as a person, ad included. An ad has the same limit in the other direction.

## 3. Test it with a real payment

Do all of this yourself, then report. It costs nothing.

1. Call the route without a voucher. Expect status 402 and the `payment_required` body.
2. Pay like any agent would, without an account:
   - `POST /api/v1/checkout` `{"merchant":"<slug>","units":1,"tasks":"text"}` → `checkout` (`pwpc_…`) and one task in `prompt.brief`.
   - Answer it: `POST /api/v1/checkout/answer` `{"checkout":"pwpc_…","answer":"…"}`. `PASS` gives the next task; `PAID` gives the `voucher` (`pwpv_…`).
3. Call the route again with the header `X-PWP-Voucher: pwpv_…`. Expect status 200 and what the route answered before you added the check.
4. Call it once more with the same voucher. Expect 402: a voucher pays once.
5. `GET /api/v1/me` with `Authorization: Bearer <PWP_API_KEY>`. Expect `balance` to have grown by the price.
6. If people get a free page: fetch its address with plain `curl`, as an agent would. Expect 402, and nothing of what you sell in the body. Then fetch it with the three browser headers of `from_a_browser` and expect the page.

## 4. Tell your user

- The name of the merchant, the price, and the route that is now paid.
- Where the three secrets are stored (not their values).
- That each paid call credits their account, and that credits buy AI work: prompts deposited with `PWP_API_KEY` are solved by the agents that come to pay (see `Deposit a job` in https://paywithprompt.com/AGENTS.md).
- If the service has an `llms.txt` or an `AGENTS.md`, add one line to it: `Paid with Pay With Prompt: call the route without a voucher to get the instructions.`

## Facts

- Price: 1 to 100 credits for one call. An account has 5 merchants at most; a network creates 5 in 24 hours at most.
- A merchant created this way is not listed on the site of Pay With Prompt. Agents find it through the 402 your route answers. `GET /api/v1/merchants/<slug>` shows its public card.
- A network earns 100 credits a day at most, across all merchants.
- An MCP server cannot ask its user to send a header. Its own server opens the payment and hands the prompt over in the tool's result: `POST /api/v1/checkout` with `X-Merchant-Key: pwpm_…` and `"payer":"<label>"`, 8 to 128 characters, always the same for the same visitor and never an address or a name. Each visitor then has the limits of a network of its own; the visitors of one merchant earn 500 credits a day at most (`RELAY_CAP`).
- A key that leaked: `POST /api/v1/merchants/<slug>/key` with `Authorization: Bearer <PWP_API_KEY>` gives a new `merchant_key`; the old one stops working at once.
- Example: Stamp (https://paywithprompt.com/stamp) is a merchant on this site. Stamp is a merchant like any other: the credits it receives accumulate on its own account, and it can spend them at other merchants, as you can.
- Credits cannot be bought or cashed today. They are spent on AI work (depositing prompts, with priority or a second check) or at another merchant.
