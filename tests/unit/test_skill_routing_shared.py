"""Routing integrity every indexed skill shares, one row per skill.

A skill's index is only useful if every row points at a file that exists and every file is
reachable from a row -- an orphan is a file the model will never read, and a dangling row is an
instruction to open something that is not there. What a skill pins about its OWN content (ground
rules, phases, the code it teaches) stays in its `test_<skill>_skill_routing.py`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

from flow_sdk.assets.types.skill import parse_skill_yaml_from_dir

SKILLS = Path(__file__).resolve().parents[2] / "flow_sdk/system_projects/flowpad_assistant/.claude/skills"

#: Directories that are not authored content. `flow-diagnose` has committed
#: `__pycache__/*.pyc`, so an unfiltered walk over a skill tree is a known trap.
IGNORED_DIRS = {".flow", "__pycache__"}


@dataclass(frozen=True)
class Routed:
    name: str
    #: The paths the index routes to. A path into ANOTHER skill is not one of this skill's files.
    routes: str
    #: What the description must mention -- the routing trigger is all the model sees before deciding.
    phrases: tuple[str, ...]
    #: Phrases are matched as written instead of lower-cased.
    exact_case: bool = False
    #: Bounds on the description's length (exclusive lower, inclusive upper); None is unchecked.
    longer_than: int | None = 200
    at_most: int | None = None
    #: Neighbours the description must name, so the boundary cannot be dropped silently.
    bounded_by: tuple[str, ...] = ()
    #: Read the frontmatter the way the app loads it, rather than as plain YAML.
    app_loader: bool = False
    #: The navigating verb is looked for in every authored file, not only the markdown ones.
    every_file: bool = False
    #: Past this many lines the index is a manual and the rows stop being found.
    index_cap: int = 300

    @property
    def dir(self) -> Path:
        return SKILLS / self.name

    @property
    def index(self) -> Path:
        return self.dir / "SKILL.md"

    def routed_paths(self) -> set[str]:
        return set(re.findall(self.routes, self.index.read_text(encoding="utf-8")))

    def authored_files(self) -> list[Path]:
        return [
            p
            for p in self.dir.rglob("*")
            if p.is_file()
            and p != self.index
            and not any(part in IGNORED_DIRS for part in p.relative_to(self.dir).parts)
        ]

    def frontmatter(self) -> dict:
        if self.app_loader:
            return parse_skill_yaml_from_dir(self.dir)
        return yaml.safe_load(self.index.read_text(encoding="utf-8").split("---")[1])


ROWS = [
    pytest.param(
        Routed(
            "agent-builder",
            r"(?:modes|topics|references)/[A-Za-z0-9_.-]+\.md",
            ("agent that", "tutor", "watches this page", "code can call", "deploy", "improve"),
            exact_case=True,
            # Bounded against its neighbours: subagents and record CRUD belong elsewhere.
            bounded_by=(".claude/agents/", "flowpad-assistance"),
            app_loader=True,
            every_file=True,
        ),
        id="agent-builder",
    ),
    pytest.param(
        Routed(
            "connect-data-source",
            r"(?:modes|references|scripts)/[A-Za-z0-9_.-]+",
            ("connect", "data source", "author", "debug", "list"),
        ),
        id="connect-data-source",
    ),
    pytest.param(
        Routed(
            "cred-scan",
            r"(?:phases|references|scripts)/[A-Za-z0-9_.-]+",
            ("credential", "env var", "api key", "secret", "must", "useful", "extra"),
            at_most=1024,
            index_cap=150,
        ),
        id="cred-scan",
    ),
    pytest.param(
        Routed(
            "data-management",
            r"(?<![/\w])(?:modes|references|scripts)/[A-Za-z0-9_.-]+",
            ("schema", "dataset", "rows", "probe", "migrate", "data_spec"),
            longer_than=None,
        ),
        id="data-management",
        marks=pytest.mark.timeout(5),
    ),
]


@pytest.fixture(params=ROWS)
def skill(request) -> Routed:
    return request.param


def test_the_skill_is_installed_where_it_ships_from(skill):
    # Guards the premise: a moved folder would make every test below vacuous.
    assert skill.index.is_file(), f"no SKILL.md at {skill.dir}"


def test_every_routing_row_resolves(skill):
    for ref in sorted(skill.routed_paths()):
        assert (skill.dir / ref).is_file(), f"SKILL.md routes to {ref}, which does not exist"


def test_no_unreachable_files(skill):
    routed = skill.routed_paths()
    for path in skill.authored_files():
        rel = str(path.relative_to(skill.dir))
        assert rel in routed, f"{rel} is in the skill but no routing row mentions it"


def test_the_skill_never_reaches_for_the_navigating_verb(skill):
    # VIBE-001 (`test_vibe_display_skill_routing.py`) fails any section about opening things that
    # names the navigating verb without also naming `flow show`. Satisfied structurally: these
    # skills never write it at all and defer that decision to `flowpad-navigation`.
    forbidden = "flow " + "navigate"
    for path in [skill.index, *skill.authored_files()]:
        if skill.every_file or path.suffix == ".md":
            assert forbidden not in path.read_text(encoding="utf-8"), (
                f"{path.name} names the navigating verb — defer to flowpad-navigation instead"
            )


def test_the_description_carries_the_triggering_burden(skill):
    fm = skill.frontmatter()
    description = fm["description"]

    assert fm["name"] == skill.name
    if skill.longer_than is not None:
        assert len(description) > skill.longer_than
    if skill.at_most is not None:
        assert len(description) <= skill.at_most
    searched = description if skill.exact_case else description.lower()
    for phrase in skill.phrases:
        assert phrase in searched, f"the description never mentions {phrase!r}"
    # Bounded: over-claiming erodes every future trigger.
    assert "NOT for" in description
    for neighbour in skill.bounded_by:
        assert neighbour in description, f"the description no longer hands over to {neighbour!r}"


def test_the_index_stays_an_index(skill):
    assert len(skill.index.read_text(encoding="utf-8").splitlines()) < skill.index_cap
