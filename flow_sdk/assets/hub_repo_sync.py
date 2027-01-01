"""Publish an asset into its project's hub-hosted git repository.

A linked project owns one repository on the hub that grows as a reflection of
the project folder: every published asset lives there at its project-relative
path. This module keeps a private MIRROR of that repository per project (under
the instance directory) and moves one asset through it:

1. sync the mirror to the hub;
2. if the hub changed this asset since the version we last synced (``tree``)
   and we did not change it locally, PULL the hub's version back into the
   project folder; if both sides changed it, merge them, and refuse
   (``ASSET_CONFLICT``) only where both changed the same lines;
3. otherwise copy the local asset in, commit, and push.

The whole project goes the same way (``sync_project_with_hub``), and several people
may publish it: what the others published since this computer last held the hub's
version is merged in, never replaced, and written into the folder too. Only two edits
of the same lines stop a publish. ``update_folder_from_hub`` is the half that only
brings the others' work here.

The user's own folder is never a git repo requirement. When it IS a git checkout,
its own commits are what the project publish pushes: the hub repo is then just another
remote of that history. Git authenticates
with the user's hub token as a Bearer header passed through the environment
(never argv, never a remote URL).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from stat import S_ISDIR
from typing import Any

from flow_sdk.assets.git_publish import AssetPublishCode, AssetPublishError, GitAuthor
from flow_sdk.instances.atomic import locked, read_json, write_json_atomic
from flow_sdk.stream_inbox._locks import keyed_loop_lock, new_registry
from flow_sdk.utils.git_folder import KEEP_FILE, OnConflict
from flow_sdk.utils.git_usable import git_usable

logger = logging.getLogger(__name__)

SNAPSHOT_AUTHOR = GitAuthor(name="Flowpad", email="noreply@flowpad.ai")

#: One lock per mirror root. Weak-valued (``stream_inbox/_locks``): it lives only while a
#: sync holds or awaits it, so the registry does not keep one lock per root ever synced.
_locks = new_registry()


def mirror_root(repo_id: str) -> Path:
    """This machine's working mirror of one hub repo (keyed by the repo, so anything
    holding a ``HubRepoOrigin`` can find it without resolving the project)."""
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    return Path(get_instance_settings().instance_dir) / "hub_git" / "mirrors" / repo_id


# ── this machine's sync state ────────────────────────────────────────────
#
# What this desk last agreed with the hub about, per asset: the tree it last
# published or pulled. It is the ONLY record that tells "the hub changed it" from
# "I changed it", so it lives beside the mirror, in a file no re-index touches —
# an entity's ``origin`` is re-derived from disk and cannot hold it.


def _state_file(repo_id: str) -> Path:
    return mirror_root(repo_id).parent.parent / "state" / f"{repo_id}.json"


def remember_sync(repo_id: str, *, repo: str, rel_path: str, tree: str, head_commit: str, local_path: str) -> None:
    path = _state_file(repo_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked(path.with_suffix(".lock")):
        state = read_json(path)
        state.setdefault("assets", {})[rel_path] = {
            "repo": repo,
            "tree": tree,
            "head_commit": head_commit,
            "local_path": local_path,
        }
        write_json_atomic(path, state)


def remember_project(repo_id: str, *, repo: str, project_id: str) -> None:
    path = _state_file(repo_id)
    if read_json(path).get("project_id") == project_id:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked(path.with_suffix(".lock")):
        write_json_atomic(path, {**read_json(path), "repo": repo, "project_id": project_id})


def synced_repo_of(project_id: str) -> str | None:
    """The hub repo (``git_repo-<id>``) this computer last synced the project's folder with, or None."""
    state_dir = mirror_root("x").parent.parent / "state"
    for path in state_dir.glob("*.json") if state_dir.is_dir() else []:
        state = read_json(path)
        if state.get("project_id") == project_id:
            return state.get("repo")
    return None


async def refresh_synced_trees(mirror: "HubRepoMirror", repo_id: str) -> None:
    """The folder now holds the mirror's version of every asset: record it, or an asset someone else
    published would read as changed here."""
    head = await mirror.commit_of("HEAD")
    for rel_path, entry in (await asyncio.to_thread(read_json, _state_file(repo_id))).get("assets", {}).items():
        tree = await mirror.tree_at_head(rel_path)
        if tree and tree != entry.get("tree"):
            entry = {**entry, "tree": tree, "head_commit": head or ""}
            await asyncio.to_thread(remember_sync, repo_id, rel_path=rel_path, **entry)


def last_synced_tree(repo_id: str, rel_path: str) -> str | None:
    entry = read_json(_state_file(repo_id)).get("assets", {}).get(rel_path) or {}
    return entry.get("tree") or None


def hub_origin_for_path(local_path: Path):
    """The ``HubRepoOrigin`` this desk last synced for the asset at ``local_path``, or None."""
    from flow_sdk.fs_store.origin.hub_repo_origin import HubRepoOrigin  # noqa: PLC0415

    target = str(Path(local_path).resolve())
    state_dir = mirror_root("x").parent.parent / "state"
    for path in sorted(state_dir.glob("*.json")) if state_dir.is_dir() else []:
        for rel, entry in (read_json(path).get("assets") or {}).items():
            if entry.get("local_path") == target:
                return HubRepoOrigin(
                    repo=entry["repo"], rel_path=rel, head_commit=entry.get("head_commit", ""), tree=entry["tree"]
                )
    return None


def hub_origin_of(entity, folder: Path | None):
    """An asset's hub-repo origin: its own field, else this desk's sync state for ``folder``.

    The field is lost on a re-index (it is not derivable from disk); the sync state is not.
    """
    from flow_sdk.fs_store.origin.hub_repo_origin import HubRepoOrigin  # noqa: PLC0415

    origin = getattr(entity, "origin", None)
    if isinstance(origin, HubRepoOrigin):
        return origin
    return hub_origin_for_path(folder) if folder is not None else None


def published_origin(entity):
    """An asset's hub-repo origin once it has been published into its project's repo, else None — whatever
    form its row holds the asset at (the folder for most types, the main file for some)."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(entity.get_type())
    ref = getattr(entity, "asset_ref", None)
    return hub_origin_of(entity, info.storage_root_for(Path(str(ref))) if info is not None and ref else None)


def local_tree(mirror: Path, worktree: Path, rel_path: str) -> str | None:
    """The git object id ``worktree/rel_path`` would have — computed in a throwaway index
    against ``mirror``'s object store, so the project folder never needs to be a repo."""
    import subprocess  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    from flow_sdk.utils.git_usable import git_usable  # noqa: PLC0415

    if not git_usable():  # a Mac without the Command Line Tools: git would open Apple's installer dialog
        return None
    with tempfile.TemporaryDirectory() as scratch:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index"), "GIT_TERMINAL_PROMPT": "0"}
        base = ["git", "--git-dir", str(mirror / ".git"), "--work-tree", str(worktree)]
        added = subprocess.run([*base, "add", "-A", "--", rel_path], env=env, capture_output=True, text=True)
        if added.returncode != 0:
            return None
        # A publish drops build cruft (``__pycache__``, …), so it is not a local change either.
        from flow_sdk.assets.transfer import is_pack_cruft  # noqa: PLC0415

        listed = subprocess.run([*base, "ls-files", "-z"], env=env, capture_output=True, text=True).stdout
        cruft = [path for path in listed.split("\0") if path and is_pack_cruft(path)]
        if cruft:
            subprocess.run([*base, "update-index", "--force-remove", "--", *cruft], env=env, capture_output=True)
        tree = subprocess.run([*base, "write-tree"], env=env, capture_output=True, text=True).stdout.strip()
        found = subprocess.run(
            [*base, "rev-parse", "--verify", "--quiet", f"{tree}:{rel_path}"], env=env, capture_output=True, text=True
        )
        return found.stdout.strip() or None


