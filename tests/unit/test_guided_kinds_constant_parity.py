"""The guided-step vocabulary of a journey's ``graph.json``.

The frontend owns it (``ts_sdk/src/entities/journey/journey-step.ts``): the shipped
journeys must use the current spelling, and the TS runtime set must match its union type.

# do not increase timeout without approval
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


_REPO_ROOT = Path(__file__).resolve().parents[2]
_TS_STEP_FILE = _REPO_ROOT / "ts_sdk" / "src" / "entities" / "journey" / "journey-step.ts"

# TypeScript:  export const GUIDED_PRESENT_KINDS: ReadonlySet<string> = new Set([...])
_TS_RE = r"^export const {name}[^=]*=\s*new Set(?:<[^>]*>)?\(\s*\[(.*?)\]"

_MEMBER_RE = re.compile(r"""['"]([^'"]+)['"]""")


def _members(path: Path, pattern: str, name: str, lang: str) -> set[str]:
    text = path.read_text(encoding="utf-8")
    match = re.search(pattern.format(name=name), text, re.MULTILINE | re.DOTALL)
    if not match:
        pytest.fail(f"{lang} {name} declaration not found in {path}")
    return set(_MEMBER_RE.findall(match.group(1)))


def test_shipped_journeys_use_waitFor():
    """The three shipped journeys carry the current spelling — there is no
    compatibility path, so an unconverted `await` is a broken journey."""
    import json

    base = _REPO_ROOT / "flow_sdk" / "system_projects" / "flowpad_assistant" / "agentic-assets" / "journey"
    seen = 0
    for graph in sorted(base.glob("*/graph.json")):
        doc = json.loads(graph.read_text(encoding="utf-8"))
        for node in doc.get("nodes", []):
            if node.get("node_type") != "guided_step":
                continue
            data = node.get("node_data") or {}
            assert "await" not in data, f"{graph.parent.name}:{node['id']} still uses the retired `await`"
            assert data.get("waitFor"), f"{graph.parent.name}:{node['id']} has no waitFor"
            seen += 1
    assert seen >= 15, f"expected the shipped guided steps, found {seen}"


def test_typescript_act_kinds_match_the_union_type():
    """The TS runtime Set and the `JourneyActKind` union must not drift either —
    they are two declarations of the same vocabulary in one file."""
    text = _TS_STEP_FILE.read_text(encoding="utf-8")
    union = re.search(r"export type JourneyActKind\s*=(.*?);", text, re.DOTALL)
    assert union, "JourneyActKind union not found"
    union_members = set(_MEMBER_RE.findall(union.group(1)))
    set_members = _members(_TS_STEP_FILE, _TS_RE, "GUIDED_ACT_KINDS", "TypeScript")
    assert union_members == set_members, (
        f"JourneyActKind union vs GUIDED_ACT_KINDS drift: "
        f"only in union={sorted(union_members - set_members)!r} "
        f"only in set={sorted(set_members - union_members)!r}"
    )
