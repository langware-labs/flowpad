"""Path normalization for asset_ref storage and folder-prefix queries.

`canonical_posix_path` is the single rule the entity DB uses to canonicalize
asset paths so that the lex-range trick used by `Entity.assets_by_path`
matches stored values across macOS, Linux, and Windows on the same host.
"""

from __future__ import annotations

import functools
import logging
import ntpath
import os
import platform
import tempfile
import unicodedata
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path, PureWindowsPath


def source_unreachable(path: Path | str) -> bool:
    """True when we CANNOT TELL whether ``path`` is deleted or merely out of reach.

    A bare stat says ``False`` both when a file was deleted and when the volume it
    lives on went away (an unmounted drive, a disconnected share). Only the first
    is a deletion. The rule: walk up to the nearest ancestor that exists. When that
    is a filesystem root or a top-level folder (``/``, ``/Volumes``, ``C:\\``) the
    volume itself is gone and we cannot tell. Anywhere deeper the file — or the
    whole folder it was in — was deleted. A stat that errors (permission, stale
    handle) is also "cannot tell".
    """
    try:
        current = os.path.dirname(os.path.abspath(str(path)))
        while not os.path.exists(current):
            parent = os.path.dirname(current)
            if parent == current:
                return True
            current = parent
        parent = os.path.dirname(current)
        return parent == current or os.path.dirname(parent) == parent
    except OSError:
        return True


def source_gone(ref: Path | str) -> bool:
    """A declared source that is deleted: absent, and not merely out of reach (see ``source_unreachable``)."""
    try:
        return bool(ref) and not os.path.exists(str(ref)) and not source_unreachable(ref)
    except OSError:
        return False


#: The paths resolved so far inside ``resolve_paths_once``; None outside of it.
_RESOLVED_PATHS: ContextVar[dict[str, str] | None] = ContextVar("resolved_paths", default=None)


@contextmanager
def resolve_paths_once() -> Iterator[None]:
    """Inside this block ``canonical_posix_path`` asks the disk about each path once.

    For one synchronous piece of work that asks about the same folders again and again, such as writing a
    response: several fields of a project row are computed from its folder. Nothing is kept after the block,
    so a folder that is moved or relinked is seen by the next one.
    """
    if _RESOLVED_PATHS.get() is not None:
        yield
        return
    token = _RESOLVED_PATHS.set({})
    try:
        yield
    finally:
        _RESOLVED_PATHS.reset(token)


def canonical_posix_path(p: Path | str) -> str:
    """Canonical POSIX form of a filesystem path.

    - ``Path.resolve()`` follows symlinks and returns the FS-canonical case
      on macOS APFS and Windows NTFS (case-insensitive but case-preserving).
    - ``as_posix()`` collapses ``\\`` vs ``/`` so Windows paths sort like
      ``C:/Users/foo`` and the half-open range trick works.
    - ``unicodedata.normalize("NFC", ...)`` defuses macOS APFS NFD vs NFC
      pitfalls; no-op for ASCII paths.
    """
    resolved = _RESOLVED_PATHS.get()
    known = resolved.get(str(p)) if resolved is not None else None
    if known is not None:
        return known
    canonical = unicodedata.normalize("NFC", Path(p).resolve().as_posix())
    if resolved is not None:
        resolved[str(p)] = canonical
    return canonical


def disk_spelling(p: Path | str) -> Path:
    """``p`` resolved AND spelled the way the disk spells it.

    For a path handed in from outside (a CLI argument, an API parameter). On a
    case-insensitive, normalization-insensitive volume (macOS) ``resolve()``
    keeps the caller's letter case and unicode form, so one folder typed two
    ways became two path keys — two ids for one asset. The walker needs none of
    this: it yields names as the disk lists them. A path that does not exist is
    returned resolved, unchanged.
    """
    resolved = Path(p).resolve()
    if platform.system() != "Darwin":
        return resolved  # Windows ``resolve()`` already answers in the disk's case; elsewhere a spelling IS the name
    import fcntl  # noqa: PLC0415 — POSIX only

    try:
        fd = os.open(resolved, os.O_RDONLY)
    except OSError:
        return resolved
    try:
        return Path(os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024).split(b"\0", 1)[0]))
    except OSError:
        return resolved
    finally:
        os.close(fd)


