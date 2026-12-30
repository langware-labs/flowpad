"""Project dependencies — ``flow.json`` resolved to folders on THIS machine.

The one owner of "which folders are in this project's context". A project declares
them in ``flow.json`` (``flow_sdk/schema/data_spec/flow_json_spec.py``); this module
turns each declaration into a local folder and keeps the project's folder links equal
to exactly the resolved set. Everything that reads a project's context —
``Project.include_dirs`` / ``context_roots`` (worker ``--add-dir``, the asset scan, the
home agent tiles, journeys, the help desk resolver) — reads those links, so it needs
no knowledge of ``flow.json`` at all. The links are a per-machine CACHE: private,
rebuilt from the file, never shared (the file is what travels).

Two kinds of entry, one walk. An entry is an ID (``<type>-<uuid>`` / ``<kind>.id.<uuid>``,
``flow_sdk/dependencies/resolve.py``: this machine, then the hub, else ``not_found``) or — in the
project's root file only — a LOCATION (``git+`` / ``hub:`` / ``file:``). The project declares in its
root file AND through every folder asset of its own that carries a ``flow.json``
(``agentic-assets/<family>/<name>/flow.json``): an asset it holds is an asset it depends on.

Resolution is breadth-first and transitive. A resolved dependency's own ``flow.json``
is followed — an id's in its asset folder, a location's at its root — with three rules
that keep a graph you do not control from doing harm:

* its ``optionalDependencies`` are skipped — optional is the declaring project's choice;
* its ``file:`` sources are ignored — a cloned repo must not mount ``~/.ssh`` for you;
* a node seen before (same origin) is not visited again, so a cycle ends, and the
  project itself is seen first, so a dependency that points back at it is a no-op.

Nothing here pulls a checkout the user made. A git dependency reuses the checkout it
finds as it is; only a clone this module made is fast-forwarded, and only on
``update=True``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import Counter, deque
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Coroutine, Iterable, Optional

from flow_sdk.assets import flow_json
from flow_sdk.fs_store.origin.fs_origin import safe_join
from flow_sdk.fs_store.path_utils import canonical_posix_path, is_path_under
from flow_sdk.schema.data_spec.flow_json_spec import (
    AssetFlowJsonSpec,
    DeclaredDependency,
    DependencyDeclarer,
    DependencySource,
    DependencyState,
    FlowDependency,
    expand_file_target,
    parse_source,
)
from flow_sdk.stream_inbox._locks import keyed_lock_held, keyed_loop_lock, new_registry

if TYPE_CHECKING:
    from flow_sdk.builtin.folder import Folder
    from flow_sdk.builtin.project import Project
    from flow_sdk.dependencies.resolve import Resolved

logger = logging.getLogger(__name__)

#: A graph bigger than this is a mistake or an attack, not a use case.
MAX_NODES = 32
#: Sidecar key naming the dependency a folder link stands for.
DEP_KEY = "dependency"

#: One resolve at a time per project: two would race on the same links and clones.
#: Weak-valued (``stream_inbox/_locks``): it lives only while a resolve holds or awaits it.
_LOCKS = new_registry()
#: Two consumers may materialize the same provider at once: its path is the natural key.
_PROVIDER_LOCKS = new_registry()
#: Said (target ``project:<id>``) when a project's last fetching resolve ends: what was answered while it ran is
#: not the last word, read it again.
CHANGED_TAG = "dependencies.changed"
#: The fetching resolves running or queued, by project: the background ones and those a request waits for.
_FETCHING: "Counter[str]" = Counter()
#: The detached resolve a project's activation started, by project.
_TASKS: dict[str, "asyncio.Task"] = {}

#: The last fetch failure per ``(project_id, name, via)``: a status read (no network) has
#: nothing new to say about a dependency it did not try to fetch, so it repeats what the
#: last fetch found ("repository not found") instead of a vaguer "not here yet".
_LAST_FAILURE: dict[tuple[str, str, Optional[str]], tuple[str, str]] = {}
#: ``(project_id, name, via)`` → why the last "pull to latest" left a checkout behind, until a pull succeeds.
_LAST_PULL_ERROR: dict[tuple[str, str, Optional[str]], Optional[str]] = {}

#: ``(project_id, dependency name)`` whose missing-dependency warning was dismissed.
#: Process memory on purpose: "don't show again until Flowpad restarts".
_DISMISSED: set[tuple[str, str]] = set()


def dismiss(project_id: str, name: str) -> None:
    _DISMISSED.add((str(project_id), name))


def is_dismissed(project_id: str, name: str) -> bool:
    return (str(project_id), name) in _DISMISSED


@dataclass
class _Found:
    """A materialized dependency: its folder entity and the asset root on disk."""

    #: None for an id with nothing to link: a value, a single-file asset, or an asset already
    #: inside the project (``path`` then says where it is).
    folder: Optional["Folder"]
    path: Optional[str]
    origin_kind: str
    transportable: bool
    cloned: bool = False
    note: Optional[str] = None
    #: Why an update left the checkout where it was.
    pull_error: Optional[str] = None
    #: An id entry: what it resolved to (its TypeId, and where its own flow.json lives).
    resolved: Optional["Resolved"] = None


#: A failed pull, said the way the person reads it.
_PULL_ERRORS = {
    "conflict": "Has local changes — can't pull without losing them",
    "unpushed": "Has unpushed commits — pull this folder yourself",
    "no_remote": "The checkout has no remote to pull from",
}


async def _checkout_status(path: "str | Path"):
    """The checkout's git status: ``behind`` as of the last fetch (cached refs, no network) and its
    edited files. ``None`` when git cannot say."""
    from flow_sdk.builtin.faas.git_repo import GitRepo  # noqa: PLC0415

    status = await (await GitRepo.local(str(path))).get_status()
    return None if status.error else status


#: Link data: the checkout's commit when this dependency was last indexed.
_INDEXED_HEAD = "indexed_head"


async def _head(path: str) -> Optional[str]:
    """The commit ``path``'s checkout is on; ``None`` when it is not in a git repository."""
    from flow_sdk.utils.git import git_head  # noqa: PLC0415

    return await asyncio.to_thread(git_head, path) or None


def _has_local_changes(status) -> bool:
    """Tracked files edited in the checkout (untracked files are not the person's edits to lose)."""
    return bool(status) and any(f.status != "?" for f in status.files)


def _takes_updates(entry: "FlowDependency | DependencyState", *, cloned: bool) -> bool:
    """Whether Flowpad says this checkout is behind and pulls it when asked: a clone it made, or a
    Local package, wherever it comes from. Any other checkout the person made is theirs to keep current."""
    return entry.local or (cloned and parse_source(entry.source).kind == "git")


async def _pull(repo: "str | Path", branch: Optional[str] = None, *, cloned: bool) -> Optional[str]:
    """Pull ``repo`` to latest; answers why it stayed where it was, ``None`` when nothing held it back."""
    from flow_sdk.builtin.faas.git_repo import GitRepo  # noqa: PLC0415

    status = await _checkout_status(repo)
    if _has_local_changes(status):
        # ``pull --autostash`` would replay them onto the new commits and leave conflict markers in
        # the person's edits. A dependency is kept as they left it; the row says why.
        return _PULL_ERRORS["conflict"]
    if not cloned:
        if status is None:
            return None  # a plain folder: nothing to pull
        if status.ahead:
            return _PULL_ERRORS["unpushed"]  # a pull would rebase the person's own commits
    pulled = await (await GitRepo.local(str(repo))).pull(branch=branch)
    if pulled.ok or pulled.kind == "nothing":
        return None
    logger.info("[deps] pull %s for %s: %s", pulled.kind, repo, pulled.message)
    return _PULL_ERRORS.get(pulled.kind) or (pulled.message or pulled.kind).strip().splitlines()[0]


class _NotReady(Exception):
    def __init__(self, state: str, reason: str) -> None:
        super().__init__(reason)
        self.state = state
        self.reason = reason


# ── sources → folders ───────────────────────────────────────────────────────


async def _github_token() -> Optional[str]:
    try:
        from flow_sdk.app.actions.oauth_action import _get_github_token_for_current_user  # noqa: PLC0415

        return await _get_github_token_for_current_user()
    except Exception:  # noqa: BLE001 — anonymous is a valid way to read a public repo
        return None


