"""The next version, and the notes a release opens with. Neither asks a model: both are read off what changed."""
from __future__ import annotations

from typing import Mapping

from flow_sdk.plugins.build import PartKey
from flow_sdk.plugins.history import Released, version_key
from flow_sdk.plugins.parts import Part, PluginHome
from flow_sdk.schema.data_spec.agent_plugin_spec import PartChange, PartKind, VersionBump
from flow_sdk.utils.git import _sync

FIRST = "1.0.0"
_KIND_WORDS = {
    PartKind.SKILL: "skill", PartKind.MCP: "MCP server", PartKind.SUBAGENT: "subagent",
    PartKind.COMMAND: "command", PartKind.HOOK: "hook",
}


def changes(now: Mapping[PartKey, dict[str, str]], last: Mapping[PartKey, dict[str, str]]) -> dict[PartKey, PartChange]:
    """What a release would change for the people who have the last one. A part is compared where both releases
    have it: a plugin newly made for an agent did not change the parts the others already have."""
    out: dict[PartKey, PartChange] = {key: PartChange.GONE for key in last if key not in now}
    for key, folders in now.items():
        if key not in last:
            out[key] = PartChange.NEW
        elif any(folders[f] != last[key][f] for f in folders.keys() & last[key].keys()):
            out[key] = PartChange.CHANGED
    return out


def next_versions(last: str) -> dict[VersionBump, str]:
    if not last:
        return {VersionBump.FIRST: FIRST}
    major, minor, patch = version_key(last)
    return {
        VersionBump.FIX: f"{major}.{minor}.{patch + 1}",
        VersionBump.NEW: f"{major}.{minor + 1}.0",
        VersionBump.GONE: f"{major + 1}.0.0",
    }


def suggested(changed: Mapping[PartKey, PartChange], last: str) -> VersionBump:
    if not last:
        return VersionBump.FIRST
    kinds = set(changed.values())
    if PartChange.GONE in kinds:
        return VersionBump.GONE
    return VersionBump.NEW if PartChange.NEW in kinds else VersionBump.FIX


def draft_notes(
    home: PluginHome, parts: list[Part], changed: Mapping[PartKey, PartChange], last: Released | None, asks: set[str]
) -> str:
    """A line per part: new, gone, or what the project's commits say was done to it. ``asks``: the servers
    whose key Flowpad just took out of the file, which no commit tells yet."""
    if last is None:
        return home.manifest.description
    paths = {part.key: part.path for part in parts}
    lines: list[str] = []
    for (kind, name), change in sorted(changed.items(), key=lambda item: list(PartChange).index(item[1])):
        if change is PartChange.NEW:
            lines.append(f"New {_KIND_WORDS[kind]}: {name}.")
        elif change is PartChange.GONE:
            lines.append(f"{name} is gone.")
        elif kind is PartKind.MCP and name in asks:
            lines.append(f"{name} now asks for your own key.")
        else:
            lines.extend(_subjects(home, paths[kind, name], last) or [f"{name} changed."])
    return "\n".join(dict.fromkeys(lines))


def _subjects(home: PluginHome, path, last: Released) -> list[str]:
    since = last.facts.get("source")
    said = _sync(str(home.root), "log", "--format=%s", *([f"{since}..HEAD"] if since else ["-1"]), "--", home.rel(path))
    return [line if line.endswith((".", "!", "?")) else f"{line}." for line in said.splitlines()]
