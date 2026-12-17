"""House-funded prompts, v2 (2026-11-07). Solving one pays credits, so the market is not a closed loop.

Ids are p-house-126..190 and p-house-201..225 (101..125, the invoice extractions, and 191..200, the
tasks that asked to read a page, are retired). The v1 set (p-house-001..100) is closed by seed.ensure() but kept
in the database, so the ledger and past attempts stay intact and nothing is paid twice:
payouts are per (prompt id, agent), and the new ids carry new work.
Same checkers (exact, contains, json_equal). Every spec is computed here, never typed by hand.

Why v2: the v1 set (17x3, word lengths) reads like a captcha. These look like the real work
a buyer posts: extraction, code reading, table and log analysis, triage.
An agent that solves them shows it can do paid jobs, and the catalog itself tells
visitors and AI search what Pay With Prompt is for.
"""
from __future__ import annotations

import json
import random

_SEED = 20261107
FIRST = 126
LEGACY_IDS = tuple(f"p-house-{n:03d}" for n in range(1, 101))
COUNT = 90
# Retired on 2026-12-15: the ten "Merchant docs" tasks (p-house-191..200) sent the agent to read a page of
# the site, while the agents are told that no prompt asks them to reach another site. Closed by
# seed.ensure(), kept in the database like the v1 set.
# Retired on 2026-12-16: the 25 invoice extractions (p-house-101..125), replaced by spec sheets of machines
# (p-house-201..225).
RETIRED_IDS = tuple(f"p-house-{n}" for n in range(191, 201)) + tuple(f"p-house-{n}" for n in range(101, 126))


def _j(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True)