def _checkout_for(origin: Any, cached: Optional[str]) -> Optional[Path]:
    """A local checkout of ``origin``'s repo: the folder's cached path first (where the
    user added it from — any location, any branch), then one found by URL inside THIS
    instance's workspace roots.

    Every instance on the machine sees the same ``~/.claude`` project list, so a URL
    lookup also lists other instances' clones (prod's ``~/Flowpad workspace`` among
    them). A checkout in another instance's workspace is that instance's, never this
    instance's dependency — adopting it registers a duplicate-named project here.
    """
    from flow_sdk.config import all_workspace_roots  # noqa: PLC0415
    from flow_sdk.plugins.package import stands_for  # noqa: PLC0415
    from flow_sdk.utils.git import _in_another_instance, find_local_repo_for_url, find_project_root  # noqa: PLC0415

    roots = [root.resolve() for root in all_workspace_roots()]

    if cached and Path(cached).is_dir():
        repo = find_project_root(cached)
        if (
            repo
            and not _in_another_instance(repo)
            and origin.matches_checkout(Path(repo))
            and stands_for(Path(repo), origin.branch)
        ):
            return Path(repo)
    local = find_local_repo_for_url(origin.clone_url(), within=roots)
    if local and origin.matches_checkout(Path(local)) and stands_for(Path(local), origin.branch):
        return Path(local)
    return None


def _clone_slot(origin: Any) -> tuple[Path, bool]:
    """Where a clone of ``origin`` belongs, and whether it is already there with no project
    registered on it yet — which :func:`_checkout_for` cannot see."""
    target = origin.next_clone_target()
    return target, target.exists() and origin.matches_checkout(target, require_branch=True)


def local_folder(dep: FlowDependency, base: Path) -> Optional[Path]:
    """Where ``dep``, declared in the ``flow.json`` under ``base``, already is on this computer, or
    ``None``. Reads disk only: nothing is fetched or linked and no database is asked, so an entry
    named by id (``hub:``, a TypeId) is ``None``."""
    source = dep.parsed
    if source.kind == "file":
        found: Optional[Path] = expand_file_target(source.target, base=base)
    elif source.kind == "git":
        from flow_sdk.fs_store.origin.git_origin import GitOrigin  # noqa: PLC0415

        origin = GitOrigin.from_url(source.target, branch=source.branch, rel_path=dep.path)
        if origin is None:
            return None
        found = _checkout_for(origin, None)
        if found is None:
            target, here = _clone_slot(origin)
            found = target if here else None
    else:
        return None
    if found is not None and dep.path != ".":
        found = safe_join(found, dep.path)
    return found if found is not None and found.is_dir() else None


async def _git(dep: FlowDependency, url: str, branch: str, *, fetch: bool, update: bool, cloned: bool) -> _Found:
    import asyncio  # noqa: PLC0415

    from flow_sdk.builtin.folder import Folder  # noqa: PLC0415
    from flow_sdk.fs_store.origin.git_origin import GitOrigin  # noqa: PLC0415
    from flow_sdk.plugins.package import is_release  # noqa: PLC0415
    from flow_sdk.utils.git import git_clone, git_current_branch  # noqa: PLC0415

    origin = GitOrigin.from_url(url, branch=branch, rel_path=dep.path)
    if origin is None:
        raise _NotReady("invalid", f"not a recognizable git URL: {url}")
    known = await Folder.find_for_origin(origin.key())
    # ``path`` is the asset root (repo + path); walked back to the repo.
    repo = await asyncio.to_thread(_checkout_for, origin, known.path if known else None)
    if repo is None:
        target, here = await asyncio.to_thread(_clone_slot, origin)
        # Already here: the hub delivered it with the project (a deployed machine never clones a
        # dependency itself), or an earlier clone that no project registered yet. Adopting it
        # needs no network, so a status read finds it too.
        repo = target if here else None
    # A plugin's release is only ever checked out by Flowpad: whichever project asked for it, it is ours to update.
    cloned = cloned or (repo is not None and await asyncio.to_thread(is_release, repo))
    pull_error = None
    if repo is None:
        if not fetch:
            raise _NotReady("missing", "not on this computer yet")
        result = await git_clone(origin.clone_url(), str(target), branch=branch or None, token=await _github_token())
        if not result.ok:
            raise _NotReady("unreachable", f"could not clone {origin.clone_url()}: {result.detail}")
        repo, cloned = target, True
    elif update and (cloned or dep.local):
        # The person's own checkout is pulled on the branch they are on.
        pull_error = await _pull(repo, branch or None if cloned else None, cloned=cloned)
    root = safe_join(repo, dep.path) if dep.path != "." else repo
    if root is None or not root.is_dir():
        raise _NotReady("invalid", f"{dep.path!r} is not a folder in {origin.clone_url()}")
    note = None
    if branch:
        current = await asyncio.to_thread(git_current_branch, str(repo))
        if current and current != branch:
            note = f"the checkout is on branch {current}; flow.json asks for {branch}"
    path = canonical_posix_path(str(root))
    folder = await Folder.mint_for_origin(origin, variant=branch if await asyncio.to_thread(is_release, repo) else "")
    if folder.path != path:
        folder.path = path
        await folder.save()
    return _Found(folder, path, "git", True, cloned=cloned, note=note, pull_error=pull_error)


async def _file(target: str, base: Path, *, pull: bool = False) -> _Found:
    from flow_sdk.builtin.folder import Folder  # noqa: PLC0415

    path = expand_file_target(target, base=base)
    if not path.is_dir():
        raise _NotReady("missing", f"{path} is not a folder on this computer")
    canonical = canonical_posix_path(str(path))
    folder = await Folder.mint_for_path(canonical)
    return _Found(folder, canonical, "local", False, pull_error=await _pull(canonical, cloned=False) if pull else None)


async def _hub(dep: FlowDependency, project_id: str, *, fetch: bool, update: bool, cloned: bool) -> _Found:
    """A hub project, fetched from the hub — or, when the hub cannot supply it, the project's own
    folder when it already lives on this machine (picked here before its files were ever pushed)."""
    try:
        return await _hub_fetch(dep, project_id, fetch=fetch, update=update, cloned=cloned)
    except _NotReady:
        local = await _local_project_root(project_id, dep.path)
        if local is None:
            raise
        from flow_sdk.builtin.folder import Folder  # noqa: PLC0415

        pull_error = await _pull(local, cloned=False) if update and dep.local else None
        return _Found(await Folder.mint_for_path(local), local, "local", True, pull_error=pull_error)


async def _local_project_root(project_id: str, rel: str) -> Optional[str]:
    """Where project ``project_id`` (and ``rel`` inside it) is on this machine, or None."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    project = await Project.get_by_id(project_id)
    mount = getattr(project, "fs_storage_mount_path", None) if project is not None else None
    if not mount:
        return None
    root = Path(mount) if rel == "." else safe_join(Path(mount), rel)
    return canonical_posix_path(str(root)) if root is not None and root.is_dir() else None


async def _hub_fetch(dep: FlowDependency, project_id: str, *, fetch: bool, update: bool, cloned: bool) -> _Found:
    """A hub project: its row names where its files live (``git_origin``) — the
    project's hosted repository, or its own git remote."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
    from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415
    from flow_sdk.fs_store.origin.field import ORIGIN_ADAPTER  # noqa: PLC0415
    from flow_sdk.fs_store.origin.git_origin import GitOrigin  # noqa: PLC0415
    from flow_sdk.fs_store.origin.hub_repo_origin import HubRepoOrigin  # noqa: PLC0415

    if not fetch:
        raise _NotReady("missing", "not on this computer yet")
    try:
        row = await HubProxy.call("GET", BuiltinEntityType.PROJECT, project_id)
    except HubError as exc:
        from flow_sdk.dependencies.resolve import hub_reason  # noqa: PLC0415

        status = getattr(exc, "status_code", 0)
        reason = "this hub project does not exist" if status == 404 else hub_reason(status, exc.reason)
        raise _NotReady("unreachable", reason) from exc
    data = row.get("data", row) if isinstance(row, dict) else {}
    origin = ORIGIN_ADAPTER.validate_python(data.get("git_origin")) if data.get("git_origin") else None
    if isinstance(origin, GitOrigin):
        return await _git(dep, origin.clone_url(), origin.branch, fetch=fetch, update=update, cloned=cloned)
    if not isinstance(origin, HubRepoOrigin):
        raise _NotReady("unreachable", "this hub project has no files to fetch (it was never pushed)")
    from flow_sdk.builtin.drivers.hub_repo_driver import HubRepoOriginDriver  # noqa: PLC0415
    from flow_sdk.builtin.folder import Folder  # noqa: PLC0415

    origin = origin.model_copy(update={"rel_path": dep.path})
    folder = await Folder.mint_for_origin(origin)
    try:
        repo, _ = await HubRepoOriginDriver().materialize(origin)
    except Exception as exc:  # noqa: BLE001 — the driver's message names the failure
        raise _NotReady("unreachable", str(exc)) from exc
    root = safe_join(Path(repo), dep.path) if dep.path != "." else Path(repo)
    if root is None or not root.is_dir():
        raise _NotReady("invalid", f"{dep.path!r} is not a folder in that hub project")
    path = canonical_posix_path(str(root))
    if folder.path != path:
        folder.path = path
        await folder.save()
    return _Found(folder, path, "hub_repo", True, cloned=True)


