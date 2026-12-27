"""One release, from the project's files to every place it goes.

Each step is saved as it ends and asks first whether it was already done, so a release that stopped (a lost
network, a restart) goes on where it was: nothing is written or tagged twice.
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Awaitable, Callable

from flow_sdk.capsules.atomic import atomic_write
from flow_sdk.plugins import checks, history, places, version
from flow_sdk.plugins.build import Tree, TreeFile, build, parts_in, sources_of
from flow_sdk.plugins.fixes import KEY
from flow_sdk.plugins.ledger import Ledger
from flow_sdk.plugins.listing import asks, contents, read_tree
from flow_sdk.plugins.parts import Part, PluginHome, parts_of, stays_in_project
from flow_sdk.schema.data_spec.agent_plugin_spec import (
    PLUGIN_JSON,
    CheckLevel,
    PlaceId,
    PlaceState,
    PluginPartSpec,
    PluginReleaseSpec,
    PluginState,
    PublishedPluginSpec,
    ReleasePlaceSpec,
    ReleasePlanSpec,
    ReleaseStepId,
)
from flow_sdk.utils.git import _sync, git_current_branch, git_head

if TYPE_CHECKING:
    from flow_sdk.builtin.faas.git_repo import GitRepo

Publish = Callable[[PublishedPluginSpec], Awaitable[None]]
#: Every manifest of a release that names its version.
_VERSIONED = (PLUGIN_JSON, "claude/.claude-plugin/plugin.json", "codex/.codex-plugin/plugin.json", "copilot/plugin.json")


class ReleaseStopped(RuntimeError):
    """A step that cannot go on. ``code`` when the UI has the words for it."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


class PlaceRefused(RuntimeError):
    """One place did not take the release; the others go on."""

    def __init__(self, code: str, detail: str = "", state: PlaceState = PlaceState.FAILED) -> None:
        super().__init__(detail or code)
        self.code, self.detail, self.state = code, detail, state


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── what was, and what would be ─────────────────────────────────────────────


def releases_of(home: PluginHome, ledger: Ledger) -> list[PluginReleaseSpec]:
    """Every version, newest first: git's tags, with what this machine knows of each, and one that has not
    reached GitHub yet."""
    kept, tags = ledger.releases(), history.releases(home)
    withdrawn = {t.facts["withdraws"]: t.facts.get("reason") or t.notes for t in tags if t.facts.get("withdraws")}
    out = []
    for tag in tags:
        known = kept.pop(tag.version, None) or PluginReleaseSpec(
            version=tag.version,
            places=[ReleasePlaceSpec(id=PlaceId.GITHUB, state=PlaceState.LIVE, code="tag", facts={"tag": tag.tag})],
        )
        out.append(known.model_copy(update={
            "notes": tag.notes, "author": tag.author, "released_at": tag.at, "withdrawn": withdrawn.get(tag.version, ""),
            "withdraws": tag.facts.get("withdraws", ""), "same_as": tag.facts.get("same_as", ""), "why": tag.facts.get("reason", ""),
        }))
    unfinished = [r for r in kept.values() if not tags or history.version_key(r.version) > history.version_key(tags[0].version)]
    return sorted([*out, *unfinished], key=lambda r: history.version_key(r.version), reverse=True)


def changed_since(home: PluginHome, parts: list[Part], last: str) -> dict:
    if not last:
        return {}
    now = parts_in(build(home, parts, version=last))
    return version.changes(now, history.released_parts(home, f"refs/tags/{home.tag(last)}"))


def plan(home: PluginHome, parts: list[Part], ledger: Ledger) -> ReleasePlanSpec:
    tags = history.releases(home)
    last = tags[0] if tags else None
    changed = changed_since(home, parts, last.version if last else "")
    asked = {f.facts["server"] for f in ledger.fixes() if f.code == KEY}
    return ReleasePlanSpec(
        versions=version.next_versions(last.version if last else ""),
        suggested=version.suggested(changed, last.version if last else ""),
        notes=version.draft_notes(home, parts, changed, last, asked),
        gone=[PluginPartSpec(kind=kind, name=name, change=how) for (kind, name), how in changed.items() if how == "gone"],
        places=places.wanted_places(home),
        repo=places.repo_of(home.root),
    )


