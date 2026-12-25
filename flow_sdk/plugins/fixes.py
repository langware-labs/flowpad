"""What Flowpad puts right by itself, and how it takes it back.

A key found in a file goes to the project's secrets, and its name takes its place in the file. The fix keeps
only that name: Undo reads the key from the secrets again.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Awaitable, Callable

from flow_sdk.capsules.atomic import atomic_write
from flow_sdk.plugins.build import key_title, keys_of
from flow_sdk.plugins.checks import KeyInFile, keys_in, words_in
from flow_sdk.plugins.parts import Part, PluginHome
from flow_sdk.plugins.places import install_commands, repo_of
from flow_sdk.schema.data_spec.agent_plugin_spec import PartKind, PluginFixSpec

KEY, README = "key_in_file", "readme_short"
_KINDS = {
    PartKind.SKILL: "a skill", PartKind.MCP: "an MCP server", PartKind.SUBAGENT: "a subagent",
    PartKind.COMMAND: "a command", PartKind.HOOK: "a hook",
}


class FixRefused(ValueError):
    """``code`` names the reason for the UI."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def _in_json(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)[1:-1]


def _swap(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if old not in text:
        old, new = json.dumps(old)[1:-1], json.dumps(new)[1:-1]
    atomic_write(path, text.replace(old, new).encode())


async def take_keys_out(home: PluginHome, parts: list[Part], save_key: Callable[[KeyInFile], Awaitable[None]]) -> list[PluginFixSpec]:
    """``save_key`` keeps the key first: nothing is taken out of a file that is not safe somewhere else."""
    fixed = []
    for found in {(k.file, k.name): k for part in parts for k in keys_in(part)}.values():
        await save_key(found)
        _swap(found.file, _in_json(found.value), f"${{{found.name}}}")
        facts = {"server": found.server, "name": found.name, "file": found.file.name}
        fixed.append(PluginFixSpec(code=KEY, facts=facts, path=home.rel(found.file), after=""))
    # One file may have held two: each fix is undone against the file as all of them left it.
    return [f.model_copy(update={"after": digest(home.root / f.path)}) for f in fixed]


def readme_text(home: PluginHome, parts: list[Part], held: str) -> str:
    """The person's own words first, then what is in the plugin, what it asks for and how to install it."""
    name, about = home.manifest.name, home.manifest.description.strip()
    lines = [held.strip() or "\n\n".join(filter(None, (f"# {name}", about)))]
    lines += ["## What is in it", "\n".join(_line(part) for part in parts)]
    if keys := [key for part in parts for key in keys_of(part)]:
        lines += ["## What it asks for", "\n".join(f"- Your own {key_title(key).lower()} (`{key}`)" for key in dict.fromkeys(keys))]
    if repo := repo_of(home.root):
        commands = install_commands(repo, repo.split("/")[0].lower(), name, home.manifest.flowpad.made_for)
        lines += ["## Install", "\n\n".join(f"```bash\n{chr(10).join(c)}\n```" for c in commands.values())]
    return "\n\n".join(lines) + "\n"


def _line(part: Part) -> str:
    about = " ".join(part.description().split())
    return f"- **{part.name}**, {_KINDS[part.kind]}{f': {about}' if about else ''}"


def write_readme(home: PluginHome, parts: list[Part]) -> PluginFixSpec:
    path = home.folder / "README.md"
    before = path.read_text(encoding="utf-8") if path.is_file() else None
    text = readme_text(home, parts, before or "")
    atomic_write(path, text.encode())
    return PluginFixSpec(code=README, facts={"words": str(words_in(text))}, path=home.rel(path), before=before, after=digest(path))


async def undo(home: PluginHome, fix: PluginFixSpec, fixes: list[PluginFixSpec], read_key: Callable[[str], Awaitable[str]]) -> list[PluginFixSpec]:
    """Put the file back as it was, and answer with the fixes that are left. Refused once the file was edited:
    what was written since would be lost."""
    path = home.root / fix.path
    if digest(path) != fix.after:
        raise FixRefused("changed_since", f"{fix.path} was edited since, so it is not changed back.")
    if fix.code == KEY:
        key = await read_key(fix.facts["name"])
        if not key:
            raise FixRefused("key_gone", f"{fix.facts['name']} is not in this project's secrets any more.")
        _swap(path, f"${{{fix.facts['name']}}}", _in_json(key))
    elif fix.before is None:
        path.unlink(missing_ok=True)
    else:
        atomic_write(path, fix.before.encode())
    now = digest(path)
    return [f.model_copy(update={"after": now}) if f.path == fix.path else f for f in fixes if f != fix]