async def _materialize(dep: FlowDependency, base: Path, *, fetch: bool, update: bool, cloned: bool) -> _Found:
    source = dep.parsed
    if source.kind == "git":
        return await _git(dep, source.target, source.branch, fetch=fetch, update=update, cloned=cloned)
    if source.kind == "hub":
        return await _hub(dep, source.target, fetch=fetch, update=update, cloned=cloned)
    return await _file(source.target, base, pull=update and dep.local)


async def _ref(
    project: "Project",
    dep: FlowDependency,
    source: DependencySource,
    via: Optional[str],
    root: Path,
    *,
    fetch: bool,
    rows: dict,
    read_only: bool = False,
) -> _Found:
    """An id entry: resolved here, else on the hub (whose project holding it is fetched here and
    indexed, so its rows exist), else :class:`_NotReady`. Nothing is linked for an id with no folder
    of its own (a value, a single-file asset, a record source) or one already inside the project."""
    from flow_sdk.builtin.folder import Folder  # noqa: PLC0415
    from flow_sdk.dependencies.resolve import NotResolved, resolve_ref  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

    async def fetch_project(project_id: str, path: str) -> None:
        # Index the published folder without activating sibling agent/channel definitions.
        found = await _hub(
            FlowDependency(name=dep.name, source=f"hub:{project_id}", path=path),
            project_id,
            fetch=True,
            update=False,
            cloned=False,
        )
        from flow_sdk.builtin.agentic_process.agentic_process import _index_additional_dir  # noqa: PLC0415

        await _index_additional_dir(found.path, read_only=True, project_id=None)

    try:
        resolved = await resolve_ref(source, near=root, rows=rows, fetch=fetch, fetch_project=fetch_project)
    except NotResolved as exc:
        raise _NotReady(exc.state, exc.reason) from exc
    path = canonical_posix_path(resolved.context) if resolved.context else None
    if read_only or path is None or is_path_under(path, canonical_posix_path(str(root))):
        return _Found(None, path, "local", False, resolved=resolved)
    # The link from the last resolve names this folder already: minting again would re-detect its
    # origin (git subprocesses) on every status read.
    link = _link_for(project, dep.name, via)
    same = link is not None and link[1].get("path") == path
    folder = (await Folder.get_by_id(TypeId(link[0]).id) if same else None) or await Folder.mint_for_path(path)
    cloned = resolved.fetched or bool(same and link[1].get("cloned"))
    return _Found(folder, path, "local", False, cloned=cloned, resolved=resolved)


def _sidecar(found: _Found, dep: FlowDependency, via: Optional[str], own: bool) -> dict:
    """What a dependency's folder link remembers — the per-machine cache a status read answers from."""
    data = {
        "path": found.path,
        "origin_kind": found.origin_kind,
        DEP_KEY: dep.name,
        "source": dep.source,
        "subpath": dep.path,
        "via": via,
        "own": own,
        "required": dep.required,
        "local": dep.local,
        "cloned": found.cloned,
        "read_only": found.transportable,
    }
    if found.resolved is not None:
        data["typeid"] = found.resolved.typeid
    return data


def _declared_by(found: _Found) -> tuple[list[FlowDependency], Path]:
    """What a resolved dependency itself depends on, and the folder its entries are relative to. An
    id's own file is read strictly (:class:`flow_json.FlowJsonError`): it was written to be followed.
    A location's root file is read the way a project's is on open — a broken one declares nothing."""
    if found.resolved is None:
        return flow_json.read(Path(found.path)).entries(), Path(found.path)
    folder = found.resolved.declares
    declared = flow_json.read_strict(folder, found.resolved.spec) if folder is not None else None
    return (declared.entries() if declared else []), folder or Path()


def _identity(dep: FlowDependency, base: Path) -> str:
    """What makes two declarations the SAME dependency, without touching the network."""
    from flow_sdk.plugins.package import release_branch  # noqa: PLC0415

    source = dep.parsed
    if source.kind == "ref":
        from flow_sdk.dependencies.resolve import typeid_of  # noqa: PLC0415

        return f"ref:{typeid_of(source)}"
    if source.kind == "git":
        from flow_sdk.fs_store.origin.git_origin import GitOrigin  # noqa: PLC0415

        origin = GitOrigin.from_url(source.target, rel_path=dep.path)
        key = f"git:{origin.key()}" if origin else f"git:{source.target}:{dep.path}"
        # A plugin's release is not the repository it is made in, nor another plugin's release.
        return f"{key}#{branch}" if (branch := release_branch(source.branch)) else key
    if source.kind == "hub":
        return f"hub:{source.target}:{dep.path}"
    return f"file:{canonical_posix_path(str(expand_file_target(source.target, base=base)))}"


def _own_identities(root: Path, project_id: Optional[str] = None) -> set[str]:
    """The project's own identities, so a dependency pointing back at it is a no-op."""
    out = {f"file:{canonical_posix_path(str(root))}"}
    if project_id:
        out.add(f"ref:project-{project_id}")
    try:
        from flow_sdk.fs_store.origin.git_origin import GitOrigin  # noqa: PLC0415
        from flow_sdk.utils.git import find_project_root, git_remote_url  # noqa: PLC0415

        # The key is the repo's origin alone: one ``git remote`` read, not ``for_asset_path``'s
        # branch, HEAD and per-asset commit reads (27-40 ms -> 8-11 ms a call, same key).
        repo = find_project_root(str(root))
        url = git_remote_url(repo) if repo else None
        own = GitOrigin.from_url(url, rel_path=".") if url else None
        if own is not None:
            out.add(f"git:{own.key()}")
            # A subfolder project is also its repository plus its own path.
            subfolder = GitOrigin.from_url(url, rel_path=Path(root).resolve().relative_to(repo).as_posix())
            if subfolder is not None:
                out.add(f"git:{subfolder.key()}")
    except Exception:  # noqa: BLE001
        pass
    return out


def describe_own_match(dep: FlowDependency, root: Path, *, asset: bool) -> str:
    """Why a dependency that names its own declarer has nothing to link. Reads git, so call it off the loop."""
    from flow_sdk.utils.git import find_project_root, git_current_branch  # noqa: PLC0415

    source = dep.parsed
    repo = find_project_root(str(root)) if source.kind == "git" else None
    if asset:
        reason = "this is the asset itself"
    elif repo and dep.path == "." and Path(repo) != Path(root).resolve():
        reason = "this is the repository the project is in; its content is not in the project's context"
    else:
        reason = "this is the project itself"
    current = git_current_branch(repo) if repo and source.branch else ""
    if current and current != source.branch:
        reason += f"; the checkout is on branch {current}, flow.json asks for {source.branch}"
    return reason


def declares(
    consumer: Path, provider: Path, *, ids: Iterable[str] = (), provider_project_id: Optional[str] = None
) -> bool:
    """True when ``consumer``'s ``flow.json`` names ``provider`` -- its folder, its git origin,
    its project id, or one of ``ids`` (TypeIds of the provider's assets). Direct declarations only,
    read from the file: no network, no links, so a sync check (an indexer) can ask it."""
    wanted = _own_identities(Path(provider), provider_project_id) | {f"ref:{i}" for i in ids}
    try:
        entries = flow_json.read(Path(consumer)).entries()
    except Exception:  # noqa: BLE001 -- a broken flow.json declares nothing
        return False
    for dep in entries:
        try:
            if _identity(dep, Path(consumer)) in wanted:
                return True
        except Exception:  # noqa: BLE001 -- one unreadable entry does not decide the rest
            continue
    return False


