"""What the connect-data-source skill pins about its own content.

The index checks every skill shares (rows resolve, no orphan file, the description
triggers) are its row in `test_skill_routing_shared.py`.

This test pins the ground rules. They are inlined into every mode file on
purpose (the skillit structure rubric: "cross-cutting ground rules are inlined
redundantly, at the top of every file they govern"), which only works if they
cannot drift apart silently.
"""
from __future__ import annotations

from pathlib import Path

SKILL_DIR = (
    Path(__file__).resolve().parents[2]
    / "flow_sdk/system_projects/flowpad_assistant/.claude/skills/connect-data-source"
)


def test_every_mode_file_inlines_the_ground_rules():
    for mode in sorted((SKILL_DIR / "modes").glob("*.md")):
        text = mode.read_text(encoding="utf-8")
        assert "Ground rules (inline by design)" in text, f"{mode.name} lost its ground rules"
        # The two that cause wrong answers rather than untidy ones.
        assert "poll_now" in text, f"{mode.name} must say poll_now is not proof"
        assert "never widen" in text.lower() or "never raise a timeout" in text.lower(), mode.name