def asset_ref_spellings(p: Path | str) -> list[str]:
    """Every spelling a stored ``asset_ref`` may have for ``p``, deduped.

    The spelling given (a row saved by hand keeps it verbatim — ``/tmp/x``
    stays ``/tmp/x`` even where ``/tmp`` is a symlink), the RESOLVED path
    ``FSRef`` stores, and the canonical form that additionally NFC-normalizes.
    A lookup that probes only one of them reads a real row as "unowned" — which
    lets a writer mint a fresh id for a row that exists.
    """
    raw = str(p)
    out = [raw]
    for candidate in (str(Path(raw).resolve()), canonical_posix_path(raw)):
        if candidate not in out:
            out.append(candidate)
    return out


def asset_refs_under(root: Path | str) -> list[str]:
    """The SQL ``LIKE`` patterns that match an ``asset_ref`` stored under ``root`` — one per spelling a row
    may carry (:func:`asset_ref_spellings`), each with ITS OWN separator. A mount is kept in POSIX form
    while ``FSRef`` stores the resolved path, which on Windows is backslashed: a single ``<root>/%``
    matches nothing there. A stopgap until ``asset_ref`` is stored in one canonical form (a migration)."""

    def under(spelling: str) -> str:
        sep = "\\" if "\\" in spelling else "/"
        return spelling.rstrip("/\\") + sep + "%"

    return list(dict.fromkeys(under(s) for s in asset_ref_spellings(root)))


def _path_policy_key(path: Path | str) -> tuple[str, str, str] | None:
    """Return ``(flavour, canonical, root)`` without mangling Windows paths.

    ``Path("C:\\work")`` is relative on POSIX, so path-safety policy cannot
    use the host ``Path`` flavour for worker metadata written on another OS.
    """
    raw = os.fspath(path).strip()
    if not raw or "\x00" in raw:
        return None
    drive, tail = ntpath.splitdrive(raw)
    is_windows_drive = len(drive) == 2 and drive[1] == ":" and tail.startswith(("\\", "/"))
    is_unc = drive.startswith(("\\\\", "//"))
    if is_windows_drive or is_unc:
        pure = PureWindowsPath(ntpath.normpath(raw))
        canonical = unicodedata.normalize("NFC", pure.as_posix()).rstrip("/")
        root = PureWindowsPath(pure.anchor).as_posix().rstrip("/")
        return "windows", canonical.casefold(), root.casefold()
    # A drive-less Windows-rooted path (``\foo``) is not a stable absolute
    # project identity. A leading forward slash continues through POSIX below.
    if raw.startswith("\\") or drive:
        return None
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        return None
    try:
        canonical = canonical_posix_path(candidate).rstrip("/") or "/"
    except (OSError, ValueError):
        return None
    return "posix", canonical, "/"


def _same_flavour_key(path: Path | str, flavour: str) -> str | None:
    keyed = _path_policy_key(path)
    if keyed is None or keyed[0] != flavour:
        return None
    return keyed[1]


@functools.lru_cache(maxsize=512)
def _resolved_root_key(root: str, flavour: str) -> str | None:
    return _same_flavour_key(root, flavour)


def _root_key(raw_root: Path | str, flavour: str) -> str | None:
    """``_same_flavour_key`` for a policy ROOT (home, a workspace root, a temp root,
    flow home, a records root), resolved once per distinct root instead of per call.

    The policy compares every candidate against the same handful of roots, and
    resolving each of them is most of what a call used to cost (seven of the eight
    ``Path.resolve`` per ``is_protected_path``). The memo is keyed on the root's own
    text — the value the settings, the workspace registry or the environment hands
    over — so a changed input is a different key and can never read a stale answer.
    ``~`` is expanded BEFORE keying, because its meaning follows ``$HOME``.

    What the key cannot see is the filesystem under an unchanged root text: a
    symlink on the way to a root that is re-pointed while the process runs keeps
    its first resolution. Candidates are never memoized — only these roots, and the
    mounts stored on project rows (``stored_mount_keys``).
    """
    raw = os.fspath(raw_root)
    if raw.lstrip().startswith("~"):
        raw = os.path.expanduser(raw.strip())
    return _resolved_root_key(raw, flavour)


def _same_or_under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


#: The folders inside ``<instances>/<name>/`` that hold the user's own content for a
#: non-prod instance — its projects, its workspaces, its user-scope assets.
INSTANCE_USER_DIRS = frozenset({"workspace", "workspaces", "home"})


def _in_instance_user_dir(path: str, instances_root: str) -> bool:
    """Whether *path* is strictly INSIDE ``<instances>/<name>/<user dir>/`` — a project there.

    The user dir itself stays protected (it is a workspace root); so does everything
    else under ``flow_home`` (DBs, records, other instance internals).
    """
    prefix = instances_root.rstrip("/") + "/"
    if not path.startswith(prefix):
        return False
    parts = path[len(prefix):].split("/")
    return len(parts) >= 3 and parts[1] in INSTANCE_USER_DIRS and all(parts[:3])


