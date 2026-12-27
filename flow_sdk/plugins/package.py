"""A released plugin as a package of another project.

The package is a checkout of the plugin's release branch, so it holds what everyone gets and nothing of the project
it is made in: not its agents, not its notes. The keys the plugin asks for become credentials of the project that
uses it, and go away with it. What starts by itself (a hook, a server run on this machine) is off until the person
turns it on here.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

from flow_sdk.schema.data_spec.agent_plugin_spec import PLUGIN_JSON, PartKind, PluginAskSpec, PluginPackageSpec
from flow_sdk.utils.git import git_current_branch, git_head

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.builtin.project import Project
    from flow_sdk.schema.data_spec.agent_plugin_spec import PublishedPartSpec
    from flow_sdk.schema.data_spec.flow_json_spec import DependencyState

logger = logging.getLogger(__name__)

_BRANCH = re.compile(r"release(?:-(?P<name>.+))?$")
#: In the project's state on this device: package name to what of it the person let start by itself.
_ON = "plugins_on"


# ── which checkout is which ─────────────────────────────────────────────────


def release_branch(branch: str) -> str:
    """``branch`` when it has the name of one a plugin's releases are on."""
    return branch if _BRANCH.match(branch or "") else ""


def is_release(folder: Path) -> bool:
    """``folder`` is a plugin's release: it is what people get, and no plugin is made there."""
    return (folder / PLUGIN_JSON).is_file() and bool(release_branch(git_current_branch(str(folder))))


def stands_for(repo: Path, branch: str) -> bool:
    """Whether a checkout may be used where ``branch`` is asked for. Any branch may, except between a plugin's
    release and the project it is made in, or another plugin's release: those are not the same files."""
    current = git_current_branch(str(repo))
    if current == branch or not (release_branch(current) or release_branch(branch)):
        return True
    return not (repo / PLUGIN_JSON).is_file() and not any((repo / "plugins").glob(f"*/{PLUGIN_JSON}"))


# ── what a package is ───────────────────────────────────────────────────────


@lru_cache(maxsize=64)
def _held(folder: str, head: str) -> tuple[str, str, dict[PartKind, int], tuple[str, ...], tuple[str, ...]]:
    """Name, version, parts counted, what it asks for and what starts by itself, as of the commit ``head``."""
    from flow_sdk.plugins.listing import asks, contents  # noqa: PLC0415
    from flow_sdk.plugins.release import tree_at  # noqa: PLC0415

    tree = tree_at(Path(folder), head)
    manifest, parts = json.loads(tree[PLUGIN_JSON].data), contents(tree)
    counts = dict(Counter(p.kind for p in parts))
    return str(manifest["name"]), str(manifest["version"]), counts, tuple(asks(tree)), tuple(starts_itself(parts))


def describe(folder: str) -> PluginPackageSpec | None:
    """The plugin whose release is checked out at ``folder``; None for any other package. No network."""
    from flow_sdk.plugins import history  # noqa: PLC0415

    if not is_release(Path(folder)):
        return None
    branch = git_current_branch(folder)
    try:
        name, version, counts, asks, runs = _held(folder, git_head(folder))
    except (RuntimeError, OSError, ValueError, KeyError):
        logger.warning("the plugin at %s could not be read", folder, exc_info=True)
        return None
    of = _BRANCH.match(branch)["name"]
    releases = history.releases_on(Path(folder), branch, f"{of}--v" if of else "v")
    newest = next((r for r in releases[:1] if history.version_key(r.version) > history.version_key(version)), None)
    return PluginPackageSpec(
        typeid=next((r.facts["plugin"] for r in releases if r.facts.get("plugin")), ""),
        name=name, version=version, counts=counts, asks=[PluginAskSpec(name=key) for key in asks], runs=list(runs),
        newer=newest.version if newest else "", newer_notes=newest.notes if newest else "",
    )


def folders_only(folders: list[str]) -> list[str]:
    """``folders`` without the releases of plugins."""
    return [f for f in folders if not is_release(Path(f))]


def packages_of(project: "Project") -> dict[str, tuple[str, PluginPackageSpec]]:
    """``{package name: (folder, plugin)}`` of the plugins ``project`` has here, from its links. No network."""
    from flow_sdk.builtin.project_dependencies import DEP_KEY, linked  # noqa: PLC0415

    out = {}
    for data in linked(project):
        name = str(data[DEP_KEY])
        if (plugin := describe(data["path"])) is not None:
            on = set(plugin.runs) <= turned_on(str(project.id)).get(name, set()) or _hub_machine()
            out[name] = (data["path"], plugin.model_copy(update={"runs_on": on}))
    return out


# ── what starts by itself ───────────────────────────────────────────────────


def starts_itself(parts: Iterable["PublishedPartSpec"]) -> list[str]:
    """The parts that are programs a session starts: a hook, and a server with no address of its own."""
    return [p.name for p in parts if p.kind is PartKind.HOOK or (p.kind is PartKind.MCP and not p.host)]


def _hub_machine() -> bool:
    """A machine the hub runs only for a deployed agent: deploying it was its owner's yes."""
    from flow_sdk.builtin.trigger_arming import _deployed_agent_machine  # noqa: PLC0415

    return _deployed_agent_machine()


