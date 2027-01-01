"""FSOpWatcher — runtime for FSOp triggers.

Owns one asyncio.Task per FSOp trigger running `watchfiles.awatch`; translates
file events into `_fire(...)` which does in-memory bookkeeping + action dispatch.

Each awatch yield is a debounce window (configured per-trigger via step_ms /
debounce_ms). `_fire` is called once per yield with the full batch as a
`list[ChangeEvent]` — one DB write, one log row, one callback invocation per
window. Filter composition (default + trigger-config ignores + .gitignore) lives
in `fsop_filters.CompositeFsopFilter`.
"""
from __future__ import annotations

import asyncio
import logging
from itertools import islice
from pathlib import Path
from typing import Callable, Optional

from watchfiles import Change

from flow_sdk.builtin.change_event import ChangeEvent
from flow_sdk.builtin.trigger import Trigger
from flow_sdk.fs_store.indexer.walk import gitignore_walk
from flow_sdk.schema.data_spec.trigger_types import TriggerType

_log = logging.getLogger(__name__)

# Cap path count persisted per log row so a 50k-event burst doesn't bloat the
# trigger log JSONL. `changes_total` still reflects the real count.
_LOG_CAP = 50


async def _fire(
    trigger: Trigger,
    changes: list[ChangeEvent],
    *,
    is_test: bool = False,
    run_id: Optional[str] = None,
) -> None:
    """Apply a debounce-batch of file-change events to a trigger.

    One fire == one debounce window. ``changes`` is the full batch; the
    counter increments by ``len(changes)`` (real fires count per-event, not
    per-window — keeps the existing metric semantics).

    ``is_test=True`` is passed by ``Trigger.test_action``. Actions still run
    for real — same precedent as schedule's test path — but the log entry is
    marked ``is_test=True`` and its ``event_kind`` becomes ``"test"`` so the
    invocations panel can render it distinctly from organic file events. Test
    fires must not mutate counter / last_triggered / last_seen_* — those are
    the "real fires" surfaces in the UI list/detail and the catch-up anchor.
    """
    # A test runs even when the rule is switched off: *Run once now* is how
    # someone checks a rule before turning it on.
    if (not trigger.enabled and not is_test) or not changes:
        return

    from flow_sdk.automations.execution import AutomationMode, run_automation

    outcome = await run_automation(
        trigger, mode=AutomationMode.TEST if is_test else AutomationMode.REAL,
        changes=changes, run_id=run_id, include_graph=not is_test,
    )
    error = outcome.error

    # One log row per fire. Cap paths persisted; `changes_total` is the truth.
    first = changes[0]
    sampled = [{"path": str(c.path), "change_type": c.change_type} for c in changes[:_LOG_CAP]]

    # ONE envelope per fire — i.e. per debounce window, matching the log row.
    # Never move this into the raw-changes loop in `_run_watch_for` and never
    # into the watch_filter: awatch's debounce IS the rate guard here, and a
    # per-file emission would be exactly the per-write lane that keeps
    # `entity.*` off the forwarding allowlist. `detail` carries counts and the
    # first path only; the batch itself belongs to the log row above.
    from flow_sdk.builtin.trigger_on_tag import emit_trigger_fired

    event_id = emit_trigger_fired(
        trigger.id or "", str(trigger.trigger_type), trigger.name or trigger.id or "",
        counter=trigger.counter,
        action_types=[str(a.action_type) for a in trigger.actions],
        detail={
            "changes_total": len(changes),
            "first_path": str(first.path),
            "first_change_type": first.change_type,
        },
        project_id=trigger.project_id,
        is_test=is_test,
    ) if outcome.accepted else None

    try:
        from flow_sdk.automations.fingerprint import spec_hash
        from flow_sdk.fs_store.operations.trigger_log import append_entry as _append_trigger_log_entry

        _append_trigger_log_entry(
            trigger.name,
            {
                # Legacy fields — keep populated from the first event so old
                # log readers (TriggerLogViewer lens, hook-shape invocation
                # rows) continue rendering before the UI consumes the new
                # batch fields.
                "id": outcome.run_id,
                "hook_event": "file_change",
                "reason": (
                    f"File {first.change_type}: {first.path}"
                    if len(changes) == 1
                    else f"{len(changes)} file events; first: {first.change_type}: {first.path}"
                ),
                # Structured fields.
                "event_kind": "test" if is_test else "file_change",
                "changed_path": str(first.path),
                "change_type": first.change_type,
                # Batch fields — new in this refactor.
                "changes": sampled,
                "changes_total": len(changes),
                "changes_truncated": max(0, len(changes) - _LOG_CAP),
                "trigger": outcome.accepted,
                "reason_code": outcome.reason_code or None,
                "is_test": is_test,
                "rule_name": trigger.name,
                "trigger_id": trigger.id,
                "trigger_type": str(trigger.trigger_type),
                "event_id": event_id,
                "actor": "system",
                "actions": [{"action_type": str(a.action_type)} for a in trigger.actions],
                "agentic_process_id": outcome.process_id,
                "error": error,
                "duration_ms": outcome.duration_ms,
                "spec_hash": spec_hash(trigger),
                "wizard": outcome.wizard,
                "invocation_id": outcome.result.invocation_id,
            },
        )
    except Exception:
        _log.exception("Trigger %s: failed to append trigger_log entry", trigger.name)


