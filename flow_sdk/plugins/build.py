"""A plugin's files, built from the project: one folder per agent, plus the shared standard at the root.

    plugin.json  mcp.json  skills/        the shared standard, for the agents that read it
    claude/  codex/  copilot/             each a whole plugin in that agent's own words
    README.md  LICENSE  CHANGELOG.md

One folder each, because the agents read the same file differently: Codex takes a server's key only as the
name of a variable, Copilot only from its own file, Claude asks the person for it.

Pure: it reads the project and answers with files. Nothing is written, and no key's value can be in the
result, since a server that holds one stops the release (``checks``).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping

from flow_sdk.assets.document import read_document_bytes
from flow_sdk.assets.frontmatter import merge_frontmatter
from flow_sdk.fs_store.indexer.walk import gitignore_walk
from flow_sdk.plugins.parts import Part, PluginHome, hooks_of, script_of
from flow_sdk.plugins.rules import cell
from flow_sdk.schema.data_spec.agent_plugin_spec import (
    FLOWPAD_EXTENSION,
    MCP_SCHEMA,
    PLUGIN_JSON,
    PLUGIN_SCHEMA,
    Carry,
    PartKind,
    PluginTarget,
)

FOLDERS = {PluginTarget.CLAUDE: "claude/", PluginTarget.CODEX: "codex/", PluginTarget.COPILOT: "copilot/"}
#: Never part of a plugin, wherever it is.
_SKIP = {".flow", ".git", ".DS_Store", "__pycache__"}
LICENSES = ("LICENSE", "LICENSE.md", "LICENSE.txt")

_REF = re.compile(r"\$\{([A-Za-z_]\w*)(:-[^}]*)?\}")
_PLUGIN_ROOT = "PLUGIN_ROOT"
#: A path to a script of the project inside a hook's command, with the quotes people put around it.
_PROJECT_SCRIPT = re.compile(
    r"""["']?(?:\$\{?CLAUDE_PROJECT_DIR\}?["']?/|\./)?(?P<path>[\w.-][\w./-]*\.(?:py|sh|js|mjs|cjs|ts|rb|ps1))["']?"""
)


@dataclass(frozen=True)
class TreeFile:
    data: bytes
    executable: bool = False
    #: The project's file it was made from.
    source: Path | None = field(default=None, compare=False)

    @cached_property
    def sha(self) -> str:
        """The name git gives these bytes."""
        return hashlib.sha1(b"blob %d\0" % len(self.data) + self.data).hexdigest()  # noqa: S324 - git's own hash


Tree = dict[str, TreeFile]


def _dump(data: Any) -> TreeFile:
    return TreeFile((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode())


# ── servers and their keys ──────────────────────────────────────────────────


def _texts(body: Mapping[str, Any]) -> list[str]:
    return [
        str(body.get("url") or ""), str(body.get("command") or ""), *(str(a) for a in body.get("args") or ()),
        *(str(v) for field in ("headers", "env") for v in (body.get(field) or {}).values()),
    ]


def keys_of(part: Part) -> list[str]:
    """The keys a server needs from the person: the variables it names with no value to fall back on."""
    if part.kind is not PartKind.MCP:
        return []
    names = (m.group(1) for text in _texts(part.body) for m in _REF.finditer(text) if not m.group(2))
    return list(dict.fromkeys(n for n in names if not n.endswith(_PLUGIN_ROOT) and n != "CLAUDE_PROJECT_DIR"))


def key_title(name: str) -> str:
    return name.replace("_", " ").lower().capitalize()


def _is_remote(body: Mapping[str, Any]) -> bool:
    return bool(body.get("url")) and not body.get("command")


def _codex_server(body: Mapping[str, Any]) -> dict | None:
    """The server in Codex's words, which name a variable and never expand one; None when they cannot."""
    plain = lambda text: not any(m.group(1) != _PLUGIN_ROOT for m in _REF.finditer(text))  # noqa: E731
    if _is_remote(body):
        out: dict[str, Any] = {"type": "http", "url": str(body["url"])}
        if not plain(out["url"]):
            return None
        for name, value in (body.get("headers") or {}).items():
            whole = _REF.fullmatch(str(value).removeprefix("Bearer "))
            if whole and not whole.group(2) and name.lower() == "authorization" and str(value).startswith("Bearer "):
                out["bearer_token_env_var"] = whole.group(1)
            elif whole and not whole.group(2) and not str(value).startswith("Bearer "):
                out.setdefault("env_http_headers", {})[name] = whole.group(1)
            elif plain(str(value)):
                out.setdefault("http_headers", {})[name] = str(value)
            else:
                return None
        return out
    if not all(plain(str(t)) for t in (body.get("command"), *(body.get("args") or ()))):
        return None
    # It does not fill in the plugin's folder either: a server that runs a file of the plugin starts in that folder.
    here = lambda text: text.replace(f"${{{_PLUGIN_ROOT}}}/", "").replace(f"${{{_PLUGIN_ROOT}}}", ".")  # noqa: E731
    out = {"command": here(str(body.get("command") or "")), "args": [here(str(a)) for a in body.get("args") or ()]}
    if any(_PLUGIN_ROOT in text for text in _texts(body)):
        out["cwd"] = "."
    for name, value in (body.get("env") or {}).items():
        if str(value) == f"${{{name}}}":
            out.setdefault("env_vars", []).append(name)
        elif plain(str(value)):
            out.setdefault("env", {})[name] = here(str(value))
        else:
            return None
    return out


