"""Answer Claude Code's launch prompts for tests, then put the developer's Claude config back.

Flowpad leaves folder trust, first-run setup, the bypass-permissions warning and the auto-mode suggestion to the
person (the launch card), so a test that spawns Claude answers them itself, through Flowpad's own ``write_claude_flags``. Some
tests run Claude with the developer's real ``~/.claude.json`` and ``~/.claude/settings.json``, so every seed
is undone afterwards: only the keys the seed touched, never the whole file, because Claude and the
developer's other sessions write those files while the tests run. A folder's ``projects`` entry the seed
created is removed; a flag the seed set gets its earlier value back, or is removed when it was absent.

UI long tests (TypeScript) use the same implementation through the command line::

    python -m tests.utils.claude_launch_seed seed --state <file> [--trust <folder>]... [--onboarding] [--bypass]
        [--dismiss-auto-mode-suggestions]
    python -m tests.utils.claude_launch_seed restore --state <file>
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from flow_sdk.capsules.atomic import capsule_lock
from flow_sdk.fs_store.operations.claude_settings import claude_json_path, claude_project_key, write_claude_flags
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.instances.atomic import write_json_atomic

JsonValue = str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]

#: What ``write_claude_flags`` sets in ``.claude.json`` for ``onboarding`` / ``bypass`` / ``dismiss_auto_mode_suggestions``.
ONBOARDING_FLAGS = ("hasCompletedOnboarding", "theme")
BYPASS_FLAGS = ("bypassPermissionsModeAccepted",)
AUTO_MODE_SUGGESTIONS_FLAGS = ("hasSeenAutoDefaultNudge",)
#: What it sets in ``settings.json`` for ``bypass=True``.
BYPASS_SETTINGS_FLAGS = ("skipDangerousModePermissionPrompt",)
TRUST_FLAG = "hasTrustDialogAccepted"


@dataclass(frozen=True)
class PriorValue:
    """A key's value before the seed, or ``present=False`` when the key was not there."""

    present: bool
    value: JsonValue = None


@dataclass(frozen=True)
class SeedSnapshot:
    """What one seed is about to change, read just before it writes."""

    claude_json: str
    claude_json_existed: bool
    projects_existed: bool
    #: ``projects`` key -> whether that folder's entry existed before the seed.
    project_entries: dict[str, bool]
    #: ``projects`` key -> its ``hasTrustDialogAccepted`` before the seed (only for entries that existed).
    project_trust: dict[str, PriorValue]
    flags: dict[str, PriorValue]
    settings_json: str
    settings_json_existed: bool
    settings_flags: dict[str, PriorValue]

    @classmethod
    def from_json(cls, raw: dict[str, JsonValue]) -> SeedSnapshot:
        def priors(field: str) -> dict[str, PriorValue]:
            return {
                key: PriorValue(present=json_object(prior).get("present") is True, value=json_object(prior).get("value"))
                for key, prior in json_object(raw[field]).items()
            }

        return cls(
            claude_json=str(raw["claude_json"]),
            claude_json_existed=raw["claude_json_existed"] is True,
            projects_existed=raw["projects_existed"] is True,
            project_entries={key: existed is True for key, existed in json_object(raw["project_entries"]).items()},
            project_trust=priors("project_trust"),
            flags=priors("flags"),
            settings_json=str(raw["settings_json"]),
            settings_json_existed=raw["settings_json_existed"] is True,
            settings_flags=priors("settings_flags"),
        )


def json_object(value: JsonValue) -> dict[str, JsonValue]:
    return value if isinstance(value, dict) else {}