async def _catch_up_if_changed(trigger: Trigger) -> None:
    """Replay file-mode changes missed while the server was down.
    Folder-mode triggers are skipped — no single fingerprint for children.
    """
    if not trigger.enabled or not trigger.watch_path:
        return

    path = Path(trigger.watch_path)

    # Skip folder-mode triggers — no manifest comparison in v1.
    if trigger.recursive or path.is_dir():
        return

    exists = path.exists()
    had_seen = trigger.last_seen_mtime is not None or trigger.last_seen_size is not None

    if not exists and not had_seen:
        return  # never existed at either checkpoint
    if not exists and had_seen:
        await _fire(trigger, [ChangeEvent(path=path, change_type="deleted")])
        return
    if exists and not had_seen:
        await _fire(trigger, [ChangeEvent(path=path, change_type="added")])
        return

    # Both endpoints have the file — compare fingerprints.
    st = path.stat()
    if st.st_mtime != trigger.last_seen_mtime or st.st_size != trigger.last_seen_size:
        await _fire(trigger, [ChangeEvent(path=path, change_type="modified")])


# ── per-trigger awatch loop ───────────────────────────────────────────────────


def _nearest_existing_parent(path: Path) -> Path:
    return next(parent for parent in path.parents if parent.exists())


async def _wait_for_dir(watch_dir: Path) -> None:
    """Return once ``watch_dir`` exists.

    Watches the nearest folder that does exist (its direct children only, so a home directory is
    never walked) and re-anchors one level deeper each time the missing path grows a component.
    Driven by the creation events themselves: no polling interval, no timeout.
    """
    from watchfiles import awatch

    while not watch_dir.exists():
        anchor = _nearest_existing_parent(watch_dir)
        async for _changes in awatch(str(anchor), recursive=False):
            if watch_dir.exists() or _nearest_existing_parent(watch_dir) != anchor:
                break


def _files_in(folder: Path, recursive: bool) -> list[Path]:
    walk = gitignore_walk(folder, gitignore=False)
    return [path for _dir, _subdirs, files in (walk if recursive else islice(walk, 1)) for path in files]


async def _fire_already_there(trigger: Trigger, watch_dir: Path, wanted: Callable[[Change, str], bool]) -> None:
    """Report the files a folder that just appeared already holds: its owner was writing before the watch on it
    began, and no event tells of that."""
    try:
        found = await asyncio.to_thread(_files_in, watch_dir, trigger.recursive)
        changes = [ChangeEvent(path=path, change_type=Change.added.name) for path in found if wanted(Change.added, str(path))]
        await _fire(trigger, changes)
    except Exception:
        _log.exception("Trigger %s: could not report what %s already holds", trigger.name, watch_dir)