def keyless_targets(part: Part) -> frozenset[PluginTarget]:
    """The agents that have no way to give this server the key it needs."""
    if part.kind is not PartKind.MCP:
        return frozenset()
    out = set()
    if any(m.group(1) != _PLUGIN_ROOT for text in _texts(part.body) for m in _REF.finditer(text)):
        out.add(PluginTarget.OTHERS)
    if _codex_server(part.body) is None:
        out.add(PluginTarget.CODEX)
    return frozenset(out)


def cells_of(part: Part, targets: Iterable[PluginTarget]) -> list:
    keyless = keyless_targets(part)
    return [cell(part.kind, target, keyless=keyless) for target in targets]


# ── the files of one part ───────────────────────────────────────────────────


def _bytes(path: Path) -> TreeFile:
    data = path.read_bytes()
    if path.suffix == ".md" and data.startswith(b"---"):
        try:
            # The id Flowpad keeps in a document is this project's, not the plugin's.
            data = merge_frontmatter(data.decode("utf-8"), {}, drop_keys=("id",)).encode()
        except (UnicodeDecodeError, ValueError):
            pass
    return TreeFile(data, bool(path.stat().st_mode & 0o100), path)


def _folder(folder: Path) -> Tree:
    """A part's files. What git ignores there, and what no plugin ever holds, stays out."""
    return {
        path.relative_to(folder).as_posix(): _bytes(path)
        for _dir, _subdirs, files in gitignore_walk(folder)
        for path in files
        if not _SKIP.intersection(path.relative_to(folder).parts) and not path.name.startswith(".env")
    }


def project_file(text: str, root: Path) -> Path | None:
    """The project's own file ``text`` names, or None."""
    rel = re.sub(r"^(?:\$\{?CLAUDE_PROJECT_DIR\}?/|\./)", "", text)
    if not rel or "$" in rel:
        return None
    path = root / rel
    return path if path.is_file() and path.resolve().is_relative_to(root.resolve()) else None


def _server(part: Part, root: Path) -> tuple[dict, Tree]:
    """A server's entry with the project's files it runs moved under ``servers/<name>/``."""
    body = {k: v for k, v in part.body.items() if k not in ("name", "id", "credential", "entrypoint", "transport", "title", "description")}
    base, files = f"servers/{part.name}", {}
    if _is_remote(body):
        return body, files
    if entry := part.body.get("entrypoint"):
        files = {k: v for k, v in _folder(part.path.parent).items() if k != "mcp.json"}
        body["args"] = [*(body.get("args") or ()), f"${{{_PLUGIN_ROOT}}}/{base}/{entry}"]
        return body, {f"{base}/{k}": v for k, v in files.items()}

    def moved(text: str) -> str:
        path = project_file(text, root)
        if path is None:
            return text
        if path.parent.name == part.name:
            files.update({f"{base}/{k}": v for k, v in _folder(path.parent).items()})
        else:
            files[f"{base}/{path.name}"] = _bytes(path)
        return f"${{{_PLUGIN_ROOT}}}/{base}/{path.name}"

    if body.get("command"):
        body["command"] = moved(str(body["command"]))
    if body.get("args"):
        body["args"] = [moved(str(a)) for a in body["args"]]
    return body, files