def undeclared_use(
    what: str,
    consumer: Path,
    provider: Path,
    *,
    ids: Iterable[str] = (),
    provider_project_id: Optional[str] = None,
) -> Optional[str]:
    """The warning for ``consumer`` using ``what`` from another project it does not declare, else ``None``.

    The generic "used an asset from an undeclared project" check: it still works (the asset
    resolved), but the project would break wherever that other project is not on the machine."""
    consumer, provider = Path(consumer).resolve(), Path(provider).resolve()
    if consumer == provider or declares(consumer, provider, ids=ids, provider_project_id=provider_project_id):
        return None
    return f"{what} comes from project {provider.name!r}, which is not a declared dependency of {consumer.name!r}"


# ── the resolver ────────────────────────────────────────────────────────────


def _links(project: "Project") -> dict[str, dict]:
    """The project's folder links: typeid → sidecar."""
    return {
        str(tid): dict(project.get_context_entry_data(tid) or {})
        for tid in project.context_of_type("folder", bucket="both")
    }


def linked(project: "Project") -> list[dict]:
    """What ``project``'s packages that are on this machine remember: name (``DEP_KEY``), source and ``path``."""
    return [
        data
        for data in _links(project).values()
        if data.get(DEP_KEY) and data.get("path") and Path(data["path"]).is_dir()
    ]


def missing_packages(project: "Project") -> bool:
    """``project``'s own file names a repository that is not on this machine yet."""
    here = {data[DEP_KEY] for data in linked(project)}
    root = getattr(project, "fs_storage_mount_path", None)
    return any(
        d.name not in here and d.source.startswith("git+")
        for d in flow_json.read(Path(root) if root else None).entries()
    )


_LOCAL_KEY = "local_packages"


def local_packages(project_id: str) -> list[FlowDependency]:
    """The packages only this device uses. They live in the per-device state, never in
    ``flow.json`` or any file of the project, so nothing a teammate or a clone sees mentions them."""
    from flow_sdk.project_device_state import read_project_device_state  # noqa: PLC0415

    table = read_project_device_state(project_id).get(_LOCAL_KEY) or {}
    return [
        FlowDependency(
            name=name,
            source=entry["source"],
            path=entry.get("path", "."),
            required=False,
            local=True,
            label=entry.get("label"),
            description=entry.get("description"),
        )
        for name, entry in table.items()
    ]


def save_local_package(project_id: str, dep: FlowDependency) -> None:
    from flow_sdk.project_device_state import read_project_device_state, update_project_device_state  # noqa: PLC0415

    table = dict(read_project_device_state(project_id).get(_LOCAL_KEY) or {})
    table[dep.name] = {"source": dep.source, "path": dep.path, "label": dep.label, "description": dep.description}
    update_project_device_state(project_id, **{_LOCAL_KEY: table})


def drop_local_package(project_id: str, name: str) -> bool:
    from flow_sdk.project_device_state import read_project_device_state, update_project_device_state  # noqa: PLC0415

    table = dict(read_project_device_state(project_id).get(_LOCAL_KEY) or {})
    if table.pop(name, None) is None:
        return False
    update_project_device_state(project_id, **{_LOCAL_KEY: table})
    return True


def _installed_optionals(project: "Project") -> set[str]:
    return {
        data[DEP_KEY]
        for data in _links(project).values()
        # Declared by the project itself — its root file or one of its own assets (``own``; a link
        # written before that flag existed is the root file's when it has no ``via``).
        if data.get(DEP_KEY) and data.get("own", not data.get("via")) and data.get("required") is False
    }


def _link_for(project: "Project", name: str, via: Optional[str]) -> Optional[tuple[str, dict]]:
    """The current link standing for dependency ``name`` (declared ``via``), if any."""
    for tid, data in _links(project).items():
        if data.get(DEP_KEY) == name and data.get("via") == via:
            return tid, data
    return None


def _was_cloned(project: "Project", name: str, via: Optional[str]) -> bool:
    link = _link_for(project, name, via)
    return bool(link and link[1].get("cloned"))


async def _from_link(project: "Project", dep: FlowDependency, via: Optional[str]) -> Optional[_Found]:
    """A status read's answer for a dependency resolved before: its link, while the
    folder is still there and still the same source. No network, no git."""
    from flow_sdk.builtin.folder import Folder  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415
    from flow_sdk.utils.git import _in_another_instance  # noqa: PLC0415

    link = _link_for(project, dep.name, via)
    if link is None:
        return None
    tid, data = link
    if data.get("source") != dep.source or data.get("subpath", ".") != dep.path or data.get("required") != dep.required:
        return None
    if not data.get("path") or not Path(data["path"]).is_dir():
        return None
    if _in_another_instance(data["path"]):
        # Linked before checkouts were confined to this instance: another instance's clone is
        # not this dependency — resolve it again.
        return None
    folder = await Folder.get_by_id(TypeId(tid).id)
    if folder is None:
        return None
    return _Found(
        folder,
        data["path"],
        str(data.get("origin_kind") or "local"),
        bool(data.get("read_only")),
        bool(data.get("cloned")),
    )


def safe_name(raw: str) -> str:
    """A dependency name from a folder or repo leaf: allowed characters only."""
    import re  # noqa: PLC0415

    name = re.sub(r"[^A-Za-z0-9._-]+", "-", str(raw or "")).strip("-._")
    return (name or "dependency")[:64]


async def _reread_links(project: "Project") -> None:
    """``project`` was loaded before its turn came, and the run before it may have written links since: going on
    without them would write them again as if Flowpad had not made those clones."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    now = await Project.get_by_id(str(project.id))
    if now is None or now is project:
        return
    for field in (
        "shared_context_entities",
        "private_context_entities_",
        "shared_context_entity_data",
        "private_context_entity_data",
    ):
        setattr(project, field, getattr(now, field))


async def resolve(
    project: "Project",
    *,
    fetch: bool = True,
    install: Iterable[str] = (),
    update: bool = False,
    only: str = "",
    index: bool = True,
) -> list[DependencyState]:
    """Resolve ``flow.json`` and make the project's folder links match. Returns one state per dependency.

    ``fetch=False`` never touches the network (no clone, no hub call) — what a status read
    uses. ``install`` names optional dependencies to bring in. ``update`` pulls the clones
    this module made and Local packages, or ``only`` that one.
    """
    from flow_sdk.plugins import package  # noqa: PLC0415
    from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

    root_str = getattr(project, "fs_storage_mount_path", None)
    if not root_str:
        return []
    async with _turn(str(project.id), fetch=fetch):
        await _reread_links(project)
        before = await asyncio.to_thread(package.packages_of, project)
        states = await _resolve(
            project, Path(root_str), fetch=fetch, install=install, update=update, only=only, index=index
        )
        states = await package.with_plugins(project, states, settle=fetch)
    had, has = [p.typeid for _f, p in before.values()], [s.plugin.typeid for s in states if s.plugin]
    if set(had) != set(has):
        create_detached_task(package.count_use(project, had, has), name=f"plugin-use:{project.id}")
    return [await describe_dependency(state) for state in states]


def declares_project(folder: Path) -> bool:
    """True when ``folder`` carries what makes a dependency's folder a project of its own."""
    from flow_sdk.assets.project_manifest import manifest_path  # noqa: PLC0415

    return (folder / flow_json.FLOW_JSON).is_file() or manifest_path(folder).is_file()


async def would_nest_projects(folder: str, root: str) -> bool:
    """True when linking ``folder`` would make it a project around the one at ``root``. A plain folder
    above the project links like any other, and so does one that already is a project here."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    return is_path_under(root, folder) and declares_project(Path(folder)) and not await Project._mount_owners(folder)


async def dependency_project(state: DependencyState, *, create: bool = False) -> Optional["Project"]:
    """Resolve a provider by its natural key, never by the consuming project's context."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.schema.data_spec.flow_json_spec import parse_id  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    if state.state != "ready":
        return None
    if state.project_id:
        return await Project.get_by_id(state.project_id)
    ref = parse_id(state.typeid or "")
    if ref is not None and ref[1] == EntityType.PROJECT:
        return await Project.get_by_id(ref[2])
    if not state.local_path:
        return None
    root = Path(state.local_path).resolve()
    owners = await Project._mount_owners(str(root))
    if owners:
        return owners[0]
    # An asset inside a project (a chart, a skill) may carry its own flow.json: that lists the asset's
    # links, it does not make the folder a project. Projects do not nest, so no provider is made here.
    if any(owner._visible() for owner in await Project._enclosing_owners(str(root))):
        return None
    if create and declares_project(root):
        async with keyed_loop_lock(_PROVIDER_LOCKS, str(root)):
            return await Project.recover_by_path(str(root))
    return None