def _lock(root: Path) -> asyncio.Lock:
    return keyed_loop_lock(_locks, str(root))


def _git_env(token: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            # Override inherited Git identities, which take precedence over user.email.
            # This affects new snapshots only. Pushing existing history preserves its authors.
            "GIT_AUTHOR_NAME": SNAPSHOT_AUTHOR.name,
            "GIT_AUTHOR_EMAIL": SNAPSHOT_AUTHOR.email,
            "GIT_COMMITTER_NAME": SNAPSHOT_AUTHOR.name,
            "GIT_COMMITTER_EMAIL": SNAPSHOT_AUTHOR.email,
            "LC_ALL": "C",
            "GIT_CONFIG_COUNT": "3",
            # The hub token rides as a header, set per process: never in argv or .git/config.
            "GIT_CONFIG_KEY_0": "http.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Bearer {token}",
            # No keychain prompt and no stored GitHub credential is ever offered to the hub.
            "GIT_CONFIG_KEY_1": "credential.helper",
            "GIT_CONFIG_VALUE_1": "",
            # Flowpad's snapshots are not the person's to sign, and signing may ask for a passphrase.
            "GIT_CONFIG_KEY_2": "commit.gpgsign",
            "GIT_CONFIG_VALUE_2": "false",
        }
    )
    return env


#: Git's line for a ref a push did not update: `` ! [rejected] main -> main (fetch first)``.
_REFUSED_REF = re.compile(r"^ ! \[(?P<by>rejected|remote rejected)\].*? -> \S+ \((?P<reason>.*)\)$", re.MULTILINE)


def push_failure(detail: str) -> AssetPublishError:
    """What a failed push to the hub was, from git's own output (``detail``).

    Only a branch that moved is a conflict: git's own ``[rejected]``, or the remote finding another commit
    there than the one it was told (``... but expected ...``). A remote that refused the content is
    ``HUB_REJECTED`` with its reason, and anything else never got an answer from the hub.
    """
    data = {"detail": detail}
    refused = _REFUSED_REF.search(detail)
    if refused is None:
        lines = detail.splitlines()
        reason = next((line for line in lines if line.startswith(("error:", "fatal:"))), lines[-1])
        return AssetPublishError(
            AssetPublishCode.HUB_PUBLISH_FAILED, f"The upload to the hub failed: {reason}", data=data
        )
    if refused["by"] == "rejected" or "but expected" in refused["reason"]:
        return AssetPublishError(
            AssetPublishCode.ASSET_CONFLICT, "The project repository moved while publishing; publish again", data=data
        )
    return AssetPublishError(
        AssetPublishCode.HUB_REJECTED, f"The hub refused the project's files: {refused['reason']}", data=data
    )


def _snapshot_message(message: str, author: GitAuthor, trailer: str) -> str:
    return f"{message}\n\n{trailer}" + (f"\nFlowPad-User: {author.typeid}" if author.typeid else "")