def state_of(releases: list[PluginReleaseSpec]) -> PluginState:
    if not releases:
        return PluginState.NOT_RELEASED
    newest = releases[0]
    if newest.running:
        return PluginState.RELEASING
    refused = any(p.state in (PlaceState.NOT_ACCEPTED, PlaceState.FAILED) for p in newest.places)
    return PluginState.NEEDS_ATTENTION if refused or newest.error or newest.error_code else PluginState.LIVE


def withdrawal(releases: list[PluginReleaseSpec], withdraws: str, why: str) -> PluginReleaseSpec:
    """The release that takes ``withdraws`` back: the files of the one before it, as the next version."""
    good = [r for r in releases if r.released_at and not r.withdrawn and not r.withdraws]
    target = next((r for r in good if history.version_key(r.version) < history.version_key(withdraws)), None)
    if target is None:
        raise ReleaseStopped("There is no earlier version to go back to.", "nothing_before")
    major, minor, patch = history.version_key(releases[0].version)
    return PluginReleaseSpec(
        version=f"{major}.{minor}.{patch + 1}", withdraws=withdraws, why=why, same_as=target.version,
        notes=f"{withdraws} is withdrawn: {why}".rstrip(": "),
    )


# ── the run ─────────────────────────────────────────────────────────────────


