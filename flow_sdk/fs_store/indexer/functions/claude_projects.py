"""Walker + async extractor + helpers for PROJECT records.

Both Claude and Codex indexer paths converge on this single record type by
canonical posix cwd. The parser_fn (``extract_claude_project``) is **async**
because it does real disk I/O during upsert-by-cwd (session-stat counts +
DB save) — this is the only async parser_fn in the indexer today.

Replaces the parse-side behaviour of the deleted ``ProjectFsRecord`` subclass.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from flow_sdk.fs_store import RecordType
from flow_sdk.fs_store.fs_record import FSRecord
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.indexer.index_function import IndexerOptions
from flow_sdk.fs_store.path_utils import canonical_posix_path, is_indexable_project_folder, scan_admits_project_folder

# ── Helpers (moved from ProjectFsRecord) ─────────────────────────────────────














# ── Walker ───────────────────────────────────────────────────────────────────


def claude_projects_fn(
    nodes: list[FSRef],
    opts: IndexerOptions,
) -> list[FSRef]:
    from flow_sdk.assets.types.claude_project_path import decode_claude_project_dir
    from flow_sdk.fs_store.path_utils import legacy_project_scope_id  # noqa: PLC0415
    from flow_sdk.fs_store.scope import Scope  # noqa: PLC0415

    out: list[FSRef] = []
    for node in nodes:
        projects_dir = Path(node.path) / ".claude" / "projects"
        if not projects_dir.is_dir():
            continue
        for child in sorted(projects_dir.iterdir()):
            if not child.is_dir():
                continue
            decoded = decode_claude_project_dir(child)
            if decoded is None or not scan_admits_project_folder(decoded, include_temp=opts.include_temp):
                continue
            out.append(
                FSRef(
                    child,
                    record_type=RecordType.PROJECT,
                    parent=node,
                    scope=Scope.PROJECT.value,
                    project_id=legacy_project_scope_id(decoded),
                )
            )
    return out


# ── Per-record find / upsert (records_root-scoped, used by extract_*) ────────


#: ``(corpus stamp, {canonical cwd: record})`` — one tuple so the index and the
#: stamp it was built from cannot drift apart.












def _find_project_record_by_cwd(cwd: str) -> FSRecord | None:
    """Record owning ``cwd``, or None. Canonicalizes first."""
    return _find_project_record_by_canonical(canonical_posix_path(cwd)) if cwd else None











# ── Identity reader/key + async parser_fn ────────────────────────────────────














logger = logging.getLogger(__name__)


def _claude_projects_dir() -> Path:
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    return get_instance_settings().claude_projects_dir


def _decode_claude_encoded(d: Path) -> str | None:
    from flow_sdk.assets.types.claude_project_path import decode_claude_project_dir

    real = decode_claude_project_dir(d)
    if real is None:
        return None
    return str(real)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_claude_encoded_ref(ref_path: Path) -> bool:
    """Detect Claude provenance by FSRef path structure."""
    parent = ref_path.parent
    return parent.name == "projects" and parent.parent.name == ".claude"


_PROJECT_CWD_CACHE: "tuple[tuple, dict[str, FSRecord]] | None" = None


def _project_corpus_stamp() -> tuple:
    """Cheap identity of the project corpus — one stat plus a counter read.

    Two writers, neither of which sees the other:

    * the type directory's mtime moves when a record dir is ADDED or REMOVED —
      including from outside this module (`operations/claude_project.py`
      rmtree's stale dirs) and from another process;
    * `record_write_generation` moves when any in-process writer rewrites a
      record's own metadata.json — `FSRecord.save` / `save_metadata`, which the
      generic Entity->record sync goes through (`entity_model.py`). That rewrite
      does NOT move the directory mtime, so without the counter a re-mounted
      project would resolve to its stale record for the life of the process.
    """
    from flow_sdk.fs_store.fs_record import record_write_generation  # noqa: PLC0415
    from flow_sdk.fs_store.record_paths import get_default_records_root  # noqa: PLC0415

    type_name = str(RecordType.PROJECT)
    root = get_default_records_root() / type_name
    try:
        mtime = root.stat().st_mtime_ns
    except OSError:
        mtime = None
    return (str(root), mtime, record_write_generation(type_name))


def _project_cwd_index() -> "dict[str, FSRecord]":
    """The corpus keyed by every canonical path a record answers to.

    Built once per corpus state instead of once per lookup: the previous shape
    ran `FSRecord.discover(PROJECT)` plus a linear scan inside every call, so
    resolving N projects re-read all M records N times.

    Lowest id wins a contested key, preserving the old "first ID-sorted record
    matching" contract without sorting the whole corpus.
    """
    global _PROJECT_CWD_CACHE

    stamp = _project_corpus_stamp()
    if _PROJECT_CWD_CACHE is not None and _PROJECT_CWD_CACHE[0] == stamp:
        return _PROJECT_CWD_CACHE[1]

    index: dict[str, FSRecord] = {}
    for record in FSRecord.discover(RecordType.PROJECT):
        # ``name`` is a display field and never a lookup key: a project named
        # like a path must not claim that folder. Path fields only.
        values = (
            getattr(record, "cwd", None),
            getattr(record, "fs_storage_mount_path", None),
            getattr(record, "real_path", None),
        )
        # One resolve per DISTINCT string: `canonical_posix_path` is a realpath
        # chain, not a string op.
        for value in dict.fromkeys(v for v in values if v):
            key = canonical_posix_path(str(value))
            current = index.get(key)
            if current is None or str(record.id or "") < str(current.id or ""):
                index[key] = record

    _PROJECT_CWD_CACHE = (stamp, index)
    return index


def _find_project_record_by_canonical(canonical: str) -> FSRecord | None:
    """Record owning an ALREADY-canonical path, or None."""
    return _project_cwd_index().get(canonical) if canonical else None


def _compute_project_session_stats(rec: FSRecord) -> tuple[int, str | None]:
    """Walk Claude + Codex on-disk session sources and return aggregate
    ``(session_count, last_session_at)`` for this record's cwd."""
    total = 0
    last_ts: str | None = None

    def _bump(ts: float) -> None:
        nonlocal last_ts
        iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        if last_ts is None or iso > last_ts:
            last_ts = iso

    is_claude = bool(getattr(rec, "claude_project", False))
    is_codex = bool(getattr(rec, "codex_project", False))
    encoded = getattr(rec, "encoded_path", None) or ""
    cwd = getattr(rec, "cwd", None) or ""

    if is_claude:
        project_dir: Path | None = None
        ar = getattr(rec, "asset_ref", None)
        path_attr = ar.path if ar is not None else None
        if path_attr:
            cand = Path(path_attr)
            if cand.is_dir():
                project_dir = cand
        if project_dir is None and encoded:
            cand = _claude_projects_dir() / encoded
            if cand.is_dir():
                project_dir = cand
        if project_dir is not None:
            for f in project_dir.glob("*.jsonl"):
                total += 1
                try:
                    _bump(f.stat().st_mtime)
                except OSError:
                    continue

    if is_codex and cwd:
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        sessions_root = get_instance_settings().codex_sessions_dir
        if sessions_root.is_dir():
            for p in sessions_root.rglob("rollout-*.jsonl"):
                try:
                    with open(p, "rb") as fh:
                        head = fh.read(8192).decode("utf-8", errors="replace")
                except OSError:
                    continue
                matched = False
                for line in head.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        raw = json.loads(line)
                    except json.JSONDecodeError:
                        break
                    if raw.get("type") == "session_meta":
                        payload = raw.get("payload") or {}
                        payload_cwd = payload.get("cwd")
                        try:
                            matched = bool(payload_cwd) and canonical_posix_path(payload_cwd) == cwd
                        except OSError:
                            matched = False
                        break
                if matched:
                    total += 1
                    try:
                        _bump(p.stat().st_mtime)
                    except OSError:
                        continue

    return total, last_ts


async def _refresh_session_stats_and_save(rec: FSRecord) -> FSRecord:
    """Recompute denormalized session stats onto ``rec`` and persist it.

    A project is an aggregate with no single source file, so its real
    "last modified" is the most-recent child session activity — stamp that as
    ``updated_date`` (when any sessions exist) so ``from_record`` preserves it
    instead of falling back to the index instant. Childless projects keep the
    now() fallback.
    """
    session_count, last_session_at = _compute_project_session_stats(rec)
    rec.session_count = session_count
    rec.last_session_at = last_session_at
    if last_session_at:
        rec.updated_date = last_session_at
    try:
        await rec.save()
    except Exception:
        pass
    return rec


async def _upsert_project_for_cwd(
    cwd: str,
    *,
    resolved_id: str,
    claude_project: bool | None = None,
    codex_project: bool | None = None,
    encoded_path: str | None = None,
) -> FSRecord:
    """Find existing project record by cwd or create a fresh one. Refresh
    denormalized session-stat fields. Saves to disk. Returns the Record.
    """
    canonical = canonical_posix_path(cwd)
    existing = _find_project_record_by_canonical(canonical)
    if existing is not None:
        # The owner of this cwd keeps its id. Re-stamping it with
        # ``resolved_id`` used to fork a second shadow folder while every
        # child row still pointed at the old id. A mismatch means two records
        # answer to one path (see ``_project_cwd_index``).
        if str(existing.id) != str(resolved_id):
            logger.debug(
                "[claude-projects] record %s owns cwd %s; ignoring resolved id %s", existing.id, canonical, resolved_id
            )
        if claude_project is not None:
            existing.claude_project = claude_project
        if codex_project is not None:
            existing.codex_project = codex_project
        if encoded_path and not existing.data.get("encoded_path"):
            existing.encoded_path = encoded_path
        if not existing.data.get("cwd"):
            object.__setattr__(existing, "cwd", canonical)
        object.__setattr__(existing, "last_indexed_at", _now_iso())
        return await _refresh_session_stats_and_save(existing)

    # Fresh filesystem-record identity was resolved centrally by TypeInfo.
    # The shareable Project entity keeps its separate opaque-v4 policy.
    kwargs: dict = {
        "type": RecordType.PROJECT,
        "id": resolved_id,
        "cwd": canonical,
        "claude_project": bool(claude_project),
        "codex_project": bool(codex_project),
        "last_indexed_at": _now_iso(),
        "name": canonical,
    }
    if encoded_path:
        kwargs["encoded_path"] = encoded_path
    rec = FSRecord(**kwargs)
    return await _refresh_session_stats_and_save(rec)


def _canonical_project_cwd(ref: FSRef | Path) -> str:
    """Resolve a direct cwd or Claude-encoded ref to one canonical cwd."""
    ref_path = Path(getattr(ref, "_path", ref))
    if _is_claude_encoded_ref(ref_path):
        resolved = _decode_claude_encoded(ref_path)
        cwd = str(resolved) if resolved is not None else str(ref_path)
    else:
        cwd = str(ref_path)
    return canonical_posix_path(cwd) if cwd else str(ref_path)


def claude_project_identity_key(ref: FSRef | Path) -> str:
    """Stable v5 key for the filesystem project record, keyed by cwd."""
    return f"project-fsref:{_canonical_project_cwd(ref)}"


def existing_project_record_id(ref: FSRef | Path) -> str | None:
    """Read an existing filesystem project-record id without minting."""
    record = _find_project_record_by_canonical(_canonical_project_cwd(ref))
    return str(record.id) if record is not None and record.id is not None else None


async def extract_claude_project(ref: FSRef, resolved_id: str) -> list[FSRecord]:
    """Async parser_fn — upsert by canonical cwd. Replaces
    the deleted ``ProjectFsRecord.from_fsref``."""
    ref_path = Path(ref._path)
    if _is_claude_encoded_ref(ref_path):
        real = _decode_claude_encoded(ref_path)
        if real is None or not is_indexable_project_folder(real):
            return []
        rec = await _upsert_project_for_cwd(
            real,
            resolved_id=resolved_id,
            claude_project=True,
            encoded_path=ref_path.name,
        )
        return [rec]
    ref_str = str(ref_path)
    if not is_indexable_project_folder(ref_str):
        return []
    rec = await _upsert_project_for_cwd(ref_str, resolved_id=resolved_id, codex_project=True)
    return [rec]