@dataclass
class HubRepoMirror:
    root: Path
    clone_url: str
    branch: str
    token: str
    #: What pulls and pushes a folder, conflicts included: ``GitRepo.local``, the footer's own. Handed in by whoever
    #: publishes or updates a whole project, because this package knows nothing of the application.
    open_repo: Callable[[str], Awaitable[Any]] | None = None

    @property
    def repo_id(self) -> str:
        """The hub repo's id, read from its clone URL (``<hub>/…/git_repo/<id>/git``)."""
        return self.clone_url.rpartition("/git_repo/")[2].partition("/")[0]

    async def git(
        self, *args: str, check: bool = True, cwd: Path | None = None, stdin: str | None = None
    ) -> tuple[int, str]:
        if not git_usable():
            # A Mac without the Command Line Tools has a git STUB, not a missing binary: it would open Apple's
            # installer dialog instead of raising FileNotFoundError. Say the same thing the missing case says.
            raise AssetPublishError(
                AssetPublishCode.HUB_PUBLISH_FAILED,
                "Git is not installed on this machine — install it from Flowpad's setup, then try again",
            )
        try:
            proc = await asyncio.create_subprocess_exec(
                "git",
                *args,
                cwd=str(cwd or self.root),
                env=_git_env(self.token),
                stdin=None if stdin is None else asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            # A fresh machine (a new Windows install) may have no git at all; say so,
            # rather than the bare "[WinError 2] The system cannot find the file".
            raise AssetPublishError(
                AssetPublishCode.HUB_PUBLISH_FAILED,
                "Git is not installed on this machine — install it from Flowpad's setup, then try again",
            ) from exc
        out, err = await proc.communicate(None if stdin is None else stdin.encode())
        text = (out or b"").decode(errors="replace").strip()
        if check and proc.returncode != 0:
            detail = (err or b"").decode(errors="replace").strip() or text
            raise AssetPublishError(
                AssetPublishCode.HUB_PUBLISH_FAILED, f"git {args[0]} against the hub failed", data={"detail": detail}
            )
        return proc.returncode or 0, text

    async def sync(self) -> None:
        """Make the mirror an exact copy of the hub's branch (or an unborn branch when empty)."""
        if not (self.root / ".git").is_dir():
            self.root.parent.mkdir(parents=True, exist_ok=True)
            if self.root.exists():
                shutil.rmtree(self.root)
            await self.git("clone", "-q", "--no-checkout", self.clone_url, str(self.root), cwd=self.root.parent)
        else:
            await self.git("remote", "set-url", "origin", self.clone_url)
        await self.git("fetch", "-q", "--prune", "origin")
        code, _ = await self.git("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{self.branch}", check=False)
        if code == 0:
            await self.git("checkout", "-q", "-f", "-B", self.branch, f"origin/{self.branch}")
            await self.git("reset", "-q", "--hard", f"origin/{self.branch}")
        else:
            # The hub has no branch (a new repo, or one re-created after its storage was wiped):
            # start unborn. ``checkout --orphan`` refuses when the local branch still exists, which
            # would leave a stale HEAD that the next push leases against and is refused for.
            await self.git("symbolic-ref", "HEAD", f"refs/heads/{self.branch}")
            await self.git("update-ref", "-d", f"refs/heads/{self.branch}", check=False)
            await self.git("rm", "-rq", "--cached", "--ignore-unmatch", ".", check=False)
        await self.git("clean", "-qfdx")

    async def commit_of(self, ref: str) -> str | None:
        code, out = await self.git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
        return out if code == 0 and out else None

    async def tree_of(self, commit: str) -> str:
        return (await self.git("rev-parse", f"{commit}^{{tree}}"))[1]

    async def is_ancestor(self, commit: str, of: str) -> bool:
        return (await self.git("merge-base", "--is-ancestor", commit, of, check=False))[0] == 0

    async def object_at(self, commit: str, rel_path: str) -> str | None:
        code, out = await self.git("rev-parse", "--verify", "--quiet", f"{commit}:{rel_path}", check=False)
        return out if code == 0 and out else None

    async def tree_at_head(self, rel_path: str) -> str | None:
        return await self.object_at("HEAD", rel_path)

    async def commit_tree(self, tree: str, message: str, *parents: str | None) -> str:
        """A commit of ``tree`` that no branch holds yet: no work tree, no hook and no signature takes part."""
        on = [arg for parent in parents if parent for arg in ("-p", parent)]
        return (await self.git("commit-tree", tree, *on, "-m", message))[1]

    async def staged_tree(self, rel_path: str) -> str | None:
        """The object id ``rel_path`` WOULD have if the working tree were committed now."""
        await self.git("add", "-A", "--", rel_path)
        _, tree = await self.git("write-tree")
        code, out = await self.git("rev-parse", "--verify", "--quiet", f"{tree}:{rel_path}", check=False)
        return out if code == 0 and out else None

    async def discard(self, rel_path: str) -> None:
        await self.git("reset", "-q", "--", rel_path, check=False)
        await self.git("checkout", "-q", "HEAD", "--", rel_path, check=False)
        await self.git("clean", "-qfd", "--", rel_path, check=False)

    async def push(self, *args: str) -> None:
        """Push to the hub; a failure says why git's push failed (:func:`push_failure`)."""
        try:
            await self.git("push", "-q", *args)
        except AssetPublishError as exc:
            if not (detail := exc.data.get("detail")):  # git never ran: that error already says why
                raise
            logger.warning("push of %s to the hub failed: %s", self.root.name, detail)
            raise push_failure(detail) from exc

    async def commit_and_push(self, message: str, author: GitAuthor, trailer: str) -> str:
        await self.git("commit", "-q", "-m", _snapshot_message(message, author, trailer))
        await self.push("origin", f"HEAD:refs/heads/{self.branch}")
        _, head = await self.git("rev-parse", "HEAD")
        return head


def _replace(source: Path, target: Path, *, is_file: bool, ignored: set[Path] | None = None) -> None:
    """Make ``target`` hold exactly ``source`` (a file, or a folder's files), minus ``ignored``
    (absolute paths: what the project's git ignore rules keep home — :func:`_ignored_inside`;
    asked of ``source``'s own work tree when not given). A link stays a link: followed, it would publish
    whatever it points at on this computer."""
    if _is_folder(target):
        shutil.rmtree(target)
    else:
        target.unlink(missing_ok=True)
    if is_file:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target, follow_symlinks=False)
        return
    from flow_sdk.assets.transfer import ASSET_PACK_PATTERNS  # noqa: PLC0415
    from flow_sdk.utils.git_ignore import ignored_under, is_under  # noqa: PLC0415

    if ignored is None:
        ignored = ignored_under(source) - {Path(source).resolve()}
    # The cruft the project publish already drops (``__pycache__``, ``*.pyc``, …): a run on this
    # desk leaves it in the folder, and it must not make the folder differ from the hub's copy.
    base = shutil.ignore_patterns(".git", KEEP_FILE, *ASSET_PACK_PATTERNS)

    def _ignore(directory: str, names: list[str]) -> set[str]:
        skipped = set(base(directory, names))
        skipped |= {n for n in names if is_under(Path(directory) / n, ignored)}
        return skipped

    shutil.copytree(source, target, symlinks=True, ignore=_ignore)


def _git_view(mirror: "HubRepoMirror", folder: Path) -> list[str]:
    """How to ask git about ``folder``: its own repository when it is a checkout, else the
    mirror's git directory over it — git then applies the folder's nested ignore rules
    without the user's folder ever being initialized."""
    if (folder / ".git").exists():
        return ["-C", str(folder)]
    return ["--git-dir", str(mirror.root / ".git"), "--work-tree", str(folder)]


async def _ignored_inside(mirror: "HubRepoMirror", project: Path, rel: str) -> set[Path]:
    """What the project's ignore rules keep out of the asset at ``rel``; a whole ignored
    folder is one entry. Asked with :func:`_git_view`, so a project folder that is NOT a
    checkout keeps its ignored trees (an agent webapp's ``node_modules``) home too — they
    used to be copied file by file into the mirror. The asset itself being ignored is the
    person's explicit publish: only what is ignored INSIDE it stays home."""
    code, listed = await mirror.git(
        *_git_view(mirror, project),
        "ls-files",
        "-z",
        "--others",
        "--ignored",
        "--exclude-standard",
        "--directory",
        "--",
        rel,
        cwd=project,
        check=False,
    )
    if code != 0:
        # Git cannot say (a broken ``.git``): copy the folder whole, as before ignore rules applied here.
        return set()
    asset = (project / rel).resolve()
    return {(project / entry.rstrip("/")).resolve() for entry in listed.split("\0") if entry} - {asset}


def _put_file(source: Path, target: Path) -> None:
    """Write one file over ``target`` in a single rename: it is never missing, never half written. A link stays a
    link: following it would copy whatever it points at on this computer into the project."""
    import tempfile  # noqa: PLC0415

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    os.close(fd)
    try:
        if source.is_symlink():
            os.unlink(tmp)
            os.symlink(os.readlink(source), tmp)
        else:
            shutil.copy2(source, tmp)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _update_in_place(source: Path, target: Path, *, is_file: bool) -> None:
    """Bring ``source`` (the hub's version) into the person's own ``target`` folder.

    Unlike :func:`_replace` this never removes ``target`` first: each file is written
    to a temp sibling and renamed over the old one, so the asset is never missing on
    disk (a watcher or the indexer would read a gap as a delete), and a file git
    ignores here — a local secret, a build output — is left alone, as git leaves it.
    """
    if is_file:
        _put_file(source, target)
        return
    from flow_sdk.utils.git_ignore import ignored_under, is_under  # noqa: PLC0415

    skip = {".git", KEEP_FILE}
    incoming = {
        p.relative_to(source)
        for p in source.rglob("*")
        if (p.is_file() or p.is_symlink()) and not (set(p.relative_to(source).parts) & skip)
    }
    for rel in sorted(incoming):
        for folder in list(rel.parents)[:-1]:  # a link here, a folder on the hub: written through, it leaves the asset
            if (target / folder).is_symlink():
                (target / folder).unlink()
        _put_file(source / rel, target / rel)
    if not target.exists():
        return
    kept = ignored_under(target)
    for p in sorted(target.rglob("*"), reverse=True):
        rel = p.relative_to(target)
        if set(rel.parts) & skip or is_under(p, kept):
            continue
        if (p.is_file() or p.is_symlink()) and rel not in incoming:
            p.unlink()
        elif p.is_dir() and not p.is_symlink() and not any(p.iterdir()):
            p.rmdir()