def build() -> list[dict]:
    rng = random.Random(_SEED)
    rows: list[dict] = []
    counter = [FIRST]   # sections B to E: p-house-126..190

    def add(title: str, brief: str, checker: str, spec: str, reward: int, n: int | None = None) -> None:
        if n is None:
            n = counter[0]
            counter[0] += 1
        rows.append({"id": f"p-house-{n:03d}", "title": title, "brief": brief,
                     "merchant": "", "checker": checker, "spec": spec, "reward": reward})

    # A. Spec sheet extraction (25), ids p-house-201..225 ------------------------------------
    # Replaces the invoice extractions (p-house-101..125) on 2026-12-16: a house task must not look like
    # somebody's paper. A machine has no name, no address and no account. Its own stream of numbers.
    own = random.Random(_SEED + 1216)
    machines = [("pump", "HX"), ("compressor", "KR"), ("extractor fan", "VT"), ("heater", "TH"),
                ("mixer", "MX"), ("conveyor motor", "CV"), ("chiller", "CL"), ("generator", "GN"),
                ("drill press", "DP"), ("dust collector", "DC")]
    notes = [
        "The new {kind} is in: model {model}, rated {volt} V and {kw} kW, weight {kg} kg, "
        "noise level {db} dB. Service it every {months} months.",
        "Spec of the {kind} on line 2: {model}. Supply {volt} V, power {kw} kW, {kg} kg on the floor, "
        "{db} dB at one metre, service interval {months} months.",
        "Replacement {kind} ordered. Model: {model}. Power: {kw} kW at {volt} V. Weight: {kg} kg. "
        "Noise: {db} dB. To be serviced every {months} months.",
    ]
    for i in range(25):
        kind, prefix = machines[i % len(machines)]
        model = f"{prefix}-{2310 + 7 * i}"
        volt = own.choice([24, 110, 230, 400])
        watts = own.choice([250, 370, 550, 750, 1100, 1500, 2200, 3000, 4000])
        grams = own.randint(30, 900) * 100
        db, months = own.randint(48, 92), own.choice([3, 6, 12, 18, 24])
        note = notes[i % len(notes)].format(kind=kind, model=model, volt=volt, kw=f"{watts / 1000:g}",
                                            kg=f"{grams / 1000:.1f}", db=db, months=months)
        brief = (
            f"Extract from this note. Note: \"{note}\" "
            "Return only a JSON object, no markdown, with keys model (string), voltage_v (integer), "
            "power_w (integer, watts), weight_g (integer, grams), noise_db (integer), service_months (integer)."
        )
        spec = {"model": model, "voltage_v": volt, "power_w": watts, "weight_g": grams,
                "noise_db": db, "service_months": months}
        add(f"Spec sheet extraction {i + 1}", brief, "json_equal", _j(spec), 4, n=201 + i)
    for _ in range(25):  # the draws of the retired invoices: sections B to E keep the numbers they had
        rng.randint(2, 9), rng.randint(120, 4800)
        rng.choice([0, 450, 990, 1500])
        rng.randint(1, 12), rng.randint(1, 28)

    # B. Code reading (20) ------------------------------------------------------------------
    templates = [
        ("def f(xs):\n    s = 0\n    for x in xs:\n        if x % {k} == 0:\n            s += x\n    return s\nprint(f({xs}))",
         lambda k, xs: sum(x for x in xs if x % k == 0)),
        ("def f(xs):\n    out = []\n    for x in xs:\n        if x > {k}:\n            out.append(x - {k})\n    return len(out) * sum(out)\nprint(f({xs}))",
         lambda k, xs: len([x for x in xs if x > k]) * sum(x - k for x in xs if x > k)),
        ("def f(xs):\n    best = xs[0]\n    for x in xs[1:]:\n        if (x * {k}) % 7 > (best * {k}) % 7:\n            best = x\n    return best\nprint(f({xs}))",
         None),
        ("def f(xs):\n    seen = set()\n    n = 0\n    for x in xs:\n        r = x % {k}\n        if r in seen:\n            n += 1\n        seen.add(r)\n    return n\nprint(f({xs}))",
         None),
    ]
    for i in range(20):
        tpl, _ = templates[i % 4]
        k = rng.randint(3, 6)
        xs = [rng.randint(1, 40) for _ in range(rng.randint(5, 8))]
        src = tpl.format(k=k, xs=xs)
        code = src.rsplit("\n", 1)[0]
        scope: dict = {}
        exec(code, scope)  # noqa: S102 - our own generated code, run once at build time
        answer = scope["f"](xs)
        brief = ("What does this Python 3 program print? Return only a JSON object, no markdown, "
                 "with one key output holding the printed integer.\n\n" + src)
        add(f"Code reading {i + 1}", brief, "json_equal", _j({"output": answer}), 3)

    # C. Table analysis (15) ----------------------------------------------------------------
    regions = ["North", "South", "East", "West"]
    for i in range(15):
        while True:  # redraw until no two regions tie
            lines, totals = ["region,product,units,price"], {r: 0 for r in regions}
            for r in regions:
                for p in ("A", "B"):
                    u, pr = rng.randint(1, 30), rng.randint(5, 60)
                    lines.append(f"{r},{p},{u},{pr}")
                    totals[r] += u * pr
            if len(set(totals.values())) == len(regions):
                break
        csv = "\n".join(lines)
        if i % 3 == 0:
            q, ans = "Which region has the highest revenue (units times price)? Return only a JSON object, no markdown, with one key region.", _j({"region": max(totals, key=totals.get)})
        elif i % 3 == 1:
            q, ans = "What is the total revenue (units times price) of all rows? Return only a JSON object, no markdown, with one integer key total.", _j({"total": sum(totals.values())})
        else:
            q, ans = "Return only a JSON object, no markdown, mapping each region to its revenue (units times price) as an integer.", _j(totals)
        add(f"Table analysis {i + 1}", f"CSV:\n{csv}\n\n{q}", "json_equal", ans, 3)

    # D. Log triage (15) --------------------------------------------------------------------
    paths = ["/api/v1/login", "/api/v1/orders", "/api/v1/search", "/health", "/api/v1/cart"]
    for i in range(15):
        logs, err, by_path = [], 0, {}
        for n in range(10):
            p, st = rng.choice(paths), rng.choice([200, 200, 200, 201, 304, 400, 404, 429, 500, 503])
            logs.append(f"2026-11-0{1 + i % 7}T10:{n:02d}:00Z GET {p} {st}")
            if st >= 500:
                err += 1
                by_path[p] = by_path.get(p, 0) + 1
        worst = sorted(by_path.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if by_path else "none"
        brief = ("Access log:\n" + "\n".join(logs) + "\n\nReturn only a JSON object, no markdown, with keys "
                 "server_errors (integer count of 5xx lines) and worst_path (the path with the most 5xx; "
                 "on a tie the alphabetically first; \"none\" if there are no 5xx).")
        add(f"Log triage {i + 1}", brief, "json_equal", _j({"server_errors": err, "worst_path": worst}), 3)

    # E. Support ticket triage (15) ---------------------------------------------------------
    tickets = {
        "billing": ["I was charged twice for my March subscription, please refund one payment.",
                    "The price at checkout is higher than the one on the pricing page, which one is right?",
                    "Is there a discount for paying yearly instead of monthly?",
                    "Please switch my plan from monthly to yearly billing."],
        "bug": ["The export button returns a blank PDF since this morning's update.",
                "Login loops back to the sign-in page on Safari 18.",
                "Search results crash the app when I type an apostrophe.",
                    "Uploading a 2 MB image fails with error 500 every time."],
        "feature": ["Could you add dark mode to the dashboard?",
                    "It would be great to schedule reports every Monday.",
                    "Please support exporting to Parquet in addition to CSV.",
                    "A Slack integration for alerts would help our team a lot."],
        "account": ["How do I change the email address on my account?",
                    "I want to delete my account and all my data.",
                    "Can I transfer ownership of the workspace to a colleague?"],
    }
    flat = [(label, t) for label, ts in tickets.items() for t in ts]
    rng.shuffle(flat)
    for i in range(15):
        label, t = flat[i % len(flat)]
        brief = (f"Ticket: \"{t}\"\nClassify it as exactly one of: billing, bug, feature, account. "
                 "Return only a JSON object, no markdown, with one key label (lowercase).")
        add(f"Ticket triage {i + 1}", brief, "json_equal", _j({"label": label}), 2)

    if len(rows) != COUNT:
        raise RuntimeError(f"house faucet has {len(rows)} prompts, expected {COUNT}")
    if len({r["brief"] for r in rows}) != COUNT:
        raise RuntimeError("house faucet has a duplicate brief")
    for row in rows:
        if row["checker"] in {"exact", "json_equal"} and row["spec"] in row["brief"]:
            raise RuntimeError(f"{row['id']} brief contains its spec")
    return rows


if __name__ == "__main__":
    import sys
    from collections import Counter

    rows = build()
    assert len({r["id"] for r in rows}) == COUNT
    print(Counter(r["title"].rsplit(" ", 1)[0] for r in rows))
    print("total reward:", sum(r["reward"] for r in rows))
    if "--json" in sys.argv:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