def _command_as_skill(part: Part) -> TreeFile:
    doc = read_document_bytes(part.path.read_bytes())
    about = str(doc.fields.get("description") or f"Use when asked for /{part.name}.")
    body = doc.body.replace("$ARGUMENTS", "what the person asked for").strip()
    return TreeFile(merge_frontmatter(f"{body}\n", {"name": part.name, "description": about}).encode(), source=part.path)


class _Agent:
    """One agent's folder while it is written."""

    def __init__(self, target: PluginTarget, name: str, parts: list[Part], root: Path) -> None:
        self.target, self.plugin, self.root = target, name, root
        self.files: Tree = {}
        self.servers: dict[str, dict] = {}
        self.hooks: dict[str, list] = {}
        self.server_names = [p.name for p in parts if p.kind is PartKind.MCP]
        skills = {p.name for p in parts if p.kind is PartKind.SKILL}
        for part in parts:
            carry = cell(part.kind, target, keyless=keyless_targets(part)).carry
            if carry is Carry.AS_IS:
                getattr(self, f"_{part.kind.value}")(part)
            elif carry is Carry.AS_SKILL and part.name not in skills:
                self._text(f"skills/{part.name}/SKILL.md", _command_as_skill(part))

    def tool_name(self, text: str) -> str:
        """``mcp__<server>__`` is a project server's tool in Claude Code; a plugin's is named otherwise."""
        for server in self.server_names:
            own = f"mcp__plugin_{self.plugin}_{server}__" if self.target is PluginTarget.CLAUDE else f"{server}-"
            text = text.replace(f"mcp__{server}__", own)
        return text

    def _text(self, path: str, file: TreeFile) -> None:
        if self.target in (PluginTarget.CLAUDE, PluginTarget.COPILOT) and path.endswith(".md"):
            try:
                file = replace(file, data=self.tool_name(file.data.decode("utf-8")).encode())
            except UnicodeDecodeError:
                pass
        self.files[path] = file

    def _skill(self, part: Part) -> None:
        for rel, file in _folder(part.path).items():
            self._text(f"skills/{part.name}/{rel}", file)

    def _subagent(self, part: Part) -> None:
        suffix = ".agent.md" if self.target is PluginTarget.COPILOT else ".md"
        self._text(f"agents/{part.name}{suffix}", _bytes(part.path))

    def _command(self, part: Part) -> None:
        self._text(f"commands/{part.name}.md", _bytes(part.path))

    def _mcp(self, part: Part) -> None:
        body, files = _server(part, self.root)
        self.files.update(files)
        self.servers[part.name] = self._say(body, keys_of(part))

    def _say(self, body: dict, keys: list[str]) -> dict:
        """A server's entry in this agent's words."""
        if self.target is PluginTarget.CODEX:
            return _codex_server(body) or {}
        remote = _is_remote(body)
        kind = str(body.get("type") or ("http" if remote else "stdio"))
        if self.target is PluginTarget.CLAUDE:
            text = json.dumps({**body, "type": kind}).replace(f"${{{_PLUGIN_ROOT}}}", "${CLAUDE_PLUGIN_ROOT}")
            for key in keys:
                text = text.replace(f"${{{key}}}", f"${{user_config.{key}}}")
            return json.loads(text)
        if self.target is PluginTarget.COPILOT:
            return {**body, "type": kind, "tools": ["*"]}
        return {**body, "type": "streamable-http" if kind == "http" else kind}

    def _hook(self, part: Part) -> None:
        for event, entries in part.body.items():
            for entry in entries:
                handlers = [{**h, "command": self._script(str(h["command"]))} for h in entry["hooks"]]
                matcher = {"matcher": self.tool_name(entry["matcher"])} if entry.get("matcher") else {}
                self.hooks.setdefault(event, []).append({**matcher, "hooks": handlers})

    def _script(self, command: str) -> str:
        """The command with the project's script moved into the plugin."""

        def moved(match: re.Match) -> str:
            path = project_file(match["path"], self.root)
            if path is None:
                return match[0]
            self.files[f"scripts/{path.name}"] = _bytes(path)
            return f'"${{CLAUDE_PLUGIN_ROOT}}/scripts/{path.name}"'

        # Copilot sets CLAUDE_PLUGIN_ROOT for a hook too, so both run the same command.
        return _PROJECT_SCRIPT.sub(moved, command)


