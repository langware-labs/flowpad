"""A plugin in a session on this machine: its own copy, and how each agent is told about it.

    Claude Code, Copilot   the agent's folder of the plugin, loaded as a plugin for this one session
    OpenCode               the plugin's skills, among the folders it reads
    Codex                  it can only load an installed plugin, so its skills are told to it and its servers set

Nothing is installed and the project is not touched. A session that tries a plugin gets it as its files are now,
which is what a release would send; a project that uses one gets the version it has.
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from flow_sdk.assets.document import read_document
from flow_sdk.schema.data_spec.agent_plugin_spec import PartKind, PluginTarget

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import ProcessHookRuntime
    from flow_sdk.plugins.build import Tree

logger = logging.getLogger(__name__)

#: ``context_data``: the plugin a session tries, ``{id, name, changes}``.
TRYING = "plugin"
#: In it: only what the agent reads, so no server and no hook. A test runs this way.
QUIET = "quiet"
TARGETS = {
    "claude_code": PluginTarget.CLAUDE,
    "codex": PluginTarget.CODEX,
    "copilot": PluginTarget.COPILOT,
    "opencode": PluginTarget.OPENCODE,
}


@dataclass(frozen=True)
class Loaded:
    """One plugin a session has, in the form its agent takes."""

    name: str
    #: The agent's own folder of it.
    root: Path
    plugin_dirs: tuple[str, ...] = ()
    config_overrides: tuple[tuple[str, Any], ...] = ()
    #: Folders with ``skills/`` in them, for an agent that reads those.
    skill_roots: tuple[str, ...] = ()
    #: Told to an agent that cannot load them: each skill's name, when to use it, and its file.
    told: tuple[tuple[str, str, str], ...] = field(default=())


def _for_session(target: PluginTarget, tree: "Tree") -> "Tree":
    """The agent's own files of a release. Claude Code asks the person for a key when they install; in a session of
    ours the key is already in the environment, so its files name it there and nobody is asked."""
    from flow_sdk.plugins.build import FOLDERS, TreeFile  # noqa: PLC0415

    folder = FOLDERS.get(target)
    if folder is None:
        return {p: f for p, f in tree.items() if p.startswith("skills/")}
    out = {p.removeprefix(folder): f for p, f in tree.items() if p.startswith(folder)}
    if target is PluginTarget.CLAUDE:
        for path in (".mcp.json", ".claude-plugin/plugin.json"):
            if path in out:
                body = json.loads(out[path].data)
                body.pop("userConfig", None)
                out[path] = TreeFile(json.dumps(body, indent=2).replace("${user_config.", "${").encode())
    return out


def _write(tree: "Tree", to: Path) -> None:
    """``to`` holds exactly ``tree``. A file that is already right is left alone: a running session may be reading it."""
    for old in [p for p in to.rglob("*") if p.is_file() and p.relative_to(to).as_posix() not in tree]:
        old.unlink()
    for rel, file in tree.items():
        path = to / rel
        if path.is_file() and path.read_bytes() == file.data:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(file.data)
        path.chmod(0o755 if file.executable else 0o644)


def _codex_servers(root: Path) -> tuple[tuple[str, Any], ...]:
    """The plugin's own servers, as settings of this one launch."""
    file = root / ".mcp.json"
    if not file.is_file():
        return ()
    servers = json.loads(file.read_text(encoding="utf-8"))["mcpServers"]
    for body in servers.values():
        if "cwd" in body:
            body["cwd"] = str(root / body["cwd"])
    return tuple((f"mcp_servers.{name}.{key}", value) for name, body in servers.items() for key, value in body.items() if key != "type")


def _skills(root: Path) -> tuple[tuple[str, str, str], ...]:
    docs = ((p.parent.name, read_document(p).fields, str(p)) for p in sorted((root / "skills").glob("*/SKILL.md")))
    return tuple((name, str(fields.get("description") or ""), path) for name, fields, path in docs)


def _no_programs(own: "Tree") -> "Tree":
    """An agent's files without what starts by itself: the hooks, and the servers it would run on this machine."""
    from flow_sdk.plugins.build import TreeFile  # noqa: PLC0415

    out = {p: f for p, f in own.items() if p != "hooks/hooks.json"}
    for path in out.keys() & {".mcp.json", "plugin.json", ".claude-plugin/plugin.json", ".codex-plugin/plugin.json"}:
        body = json.loads(out[path].data)
        body.pop("hooks", None)
        if path == ".mcp.json":
            body["mcpServers"] = {n: s for n, s in body["mcpServers"].items() if not s.get("command")}
        out[path] = TreeFile(json.dumps(body, indent=2).encode())
    return out


