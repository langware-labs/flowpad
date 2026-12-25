"""Hardcoded-secret shapes in text. Only the KIND of a match is ever reported, never the match."""
from __future__ import annotations

import re
from typing import Iterator

#: A substring every pattern's match contains: a line with none is skipped unscanned.
SECRET_MARKERS = ("sk-", "gh", "AKIA", "xox", "_live_", "AIza", "-----BEGIN", "://")
SECRET_PATTERNS = [
    ("anthropic-key", re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai-key", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{32,}")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack-token", re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}")),
    ("stripe-live-key", re.compile(r"\b[sr]k_live_[A-Za-z0-9]{20,}")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("private-key-block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("url-with-password", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@'\"]+:[^\s@/'\"$]{3,}@([^\s/:'\"]+)")),
]
#: Words that mark a match as a placeholder or a test double, not a leak.
PLACEHOLDER = re.compile(
    r"\$\{|<[^>]+>|x{4,}|changeme|example|your[_-]|fake|dummy|not-a-real|placeholder|redacted|test", re.I
)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "example.com", "example.org", "host"}
#: A line this long is minified or generated: its matches are noise, not leaks.
MAX_SECRET_LINE = 1000


def scan_lines(lines: list[str]) -> Iterator[tuple[int, str]]:
    """``(line number, kind)`` for every line that holds a secret."""
    for number, line in enumerate(lines, 1):
        if len(line) > MAX_SECRET_LINE or not any(marker in line for marker in SECRET_MARKERS):
            continue
        for kind, pattern in SECRET_PATTERNS:
            found = pattern.search(line)
            if not found or PLACEHOLDER.search(found.group(0)):
                continue
            if kind == "url-with-password" and found.group(1).lower() in LOCAL_HOSTS:
                continue  # a local dev default (postgres:postgres@localhost) is not a leaked secret
            if kind.endswith(("-key", "-token")) and not re.search(r"\d", found.group(0)):
                continue  # real keys are random; an all-letter token is prose
            yield number, kind
            break
