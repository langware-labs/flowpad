"""What the cred-scan skill pins about its own content: the phases, their inlined
ground rules, the tiers and how a bundle is written.

The index checks every skill shares (rows resolve, no orphan file, the description
triggers) are its row in `test_skill_routing_shared.py`.
"""
from __future__ import annotations

from pathlib import Path

SKILL_DIR = (
    Path(__file__).resolve().parents[2]
    / "flow_sdk/system_projects/flowpad_assistant/.claude/skills/cred-scan"
)
INDEX = SKILL_DIR / "SKILL.md"


def test_the_three_phases_run_in_order():
    # Numbered files are the scan's phases; `test.md` is its own command (`cred-scan test <name>`).
    phases = sorted(p.name for p in (SKILL_DIR / "phases").glob("[0-9]-*.md"))
    assert phases == ["1-scan.md", "2-classify.md", "3-bundle.md"]


def test_every_phase_file_inlines_the_same_ground_rules():
    index_rules = INDEX.read_text(encoding="utf-8").split("> **Ground rules")[1].split("\n\n")[0]
    for phase in sorted((SKILL_DIR / "phases").glob("[0-9]-*.md")):
        text = phase.read_text(encoding="utf-8")
        assert "Ground rules (inline by design" in text, f"{phase.name} lost its ground rules"
        rules = text.split("> **Ground rules")[1].split("\n\n")[0]
        assert rules == index_rules, f"{phase.name}'s ground rules drifted from SKILL.md"


def test_the_tiers_are_the_three_the_user_named():
    text = (SKILL_DIR / "phases/2-classify.md").read_text(encoding="utf-8")
    for tier in ("**MUST**", "**USEFUL**", "**EXTRA**"):
        assert tier in text, f"2-classify.md never defines {tier}"


def test_bundling_writes_only_through_declare():
    # `flow credentials declare` writes the folder AND indexes the row with its
    # declared scope + project. A generic re-index re-derives both from the path
    # (proven on a live instance 2026-09-28: root index stamped the legacy
    # uuid5(path) project id, folder index flipped scope to `user`), so the
    # phase must never tell the agent to run one as a command.
    text = (SKILL_DIR / "phases/3-bundle.md").read_text(encoding="utf-8")
    assert "flow credentials declare" in text
    assert "--types credential" not in text


def test_bundling_says_what_each_credential_is_needed_for():
    # The setup dialog shows `needed_for` beside the credential and `justification` behind its info icon;
    # a scanned credential without them asks a person for a key and never says why.
    text = (SKILL_DIR / "phases/3-bundle.md").read_text(encoding="utf-8")
    assert '"needed_for"' in text and '"justification"' in text, "the example manifest carries both"
    assert "`needed_for` is required" in text