class Run:
    def __init__(self, home: PluginHome, typeid: str, ledger: Ledger, repo: "GitRepo", publish: Publish, changed: Callable[[], Awaitable[None]]) -> None:
        self.home, self.typeid, self.ledger, self.repo, self.publish, self.changed = home, typeid, ledger, repo, publish, changed
        self.parts = parts_of(home)

    async def _save(self, release: PluginReleaseSpec, **update) -> PluginReleaseSpec:
        release = self.ledger.save(release.model_copy(update=update))
        await self.changed()
        return release

    async def go(self, release: PluginReleaseSpec, only: PlaceId | None = None) -> PluginReleaseSpec:
        """Every step that is not done yet; or, of a release that is out, one place again."""
        steps = [ReleaseStepId.CHECKED, ReleaseStepId.WRITTEN, *(ReleaseStepId(p.id.value) for p in release.places)]
        done = [s for s in release.steps if only is None or s.value != only.value]
        if ReleaseStepId.GITHUB not in done and not self.ledger.files(release.version).is_dir():
            done = [s for s in done if s is not ReleaseStepId.WRITTEN]
        release = await self._save(release, steps=done, error="", error_code="", running=True)
        try:
            for step in steps:
                if step in release.steps:
                    continue
                if step in (ReleaseStepId.CHECKED, ReleaseStepId.WRITTEN):
                    release = await getattr(self, f"_{step.value}")(release)
                else:
                    release = await self._place(release, PlaceId(step.value))
                release = await self._save(release, steps=[*release.steps, step])
        except ReleaseStopped as stopped:
            return await self._save(release, running=False, error=str(stopped), error_code=stopped.code)
        self.ledger.save_fixes([])
        shutil.rmtree(self.ledger.files(release.version), ignore_errors=True)
        return await self._save(release, running=False)

    # ── before anything leaves ──

    async def _checked(self, release: PluginReleaseSpec) -> PluginReleaseSpec:
        if release.same_as:
            return release  # These files were released once; what they are is not looked at again.
        tree = build(self.home, self.parts, version=release.version)
        blocking = [c.code for c in checks.look(self.home, self.parts, tree) if c.level is CheckLevel.BLOCKS]
        if blocking:
            raise ReleaseStopped(", ".join(blocking), "checks")
        return release

    async def _written(self, release: PluginReleaseSpec) -> PluginReleaseSpec:
        out = self.ledger.files(release.version)
        shutil.rmtree(out, ignore_errors=True)
        checks.write_tree(await asyncio.to_thread(self._tree, release), out)
        return release.model_copy(update={"left_out": [] if release.same_as else stays_in_project(self.home)})

    def _tree(self, release: PluginReleaseSpec) -> Tree:
        changelog = self._changelog(release)
        if not release.same_as:
            return build(self.home, self.parts, version=release.version, changelog=changelog)
        tree = tree_at(self.home.root, self.home.tag(release.same_as))
        for path in _VERSIONED:
            if path in tree:
                data = {**json.loads(tree[path].data), "version": release.version}
                tree[path] = TreeFile((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode())
        for path in tree:
            if path.endswith("CHANGELOG.md"):
                tree[path] = TreeFile(changelog.encode())
        return tree

    def _changelog(self, release: PluginReleaseSpec) -> str:
        rows = [(release.version, _now(), release.notes), *((r.version, r.at, r.notes) for r in history.releases(self.home) if r.version != release.version)]
        return "\n\n".join(["# Changelog", *(f"## {v}{f' - {at:%Y-%m-%d}' if at else ''}\n\n{notes}".rstrip() for v, at, notes in rows)]) + "\n"

    # ── each place ──

    def _with(self, release: PluginReleaseSpec, place: PlaceId | None, **update) -> PluginReleaseSpec:
        rows = [p.model_copy(update={"facts": {}, "detail": "", "url": "", **update}) if p.id is place else p for p in release.places]
        return release.model_copy(update={"places": rows})

    async def _place(self, release: PluginReleaseSpec, place: PlaceId) -> PluginReleaseSpec:
        release = await self._save(self._with(release, place, state=PlaceState.RUNNING))
        try:
            return self._with(release, place, **await getattr(self, f"_{place.value}")(release))
        except PlaceRefused as refused:
            return self._with(release, place, state=refused.state, code=refused.code, detail=refused.detail)

    async def _github(self, release: PluginReleaseSpec) -> dict:
        """The plugin's own files on the project's branch, then the release on its own branch, with its tag."""
        root, tag = self.home.root, self.home.tag(release.version)
        paths = await asyncio.to_thread(self._own_files, release.version)
        pushed = await self.repo.push(paths, f"{self.home.manifest.name} {release.version}")
        if pushed.kind == "nothing" and await asyncio.to_thread(_sync, str(root), "log", "-1", "--format=%H", "@{u}..", "--", *paths):
            # A commit an earlier try made and could not send is still here.
            pushed = await self.repo.push_commits()
        if not pushed.ok:
            raise ReleaseStopped(pushed.message, f"push_{pushed.kind}")
        source = git_head(str(root))
        notes = history.tag_message(release.notes, plugin=self.typeid, source=source, withdraws=release.withdraws, same_as=release.same_as, reason=release.why)
        out = await self.repo.publish_tree(
            str(self.ledger.files(release.version)), branch=self.home.branch, tag=tag, tag_message=notes,
            message=f"{self.home.manifest.name} {release.version}\n\n{release.notes}\n\nSource: {source}",
        )
        if not out.ok:
            raise ReleaseStopped(out.message, f"push_{out.kind}")
        return await asyncio.to_thread(self._on_github, tag)

    def _own_files(self, number: str) -> list[str]:
        """The files of the project a release commits, written as they should be."""
        root = self.home.root
        for rel, text in places.install_files(self.home, number).items():
            path = root / rel
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(path, text.encode())
        self._stamp(number)
        mine = {*sources_of(build(self.home, self.parts, version=number), self.parts), self.home.folder / PLUGIN_JSON}
        return sorted({self.home.rel(p) for p in mine} | {r for r in places.INSTALL_FILES.values() if (root / r).is_file()})

    def _on_github(self, tag: str) -> dict:
        root = self.home.root
        repo, default = places.repo_of(root), self._default_branch()
        there = {"repo": repo, "tag": tag}
        url = f"https://github.com/{repo}/releases/tag/{tag}"
        if places.installable_from(self.home, f"refs/remotes/origin/{default}"):
            return {"state": PlaceState.LIVE, "code": "tag", "facts": there, "url": url}
        facts = {**there, "branch": git_current_branch(str(root)), "default": default}
        return {"state": PlaceState.NEEDS_YOU, "code": "merge_install_files", "facts": facts, "url": f"https://github.com/{repo}/compare/{default}...{facts['branch']}"}

    def _stamp(self, number: str) -> None:
        path = self.home.folder / PLUGIN_JSON
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("version") != number:
            atomic_write(path, (json.dumps({**raw, "version": number}, indent=2, ensure_ascii=False) + "\n").encode())

    def _default_branch(self) -> str:
        said = re.search(r"ref: refs/heads/(\S+)\s+HEAD", _sync(str(self.home.root), "ls-remote", "--symref", "origin", "HEAD"))
        return said[1] if said else "main"

    async def _flowpad(self, release: PluginReleaseSpec) -> dict:
        await self.publish(await asyncio.to_thread(lambda: published(self.home, self.typeid, release, read_tree_of(self.home, self.ledger, release))))
        return {"state": PlaceState.LIVE, "code": "use"}

    def _live_before(self, release: PluginReleaseSpec, place: PlaceId) -> str:
        """The version people have there now."""
        rows = sorted(self.ledger.releases().values(), key=lambda r: history.version_key(r.version), reverse=True)
        return next((r.version for r in rows if r.version != release.version and any(p.id is place and p.state is PlaceState.LIVE for p in r.places)), "")

    def _never_reached(self, release: PluginReleaseSpec, place: PlaceId) -> dict | None:
        """A withdrawn version that never got to a place has nothing to take back there."""
        has = self._live_before(release, place)
        if not release.withdraws or not has or has == release.withdraws:
            return None
        return {"state": PlaceState.LIVE, "code": "never_live", "facts": {"version": release.withdraws, "has": release.same_as}}

    async def _claude(self, release: PluginReleaseSpec) -> dict:
        if kept := self._never_reached(release, PlaceId.CLAUDE):
            return kept
        tree, has = await asyncio.to_thread(read_tree_of, self.home, self.ledger, release), self._live_before(release, PlaceId.CLAUDE)
        if refused := await asyncio.to_thread(checks.claude_refuses, tree):
            return {"state": PlaceState.NOT_ACCEPTED, "code": refused.code, "facts": {**refused.facts, "has": has}, "url": places.SUBMIT_CLAUDE}
        if has:
            return {"state": PlaceState.SCANNING, "code": "scanning", "facts": {"has": has}, "url": places.MANAGE_CLAUDE}
        return {"state": PlaceState.NEEDS_YOU, "code": "submit", "facts": {"branch": self.home.branch, "folder": "claude"}, "url": places.SUBMIT_CLAUDE}

    async def _codex(self, release: PluginReleaseSpec) -> dict:
        if kept := self._never_reached(release, PlaceId.CODEX):
            return kept
        return {"state": PlaceState.NEEDS_YOU, "code": "upload", "facts": {"has": self._live_before(release, PlaceId.CODEX)}, "url": places.SUBMIT_CODEX}


# ── a release's files, from git ─────────────────────────────────────────────


def archive(root: Path, ref: str, to: Path) -> Path:
    """``ref`` (a tag, or a folder of one as ``tag:folder``) as a zip."""
    to.parent.mkdir(parents=True, exist_ok=True)
    _sync(str(root), "archive", "--format=zip", "-o", str(to), ref)
    if not to.is_file():
        raise ReleaseStopped(f"{ref} is not in this checkout. Fetch it and try again.", "not_fetched")
    return to


def tree_at(root: Path, ref: str) -> Tree:
    with tempfile.TemporaryDirectory(prefix="flowpad-plugin-") as folder:
        with zipfile.ZipFile(archive(root, ref, Path(folder) / "release.zip")) as held:
            return {i.filename: TreeFile(held.read(i), bool(i.external_attr >> 16 & 0o100)) for i in held.infolist() if not i.is_dir()}


def read_tree_of(home: PluginHome, ledger: Ledger, release: PluginReleaseSpec) -> Tree:
    folder = ledger.files(release.version)
    return read_tree(folder) if folder.is_dir() else tree_at(home.root, home.tag(release.version))


def published(home: PluginHome, typeid: str, release: PluginReleaseSpec, tree: Tree) -> PublishedPluginSpec:
    repo, manifest = places.repo_of(home.root), home.manifest
    made_for = [t for t in manifest.flowpad.made_for if any(p.startswith(f"{t.value}/") for p in tree)]
    return PublishedPluginSpec(
        typeid=typeid, name=manifest.name, version=release.version, description=manifest.description, repo=repo, branch=home.branch,
        author=_sync(str(home.root), "config", "user.name"), released_at=_now(), notes=release.notes,
        parts=contents(tree), asks=asks(tree),
        commands=places.install_commands(repo, repo.split("/")[0].lower(), manifest.name, made_for),
    )