async def required_projects(project: "Project") -> list["Project"]:
    """Distinct resolved provider projects; their own lifecycle owns their working directory."""
    found: dict[str, Project] = {}
    for state in await project.dependencies():
        if state.required:
            provider = await dependency_project(state)
            if provider is not None and str(provider.id) != str(project.id):
                found.setdefault(str(provider.id), provider)
    return list(found.values())


async def describe_dependency(state: DependencyState, *, provider: Optional["Project"] = None) -> DependencyState:
    """Read-only capability/status projection; listing never starts setup or service work."""
    from flow_sdk.core.setup.load import load_state  # noqa: PLC0415

    provider = provider or await dependency_project(state)
    if provider is None:
        return state
    return state.model_copy(
        update={
            "project_id": str(provider.id),
            "home_page": await provider.resolve_home_page_typeid(),
            "lifecycle": load_state(str(provider.id)),
        }
    )


async def load_dependency(state: DependencyState, *, approved: bool = False) -> DependencyState:
    """Adding/installing a dependency invokes its provider's shared Load contract."""
    from flow_sdk.core.setup.load import load_project  # noqa: PLC0415
    from flow_sdk.fs_store.indexer.auto_index import index_dependency_provider  # noqa: PLC0415

    provider = await dependency_project(state, create=True)
    if provider is None:
        return state  # a folder or value with no project lifecycle
    await index_dependency_provider(str(provider.id))
    result = await load_project(provider, approved=approved)
    described = await describe_dependency(state, provider=provider)
    return described.model_copy(update={"lifecycle": result})


def is_resolving(project_id: str) -> bool:
    """A resolve that fetches (the one opening a project starts, or a requested one) is still running."""
    return str(project_id) in _FETCHING


def turn_taken(project_id: str) -> bool:
    """Whether :func:`resolve` would wait for another one."""
    return is_resolving(project_id) or keyed_lock_held(_LOCKS, str(project_id))


def _fetch_ended(pid: str) -> None:
    from flow_sdk.tags import emit_tag, target_of  # noqa: PLC0415

    _FETCHING[pid] -= 1
    if not _FETCHING[pid]:
        del _FETCHING[pid]
        emit_tag(CHANGED_TAG, target_of("project", pid))


@contextlib.asynccontextmanager
async def _turn(pid: str, *, fetch: bool):
    """The project's turn to resolve. A fetching one counts from the moment it queues."""
    if fetch:
        _FETCHING[pid] += 1
    try:
        async with keyed_loop_lock(_LOCKS, pid):
            yield
    finally:
        if fetch:
            _fetch_ended(pid)


def _start(pid: str, work: "Coroutine[Any, Any, None]", name: str) -> None:
    """Run ``work`` as the project's background resolve; it counts as one from now until it ends."""
    from flow_sdk.request_context.detached import add_detached_done_callback, create_detached_task  # noqa: PLC0415

    _FETCHING[pid] += 1
    # Detached: a plain task would hold the activation request for the whole fetch.
    _TASKS[pid] = task = create_detached_task(work, name=name)
    add_detached_done_callback(task, lambda _task: _fetch_ended(pid))


def schedule_resolve(project: "Project") -> None:
    """Resolve in the background (fetching), at most one run per project. Opening a
    project calls this; the links it writes reach the UI through the project's own update."""
    pid = str(project.id)
    running = _TASKS.get(pid)
    if running is not None and not running.done():
        return

    async def run() -> None:
        try:
            from flow_sdk.builtin.project import Project  # noqa: PLC0415

            fresh = await Project.get_by_id(pid) or project
            await resolve(fresh, fetch=True)
        except Exception:  # noqa: BLE001 — a background resolve reports through states, never raises
            logger.warning("[deps] background resolve failed for %s", pid, exc_info=True)

    _start(pid, run(), f"deps-resolve:{pid}")


async def check_updates(project: "Project") -> list[DependencyState]:
    """Fetch the remote of every checkout that takes updates here, so each one's ``behind`` is current,
    then answer with the states. The fetches run together as git subprocesses, off the event loop;
    a fetch that fails leaves that checkout's last known count."""
    from flow_sdk.builtin.faas.git_repo import GitRepo  # noqa: PLC0415
    from flow_sdk.plugins.package import with_plugins  # noqa: PLC0415

    states = await resolve(project, fetch=False)

    async def fetched(state: DependencyState) -> DependencyState:
        if not (
            state.state == "ready"
            and state.local_path
            and _takes_updates(state, cloned=_was_cloned(project, state.name, state.via))
        ):
            return state
        status = await (await GitRepo.local(state.local_path)).fetch()
        if status.error:
            logger.info("[deps] update check for %s: %s", state.local_path, status.error)
        return state.model_copy(update={"behind": status.behind})

    # The fetch may have brought a plugin's newer version.
    return await with_plugins(project, list(await asyncio.gather(*(fetched(s) for s in states))))


async def settled(project_id: str) -> None:
    """Wait for the background resolve / add running for a project, if any."""
    running = _TASKS.get(str(project_id))
    while running is not None and not running.done():
        with contextlib.suppress(Exception):
            await asyncio.shield(running)
        nxt = _TASKS.get(str(project_id))
        running = None if nxt is running else nxt


def schedule_add(project: "Project", name: str, *, install: Iterable[str] = ()) -> None:
    """Fetch, index and Load a dependency just written to flow.json, in the background.
    Runs after any resolve already in flight for the project, and counts as one for
    ``is_resolving`` — the dependency list shows it as on its way until it lands."""
    pid = str(project.id)
    previous = _TASKS.get(pid)
    wanted = tuple(install)

    async def run() -> None:
        if previous is not None and not previous.done():
            with contextlib.suppress(Exception):
                await previous
        try:
            from flow_sdk.builtin.project import Project  # noqa: PLC0415

            fresh = await Project.get_by_id(pid) or project
            states = await resolve(fresh, fetch=True, install=wanted)
            found = next((s for s in states if s.name == name and s.via is None), None)
            if found is not None:
                await load_dependency(found)
        except Exception:  # noqa: BLE001 — a background add reports through states, never raises
            logger.warning("[deps] background add of %s failed for %s", name, pid, exc_info=True)

    _start(pid, run(), f"deps-add:{pid}:{name}")


