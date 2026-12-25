"""What a plugin's row and page show, read from the project and git each time."""
from __future__ import annotations

import hashlib
from collections import Counter
from datetime import datetime
from pathlib import Path

from flow_sdk.plugins import checks, history, release
from flow_sdk.plugins.build import Tree, build, cells_of
from flow_sdk.plugins.ledger import Ledger
from flow_sdk.plugins.parts import Part, PluginHome, parts_of, stays_in_project
from flow_sdk.plugins.places import repo_of
from flow_sdk.schema.data_spec.agent_plugin_spec import (
    PLUGIN_JSON,
    PartChange,
    PartKind,
    PluginCheckSpec,
    PluginChecksSpec,
    PluginPartSpec,
    PluginReleaseSpec,
    PluginViewSpec,
)


class Look:
    """One reading of a plugin: its files are built once for everything asked of it."""

    def __init__(self, plugin_id: str, plugin_json: Path) -> None:
        self.id, self.home, self.ledger = plugin_id, PluginHome.at(plugin_json), Ledger.of(plugin_id)
        self.parts: list[Part] = parts_of(self.home)
        self.tree: Tree = build(self.home, self.parts, version="0.0.0")
        tags = history.releases(self.home)
        self.last = tags[0].version if tags else ""

    # ── checks ──

    def _directory_key(self) -> str:
        files = "\n".join(f"{p} {f.sha}" for p, f in self.tree.items() if p.startswith("claude/"))
        return hashlib.sha256(files.encode()).hexdigest()

    def checks(self, *, ask_directory: bool) -> list[PluginCheckSpec]:
        """``ask_directory``: also run the Claude directory's own checks; without it they count only when these
        same files were looked at before."""
        found, key = checks.look(self.home, self.parts, self.tree), self._directory_key()
        kept = self.ledger.directory(key)
        if kept is None and ask_directory:
            kept = self.ledger.save_directory(key, checks.directory_findings(self.home, self.tree))
        # What stops a release first, then what one place refuses, then the notes.
        return sorted([*found, *(kept or [])], key=lambda c: list(checks.CheckLevel).index(c.level))

    def checks_page(self) -> PluginChecksSpec:
        return PluginChecksSpec(checks=self.checks(ask_directory=True), fixed=self.ledger.fixes())

    # ── the page ──

    def changes(self) -> dict:
        return release.changed_since(self.home, self.parts, self.last)

    def _documents_changed(self) -> bool:
        """The README, the license or what the manifest says, when no part changed."""
        shas = history.released_files(self.home.root, f"refs/tags/{self.home.tag(self.last)}")
        now = build(self.home, self.parts, version=self.last)
        return any(now[p].sha != shas.get(p) for p in ("README.md", "LICENSE", PLUGIN_JSON) if p in now)

    def view(self, releases: list[PluginReleaseSpec], created_at: datetime | None) -> PluginViewSpec:
        manifest, changed = self.home.manifest, self.changes()
        made_for = [t for t in type(manifest.flowpad.made_for[0]) if t in manifest.flowpad.made_for] if manifest.flowpad.made_for else []
        order = list(PartKind)
        rows = [
            PluginPartSpec(
                kind=p.kind, name=p.name, path=self.home.rel(p.path), description=p.description(),
                change=changed.get(p.key, PartChange.NONE), cells=cells_of(p, made_for),
                **(checks.watches(p) if p.kind is PartKind.HOOK else {}),
            )
            for p in self.parts
        ] + [PluginPartSpec(kind=kind, name=name, change=how) for (kind, name), how in changed.items() if how is PartChange.GONE]
        out = next((r for r in releases if r.running), None)
        # One that is still going out is not yet the version people have.
        has = next((r.version for r in releases if r.released_at and not r.running), "")
        return PluginViewSpec(
            id=self.id, name=manifest.name, description=manifest.description, version=has,
            state=release.state_of(releases), changes=len(changed) or int(bool(self.last) and self._documents_changed()),
            to_fix=sum(c.to_fix for c in self.checks(ask_directory=False)), counts=dict(Counter(p.kind for p in self.parts)),
            created_at=created_at, parts=sorted(rows, key=lambda r: order.index(r.kind)), stays=stays_in_project(self.home),
            made_for=made_for, places=manifest.flowpad.places, repo=repo_of(self.home.root), releasing=out.version if out else "",
        )
