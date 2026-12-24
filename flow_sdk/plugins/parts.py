"""A plugin's parts: what the project has that a plugin can carry, and what this one does."""
from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from flow_sdk.assets.document import read_document
from flow_sdk.assets.types.agent_plugin import read_manifest
from flow_sdk.schema.data_spec.agent_plugin_spec import (
    PartKind,
    PluginCandidateSpec,
    PluginManifestSpec,
    PluginPartRef,
)

SETTINGS = ".claude/settings.json"
PROJECT_MCP = ".mcp.json"
_SCRIPT = re.compile(r"[\w./${}-]+\.(?:py|sh|js|mjs|cjs|ts|rb|ps1)\b")


@dataclass(frozen=True)
class Part:
    """One part, found in the project. ``body`` is a server's own entry, or a hook's entries by event."""

    kind: PartKind
    name: str
    #: The folder (a skill) or the file that holds it.
    path: Path
    body: Any = None

    @property
    def key(self) -> tuple[PartKind, str]:
        return self.kind, self.name

    def description(self) -> str:
        """What its own document says it does."""
        doc = self.path / "SKILL.md" if self.kind is PartKind.SKILL else self.path
        if doc.suffix != ".md":
            return ""
        try:
            return str(read_document(doc).fields.get("description") or "")
        except (OSError, ValueError):
            return ""


@dataclass(frozen=True)
class PluginHome:
    """Where a plugin is: its project, its own folder and what its ``plugin.json`` says."""

    root: Path
    folder: Path
    manifest: PluginManifestSpec = field(repr=False)

    @classmethod
    def at(cls, plugin_json: Path) -> "PluginHome":
        manifest = read_manifest(plugin_json)
        if manifest is None:
            raise ValueError(f"{plugin_json} is not a plugin manifest")
        folder = plugin_json.parent
        nested = folder.parent.name == "plugins"
        return cls(root=folder.parent.parent if nested else folder, folder=folder, manifest=manifest)

    @property
    def nested(self) -> bool:
        return self.folder != self.root

    @property
    def branch(self) -> str:
        """The branch its releases are on. Several plugins of one project never share it."""
        return f"release-{self.folder.name}" if self.nested else "release"

    def tag(self, version: str) -> str:
        return f"{self.folder.name}--v{version}" if self.nested else f"v{version}"

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()


# ── reading the project ─────────────────────────────────────────────────────


def _mounts(type_name: str) -> tuple[str, ...]:
    """Where a type is placed in a project, asked of the type (``.claude/skills``, ``.agents/skills`` ...)."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(type_name)
    # Claude's own folder first: a project that keeps one copy per agent means the same part.
    return tuple(sorted(info.scan_mounts, key=lambda mount: not mount.startswith(".claude/"))) if info else ()


def _json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def servers_in(path: Path) -> dict[str, dict]:
    servers = _json(path).get("mcpServers")
    return {str(k): v for k, v in servers.items() if isinstance(v, dict)} if isinstance(servers, dict) else {}


def script_of(command: str) -> str:
    """The script a hook's command runs, as written, or ``""``."""
    found = _SCRIPT.search(command)
    return found.group(0) if found else ""


def hooks_in(path: Path) -> dict[str, dict[str, list[dict]]]:
    return hooks_of(_json(path))


def hooks_of(data: dict) -> dict[str, dict[str, list[dict]]]:
    """``{name: {event: [entry]}}``: the hooks of a settings document, by the script they run. One script that
    watches two events is one hook to a person."""
    out: dict[str, dict[str, list[dict]]] = {}
    events = data.get("hooks")
    for event, entries in (events.items() if isinstance(events, dict) else ()):
        for entry in entries if isinstance(entries, list) else ():
            for handler in entry.get("hooks") or () if isinstance(entry, dict) else ():
                command = str(handler.get("command") or "") if isinstance(handler, dict) else ""
                if not command:
                    continue
                name = PurePosixPath(script_of(command)).stem or shlex.split(command, posix=False)[0]
                out.setdefault(name, {}).setdefault(str(event), []).append(
                    {**({"matcher": entry["matcher"]} if entry.get("matcher") else {}), "hooks": [handler]}
                )
    return out


def _files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.glob("*.md") if p.is_file()) if folder.is_dir() else []


def _skills(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if (p / "SKILL.md").is_file()) if folder.is_dir() else []