def _public(raw: Mapping[str, Any], version: str) -> dict:
    """The manifest without what only Flowpad needs."""
    out = {k: v for k, v in raw.items() if k not in ("$schema", "version", "extensions")}
    others = {k: v for k, v in (raw.get("extensions") or {}).items() if k != FLOWPAD_EXTENSION}
    return {**out, "version": version, **({"extensions": others} if others else {})}


def _asked(parts: list[Part]) -> dict[str, dict]:
    """What Claude Code asks the person when they install."""
    return {
        key: {"type": "string", "title": key_title(key), "description": f"Your own {key_title(key).lower()}", "sensitive": True}
        for part in parts for key in keys_of(part)
    }


def documents(home: PluginHome) -> Tree:
    """The README and the license, the project's own when the plugin's folder has none of its own."""
    out: Tree = {}
    if (home.folder / "README.md").is_file():
        out["README.md"] = _bytes(home.folder / "README.md")
    found = next((p for folder in (home.folder, home.root) for n in LICENSES if (p := folder / n).is_file()), None)
    if found is not None:
        out["LICENSE"] = TreeFile(found.read_bytes(), source=found)
    return out


def build(home: PluginHome, parts: list[Part], *, version: str, changelog: str = "") -> Tree:
    """The whole release tree."""
    raw = json.loads((home.folder / PLUGIN_JSON).read_text(encoding="utf-8"))
    public, name = _public(raw, version), home.manifest.name
    shared = documents(home)
    if changelog:
        shared["CHANGELOG.md"] = TreeFile(changelog.encode())
    made_for = set(home.manifest.flowpad.made_for)
    tree: Tree = {**shared, PLUGIN_JSON: _dump({"$schema": PLUGIN_SCHEMA, **public})}

    def write(target: PluginTarget) -> _Agent:
        agent = _Agent(target, name, parts, home.root)
        tree.update({FOLDERS.get(target, "") + path: file for path, file in agent.files.items()})
        if target in FOLDERS:
            tree.update({FOLDERS[target] + path: file for path, file in shared.items()})
        return agent

    if made_for & {PluginTarget.OTHERS, PluginTarget.OPENCODE}:
        # OpenCode reads the same skills; its servers are its own settings, so it is never the one that adds them.
        root = write(PluginTarget.OTHERS if PluginTarget.OTHERS in made_for else PluginTarget.OPENCODE)
        if root.servers:
            tree["mcp.json"] = _dump({"$schema": MCP_SCHEMA, "mcpServers": root.servers})
    own = {k: v for k, v in public.items() if k != "extensions"}
    if PluginTarget.CLAUDE in made_for:
        agent, asked = write(PluginTarget.CLAUDE), _asked(parts)
        tree["claude/.claude-plugin/plugin.json"] = _dump({**own, **({"userConfig": asked} if asked else {})})
        if agent.servers:
            tree["claude/.mcp.json"] = _dump({"mcpServers": agent.servers})
        if agent.hooks:
            tree["claude/hooks/hooks.json"] = _dump({"hooks": agent.hooks})
    if PluginTarget.CODEX in made_for:
        agent = write(PluginTarget.CODEX)
        links = {"skills": "./skills/"} if any(p.startswith("codex/skills/") for p in tree) else {}
        if agent.servers:
            tree["codex/.mcp.json"] = _dump({"mcpServers": agent.servers})
            links["mcpServers"] = "./.mcp.json"
        tree["codex/.codex-plugin/plugin.json"] = _dump({**own, **links})
    if PluginTarget.COPILOT in made_for:
        agent = write(PluginTarget.COPILOT)
        links = {k: f"{k}/" for k in ("skills", "agents", "commands") if any(p.startswith(f"copilot/{k}/") for p in tree)}
        if agent.servers:
            tree["copilot/.mcp.json"] = _dump({"mcpServers": agent.servers})
            links["mcpServers"] = ".mcp.json"
        if agent.hooks:
            tree["copilot/hooks/hooks.json"] = _dump({"version": 1, "hooks": agent.hooks})
            links["hooks"] = "hooks/hooks.json"
        tree["copilot/plugin.json"] = _dump({**own, **links})
    return dict(sorted(tree.items()))