@dataclass(frozen=True)
class HubRepoSync:
    """What a publish did: the asset's new version and whether the hub's edits were pulled back."""

    head_commit: str | None
    tree: str
    pushed: bool
    pulled_back: bool


async def sync_asset_with_hub(
    *,
    mirror: HubRepoMirror,
    asset_root: Path,
    rel_path: str,
    is_file: bool,
    last_tree: str | None,
    author: GitAuthor,
    asset_typeid: str,
    on_conflict: OnConflict = OnConflict.UNDO,
) -> HubRepoSync:
    """Reconcile one asset between the project folder and the hub repo (see module docstring). ``on_conflict`` is the
    person's answer after an ``ASSET_CONFLICT``: whose version of those lines stays."""
    rel = PurePosixPath(rel_path).as_posix()
    target = mirror.root.joinpath(*PurePosixPath(rel).parts)
    async with _lock(mirror.root):
        await mirror.sync()
        if not target.parent.resolve().is_relative_to(mirror.root.resolve()):
            raise AssetPublishError(AssetPublishCode.HUB_REJECTED, f"A folder on the way to {rel} is a link on the hub")
        upstream = await mirror.tree_at_head(rel)
        project = asset_root.parents[len(PurePosixPath(rel).parts) - 1]
        base = await _held_base(mirror, project)
        # The versions this folder held: when it was last published alone, and in the project's last publish.
        in_project = await mirror.object_at(base, rel) if base else None
        seen = {last_tree, in_project}
        ignored = set() if is_file else await _ignored_inside(mirror, project, rel)
        await asyncio.to_thread(_replace, asset_root, target, is_file=is_file, ignored=ignored)
        local = await mirror.staged_tree(rel)
        if local is None:
            raise AssetPublishError(AssetPublishCode.NOT_GIT_BACKED, "The asset has no content to publish")

        message, trailer = f"Publish FlowPad asset {asset_typeid}", f"FlowPad-Asset: {asset_typeid}"
        hub_changed = upstream is not None and upstream not in seen
        if hub_changed and local != upstream:
            theirs = head = await mirror.commit_of("HEAD")
            if local in seen:  # only the hub changed it: bring the hub's version home, nothing to push
                await mirror.discard(rel)
            else:
                tree = await _merge_asset(mirror, rel, in_project or last_tree, head, on_conflict)
                if tree != await mirror.tree_of(head):
                    head = await mirror.commit_tree(tree, _snapshot_message(message, author, trailer), head)
                    await mirror.push("origin", f"{head}:refs/heads/{mirror.branch}")
                await mirror.git("reset", "-q", "--hard", head)
            await asyncio.to_thread(_update_in_place, target, asset_root, is_file=is_file)
            if not (project / ".git").exists():  # in a checkout it is no commit yet, and may still be thrown away
                await _hold_asset(mirror, base, rel, head)
            tree = await mirror.object_at(head, rel)
            return HubRepoSync(head_commit=head, tree=tree, pushed=head != theirs, pulled_back=tree != local)

        head = None
        if pushed := local != upstream:
            head = await mirror.commit_and_push(message, author, trailer)
        head = head or await mirror.commit_of("HEAD")
        await _hold_asset(mirror, base, rel, head)
        return HubRepoSync(head_commit=head, tree=local, pushed=pushed, pulled_back=False)


def _fingerprint(path: Path) -> tuple[int, int] | None:
    """Tells a file saved since from one left alone; None where there is no file."""
    try:
        stat = path.lstat()
    except OSError:
        return None
    return None if S_ISDIR(stat.st_mode) else (stat.st_mtime_ns, stat.st_size)


