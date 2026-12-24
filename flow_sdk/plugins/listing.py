"""What a release holds, read back from its own files: the page a person installs from, and a project that uses it."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

from flow_sdk.assets.document import read_document_bytes
from flow_sdk.plugins.build import FOLDERS, Tree, TreeFile, parts_in
from flow_sdk.schema.data_spec.agent_plugin_spec import PartKind, PluginTarget, PublishedPartSpec

_DOCS = {PartKind.SKILL: "skills/{}/SKILL.md", PartKind.COMMAND: "commands/{}.md", PartKind.SUBAGENT: "agents/{}.md"}
_IN_ORDER = (*FOLDERS.items(), (PluginTarget.OTHERS, ""))


def read_tree(folder: Path) -> Tree:
    """The files of a release Flowpad wrote (the ledger's copy, never a checkout: :func:`release.tree_at` reads one)."""
    return {
        p.relative_to(folder).as_posix(): TreeFile(p.read_bytes(), bool(p.stat().st_mode & 0o100))
        for p in sorted(folder.rglob("*")) if p.is_file()
    }


def _json(tree: Tree, path: str) -> dict:
    return json.loads(tree[path].data) if path in tree else {}


def contents(tree: Tree) -> list[PublishedPartSpec]:
    out = []
    for (kind, name), folders in parts_in(tree).items():
        folder = next(f for _t, f in _IN_ORDER if f in folders)
        facts: dict = {"agents": [t for t, f in _IN_ORDER if f in folders]}
        if doc := tree.get(folder + _DOCS.get(kind, "").format(name)):
            facts["description"] = str(read_document_bytes(doc.data).fields.get("description") or "")
        elif kind is PartKind.MCP:
            servers = _json(tree, f"{folder}.mcp.json" if folder else "mcp.json").get("mcpServers", {})
            facts["host"] = urlsplit(str(servers.get(name, {}).get("url") or "")).hostname or ""
        elif kind is PartKind.HOOK:
            facts |= _when(_json(tree, f"{folder}hooks/hooks.json"), name)
        out.append(PublishedPartSpec(kind=kind, name=name, **facts))
    order = list(PartKind)
    return sorted(out, key=lambda p: (order.index(p.kind), p.name))


def _when(hooks: dict, name: str) -> dict[str, str]:
    from flow_sdk.plugins.parts import hooks_of  # noqa: PLC0415

    event, entries = next(iter(hooks_of(hooks)[name].items()))
    matcher = str(entries[0].get("matcher") or "")
    return {"event": event, "tool": matcher.split("__")[-1]}


def asks(tree: Tree) -> list[str]:
    """The variables the plugin's servers take from the person."""
    from flow_sdk.plugins.build import keys_of  # noqa: PLC0415
    from flow_sdk.plugins.parts import Part  # noqa: PLC0415

    found = list(_json(tree, "claude/.claude-plugin/plugin.json").get("userConfig") or {})
    for path in ("copilot/.mcp.json", "mcp.json"):
        for name, body in _json(tree, path).get("mcpServers", {}).items():
            found += keys_of(Part(PartKind.MCP, name, Path(path), body))
    for body in _json(tree, "codex/.mcp.json").get("mcpServers", {}).values():
        found += [body[k] for k in ("bearer_token_env_var",) if k in body]
        found += [*(body.get("env_http_headers") or {}).values(), *(body.get("env_vars") or ())]
    return list(dict.fromkeys(found))