# ── a tree read back as parts ───────────────────────────────────────────────

def sources_of(tree: Tree, parts: Iterable[Part]) -> list[Path]:
    """The project's files a tree was made from."""
    return sorted({f.source for f in tree.values() if f.source} | {p.path for p in parts if p.path.is_file()})


def is_index(path: str) -> bool:
    """A file whose TEXT is needed to tell a tree's parts; the rest is told by path and hash."""
    return PurePosixPath(path).name in (PLUGIN_JSON, "mcp.json", ".mcp.json", "hooks.json")


PartKey = tuple[PartKind, str]


def tree_parts(shas: Mapping[str, str], texts: Mapping[str, str]) -> dict[PartKey, dict[str, str]]:
    """``{part: {agent folder: digest}}`` of a release tree: the one just built, or one git holds. The two are
    read the same way, so "changed" needs nothing stored beside the release."""
    found: dict[PartKey, dict[str, list[str]]] = {}

    def add(kind: PartKind, name: str, folder: str, what: str) -> None:
        found.setdefault((kind, name), {}).setdefault(folder, []).append(what)

    split = {path: _agent_folder(path) for path in shas}
    commands = {PurePosixPath(rel).stem for _f, rel in split.values() if rel.startswith("commands/")}
    # An agent without commands got one as a skill: the same part, in another form.
    own_skills = {rel.split("/")[1] for folder, rel in split.values() if rel.startswith("skills/") and folder in ("claude/", "copilot/")}
    scripts: dict[tuple[str, str], str] = {}
    for path, sha in shas.items():
        folder, rel = split[path]
        bits = rel.split("/")
        if bits[0] == "skills" and len(bits) > 2:
            kind = PartKind.COMMAND if bits[1] in commands and bits[1] not in own_skills else PartKind.SKILL
            add(kind, bits[1], folder, f"{'/'.join(bits[2:])} {sha}")
        elif bits[0] == "agents":
            add(PartKind.SUBAGENT, bits[-1].removesuffix(".md").removesuffix(".agent"), folder, sha)
        elif bits[0] == "commands":
            add(PartKind.COMMAND, bits[-1].removesuffix(".md"), folder, sha)
        elif bits[0] == "servers":
            add(PartKind.MCP, bits[1], folder, f"{'/'.join(bits[2:])} {sha}")
        elif bits[0] == "scripts":
            scripts[folder, bits[-1]] = sha
    for path, text in texts.items():
        folder, rel = split.get(path, ("", path))
        data = json.loads(text)
        if rel in ("mcp.json", ".mcp.json"):
            for name, body in (data.get("mcpServers") or {}).items():
                add(PartKind.MCP, name, folder, json.dumps(body, sort_keys=True))
        elif rel == "hooks/hooks.json":
            for name, events in hooks_of(data).items():
                add(PartKind.HOOK, name, folder, json.dumps(events, sort_keys=True))
                used = {PurePosixPath(script_of(h["command"])).name for es in events.values() for e in es for h in e["hooks"]}
                for script in sorted(used):
                    add(PartKind.HOOK, name, folder, scripts.get((folder, script), ""))
    return {key: {folder: "\n".join(sorted(whats)) for folder, whats in folders.items()} for key, folders in found.items()}


def _agent_folder(path: str) -> tuple[str, str]:
    folder = next((f for f in FOLDERS.values() if path.startswith(f)), "")
    return folder, path[len(folder):]


def parts_in(tree: Tree) -> dict[PartKey, dict[str, str]]:
    return tree_parts({p: f.sha for p, f in tree.items()}, {p: f.data.decode() for p, f in tree.items() if is_index(p)})
