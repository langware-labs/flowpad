"""GitRepo — thin wrapper around git for a given working directory.

Used by ComputeNode action handlers (git-ops catch-all).  Not a DB entity;
instantiated per-request.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, AsyncIterator, Iterable, Literal, Mapping
from uuid import uuid4

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from flow_sdk.schema.data_spec.returned_value_spec import CliResult
from flow_sdk.utils.git_folder import OnConflict

if TYPE_CHECKING:
    from flow_sdk.builtin.faas.compute_node import ComputeNode
    from flow_sdk.responses.response import ApiResponse

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Response models — serialize to camelCase via alias_generator (same pattern
# as process.py / project.py).
# ---------------------------------------------------------------------------


class _CamelModel(BaseModel):
    """Base for git response models — serializes to camelCase via alias_generator."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


_QUOTED_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def _unquote_path(path: str) -> str:
    """A path as git prints it → the real path.

    git wraps a path in double quotes, C-escaped, when it holds a space (status),
    a control character, a quote, a backslash or — unless ``core.quotePath`` is
    off — a non-ASCII byte (``\\327\\251``). Anything else comes through as is.
    """
    if len(path) < 2 or not (path.startswith('"') and path.endswith('"')):
        return path
    raw = bytearray()
    body = path[1:-1]
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\" or i + 1 == len(body):
            raw += ch.encode()
            i += 1
        elif body[i + 1 : i + 4].isdigit() and len(body[i + 1 : i + 4]) == 3:
            raw.append(int(body[i + 1 : i + 4], 8) & 0xFF)
            i += 4
        else:
            raw.append(_QUOTED_ESCAPES.get(body[i + 1], ord(body[i + 1])))
            i += 2
    return raw.decode("utf-8", errors="replace")


def _parse_numstat(output: str) -> dict[str, tuple[int | None, int | None]]:
    """``git --numstat`` lines → ``{path: (insertions, deletions)}``.

    A binary file's counts are ``-``; they stay ``None`` rather than becoming 0,
    so "no lines" and "lines don't apply" never collapse into the same number.
    """
    result: dict[str, tuple[int | None, int | None]] = {}
    for line in output.splitlines():
        cols = line.split("\t", 2)
        if len(cols) == 3:
            try:
                ins: int | None = int(cols[0]) if cols[0] != "-" else None
                dels: int | None = int(cols[1]) if cols[1] != "-" else None
                result[_unquote_path(cols[2])] = (ins, dels)
            except ValueError:
                pass
    return result


# A status read is ONE shell script on a POSIX node, and these lines are how its
# answer is told apart: ``@@flowpad-git:<name>@@`` opens a section, and
# ``@@flowpad-git:<name>=<value>@@`` states a fact (a command's exit status) and
# closes the one before it. No porcelain v1 entry, numstat row or remote URL can
# start with ``@@``, so the marker needs no per-call nonce. Text before the first
# marker is the unnamed section — the porcelain status itself.
_SECTION_OPEN, _SECTION_CLOSE = "@@flowpad-git:", "@@"

# status + remote + "does origin carry this branch" in one invocation. ``|| exit``
# keeps "not a git repository" the script's own exit status, exactly as the bare
# command's was.
_STATUS_SCRIPT = """\
git status --porcelain=v1 --branch --untracked-files=all || exit $?
printf '\\n@@flowpad-git:remote@@\\n'
git ls-remote --get-url
printf '\\n@@flowpad-git:remote-rc=%s@@\\n' "$?"
b=$(git symbolic-ref -q --short HEAD) && git show-ref --verify --quiet "refs/remotes/origin/$b"
printf '\\n@@flowpad-git:origin-branch-rc=%s@@\\n' "$?"
"""

# The tracked half of the line counts, appended to the status script: is there a
# HEAD, and the diff against it through the repository's REAL index. Nothing here
# names a throwaway index — that script runs only when there is something untracked.
_TRACKED_COUNTS_SCRIPT = """\
if git rev-parse --verify -q HEAD >/dev/null 2>&1; then
printf '\\n@@flowpad-git:numstat@@\\n'
git diff --numstat HEAD
printf '\\n@@flowpad-git:numstat-rc=%s@@\\n' "$?"
else
printf '\\n@@flowpad-git:unborn=1@@\\n'
fi
"""

# Untracked files, counted through a throwaway index that is removed on the way
# out whatever happened. ``{token}`` keeps two concurrent polls off each other's files.
_UNTRACKED_COUNTS_SCRIPT = """\
d=$(git rev-parse --absolute-git-dir) && [ -n "$d" ] || exit 0
i="${{d%/}}/flowpad-status-{token}.index"
p="${{d%/}}/flowpad-status-{token}.paths"
trap 'rm -f "$i" "$p"' EXIT
git ls-files --others --exclude-standard -z >"$p" || exit 0
[ -s "$p" ] || exit 0
GIT_INDEX_FILE="$i" GIT_LITERAL_PATHSPECS=1 git add -N --pathspec-from-file="$p" --pathspec-file-nul
GIT_INDEX_FILE="$i" GIT_LITERAL_PATHSPECS=1 git diff --numstat
"""

# A repo with no commits: the whole worktree through a throwaway index.
_UNBORN_COUNTS_SCRIPT = """\
d=$(git rev-parse --absolute-git-dir) && [ -n "$d" ] || exit 0
i="${{d%/}}/flowpad-status-index-{token}"
trap 'rm -f "$i"' EXIT
GIT_INDEX_FILE="$i" git add -A -N
GIT_INDEX_FILE="$i" git diff --numstat
"""


def _split_sections(output: str) -> tuple[dict[str, str], dict[str, str]]:
    """A status script's stdout → ``({section: text}, {fact: value})``.

    Output carrying no marker at all is one unnamed section: the porcelain
    status alone, with nothing known about the remote.
    """
    sections: dict[str, list[str]] = {"": []}
    facts: dict[str, str] = {}
    current: list[str] | None = sections[""]
    for line in output.split("\n"):
        if line.startswith(_SECTION_OPEN) and line.endswith(_SECTION_CLOSE):
            name = line[len(_SECTION_OPEN) : -len(_SECTION_CLOSE)]
            if "=" in name:
                key, _, value = name.partition("=")
                facts[key] = value
                current = None
            else:
                current = sections.setdefault(name, [])
        elif current is not None:
            current.append(line)
    return {name: "\n".join(lines) for name, lines in sections.items()}, facts


# What git operation a conflicted working tree is stopped in. ``None`` with
# conflicted paths means no operation is open — re-applying a pull's autostash
# conflicted, and git kept the stash.
ConflictOperation = Literal["rebase", "merge", "cherry-pick"]


class GitConflict(_CamelModel):
    """A working tree left mid-conflict — THE one answer to "is this repo stuck?".

    Read by ``push``/``pull`` (refuse to start over an open one) and
    ``get_status`` (so the UI can offer Resolve after the toast is gone).
    """

    paths: list[str] = []
    operation: ConflictOperation | None = None

    @property
    def open(self) -> bool:
        return bool(self.paths) or self.operation is not None

    def describe(self) -> str:
        return _listed(self.paths)


# Porcelain v1 XY pairs that mean "unmerged" (git-status(1), "Short Format").
_UNMERGED_XY = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})


class GitStatusFile(_CamelModel):
    status: str
    path: str
    # True when the change is in the index (porcelain X column) — the UI's
    # stage/unstage toggle reads this instead of inferring from the status char.
    staged: bool = False
    insertions: int | None = None
    deletions: int | None = None


class GitStatus(_CamelModel):
    error: str | None = None
    branch: str | None = None
    # Configured tracking branch; absence does not mean the branch was never pushed.
    upstream: str | None = None
    # Same-name origin branch known locally, available to adopt without pushing.
    upstream_candidate: str | None = None
    ahead: int = 0
    behind: int = 0
    files: list[GitStatusFile] = []
    # Set while the tree is stuck mid-conflict; the UI offers Resolve off it.
    conflict: GitConflict | None = None
    # Fetch URL of the branch's remote (origin when there is no upstream), as
    # configured, and its https browser form when the host is recognisable.
    remote_url: str | None = None
    remote_web_url: str | None = None


class GitCurrentBranchData(_CamelModel):
    branch: str | None


class GitIsInitData(_CamelModel):
    is_init: bool


class GitIsLinkedWorktreeData(_CamelModel):
    is_linked_worktree: bool


class GitHasCommitData(_CamelModel):
    has_commit: bool


class GitFileDiff(_CamelModel):
    diff: str


class GitFileContent(_CamelModel):
    content: str


class GitAssetDiff(_CamelModel):
    diff: str
    files: list[GitStatusFile] = []


class GitRevision(_CamelModel):
    hash: str
    version: int | None = None
    message: str
    date: str
    author: str


class GitRevisionList(_CamelModel):
    revisions: list[GitRevision] = []
    version: int | None = None  # current (HEAD) version parsed from the newest revision
    unpushed: int = 0  # commits to this file ahead of @{u} (0 when no upstream)


class GitUnpushedFiles(_CamelModel):
    # Repo-relative paths changed in commits ahead of @{u} (empty when no
    # upstream or no commits).
    files: list[str] = []


class GitUnpushedCommits(_CamelModel):
    # Commits ahead of @{u}, newest first — the list behind the panel's ↑N
    # badge (empty when no upstream).
    commits: list[GitRevision] = []


class GitRestoreResult(_CamelModel):
    ok: bool
    message: str


# Typed publish outcome — mirrored by ``PushKind`` in ts_sdk git-workdir.ts.
PushKind = Literal[
    "pushed",
    "nothing",
    "conflict",
    "permission",
    "no_remote",
    "network",
    "no_repo",
    "generic",
]


class GitPushResult(_CamelModel):
    ok: bool
    kind: PushKind
    branch: str | None
    message: str
    # Set only when ``kind == "conflict"``: the paths git left unmerged.
    conflicted: list[str] = []
    # A commit was made by this push (False: nothing new to commit).
    committed: bool = False
    # HEAD after the commit, when one was made.
    sha: str | None = None
    # Something worth telling the caller that did not fail the push.
    warning: str | None = None


# Typed pull outcome — mirrored by ``PullKind`` in ts_sdk git-workdir.ts.
PullKind = Literal[
    "pulled",
    "picked",
    "nothing",
    "conflict",
    "permission",
    "no_remote",
    "network",
    "no_repo",
    "generic",
]


class GitPullResult(_CamelModel):
    ok: bool
    kind: PullKind
    branch: str | None
    message: str
    # Set only when ``kind == "conflict"``: the paths git left unmerged.
    conflicted: list[str] = []
    # The locally refreshed project, for the caller's once-only auto-launch check.
    project_id: str | None = None
    refresh_error: str | None = None


