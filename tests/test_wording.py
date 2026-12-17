"""Sentences that had drifted, found by reading every English page on 2026-12-09."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_llms_txt_sends_french_readers_to_the_french_pages():
    assert "French pages: https://paywithprompt.com/fr\n" in _read("llms.txt")


def test_install_md_has_no_stray_step_number_and_an_english_example_name():
    text = _read("install.md")
    assert not re.search(r"^3\. Spend the voucher", text, re.M)
    assert "mon-agent" not in text and "mon-agent" not in _read("sdk/js/pwp.mjs")


def test_agents_md_names_every_tool_of_the_mcp_server():
    tools = set(re.findall(r'"name": "([a-z_]+)"', _read("src/pwp/mcp_server.py")))
    assert len(tools) == 13, sorted(tools)
    text = _read("AGENTS.md")
    assert not [t for t in sorted(tools) if f"`{t}`" not in text]


def test_agents_md_names_the_example_merchant_in_one_section_only():
    text = _read("AGENTS.md")
    start = text.index("## Example: Stamp")
    end = text.index("\n## ", start + 1)
    outside = text[:start] + text[end:]
    assert "Stamp" not in outside, outside[outside.index("Stamp") - 80:outside.index("Stamp") + 80]
    assert "Stamp is a merchant like any other" in text[start:end]


def test_no_placeholder_written_as_an_html_tag_in_a_page():
    # "<merchant>" typed as is in a page is an unknown tag: the browser shows nothing in its place.
    for page in sorted((ROOT / "src" / "pwp" / "templates").glob("*.html")):
        text = page.read_text(encoding="utf-8")
        for tag in ("<merchant>", "<marchand>", "<slug>", "<name>", "<id>"):
            assert tag not in text, f"{page.name}: write {tag} as &lt;…&gt;"
