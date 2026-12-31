"""Unified worker history surface for the "Recent Sessions" UI.

Per-worker providers collect sessions from each
agent's native history source. ``get_worker_history`` merges, deduplicates,
sorts and caps the combined list so the frontend can render it from a single
response.

The ``agentic_process_id`` baked onto each row is sourced from the live
``AgenticProcess`` entity store (not the on-disk fs record). That guarantees
the id resolves via ``AgenticProcess.getById`` on the client — no split-brain
between the list endpoint and the click-time entity fetch.

Adding a new worker is a one-line addition to ``WORKER_HISTORY_PROVIDERS``.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from enum import Enum
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Optional

from pydantic import BaseModel, Field

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.fs_store.indexer.roots import load_project_mounts
from flow_sdk.utils.loop_locks import SharedReads

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess

logger = logging.getLogger(__name__)


# Worker-history walks a user-owned, potentially multi-gigabyte transcript
# corpus. Keep that blocking/GIL-heavy work out of asyncio's shared executor:
# overlapping Vibe (limit=10) and Chats (limit=50) requests otherwise fan out
# eight scans, delaying unrelated bootstrap work even after the browser cancels
# its waiters. One owned lane also keeps the per-session cache single-writer.
_WORKER_HISTORY_MAX_WORKERS = 1
_WORKER_HISTORY_EXECUTOR = ThreadPoolExecutor(
    max_workers=_WORKER_HISTORY_MAX_WORKERS,
    thread_name_prefix="worker-history",
)


async def _run_worker_history_blocking(fn: Callable[..., Any], *args: object) -> Any:
    """Run one native-history collector on worker-history's bounded lane."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_WORKER_HISTORY_EXECUTOR, partial(fn, *args))


# Claude/codex/copilot all append bookkeeping lines on resume/attach
# (``mode`` / ``permission-mode`` for Claude; ``token_count`` / ``shutdown``
# for the others). Those lines bump the file mtime without representing real
# user activity, so a session untouched for days reads as "just now" if the row
# uses mtime. Derive "last active" from the last line that actually carries a
# content ``timestamp`` instead. Tail-only read keeps this cheap across the
# whole candidate slice; the mtime fallback covers the rare case where the
# final message is larger than the tail window (mtime is the best signal then).
_LAST_TS_TAIL_BYTES = 65536


def _last_content_timestamp(path: Path, mtime: float) -> datetime:
    """Last in-content ``timestamp`` for a worker JSONL, falling back to mtime."""
    import json  # noqa: PLC0415

    try:
        with open(path, "rb") as fh:
            size = fh.seek(0, 2)  # seek to end → file size, no extra stat()
            if size > _LAST_TS_TAIL_BYTES:
                fh.seek(-_LAST_TS_TAIL_BYTES, 2)
                chunk = fh.read()
                # First line is likely truncated mid-JSON; drop it.
                chunk = chunk.split(b"\n", 1)[1] if b"\n" in chunk else b""
            else:
                fh.seek(0)
                chunk = fh.read()
        for line in reversed(chunk.split(b"\n")):
            line = line.strip()
            if not line or b"timestamp" not in line:
                continue
            try:
                raw = json.loads(line)
            except Exception:
                continue
            dt = _coerce_datetime(raw.get("timestamp"))
            if dt:
                return dt
    except OSError:
        pass
    return datetime.fromtimestamp(mtime, tz=timezone.utc)


class WorkerType(str, Enum):
    CLAUDE = "claude"
    CODEX = "codex"
    COPILOT = "copilot"
    OPENCODE = "opencode"
    DEEPAGENTS = "deepagents"


class WorkerHistoryEntry(BaseModel):
    worker_type: WorkerType
    worker_id: str
    project_id: Optional[str] = None
    project_name: Optional[str] = None
    project_cwd: Optional[str] = None
    last_active_time: datetime
    name: Optional[str] = None
    last_prompt: Optional[str] = None
    git_branch: Optional[str] = None
    message_count: Optional[int] = None
    agentic_process_id: Optional[str] = None
    # Epoch-ms open-recency stamp of the backing AgenticProcess entity (the
    # generic ``activate`` action fired on every open). ``last_active_time`` is
    # transcript CONTENT recency only; clients that sort by "last active OR
    # last opened" take max(last_active_time, last_active_at).
    last_active_at: Optional[int] = None
    # Where the scan found the transcript: naming reads it there instead of searching every project folder.
    transcript_path: Optional[Path] = Field(None, exclude=True)


ProcessIndex = dict[str, tuple[str, Optional[str], Optional[int]]]
# A provider may be asked to restrict its disk walk to a set of project_ids
# (the active scope). ``None`` means "no scope" → the legacy global top-N walk.
ScopeProjectIds = Optional[set[str]]
WorkerHistoryProvider = Callable[
    [int, ProcessIndex, ScopeProjectIds, Optional[dict[str, str]]],
    Awaitable[list[WorkerHistoryEntry]],
]


def _is_uuid_like(s: Optional[str]) -> bool:
    if not s:
        return False
    try:
        uuid.UUID(s)
        return True
    except (ValueError, AttributeError):
        return False