def is_instance_user_content(path: Path | str, keyed: tuple[str, str, str] | None = None) -> bool:
    """Whether *path* is a project inside an instance's own user dir (``<instances>/<name>/workspace/<p>``).

    Everything else under ``flow_home`` is Flowpad's state; these are real projects — never protected
    from deletion as state, and walked by the indexer (``special_folders.classify_special_folder``).
    A caller that already holds the path's policy key passes it as *keyed*, so the path resolves once."""
    keyed = keyed or _path_policy_key(path)
    if keyed is None:
        return False
    flavour, candidate, _ = keyed
    try:
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        raw = getattr(get_instance_settings(), "instances_root", None)
    except Exception:
        raw = None
    instances = _root_key(raw, flavour) if raw else None
    return bool(instances) and _in_instance_user_dir(candidate, instances)


def _temp_root_keys(flavour: str) -> frozenset[str]:
    raw_roots = (
        tempfile.gettempdir(),
        os.environ.get("TEMP", ""),
        os.environ.get("TMP", ""),
        os.environ.get("TMPDIR", ""),
    )
    return frozenset(root for raw_root in raw_roots if raw_root and (root := _root_key(raw_root, flavour)))


def is_protected_path(path: Path | str | None) -> bool:
    """Return whether ``path`` must never be recursively deleted.

    The check is host-independent: Windows drive/UNC paths retain Windows
    semantics even when inspected on POSIX. Invalid, relative, and otherwise
    unclassifiable paths are protected so destructive callers fail closed.

    Protected paths are filesystem roots, the configured user home and its
    ancestors, the agent workspace container itself, exact temporary roots,
    instance/legacy record stores, and SDK-shipped system projects. Descendant
    project folders remain unprotected.
    """
    if path is None:
        return True
    return _is_protected_keyed(path, _path_policy_key(path))


def _is_protected_keyed(path: Path | str, keyed: tuple[str, str, str] | None) -> bool:
    """``is_protected_path`` for a path whose policy key is already in hand, so a
    caller that needs the key too (``is_indexable_project_folder``) resolves it once."""
    if keyed is None:
        return True
    # SDK-shipped system projects live inside the INSTALLED package
    # (<site-packages>/flow_sdk/system_projects/<name>), which none of the
    # roots below cover — so without this, deleting the Flowpad Assistant
    # rmtree's the shipped docs/skills/agents out of the user's own install.
    # It belongs here rather than at one deleter so EVERY destructive path
    # that consults this policy is covered.
    from flow_sdk.config import is_system_project_path  # noqa: PLC0415

    if is_system_project_path(path):
        return True
    flavour, candidate, filesystem_root = keyed
    if candidate == filesystem_root:
        return True

    try:
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        settings = get_instance_settings()
    except Exception:
        settings = None

    home = (
        _root_key(settings.user_home, flavour)
        if settings is not None and getattr(settings, "user_home", None)
        else None
    )
    # Direction matters: candidate containing HOME is the dangerous broad-root
    # shape. HOME descendants are intentionally valid.
    if home and _same_or_under(home, candidate):
        return True

    # This instance's workspace root, and prod's ``~/Flowpad workspace`` — the user's
    # own projects live there whichever instance is asking.
    if home and candidate == home + ("/flowpad workspace" if flavour == "windows" else "/Flowpad workspace"):
        return True
    # Every workspace root — the default one and each user-created one — holds the
    # user's projects, so none of them may be removed wholesale. The user-created
    # roots' keys are precomputed when they change; only the default one resolves here.
    try:
        from flow_sdk.config import agent_workspace_root, extra_workspace_root_keys  # noqa: PLC0415

        root = _root_key(agent_workspace_root(), flavour)
        extra = {key for key_flavour, key in extra_workspace_root_keys() if key_flavour == flavour}
    except Exception:
        root, extra = None, set()
    if (root and candidate == root) or candidate in extra:
        return True

    if candidate in _temp_root_keys(flavour):
        return True

    internal_roots: list[Path | str] = []
    if settings is not None:
        # ``flow_home`` first: it CONTAINS records_root/records_data_dir, and the
        # two of them alone covered only the CURRENT instance's records — not the
        # instance dir around them (the DBs), and not other instances' dirs. That
        # gap let `<flow_home>/instances/<name>` be minted as a project cwd and
        # then walked: 21 such rows contributed 155,914 of 166,310 walked folders
        # on one machine. Nothing under flow_home is user content.
        for attr in ("flow_home", "records_root", "records_data_dir"):
            value = getattr(settings, attr, None)
            if value:
                internal_roots.append(value)
    if is_instance_user_content(path, keyed):
        return False
    for raw_root in internal_roots:
        root = _root_key(raw_root, flavour)
        if root and _same_or_under(candidate, root):
            return True
    if home:
        for suffix in (
            ".flow/records",
            ".flow/dev_records",
            "flow/records",
            "flow/dev_records",
        ):
            legacy_root = home.rstrip("/") + "/" + suffix
            if _same_or_under(candidate, legacy_root):
                return True
    return False