def _is_folder(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def _replace_tree(checkout: Path, files: list[str], mirror_root: Path) -> dict[str, tuple[int, int] | None]:
    """Make the mirror's working tree hold exactly ``files`` of ``checkout``; answers each one's fingerprint as
    it was read, so a file saved here since is not written over (:func:`_write_home`)."""
    read: dict[str, tuple[int, int] | None] = {}
    for entry in mirror_root.iterdir():
        if entry.name == ".git":
            continue
        shutil.rmtree(entry) if entry.is_dir() and not entry.is_symlink() else entry.unlink()
    for rel in files:
        source = checkout / rel
        # A path git lists but the folder no longer holds (deleted, not yet committed) is not published.
        if not source.is_file() and not source.is_symlink():
            continue
        target = mirror_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        read[rel] = _fingerprint(source)
        shutil.copy2(source, target, follow_symlinks=False)
    return read


def _write_home(mirror_root: Path, checkout: Path, paths: list[str], read: dict) -> bool:
    """Make ``paths`` of the project folder what the mirror holds. All or nothing: False when one of them was saved
    here since it was read, lies behind a link out of the folder, or is a folder here that keeps other files. The next
    publish or update merges again."""
    root = checkout.resolve()
    gone = {rel for rel in paths if not os.path.lexists(mirror_root / rel) or _is_folder(mirror_root / rel)}
    leaving = {checkout / rel for rel in gone}

    def _in_the_way(rel: str) -> bool:
        target = checkout / rel
        if _fingerprint(target) != read.get(rel):
            return True
        if rel in gone:
            return False
        if _is_folder(target) and any(p not in leaving and not _is_folder(p) for p in target.rglob("*")):
            return True
        links = [checkout / folder for folder in PurePosixPath(rel).parents if (checkout / folder).is_symlink()]
        return any(link not in leaving and not link.resolve().is_relative_to(root) for link in links)

    for rel in paths:
        if _in_the_way(rel):
            logger.warning("%s: %s changed while the hub's version was coming in, left as it is", checkout, rel)
            return False
    for rel in gone:  # first: a file may take the place of a folder, or a folder that of a file
        target = checkout / rel
        if not _is_folder(target):
            target.unlink(missing_ok=True)
        for folder in target.parents:
            if folder == checkout or not folder.is_dir() or any(folder.iterdir()):
                break
            folder.rmdir()
    for rel in paths:
        if rel in gone:
            continue
        target = checkout / rel
        if _is_folder(target):  # only empty folders are left in it
            shutil.rmtree(target)
        _put_file(mirror_root / rel, target)
    return True


def _project_file_is_publishable(rel: str) -> bool:
    """Keep portable identity capsules, but never private runtime files or environment secrets."""
    from flow_sdk.assets.transfer import is_pack_cruft  # noqa: PLC0415
    from flow_sdk.schema.data_spec.io.identity import IDENTITY  # noqa: PLC0415

    parts = PurePosixPath(rel).parts
    if is_pack_cruft(rel) or any(part == ".env" or part.startswith(".env.") for part in parts):
        return False
    return ".flow" not in parts or parts[parts.index(".flow") :] == (".flow", "capsules", f"{IDENTITY}.json")


@dataclass(frozen=True)
class GitSourceState:
    """Where a project checkout stands against the git history a deploy runs.

    ``uncommitted``: changed or new paths git would track (a publishable one —
    ``.env`` and ``.flow`` runtime files never travel, so they never block).
    ``unpushed``: commits on HEAD that no remote-tracking branch holds; ``None``
    when the checkout has no remote (then the hub repo IS its remote).
    """

    head: str
    uncommitted: list[str]
    unpushed: int | None

    @property
    def remote(self) -> bool:
        return self.unpushed is not None

    def refusal(self) -> AssetPublishError | None:
        """Why this checkout cannot be deployed as it is, said as what to do — or ``None``."""
        if self.uncommitted:
            n = len(self.uncommitted)
            then = "commit and push, then deploy" if self.remote else "commit, then deploy"
            return AssetPublishError(
                AssetPublishCode.NOT_COMMITTED,
                f"{n} change{'s' if n != 1 else ''} not committed — {then}",
                data={"uncommitted": self.uncommitted[:20], "count": n},
            )
        if self.unpushed:
            n = self.unpushed
            return AssetPublishError(
                AssetPublishCode.NOT_PUSHED,
                f"{n} commit{'s' if n != 1 else ''} not pushed — push, then deploy",
                data={"count": n},
            )
        return None


def paths_to_commit(checkout: Path) -> list[str]:
    """Every changed and new path of ``checkout`` that may travel (``_project_file_is_publishable``), one by one
    (blocking git): a new folder's files are named, so an ``.env`` inside it stays out, and a rename is its two
    paths. A folder is named (``x/``) only when it is a git repository of its own."""
    from flow_sdk.utils.git import _run_git  # noqa: PLC0415

    # ``-z``: paths verbatim.
    flags = ("--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    listed = _run_git(["git", "status", *flags], str(checkout))
    entries = (listed.stdout if listed.returncode == 0 else "").split("\0")
    return [entry[3:] for entry in entries if entry and _project_file_is_publishable(entry[3:].rstrip("/"))]


def committable_paths(checkout: Path) -> list[str]:
    """:func:`paths_to_commit`, refusing a repository inside the project: committed, it would be a link to one nobody
    else has, an empty folder everywhere else."""
    paths = paths_to_commit(checkout)
    if nested := [path for path in paths if path.endswith("/")]:
        raise AssetPublishError(
            AssetPublishCode.NOT_COMMITTED,
            f"{', '.join(nested)} has a git repository of its own, so its files cannot be committed here — "
            "add it to .gitignore or remove its .git folder, then deploy",
        )
    return paths


def git_source_state(checkout: Path, *, remote: str | None = None) -> GitSourceState | None:
    """The checkout's state (blocking git; call off the loop), or ``None`` when ``checkout``
    is not the root of a git checkout with a commit — then the folder's files are copied.
    ``unpushed`` counts commits no remote holds, or only ``remote`` when it is named."""
    from flow_sdk.utils.git import _sync  # noqa: PLC0415

    if not (checkout / ".git").exists():
        return None
    root = str(checkout)
    head = _sync(root, "rev-parse", "--verify", "--quiet", "HEAD")
    if not head:
        return None
    # The very list a commit takes: counted any other way, a folder holding only an ``.env`` blocks for good.
    uncommitted = paths_to_commit(checkout)
    unpushed = None
    if _sync(root, "remote"):
        held = f"--remotes={remote}" if remote else "--remotes"
        unpushed = int(_sync(root, "rev-list", "--count", "HEAD", "--not", held) or 0)
    return GitSourceState(head=head, uncommitted=uncommitted, unpushed=unpushed)


def commits_since(checkout: Path, revision: str | None) -> int | None:
    """Commits on ``checkout``'s HEAD that ``revision`` lacks (blocking git); ``None`` when it does not know ``revision``."""
    from flow_sdk.utils.git import _sync  # noqa: PLC0415

    count = _sync(str(checkout), "rev-list", "--count", f"{revision}..HEAD") if revision else ""
    return int(count) if count.isdigit() else None


def github_deploy_source(checkout: Path) -> dict | None:
    """What a deploy of ``checkout`` runs straight from: its GitHub ``origin`` at HEAD, as the git
    origin the hub's deploy takes as ``source`` (blocking git; call off the loop).

    ``None`` when the checkout has no GitHub ``origin`` -- then the files travel through the
    project's hub repo. A GitHub checkout whose work is not all on ``origin`` raises the
    refusal that says what to do: the machine runs a commit GitHub holds, never a working tree.
    """
    from flow_sdk.fs_store.origin.git_origin import GitOrigin  # noqa: PLC0415
    from flow_sdk.utils.git import git_remote_url  # noqa: PLC0415

    # Origin first: a checkout without a GitHub origin pays for no status scan here.
    url = git_remote_url(str(checkout)) if (checkout / ".git").exists() else None
    origin = GitOrigin.from_url(url) if url else None
    if origin is None or origin.provider != "github":
        return None
    # Pushed means on ``origin``: a commit only on some other remote is not on GitHub.
    state = git_source_state(checkout, remote="origin")
    if state is None:
        return None
    if (refusal := state.refusal()) is not None:
        raise refusal
    return origin.model_copy(update={"head_commit": state.head}).model_dump(mode="json")


#: The trailers a Flowpad snapshot commit carries — commits a git-native publish may replace.
_SNAPSHOT_TRAILERS = ("FlowPad-Project:", "FlowPad-Asset:")
#: Who published it.
_SNAPSHOT_USER = re.compile(r"^FlowPad-User: (\S+)$", re.MULTILINE)

#: In a mirror: the hub commit whose files the project folder on this computer already holds (its last publish or
#: update). What the hub has beyond it someone else published; what the folder has beyond it was changed here.
_HELD = "refs/flowpad/held"

#: In a mirror: the commit that last brought other people's work into a git checkout here. A branch without it (from
#: before) did not remove that work.
_OTHERS = "refs/flowpad/others"

#: In a mirror's git config: the branch of the checkout that was published last, the one that follows the hub.
_BRANCH = "flowpad.branch"

_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


@dataclass(frozen=True)
class HubProjectSync:
    """What a project publish or update did: the hub's head commit, the project paths other people published
    that were written into the folder here, and those left as they are until the person chooses whose version of
    the same lines stays."""

    head_commit: str
    came_home: list[str]
    waiting: list[str] = field(default_factory=list)


def is_hub_checkout(checkout: Path, repo_id: str) -> bool:
    """``checkout`` was cloned from this very hub repo (a member's copy of a shared project), whatever host the
    hub was reached at then."""
    from flow_sdk.utils.git import git_remote_url  # noqa: PLC0415

    return (checkout / ".git").exists() and git_remote_url(str(checkout)).endswith(f"/git_repo/{repo_id}/git")


async def _as_flowpad(mirror: HubRepoMirror, folder: Path) -> None:
    """In a repository Flowpad made, a commit carries Flowpad's identity, like every snapshot, never the person's."""
    identity = (("user.name", SNAPSHOT_AUTHOR.name), ("user.email", SNAPSHOT_AUTHOR.email))
    for key, value in (*identity, ("commit.gpgsign", "false")):
        await mirror.git("config", key, value, cwd=folder)


def _refused(result: Any) -> AssetPublishError | None:
    """Why a pull did not bring in what other people published, or a push did not publish; None when it did."""
    if result.ok:
        return None
    if result.kind != "conflict":
        return push_failure(result.message)
    files = result.conflicted
    shown = ", ".join(files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")
    return AssetPublishError(
        AssetPublishCode.ASSET_CONFLICT,
        f"Someone else published a change to the same lines you changed: {shown}",
        data={"files": files},
    )


async def _paths_between(mirror: HubRepoMirror, old: str, new: str) -> list[str]:
    _, listed = await mirror.git("diff-tree", "-r", "-z", "--name-only", "--no-renames", old, new)
    return [rel for rel in listed.split("\0") if rel]


async def _base(mirror: HubRepoMirror, head: str | None, upstream: str | None) -> str | None:
    """The hub version the files here started from: what the hub has beyond it other people published, what the files
    have beyond it was changed here. None when they started from none. ``head``: the git checkout's commit, None for a
    folder that is no checkout.

    Never git's own merge base alone: a commit published from here and then amended, or left for another branch,
    would read as somebody else's and come back."""
    if upstream is None:
        return None
    held = await mirror.commit_of(_HELD)
    if held and (await mirror.git("merge-base", held, upstream, check=False))[0] != 0:
        held = await _still_there(mirror, held, upstream)
    if head is None:
        return held
    related, shared = await mirror.git("merge-base", head, upstream, check=False)
    if related != 0:
        return held  # a git history that began from the files held here
    if held is None:  # nothing was published from here yet: what they share may be other people's
        await mirror.git("update-ref", _OTHERS, shared)
        return shared
    others = await mirror.commit_of(_OTHERS)
    if others and not await mirror.is_ancestor(others, head):
        return shared
    return held if await mirror.is_ancestor(shared, held) else shared


async def _still_there(mirror: HubRepoMirror, held: str, upstream: str) -> str:
    """``held`` without the files ``upstream`` lacks, where the hub's history was made anew (its first commit amended,
    its storage wiped): nobody is known to have removed those, so they stay."""
    _, gone = await mirror.git(
        "diff-tree", "-r", "-z", "--name-only", "--no-renames", "--diff-filter=D", held, upstream
    )
    await mirror.git("read-tree", held)
    await mirror.git("update-index", "-z", "--force-remove", "--stdin", stdin=gone)
    _, tree = await mirror.git("write-tree")
    await mirror.git("read-tree", upstream)
    return await mirror.commit_tree(tree, "What the hub still has\n\nFlowPad-Project: made anew", held)


async def _held_since_clone(mirror: HubRepoMirror, checkout: Path) -> None:
    """A member's checkout held the hub's version, all of it other people's, from its clone on."""
    if await mirror.commit_of(_HELD) is None:
        cloned = f"+refs/remotes/origin/{mirror.branch}"
        refs = (f"{cloned}:{ref}" for ref in (_HELD, _OTHERS))
        await mirror.git("fetch", "-q", str(checkout.resolve()), *refs, check=False)


async def _held_base(mirror: HubRepoMirror, folder: Path) -> str | None:
    """:func:`_base` of a project folder as it is now."""
    head = None
    if (folder / ".git").exists():
        _, head = await mirror.git("rev-parse", "--verify", "--quiet", "HEAD", cwd=folder, check=False)
        if head:
            await mirror.git("fetch", "-q", str(folder.resolve()), head)
    return await _base(mirror, head or None, await mirror.commit_of("HEAD"))


async def _hold_asset(mirror: HubRepoMirror, base: str | None, rel: str, head: str) -> None:
    """Record that the folder holds the hub's version of the asset at ``rel``, which is in the mirror's work tree, beside
    the ``base`` it held: else the project's next publish reads this one as somebody else's."""
    await mirror.git("read-tree", base or "--empty")
    await mirror.git("add", "-A", "-f", "--", rel)
    _, tree = await mirror.git("write-tree")
    if tree != await mirror.tree_of(head):
        head = await mirror.commit_tree(tree, f"What the folder holds\n\nFlowPad-Asset: {rel}", base or head)
    await mirror.git("update-ref", _HELD, head)


async def _folder_tree(mirror: HubRepoMirror, checkout: Path, base: str | None) -> tuple[str, dict]:
    """The files a folder would publish, as a git tree in the mirror, and what was read for it. A file that never
    travels from a folder (``.env.example``) and is in ``base`` stays as it is there: its absence is no removal."""
    _, listed = await mirror.git(
        *_git_view(mirror, checkout), "ls-files", "-z", "--cached", "--others", "--exclude-standard", cwd=checkout
    )
    files = [rel for rel in listed.split("\0") if rel and _project_file_is_publishable(rel)]
    read = await asyncio.to_thread(_replace_tree, checkout, files, mirror.root)
    await mirror.git("add", "-A", "-f")
    _, there = await mirror.git("ls-tree", "-r", "-z", base) if base else (0, "")
    kept = [entry for entry in there.split("\0") if entry and not _project_file_is_publishable(entry.split("\t", 1)[1])]
    if kept:
        await mirror.git("update-index", "-z", "--index-info", stdin="\0".join(kept) + "\0")
    return (await mirror.git("write-tree"))[1], read


async def _merge(mirror: HubRepoMirror, ours: str, upstream: str, base: str | None, on_conflict: OnConflict) -> str:
    """The tree of ``ours`` with what the hub's ``upstream`` has beyond ``base`` merged in; the mirror's work tree is
    left holding it. In the mirror, so no hook, signature or half-done merge ever reaches the person's folder."""
    start = await mirror.tree_of(base) if base else _EMPTY_TREE
    theirs = await mirror.tree_of(upstream)
    if theirs in (start, ours) or ours == start:
        tree = theirs if ours == start else ours
        await mirror.git("read-tree", "--reset", "-u", tree)
        return tree
    began = await mirror.commit_tree(start, "The version both started from")
    await mirror.git("reset", "-q", "--hard", await mirror.commit_tree(ours, "What is here", began))
    await _as_flowpad(mirror, mirror.root)
    others = await mirror.commit_tree(theirs, "What others published", began)
    merged = await (await mirror.open_repo(str(mirror.root))).pull(commit=others, on_conflict=on_conflict)
    if refused := _refused(merged):
        await mirror.git("reset", "-q", "--hard", upstream)
        raise refused
    return await mirror.tree_of("HEAD")


async def _merge_asset(
    mirror: HubRepoMirror, rel: str, started: str | None, upstream: str, on_conflict: OnConflict
) -> str:
    """:func:`_merge` for the one asset at ``rel``, staged in the mirror as it is here: the hub's ``upstream`` with what
    was changed here since ``started``, the version of the asset both began from."""
    _, ours = await mirror.git("write-tree")
    await mirror.git("rm", "-r", "-q", "--cached", "--", rel)
    _, kind = await mirror.git("cat-file", "-t", started, check=False) if started else (0, "")
    if kind == "tree":
        await mirror.git("read-tree", f"--prefix={rel}/", started)
    elif kind == "blob":
        await mirror.git("update-index", "--add", "--cacheinfo", "100644", started, rel)
    _, start = await mirror.git("write-tree")
    try:
        return await _merge(mirror, ours, upstream, start, on_conflict)
    except AssetPublishError as exc:
        exc.data["rel_path"] = rel  # the choice is about this asset alone
        raise


async def _folder_holds(
    mirror: HubRepoMirror, checkout: Path, ours: str, tree: str, read: dict, head: str
) -> list[str]:
    """Write into the folder what ``tree``, in the mirror's work tree, has beyond ``ours``, and record that the folder
    holds the hub's ``head``. Answers the written paths."""
    paths = [
        rel
        for rel in await _paths_between(mirror, ours, tree)
        if _project_file_is_publishable(rel) or not os.path.lexists(checkout / rel)  # this computer's own ``.env``
    ]
    if not await asyncio.to_thread(_write_home, mirror.root, checkout, paths, read):
        return []
    await mirror.git("update-ref", _HELD, head)
    return paths


async def _publish_folder(
    mirror: HubRepoMirror, checkout: Path, message: str, on_conflict: OnConflict
) -> HubProjectSync:
    """Publish a folder that is no git checkout: a snapshot of it, with what the others published merged in."""
    upstream = head = await mirror.commit_of("HEAD")
    base = await _base(mirror, None, upstream)
    ours, read = await _folder_tree(mirror, checkout, base)
    tree = await _merge(mirror, ours, upstream, base, on_conflict) if upstream else ours
    if upstream is None or tree != await mirror.tree_of(upstream):
        head = await mirror.commit_tree(tree, message, upstream)
        await mirror.push("origin", f"{head}:refs/heads/{mirror.branch}")
    await mirror.git("reset", "-q", "--hard", head)
    if tree != ours:  # until the others' part is written here too
        await mirror.git("update-ref", _HELD, await mirror.commit_tree(ours, message, head))
    return HubProjectSync(head, await _folder_holds(mirror, checkout, ours, tree, read, head))


async def _publish_member(
    mirror: HubRepoMirror, checkout: Path, author: GitAuthor, message: str, on_conflict: OnConflict
) -> HubProjectSync:
    """Publish a member's checkout of the hub repo, whatever branch it is on: what they changed is committed first."""
    await _as_flowpad(mirror, checkout)
    repo = await mirror.open_repo(str(checkout))
    if (await repo.get_status()).conflict:
        raise AssetPublishError(
            AssetPublishCode.NOT_COMMITTED, "An earlier update of this project is still waiting to be merged"
        )
    await mirror.git("remote", "set-url", "origin", mirror.clone_url, cwd=checkout)
    await _held_since_clone(mirror, checkout)
    if paths := await asyncio.to_thread(committable_paths, checkout):
        committed = await repo.commit(paths, message)
        if not committed.ok:
            raise AssetPublishError(
                AssetPublishCode.NOT_COMMITTED, f"Could not commit your changes: {committed.message}"
            )
    _, head = await mirror.git("rev-parse", "HEAD", cwd=checkout)
    synced = await _publish_history(mirror, checkout, head, author, message, on_conflict)
    await _fetch_into(mirror, checkout, f"refs/remotes/origin/{mirror.branch}")
    return synced


async def _fetch_into(mirror: HubRepoMirror, checkout: Path, ref: str = "") -> None:
    """Give a git checkout the hub's commits, from the mirror that was just synced; ``ref`` is where it names them."""
    source = f"+refs/heads/{mirror.branch}" + (f":{ref}" if ref else "")
    await mirror.git("fetch", "-q", str(mirror.root.resolve()), source, cwd=checkout)


async def _commits_beyond(mirror: HubRepoMirror, commit: str, head: str, *, snapshots: bool = False) -> list[str]:
    """What the commits of ``commit`` that ``head`` lacks say: Flowpad's own ``snapshots``, or a person's commits."""
    _, listed = await mirror.git("log", "--format=%H%n%B%x00", commit, "--not", head)
    said = [entry for entry in listed.split("\0") if entry.strip()]
    return [entry for entry in said if any(trailer in entry for trailer in _SNAPSHOT_TRAILERS) is snapshots]


async def _publish_history(
    mirror: HubRepoMirror, checkout: Path, head: str, author: GitAuthor, message: str, on_conflict: OnConflict
) -> HubProjectSync:
    """Make the hub branch the checkout's ``head`` — the person's own commits, not a copy.

    The mirror fetches it from the checkout (a local fetch) and pushes it. What other people published since is one
    commit on top, which the checkout moves forward to. A hub branch with nothing of theirs is replaced.
    """
    await mirror.git("fetch", "-q", str(checkout.resolve()), head)
    upstream, published, lease = await mirror.commit_of("HEAD"), head, []
    base = await _base(mirror, head, upstream)
    if upstream and not await mirror.is_ancestor(upstream, head):
        published = await _join(mirror, head, upstream, base, author, message, on_conflict)
        if not await mirror.is_ancestor(upstream, published):
            lease = [f"--force-with-lease=refs/heads/{mirror.branch}:{upstream}"]
    if published != upstream:
        await mirror.push(*lease, "origin", f"{published}:refs/heads/{mirror.branch}")
    await mirror.git("reset", "-q", "--hard", published)
    await mirror.git("update-ref", _HELD, head)
    if branch := await _branch_of(mirror, checkout):
        await mirror.git("config", _BRANCH, branch)
    if published == head:
        return HubProjectSync(head, [])
    await _fetch_into(mirror, checkout)
    return HubProjectSync(published, await _move_checkout(mirror, checkout, head, published, *_FORWARD) or [])


async def _join(
    mirror: HubRepoMirror,
    head: str,
    upstream: str,
    base: str | None,
    author: GitAuthor,
    message: str,
    on_conflict: OnConflict,
) -> str:
    """The commit to publish where the hub has commits ``head`` lacks: ``head`` with what other people published since
    ``base`` merged in, or ``head`` itself when none of it is theirs."""
    if base is None:  # the first publish of a history that shares nothing with the hub's
        if foreign := await _commits_beyond(mirror, upstream, head):
            raise AssetPublishError(
                AssetPublishCode.ASSET_CONFLICT,
                f"The project's hub repository has {len(foreign)} commit(s) that are not in your git history",
            )
        snapshots = await _commits_beyond(mirror, upstream, head, snapshots=True)
        if {user for said in snapshots for user in _SNAPSHOT_USER.findall(said)} <= {author.typeid}:
            return head
    ours = await mirror.tree_of(head)
    tree = await _merge(mirror, ours, upstream, base, on_conflict)
    # Commits published from here that HEAD left out (amended, or another branch) stay out of its history too.
    left_out = base is not None and bool(await _commits_beyond(mirror, base, head))
    if tree == ours and (left_out or on_conflict is not OnConflict.MINE):
        return head
    return await mirror.commit_tree(tree, message, head, None if left_out else upstream)


async def _branch_of(mirror: HubRepoMirror, checkout: Path) -> str | None:
    """The branch a git checkout is on; None on a detached HEAD."""
    return (await mirror.git("symbolic-ref", "--short", "--quiet", "HEAD", cwd=checkout, check=False))[1] or None


#: The two ways a checkout goes to a commit of the hub. Git refuses both, and nothing moves, when a file changed here
#: would be written over.
_FORWARD = ("merge", "-q", "--ff-only")
_REPLACE = ("reset", "-q", "--keep")


async def _move_checkout(mirror: HubRepoMirror, checkout: Path, head: str, to: str, *how: str) -> list[str] | None:
    """Bring a git checkout from ``head`` to the hub's commit ``to``, already fetched there. Answers the paths that
    changed, or None when git refused."""
    if (await mirror.git(*how, to, cwd=checkout, check=False))[0] != 0:
        logger.info("%s: not moved to the hub's %s, left as it is", checkout, to[:8])
        return None
    for ref in (_HELD, _OTHERS):
        await mirror.git("update-ref", ref, to)
    return await _paths_between(mirror, head, to)


async def sync_project_with_hub(
    *,
    mirror: HubRepoMirror,
    checkout: Path,
    author: GitAuthor,
    project_typeid: str,
    on_conflict: OnConflict = OnConflict.UNDO,
) -> HubProjectSync:
    """Make the hub repo hold the project, with what other people published to it since kept and brought here.

    A git checkout is the single source of truth: its HEAD — the person's own commits — is
    pushed (:func:`_publish_history`), so a deploy runs exactly a commit the person made, and a
    checkout with a remote of its own runs one that remote holds. Uncommitted changes, or
    commits not on that remote, refuse the publish with what to do (:meth:`GitSourceState.refusal`)
    rather than silently shipping a working tree no commit describes. A member's checkout of this very
    hub repo is the exception: publishing commits their changes.

    A folder that is NOT a git checkout is copied: what git would track there — never an
    ignored file — goes as one snapshot commit on top of the hub's branch.

    ``on_conflict`` is the person's answer after an ``ASSET_CONFLICT``: whose version of those lines stays.
    """
    trailer = f"FlowPad-Project: {project_typeid}"
    message = _snapshot_message(f"Publish FlowPad project {project_typeid}", author, trailer)
    state = await asyncio.to_thread(git_source_state, checkout)
    member = state is not None and await asyncio.to_thread(is_hub_checkout, checkout, mirror.repo_id)
    if state is not None and not member and (refusal := state.refusal()) is not None:
        raise refusal
    async with _lock(mirror.root):
        await mirror.sync()
        if member:
            return await _publish_member(mirror, checkout, author, message, on_conflict)
        if state is None:
            return await _publish_folder(mirror, checkout, message, on_conflict)
        return await _publish_history(mirror, checkout, state.head, author, message, on_conflict)


async def update_folder_from_hub(*, mirror: HubRepoMirror, checkout: Path) -> HubProjectSync | None:
    """Bring into the project folder what other people published, and publish nothing. None when there is nothing
    new. A change made here always stays: when it is of the same lines, the folder is left as it is and those files
    are ``waiting`` for the person to choose."""
    async with _lock(mirror.root):
        await mirror.sync()
        upstream = await mirror.commit_of("HEAD")
        if upstream is None:
            return None
        state = await asyncio.to_thread(git_source_state, checkout)
        if state is not None:
            return await _update_checkout(mirror, checkout, state, upstream)
        base = await _base(mirror, None, upstream)
        if base in (None, upstream):  # never published from here, or nothing new
            return None
        return await _merge_in_mirror(mirror, checkout, base, upstream, bring_home=True)


async def _merge_in_mirror(
    mirror: HubRepoMirror, checkout: Path, base: str, upstream: str, *, bring_home: bool
) -> HubProjectSync | None:
    """Merge the hub's version with what a folder has beyond ``base``, in the mirror: the folder is written only by
    ``bring_home``, and only when both fit together. None when nothing came and nothing waits."""
    ours, read = await _folder_tree(mirror, checkout, base)
    came_home, waiting = [], []
    try:
        tree = await _merge(mirror, ours, upstream, base, OnConflict.UNDO)
        if bring_home:
            came_home = await _folder_holds(mirror, checkout, ours, tree, read, upstream)
    except AssetPublishError as exc:
        if not (waiting := exc.data.get("files")):
            raise
    await mirror.git("reset", "-q", "--hard", upstream)
    return HubProjectSync(upstream, came_home, waiting) if came_home or waiting else None


async def _update_checkout(
    mirror: HubRepoMirror, checkout: Path, state: GitSourceState, upstream: str
) -> HubProjectSync | None:
    """``update_folder_from_hub`` for a git checkout: the branch that is published moves forward, or stays where it is;
    any other, and a detached HEAD, is the person's own. A member's follows the hub's branch even where that was
    replaced, and commits of their own wait for their publish: only lines both changed are said before it."""
    member = await asyncio.to_thread(is_hub_checkout, checkout, mirror.repo_id)
    tracking = f"refs/remotes/origin/{mirror.branch}"
    if member:
        await _held_since_clone(mirror, checkout)
    await _fetch_into(mirror, checkout, tracking if member else "")
    _, follows = await mirror.git("config", "--get", _BRANCH, check=False)
    if state.head == upstream or await _branch_of(mirror, checkout) != (follows or mirror.branch):
        return None
    await mirror.git("fetch", "-q", str(checkout.resolve()), state.head)
    if await mirror.is_ancestor(upstream, state.head):
        return None
    held, moved = await mirror.commit_of(_HELD), None
    if await mirror.is_ancestor(state.head, upstream):
        if held is None or not await _commits_beyond(mirror, held, state.head):  # else taken back here: not undone
            moved = await _move_checkout(mirror, checkout, state.head, upstream, *_FORWARD)
    elif member:
        _, was_the_hubs = await mirror.git("merge-base", "--fork-point", tracking, "HEAD", cwd=checkout, check=False)
        if was_the_hubs == state.head:
            moved = await _move_checkout(mirror, checkout, state.head, upstream, *_REPLACE)
    if moved is not None:
        return HubProjectSync(upstream, moved)
    base = await _base(mirror, state.head, upstream)
    return await _merge_in_mirror(mirror, checkout, base, upstream, bring_home=False) if base else None


@dataclass
class HubRepoCheckout(HubRepoMirror):
    """A WORKING checkout of a hub-hosted repo — a shared project on a recipient.

    Unlike the mirror (a cache nothing else writes, so it hard-resets and cleans),
    this folder is the user's: it is cloned once, later only brought forward, and
    a change made in it is never overwritten. A pull that cannot fast-forward (local work)
    is left alone — the project still opens on what is there.
    """

    async def checkout(self) -> None:
        if not (self.root / ".git").is_dir():
            if self.root.exists() and any(self.root.iterdir()):
                raise RuntimeError(f"{self.root} is not empty and not a checkout of this repository")
            self.root.parent.mkdir(parents=True, exist_ok=True)
            await self.git("clone", "-q", "--branch", self.branch, self.clone_url, str(self.root), cwd=self.root.parent)
            from flow_sdk.utils.git_ignore import protect_env_local  # noqa: PLC0415

            await asyncio.to_thread(protect_env_local, self.root)
            return
        await self.git("remote", "set-url", "origin", self.clone_url)
        if await _branch_of(self, self.root) != self.branch:  # the person's own branch, or a commit they are looking at
            return
        code, out = await self.git("pull", "-q", "--ff-only", "origin", self.branch, check=False)
        if code != 0:
            logger.warning("hub checkout %s: no fast-forward from the hub, keeping local state: %s", self.root, out)