def _basename(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    name = Path(path.rstrip("/\\")).name
    return name or None


# Encoded-name prefixes for cwd paths that produce throwaway sessions: pytest
# tmpdirs, file-op-e2e fixtures, flow-cli scratch sessions. They flood the
# top-N-by-mtime slice during a QA cycle and crowd out real user work.
_SCRATCH_ENCODED_PREFIXES: tuple[str, ...] = (
    "-private-var-folders-",
    "-var-folders-",
    "-private-tmp-",
    "-tmp-",
    "-history-merge-test-",  # ui/tests/long_tests/history_merge.test.ts fixtures
    f"-Users-{Path.home().name}--flow-sessions-",
    f"-Users-{Path.home().name}--flow-dev-records-workflow-",
)

# Same set keyed by absolute path — applied to codex sessions whose dir layout
# is date-sharded, so we only know the cwd after parsing the rollout envelope.
_SCRATCH_CWD_PREFIXES: tuple[str, ...] = (
    "/private/var/folders/",
    "/var/folders/",
    "/private/tmp/",
    "/tmp/",
    f"{Path.home()}/.flow/sessions/",
    f"{Path.home()}/.flow/dev/records/workflow/",
)


def _is_scratch_encoded_dir(encoded_name: str) -> bool:
    return any(encoded_name.startswith(p) for p in _SCRATCH_ENCODED_PREFIXES)


def _is_scratch_cwd(cwd: Optional[str]) -> bool:
    if not cwd:
        return False
    return any(cwd.startswith(p) for p in _SCRATCH_CWD_PREFIXES)


def _pick_name(
    *,
    custom_title: Optional[str],
    slug: Optional[str],
    display: Optional[str],
    session_id: str,
) -> Optional[str]:
    """A real session title — never the last user prompt.

    The prompt is returned separately via ``_pick_last_prompt`` so the UI can
    render name + prompt as distinct lines.
    """
    for cand in (custom_title, slug, display):
        if not cand:
            continue
        v = cand.strip()
        if not v or v == session_id or _is_uuid_like(v):
            continue
        return f"{v[:80]}…" if len(v) > 80 else v
    return None


def _pick_last_prompt(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    v = value.strip()
    if not v:
        return None
    return f"{v[:120]}…" if len(v) > 120 else v


def _project_id_for(
    cwd: Optional[str],
    encoded: Optional[str],
    cwd_to_pid: Optional[dict[str, str]] = None,
) -> Optional[str]:
    """The owning project's entity id for a session cwd.

    When ``cwd_to_pid`` (canonical cwd → entity id) resolves the cwd, returns the
    real Project **entity** id — so entries match the ids clients send and bucket
    by one key per project. Falls back to the path-derived record **alias**
    (``uuid5(DNS, "project:"+cwd)`` == ``Project.derive_id_for_path``) when no
    Project entity exists for the cwd, and to the encoded form when there's no cwd.
    """
    if cwd:
        if cwd_to_pid:
            from flow_sdk.fs_store.path_utils import canonical_posix_path  # noqa: PLC0415
            rid = cwd_to_pid.get(canonical_posix_path(cwd))
            if rid:
                return rid
        # DIVERGENT (deliberately left alone): unlike ``Project.derive_id_for_path``
        # this does NOT canonicalize, so a non-canonical cwd yields an id that
        # matches no project row. Canonicalizing here would CHANGE values for
        # whatever it currently matches, so it needs a migration, not a tidy-up.
        return mint_uuid(f"project:{cwd}", namespace=uuid.NAMESPACE_DNS)
    if encoded:
        # A separate key space (encoded dir name), not the cwd formula.
        return mint_uuid(f"project:{encoded}", namespace=uuid.NAMESPACE_DNS)
    return None


def _coerce_datetime(value: object) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        ts = value / 1000 if value > 1e12 else value
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _normalize_worker_type(wt: object) -> WorkerType:
    """Map AgenticProcess.worker_type (flowpad_types enum) → local WorkerType.

    The entity's enum carries ``claude_code``/``unsecured_claude``/``codex``
    etc.; the UI surface distinguishes claude/codex/copilot. None defaults
    to claude — matches ``AgenticProcess.spawn``'s legacy default.
    """
    if wt is None:
        return WorkerType.CLAUDE
    val = (wt.value if hasattr(wt, "value") else str(wt)).lower()
    if "codex" in val:
        return WorkerType.CODEX
    if "copilot" in val:
        return WorkerType.COPILOT
    if val == WorkerType.OPENCODE.value:
        return WorkerType.OPENCODE
    return WorkerType.CLAUDE


def _build_agentic_process_index(processes: list["AgenticProcess"]) -> ProcessIndex:
    """Map ``session_id → (agentic_process_id, name, last_active_at)`` from
    live entity rows.

    Whatever ends up in this index is openable via ``AgenticProcess.getById``
    on the client — by construction, since we sourced it from the same store.
    ``last_active_at`` (epoch-ms, the ``activate`` open stamp) rides along so
    worker-history rows can expose open-recency next to transcript recency.
    """
    index: ProcessIndex = {}
    for proc in processes:
        sid = proc.session_id
        if not sid or sid in index:
            continue
        raw_name = getattr(proc, "name", None)
        name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None
        last_active_at = getattr(proc, "last_active_at", None)
        index[sid] = (proc.id, name, last_active_at if isinstance(last_active_at, int) else None)
    return index


# history.jsonl path -> (inode, bytes read, session_id -> latest display). The file is append-only: each call
# reads only what was appended since; a new inode or a shorter file starts over.
_HISTORY_INDEX: dict[str, tuple[int, int, dict[str, str]]] = {}


def _build_history_latest_prompt_index() -> dict[str, str]:
    """Map ``session_id → most-recent display string`` from ``~/.claude/history.jsonl``.

    Used as a fallback for the display name when a session has no ``custom_title``,
    ``slug`` or ``last_user_message`` of its own. Runs on the history lane, the index's
    only writer; callers only read it.
    """
    import json

    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    try:
        history_path = get_instance_settings().claude_history_path
        st = history_path.stat()
    except Exception as e:  # noqa: BLE001 — no settings or no file: no fallback names
        logger.debug("[worker_history] no claude history: %s", e)
        return {}
    key = str(history_path)
    cached = _HISTORY_INDEX.get(key)
    if cached is None or cached[0] != st.st_ino or st.st_size < cached[1]:
        cached = (st.st_ino, 0, {})
    inode, offset, index = cached
    if st.st_size > offset:
        try:
            with open(history_path, "rb") as fh:
                fh.seek(offset)
                for line in fh:
                    if not line.endswith(b"\n"):
                        break  # a half-written last line waits for the next call
                    offset += len(line)
                    try:
                        raw = json.loads(line)
                    except ValueError:
                        continue
                    sid = raw.get("sessionId", "") or ""
                    disp = raw.get("display", "") or ""
                    if sid and disp:
                        index[sid] = disp  # newest wins (ascending iteration)
        except OSError as e:
            logger.debug("[worker_history] history read failed: %s", e)
    _HISTORY_INDEX[key] = (inode, offset, index)
    return index


#: Transcript path -> the ``cwd`` in its head, which is written once: a scoped list asks for one per folder.
_TRANSCRIPT_CWD: dict[Path, str] = {}


def _claude_dir_cwd(path: Path) -> Optional[str]:
    """The ``cwd`` recorded in a Claude session's envelope head — cheap (no
    content parse). All sessions in a ``~/.claude/projects/<enc>/`` directory
    share one cwd, so one peek maps the whole directory to a project_id."""
    from flow_sdk.assets.types.claude_sessions import _iter_head_json

    cwd = _TRANSCRIPT_CWD.get(path)
    if cwd is None:
        try:
            cwd = next((raw["cwd"] for raw in _iter_head_json(path) if raw.get("cwd")), None)
        except Exception:  # noqa: BLE001
            return None
        if cwd:
            _TRANSCRIPT_CWD[path] = cwd
    return cwd


def _open_history_cache():
    """Instance-scoped :class:`WorkerSessionStatsCache`, or None if settings are
    unavailable — collectors then run fully uncached. Never raises."""
    try:
        from flow_sdk.builtin.worker_history_cache import WorkerSessionStatsCache  # noqa: PLC0415
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        return WorkerSessionStatsCache(get_instance_settings().worker_history_cache_path)
    except Exception as e:  # noqa: BLE001 — cache is best-effort by contract
        logger.debug("[worker_history] cache unavailable: %s", e)
        return None


# Candidate tuples carry the full stat snapshot: (mtime, path, mtime_ns, size).
# mtime keeps the existing sort/fallback semantics; (mtime_ns, size) are the
# cache validators — a payload is served only while the file is byte-identical
# to when it was parsed.
_Candidate = tuple[float, Path, int, int]


def _cache_lookup(cache, candidates: list[_Candidate]) -> dict[str, dict]:
    """Batched cache read for a finalized candidate slice. ``{}`` when uncached."""
    if cache is None or not candidates:
        return {}
    return cache.get_many([(str(p), mns, sz) for _, p, mns, sz in candidates])


def _cache_store(cache, pending: list[tuple[str, int, int, str, dict]]) -> None:
    if cache is not None and pending:
        cache.put_many(pending)


def _payload_last_active(payload: dict, mtime: float) -> datetime:
    return _coerce_datetime(payload.get("last_content_ts")) or datetime.fromtimestamp(
        mtime, tz=timezone.utc
    )


def _collect_claude_entries_sync(
    limit: int, process_index: ProcessIndex, project_ids: ScopeProjectIds = None,
    cwd_to_pid: Optional[dict[str, str]] = None,
) -> list[WorkerHistoryEntry]:
    """Blocking body of ``get_claude_worker_history``. Runs on the history lane."""
    from flow_sdk.instance_settings import get_instance_settings

    projects_dir = get_instance_settings().claude_projects_dir
    if not projects_dir.is_dir():
        return []

    scoped = project_ids is not None

    # Stat every JSONL, sort by mtime desc, keep the top ``over_fetch``.
    # Skip scratch encoded dirs (tmp/var-folders/flow-sessions) at walk time so
    # transient test sessions don't crowd real user work out of the slice.
    #
    # When a scope is given we must NOT apply a global mtime truncation — that
    # is exactly what hid an under-active project's sessions behind busier ones.
    # Claude groups every project's sessions in one directory, so we resolve
    # each directory to its project_id (one envelope-head peek per dir) and keep
    # only the matching directories, then take that project's most-recent
    # ``limit`` files. Cost stays bounded: we never parse non-matching dirs.
    candidates: list[_Candidate] = []
    for proj_dir in projects_dir.iterdir():
        # The name first: thousands of scratch folders need no disk call.
        if _is_scratch_encoded_dir(proj_dir.name) or not proj_dir.is_dir():
            continue
        dir_files: list[_Candidate] = []
        for jsonl in proj_dir.glob("*.jsonl"):
            try:
                st = jsonl.stat()
                dir_files.append((st.st_mtime, jsonl, st.st_mtime_ns, st.st_size))
            except OSError:
                continue
        if not dir_files:
            continue
        if scoped:
            newest = max(dir_files, key=lambda x: x[0])[1]
            pid = _project_id_for(_claude_dir_cwd(newest), proj_dir.name, cwd_to_pid)
            if pid not in project_ids:
                continue
            # Per-scope cap: only the newest ``limit`` files of a matched dir can
            # survive the cap downstream — parsing more would be wasted work.
            dir_files.sort(key=lambda x: -x[0])
            dir_files = dir_files[:limit]
        candidates.extend(dir_files)
    candidates.sort(key=lambda x: -x[0])
    if not scoped:
        # Each JSONL has a unique session_id, so no dedup loss. Over-fetch
        # generously so the top-N has room for project-scoped filtering on the
        # client and for sessions whose envelope parse rejects them below.
        candidates = candidates[: max(limit + 5, limit * 4 + 50)]

    history_prompt_index = _build_history_latest_prompt_index()

    result: list[WorkerHistoryEntry] = []
    seen: set[str] = set()

    from flow_sdk.fs_store.indexer.functions._claude_session_stats import read_chat_stats  # noqa: PLC0415

    cache = _open_history_cache()
    stored = cache.stored([str(p) for _, p, _, _ in candidates]) if cache is not None else {}
    pending: list[tuple[str, int, int, str, dict]] = []

    for mtime, jsonl_path, mtime_ns, size in candidates:
        validators, payload = stored.get(str(jsonl_path), (None, {}))
        if validators != (mtime_ns, size):
            try:
                # A running session's file grew since the last call: read on from where that call stopped.
                stats = read_chat_stats(jsonl_path, payload.get("resume"))
            except Exception as e:
                logger.debug("[worker_history] from_jsonl failed for %s: %s", jsonl_path, e)
                continue
            payload = {
                "session_id": stats.get("session_id") or jsonl_path.stem,
                "cwd": stats.get("cwd") or None,
                "slug": stats.get("slug") or None,
                "custom_title": stats.get("title"),
                "git_branch": stats.get("git_branch") or None,
                "message_count": stats.get("message_count") or None,
                "last_user_message": stats.get("last_user_message"),
                "last_content_ts": (
                    _coerce_datetime(stats.get("last_timestamp")) or _last_content_timestamp(jsonl_path, mtime)
                ).isoformat(),
                "resume": stats["resume"],
            }
            # Cached even when the filters below reject the row — the next
            # request then rejects it from the payload instead of re-parsing.
            pending.append((str(jsonl_path), mtime_ns, size, "claude", payload))

        sid = payload.get("session_id")
        if not sid or sid in seen:
            continue
        seen.add(sid)

        cwd = payload.get("cwd") or None
        if _is_scratch_cwd(cwd):
            # Belt-and-suspenders for sessions whose encoded dir name slipped
            # past the scratch prefix check (e.g. unusual path encodings).
            # Re-checked on cache hits too, so filter changes apply without
            # cache invalidation.
            continue
        project_encoded = payload.get("project_encoded_name") or jsonl_path.parent.name

        git_branch: Optional[str] = payload.get("git_branch") or None
        message_count: Optional[int] = payload.get("message_count") or None
        last_user_message: Optional[str] = payload.get("last_user_message")

        # Name priority: AgenticProcess.name (user/upsert-set) > Claude's
        # ``custom_title`` (set by ``/rename`` or Claude's own auto-summary,
        # written as ``{"type":"custom-title"}`` lines) > ``slug`` (first-line
        # envelope, auto-generated from the opening prompt). Without these
        # fallbacks the row would be unnamed for any session that was never
        # opened through Flowpad — that's the majority of on-disk Claude
        # sessions. ``_pick_name`` filters out session_id / UUID-like values,
        # so a trivial session still falls through to ``last_prompt`` rendering.
        ap_id, ap_name, ap_last_active_at = process_index.get(sid, (None, None, None))
        name = _pick_name(
            custom_title=ap_name,
            slug=payload.get("custom_title") or None,
            display=payload.get("slug") or None,
            session_id=sid,
        )
        last_prompt = _pick_last_prompt(
            last_user_message or history_prompt_index.get(sid),
        )

        result.append(
            WorkerHistoryEntry(
                worker_type=WorkerType.CLAUDE,
                worker_id=sid,
                project_id=_project_id_for(cwd, project_encoded, cwd_to_pid),
                project_name=_basename(cwd) or (project_encoded or None),
                project_cwd=cwd,
                last_active_time=_payload_last_active(payload, mtime),
                name=name,
                last_prompt=last_prompt,
                git_branch=git_branch,
                message_count=message_count,
                agentic_process_id=ap_id,
                last_active_at=ap_last_active_at,
                transcript_path=jsonl_path,
            )
        )

    _cache_store(cache, pending)
    return result


def _collect_codex_entries_sync(
    limit: int, process_index: ProcessIndex, project_ids: ScopeProjectIds = None,
    cwd_to_pid: Optional[dict[str, str]] = None,
) -> list[WorkerHistoryEntry]:
    """Blocking body of ``get_codex_worker_history``. Runs on the history lane."""
    from flow_sdk.assets.types.codex_sessions import extract_codex_session_from_path
    from flow_sdk.instance_settings import get_instance_settings

    sessions_root = get_instance_settings().codex_sessions_dir
    if not sessions_root.is_dir():
        return []

    scoped = project_ids is not None

    candidates: list[_Candidate] = []
    for jsonl in sessions_root.rglob("rollout-*.jsonl"):
        try:
            st = jsonl.stat()
            candidates.append((st.st_mtime, jsonl, st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    candidates.sort(key=lambda x: -x[0])
    if not scoped:
        # Same generous over-fetch as Claude; scratch filter is applied post-parse
        # because codex rollouts live in date-sharded dirs (cwd known only after
        # reading the envelope). When scoped we parse every candidate and filter
        # by project_id below so an under-active project isn't truncated away.
        candidates = candidates[: max(limit + 5, limit * 4 + 50)]

    result: list[WorkerHistoryEntry] = []
    seen: set[str] = set()
    # When scoped, candidates are mtime-desc and the result is capped at ``limit``
    # per project downstream — so stop parsing once every in-scope project has its
    # newest ``limit`` rows, instead of parsing every date-sharded rollout file.
    scope_counts: dict[str, int] = {}

    from flow_sdk.fs_store.indexer.functions.codex_sessions import (  # noqa: PLC0415
        ensure_codex_session_stats,
        rollout_thread_source,
    )

    cache = _open_history_cache()
    cached = _cache_lookup(cache, candidates)
    pending: list[tuple[str, int, int, str, dict]] = []

    for mtime, jsonl_path, mtime_ns, size in candidates:
        if scoped and all(scope_counts.get(p, 0) >= limit for p in project_ids):
            break
        payload = cached.get(str(jsonl_path))
        if payload is None:
            try:
                # include_content=False: see the Claude branch above — worker-history
                # never reads `session.content`, so skip the full-transcript parse.
                session = extract_codex_session_from_path(jsonl_path, include_content=False)
                ensure_codex_session_stats(session)  # populate message_count, last_user_message, etc.
            except Exception as e:
                logger.debug("[worker_history] codex from_jsonl failed for %s: %s", jsonl_path, e)
                continue
            sd = object.__getattribute__(session, "__dict__")
            payload = {
                "session_id": session.session_id,
                "cwd": sd.get("cwd") or None,
                "message_count": sd.get("message_count") or None,
                "last_user_message": sd.get("last_user_message"),
                "last_content_ts": _last_content_timestamp(jsonl_path, mtime).isoformat(),
                "thread_source": getattr(session, "thread_source", "") or "",
            }
            pending.append((str(jsonl_path), mtime_ns, size, "codex", payload))

        # A codex sub-agent thread is not a chat the user can resume: codex
        # rejects `resume` on it ("cannot resume an unloaded multi-agent v2
        # sub-agent through its parent") and the worker exits 1, so listing one
        # produces a spawn -> exit 1 -> retry loop. Cache rows written before
        # this classification carry no ``thread_source``; those pay one header
        # read, once.
        if (payload.get("thread_source") or rollout_thread_source(jsonl_path)) == "subagent":
            continue

        sid = payload.get("session_id")
        if not sid or sid in seen:
            continue
        seen.add(sid)

        cwd = payload.get("cwd") or None
        if _is_scratch_cwd(cwd):
            continue
        pid = _project_id_for(cwd, None, cwd_to_pid)
        if scoped and pid not in project_ids:
            continue
        if scoped:
            scope_counts[pid] = scope_counts.get(pid, 0) + 1

        mc = payload.get("message_count") or 0
        message_count: Optional[int] = mc if mc > 0 else None
        last_user_message: Optional[str] = payload.get("last_user_message")

        # Codex sessions never carry their own title — name comes from the
        # AgenticProcess entity if one exists for this session, else None.
        last_prompt = _pick_last_prompt(last_user_message)
        ap_id, ap_name, ap_last_active_at = process_index.get(sid, (None, None, None))

        result.append(
            WorkerHistoryEntry(
                worker_type=WorkerType.CODEX,
                worker_id=sid,
                project_id=pid,
                project_name=_basename(cwd),
                project_cwd=cwd,
                last_active_time=_payload_last_active(payload, mtime),
                name=ap_name,
                last_prompt=last_prompt,
                git_branch=None,
                message_count=message_count,
                agentic_process_id=ap_id,
                last_active_at=ap_last_active_at,
            )
        )

    _cache_store(cache, pending)
    return result


def _collect_copilot_entries_sync(
    limit: int, process_index: ProcessIndex, project_ids: ScopeProjectIds = None,
    cwd_to_pid: Optional[dict[str, str]] = None,
) -> list[WorkerHistoryEntry]:
    """Blocking body of ``get_copilot_worker_history``. Runs on the history lane."""
    from flow_sdk.assets.types.copilot_meta import read_copilot_session_meta
    from flow_sdk.builtin.agentic_process.cli_drivers.copilot.session_history import copilot_session_state_root

    root = copilot_session_state_root()
    if not root.is_dir():
        return []

    scoped = project_ids is not None

    candidates: list[_Candidate] = []
    for jsonl in root.glob("*/events.jsonl"):
        try:
            st = jsonl.stat()
            candidates.append((st.st_mtime, jsonl, st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    candidates.sort(key=lambda x: -x[0])
    if not scoped:
        candidates = candidates[: max(limit + 5, limit * 4 + 50)]

    result: list[WorkerHistoryEntry] = []
    seen: set[str] = set()
    # See the codex collector: when scoped, stop once each in-scope project has
    # its newest ``limit`` rows rather than parsing every session dir.
    scope_counts: dict[str, int] = {}

    cache = _open_history_cache()
    cached = _cache_lookup(cache, candidates)
    pending: list[tuple[str, int, int, str, dict]] = []

    for mtime, jsonl_path, mtime_ns, size in candidates:
        if scoped and all(scope_counts.get(p, 0) >= limit for p in project_ids):
            break
        payload = cached.get(str(jsonl_path))
        if payload is None:
            meta = read_copilot_session_meta(jsonl_path)
            message_count, last_user_message = _copilot_stats(jsonl_path)
            payload = {
                "session_id": str(meta.get("id") or jsonl_path.parent.name),
                "cwd": meta.get("cwd") or None,
                "message_count": message_count,
                "last_user_message": last_user_message,
                "last_content_ts": _last_content_timestamp(jsonl_path, mtime).isoformat(),
            }
            pending.append((str(jsonl_path), mtime_ns, size, "copilot", payload))

        sid = payload.get("session_id")
        if not sid or sid in seen:
            continue
        seen.add(sid)

        cwd = payload.get("cwd") or None
        if _is_scratch_cwd(cwd):
            continue
        pid = _project_id_for(cwd, None, cwd_to_pid)
        if scoped and pid not in project_ids:
            continue
        if scoped:
            scope_counts[pid] = scope_counts.get(pid, 0) + 1

        last_prompt = _pick_last_prompt(payload.get("last_user_message"))
        ap_id, ap_name, ap_last_active_at = process_index.get(sid, (None, None, None))
        result.append(
            WorkerHistoryEntry(
                worker_type=WorkerType.COPILOT,
                worker_id=sid,
                project_id=pid,
                project_name=_basename(cwd),
                project_cwd=cwd,
                last_active_time=_payload_last_active(payload, mtime),
                name=ap_name,
                last_prompt=last_prompt,
                git_branch=None,
                message_count=payload.get("message_count"),
                agentic_process_id=ap_id,
                last_active_at=ap_last_active_at,
            )
        )
    _cache_store(cache, pending)
    return result


def _copilot_stats(jsonl_path: Path) -> tuple[Optional[int], Optional[str]]:
    import json

    count = 0
    last_user: Optional[str] = None
    try:
        with jsonl_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if raw.get("type") == "user.message":
                    count += 1
                    data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
                    content = data.get("content")
                    if isinstance(content, str) and content.strip():
                        last_user = content.strip()
    except OSError:
        return None, None
    return (count if count > 0 else None), last_user


async def get_claude_worker_history(
    limit: int,
    process_index: Optional[ProcessIndex] = None,
    project_ids: ScopeProjectIds = None,
    cwd_to_pid: Optional[dict[str, str]] = None,
) -> list[WorkerHistoryEntry]:
    """Return the most-recent N Claude sessions, newest first.

    Sources sessions from on-disk transcripts (``~/.claude/projects/<enc>/<sid>.jsonl``)
    rather than from ``~/.claude/history.jsonl``. The history file only logs *user
    prompts*; sessions that were resumed/active today but whose latest prompt is older
    are missing from it. The transcript file's mtime is the canonical "last active"
    signal.

    When ``project_ids`` is given the walk is restricted to those projects so an
    under-active project's sessions aren't truncated behind busier ones.
    """
    idx = process_index if process_index is not None else {}
    return await _run_worker_history_blocking(
        _collect_claude_entries_sync, limit, idx, project_ids, cwd_to_pid
    )


async def get_codex_worker_history(
    limit: int,
    process_index: Optional[ProcessIndex] = None,
    project_ids: ScopeProjectIds = None,
    cwd_to_pid: Optional[dict[str, str]] = None,
) -> list[WorkerHistoryEntry]:
    """Return the most-recent N Codex sessions, newest first.

    Walks ``$CODEX_HOME/sessions/YYYY/MM/DD/rollout-*.jsonl``, sorts by mtime
    desc, and parses only the top-N for envelope + lazy stats. Mirrors the
    Claude provider's stat-then-parse pattern.
    """
    idx = process_index if process_index is not None else {}
    return await _run_worker_history_blocking(
        _collect_codex_entries_sync, limit, idx, project_ids, cwd_to_pid
    )


async def get_copilot_worker_history(
    limit: int,
    process_index: Optional[ProcessIndex] = None,
    project_ids: ScopeProjectIds = None,
    cwd_to_pid: Optional[dict[str, str]] = None,
) -> list[WorkerHistoryEntry]:
    """Return the most-recent N Copilot sessions, newest first."""
    idx = process_index if process_index is not None else {}
    return await _run_worker_history_blocking(
        _collect_copilot_entries_sync, limit, idx, project_ids, cwd_to_pid
    )


def _collect_opencode_entries_sync(
    limit: int, process_index: ProcessIndex, project_ids: ScopeProjectIds = None,
    cwd_to_pid: Optional[dict[str, str]] = None,
) -> list[WorkerHistoryEntry]:
    """Blocking body of ``get_opencode_worker_history``. Runs on the history lane.

    Unlike the other three vendors there is no per-session file to stat: opencode
    keeps sessions in a SQLite database, so one ordered query replaces the
    glob-and-mtime-cache dance (and there is nothing to cache — the query is the
    index). Only the ``session``/``message`` tables are read, always read-only:
    the same database also holds provider credentials.
    """
    import sqlite3

    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.session_history import (
        opencode_db_path,
    )

    db_path = opencode_db_path()
    if not db_path.exists():
        return []
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return []

    scoped = project_ids is not None
    result: list[WorkerHistoryEntry] = []
    scope_counts: dict[str, int] = {}
    try:
        rows = con.execute(
            """
            SELECT s.id, s.directory, s.title,
                   (SELECT MAX(m.time_created) FROM message m WHERE m.session_id = s.id),
                   (SELECT COUNT(*) FROM message m WHERE m.session_id = s.id)
            FROM session s
            ORDER BY s.rowid DESC
            """
        )
        for sid, directory, title, last_ms, message_count in rows:
            if not sid:
                continue
            if not scoped and len(result) >= limit:
                break
            if scoped and all(scope_counts.get(p, 0) >= limit for p in project_ids):
                break
            cwd = directory or None
            if _is_scratch_cwd(cwd):
                continue
            pid = _project_id_for(cwd, None, cwd_to_pid)
            if scoped and pid not in project_ids:
                continue
            if scoped:
                scope_counts[pid] = scope_counts.get(pid, 0) + 1
            # ``time_created`` is unix milliseconds in opencode's schema.
            last_active = (
                datetime.fromtimestamp(last_ms / 1000, tz=timezone.utc)
                if last_ms
                else datetime.now(timezone.utc)
            )
            ap_id, ap_name, ap_last_active_at = process_index.get(sid, (None, None, None))
            result.append(
                WorkerHistoryEntry(
                    worker_type=WorkerType.OPENCODE,
                    worker_id=sid,
                    project_id=pid,
                    project_name=_basename(cwd),
                    project_cwd=cwd,
                    last_active_time=last_active,
                    name=ap_name or (title or None),
                    last_prompt=_pick_last_prompt(title),
                    git_branch=None,
                    message_count=message_count,
                    agentic_process_id=ap_id,
                    last_active_at=ap_last_active_at,
                )
            )
    except sqlite3.Error:
        logger.debug("opencode worker history query failed", exc_info=True)
    finally:
        con.close()
    return result


async def get_opencode_worker_history(
    limit: int,
    process_index: Optional[ProcessIndex] = None,
    project_ids: ScopeProjectIds = None,
    cwd_to_pid: Optional[dict[str, str]] = None,
) -> list[WorkerHistoryEntry]:
    """Return the most-recent N OpenCode sessions, newest first."""
    idx = process_index if process_index is not None else {}
    return await _run_worker_history_blocking(
        _collect_opencode_entries_sync, limit, idx, project_ids, cwd_to_pid
    )


WORKER_HISTORY_PROVIDERS: dict[WorkerType, WorkerHistoryProvider] = {
    WorkerType.CLAUDE: get_claude_worker_history,
    WorkerType.CODEX: get_codex_worker_history,
    WorkerType.COPILOT: get_copilot_worker_history,
    WorkerType.OPENCODE: get_opencode_worker_history,
}


_WorkerHistoryRequestKey = tuple[int, Optional[tuple[str, ...]]]
_WORKER_HISTORY_IN_FLIGHT: dict[
    _WorkerHistoryRequestKey, asyncio.Task[list[WorkerHistoryEntry]]
] = {}


def _agentic_process_only_entries(
    processes: list["AgenticProcess"],
    seen: set[tuple[WorkerType, str]],
    project_ids: ScopeProjectIds = None,
    cwd_to_pid: Optional[dict[str, str]] = None,
) -> list[WorkerHistoryEntry]:
    """Surface AgenticProcess entities whose session is absent from any worker's history file."""
    extra: list[WorkerHistoryEntry] = []
    home = Path.home().resolve()
    # Resolved once per folder: many processes share few folders, and each resolve walks the disk.
    resolved: dict[str, Optional[Path]] = {}
    for proc in processes:
        sid = proc.session_id
        if not sid:
            continue
        worker_type = _normalize_worker_type(getattr(proc, "worker_type", None))
        key = (worker_type, sid)
        if key in seen:
            continue

        if project_ids is not None:
            workdir_for_scope = getattr(proc, "workdir", None) or None
            proc_pid = proc.project_id or _project_id_for(workdir_for_scope, None, cwd_to_pid)
            if proc_pid not in project_ids:
                continue

        # Skip transient APs: scratch workdir, bare-home workdir (no project
        # context), or no project anchor at all. These come from test fixtures
        # (file-op-e2e, compute_node tests, hundreds of zombie APs whose
        # updated_date is constantly "right now") and crowd out real sessions.
        # Real sessions whose cwd really is $HOME still surface via the JSONL
        # walk in ``_collect_claude_entries_sync`` — that path requires a
        # transcript, which is the actual signal of real work.
        workdir = getattr(proc, "workdir", None) or None
        if _is_scratch_cwd(workdir):
            continue
        if workdir:
            if workdir not in resolved:
                try:
                    resolved[workdir] = Path(workdir).resolve()
                except (OSError, ValueError):
                    resolved[workdir] = None
            if resolved[workdir] == home:
                continue
        if not workdir and not getattr(proc, "project_id", None):
            continue

        last_active = _coerce_datetime(getattr(proc, "updated_date", None)) or datetime.now(
            tz=timezone.utc
        )

        extra.append(
            WorkerHistoryEntry(
                worker_type=worker_type,
                worker_id=sid,
                project_id=proc.project_id or _project_id_for(workdir, None, cwd_to_pid),
                project_name=_basename(workdir),
                project_cwd=workdir,
                last_active_time=last_active,
                name=getattr(proc, "name", None) or None,
                git_branch=None,
                message_count=None,
                agentic_process_id=proc.id,
                last_active_at=(
                    proc.last_active_at if isinstance(getattr(proc, "last_active_at", None), int) else None
                ),
            )
        )

    return extra


class _ProcessRow(dict):
    """A process's stored fields, read as attributes; a field the row lacks reads as None."""

    __getattr__ = dict.get


#: Every stored field history reads off a process row (the index and the process-only entries) -- read
#: in SQL, not parsed out of every row's whole JSON. ``id`` and ``updated_date`` come with every row.
_PROCESS_FIELDS = ("session_id", "name", "last_active_at", "worker_type", "workdir", "project_id")


async def _load_agentic_processes() -> list[_ProcessRow]:
    """Every AgenticProcess as its stored fields — not as entities. Returns ``[]`` on failure.

    History reads a handful of fields from every process on each call, and the UI calls it on
    every project switch: building all of them (~1,400 on prod) blocked the event loop ~0.4 s
    per call (perf hunt 2026-11-07). Only the rows a response returns are built, for naming.
    """
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess

    try:
        return [_ProcessRow(row) for row in await AgenticProcess.get_all_rows(_PROCESS_FIELDS)]
    except Exception as e:
        logger.warning("[worker_history] AgenticProcess.get_all_rows failed: %s", e)
        return []


#: One title change reloads the history in every open page: ten pages read every process ten times.
_PROCESS_READS = SharedReads()


async def _read_processes() -> tuple[list[_ProcessRow], ProcessIndex]:
    """Every process and the index of them, read after this was asked; whoever asks meanwhile shares it."""

    async def read() -> tuple[list[_ProcessRow], ProcessIndex]:
        processes = await _load_agentic_processes()
        return processes, _build_agentic_process_index(processes)

    return await _PROCESS_READS.get("all", read)


async def _load_processes_by_id(ids: set[str]) -> list["AgenticProcess"]:
    """The named processes as entities (one SQL ``$IN``). Returns ``[]`` on failure."""
    if not ids:
        return []
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess

    try:
        return await AgenticProcess.get_all({"match": {"op": "$IN", "operands": ["id", sorted(ids)]}})
    except Exception as e:
        logger.warning("[worker_history] loading named processes failed: %s", e)
        return []

async def get_worker_history(
    limit: int = 10, project_ids: ScopeProjectIds = None
) -> list[WorkerHistoryEntry]:
    """Share one provider scan among identical concurrent requests.

    Browser navigation cancels the HTTP waiter, but it cannot stop work already
    running on the bounded history lane. Shielding one request-owned task keeps a
    disconnected waiter from cancelling that scan, while the request key stops
    the next mount from launching four duplicate provider walks.
    """
    normalized_ids = None if project_ids is None else tuple(sorted(project_ids))
    key = (limit, normalized_ids)
    task = _WORKER_HISTORY_IN_FLIGHT.get(key)
    joined = task is not None
    if task is None:
        task = asyncio.create_task(
            _collect_worker_history(
                limit=limit,
                project_ids=None if normalized_ids is None else set(normalized_ids),
            )
        )
        _WORKER_HISTORY_IN_FLIGHT[key] = task

        def forget(completed: asyncio.Task[list[WorkerHistoryEntry]]) -> None:
            if _WORKER_HISTORY_IN_FLIGHT.get(key) is completed:
                del _WORKER_HISTORY_IN_FLIGHT[key]

        task.add_done_callback(forget)
    entries = await asyncio.shield(task)
    if not joined:
        return entries
    # A joined scan read the processes before this request's latest open (a heal
    # mints the process, `activate` stamps it): re-read the binding for THIS request.
    return _rebind_processes(entries, (await _read_processes())[1])


def _rebind_processes(entries: list[WorkerHistoryEntry], index: ProcessIndex) -> list[WorkerHistoryEntry]:
    """Refresh each row's process id, open stamp and process name from ``index``."""
    out: list[WorkerHistoryEntry] = []
    for entry in entries:
        bound = index.get(entry.worker_id)
        if bound is None:
            out.append(entry)
            continue
        ap_id, ap_name, ap_last_active_at = bound
        update: dict = {"agentic_process_id": ap_id, "last_active_at": ap_last_active_at}
        # The process name outranks every transcript-derived name.
        name = _pick_name(custom_title=ap_name, slug=None, display=None, session_id=entry.worker_id)
        if name:
            update["name"] = name
        out.append(entry.model_copy(update=update))
    return out


async def _collect_worker_history(
    limit: int = 10, project_ids: ScopeProjectIds = None
) -> list[WorkerHistoryEntry]:
    """Unified, deduplicated worker history across every registered provider.

    The ``limit`` is applied **per project scope**, not as a single global
    top-N: each project's most-recent ``limit`` sessions survive, so a project
    you haven't touched lately is never squeezed out of the slice by a busier
    one. ``project_ids`` (the active scope) restricts the walk to those projects
    and is threaded into the providers so under-active projects aren't truncated
    at the disk-walk layer either.
    """
    # Stamp entries with the real Project entity id (not the path-derived alias)
    # so they match the entity ids clients scope by and the per-project cap
    # buckets one key per project. A cwd with no Project entity falls back to the
    # alias (and simply won't match an entity-id scope — the active scope is
    # always a materialized project).
    cwd_to_pid = dict(await load_project_mounts())

    processes, process_index = await _read_processes()

    collected: list[WorkerHistoryEntry] = []
    seen: set[tuple[WorkerType, str]] = set()

    # Providers are submitted together but their blocking collectors share one
    # resource-owned lane. That prevents vendors and distinct request keys from
    # fanning GIL-heavy corpus work across asyncio's shared executor. Results are
    # folded in registration order so dedup precedence is unchanged. The call
    # happens inside ``_run`` so even a synchronously-raising provider is captured
    # by ``return_exceptions`` instead of escaping ``gather(*...)``.
    async def _run(provider: WorkerHistoryProvider) -> list[WorkerHistoryEntry]:
        return await provider(limit, process_index, project_ids, cwd_to_pid)

    provider_results = await asyncio.gather(
        *(_run(provider) for provider in WORKER_HISTORY_PROVIDERS.values()),
        return_exceptions=True,
    )
    for worker_type, entries in zip(WORKER_HISTORY_PROVIDERS, provider_results):
        if isinstance(entries, NotImplementedError):
            continue
        if isinstance(entries, BaseException):
            logger.warning("[worker_history] provider %s failed: %s", worker_type, entries)
            continue
        for entry in entries:
            key = (entry.worker_type, entry.worker_id)
            if key in seen:
                continue
            seen.add(key)
            collected.append(entry)

    collected.extend(_agentic_process_only_entries(processes, seen, project_ids, cwd_to_pid))
    collected.sort(key=lambda e: e.last_active_time, reverse=True)

    if project_ids is not None:
        collected = [e for e in collected if e.project_id in project_ids]

    # Per-scope cap: keep up to ``limit`` rows per project_id group (None =
    # the user/unscoped bucket), preserving the global recency order. Replaces
    # the old global ``collected[:limit]`` that dropped under-active projects.
    counts: dict[Optional[str], int] = {}
    capped: list[WorkerHistoryEntry] = []
    for entry in collected:
        bucket = entry.project_id
        n = counts.get(bucket, 0)
        if n >= limit:
            continue
        counts[bucket] = n + 1
        capped.append(entry)
    await _project_history_names(capped)
    return capped


def _canonical_process_name(process: "AgenticProcess", tabs: list) -> Optional[str]:
    from types import SimpleNamespace

    from flow_sdk.builtin.agentic_process.naming.service import migrate_legacy_name
    from flow_sdk.builtin.agentic_process.naming.state import SessionNameState

    state = getattr(process, "naming_state", None)
    if state is not None:
        return SessionNameState.model_validate(state).title
    # Legacy projections share the migration policy without writing or arming a
    # watcher. Normalize optional fields because history also accepts thin rows.
    legacy = SimpleNamespace(
        name=getattr(process, "name", None), session_id=getattr(process, "session_id", None),
        auto_rename=getattr(process, "auto_rename", True), context_data=getattr(process, "context_data", None),
    )
    return migrate_legacy_name(legacy, tabs).title


async def _legacy_name_tabs(processes: list) -> dict[str, list]:
    """At most one tab query for legacy rows whose process name cannot decide."""
    from flow_sdk.builtin.tab import Tab
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp
    from flow_sdk.schema.types import EntityType

    ids = [str(process.id) for process in processes
           if getattr(process, "naming_state", None) is None and not (getattr(process, "name", None) or "").strip()]
    if not ids:
        return {}
    tabs = await Tab.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["target_id", ids])))
    grouped: dict[str, list] = {}
    for tab in tabs:
        if tab.target_type == EntityType.AGENTIC_PROCESS:
            grouped.setdefault(str(tab.target_id), []).append(tab)
    return grouped


async def _project_history_names(entries: list[WorkerHistoryEntry]) -> None:
    """The returned rows' processes, built in one query, plus one batch of unmanaged filesystem reads.

    History is a read path. It must not run process/tab writer transactions or
    bind subscriptions once for every row in a listing.
    """
    selected = {entry.agentic_process_id for entry in entries if entry.agentic_process_id}
    by_id = {str(process.id): process for process in await _load_processes_by_id(selected)}
    legacy_tabs = await _legacy_name_tabs([process for pid, process in by_id.items() if pid in selected])
    unresolved: list[WorkerHistoryEntry] = []
    for entry in entries:
        process = by_id.get(entry.agentic_process_id or "")
        title = _canonical_process_name(process, legacy_tabs.get(str(process.id), [])) if process else None
        if title is not None:
            entry.name = title
        else:
            unresolved.append(entry)
    if unresolved:
        def resolve_batch() -> list[Optional[str]]:
            return [_unmanaged_session_name_sync(
                entry.worker_type, entry.worker_id, jsonl_path=entry.transcript_path, prompt_fallback=True
            )
                    for entry in unresolved]

        titles = await _run_worker_history_blocking(resolve_batch)
        for entry, title in zip(unresolved, titles):
            entry.name = title


def _worker_first_prompt_sync(worker_type: WorkerType, jsonl_path: Path) -> Optional[str]:
    """First human prompt from the bounded transcript head, using the vendor parser."""
    from flow_sdk.assets.types.claude_sessions import _iter_head_json
    from flow_sdk.transcript_analyzer.entries import UserMessageEntry
    from flow_sdk.transcript_analyzer.parsers import get_parser_class

    parser = get_parser_class(worker_type.value)()
    try:
        for index, raw in enumerate(_iter_head_json(jsonl_path)):
            for entry in parser.feed(raw, index):
                if not isinstance(entry, UserMessageEntry) or entry.is_meta or entry.is_sidechain:
                    continue
                text = " ".join(entry.text.split())
                if text and not text.startswith("<") and text != "[Request interrupted by user for tool use]":
                    return text
    except OSError as e:
        logger.debug("[worker_history] first-prompt read failed for %s: %s", jsonl_path, e)
    return None


async def get_worker_session_name(
    worker_type: object,
    session_id: str,
    *,
    jsonl_path: Optional[Path] = None,
    prompt_fallback: bool = False,
) -> Optional[str]:
    """Resolve history through the same provider evidence and naming policy as tabs."""
    if not session_id:
        return None
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess

    wt = _normalize_worker_type(worker_type)
    proc = await AgenticProcess.get_by_session_id(session_id)
    if proc is not None:
        tabs = await _legacy_name_tabs([proc])
        title = _canonical_process_name(proc, tabs.get(str(proc.id), []))
        if title is not None:
            return title
    return await _run_worker_history_blocking(
        partial(_unmanaged_session_name_sync, wt, session_id, jsonl_path=jsonl_path, prompt_fallback=prompt_fallback)
    )


def _unmanaged_session_name_sync(
    worker_type: WorkerType,
    session_id: str,
    *,
    jsonl_path: Optional[Path] = None,
    prompt_fallback: bool = False,
) -> Optional[str]:
    """Provider evidence and prompt fallback; no process lookup or database write."""
    from types import SimpleNamespace

    from flow_sdk.builtin.agentic_process.cli_drivers import get_driver
    from flow_sdk.builtin.agentic_process.naming.state import SessionNameState, reduce_name
    from flow_sdk.transcript_analyzer.resolver import TranscriptNotFoundError, resolve_session_jsonl

    adapter = get_driver(worker_type).naming_adapter
    context = SimpleNamespace(session_id=session_id, transcript_path=jsonl_path)
    state = SessionNameState(session_id=session_id)
    for observation in adapter.read(context):
        state = reduce_name(state, observation=observation)
    if state.title is not None:
        return state.title

    path = jsonl_path
    if path is None:
        try:
            path = resolve_session_jsonl(worker_type.value, session_id)
        except (TranscriptNotFoundError, ValueError):
            pass
    # Store-backed providers usually resolved above without a transcript walk.
    # Claude needs its resolved file; read metadata before parsing prompt text.
    if path != jsonl_path:
        context.transcript_path = path
        for observation in adapter.read(context):
            state = reduce_name(state, observation=observation)
    if prompt_fallback and path and state.title is None:
        state = reduce_name(state, first_prompt=_worker_first_prompt_sync(worker_type, path))
    return state.title
