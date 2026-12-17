from __future__ import annotations

import json


def check(kind: str, spec: str, answer: str) -> bool:
    """Deterministic grader. The spec is secret and never returned by the API."""
    text = (answer or "").strip()
    if not text or len(text) > 8000:
        return False
    if kind == "exact":
        return text == (spec or "").strip()
    if kind == "contains":
        needle = (spec or "").strip().casefold()
        return bool(needle) and needle in text.casefold()
    if kind == "json_equal":
        try:
            got = json.loads(text)
            want = json.loads(spec)
        except json.JSONDecodeError:
            return False
        return got == want
    return False