def _from_folders(root: Path) -> Iterator[Part]:
    """The project's own assets, where each type is placed."""
    for mount in _mounts("skill"):
        yield from (Part(PartKind.SKILL, p.name, p) for p in _skills(root / mount))
    for name, body in servers_in(root / PROJECT_MCP).items():
        yield Part(PartKind.MCP, name, root / PROJECT_MCP, body)
    for mount in _mounts("mcp"):
        for doc in sorted((root / mount).glob("*/mcp.json")):
            body = _json(doc)
            yield Part(PartKind.MCP, str(body.get("name") or doc.parent.name), doc, body)
    for mount in _mounts("subagent"):
        yield from (Part(PartKind.SUBAGENT, p.stem, p) for p in _files(root / mount))
    for mount in _mounts("command"):
        yield from (Part(PartKind.COMMAND, p.stem, p) for p in _files(root / mount))
    yield from (Part(PartKind.HOOK, n, root / SETTINGS, body) for n, body in hooks_in(root / SETTINGS).items())


def _standard(folder: Path) -> Iterator[Part]:
    """The folders the shared standard names, beside a ``plugin.json`` made elsewhere."""
    yield from (Part(PartKind.SKILL, p.name, p) for p in _skills(folder / "skills"))
    for file in (folder / "mcp.json", folder / PROJECT_MCP):
        yield from (Part(PartKind.MCP, name, file, body) for name, body in servers_in(file).items())
    yield from (Part(PartKind.SUBAGENT, p.stem, p) for p in _files(folder / "agents"))
    yield from (Part(PartKind.COMMAND, p.stem, p) for p in _files(folder / "commands"))
    hooks = folder / "hooks" / "hooks.json"
    yield from (Part(PartKind.HOOK, name, hooks, body) for name, body in hooks_in(hooks).items())


def _once(parts: Iterator[Part]) -> list[Part]:
    seen: dict[tuple[PartKind, str], Part] = {}
    for part in parts:
        seen.setdefault(part.key, part)
    return list(seen.values())


def project_parts(root: Path) -> list[Part]:
    """Everything the project has that a plugin can carry, one of each name."""
    return _once(_from_folders(root))


def flowpad_agents(root: Path) -> list[tuple[str, Path]]:
    """The project's Flowpad agents: no plugin carries one."""
    return [(p.parent.name, p.parent) for mount in _mounts("agent") for p in sorted((root / mount).glob("*/agent.json"))]


def candidates(root: Path) -> list[PluginCandidateSpec]:
    """What the "New plugin" dialog lists."""
    return [
        *(PluginCandidateSpec(kind=p.kind.value, name=p.name, path=p.path.relative_to(root).as_posix()) for p in project_parts(root)),
        *(PluginCandidateSpec(kind="agent", name=n, path=p.relative_to(root).as_posix(), fits=False) for n, p in flowpad_agents(root)),
    ]


def as_ref(part: Part, root: Path) -> PluginPartRef:
    """How ``plugin.json`` names a part: by its path, and by its name where one file holds several."""
    several = part.kind in (PartKind.MCP, PartKind.HOOK)
    return PluginPartRef(kind=part.kind, path=part.path.relative_to(root).as_posix(), name=part.name if several else "")


def _find(ref: PluginPartRef, root: Path) -> Part | None:
    path = root / ref.path
    if not path.resolve().is_relative_to(root.resolve()):
        return None
    if ref.kind is PartKind.SKILL:
        return Part(ref.kind, path.name, path) if (path / "SKILL.md").is_file() else None
    if not path.is_file():
        return None
    if ref.kind is PartKind.HOOK:
        body = hooks_in(path).get(ref.name)
        return Part(ref.kind, ref.name, path, body) if body else None
    if ref.kind is PartKind.MCP:
        body = servers_in(path).get(ref.name) or (_json(path) if path.name == "mcp.json" and "mcpServers" not in _json(path) else None)
        return Part(ref.kind, ref.name, path, body) if body else None
    return Part(ref.kind, path.stem, path)


def parts_of(home: PluginHome) -> list[Part]:
    """The plugin's parts that are really there. One whose file is gone is simply not in the plugin any
    more: the last release still has it, which is how its page says "Gone"."""
    refs = home.manifest.flowpad.parts
    if refs is None:
        return _once(_standard(home.folder))
    return _once(part for ref in refs if (part := _find(ref, home.root)) is not None)


def stays_in_project(home: PluginHome) -> list[str]:
    """What the project has and the plugin never takes: its agents, then its docs and tests."""
    kept = [name for name, _path in flowpad_agents(home.root)]
    return kept + [name for name in ("docs", "tests") if (home.root / name).is_dir()]