def is_valid_project_folder(path: Path | str | None) -> bool:
    """Whether a folder may be a project at all: a real absolute path that is not a protected
    one (the home folder, a filesystem root, Flowpad's own state, a shipped system project).

    A temp folder passes: the user may make one a project. Whether scans, the indexer and a
    turn that merely runs there pick it up is the other question, ``is_indexable_project_folder``.
    """
    if path is None:
        return False
    return not _is_protected_keyed(path, _path_policy_key(path))


def is_indexable_project_folder(path: Path | str | None) -> bool:
    """Whether scans and the indexer pick this folder up as a project: a valid project
    folder (``is_valid_project_folder``) that is not under a temporary directory."""
    if path is None:
        return False
    keyed = _path_policy_key(path)
    if keyed is None or _is_protected_keyed(path, keyed):
        return False
    flavour, candidate, _filesystem_root = keyed
    # The host-path helper must only inspect paths in the host's POSIX
    # flavour. On POSIX, ``Path("C:/work")`` is relative and resolves
    # beneath the current working directory (often /tmp in tests), which
    # falsely rejects a valid Windows project cwd. Windows paths are
    # checked by the flavour-preserving temp-root keys below.
    if flavour == "posix":
        from flow_sdk.utils.file_system import is_temp_path  # noqa: PLC0415

        if is_temp_path(path):
            return False
    return not any(_same_or_under(candidate, root) for root in _temp_root_keys(flavour))


def scan_admits_project_folder(path: Path | str | None, *, include_temp: bool) -> bool:
    """Whether a discovery scan takes this folder: an indexable one always, a temp one only
    when the scan was asked to walk temp folders too (``IndexerOptions.include_temp``)."""
    return is_valid_project_folder(path) if include_temp else is_indexable_project_folder(path)


def is_valid_project_mount(path: Path | str | None) -> bool:
    """Canonical policy gate for a project mount used in OWNERSHIP lookups.

    Deliberately distinct from ``is_valid_project_folder``. That one answers "may
    a worker run here / may this become a project", and it fails closed
    through ``is_protected_path`` — whose job is "must never be recursively
    deleted". The two questions only *look* alike, and conflating them is a
    real bug: an SDK-shipped system project is protected from deletion (it
    lives inside the installed package), so the delete gate rejects it, so it
    vanished from ``load_project_mounts`` and every file under
    ``flow_sdk/system_projects/<name>/`` was attributed to the nearest
    *deletable* ancestor project instead — typically the checkout containing
    the install.

    Undeletable does not mean unowned. A system project mount is a precise,
    legitimate owner, so it is admitted here while remaining fully protected
    from every destructive caller.
    """
    from flow_sdk.config import is_system_project_path  # noqa: PLC0415

    if path is not None and is_system_project_path(path):
        return True
    return is_valid_project_folder(path)


def _stored_mount_policy() -> tuple:
    """Everything besides the path that the gates below read, so a changed root is a different memo key."""
    from flow_sdk.config import agent_workspace_root, extra_workspace_root_keys  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    settings = get_instance_settings()
    return (
        str(settings.flow_home),
        str(settings.user_home),
        str(settings.records_root),
        str(agent_workspace_root()),
        tempfile.gettempdir(),
        *extra_workspace_root_keys(),
    )


@functools.lru_cache(maxsize=16384)
def _stored_mount_key(mount: str, policy: tuple) -> str | None:
    if not is_valid_project_mount(mount):
        return None
    try:
        return canonical_posix_path(mount).rstrip("/")
    except OSError:
        return None


@functools.lru_cache(maxsize=16384)
def _stored_mount_indexable(mount: str, policy: tuple) -> bool:
    return is_indexable_project_folder(mount)


