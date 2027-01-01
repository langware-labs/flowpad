"""Writing ``plugin.json``: a new plugin, its parts, its settings, and a part the last release had."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Iterable

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.assets.document import read_document
from flow_sdk.capsules.atomic import atomic_write
from flow_sdk.plugins import history
from flow_sdk.plugins.build import LICENSES, PartKey
from flow_sdk.plugins.fixes import write_readme
from flow_sdk.plugins.parts import PluginHome, _find, as_ref, hooks_in, parts_of, project_parts, servers_in
from flow_sdk.schema.data_spec.agent_plugin_spec import (
    FLOWPAD_EXTENSION,
    PLUGIN_JSON,
    PLUGIN_SCHEMA,
    PartKind,
    PluginPartRef,
    PluginPlacesSpec,
    PluginTarget,
)
from flow_sdk.utils.git import _sync


def patch(path: Path, fields: dict[str, Any], block: dict[str, Any] | None = None) -> None:
    """Change ``fields`` of the manifest and ``block`` of Flowpad's part of it. Every other key stays."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    extensions = {**(raw.get("extensions") or {})}
    extensions[FLOWPAD_EXTENSION] = {**(extensions.get(FLOWPAD_EXTENSION) or {}), **(block or {})}
    text = json.dumps({**raw, **fields, "extensions": extensions}, indent=2, ensure_ascii=False) + "\n"
    if text != path.read_text(encoding="utf-8"):
        atomic_write(path, text.encode())


def _refs(root: Path, chosen: Iterable[PartKey]) -> list[dict[str, str]]:
    wanted = set(chosen)
    return [as_ref(p, root).model_dump(mode="json", exclude_defaults=True) for p in project_parts(root) if p.key in wanted]


def _first_words(root: Path) -> str:
    """The first paragraph of the project's README, as a start for what the plugin does."""
    try:
        text = read_document(root / "README.md").body
    except (OSError, ValueError):
        return ""
    blocks = (" ".join(b.split()) for b in text.split("\n\n"))
    return next((b for b in blocks if b and not b.startswith(("#", "!", "<", "[", "```", "-"))), "")[:300]


def create(root: Path, name: str, chosen: Iterable[PartKey]) -> Path:
    """A new plugin: the project's own ``plugin.json``, or ``plugins/<name>/`` when it has one already."""
    path = root / PLUGIN_JSON
    if path.exists():
        path = root / "plugins" / name / PLUGIN_JSON
        if path.exists():
            raise FileExistsError(f"{name} is already a plugin of this project")
    author, found = _sync(str(root), "config", "user.name"), next((root / n for n in LICENSES if (root / n).is_file()), None)
    manifest = {
        "$schema": PLUGIN_SCHEMA, "name": name, "description": _first_words(root),
        **({"author": {"name": author}} if author else {}),
        **({"license": "MIT"} if found and "MIT License" in found.read_text(encoding="utf-8", errors="replace") else {}),
        "extensions": {FLOWPAD_EXTENSION: {"id": str(mint_uuid()), "parts": _refs(root, chosen)}},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode())
    home = PluginHome.at(path)
    if not (home.folder / "README.md").exists():
        write_readme(home, parts_of(home))
    return path


def set_parts(home: PluginHome, chosen: Iterable[PartKey]) -> None:
    patch(home.folder / PLUGIN_JSON, {}, {"parts": _refs(home.root, chosen)})


def set_settings(
    home: PluginHome, *, name: str | None = None, description: str | None = None,
    made_for: list[PluginTarget] | None = None, places: PluginPlacesSpec | None = None,
) -> None:
    fields = {k: v for k, v in (("name", name), ("description", description)) if v is not None}
    block: dict[str, Any] = {}
    if made_for is not None:
        block["madeFor"] = [t.value for t in PluginTarget if t in made_for]
    if places is not None:
        block["places"] = places.model_dump(mode="json")
    patch(home.folder / PLUGIN_JSON, fields, block)


def keep(home: PluginHome, key: PartKey) -> None:
    """Bring back a part the last release has: from the project's own history at that release, as it was."""
    from flow_sdk.assets.types.agent_plugin import manifest_of  # noqa: PLC0415

    last = next((r for r in history.releases(home) if r.facts.get("source")), None)
    source = last.facts["source"] if last else ""
    then = _sync(str(home.root), "show", f"{source}:{home.rel(home.folder / PLUGIN_JSON)}")
    refs = manifest_of(json.loads(then)).flowpad.parts or [] if then else []
    ref = next((r for r in refs if (r.kind, r.name or Path(r.path).name.removesuffix(".md")) == key), None)
    if ref is None:
        raise LookupError(f"{key[1]} is not in the last release's project files")
    if _find(ref, home.root) is None:
        _restore(home.root, source, ref)
    held = home.manifest.flowpad.parts or []
    patch(home.folder / PLUGIN_JSON, {}, {"parts": [r.model_dump(mode="json", exclude_defaults=True) for r in (*held, ref)]})


def _restore(root: Path, source: str, ref: PluginPartRef) -> None:
    path = root / ref.path
    if ref.name and path.is_file():
        _restore_entry(path, _sync(str(root), "show", f"{source}:{ref.path}"), ref)
        return
    with TemporaryDirectory(prefix="flowpad-plugin-") as folder:
        held = Path(folder) / "part.zip"
        _sync(str(root), "archive", "--format=zip", "-o", str(held), source, "--", ref.path)
        with zipfile.ZipFile(held) as archive:
            archive.extractall(root)  # noqa: S202 - git's own archive of this project's paths


def _restore_entry(path: Path, then: str, ref: PluginPartRef) -> None:
    """One server or hook of a file that holds others."""
    with TemporaryDirectory(prefix="flowpad-plugin-") as folder:
        old = Path(folder) / path.name
        old.write_text(then, encoding="utf-8")
        data = json.loads(path.read_text(encoding="utf-8"))
        if ref.kind is PartKind.MCP:
            data.setdefault("mcpServers", {})[ref.name] = servers_in(old)[ref.name]
        else:
            for event, entries in hooks_in(old)[ref.name].items():
                data.setdefault("hooks", {}).setdefault(event, []).extend(entries)
    atomic_write(path, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode())