async def _resolve(
    project: "Project",
    root: Path,
    *,
    fetch: bool,
    install: Iterable[str],
    update: bool,
    index: bool,
    only: str = "",
    read_only: bool = False,
    local: bool = False,
    asset: Optional[str] = None,
    declarations: Optional[AssetFlowJsonSpec] = None,
    declarers: Optional[list[DependencyDeclarer]] = None,
    own_entries: Optional[list[tuple[str, list[FlowDependency], Optional[str], Path]]] = None,
) -> list[DependencyState]:
    try:
        spec = declarations if declarations is not None else flow_json.read_strict(root)
    except flow_json.FlowJsonError as exc:
        # A broken file declares nothing — but it must not tear down what resolved before.
        return [DependencyState(name="flow.json", source="", state="invalid", reason=str(exc))]
    spec = spec or flow_json.FlowJsonSpec()
    locals_ = [] if asset or (read_only and not local) else local_packages(str(project.id))
    wanted_optionals = _installed_optionals(project) | set(install) | {d.name for d in locals_}
    pid, root_canon = str(project.id), canonical_posix_path(str(root))

    states: list[DependencyState] = []
    desired: dict[str, tuple["Folder", dict]] = {}
    # Both read git and the project's files: off the loop, which every other request waits on.
    itself = {f"ref:{asset}"} if asset else await asyncio.to_thread(_own_identities, root, pid)
    seen: set[str] = set()
    declared_by: dict[str, str] = {}
    rows: dict = {}  # dataset rows, read once for every value id this walk resolves
    # (entry, base, own, via_path): ``own`` = declared by this project — its root file or one of its
    # own assets — so its optional entries count; a dependency's own optionals never do.
    queue: deque[tuple[FlowDependency, Path, bool, list[str]]] = deque(
        (d, root, True, []) for d in [*spec.entries(), *locals_]
    )
    own = (
        own_entries if own_entries is not None else ([] if asset else await asyncio.to_thread(_own_asset_entries, root))
    )
    for label, entries, problem, _folder in own:
        if problem:
            states.append(
                DependencyState(name=label, source="", state="invalid", reason=problem, via=label, via_path=[label])
            )
            continue
        queue.extend((d, root, True, [label]) for d in entries)
    visited = 0
    while queue:
        dep, base, own, via_path = queue.popleft()
        if not own and not dep.required:
            continue
        via = via_path[-1] if via_path else None
        source, key = dep.parsed, (pid, dep.name, via)

        def state(name: str, **kw: Any) -> DependencyState:
            return DependencyState(
                name=dep.name,
                source=dep.source,
                required=dep.required,
                local=dep.local,
                path=dep.path,
                via=via,
                state=name,
                via_path=list(via_path),
                label=dep.label,
                description=dep.description,
                **kw,
            )

        if via is not None and source.kind == "file":
            states.append(
                state(
                    "invalid",
                    reason=f"ignored: a file: source is honoured only in a project's own {flow_json.FLOW_JSON}",
                )
            )
            continue
        identity = _identity(dep, base)
        if identity in itself:
            # The project naming itself, or the repo it is a subfolder of, is a no-op: it is already
            # here. That repo is never linked: it contains this project, and projects do not nest.
            # Asked before "is it installed", which goes by the link: there is none here.
            if via is None:
                reason = await asyncio.to_thread(describe_own_match, dep, root, asset=bool(asset))
                states.append(state("ready", reason=reason))
            continue
        if not dep.required and dep.name not in wanted_optionals:
            failed = _LAST_FAILURE.get(key)
            # An install that was tried and failed says why; one never tried is just waiting.
            states.append(state(failed[0], reason=failed[1]) if failed else state("not_installed"))
            continue
        if identity in seen:
            # Transitively a repeat is the normal shape of a graph (a diamond, a cycle).
            # Declared twice in THIS project's own file it is a mistake worth naming.
            if via is None:
                states.append(state("invalid", reason=f"the same source as {declared_by[identity]!r}"))
            continue
        seen.add(identity)
        declared_by[identity] = dep.name if via is None else f"{via}/{dep.name}"
        if visited >= MAX_NODES:
            states.append(state("invalid", reason=f"more than {MAX_NODES} dependencies; the rest were not resolved"))
            break
        visited += 1
        pull = update and only in ("", dep.name)
        try:
            if source.kind == "ref":
                found = await _ref(project, dep, source, via, root, fetch=fetch, rows=rows, read_only=read_only)
            else:
                found = None if (fetch and pull) else await _from_link(project, dep, via)
                if found is None:
                    if read_only:
                        # An unlinked local folder needs no entity to be inspected. Remote
                        # locations are inspected only through already resolved links.
                        path = expand_file_target(source.target, base=base) if source.kind == "file" else None
                        if path is None or not path.is_dir():
                            raise _NotReady("missing", "not on this computer yet")
                        found = _Found(None, canonical_posix_path(str(path)), "local", False)
                    else:
                        found = await _materialize(
                            dep, base, fetch=fetch, update=pull, cloned=_was_cloned(project, dep.name, via)
                        )
        except _NotReady as exc:
            if fetch:
                _LAST_FAILURE[key] = (exc.state, exc.reason)
            elif key in _LAST_FAILURE and exc.state == "missing":
                # Not fetched now; the last fetch said why it could not be.
                states.append(state(*_LAST_FAILURE[key][:1], reason=_LAST_FAILURE[key][1]))
                continue
            states.append(state(exc.state, reason=exc.reason))
            continue
        except Exception as exc:  # noqa: BLE001 — one dependency never breaks the rest
            logger.warning("[deps] %s failed", dep.name, exc_info=True)
            if fetch:
                _LAST_FAILURE[key] = ("unreachable", str(exc))
            states.append(state("unreachable", reason=str(exc)))
            continue
        if not read_only:
            _LAST_FAILURE.pop(key, None)
        # A LOCATION inside the project is a mistake; an ID that names one of the project's own
        # assets is simply already in its context (``_ref`` returns it with nothing to link).
        if found.resolved is None and is_path_under(found.path, root_canon):
            states.append(state("invalid", reason="a dependency cannot be inside the project itself"))
            continue
        if found.resolved is None and await would_nest_projects(found.path, root_canon):
            states.append(
                state("invalid", reason="this folder is a project that contains this one; projects do not nest")
            )
            continue
        # Only a checkout Flowpad keeps current is asked: one the person made is theirs.
        checkout = (
            await _checkout_status(found.path) if found.path and _takes_updates(dep, cloned=found.cloned) else None
        )
        behind = checkout.behind if checkout else 0
        if fetch and pull:
            # The last pull's answer outlives the request: a listing (no git pull) still says why it stayed.
            _LAST_PULL_ERROR[key] = found.pull_error
        states.append(
            state(
                "ready",
                local_path=found.path,
                reason=found.note,
                typeid=found.resolved.typeid if found.resolved else None,
                behind=behind,
                pull_error=_LAST_PULL_ERROR.get(key) if behind else None,
            )
        )
        if found.folder is not None:
            desired[str(found.folder.typeid)] = (found.folder, _sidecar(found, dep, via, own))
        try:
            children, child_base = _declared_by(found)
        except flow_json.FlowJsonError as exc:
            states.append(state("invalid", reason=f"{found.resolved.typeid}: {exc}"))
            continue
        if (
            declarers is not None
            and found.resolved is not None
            and children
            and all(d.asset != found.resolved.typeid for d in declarers)
        ):
            # Recorded where the asset is expanded — before its entries meet ``seen`` — so an
            # entry the walk already reached elsewhere still names this asset as a declarer.
            declarers.append(
                _declarer(
                    found.resolved.typeid,
                    child_base.name,
                    via_path + [dep.name],
                    children,
                    _rel(child_base, root),
                    label=dep.label,
                )
            )
        queue.extend((child, child_base, False, via_path + [dep.name]) for child in children)

    states = [
        s.model_copy(update={"dismissed": True}) if is_dismissed(pid, s.name) and s.state != "ready" else s
        for s in states
    ]
    if read_only:
        return states
    # Materialize declared project providers BEFORE indexing their files. Their
    # assets belong to them, never to the first consumer that happens to add them.
    if index:
        for state in states:
            await dependency_project(state, create=True)
    # The commit a link was indexed at outlives the re-resolve that rebuilt its data.
    known = _links(project)
    for tid, (_folder, data) in desired.items():
        was = known.get(tid) or {}
        if _INDEXED_HEAD in was and was.get("path") == data["path"]:
            data[_INDEXED_HEAD] = was[_INDEXED_HEAD]
    added = await _reconcile(project, desired)
    if index:
        # A checkout that moved since it was indexed (a pull, whoever ran it) is indexed again.
        heads = dict(zip(desired, await asyncio.gather(*(_head(data["path"]) for _folder, data in desired.values()))))
        stale = [
            tid
            for tid, (_folder, data) in desired.items()
            if tid in added or (heads[tid] and heads[tid] != data.get(_INDEXED_HEAD))
        ]
        done = await _index(project, [(desired[tid][1], heads[tid]) for tid in stale])
        for tid, ok in zip(stale, done):
            if ok and heads[tid]:
                desired[tid][1][_INDEXED_HEAD] = heads[tid]
        await _reconcile(project, desired)  # saves only when a commit was recorded
        if added and any(state.state != "ready" for state in states):
            # References walked before indexing may now exist in the new roots.
            # Complete their links and states locally; never fetch or index twice.
            return await _resolve(
                project,
                root,
                fetch=False,
                install=wanted_optionals,
                update=False,
                index=False,
                asset=asset,
                declarations=declarations,
                declarers=declarers,
                own_entries=own_entries,
            )
    return states


def _own_asset_entries(root: Path) -> list[tuple[str, list[FlowDependency], Optional[str], Path]]:
    """``(label, entries, problem, folder)`` for every folder asset of the project that carries a
    ``flow.json`` — found where each folder-backed type is placed (``agentic-assets/<family>/``,
    ``.claude/skills/`` …), never by a path spelled here. ``label`` is ``<family>/<name>``,
    ``problem`` why its file could not be read."""
    from flow_sdk.assets.scope import folder_backed_types  # noqa: PLC0415

    out: list[tuple[str, list[FlowDependency], Optional[str]]] = []
    mounts = sorted({mount for info in folder_backed_types() for mount in info.scan_mounts})
    for mount in mounts:
        family = root / mount
        if not family.is_dir():
            continue
        for folder in sorted(p for p in family.iterdir() if (p / flow_json.FLOW_JSON).is_file()):
            label = f"{family.name}/{folder.name}"
            try:
                declared = flow_json.read_strict(folder, AssetFlowJsonSpec)
            except flow_json.FlowJsonError as exc:
                out.append((label, [], str(exc), folder))
                continue
            if declared is not None:
                out.append((label, declared.entries(), None, folder))
    return out


