"""What is looked at before a plugin is released.

Everything here reads files and answers at once, except the Claude directory's own checks, which are the
installed ``claude``'s (``directory_findings``) and are remembered until the plugin's files change.
A key that is found is never carried in an answer: a check names the variable it should be, not its value.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from flow_sdk.assets.document import read_document
from flow_sdk.plugins import places
from flow_sdk.plugins.build import Tree, documents, project_file
from flow_sdk.plugins.parts import Part, PluginHome, script_of
from flow_sdk.plugins.rules import cell
from flow_sdk.schema.data_spec.agent_plugin_spec import (
    Carry,
    CheckLevel,
    PartKind,
    PlaceId,
    PluginCheckSpec,
    PluginTarget,
)
from flow_sdk.utils.secret_scan import scan_lines

#: What the Claude directory asks of a README.
README_WORDS = 40
_NAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,62}[a-z0-9])?")
_REF = re.compile(r"\$\{[^}]*\}")
_KEY_HEADER = re.compile(r"authorization|cookie|api-?key|token|secret", re.I)
_KEY_VARIABLE = re.compile(r"(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIALS?)$")
#: A path that is only on the maker's own machine, or climbs out of the plugin.
_OUTSIDE = re.compile(r"(?:^|[\s\"'=])(?:~/|/Users/|/home/|[A-Za-z]:\\)|\.\./|\$\{?HOME\b")
_SCHEMES = ("Bearer ", "Basic ", "Token ")


@dataclass(frozen=True)
class KeyInFile:
    """A key somebody wrote where its name belongs."""

    server: str
    #: The variable it should be.
    name: str
    file: Path
    value: str = field(repr=False)


def keys_in(part: Part) -> list[KeyInFile]:
    if part.kind is not PartKind.MCP:
        return []
    of_server = re.sub(r"\W+", "_", part.name).strip("_").upper() + "_KEY"
    out = []

    def look(name: str, text: str, named_as_key: bool) -> None:
        value = next((text.removeprefix(s) for s in _SCHEMES if text.startswith(s)), text).strip()
        if value and not _REF.search(value) and ((named_as_key and len(value) >= 8) or any(scan_lines([value]))):
            out.append(KeyInFile(part.name, name, part.path, value))

    for header, text in (part.body.get("headers") or {}).items():
        look(of_server, str(text), bool(_KEY_HEADER.search(header)))
    for variable, text in (part.body.get("env") or {}).items():
        look(variable, str(text), bool(_KEY_VARIABLE.search(variable.upper())))
    for text in (part.body.get("url"), *(part.body.get("args") or ())):
        for word in re.split(r"[\s=&?]+", str(text or "")):
            look(of_server, word, False)
    return out


def _texts_of(part: Part, tree: Tree) -> Iterator[tuple[str, str]]:
    """The part's own text files, as the release would hold them."""
    prefixes = {
        PartKind.SKILL: f"skills/{part.name}/", PartKind.SUBAGENT: f"agents/{part.name}.",
        PartKind.COMMAND: f"commands/{part.name}.", PartKind.MCP: f"servers/{part.name}/",
        PartKind.HOOK: f"scripts/{Path(script_of(_commands(part)[0])).name}" if part.kind is PartKind.HOOK else "",
    }
    seen: set[str] = set()
    for path, file in tree.items():
        rel = re.sub(r"^(?:claude|codex|copilot)/", "", path)
        if not rel.startswith(prefixes[part.kind]) or rel in seen:
            continue
        seen.add(rel)
        try:
            yield rel, file.data.decode("utf-8")
        except UnicodeDecodeError:
            continue


def _commands(part: Part) -> list[str]:
    if part.kind is PartKind.HOOK:
        return [str(h["command"]) for entries in part.body.values() for entry in entries for h in entry["hooks"]]
    if part.kind is PartKind.MCP:
        return [str(part.body.get("command") or ""), *(str(a) for a in part.body.get("args") or ())]
    return []


def _leaves(part: Part, root: Path) -> str:
    """The path in ``part`` that would not be there on somebody else's machine, or ``""``."""
    for command in _commands(part):
        if _OUTSIDE.search(command) and project_file(command, root) is None:
            return command
        script = script_of(command)
        if "CLAUDE_PROJECT_DIR" in command and project_file(script.replace('"', ""), root) is None and not _in_project(command, root):
            return script or command
    if part.kind is PartKind.SKILL:
        link = next((p for p in sorted(part.path.iterdir()) if p.is_symlink()), None)
        return link.name if link else ""
    return ""


def _in_project(command: str, root: Path) -> bool:
    found = re.search(r"""CLAUDE_PROJECT_DIR\}?["']?/([^\s"']+)""", command)
    return bool(found and (root / found[1]).exists())


def _header_gaps(part: Part) -> str:
    try:
        fields = read_document(part.path / "SKILL.md").fields
    except (OSError, ValueError):
        return "name, description"
    return ", ".join(k for k in ("name", "description") if not str(fields.get(k) or "").strip())


def name_ok(name: str) -> bool:
    return bool(_NAME.fullmatch(name)) and not re.search(r"--|\.\.", name)


def words_in(readme: str) -> int:
    return len(readme.split())