def place(name: str, tree: "Tree", target: PluginTarget, under: Path, *, programs: bool = True) -> Loaded | None:
    """Write ``target``'s copy of a plugin and say how it is loaded. None when it has nothing for this agent."""
    own, root = _for_session(target, tree), under / name
    own = own if programs else _no_programs(own)
    if not own:
        return None
    _write(own, root)
    if target in (PluginTarget.CLAUDE, PluginTarget.COPILOT):
        return Loaded(name, root, plugin_dirs=(str(root),))
    if target is PluginTarget.CODEX:
        return Loaded(name, root, config_overrides=_codex_servers(root), told=_skills(root))
    return Loaded(name, root, skill_roots=(str(root),))


async def load(process: "AgenticProcess", under: Path) -> tuple[Loaded, ...]:
    """The plugins ``process`` has, written for its agent: the one it tries, else those its project uses. One that
    cannot be read is left out: the session starts."""
    target = TARGETS.get(str(process.worker_type or ""))
    tried = (process.context_data or {}).get(TRYING) or {}
    if target is None:
        return ()
    if not tried.get("id"):
        return await _packages(process, target, under)
    plugin_id = str(tried["id"])
    from flow_sdk.builtin.agent_plugin import AgentPlugin  # noqa: PLC0415
    from flow_sdk.plugins.build import build  # noqa: PLC0415

    try:
        plugin = await AgentPlugin.get_by_id(plugin_id)
        if plugin is None:
            return ()
        look = await plugin.look()
        parts = [p for p in look.parts if not (tried.get(QUIET) and p.kind in (PartKind.MCP, PartKind.HOOK))]
        tree = await asyncio.to_thread(build, look.home, parts, version=look.home.manifest.version or "0.0.0")
        loaded = await asyncio.to_thread(place, look.home.manifest.name, tree, target, under)
    except (OSError, ValueError):
        logger.warning("plugin %s could not be loaded into %s", plugin_id, process.id, exc_info=True)
        return ()
    return (loaded,) if loaded else ()


async def _packages(process: "AgenticProcess", target: PluginTarget, under: Path) -> tuple[Loaded, ...]:
    """The version each package is on. What it starts by itself only where the person turned that on."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.plugins.package import packages_of  # noqa: PLC0415
    from flow_sdk.plugins.release import tree_at  # noqa: PLC0415

    project = await Project.get_by_id(process.project_id) if process.project_id else None
    out = []
    for name, (folder, plugin) in (await asyncio.to_thread(packages_of, project)).items() if project else ():
        try:
            tree = await asyncio.to_thread(tree_at, Path(folder), "HEAD")
            loaded = await asyncio.to_thread(place, name, tree, target, under, programs=plugin.runs_on)
        except (RuntimeError, OSError, ValueError):
            logger.warning("the package %s could not be loaded into %s", name, process.id, exc_info=True)
            continue
        out += [loaded] if loaded else []
    return tuple(out)


def add_to(runtime: "ProcessHookRuntime", plugins: tuple[Loaded, ...]) -> "ProcessHookRuntime":
    if not plugins:
        return runtime
    return runtime.model_copy(update={
        "plugin_dirs": (*runtime.plugin_dirs, *(d for p in plugins for d in p.plugin_dirs)),
        "config_overrides": (*runtime.config_overrides, *(o for p in plugins for o in p.config_overrides)),
    })


def layer(plugins: tuple[Loaded, ...]) -> str:
    """What an agent that cannot load a plugin is told about it."""
    parts = []
    for plugin in plugins:
        if plugin.told:
            rows = "\n".join(f"- {name}: {about} ({path})" for name, about, path in plugin.told)
            parts.append(
                f"# The {plugin.name} plugin\n\nYou have these skills. When a request fits one, read its file first and "
                f"do what it says; paths in it start at its own folder.\n\n{rows}"
            )
    return "\n\n".join(parts)


def try_folder(plugin_id: str) -> Path:
    """Where a session that tries a plugin runs: a folder of its own, so the agent has the plugin and not the
    project's files, as anyone who installs it."""
    from flow_sdk.api.api_types.identifier import is_valid_entity_id  # noqa: PLC0415
    from flow_sdk.plugins.ledger import Ledger  # noqa: PLC0415

    if not is_valid_entity_id(plugin_id):
        raise ValueError(f"{plugin_id!r} is not a plugin")
    folder = Ledger.of(plugin_id).folder / "try"
    folder.mkdir(parents=True, exist_ok=True)
    return folder