def _rel(folder: Path, root: Path) -> str:
    try:
        return folder.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return canonical_posix_path(str(folder))


def _declarer(
    typeid: Optional[str],
    name: str,
    via_path: list[str],
    entries: list[FlowDependency],
    path: Optional[str] = None,
    *,
    label: Optional[str] = None,
) -> DependencyDeclarer:
    from flow_sdk.dependencies.resolve import typeid_of  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

    return DependencyDeclarer(
        asset=typeid,
        name=name,
        type=TypeId(typeid).type if typeid else None,
        path=path,
        label=label,
        via_path=via_path,
        dependencies=[
            DeclaredDependency(
                key=entry.name,
                source=entry.source,
                name=entry.label or entry.name,
                typeid=typeid_of(entry.parsed) if entry.is_ref else None,
            )
            for entry in entries
        ],
    )


def _own_asset_typeid(root: Path, folder: Path) -> Optional[str]:
    """The id of one of the project's own folder assets, read from its carrier (never minted)."""
    from flow_sdk.assets.scope import folder_backed_types  # noqa: PLC0415

    for info in folder_backed_types():
        if any(folder.parent == root / mount for mount in info.scan_mounts):
            entity_id = info.read_id(folder)
            return f"{info.type_name}-{entity_id}" if entity_id else None
    return None


async def _indexed_flow_json_folders(root: Path) -> list[tuple[Path, str, str]]:
    """``(folder, typeid, label)`` for every indexed folder asset under ``root`` holding a flow.json."""
    from flow_sdk.assets.layout import Folder as FolderShape  # noqa: PLC0415
    from flow_sdk.core.entity.entity_model import Entity, PathQueryOptions  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    types = [
        t
        for t in SchemaRegistry.get_all_types()
        if isinstance(getattr(SchemaRegistry.get(t), "shape", None), FolderShape)
    ]
    rows = await Entity.assets_by_path(PathQueryOptions(search_dirs=[root], types=types, limit=10_000))
    out: list[tuple[Path, str, str]] = []
    for row in rows:
        ref = Path(row.asset_ref) if getattr(row, "asset_ref", None) else None
        # A folder asset's ref may name its main document rather than the folder.
        folder = ref.parent if ref is not None and ref.is_file() else ref
        if folder is not None and (folder / flow_json.FLOW_JSON).is_file():
            out.append((folder, str(row.typeid), _rel(folder.parent, root) + "/" + folder.name))
    return out


async def declarers(project: "Project") -> list[DependencyDeclarer]:
    """Every asset whose own ``flow.json`` declares dependencies — the project's own assets and
    those the walk reaches — each with ALL its entries. Unlike :func:`resolve`, an entry is not
    dropped for having been reached already, so two assets naming one chart both list it.
    Read-only: never fetches, mints, indexes or relinks."""
    if not project.fs_storage_mount_path:
        return []
    root = Path(project.fs_storage_mount_path)
    own = _own_asset_entries(root)
    typeids = {folder.resolve(): _own_asset_typeid(root, folder) for _l, _e, _p, folder in own}
    # Folder assets the index holds anywhere in the project (a ``docs/**`` chart too), not
    # only those under a family mount.
    for folder, typeid, label in await _indexed_flow_json_folders(root):
        if folder.resolve() in typeids:
            typeids[folder.resolve()] = typeids[folder.resolve()] or typeid
            continue
        try:
            declared = flow_json.read_strict(folder, AssetFlowJsonSpec)
        except flow_json.FlowJsonError as exc:
            own.append((label, [], str(exc), folder))
            continue
        if declared is not None:
            own.append((label, declared.entries(), None, folder))
        typeids[folder.resolve()] = typeid
    out = [
        _declarer(typeids.get(folder.resolve()), folder.name, [], entries, _rel(folder, root))
        for _label, entries, problem, folder in own
        if not problem and entries
    ]
    states = await _resolve(
        project,
        root,
        fetch=False,
        install=(),
        update=False,
        index=False,
        read_only=True,
        declarers=out,
        own_entries=own,
    )
    # Each entry reads the state of the dependency it names — the walk's one row for that id.
    by_typeid: dict[str, str] = {}
    for st in states:
        if st.typeid:
            by_typeid.setdefault(st.typeid, st.state)
    return [
        d.model_copy(
            update={
                "dependencies": [e.model_copy(update={"state": by_typeid.get(e.typeid or "")}) for e in d.dependencies]
            }
        )
        for d in out
    ]


async def _reconcile(project: "Project", desired: dict[str, tuple["Folder", dict]]) -> list[str]:
    """Make the project's folder links equal ``desired`` (order kept). Returns the newly linked typeids."""
    current = _links(project)
    changed = False
    stale = [tid for tid in project.context_of_type("folder", bucket="both") if str(tid) not in desired]
    if stale:
        project.remove_shared_context_entities(*stale)
        project.remove_private_context_entities(*stale)
        changed = True
    added: list[str] = []
    for tid, (folder, data) in desired.items():
        if current.get(tid) != data:
            if tid in current:
                project.remove_shared_context_entities(folder.typeid)
                project.remove_private_context_entities(folder.typeid)
            project.add_private_context_entities(folder.typeid, data=data, via="static")
            changed = True
            if (current.get(tid) or {}).get("path") != data["path"]:
                added.append(tid)
    if changed:
        await project.save()
        # The scope resolver walks dependency links off the cached project list
        # (Dependencies scope, Mine's plain-folder exclusion); a link change is
        # exactly what makes that snapshot wrong.
        from flow_sdk.fs_store.operations.all_projects import invalidate_projects_cache  # noqa: PLC0415

        invalidate_projects_cache()
    return added


async def _index(project: "Project", linked: list[tuple[dict, Optional[str]]]) -> list[bool]:
    """Index each link (its data, its checkout's commit) — newly linked, or moved since it was
    indexed — and answer which ran clean. Rows found in a folder that is itself a project's mount
    belong to THAT project, as its project content (``scope="project"`` — the same stamp the
    provider's own index gives them, so the result does not depend on which walk ran last);
    anything else belongs to the project that depends on it, as user scope."""
    if not linked:
        return []
    from flow_sdk.builtin.agentic_process.agentic_process import _index_additional_dir  # noqa: PLC0415
    from flow_sdk.fs_store.indexer.roots import deepest_project_id_for_path, load_project_mounts  # noqa: PLC0415

    mounts = await load_project_mounts()
    done: list[bool] = []
    for data, head in linked:
        provider = deepest_project_id_for_path(data["path"], mounts)
        # A git checkout is read, never written — the person's own included: an id saved into a
        # tracked file makes its next ``git pull`` refuse. A folder outside git may mint ids.
        checkout = provider is None and head is not None
        done.append(
            await _index_additional_dir(
                data["path"],
                read_only=bool(data.get("read_only")) or checkout,
                project_id=provider or str(project.id),
                own=provider is not None,
                prune=True,
            )
        )
    return done


# ── authoring ───────────────────────────────────────────────────────────────


async def asset_holder(project: "Project", asset: str, *, write: bool = False):
    """A reachable folder asset for reads; only this project's own writable assets for edits."""
    from flow_sdk.builtin.folder import Folder  # noqa: PLC0415
    from flow_sdk.dependencies.resolve import NotResolved, resolve_local  # noqa: PLC0415

    if not project.fs_storage_mount_path:
        raise ValueError("this project has no folder to hold a flow.json")
    target = parse_source(asset)
    if target.kind != "ref":
        raise ValueError(f"{asset!r} is not an asset id (<type>-<uuid>)")
    try:
        holder = await resolve_local(target, near=Path(project.fs_storage_mount_path))
    except NotResolved as exc:
        raise ValueError(exc.reason) from exc
    if holder is None or holder.declares is None:
        raise ValueError(f"{asset} is not a folder asset on this machine")
    if holder.spec.locations:
        raise ValueError(f"{asset} is a project: declare it in the project's own flow.json")
    roots = [project.fs_storage_mount_path] if write else project.direct_context_roots()
    declared_root = holder.declares.resolve()
    if not any(declared_root.is_relative_to(Path(root).resolve()) for root in roots):
        raise ValueError(f"{asset} is not an asset of this project")
    if write and await Folder.is_borrowed_path(str(holder.declares)):
        raise ValueError(f"{asset} is read-only")
    return holder