def turned_on(project_id: str) -> dict[str, set[str]]:
    from flow_sdk.project_device_state import read_project_device_state  # noqa: PLC0415

    return {name: set(runs) for name, runs in (read_project_device_state(project_id).get(_ON) or {}).items()}


def turn_on(project_id: str, name: str, runs: Iterable[str]) -> None:
    """Let ``runs`` of package ``name`` start by themselves on this device; none turns it off. Only for what a person
    was shown and agreed to: something an update adds later is not in it, and waits for its own yes."""
    from flow_sdk.project_device_state import update_project_device_state  # noqa: PLC0415

    kept = {n: sorted(r) for n, r in turned_on(project_id).items() if n != name}
    update_project_device_state(project_id, **{_ON: {**kept, **({name: sorted(runs)} if (runs := set(runs)) else {})}})


# ── the keys it asks for ────────────────────────────────────────────────────


async def declare_keys(project: "Project", plugin: PluginPackageSpec) -> None:
    """Each key the plugin asks for, declared in the project that uses it, with no value: setup then asks for it, a
    teammate's too, and a session's servers get it. One the project or the person already has is left as it is."""
    from flow_sdk.builtin.credential_resolver import declared_vars  # noqa: PLC0415
    from flow_sdk.builtin.credential_service import CredentialError, declare_credential  # noqa: PLC0415
    from flow_sdk.plugins.build import key_title  # noqa: PLC0415

    declared = await declared_vars(project)
    for key in (ask.name for ask in plugin.asks if ask.name not in declared):
        manifest = {
            "name": key.lower().replace("_", "-").strip("-"), "title": key_title(key), "vars": {key: {"label": key_title(key)}},
            "needed_for": f"The {plugin.name} plugin.", "derived": True,
        }
        try:
            await declare_credential(manifest, project_id=str(project.id), require_setup=False)
        except CredentialError as exc:
            logger.warning("%s of the plugin %s could not be declared: %s", key, plugin.name, exc)


async def _asked(project: "Project", plugin: PluginPackageSpec) -> list[PluginAskSpec]:
    """What the plugin asks for, with the credential that holds each and whether it has a value here."""
    from flow_sdk.builtin.credential_resolver import declared_vars, resolve_attached_secrets  # noqa: PLC0415

    declared = await declared_vars(project)
    wanted = {a.name: declared[a.name] for a in plugin.asks if a.name in declared}
    there = {k for k, v in (await resolve_attached_secrets(project, declared=wanted)).items() if v.get_secret_value()} if wanted else set()
    return [PluginAskSpec(name=a.name, entered=a.name in there, credential=str(wanted[a.name].spec.typeid) if a.name in wanted else "")
            for a in plugin.asks]


# ── the packages of a project ───────────────────────────────────────────────


async def with_plugins(project: "Project", states: list["DependencyState"], *, settle: bool = False) -> list["DependencyState"]:
    """``states`` with what each plugin among them is. ``settle``: they were just brought in, so the keys they ask
    for are declared too."""
    there = await asyncio.to_thread(packages_of, project)
    out = []
    for state in states:
        _folder, plugin = there.get(state.name, ("", None))
        if state.state == "ready" and plugin is not None and state.local_path == _folder:
            if plugin.asks:
                if settle:
                    await declare_keys(project, plugin)
                plugin = plugin.model_copy(update={"asks": await _asked(project, plugin)})
            state = state.model_copy(update={"plugin": plugin})
        out.append(state)
    return out


async def left(project: "Project", before: dict[str, tuple[str, PluginPackageSpec]]) -> None:
    """The plugins of ``before`` that ``project`` no longer has: what was turned on for them is off again, and the
    keys nothing else needs go."""
    from flow_sdk.builtin.project_setup import SkipRefused, _drop_orphans  # noqa: PLC0415

    gone = set(before) - set(await asyncio.to_thread(packages_of, project))
    for name in gone:
        turn_on(str(project.id), name, ())
    if any(before[name][1].asks for name in gone):
        try:
            await _drop_orphans(project)
        except SkipRefused as exc:
            logger.warning("a key of %s stays: %s", ", ".join(sorted(gone)), exc)


async def count_use(project: "Project", before: Iterable[str], after: Iterable[str]) -> None:
    """Tell the hub which plugins this person has now, and which they have in no project of this machine any more.
    The hub keeps a number. With nobody signed in, or for a plugin that is not on the hub, nothing is counted."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
    from flow_sdk.fs_store.operations.all_projects import get_cached_projects  # noqa: PLC0415

    had, has = set(filter(None, before)), set(filter(None, after))
    lost = had - has
    if lost:
        others = [p for p in await get_cached_projects() if str(p.id) != str(project.id)]
        lost -= {plugin.typeid for p in others for _folder, plugin in (await asyncio.to_thread(packages_of, p)).values()}
    for typeid, in_use in [*((t, True) for t in has - had), *((t, False) for t in lost)]:
        try:
            await HubProxy.call("POST", "project", action="use_plugin", payload={"typeid": typeid, "in_use": in_use}, quiet=True)
        except HubError as exc:
            logger.info("the use of %s was not counted: %s", typeid, exc)