def stored_mount_keys(mounts: Iterable[str]) -> dict[str, str]:
    """``{mount: its canonical lookup key}`` for the mounts read from project rows that may
    own files (``is_valid_project_mount``).

    Remembered per stored text, on purpose: the same mounts are asked about on every tab
    list, and resolving each one again is filesystem work per project per request. The
    limit is ``_root_key``'s: a symlink on the way that is re-pointed while the process runs.
    """
    policy = _stored_mount_policy()
    return {mount: key for mount in mounts if mount and (key := _stored_mount_key(mount, policy))}


def indexable_stored_mounts(mounts: Iterable[str | None]) -> set[str]:
    """Those of the mounts read from project rows that scans and the indexer pick up
    (``is_indexable_project_folder``), remembered like ``stored_mount_keys``."""
    policy = _stored_mount_policy()
    return {mount for mount in mounts if mount and _stored_mount_indexable(mount, policy)}


def ancestors_of(p: Path | str) -> list[str]:
    """Ancestor directories of ``p`` in canonical posix form, deepest first,
    excluding the filesystem root.

    Canonicalizes through ``canonical_posix_path`` first so the returned keys
    match stored ``asset_ref`` values (which are written through the same
    rule) — the containment counterpart of ``is_path_under``.
    """
    from pathlib import PurePosixPath

    canon = canonical_posix_path(p)
    return [a.as_posix() for a in PurePosixPath(canon).parents if a.as_posix() != "/"]


def is_path_under(path: str, root: str) -> bool:
    """Segment-safe containment: ``path`` IS ``root`` or lives inside it.

    Pure string check over already-canonical posix paths (see
    ``canonical_posix_path``) — ``/a/bc`` is NOT under ``/a/b``. The single
    containment predicate every nesting question goes through, so they cannot
    drift: deepest-project-wins association (``deepest_project_id_for_path``),
    descendant queries, and the placement checks.
    """
    r = root.rstrip("/")
    p = path.rstrip("/")
    return p == r or p.startswith(r + "/")


def trash_path(path: Path | str) -> str:
    """Move ``path`` to the desktop Trash. Returns which mechanism was used.

    The recoverable counterpart of ``shutil.rmtree`` for paths that hold the
    USER's files rather than flow-owned internal state. It lives beside
    ``is_protected_path`` deliberately: this module already owns "what must
    never be recursively deleted", and the safe action belongs with the policy.

    ``send2trash`` is preferred because it produces a real, restorable Trash
    entry — on macOS that is the user's own Trash, so it is where Finder's "Put
    Back" can find it regardless of ``$HOME``. The fallback is a plain move into
    ``~/.Trash``, reached only when the package is missing; any other failure
    propagates, because a trash call that quietly did something else is worse
    than one that fails. Callers report the mechanism so their confirmation text
    can stay honest about what happened.
    """
    import shutil  # noqa: PLC0415

    target = Path(path)
    try:
        from send2trash import send2trash  # noqa: PLC0415 — optional dependency
    except ImportError:
        trash_dir = Path.home() / ".Trash"
        trash_dir.mkdir(parents=True, exist_ok=True)
        destination = trash_dir / target.name
        suffix = 1
        while destination.exists():
            destination = trash_dir / f"{target.name} {suffix}"
            suffix += 1
        shutil.move(str(target), str(destination))
        return "trash_fallback"
    send2trash(str(target))
    return "trash"


def vfs_relative_path(abs_path: str) -> str:
    """Normalize an OS-absolute path into a VFS-relative form (no leading slash).

    On Unix: `lstrip("/")`.
    On Windows: backslashes → forward slashes, then handle three shapes:
    - Drive-letter (`C:/Users/x`): strip the drive prefix.
    - UNC (`//server/share/x`): drop the leading `//` but keep `server/share`
      so the host prefix survives; the OS layer can reassemble UNC from it.
    - Other shapes: just `lstrip("/")`.
    """
    if platform.system() != "Windows":
        return abs_path.lstrip("/")
    norm = abs_path.replace("\\", "/")
    if len(norm) >= 2 and norm[1] == ":":
        return norm[2:].lstrip("/")
    if norm.startswith("//"):
        logging.warning(
            "UNC path %r encountered — VFS support for UNC paths is limited; "
            "consider mapping the share to a drive letter.",
            abs_path,
        )
        return norm[2:]
    return norm.lstrip("/")


def legacy_project_scope_id(path: str | Path) -> str | None:
    """Existing path-derived record-scope alias; never a new Project entity id.

    Discovery needs this compatibility value before a Project row exists, so
    computing it must not import the application entity/database runtime.
    """
    from flow_sdk.api.api_types.identifier import mint_uuid

    if not path or not is_valid_project_folder(path):
        return None
    return mint_uuid(f"project:{canonical_posix_path(path)}", namespace=uuid.NAMESPACE_DNS)