async def inspect_dependencies(
    project: "Project",
    *,
    asset: Optional[str] = None,
    sources: Iterable[str] = (),
    local: bool = False,
) -> list[DependencyState]:
    """Inspect the shared walk without fetching, minting folders, indexing or reconciling links.
    ``local``: with the packages only this device uses."""
    if not project.fs_storage_mount_path:
        return []
    declarations = None
    if asset:
        holder = await asset_holder(project, asset)
        asset = holder.typeid
        try:
            declarations = flow_json.read_strict(holder.declares, AssetFlowJsonSpec) or AssetFlowJsonSpec()
        except flow_json.FlowJsonError as exc:
            return [DependencyState(name="flow.json", source="", state="invalid", reason=str(exc))]
        for source in sources:
            dep = FlowDependency(name=safe_name(default_name(source)), source=source)
            if not dep.is_ref:
                raise ValueError("an asset depends on an id, not a location")
            identity = _identity(dep, holder.declares)
            if not any(_identity(entry, holder.declares) == identity for entry in declarations.entries()):
                if declarations.find(dep.name):
                    raise ValueError(f"dependency name {dep.name!r} is already used")
                declarations = declarations.with_dependency(dep)
    states = await _resolve(
        project,
        Path(project.fs_storage_mount_path),
        fetch=False,
        install=(),
        update=False,
        index=False,
        read_only=True,
        local=local,
        asset=asset,
        declarations=declarations,
    )
    return [await describe_dependency(state) for state in states]


async def states_now(project: "Project") -> list[DependencyState]:
    """What :func:`resolve` would answer without fetching, read only, so it need not wait for a resolve that is
    running: that one holds the project's turn until its last clone and index end."""
    from flow_sdk.plugins.package import with_plugins  # noqa: PLC0415

    return await with_plugins(project, await inspect_dependencies(project, local=True))


async def package_folders(project: "Project") -> list[tuple[str, str]]:
    """``(name, folder)`` of every package ``project`` uses that is on this computer: its own, one reached
    through another package, one only this device uses. An id that names one asset (a skill, a chart) is
    not a package. A read: nothing is fetched or linked, and a resolve that is running is not waited for."""
    from flow_sdk.schema.data_spec.flow_json_spec import parse_id  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    root = getattr(project, "fs_storage_mount_path", None)
    if not root:
        return []
    states = await _resolve(
        project,
        Path(root),
        fetch=False,
        install=(),
        update=False,
        index=False,
        read_only=True,
        local=True,
    )
    folders = []
    for state in states:
        ref = parse_id(state.typeid or "")
        if state.state == "ready" and state.local_path and (ref is None or ref[1] == EntityType.PROJECT):
            folders.append((state.name, state.local_path))
    return folders


async def source_candidates(project: "Project", *, asset: str) -> list[str]:
    """Existing project sources plus source identities reachable through its dependency graph."""
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.dependencies.resolve import asset_type_of, typeid_of  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    await asset_holder(project, asset)
    candidates = {str(source.typeid) for source in await DataSource.get_all({"project_id": str(project.id)})}
    for state in await inspect_dependencies(project):
        if not state.source:
            continue
        parsed = parse_source(state.source)
        if parsed.kind == "ref" and asset_type_of(parsed) == EntityType.DATA_SOURCE.value:
            candidates.add(typeid_of(parsed))
    return sorted(candidates)


async def remove_from_asset(project: "Project", asset: str, name: str) -> list[DependencyState]:
    holder = await asset_holder(project, asset, write=True)
    declarations = flow_json.read_strict(holder.declares, AssetFlowJsonSpec) or AssetFlowJsonSpec()
    if declarations.find(name) is None:
        raise ValueError(f"{name!r} is not a direct dependency of {asset}")
    flow_json.drop_dependency(holder.declares, name, AssetFlowJsonSpec)
    await resolve(project, fetch=False, index=False)
    return await inspect_dependencies(project, asset=asset)


async def declaration_for_path(path: str) -> tuple[str, str, str]:
    """``(name, source, path)`` for a folder on disk: inside a git repo it is the repo
    (``git+<url>#<branch>``, ``path`` = where in it); otherwise ``file:<path>``.

    A git folder's Folder entity remembers ``path`` as where that repository lives on
    THIS machine, so resolving reuses the checkout the user added it from — wherever it
    is, on whatever branch — instead of cloning a second copy."""
    from flow_sdk.builtin.folder import Folder  # noqa: PLC0415

    canonical = canonical_posix_path(path)
    origin = await Folder.detect_origin(canonical)
    if origin.kind == "git":
        url = origin.clone_url()  # type: ignore[attr-defined]
        branch = getattr(origin, "branch", "") or ""
        rel = (origin.rel_path or ".").strip("/") or "."
        folder = await Folder.mint_for_origin(origin.model_copy(update={"rel_path": rel}), local_path=canonical)
        if folder.path != canonical:
            folder.path = canonical
            await folder.save()
        name = (getattr(origin, "name", "") if rel == "." else rel.rsplit("/", 1)[-1]) or Path(canonical).name
        return name, f"git+{url}" + (f"#{branch}" if branch else ""), rel
    return Path(canonical).name, f"file:{canonical}", "."


def default_name(source: str) -> str:
    """A name for an entry declared without one: an id's type and the head of its uuid, a repo or
    folder's leaf, a hub project's id head."""
    parsed = parse_source(source)
    if parsed.kind == "ref":
        return f"{parsed.ref_type.replace('.', '-')}-{parsed.ref_id[:8]}"
    if parsed.kind == "hub":
        return f"hub-{parsed.target[:8]}"
    return parsed.target.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")


async def add_to_asset(
    project: "Project",
    asset: str,
    source: str,
    *,
    name: Optional[str] = None,
    label: Optional[str] = None,
    description: Optional[str] = None,
    optional: bool = False,
) -> DependencyState:
    """Declare an id in the asset, reconcile the whole project, then return the scoped direct row.

    Another project declaration may already reach the same id; that must not hide this attachment.
    """
    holder = await asset_holder(project, asset, write=True)
    dep = FlowDependency(
        name=name or safe_name(default_name(source)),
        source=source.strip(),
        required=not optional,
        label=label or None,
        description=description or None,
    )
    try:
        declarations = flow_json.read_strict(holder.declares, AssetFlowJsonSpec) or AssetFlowJsonSpec()
        identity = _identity(dep, holder.declares)
        same = next((entry for entry in declarations.entries() if _identity(entry, holder.declares) == identity), None)
        if same:
            dep = same
        elif declarations.find(dep.name):
            raise ValueError(f"dependency name {dep.name!r} is already used")
        flow_json.write_dependency(holder.declares, dep, AssetFlowJsonSpec)
    except flow_json.FlowJsonError as exc:
        raise ValueError(str(exc)) from exc
    await resolve(project, fetch=True, install=[dep.name] if optional else ())
    states = await inspect_dependencies(project, asset=asset)
    return next(s for s in states if s.name == dep.name and not s.via_path)


def requirement_key(state: DependencyState) -> str:
    """What setup and ``flow dep check`` call a dependency: its name when the project's own file
    declares it, else the id (or source) it names — a name is unique only in the file it sits in.
    ``flow dep check`` (``cli/commands/dep_cmd.py``) applies the same rule to the wire rows."""
    return state.name if state.via is None else state.source


def warnings_for(project_id: str, states: list[DependencyState]) -> list[DependencyState]:
    """Required dependencies that could not be brought here and were not dismissed — what the
    open dialog lists. A transitive one counts too: the project needs what its dependencies need."""
    return [
        s
        for s in states
        if s.required
        and not s.dismissed
        and (s.state in ("missing", "unreachable", "not_found") or (s.via is None and s.state == "invalid"))
    ]


__all__ = [
    "DEP_KEY",
    "safe_name",
    "MAX_NODES",
    "add_to_asset",
    "declaration_for_path",
    "default_name",
    "requirement_key",
    "dismiss",
    "is_dismissed",
    "resolve",
    "warnings_for",
]