async def _run_watch_for(trigger: Trigger) -> None:
    """Per-trigger awatch loop. File-mode watches the parent dir + exact-path
    filter (survives atomic-rename inode swaps); folder-mode watches the dir.
    One `_fire` per debounce window — the full batch is passed downstream.
    Exits cleanly on CancelledError.
    """
    from watchfiles import awatch

    from flow_sdk.server.fsop_filters import CompositeFsopFilter

    if not trigger.watch_path:
        _log.warning("Trigger %s has no watch_path; nothing to watch", trigger.name)
        return

    watched_path = Path(trigger.watch_path)
    is_folder = watched_path.is_dir() or trigger.recursive
    watch_dir = watched_path if is_folder else watched_path.parent
    appeared_late = not watch_dir.exists()
    if appeared_late:
        # A box boots before the worker has ever run, so the folder its transcripts go in is not
        # there yet. Dropping the watch here would leave that folder unwatched for the life of the
        # server; wait for it to be created instead.
        _log.info("Trigger %s: watch dir %s does not exist yet; waiting for it", trigger.name, watch_dir)
        try:
            await _wait_for_dir(watch_dir)
        except asyncio.CancelledError:
            raise
        except Exception:
            _log.exception("Trigger %s: could not wait for watch dir %s", trigger.name, watch_dir)
            return

    composite_filter = CompositeFsopFilter(trigger=trigger, watched_path=watched_path)

    # pending improvement: macOS FSEvents missed-event recovery for newly-
    # created subdirectories. https://lwn.net/Articles/605128/
    # pending improvement: Windows ReadDirectoryChangesW 64KB buffer / overflow.
    # https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-readdirectorychangesw

    already_there = None
    if appeared_late:
        # It starts at the first wait below, when the watch is on: nothing falls between the two.
        already_there = asyncio.create_task(_fire_already_there(trigger, watch_dir, composite_filter))
    try:
        async for raw_changes in awatch(
            str(watch_dir),
            recursive=trigger.recursive,
            watch_filter=composite_filter,
            step=trigger.step_ms,
            debounce=trigger.debounce_ms,
        ):
            batch: list[ChangeEvent] = []
            for change_type, raw_path in raw_changes:
                # NB: don't .resolve() here — last_seen_* matching in _fire and
                # transcript_streamer_registry's path-keyed dict both compare
                # against the unresolved watch path. Resolving would silently
                # split-brain on platforms where /tmp -> /private/tmp.
                change_name = getattr(change_type, "name", None) or str(change_type)
                batch.append(ChangeEvent(path=Path(raw_path), change_type=change_name))

            if not batch:
                continue
            if already_there is not None:
                await already_there  # one report at a time
            try:
                await _fire(trigger, batch)
            except Exception:
                _log.exception(
                    "Trigger %s: _fire raised for %d-event batch", trigger.name, len(batch)
                )

        # pending improvement: inotify queue overflow recovery on Linux —
        # detect IN_Q_OVERFLOW, cancel + rescan tree + respawn.
        # https://github.com/tilt-dev/tilt/issues/1772
        # pending improvement: awaitWriteFinish-style stability check for
        # large writes (avoid firing on partial state).
        # https://github.com/paulmillr/chokidar#path-filtering
    except asyncio.CancelledError:
        raise
    except Exception:
        _log.exception("Trigger %s: watch loop crashed", trigger.name)
    finally:
        if already_there is not None:
            already_there.cancel()


# ── singleton runtime ─────────────────────────────────────────────────────────


class FSOpWatcher:
    """Owns per-trigger asyncio.Tasks running `_run_watch_for`.
    Singleton in normal use; tests construct multiple instances against tmp_path.
    """

    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task] = {}

    def __len__(self) -> int:
        return len(self._tasks)

    async def start(self, *, catch_up: bool = True) -> None:
        """Walk existing FSOp triggers, catch up on missed changes, spawn tasks.

        ``catch_up=False`` is for the factory-reset path only: a reset stops the
        watcher (it must — stale pre-wipe entities collide on ``uname``) and
        then re-seeds the rows, so it restarts to avoid triggers coming back
        stored but unwatched. It skips ``_catch_up_if_changed`` because that
        per-trigger disk walk is too slow for a path that runs on every
        ``resetDb()``, and a just-wiped-and-re-seeded row has no missed-change
        window anyway.
        """
        from flow_sdk.builtin.trigger_arming import runs_here  # noqa: PLC0415

        triggers = await Trigger.list_by_type(TriggerType.FSOP)
        for t in triggers:
            if not await runs_here(t):   # another machine's place (`runs_on`), or another install's copy
                continue
            if catch_up:
                try:
                    await _catch_up_if_changed(t)
                except Exception:
                    _log.exception("Trigger %s: catch-up failed", t.name)
            self._spawn_task(t)

    async def stop(self) -> None:
        """Cancel all tasks and await their cleanup."""
        if not self._tasks:
            return
        tasks = list(self._tasks.values())
        for t in tasks:
            t.cancel()
        for t in tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks.clear()

    async def on_trigger_saved(self, trigger: Trigger) -> None:
        """Called by the entity save lifecycle. Spawn a new task or replace an
        existing one (e.g. when watch_path changes)."""
        if not trigger.id:
            _log.warning("Cannot register watch for trigger without id")
            return
        # Cancel + replace if a task already exists for this id.
        existing = self._tasks.pop(trigger.id, None)
        if existing is not None:
            existing.cancel()
            try:
                await existing
            except (asyncio.CancelledError, Exception):
                pass
        self._spawn_task(trigger)

    async def on_trigger_deleted(self, trigger_id: str) -> None:
        """Called by the entity delete lifecycle. Cancel the task for this trigger."""
        task = self._tasks.pop(trigger_id, None)
        if task is None:
            return
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass

    def _spawn_task(self, trigger: Trigger) -> None:
        from flow_sdk.builtin.trigger_arming import trigger_runs_here

        if not trigger.id or not trigger_runs_here(trigger):
            return
        tid = trigger.id
        task = asyncio.create_task(_run_watch_for(trigger), name=f"FSOp:{tid}")
        task.add_done_callback(lambda _t, tid=tid: self._tasks.pop(tid, None))
        self._tasks[tid] = task


fsop_watcher = FSOpWatcher()