# Config a fresh Flowpad repo gets at init time. Single source shared by
# GitRepo.init() and ComputeSourceControl._init_git_repository so the two init
# surfaces can never drift.
GIT_INIT_CONFIG: tuple[tuple[str, str], ...] = (
    ("user.name", "Flowpad"),
    ("user.email", "git@example.com"),
    ("push.autoSetupRemote", "true"),
)


# Standard .gitignore seeded into a freshly-initialized Flowpad repo. Only
# written when the workdir had no .gitignore of its own (never clobbers a user's
# file). Covers the common noise so local revisions/commits stay clean.
DEFAULT_GITIGNORE = """\
# OS
.DS_Store
Thumbs.db

# Editors
.idea/
.vscode/
*.swp

# Python
__pycache__/
*.py[cod]
.venv/
venv/
.env
.env.local
.env.*.local

# Node
node_modules/
npm-debug.log*

# Build output
dist/
build/
*.log

# Flowpad
.mcp_servers
"""


# ---------------------------------------------------------------------------
# GitRepo
# ---------------------------------------------------------------------------


class GitRepo:
    """Run git operations for a specific working directory via a ComputeNode."""

    def __init__(self, work_dir: str, compute_node: "ComputeNode") -> None:
        # Compute-node paths arrive POSIX-style ('/C:/Users/...') from the UI;
        # git on Windows rejects the leading slash, so strip it back to a
        # drive-rooted path.
        if re.match(r"^/[A-Za-z]:([/\\]|$)", work_dir):
            work_dir = work_dir[1:]
        self.work_dir = work_dir
        self._compute_node = compute_node
        # Commands are sent as ONE shell string; the shell that parses it lives
        # on the compute node (cmd.exe on a Windows desktop node, /bin/sh on
        # docker/e2b — those providers pin path_sep to '/'), so quoting must
        # follow the node's shell, not this server's.
        provider = getattr(compute_node, "compute_provider", None)
        self._windows_shell = getattr(provider, "path_sep", os.sep) == "\\"

    @classmethod
    async def local(cls, work_dir: str) -> "GitRepo":
        """A ``GitRepo`` for a folder on THIS machine — the one way server code
        that holds a path, not a compute node, reaches push/pull and their
        conflict handling."""
        from flow_sdk.builtin.faas.compute_node import ComputeNode  # noqa: PLC0415

        return cls(str(work_dir), await ComputeNode.get_local())

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @property
    def _folder(self):
        """This working directory as a :class:`GitFolder` over the compute node.

        Built per call: it holds no state beyond the path and the executor, and
        the node's provider (hence its shell) can change between calls.
        """
        from flow_sdk.builtin.faas.command_executor import ComputeNodeCommandExecutor  # noqa: PLC0415
        from flow_sdk.utils.git_folder import GitFolder  # noqa: PLC0415

        # Constructed directly rather than via ``get_command_executor()`` so this
        # also works with any object exposing ``run_command`` — GitRepo is handed
        # test doubles, not always a full ComputeNode.
        return GitFolder(self.work_dir, executor=ComputeNodeCommandExecutor(self._compute_node))

    async def _git(self, *args: str, env: Mapping[str, str] | None = None) -> CliResult:
        """Run a git sub-command in ``self.work_dir`` and answer with what it did.

        Quoting, the shell dialect and env belong to
        ``ComputeNodeCommandExecutor`` — call sites pass raw values. The answer
        is kept whole to the call site: ``ok`` is the verdict, ``stderr`` is
        where git writes progress and errors (push rejections, rebase failures),
        ``stdout`` is unstripped. Conflict *detection* still keys off
        ``git ls-files --unmerged`` on stdout, so it holds wherever git wrote.

        Never raises: a failed git call is an expected outcome here, and a
        provider that could not run it answers the same way — not ``ok``, with
        the reason in ``stderr``.
        """
        try:
            folder = self._folder
            if args and args[0] in {"fetch", "pull", "push"}:
                from flow_sdk.utils.hub_git_auth import hub_git_environment  # noqa: PLC0415

                env = await hub_git_environment(folder, env)
            return await folder.git(*args, env=env)
        except Exception as exc:  # noqa: BLE001 — a provider failure is an answer here
            logger.debug("git command failed: git %s", " ".join(args), exc_info=True)
            return CliResult.of_process("git " + " ".join(args), None, "", f"{type(exc).__name__}: {exc}")

    async def _git_script(self, script: str) -> CliResult:
        """Run a POSIX ``sh`` script of git commands in ``self.work_dir`` — ONE
        invocation on the node, where the same commands sent one by one cost a
        round trip each (and the Git panel asks every few seconds).

        Same contract as ``_git``: never raises, same env as every git call
        (no prompt, ``LC_ALL=C``), and the same refusal on a Mac whose
        ``/usr/bin/git`` is Apple's installer stub — the executor makes that
        check for a ``git`` argv, and this one is ``sh``. POSIX nodes only: a
        Windows node's shell is cmd.exe, and callers keep the per-command path there.
        """
        from flow_sdk.config import ComputeProviderType  # noqa: PLC0415
        from flow_sdk.utils.git_usable import EXIT_NOT_FOUND, NOT_USABLE_MESSAGE, git_usable  # noqa: PLC0415

        on_this_machine = getattr(self._compute_node, "node_provider_type", None) == ComputeProviderType.LOCAL_MACHINE
        if on_this_machine and not git_usable():
            return CliResult.of_process("git", EXIT_NOT_FOUND, "", NOT_USABLE_MESSAGE)
        _, env = self._folder._auth(False)  # the env every git call carries
        try:
            return await self._folder.executor.run(["sh", "-c", script], cwd=self.work_dir, env=env)
        except Exception as exc:  # noqa: BLE001 — a provider failure is an answer here
            logger.debug("git script failed in %s", self.work_dir, exc_info=True)
            return CliResult.of_process("git", None, "", f"{type(exc).__name__}: {exc}")

    async def _status_reads(
        self, line_counts: bool
    ) -> tuple[str, str, dict[str, tuple[int | None, int | None]], bool | None] | None:
        """``(porcelain v1 status, remote URL or "", line counts, origin has this
        branch)``; None when not a repo. The last is None when it was not read.

        One invocation on a POSIX node — status, the remote and the tracked line
        counts — plus one more only when there is something untracked to count
        (or no commit yet).
        """
        if self._windows_shell:
            status = await self._git("status", "--porcelain=v1", "--branch", "--untracked-files=all")
            if not status.ok:
                return None
            counts = await self._line_counts() if line_counts else {}
            # ``ls-remote --get-url`` resolves the upstream's remote, else origin,
            # through insteadOf rewrites — and never touches the network.
            remote = await self._git("ls-remote", "--get-url")
            return status.stdout, (remote.stdout.strip() if remote.ok else ""), counts, None

        reply = await self._git_script(_STATUS_SCRIPT + (_TRACKED_COUNTS_SCRIPT if line_counts else "") + "exit 0\n")
        if not reply.ok:
            return None
        sections, facts = _split_sections(reply.stdout)
        status_out = sections[""]
        remote_url = sections.get("remote", "").strip() if facts.get("remote-rc") == "0" else ""
        counts: dict[str, tuple[int | None, int | None]] = {}
        if line_counts:
            if "unborn" in facts:
                counts = await self._unborn_line_counts()
            else:
                if facts.get("numstat-rc") == "0":
                    counts = _parse_numstat(sections.get("numstat", ""))
                # Counts are looked up per status entry, so with no ``??`` entry
                # there is no untracked count anyone would read.
                if any(line.startswith("??") for line in status_out.splitlines()):
                    counts.update(await self._untracked_line_counts())
        return status_out, remote_url, counts, facts.get("origin-branch-rc") == "0"

    async def _script_numstat(self, script: str) -> dict[str, tuple[int | None, int | None]]:
        """Run one of the counts scripts (fresh scratch token) and parse its numstat."""
        counted = await self._git_script(script.format(token=uuid4().hex))
        return _parse_numstat(counted.stdout) if counted.ok else {}

    async def _line_counts(self) -> dict[str, tuple[int | None, int | None]]:
        """Per-path ``(insertions, deletions)`` for the whole worktree against HEAD —
        the per-command path a Windows node takes (a POSIX node reads them inside
        ``_status_reads``' one script).

        Two halves, so the cost tracks the CHANGE, not the size of the repo:

        * Tracked paths diff against HEAD through the repository's real index,
          read-only — its stat cache lets git skip every unchanged file.
        * Untracked files are counted too, which a plain ``git diff --numstat``
          cannot do — and they are usually the bulk of a change, so leaving
          them out makes an "added lines" total read near zero for a branch of
          new files. A THROWAWAY index holding only them, marked intent-to-add,
          makes each one an addition of its own lines. ``-N`` records no blob,
          so nothing lands in the object store.

        The throwaway index is never seeded from HEAD: an index built by
        ``read-tree`` carries no stat data, so diffing through it re-hashes
        every tracked file — seconds per call on a large repo, and the Git
        panel asks every few seconds.
        """
        if not (await self._git("rev-parse", "--verify", "-q", "HEAD")).ok:
            return await self._unborn_line_counts()
        tracked = await self._git("diff", "--numstat", "HEAD")
        counts = _parse_numstat(tracked.stdout) if tracked.ok else {}
        counts.update(await self._untracked_line_counts())
        return counts

    async def _untracked_line_counts(self) -> dict[str, tuple[int | None, int | None]]:
        """``(insertions, 0)`` per untracked, non-ignored file."""
        if not self._windows_shell:
            return await self._script_numstat(_UNTRACKED_COUNTS_SCRIPT)
        listed = await self._git("ls-files", "--others", "--exclude-standard", "-z")
        if not listed.ok or not listed.stdout.strip("\0"):
            return {}
        found = await self._git("rev-parse", "--absolute-git-dir")
        git_dir = found.stdout.strip()
        if not found.ok or not git_dir:
            return {}
        index_path = f"{git_dir.rstrip('/')}/flowpad-status-{uuid4().hex}.index"
        env = {"GIT_INDEX_FILE": index_path}
        try:
            async with self._pathspec_file([n for n in listed.stdout.split("\0") if n], git_dir) as pathspec:
                await self._git("add", "-N", *pathspec, env=env)
            counted = await self._git("diff", "--numstat", env=env)
            return _parse_numstat(counted.stdout) if counted.ok else {}
        finally:
            await self._remove_scratch(index_path)

    async def _remove_scratch(self, path: str) -> None:
        try:
            await self._folder.executor.remove(path)
        except Exception:
            logger.debug("could not remove temporary git file %s", path, exc_info=True)

    @asynccontextmanager
    async def _pathspec_file(self, paths: list[str], git_dir: str = "") -> AsyncIterator[list[str]]:
        """The arguments that hand git exactly ``paths``, in a file: a worktree of new files would overrun the
        command line's limit. Literal, so a file named ``*.md`` names itself and not every markdown file."""
        git_dir = git_dir or (await self._git("rev-parse", "--absolute-git-dir")).stdout.strip()
        path = f"{git_dir.rstrip('/')}/flowpad-{uuid4().hex}.paths"
        try:
            await self._folder.executor.write_bytes(path, "\0".join(f":(literal){p}" for p in paths).encode())
            yield [f"--pathspec-from-file={path}", "--pathspec-file-nul"]
        finally:
            await self._remove_scratch(path)

    async def _unborn_line_counts(self) -> dict[str, tuple[int | None, int | None]]:
        """A repo with no commits: every path, staged or not, is an addition.

        Counted through a throwaway index of the whole worktree — there is no
        HEAD to diff tracked paths against, and nothing yet committed to cost
        a re-hash of.
        """
        if not self._windows_shell:
            return await self._script_numstat(_UNBORN_COUNTS_SCRIPT)
        found = await self._git("rev-parse", "--absolute-git-dir")
        git_dir = found.stdout.strip()
        if not found.ok or not git_dir:
            return {}
        index_path = f"{git_dir.rstrip('/')}/flowpad-status-index-{uuid4().hex}"
        env = {"GIT_INDEX_FILE": index_path}
        try:
            await self._git("add", "-A", "-N", env=env)
            counted = await self._git("diff", "--numstat", env=env)
            return _parse_numstat(counted.stdout) if counted.ok else {}
        finally:
            try:
                await self._folder.executor.remove(index_path)
            except Exception:
                logger.debug("could not remove temporary git index %s", index_path, exc_info=True)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def is_init(self) -> bool:
        """Return True if work_dir is inside a git repository."""
        return (await self._git("rev-parse", "--is-inside-work-tree")).ok

    async def is_linked_worktree(self) -> bool:
        """Return True if work_dir is a linked worktree (not the main one).

        Runs ``git rev-parse --git-dir`` and checks whether the output
        contains ``.git/worktrees/``.
        """
        git_dir = await self._git("rev-parse", "--git-dir")
        return git_dir.ok and ".git/worktrees/" in git_dir.stdout

    async def has_commit(self) -> bool:
        """Return True if the repo has at least one commit (HEAD exists)."""
        return (await self._git("rev-parse", "HEAD")).ok

    async def init(self) -> GitRestoreResult:
        """Initialize a git repository in work_dir (idempotent).

        Mirrors ``ComputeSourceControl._init_git_repository`` but workdir-scoped:
        ``git init --initial-branch=main`` plus the identity/push config a fresh
        Flowpad repo needs. Config failures are non-fatal (same as the source-
        control path) — the repo is usable either way.
        """
        if await self.is_init():
            await self.ensure_gitignore()
            return GitRestoreResult(ok=True, message="Already a git repository")
        made = await self._git("init", "--initial-branch=main")
        if not made.ok:
            return GitRestoreResult(ok=False, message=made.stderr.strip() or "git init failed")
        for key, value in GIT_INIT_CONFIG:
            await self._git("config", key, value)
        await self._seed_gitignore()
        await self.ensure_gitignore()
        return GitRestoreResult(ok=True, message="Initialized git repository")

    async def ensure_gitignore(self) -> None:
        """Keep local credentials out of commits; verify with Git, preserving user rules."""
        tracked = await self._git("ls-files", "--", ".env.local")
        if not tracked.ok:
            raise RuntimeError("Could not validate .env.local tracking")
        if tracked.stdout.strip():
            raise RuntimeError(".env.local is already tracked; remove it from the Git index first")
        ignored = await self._git("check-ignore", "-q", "--", ".env.local")
        if ignored.ok:
            return
        if ignored.returncode != 1:
            raise RuntimeError("Could not validate .env.local ignore rules")
        path = os.path.join(self.work_dir, ".gitignore")
        existing = (await self._compute_node.read_files(path))[path] if await self._compute_node.exists(path) else ""
        separator = "\n" if existing and not existing.endswith("\n") else ""
        await self._compute_node.write_files(path, f"{existing}{separator}.env.local\n")
        if not (await self._git("check-ignore", "-q", "--", ".env.local")).ok:
            raise RuntimeError(".env.local is not excluded by Git after updating .gitignore")

    async def _seed_gitignore(self) -> None:
        """Write DEFAULT_GITIGNORE at the repo root, but only if absent.

        Non-fatal: a fresh repo is usable without it, so any read/write failure
        is logged and swallowed (same policy as the init config loop above).
        Never overwrites a user's existing .gitignore.
        """
        gitignore_path = os.path.join(self.work_dir, ".gitignore")
        try:
            if await self._compute_node.exists(gitignore_path):
                return
            await self._compute_node.write_files(gitignore_path, DEFAULT_GITIGNORE)
        except Exception:
            logger.debug("failed to seed .gitignore in %s", self.work_dir, exc_info=True)

    async def get_branch(self) -> str | None:
        """Return the current branch name, or None if detached / not a repo."""
        branch = await self._git("branch", "--show-current")
        return (branch.stdout.strip() or None) if branch.ok else None

    @staticmethod
    def _parse_branch_header(line: str) -> tuple[str | None, str | None, int, int]:
        """Parse a porcelain v1 ``## `` branch header into (branch, upstream, ahead, behind).

        Examples::

            ## main                              → ("main", None, 0, 0)
            ## main...origin/main                → ("main", "origin/main", 0, 0)
            ## main...origin/main [ahead 1, behind 2] → ("main", "origin/main", 1, 2)
            ## main...origin/main [gone]         → ("main", None, 0, 0)  # remote branch deleted
            ## HEAD (no branch)                  → (None, None, 0, 0)    # detached
            ## No commits yet on main            → ("main", None, 0, 0)  # empty repo
        """
        body = line[3:].strip()
        ahead = behind = 0
        gone = False
        m = re.search(r"\[([^\]]*)\]\s*$", body)
        if m:
            for part in m.group(1).split(","):
                part = part.strip()
                if part.startswith("ahead "):
                    ahead = int(part[len("ahead ") :] or 0)
                elif part.startswith("behind "):
                    behind = int(part[len("behind ") :] or 0)
                elif part == "gone":
                    gone = True
            body = body[: m.start()].strip()
        if body.startswith("HEAD "):  # "HEAD (no branch)" — detached
            return (None, None, ahead, behind)
        if body.startswith("No commits yet on "):
            body = body[len("No commits yet on ") :].strip()
        branch, _, upstream = body.partition("...")
        if gone:
            upstream = ""
        return (branch.strip() or None, upstream.strip() or None, ahead, behind)

    @staticmethod
    def _remote_web_url(remote_url: str) -> str | None:
        """Browser URL for a git remote, or None when it isn't a web host.

        Examples::

            git@github.com:org/repo.git          → https://github.com/org/repo
            ssh://git@host:22/org/repo.git       → https://host/org/repo
            https://user@host/org/repo.git       → https://host/org/repo
            /local/path/repo.git                 → None
        """
        url = remote_url.strip()
        m = re.match(r"^(?:[\w.-]+@)?([\w.-]+):(?!//)(.+)$", url)
        if m and len(m.group(1)) > 1:  # a one-letter "host" is a Windows drive
            host, path = m.group(1), m.group(2)
        else:
            m = re.match(r"^(?:https?|ssh|git)://(?:[^@/]+@)?([^/:]+)(?::\d+)?/(.+)$", url)
            if not m:
                return None
            host, path = m.group(1), m.group(2)
        path = path.strip("/")
        if path.endswith(".git"):
            path = path[: -len(".git")]
        return f"https://{host}/{path}" if path else None

    async def get_status(self, *, line_counts: bool = False, revision: str | None = None) -> GitStatus:
        """Return working-tree status, or the files changed by an immutable commit.

        ``line_counts`` fills each file's ``insertions``/``deletions``. It is
        opt-in because it costs a diff against HEAD, and a second invocation when
        there are untracked files to count (see ``_status_reads``), and only the
        Git panel shows the counts — the footer pill and other status readers
        need just the file list.

        Schema::

            GitStatus(
                error    = str | None,
                branch   = str | None,
                upstream = str | None,
                ahead    = int,
                behind   = int,
                files    = [GitStatusFile(status, path, insertions, deletions), ...],
            )
        """
        if revision is not None:
            return await self._get_commit_status(revision, line_counts=line_counts)

        # ``status_out`` opens with ``--branch``'s
        # ``## <branch>...<upstream> [ahead N, behind M]`` header line; the
        # remaining lines are porcelain v1 file entries parsed below.
        # ``numstat`` is one count per path, staged and unstaged and untracked
        # together, so a file's ``+/-`` is its whole change against HEAD.
        reads = await self._status_reads(line_counts)
        if reads is None:
            return GitStatus(error="not a git repository")
        status_out, remote_text, numstat, origin_has_branch = reads

        branch, upstream, ahead, behind = None, None, 0, 0

        # File list comes from the same ``status_out`` above. ``--untracked-files=all``
        # lists each untracked file individually instead of collapsing a wholly-
        # untracked directory into a single ``dir/`` entry — otherwise a new file
        # like ``marketing/workflows/.../workflow.md`` is hidden behind ``marketing/``.
        files: list[GitStatusFile] = []
        unmerged: list[str] = []
        for line in status_out.splitlines():
            if line.startswith("## "):
                branch, upstream, ahead, behind = self._parse_branch_header(line)
                continue
            if len(line) < 4:
                continue
            x = line[0]  # staged status char
            y = line[1]  # unstaged status char
            # git quotes a path holding a space or a non-ASCII byte; each side of
            # a rename is quoted by itself. Unquoted here, so every per-file
            # action gets the path that is on disk.
            path_part = line[3:]

            # Handle renames: "old -> new"
            if " -> " in path_part:
                old, new = (_unquote_path(side) for side in path_part.split(" -> ", 1))
                display_path = f"{old} → {new}"
                lookup_path = new
            else:
                display_path = lookup_path = _unquote_path(path_part)
            if line[:2] in _UNMERGED_XY:
                unmerged.append(lookup_path)

            # Staged takes priority over unstaged
            if x not in (" ", "?"):
                status = x
            elif y not in (" ", "?"):
                status = y
            elif x == "?" and y == "?":
                status = "?"
            else:
                status = (x if x != " " else y) or "?"
            ins, dels = numstat.get(lookup_path, (None, None))

            files.append(
                GitStatusFile(
                    status=status,
                    path=display_path,
                    staged=x not in (" ", "?"),
                    insertions=ins,
                    deletions=dels,
                )
            )

        remote_url = remote_text or None
        if remote_url:
            # Credentials embedded in an https remote never leave the node.
            remote_url = re.sub(r"^(https?://)[^@/]+@", r"\1", remote_url)

        # The porcelain already listed the unmerged paths; the operation probe
        # costs spawns, so it runs only on a hint: an unmerged entry, or a
        # detached HEAD — where a stopped rebase sits even after its conflicts
        # were marked resolved.
        operation = await self._open_operation() if unmerged or branch is None else None
        conflict = GitConflict(paths=unmerged, operation=operation) if unmerged or operation else None

        candidate = None
        if branch and not upstream and remote_url:
            if origin_has_branch is None:
                candidate = await self._upstream_candidate(branch)
            elif origin_has_branch:
                candidate = f"origin/{branch}"
        return GitStatus(
            error=None,
            branch=branch,
            upstream=upstream,
            ahead=ahead,
            behind=behind,
            files=files,
            conflict=conflict,
            remote_url=remote_url,
            remote_web_url=self._remote_web_url(remote_url) if remote_url else None,
            upstream_candidate=candidate,
        )

    async def _commit_show_args(self, revision: str) -> tuple[str, ...]:
        """One immutable commit, compared with its first parent (empty tree for roots)."""
        if not re.fullmatch(r"[0-9a-fA-F]{7,64}", revision):
            raise ValueError("Expected a commit hash")
        resolved = await self._git("rev-parse", "--verify", f"{revision}^{{commit}}")
        if not resolved.ok:
            raise ValueError(resolved.stderr.strip() or "Could not read commit")
        return (
            "show",
            "--format=",
            "--root",
            "--diff-merges=first-parent",
            "--no-ext-diff",
            "--no-textconv",
            "--relative",
            "-M",
            resolved.stdout.strip(),
        )

    async def _get_commit_status(self, revision: str, *, line_counts: bool) -> GitStatus:
        args = await self._commit_show_args(revision)
        probes = [self._git(*args, "--name-status", "-z", "--")]
        if line_counts:
            probes.append(self._git(*args, "--numstat", "-z", "--"))
        names, *statistics = await asyncio.gather(*probes)
        if not names.ok:
            raise ValueError(names.stderr.strip() or "Could not read commit")
        counts = {}
        if line_counts:
            stats = statistics[0]
            if not stats.ok:
                raise ValueError(stats.stderr.strip() or "Could not read commit statistics")
            entries = iter(stats.stdout.split("\0"))
            for entry in entries:
                if not entry:
                    continue
                added, removed, path = entry.split("\t", 2)
                if not path:  # -z renames carry old and new paths as separate fields.
                    next(entries)
                    path = next(entries)
                counts[path] = (
                    int(added) if added != "-" else None,
                    int(removed) if removed != "-" else None,
                )
        files = []
        entries = iter(names.stdout.split("\0"))
        for status in entries:
            if not status:
                continue
            path = next(entries)
            display_path = path
            if status[0] in ("R", "C"):
                new_path = next(entries)
                display_path = f"{path} → {new_path}"
                path = new_path
            added, removed = counts.get(path, (None, None))
            files.append(
                GitStatusFile(
                    status=status[0],
                    path=display_path,
                    insertions=added,
                    deletions=removed,
                )
            )
        return GitStatus(files=files)

    async def get_file_diff(self, file_path: str, status: str, *, revision: str | None = None) -> GitFileDiff:
        """Return a file diff in the working tree, or in a commit against its first parent.

        For untracked files (status '?') uses --no-index to show the full
        file as an addition.  For all other statuses, diffs HEAD against
        the working tree (covers both staged and unstaged changes).
        """
        if revision is not None:
            paths = file_path.split(" → ", 1) if status == "R" else [file_path]
            args = await self._commit_show_args(revision)
            diff = await self._git(*args, "--", *paths)
            if not diff.ok:
                raise ValueError(diff.stderr.strip() or "Could not read commit diff")
        elif status == "?":
            diff = await self._git("diff", "--no-index", "/dev/null", file_path)
        else:
            diff = await self._git("diff", "HEAD", "--", file_path)
        return GitFileDiff(diff=diff.stdout.rstrip("\n"))

    async def get_working_file(self, file_path: str) -> GitFileContent:
        """Full file content from the working tree, relative to ``work_dir``."""
        try:
            root = os.path.realpath(self.work_dir)
            full = os.path.realpath(os.path.join(root, file_path))
            if full != root and not full.startswith(root + os.sep):
                return GitFileContent(content="")
            with open(full, "r", encoding="utf-8", errors="replace") as f:
                return GitFileContent(content=f.read())
        except OSError:
            return GitFileContent(content="")

    # ------------------------------------------------------------------
    # Per-file revision history (scoped to a single asset file)
    # ------------------------------------------------------------------

    @staticmethod
    def _version_from_message(message: str) -> int | None:
        """Parse the running version the auto-commit hook encodes as ``v{n}``."""
        m = re.search(r"\bv(\d+)\b", message)
        return int(m.group(1)) if m else None

    def _scope_pathspec(self, file_path: str) -> tuple[str, bool]:
        """Git pathspec for this asset's revisions/diff, and whether ``--follow``
        applies. A folder-backed asset (skill — ``workdir`` IS the asset folder)
        versions and diffs across the WHOLE folder, so internal-file edits show up
        as revisions; everything else stays file-scoped. ``--follow`` (rename
        tracking) only works for a single file, so it is dropped for folder scope.
        """
        try:
            from flow_sdk.assets.scope import is_folder_asset_dir

            if is_folder_asset_dir(self.work_dir):
                return ".", False
        except Exception:  # noqa: BLE001 — scope resolution must never break the route
            logger.debug("scope-pathspec resolve failed; file-scoped", exc_info=True)
        return file_path, True

    @staticmethod
    def _status_lookup_path(path: str) -> str:
        """Path used for scope matching, taking the new side of a rename."""
        if " → " in path:
            return path.split(" → ", 1)[1]
        if " -> " in path:
            return path.split(" -> ", 1)[1]
        return path

    async def _workdir_prefix(self) -> str:
        """Repo-root-relative prefix for ``work_dir`` with a trailing slash."""
        prefix = await self._git("rev-parse", "--show-prefix")
        return prefix.stdout.strip().replace("\\", "/") if prefix.ok else ""

    @staticmethod
    def _strip_prefix(path: str, prefix: str) -> str | None:
        """Strip a repo-root prefix from a status path. None means outside scope."""
        if not prefix:
            return path
        if path == prefix.rstrip("/"):
            return ""
        if path.startswith(prefix):
            return path[len(prefix) :]
        return None

    @classmethod
    def _status_file_relative_to_workdir(cls, file: GitStatusFile, prefix: str) -> GitStatusFile | None:
        """Convert a porcelain status path from repo-root to workdir-relative."""
        if " → " in file.path:
            old, new = file.path.split(" → ", 1)
            old_rel = cls._strip_prefix(old, prefix)
            new_rel = cls._strip_prefix(new, prefix)
            if old_rel is None and new_rel is None:
                return None
            display = f"{old_rel if old_rel is not None else old} → {new_rel if new_rel is not None else new}"
        else:
            rel = cls._strip_prefix(file.path, prefix)
            if rel is None:
                return None
            display = rel
        return GitStatusFile(
            status=file.status,
            path=display,
            staged=file.staged,
            insertions=file.insertions,
            deletions=file.deletions,
        )

    async def get_asset_diff(self, file_path: str) -> GitAssetDiff:
        """Unified working-tree diff for an asset.

        Single-file assets diff just that file. Folder-backed assets diff the
        whole asset folder and include every changed file in that folder.
        """
        pathspec, _ = self._scope_pathspec(file_path)
        status = await self.get_status()
        prefix = await self._workdir_prefix()
        files = [rel for f in status.files if (rel := self._status_file_relative_to_workdir(f, prefix)) is not None]
        if pathspec != ".":
            files = [f for f in files if self._status_lookup_path(f.path).strip("./") == file_path.strip("./")]

        if await self.has_commit():
            diff = (await self._git("diff", "HEAD", "--", pathspec)).stdout.rstrip("\n")
        else:
            diff = ""

        # ``git diff HEAD`` omits untracked files. Append a no-index diff for
        # each one so the asset-level diff is complete.
        additions: list[str] = []
        for f in files:
            if f.status != "?":
                continue
            rel = self._status_lookup_path(f.path)
            d = (await self._git("diff", "--no-index", "/dev/null", rel)).stdout.rstrip("\n")
            if d:
                additions.append(d)
        if additions:
            diff = "\n".join(part for part in [diff, *additions] if part)

        return GitAssetDiff(diff=diff, files=files)

    async def get_file_revisions(self, file_path: str) -> GitRevisionList:
        """Commit history for an asset, newest first — a single file, or the whole
        folder for a folder-backed asset (skill).

        Each record carries the running ``version`` parsed from its commit
        message (encoded as ``v{n}`` by the auto-version hook). The list's
        top-level ``version`` is the newest revision's.
        """
        pathspec, follow = self._scope_pathspec(file_path)
        fmt = "--format=%H%x1f%an%x1f%aI%x1f%s"
        log_args = ["log", *(["--follow"] if follow else []), fmt, "--", pathspec]
        revisions: list[GitRevision] = []
        for line in (await self._git(*log_args)).stdout.splitlines():
            if not line.strip():
                continue
            parts = line.split("\x1f")
            if len(parts) < 4:
                continue
            hash_, author, date, message = parts[0], parts[1], parts[2], parts[3]
            revisions.append(
                GitRevision(
                    hash=hash_,
                    version=self._version_from_message(message),
                    message=message,
                    date=date,
                    author=author,
                )
            )
        current = revisions[0].version if revisions else None
        # Unpushed commits to this file. `rev-list @{u}..HEAD` exits non-zero when
        # there's no upstream — treat that (and any parse miss) as 0, so no extra
        # `rev-parse @{u}` probe is needed.
        unpushed = 0
        counted = await self._git("rev-list", "--count", "@{u}..HEAD", "--", pathspec)
        if counted.ok:
            try:
                unpushed = int(counted.stdout.strip() or "0")
            except ValueError:
                unpushed = 0
        return GitRevisionList(revisions=revisions, version=current, unpushed=unpushed)

    async def get_unpushed_files(self) -> GitUnpushedFiles:
        """Repo-relative paths touched by commits ahead of the upstream.

        `git diff @{u}..HEAD` exits non-zero when there is no upstream or no
        HEAD — treat that as "nothing unpushed" rather than an error, matching
        the tolerant `rev-list @{u}..HEAD` probe in `get_file_revisions`.
        """
        names = await self._git("diff", "--name-only", "@{u}..HEAD")
        if not names.ok:
            return GitUnpushedFiles(files=[])
        return GitUnpushedFiles(files=[line.strip() for line in names.stdout.splitlines() if line.strip()])

    async def get_unpushed_commits(self) -> GitUnpushedCommits:
        """Commits ahead of the upstream, newest first — the same range the
        status header's ``ahead`` count measures, so the list and the badge agree.

        No upstream (``@{u}`` unresolvable) is "nothing unpushed", like
        ``get_unpushed_files``.
        """
        logged = await self._git("log", "--format=%H%x1f%an%x1f%aI%x1f%s", "@{u}..HEAD")
        if not logged.ok:
            return GitUnpushedCommits(commits=[])
        commits: list[GitRevision] = []
        for line in logged.stdout.splitlines():
            parts = line.split("\x1f")
            if len(parts) < 4:
                continue
            hash_, author, date, message = parts[0], parts[1], parts[2], parts[3]
            commits.append(GitRevision(hash=hash_, message=message, date=date, author=author))
        return GitUnpushedCommits(commits=commits)

    async def compare_file_revision(self, file_path: str, commit_hash: str) -> GitFileDiff:
        """Unified diff of an asset between a past revision and the working tree —
        a single file, or the whole folder for a folder-backed asset (skill), so
        internal-file changes are shown."""
        pathspec, _ = self._scope_pathspec(file_path)
        diff = await self._git("diff", commit_hash, "HEAD", "--", pathspec)
        return GitFileDiff(diff=diff.stdout.rstrip("\n"))

    async def get_file_at(self, file_path: str, commit_hash: str) -> GitFileContent:
        """Full file content at a revision (``git show <hash>:./<file>``).

        Powers the Word-style review compare, which renders both versions as
        formatted markdown. ``commit_hash`` may be ``HEAD`` for the current side.

        The ``:./`` prefix makes git resolve ``file_path`` relative to the working
        dir (``git -C work_dir``); plain ``<rev>:<path>`` is **repo-root**-relative,
        so a basename for a file in a subdirectory would silently resolve to nothing.

        Note: ``git show`` does not follow renames, so a revision from *before* the
        file moved to its current path returns empty content (the review viewer then
        shows it as all-new — acceptable; rename-aware history is out of scope).
        """
        rel = file_path[2:] if file_path.startswith("./") else file_path
        shown = await self._git("show", f"{commit_hash}:./{rel}")
        return GitFileContent(content=shown.stdout.rstrip("\n"))

    async def restore_file(self, file_path: str, commit_hash: str) -> GitRestoreResult:
        """Check out an asset at a past revision (working-tree mutation).

        Scoped to the asset — the one file, or the whole folder for a folder-backed
        asset (skill) so its internal files are restored together; files outside the
        asset in the shared working tree are untouched. The restore itself is a
        content change, so the next save re-versions it as a fresh revision.
        """
        pathspec, _ = self._scope_pathspec(file_path)
        restored = await self._git("checkout", commit_hash, "--", pathspec)
        if not restored.ok:
            return GitRestoreResult(ok=False, message=restored.stderr.strip() or "Restore failed")
        return GitRestoreResult(ok=True, message=f"Restored to {commit_hash[:8]}")

    # ------------------------------------------------------------------
    # Per-file working-tree actions (discard / stage / unstage)
    # ------------------------------------------------------------------

    async def discard_file(self, file_path: str, status: str) -> GitRestoreResult:
        """Undo a single file's pending change, chosen by its status char.

        * ``?`` untracked → delete the file (``git clean -f``); it isn't tracked,
          so there's nothing to restore it to.
        * everything else (``M`` modified, ``D`` deleted, ``A`` added, ``R``
          renamed, …) → revert both the index and the working tree to HEAD
          (``git restore --staged --worktree``), bringing a deleted file back and
          dropping edits/staging in one shot.

        For a rename the panel hands us the **new** path (the caller strips the
        ``old → new`` display form); v1 reverts that path only — the old name may
        linger as a separate deletion until the next refresh.
        """
        if status == "?":
            done = await self._git("clean", "-f", "--", file_path)
            verb = "Deleted"
        else:
            done = await self._git("restore", "--staged", "--worktree", "--", file_path)
            verb = "Discarded changes to"
        if not done.ok:
            return GitRestoreResult(ok=False, message=done.stderr.strip() or "Discard failed")
        return GitRestoreResult(ok=True, message=f"{verb} {file_path}")

    async def discard_all(self) -> GitRestoreResult:
        """Undo every pending change under ``work_dir``: back to the last commit.

        Tracked files go back to HEAD in the index and the working tree, then
        untracked files and folders are deleted. Ignored files stay. Scoped to
        ``work_dir`` (pathspec ``.``), so a project that is a subfolder of a
        larger repository never touches its siblings. Refused while the tree is
        stuck in a conflict: that is a sync to finish or abort, not edits to drop.
        """
        stuck = await self._conflict_state()
        if stuck.open:
            return GitRestoreResult(ok=False, message=self._still_open(stuck))
        if await self.has_commit():
            reverted = await self._git("restore", "--staged", "--worktree", "--", ".")
        else:
            # No commit yet: nothing to go back to, so only take everything out of the index.
            reverted = await self._git("rm", "-r", "--cached", "--quiet", "--ignore-unmatch", "--", ".")
        if not reverted.ok:
            return GitRestoreResult(ok=False, message=_said(reverted) or "Discard failed")
        cleaned = await self._git("clean", "-fd", "--", ".")
        if not cleaned.ok:
            return GitRestoreResult(ok=False, message=_said(cleaned) or "Discard failed")
        return GitRestoreResult(ok=True, message="Discarded all changes")

    async def stage_file(self, file_path: str) -> GitRestoreResult:
        """Stage just this file (``git add -- <file>``)."""
        staged = await self._git("add", "--", file_path)
        if not staged.ok:
            return GitRestoreResult(ok=False, message=staged.stderr.strip() or "Stage failed")
        return GitRestoreResult(ok=True, message=f"Staged {file_path}")

    async def commit(self, paths: list[str] | None = None) -> GitRestoreResult:
        """Commit without pushing: every change (``paths=None``) or just ``paths``.

        Scoped commits pass the pathspec to ``git commit`` too, so anything else
        already staged stays staged and out of this commit. Refused while the
        tree is stuck in a conflict — staging would commit the markers.
        """
        stuck = await self._conflict_state()
        if stuck.open:
            return GitRestoreResult(ok=False, message=self._still_open(stuck))
        pathspec = [] if paths is None else ["--", *paths]
        added = await self._git("add", "-A", *pathspec)
        if not added.ok:
            return GitRestoreResult(ok=False, message=_said(added) or "Stage failed")
        if (await self._git("diff", "--cached", "--quiet", *pathspec)).ok:
            return GitRestoreResult(ok=True, message="Nothing to commit")
        error = await self._commit_staged(len(await self._staged(*pathspec)), pathspec)
        return GitRestoreResult(ok=error is None, message=error or "Committed")

    async def _commit_staged(self, count: int, pathspec: list[str], message: str | None = None) -> str | None:
        """Commit the index, or only what ``pathspec`` names — with ``message``, or the
        friendly "Flowpad: save changes (n files)" one. Returns an error, or None."""
        if message is None:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
            message = f"Flowpad: save changes ({count} file{'s' if count != 1 else ''}) — {stamp}"
        made = await self._git("commit", "-m", message, *pathspec)
        return None if made.ok else (_said(made) or "Commit failed")

    async def unstage_file(self, file_path: str) -> GitRestoreResult:
        """Unstage just this file (``git restore --staged -- <file>``)."""
        unstaged = await self._git("restore", "--staged", "--", file_path)
        if not unstaged.ok:
            return GitRestoreResult(ok=False, message=unstaged.stderr.strip() or "Unstage failed")
        return GitRestoreResult(ok=True, message=f"Unstaged {file_path}")

    # ------------------------------------------------------------------
    # Conflicts: ONE detector for every sync this repo does (push, pull, share,
    # task receive, dependency refresh). A sync that conflicts leaves the tree
    # as git left it for the resolve agent to finish, unless its caller says otherwise (``OnConflict``).
    # ------------------------------------------------------------------

    @staticmethod
    def _unmerged_paths(ls_files_unmerged: str) -> list[str]:
        """Distinct conflicted paths from ``git ls-files --unmerged`` output.

        Each line looks like ``<mode> <sha> <stage>\\t<path>``; collapse the
        stage entries (1/2/3) down to the unique paths, order-preserving.
        """
        paths = {
            line.split("\t", 1)[1].strip(): None
            for line in ls_files_unmerged.splitlines()
            if "\t" in line and line.split("\t", 1)[1].strip()
        }
        return list(paths)

    async def _unmerged(self) -> list[str]:
        """The paths git left unmerged — all a step that just ran needs to ask."""
        listed = await self._git("ls-files", "--unmerged")
        return self._unmerged_paths(listed.stdout) if listed.ok else []

    async def _open_operation(self) -> ConflictOperation | None:
        """The rebase, merge or cherry-pick this tree is stopped in, if any.

        Asks for the rebase's own ``onto`` file (git resolves a ref name against
        the git dir first), never ``REBASE_HEAD``: that ref outlives a finished
        rebase, and would read a clean tree as stuck forever.
        """
        probes = (
            ("rebase-merge/onto", "rebase"),
            ("rebase-apply/onto", "rebase"),
            ("MERGE_HEAD", "merge"),
            ("CHERRY_PICK_HEAD", "cherry-pick"),
        )
        found = await asyncio.gather(*(self._git("rev-parse", "-q", "--verify", ref) for ref, _ in probes))
        return next((op for (_, op), hit in zip(probes, found) if hit.ok), None)

    async def _conflict_state(self) -> GitConflict:
        """Is this tree stuck mid-conflict? Unmerged paths, and the open operation.

        A rebase whose conflicts were all marked resolved but never continued
        has no unmerged paths and is still stuck — hence the operation probe.
        """
        paths, operation = await asyncio.gather(self._unmerged(), self._open_operation())
        return GitConflict(paths=paths, operation=operation)

    # Failure classes a sync can land in. ``conflict`` is NOT one of them: only
    # ``_conflict_state`` says conflict — a rejected push with nothing unmerged
    # is a remote that moved again, which a retry fixes, not the resolver.
    @staticmethod
    def _classify_sync_error(stderr: str) -> PushKind:
        """Map raw git/transport stderr to a sync failure kind.

        One of: ``permission | no_remote | network | generic``.
        """
        s = (stderr or "").lower()
        if any(
            k in s
            for k in (
                "permission denied",
                "denied",
                "403",
                "forbidden",
                "authentication failed",
                "access rights",
                "not authorized",
                "could not read from remote repository",
            )
        ):
            return "permission"
        if any(
            k in s
            for k in (
                "does not appear to be a git repository",
                "no configured push destination",
                "no such remote",
                "'origin' does not",
                "no upstream",
            )
        ):
            return "no_remote"
        if any(
            k in s
            for k in (
                "could not resolve host",
                "connection refused",
                "connection timed out",
                "timed out",
                "network is unreachable",
                "failed to connect",
                "ssl",
            )
        ):
            return "network"
        return "generic"

    async def _sync_failure(
        self, failed: CliResult, fallback: str, on_conflict: OnConflict = OnConflict.LEAVE
    ) -> tuple[PushKind, str, list[str]]:
        """``(kind, message, conflicted)`` for a failed rebase/push/pull step."""
        paths = await self._unmerged()
        if paths:
            if on_conflict is not OnConflict.LEAVE:
                await self._git("merge", "--abort")
            return "conflict", f"Merge conflict while syncing with the remote. Conflicted: {_listed(paths)}", paths
        said = _said(failed)
        return self._classify_sync_error(said), said or fallback, []

    async def _autostash_clash(self, theirs: str) -> tuple[str, list[str]] | None:
        """``(message, paths)`` when re-applying an autostash conflicted —
        which git reports with exit 0, so only the unmerged paths tell."""
        paths = await self._unmerged()
        if not paths:
            return None
        return f"Your unsaved edits conflict with {theirs}. Conflicted: {_listed(paths)}", paths

    @staticmethod
    def _still_open(stuck: GitConflict) -> str:
        return f"An earlier sync is still waiting to be merged. Conflicted: {stuck.describe()}"

    async def _names(self, verb: str, *args: str) -> list[str]:
        # ``-z``: names verbatim; git quotes a non-ASCII one otherwise, and it would read as missing.
        listed = await self._git(verb, "-z", *args)
        return [name for name in listed.stdout.split("\0") if name] if listed.ok else []

    async def _staged(self, *flags: str) -> list[str]:
        return await self._names("diff", "--cached", "--name-only", "--no-renames", *flags)

    @staticmethod
    def _under(names: Iterable[str]) -> set[str]:
        """``names`` and every folder that holds one: what a caller may call them by."""
        return {prefix for name in names for prefix in (name, *(str(p) for p in PurePosixPath(name).parents))}

    # ------------------------------------------------------------------
    # Greedy "non-tech" push: stage → commit → fetch + bring the remote in → push
    # ------------------------------------------------------------------

    async def push(
        self,
        paths: list[str] | None = None,
        message: str | None = None,
        *,
        on_conflict: OnConflict = OnConflict.LEAVE,
    ) -> GitPushResult:
        """Stage, commit, sync with the remote, and push.

        ``paths=None`` stages everything — the footer's one-click Publish.
        ``paths`` stages and commits ONLY those paths, so a caller publishing a
        couple of known files out of a tree it does not own never sweeps in
        someone else's dirty or staged work.

        A conflict (``kind="conflict"``) is left in place for the resolve agent
        (or as ``on_conflict`` says), and a tree already stuck in one is refused
        before anything is staged — staging over conflict markers would commit them.
        """
        if not await self.is_init():
            return GitPushResult(ok=False, kind="no_repo", branch=None, message="Not a git repository")
        branch = await self.get_branch() or "HEAD"
        warning: str | None = None
        committed, sha = False, None

        def result(kind: PushKind, msg: str, conflicted: list[str] | None = None) -> GitPushResult:
            return GitPushResult(
                ok=kind in ("pushed", "nothing"),
                kind=kind,
                branch=branch,
                message=msg,
                conflicted=conflicted or [],
                committed=committed,
                sha=sha,
                warning=warning,
            )

        stuck = await self._conflict_state()
        if stuck.open:
            return result("conflict", self._still_open(stuck), stuck.paths)

        # 1. Stage — everything, or exactly the given paths.
        pathspec: list[str] = []
        if paths is None:
            await self._git("add", "-A")
            ours = await self._staged()
        else:
            # Asked of git, not the filesystem, so it holds on any compute node: a path is there when git lists it
            # (or something under it) as tracked or untracked — a tracked file deleted from disk still is.
            listed = self._under(await self._names("ls-files", "--cached", "--others", "--exclude-standard"))
            # A deletion already staged is in neither list, and there is nothing left to add: it is only committed.
            deleted = self._under(await self._staged("--relative", "--diff-filter=D"))
            wanted = {path: path.rstrip("/") for path in paths}
            to_add = [path for path, name in wanted.items() if name in listed]
            missing = [path for path, name in wanted.items() if name not in listed and name not in deleted]
            if len(missing) == len(wanted):
                return result("generic", f"none of the given paths exist in {self.work_dir}: {_some(missing)}")
            if missing:
                warning = f"not found, so not committed: {_some(missing)}"
            if to_add:
                async with self._pathspec_file(to_add) as added:
                    staging = await self._git("add", *added)
                if not staging.ok:
                    return result("generic", _said(staging) or "Could not stage the changes")
            named = set(wanted.values())
            ours = [name for name in await self._staged("--relative") if named & self._under([name])]
            # Someone else's staged work stays staged: only then are ours named to the commit. It reads a named path
            # from disk, so a file taken out of git but kept on disk would come back: that one waits.
            if ours and len(ours) < len(await self._staged()):
                kept = [
                    name
                    for name in ours
                    if name not in listed and await self._folder.executor.exists(f"{self.work_dir}/{name}")
                ]
                if kept:
                    warning = f"still on disk, so its removal was not committed: {_some(kept)}"
                pathspec = ours = [name for name in ours if name not in kept]

        # 2. Anything staged — of OURS?
        has_staged = bool(ours)

        # Upstream presence + how far ahead we already are.
        has_upstream = (await self._git("rev-parse", "--abbrev-ref", "@{u}")).ok
        ahead = 0
        if has_upstream:
            counted = await self._git("rev-list", "--count", "@{u}..HEAD")
            if counted.ok:
                try:
                    ahead = int(counted.stdout.strip() or "0")
                except ValueError:
                    ahead = 0

        # 3. Nothing to do: no staged changes and nothing un-pushed. A scoped
        #    push with nothing of its own to commit stops here too — it must not
        #    publish commits it did not make.
        if not has_staged and (paths is not None or (has_upstream and ahead == 0)):
            return result("nothing", "Nothing to push")

        # 4. Commit, with the caller's message or a friendly, non-technical one.
        if has_staged:
            if pathspec:
                async with self._pathspec_file(pathspec) as only:
                    error = await self._commit_staged(len(ours), only, message)
            else:
                error = await self._commit_staged(len(ours), [], message)
            if error:
                return result("generic", error)
            committed = True
            sha = (await self._git("rev-parse", "HEAD")).stdout.strip() or None

        # 5–6. Sync with the remote, then push.
        return result(
            *await self._sync_and_push(branch, has_upstream, scoped=paths is not None, on_conflict=on_conflict)
        )

    async def push_commits(self, *, on_conflict: OnConflict = OnConflict.LEAVE) -> GitPushResult:
        """Push the commits already made — stage and commit NOTHING.

        The share's "push" fix: the shared asset is committed but not on the
        remote, and the rest of the tree may hold the person's unrelated work,
        which must not be swept in. Same sync + push as :meth:`push`.
        """
        if not await self.is_init():
            return GitPushResult(ok=False, kind="no_repo", branch=None, message="Not a git repository")
        branch = await self.get_branch() or "HEAD"
        stuck = await self._conflict_state()
        if stuck.open:
            return GitPushResult(
                ok=False, kind="conflict", branch=branch, message=self._still_open(stuck), conflicted=stuck.paths
            )
        has_upstream = (await self._git("rev-parse", "--abbrev-ref", "@{u}")).ok
        kind, msg, conflicted = await self._sync_and_push(branch, has_upstream, scoped=True, on_conflict=on_conflict)
        sha = (await self._git("rev-parse", "HEAD")).stdout.strip() or None
        return GitPushResult(
            ok=kind in ("pushed", "nothing"), kind=kind, branch=branch, message=msg, conflicted=conflicted, sha=sha
        )

    async def publish_tree(self, files: str, *, branch: str, message: str, tag: str, tag_message: str) -> GitPushResult:
        """Make the folder ``files`` the next commit of ``branch`` on the remote, tagged ``tag``, in ONE push.

        The checkout is not touched: HEAD, the index, the working tree and the person's branches stay as they
        are. The commit is written through an index of its own and only its hash is pushed, so ``branch`` never
        has to exist here. A tag the remote already has is never moved: with these same files it is ``nothing``, so
        publishing again after a push whose answer was lost is not a second release.
        """

        def result(kind: PushKind, said: str, sha: str | None = None) -> GitPushResult:
            return GitPushResult(ok=kind in ("pushed", "nothing"), kind=kind, branch=branch, message=said, sha=sha)

        tracking, tag_ref = f"refs/remotes/origin/{branch}", f"refs/tags/{tag}"
        listed = await self._git("ls-remote", "origin", f"refs/heads/{branch}", tag_ref)
        if not listed.ok:
            return result(self._classify_sync_error(_said(listed)), _said(listed) or "Could not reach the remote")
        there = [ref for ref in (f"refs/heads/{branch}", tag_ref) if ref in listed.stdout]
        if there:
            fetched = await self._git(
                "fetch", "origin", *(f"+{ref}:{tracking if ref != tag_ref else ref}" for ref in there)
            )
            if not fetched.ok:
                return result(self._classify_sync_error(_said(fetched)), _said(fetched))
        git_dir = (await self._git("rev-parse", "--absolute-git-dir")).stdout.strip()
        index = f"{git_dir}/flowpad-{uuid4().hex}.index"
        identity = await self._fallback_identity()
        env = {**(identity or {}), "GIT_INDEX_FILE": index}
        try:
            # The bytes go in as they are: no line-ending conversion, no ignore rule of this machine.
            added = await self._git(
                "-C",
                files,
                "-c",
                "core.autocrlf=false",
                f"--git-dir={git_dir}",
                f"--work-tree={files}",
                "add",
                "-A",
                "-f",
                ".",
                env=env,
            )
            tree = await self._git("write-tree", env=env) if added.ok else added
        finally:
            await self._remove_scratch(index)
        if not tree.ok:
            return result("generic", _said(tree) or "Could not write the release")
        if tag_ref in there:
            same = (await self._git("rev-parse", f"{tag_ref}^{{tree}}")).stdout.strip() == tree.stdout.strip()
            return result(
                *(
                    ("nothing", f"{tag} is already there")
                    if same
                    else ("generic", f"{tag} is already there, with other files")
                )
            )
        parent = ["-p", tracking] if there else []
        commit = await self._git("commit-tree", tree.stdout.strip(), *parent, "-m", message, env=env)
        if not commit.ok:
            return result("generic", _said(commit) or "Could not write the release")
        sha = commit.stdout.strip()
        # A tag of a push that never landed is this method's own leftover, so it may be replaced.
        tagged = await self._git("tag", "-f", "-a", tag, sha, "-m", tag_message, env=identity)
        if not tagged.ok:
            return result("generic", _said(tagged) or "Could not tag the release")
        pushed = await self._git("push", "--atomic", "origin", f"{sha}:refs/heads/{branch}", tag_ref)
        if not pushed.ok:
            await self._git("tag", "-d", tag)
            kind, said, _ = await self._sync_failure(pushed, "Push failed")
            return result(kind, said)
        await self._git("update-ref", tracking, sha)
        return result("pushed", "Pushed", sha)

    async def _bring_in(self, upstream: str, on_conflict: OnConflict = OnConflict.LEAVE) -> CliResult | None:
        """Bring ``upstream`` into HEAD; ``None`` when HEAD already holds it.

        Nothing new on the remote is no sync at all. Unpushed history that holds
        a merge is merged, never rebased: a rebase drops the merge and replays
        the commits under it, so the conflicts it settled come back one by one.
        """
        if (await self._git("merge-base", "--is-ancestor", upstream, "HEAD")).ok:
            return None
        if on_conflict is not OnConflict.LEAVE:
            return await self._merge_whole(upstream, on_conflict)
        if (await self._git("rev-list", "--merges", "--max-count=1", f"{upstream}..HEAD")).stdout.strip():
            return await self._git("merge", "--autostash", "--no-edit", upstream, env=await self._fallback_identity())
        return await self._git("rebase", "--autostash", upstream)

    async def _merge_whole(self, upstream: str, on_conflict: OnConflict) -> CliResult:
        """Merge ``upstream`` or nothing at all. Never a rebase (one step of it could not be undone alone) and never a
        stash: it may run with nobody watching, so a file edited here that the merge would write over stops it instead."""
        side = {OnConflict.MINE: "ours", OnConflict.THEIRS: "theirs"}.get(on_conflict)
        identity = await self._fallback_identity()
        flags = ["-X", side] if side else []
        merged = await self._git("merge", "--no-edit", "--allow-unrelated-histories", *flags, upstream, env=identity)
        if merged.ok or not side or not (paths := await self._unmerged()):
            return merged
        for path in paths:  # what no line decides: one side deleted the file the other changed
            kept = await self._git("checkout", f"--{side}", "--", path)
            await self._git(*(("add",) if kept.ok else ("rm", "-qf")), "--", path)
        return await self._git("commit", "--no-edit", env=identity)

    async def _sync_and_push(
        self, branch: str, has_upstream: bool, *, scoped: bool, on_conflict: OnConflict = OnConflict.LEAVE
    ) -> tuple[PushKind, str, list[str]]:
        """Bring the remote in (so the push fast-forwards), then push —
        never forced. ``scoped``: the rest of the tree may be dirty, so the
        autostash may have something to put back."""
        # --autostash: a scoped push leaves the rest of the tree dirty.
        if has_upstream:
            # Fetch into the tracking ref and sync with IT — never ``git pull``,
            # which reads the shared FETCH_HEAD file: any other fetch in this
            # .git at that moment makes it fail ("Cannot rebase onto multiple
            # branches").
            tracking = f"refs/remotes/origin/{branch}"
            synced = await self._git("fetch", "origin", f"+refs/heads/{branch}:{tracking}")
            if synced.ok:
                synced = await self._bring_in(tracking, on_conflict) or synced
            if not synced.ok and "couldn't find remote ref" not in _said(synced):
                return await self._sync_failure(synced, "Could not sync with the remote", on_conflict)
            # Only a scoped push leaves anything for the autostash to put back.
            clash = await self._autostash_clash("the remote's changes") if scoped else None
            if clash:
                return ("conflict", *clash)

        # Push (set upstream when the branch is new on the remote).
        push_args = ["push", "origin", branch] if has_upstream else ["push", "-u", "origin", branch]
        pushed = await self._git(*push_args)
        if not pushed.ok:
            return await self._sync_failure(pushed, "Push failed")
        return ("pushed", "Pushed", [])

    # ------------------------------------------------------------------
    # Remote side: fetch (refresh `behind`) and pull
    # ------------------------------------------------------------------

    async def _upstream_candidate(self, branch: str) -> str | None:
        candidate = f"origin/{branch}"
        exists = await self._git("show-ref", "--verify", "--quiet", f"refs/remotes/{candidate}")
        return candidate if exists.ok else None

    async def set_upstream(self, branch: str) -> GitStatus:
        """Adopt the known origin branch, never publish or alter commits."""
        current = await self.get_branch()
        if not branch or current != branch:
            return GitStatus(error="The current branch changed. Refresh and try again.")
        if (await self._git("rev-parse", "--abbrev-ref", "@{u}")).ok:
            return await self.get_status()
        candidate = await self._upstream_candidate(branch)
        if not candidate:
            return GitStatus(error="No matching origin branch is known. Fetch and try again.")
        result = await self._git("branch", f"--set-upstream-to={candidate}", "--", branch)
        if not result.ok:
            return GitStatus(error=result.stderr or "Could not set upstream")
        return await self.get_status()

    async def fetch(self) -> GitStatus:
        """Fetch the upstream's remote, then answer with the status.

        ``get_status`` never touches the network, so its ``behind`` is only as
        fresh as the last fetch. This is the one call that refreshes it. A
        failed fetch returns the local status with ``error`` set, so stale
        tracking refs cannot masquerade as a successful refresh.
        """
        if (await self._git("rev-parse", "--abbrev-ref", "@{u}")).ok:
            fetched = await self._git("fetch", "--quiet")
            if not fetched.ok:
                status = await self.get_status()
                status.error = "Could not fetch remote updates"
                return status
        return await self.get_status()

    async def pull(
        self, branch: str | None = None, *, commit: str | None = None, on_conflict: OnConflict = OnConflict.LEAVE
    ) -> GitPullResult:
        """Bring the upstream's commits in: fetch, then rebase (or merge, see ``_bring_in``).

        Uncommitted work is stashed around the sync and put back, so a pull
        never asks the user to commit first. A conflict is left in place for
        the resolve agent, exactly as ``push`` leaves one.

        ``branch`` names the branch the caller expects to be on; a tree checked
        out on another one is refused rather than merged into the wrong branch.

        ``commit`` is what to bring in instead of the upstream: one already
        fetched here, whatever repository it came from.
        """
        if not await self.is_init():
            return GitPullResult(ok=False, kind="no_repo", branch=None, message="Not a git repository")
        current = await self.get_branch()
        if branch and current != branch:
            return GitPullResult(
                ok=False,
                kind="generic",
                branch=current,
                message=f"This folder is on {current or 'a detached HEAD'}, not {branch}. Switch to {branch} first.",
            )
        stuck = await self._conflict_state()
        if stuck.open:
            return GitPullResult(
                ok=False, kind="conflict", branch=current, message=self._still_open(stuck), conflicted=stuck.paths
            )
        if not commit and not (await self._git("rev-parse", "--abbrev-ref", "@{u}")).ok:
            return GitPullResult(
                ok=False, kind="no_remote", branch=current, message="No upstream is configured for this branch"
            )
        before = (await self._git("rev-parse", "HEAD")).stdout.strip()
        # Fetch, then sync with the upstream ref — not ``git pull``, which
        # reads the shared FETCH_HEAD (see ``_sync_and_push``).
        pulled = await self._git("rev-parse", commit) if commit else await self._git("fetch")
        if pulled.ok:
            pulled = await self._bring_in(commit or "@{upstream}", on_conflict) or pulled
        if not pulled.ok:
            kind, msg, conflicted = await self._sync_failure(pulled, "Pull failed", on_conflict)
            return GitPullResult(ok=False, kind=kind, branch=current, message=msg, conflicted=conflicted)
        # Re-applying the autostash can conflict, and git still exits 0 — the
        # pull "worked" but the user's own edits are now conflicted.
        clash = await self._autostash_clash("the pulled changes")
        if clash:
            msg, conflicted = clash
            return GitPullResult(ok=False, kind="conflict", branch=current, message=msg, conflicted=conflicted)
        after = (await self._git("rev-parse", "HEAD")).stdout.strip()
        if before == after:
            return GitPullResult(ok=True, kind="nothing", branch=current, message="Already up to date")
        return GitPullResult(ok=True, kind="pulled", branch=current, message="Pulled")

    async def _fallback_identity(self) -> Mapping[str, str] | None:
        """Flowpad's own identity (``GIT_INIT_CONFIG``) for a commit git makes on its own, when the
        machine has none configured — git refuses to commit without one. ``None`` when it has one."""
        if (await self._git("config", "user.email")).stdout.strip():
            return None
        name, email = dict(GIT_INIT_CONFIG)["user.name"], dict(GIT_INIT_CONFIG)["user.email"]
        return {
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email,
        }

    async def cherry_pick(self, commits: list[str]) -> GitPullResult:
        """Apply ``commits`` (oldest first) onto the checked-out branch with
        ``cherry-pick -x``, so each new commit names the one it came from.

        Uncommitted work is stashed around it and put back, as ``pull`` does. A
        conflict is left in place for the resolve agent (operation
        ``cherry-pick``), never aborted.
        """
        if not await self.is_init():
            return GitPullResult(ok=False, kind="no_repo", branch=None, message="Not a git repository")
        current = await self.get_branch()
        stuck = await self._conflict_state()
        if stuck.open:
            return GitPullResult(
                ok=False, kind="conflict", branch=current, message=self._still_open(stuck), conflicted=stuck.paths
            )
        if not commits:
            return GitPullResult(ok=True, kind="nothing", branch=current, message="Nothing to bring in")
        dirty = bool((await self._git("status", "--porcelain", "--untracked-files=no")).stdout.strip())
        who = await self._fallback_identity()
        if dirty and not (await self._git("stash", "push", "-q", "-m", "flowpad: cherry-pick", env=who)).ok:
            return GitPullResult(ok=False, kind="generic", branch=current, message="Could not set your edits aside")
        picked = await self._git("cherry-pick", "-x", "--allow-empty", "--keep-redundant-commits", *commits, env=who)
        if not picked.ok:
            kind, msg, conflicted = await self._sync_failure(picked, "Cherry-pick failed")
            if kind == "conflict" and dirty:
                msg += " Your own edits are kept in the stash."
            return GitPullResult(ok=False, kind=kind, branch=current, message=msg, conflicted=conflicted)
        if dirty:
            await self._git("stash", "pop", "-q")
            clash = await self._autostash_clash("the shared changes")
            if clash:
                msg, conflicted = clash
                return GitPullResult(ok=False, kind="conflict", branch=current, message=msg, conflicted=conflicted)
        return GitPullResult(ok=True, kind="picked", branch=current, message=f"Brought in {len(commits)} commit(s)")

    # ------------------------------------------------------------------
    # Dispatch — routes git-ops sub-paths to the appropriate operation
    # ------------------------------------------------------------------

    async def dispatch(self, sub: str, query_params: dict | None = None, method: str = "GET") -> "ApiResponse":
        """Route a git-ops sub-path to the appropriate git operation.

        Sub-paths:
            status              → get_status()           → GitStatus (camelCase; ?lineCounts=true adds +/-)
            unpushed-files      → get_unpushed_files()   → {files} (repo-rel, ahead of @{u})
            unpushed-commits    → get_unpushed_commits() → {commits} (ahead of @{u}, newest first)
            diff?filepath=...   → get_diff(filepath)     → GitDiffData
            branch              → get_branch()           → {branch}
            is-init             → is_init()              → {isInit}
            is-linked-worktree  → is_linked_worktree()   → {isLinkedWorktree}
            has-commit          → has_commit()           → {hasCommit}
            diff                → get_file_diff()        → {diff}  (requires ?file=&status=)
            push  (POST)        → push()                 → GitPushResult {ok, nothing, kind, branch, message, conflicted}
            push-commits (POST) → push_commits()         → GitPushResult (plain push: commits nothing)
            commit-all   (POST) → commit()               → {ok, message}  (commit everything, no push)
            commit-file  (POST) → commit([file])         → {ok, message}  (requires ?file=; no push)
            fetch (POST)        → fetch()                → GitStatus with a fresh ``behind``
            pull  (POST)        → pull()                 → GitPullResult {ok, kind, branch, message, conflicted}
            init  (POST)        → init()                 → {ok, message}  (idempotent)
            discard-file (POST) → discard_file()         → {ok, message}  (requires ?file=&status=)
            discard-all  (POST) → discard_all()          → {ok, message}  (every pending change)
            stage-file   (POST) → stage_file()           → {ok, message}  (requires ?file=)
            unstage-file (POST) → unstage_file()         → {ok, message}  (requires ?file=)
        """
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        params = query_params or {}

        if sub == "set-upstream":
            if method.upper() != "POST":
                return ApiFailResponse(message="git-ops/set-upstream requires POST", status_code=405)
            return ApiSuccessResponse(
                data=(await self.set_upstream(params.get("branch", ""))).model_dump(by_alias=True)
            )
        if sub == "push":
            if method.upper() != "POST":
                return ApiFailResponse(message="git-ops/push requires POST", status_code=405)
            return ApiSuccessResponse(data=(await self.push()).model_dump(by_alias=True))
        if sub == "push-commits":
            if method.upper() != "POST":
                return ApiFailResponse(message="git-ops/push-commits requires POST", status_code=405)
            return ApiSuccessResponse(data=(await self.push_commits()).model_dump(by_alias=True))
        if sub == "fetch":
            if method.upper() != "POST":
                return ApiFailResponse(message="git-ops/fetch requires POST", status_code=405)
            return ApiSuccessResponse(data=(await self.fetch()).model_dump(by_alias=True))
        if sub == "pull":
            if method.upper() != "POST":
                return ApiFailResponse(message="git-ops/pull requires POST", status_code=405)
            result = await self.pull()
            if result.ok and result.kind == "pulled":
                from flow_sdk.builtin.project import Project  # noqa: PLC0415
                from flow_sdk.config import ComputeProviderType  # noqa: PLC0415

                if getattr(self._compute_node, "node_provider_type", None) == ComputeProviderType.LOCAL_MACHINE:
                    project = await Project.find_by_cwd(self.work_dir)
                    if project is not None:
                        try:
                            await project.refresh_pulled_assets()
                            result.project_id = str(project.id)
                        except Exception as exc:  # noqa: BLE001 — Git succeeded; report the refresh separately
                            logger.warning("project refresh after pull failed: %s", exc, exc_info=True)
                            result.refresh_error = str(exc)
            return ApiSuccessResponse(data=result.model_dump(by_alias=True))
        if sub == "init":
            if method.upper() != "POST":
                return ApiFailResponse(message="git-ops/init requires POST", status_code=405)
            return ApiSuccessResponse(data=(await self.init()).model_dump(by_alias=True))
        if sub == "status":
            line_counts = params.get("lineCounts") in (True, "1", "true")
            try:
                result = await self.get_status(line_counts=line_counts, revision=params.get("revision"))
            except ValueError as exc:
                return ApiFailResponse(message=str(exc), status_code=400)
            return ApiSuccessResponse(data=result.model_dump(by_alias=True))
        if sub == "unpushed-files":
            return ApiSuccessResponse(data=(await self.get_unpushed_files()).model_dump(by_alias=True))
        if sub == "unpushed-commits":
            return ApiSuccessResponse(data=(await self.get_unpushed_commits()).model_dump(by_alias=True))
        if sub == "branch":
            return ApiSuccessResponse(
                data=GitCurrentBranchData(branch=await self.get_branch()).model_dump(by_alias=True)
            )
        if sub == "is-init":
            return ApiSuccessResponse(data=GitIsInitData(is_init=await self.is_init()).model_dump(by_alias=True))
        if sub == "is-linked-worktree":
            return ApiSuccessResponse(
                data=GitIsLinkedWorktreeData(is_linked_worktree=await self.is_linked_worktree()).model_dump(
                    by_alias=True
                )
            )
        if sub == "has-commit":
            return ApiSuccessResponse(
                data=GitHasCommitData(has_commit=await self.has_commit()).model_dump(by_alias=True)
            )
        if sub == "diff":
            file_path = params.get("file", "")
            status = params.get("status", "M")
            if not file_path:
                return ApiFailResponse(message="Missing required query parameter: file", status_code=400)
            try:
                result = await self.get_file_diff(file_path, status, revision=params.get("revision"))
            except ValueError as exc:
                return ApiFailResponse(message=str(exc), status_code=400)
            return ApiSuccessResponse(data=result.model_dump(by_alias=True))
        if sub == "asset-diff":
            file_path = params.get("file", "")
            if not file_path:
                return ApiFailResponse(message="Missing required query parameter: file", status_code=400)
            return ApiSuccessResponse(data=(await self.get_asset_diff(file_path)).model_dump(by_alias=True))
        if sub == "file-revisions":
            file_path = params.get("file", "")
            if not file_path:
                return ApiFailResponse(message="Missing required query parameter: file", status_code=400)
            return ApiSuccessResponse(data=(await self.get_file_revisions(file_path)).model_dump(by_alias=True))
        if sub == "revision-diff":
            file_path = params.get("file", "")
            commit_hash = params.get("hash", "")
            if not file_path or not commit_hash:
                return ApiFailResponse(message="Missing required query parameter: file and hash", status_code=400)
            return ApiSuccessResponse(
                data=(await self.compare_file_revision(file_path, commit_hash)).model_dump(by_alias=True)
            )
        if sub == "show":
            file_path = params.get("file", "")
            commit_hash = params.get("hash", "")
            if not file_path or not commit_hash:
                return ApiFailResponse(message="Missing required query parameter: file and hash", status_code=400)
            return ApiSuccessResponse(data=(await self.get_file_at(file_path, commit_hash)).model_dump(by_alias=True))
        if sub == "working-file":
            file_path = params.get("file", "")
            if not file_path:
                return ApiFailResponse(message="Missing required query parameter: file", status_code=400)
            return ApiSuccessResponse(data=(await self.get_working_file(file_path)).model_dump(by_alias=True))
        if sub == "restore-file":
            if method.upper() != "POST":
                return ApiFailResponse(message="git-ops/restore-file requires POST", status_code=405)
            file_path = params.get("file", "")
            commit_hash = params.get("hash", "")
            if not file_path or not commit_hash:
                return ApiFailResponse(message="Missing required parameter: file and hash", status_code=400)
            return ApiSuccessResponse(data=(await self.restore_file(file_path, commit_hash)).model_dump(by_alias=True))
        # Per-file working-tree mutations share the same shape: POST-only, a
        # required ``file`` param, and a GitRestoreResult-returning coroutine.
        # ``discard-file`` additionally passes the status char.
        post_file_ops = {
            "discard-file": lambda fp: self.discard_file(fp, params.get("status", "M")),
            "stage-file": lambda fp: self.stage_file(fp),
            "unstage-file": lambda fp: self.unstage_file(fp),
            "commit-file": lambda fp: self.commit([fp]),
        }
        if sub == "commit-all":
            if method.upper() != "POST":
                return ApiFailResponse(message="git-ops/commit-all requires POST", status_code=405)
            return ApiSuccessResponse(data=(await self.commit()).model_dump(by_alias=True))
        if sub == "discard-all":
            if method.upper() != "POST":
                return ApiFailResponse(message="git-ops/discard-all requires POST", status_code=405)
            return ApiSuccessResponse(data=(await self.discard_all()).model_dump(by_alias=True))
        if sub in post_file_ops:
            if method.upper() != "POST":
                return ApiFailResponse(message=f"git-ops/{sub} requires POST", status_code=405)
            file_path = params.get("file", "")
            if not file_path:
                return ApiFailResponse(message="Missing required parameter: file", status_code=400)
            return ApiSuccessResponse(data=(await post_file_ops[sub](file_path)).model_dump(by_alias=True))
        return ApiFailResponse(message=f"Unknown git-ops sub-path: '{sub}'", status_code=404)


def _listed(paths: list[str]) -> str:
    return ", ".join(paths) or "see git status"


def _some(paths: list[str]) -> str:
    """The first few of ``paths``, and how many more there are."""
    return ", ".join(paths[:5]) + (f" and {len(paths) - 5} more" if len(paths) > 5 else "")


def _said(result: CliResult) -> str:
    """What a failed git call said: stderr, else stdout (``commit`` reports
    "nothing to commit" there), stripped."""
    return result.stderr.strip() or result.stdout.strip()
