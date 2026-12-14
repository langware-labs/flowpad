"""The share card of the app matches the website, and the app asks not to be listed in search.

A link to the hub (app.flowpad.ai) pasted into Facebook, LinkedIn or X is rendered from the tags of the page
shell, ``ui/index.html``. They must carry the website's title, sentence and picture: a crawler does not run the
app, and it does not load a picture whose address has no domain. ``robots.txt`` allows crawling on purpose --
``noindex`` is only honoured on a page a crawler is allowed to fetch.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SHELL = (REPO_ROOT / "ui" / "index.html").read_text(encoding="utf-8")

SENTENCE = "Flowpad is a shared workspace for people and AI agents."


def _meta(attribute: str, key: str) -> list[str]:
    """Every ``content`` of the shell's ``<meta {attribute}="{key}" ...>`` tags."""
    tags = re.findall(r"<meta\b[^>]*>", SHELL, flags=re.DOTALL)
    wanted = [tag for tag in tags if re.search(rf'{attribute}="{re.escape(key)}"', tag)]
    return [re.search(r'content="([^"]*)"', tag, flags=re.DOTALL).group(1) for tag in wanted]


def test_the_share_card_carries_the_website_title():
    assert _meta("property", "og:title") == ["Flowpad. A shared workspace for people and AI agents."]


def test_the_share_card_and_the_page_carry_the_website_sentences():
    assert _meta("name", "description") == [
        f"{SENTENCE} Anything that needs a person shows up as one line in the team stream, with its context attached."
    ]
    assert _meta("property", "og:description") == [
        f"{SENTENCE} Anything that needs a person shows up as one line in the team stream, "
        "with the session, Claude's summary and the context packed into it."
    ]


def test_the_share_picture_is_a_full_address():
    assert _meta("property", "og:image") == ["https://flowpad.ai/og-image-2026-12.png"]
    assert _meta("name", "twitter:card") == ["summary_large_image"]


def test_the_card_is_not_credited_to_another_address():
    assert _meta("property", "og:url") == []


def test_the_app_asks_not_to_be_listed_and_lets_crawlers_read_that():
    assert _meta("name", "robots") == ["noindex"]
    robots = (REPO_ROOT / "ui" / "public" / "robots.txt").read_text(encoding="utf-8")
    assert robots.split() == ["User-agent:", "*", "Allow:", "/"]


def test_the_tab_title_is_unchanged():
    assert re.findall(r"<title>([^<]*)</title>", SHELL) == ["Flowpad"]


def test_the_package_summary_is_the_same_sentence():
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["description"] == SENTENCE