def look(home: PluginHome, parts: list[Part], tree: Tree) -> list[PluginCheckSpec]:
    """Every check, the ones that passed included. The order is the page's."""
    manifest, wanted = home.manifest, home.manifest.flowpad.places
    found: list[PluginCheckSpec] = []

    def check(code: str, bad: list[dict[str, str]], level: CheckLevel, *, place: PlaceId | None = None, fixable: bool = False) -> None:
        if not bad:
            found.append(PluginCheckSpec(code=code, level=CheckLevel.PASSED))
        found.extend(PluginCheckSpec(code=code, level=level, facts=facts, place=place, fixable=fixable) for facts in bad)

    blocks, refuses, note = CheckLevel.BLOCKS, CheckLevel.PLACE_REFUSES, CheckLevel.NOTE
    keys = {(k.server, k.name): k for part in parts for k in keys_in(part)}
    check("key_in_file", [{"server": k.server, "name": k.name, "file": k.file.name} for k in keys.values()], blocks, fixable=True)
    check("key_in_text", [
        {"part": part.name, "file": path, "line": str(line)}
        for part in parts for path, text in _texts_of(part, tree) for line, _kind in scan_lines(text.splitlines())
    ], blocks)
    check("nothing_in_it", [] if parts else [{}], blocks)
    check("name_invalid", [] if name_ok(manifest.name) else [{"name": manifest.name}], blocks)
    check("not_on_github", [] if places.repo_of(home.root) else [{}], blocks)
    check("path_leaves", [{"part": p.name, "path": leaves} for p in parts if (leaves := _leaves(p, home.root))], blocks)
    check("skill_header", [{"skill": p.name, "missing": gaps} for p in parts if p.kind is PartKind.SKILL and (gaps := _header_gaps(p))], blocks)
    check("install_files", [{"file": path} for path in places.unreadable_install_files(home.root)], blocks)
    check("no_description", [] if manifest.description.strip() else [{}], blocks)
    docs = documents(home)
    if wanted.claude:
        words = words_in(docs["README.md"].data.decode("utf-8", "replace")) if "README.md" in docs else 0
        check("readme_short", _too_short(words), refuses, place=PlaceId.CLAUDE, fixable=True)
    check("no_license", [] if "LICENSE" in docs or manifest.license else [{}], note)
    check("hook_not_everywhere", [facts for p in parts if p.kind is PartKind.HOOK and (facts := _hook_facts(p, home))], note)
    return found


def _too_short(words: int) -> list[dict[str, str]]:
    return [{"words": str(words), "asked": str(README_WORDS)}] if words < README_WORDS else []


def _hook_facts(part: Part, home: PluginHome) -> dict[str, str] | None:
    agents = [t.value for t in home.manifest.flowpad.made_for if cell(PartKind.HOOK, t).carry is Carry.LEFT_OUT]
    return {"hook": part.name, "agents": ",".join(agents), **watches(part)} if agents else None


def watches(part: Part) -> dict[str, str]:
    """When a hook runs: its first event, and the tool it names (``send_reply`` of ``mcp__helpdesk__send_reply``)."""
    event, entries = next(iter(part.body.items()))
    return {"event": event, "tool": str(entries[0].get("matcher") or "").split("__")[-1]}


# ── the Claude directory's own checks ───────────────────────────────────────

#: Looked at above already, in our own words.
_OURS = {"README_TRIVIAL", "README_MISSING"}


def _validate(tree: Tree) -> list[PluginCheckSpec]:
    claude = shutil.which("claude")
    files = {path.removeprefix("claude/"): file for path, file in tree.items() if path.startswith("claude/")}
    if not claude or not files:
        return []
    with tempfile.TemporaryDirectory(prefix="flowpad-plugin-") as folder:
        write_tree(files, Path(folder))
        try:
            said = subprocess.run(  # noqa: S603 - the person's own claude, on a folder just written
                [claude, "plugin", "validate", "--json", "--profile", "directory", folder],
                capture_output=True, text=True, timeout=_VALIDATE_SECONDS,
            )
            findings = json.loads(said.stdout)["directory"]["findings"]
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            # An older claude has no such check. It is an extra look, never a reason to stop.
            return []
    return [
        PluginCheckSpec(
            code="claude_directory", level=CheckLevel.PLACE_REFUSES, place=PlaceId.CLAUDE,
            facts={k: str(f.get(k) or "") for k in ("title", "message", "fix", "file")},
        )
        for f in findings if f.get("blocking") and f.get("code") not in _OURS
    ]


_VALIDATE_SECONDS = 30


def claude_refuses(tree: Tree) -> PluginCheckSpec | None:
    """The first thing the Claude directory would refuse in a release's own files."""
    readme = tree.get("claude/README.md")
    for facts in _too_short(words_in(readme.data.decode("utf-8", "replace")) if readme else 0):
        return PluginCheckSpec(code="readme_short", level=CheckLevel.PLACE_REFUSES, place=PlaceId.CLAUDE, facts=facts)
    return next(iter(_validate(tree)), None)


def directory_findings(home: PluginHome, tree: Tree) -> list[PluginCheckSpec]:
    wanted = home.manifest.flowpad.places.claude and PluginTarget.CLAUDE in home.manifest.flowpad.made_for
    return _validate(tree) if wanted else []


def write_tree(tree: Tree, folder: Path) -> None:
    for rel, file in tree.items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(file.data)
        path.chmod(0o755 if file.executable else 0o644)