def read_json_object(path: Path) -> dict[str, JsonValue]:
    return json_object(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else {}


def prior_value(data: dict[str, JsonValue], key: str) -> PriorValue:
    return PriorValue(present=key in data, value=data.get(key))


def put_back_value(data: dict[str, JsonValue], key: str, prior: PriorValue) -> None:
    if prior.present:
        data[key] = prior.value
    else:
        data.pop(key, None)


def take_snapshot(
    trust_folders: Sequence[str], *, onboarding: bool, bypass: bool, dismiss_auto_mode_suggestions: bool
) -> SeedSnapshot:
    claude_json = claude_json_path()
    with capsule_lock(claude_json):
        claude_json_existed = claude_json.exists()
        data = read_json_object(claude_json)
    projects = json_object(data.get("projects"))
    keys = list(dict.fromkeys(claude_project_key(folder) for folder in trust_folders))
    entries = {key: projects.get(key) for key in keys}
    flag_names = (
        (ONBOARDING_FLAGS if onboarding else ())
        + (BYPASS_FLAGS if bypass else ())
        + (AUTO_MODE_SUGGESTIONS_FLAGS if dismiss_auto_mode_suggestions else ())
    )

    settings_json = get_instance_settings().claude_settings_json_path
    with capsule_lock(settings_json):
        settings_json_existed = settings_json.exists()
        settings = read_json_object(settings_json) if bypass else {}
    return SeedSnapshot(
        claude_json=str(claude_json),
        claude_json_existed=claude_json_existed,
        projects_existed="projects" in data,
        project_entries={key: isinstance(entry, dict) for key, entry in entries.items()},
        project_trust={key: prior_value(entry, TRUST_FLAG) for key, entry in entries.items() if isinstance(entry, dict)},
        flags={name: prior_value(data, name) for name in flag_names},
        settings_json=str(settings_json),
        settings_json_existed=settings_json_existed,
        settings_flags={name: prior_value(settings, name) for name in (BYPASS_SETTINGS_FLAGS if bypass else ())},
    )


def restore_snapshot(snapshot: SeedSnapshot) -> None:
    """Undo one seed: only the keys it touched, each back to its earlier value or removed."""
    claude_json = Path(snapshot.claude_json).resolve()  # write through a symlink, as the seed did
    with capsule_lock(claude_json):
        if claude_json.exists():
            data = read_json_object(claude_json)
            projects = data.get("projects")
            if isinstance(projects, dict):
                for key, existed in snapshot.project_entries.items():
                    entry = projects.get(key)
                    if not existed:
                        projects.pop(key, None)
                    elif isinstance(entry, dict):
                        put_back_value(entry, TRUST_FLAG, snapshot.project_trust[key])
                if not projects and not snapshot.projects_existed:
                    data.pop("projects", None)
            for name, prior in snapshot.flags.items():
                put_back_value(data, name, prior)
            if data or snapshot.claude_json_existed:
                write_json_atomic(claude_json, data)
            else:
                claude_json.unlink()
    if not snapshot.settings_flags:
        return
    settings_json = Path(snapshot.settings_json).resolve()  # write through a symlink, as the seed did
    with capsule_lock(settings_json):
        if settings_json.exists():
            settings = read_json_object(settings_json)
            for name, prior in snapshot.settings_flags.items():
                put_back_value(settings, name, prior)
            if settings or snapshot.settings_json_existed:
                write_json_atomic(settings_json, settings)
            else:
                settings_json.unlink()


class ClaudeLaunchSeed:
    """Seeds launch answers and remembers what each seed changed, so ``restore`` undoes all of them."""

    def __init__(self, snapshots: Sequence[SeedSnapshot] = ()) -> None:
        self.snapshots: list[SeedSnapshot] = list(snapshots)

    def seed(
        self,
        *,
        trust_folders: Sequence[str] = (),
        onboarding: bool = False,
        bypass: bool = False,
        dismiss_auto_mode_suggestions: bool = False,
    ) -> None:
        answers = dict(onboarding=onboarding, bypass=bypass, dismiss_auto_mode_suggestions=dismiss_auto_mode_suggestions)
        self.snapshots.append(take_snapshot(trust_folders, **answers))
        write_claude_flags(trust_folders=list(trust_folders), **answers)

    def restore(self) -> None:
        """Undo every seed, newest first, so a key seeded twice ends at its value from before the first."""
        while self.snapshots:
            restore_snapshot(self.snapshots.pop())


@contextmanager
def seeded_claude_launch_answers(
    *,
    trust_folders: Sequence[str] = (),
    onboarding: bool = False,
    bypass: bool = False,
    dismiss_auto_mode_suggestions: bool = False,
) -> Iterator[ClaudeLaunchSeed]:
    seed = ClaudeLaunchSeed()
    try:
        seed.seed(
            trust_folders=trust_folders,
            onboarding=onboarding,
            bypass=bypass,
            dismiss_auto_mode_suggestions=dismiss_auto_mode_suggestions,
        )
        yield seed
    finally:
        seed.restore()


def read_state(path: Path) -> ClaudeLaunchSeed:
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    return ClaudeLaunchSeed([SeedSnapshot.from_json(json_object(item)) for item in raw])


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m tests.utils.claude_launch_seed")
    commands = parser.add_subparsers(dest="command", required=True)
    seed_command = commands.add_parser("seed", help="answer Claude's launch prompts; remember what changed")
    seed_command.add_argument("--state", type=Path, required=True)
    seed_command.add_argument("--trust", action="append", default=[], metavar="FOLDER")
    seed_command.add_argument("--onboarding", action="store_true")
    seed_command.add_argument("--bypass", action="store_true")
    seed_command.add_argument("--dismiss-auto-mode-suggestions", action="store_true")
    restore_command = commands.add_parser("restore", help="undo every seed recorded in --state")
    restore_command.add_argument("--state", type=Path, required=True)
    args = parser.parse_args(argv)

    seed = read_state(args.state)
    if args.command == "seed":
        seed.seed(
            trust_folders=args.trust,
            onboarding=args.onboarding,
            bypass=args.bypass,
            dismiss_auto_mode_suggestions=args.dismiss_auto_mode_suggestions,
        )
        args.state.write_text(json.dumps([asdict(snapshot) for snapshot in seed.snapshots]), encoding="utf-8")
    else:
        seed.restore()
        args.state.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
