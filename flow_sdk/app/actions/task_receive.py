"""How a task materializes on the machine that RECEIVES it — group or not.

This is the task primitive's hub→local boundary, and it has nothing to do with
groups: every inbound task lands here, whether it was assigned to one person,
fanned out to a contacts group, or pushed by the hub bridge as a live op. It
lived inside ``group_task_action`` for historical reasons — single-assignee
assignment used to be implemented as "a group of one", so the group module ended
up owning the generic reception path that ``hub_bridge`` and
``flow_message_action`` both import.

Dependency direction is one-way: ``group_task_action`` imports from here, never
the reverse.

Two rules the callers depend on:

* the hub's ``asset_ref`` is the SENDER's absolute path and never binds local
  storage — it is dropped, and placement is re-derived locally (a member task
  gets the deduped ``--m-<id8>`` folder so it can't claim its parent's);
* an existing row is refreshed LWW (``Entity.is_stale``) on hub-owned fields
  only, and a blob field the hub sent EMPTY never blanks a body we already hold.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from flow_sdk._compat import UTC
from flow_sdk.builtin.task import Task
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.core.entity.entity_model import remote_reflection
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.fs_store.path_utils import canonical_posix_path
from flow_sdk.schema.data_spec.task_spec import TERMINAL_STATUSES, TaskKind
from flow_sdk.tasks.identity import local_email

logger = logging.getLogger(__name__)


def _safe_task_folder_name(title: str | None) -> str:
    """Folder-safe slug of a task title — mirrors ``FSRecord._safe_name``."""
    raw = (title or "").strip().lower()
    out = "".join(c if (c.isalnum() or c in "_-") else "_" for c in raw)
    return out or "untitled"


def _member_asset_ref(parent_asset_ref: str | None, title: str | None, child_id: str | None) -> str | None:
    """Deduped folder for a member task: ``tasks/<safe_title>--m-<id8>/``.

    Every member task clones the parent title, and the default asset_ref is
    derived from the title — an un-suffixed child would claim the PARENT's
    folder, and ``owns_main_ref`` would then rewrite the parent's ``task.md``.
    Must be pre-set before the child's first save on BOTH sides (owner create
    and member materialize); ``Entity._prepare_for_storage`` honors it.
    """
    if not parent_asset_ref or not child_id:
        return None
    base = Path(str(parent_asset_ref).rstrip("/"))
    return canonical_posix_path(base.parent / f"{_safe_task_folder_name(title)}--m-{child_id[:8]}")


async def materialize_remote_task(
    data: dict[str, Any],
    someone_typeid,
    *,
    parent_ref: str | None = None,
    notify: bool = True,
) -> Optional[Task]:
    """Upsert a hub task dict as a local ``remote=True`` Task row.

    ``parent_ref`` (the local parent mirror's asset_ref) triggers the deduped
    member-folder pre-set when the payload carries ``parent_id``. Existing rows
    are refreshed LWW (``is_stale``) on the hub-owned fields only — never the
    locally-authoritative asset path.
    """
    if not isinstance(data, dict):
        return None
    ent_id = str(data.get("id") or "").strip()
    if not ent_id:
        return None

    held = await Task.get_one({"id": ent_id})
    if held is not None and not Task.is_stale(held, data):
        return held
    # The hub's lists and some of its live frames leave the description out. Asked for here, past the
    # stale check, it costs one request per task that changed, never one per task on every reconnect.
    from flow_sdk.cloud_client.hub_bridge import _fill_empty_blobs  # noqa: PLC0415 — it imports this module

    data = await _fill_empty_blobs(Task, "task", ent_id, data)

    # Drop everything the hub may not dictate — PRIVATE (never accepted) plus
    # HUB_WRITE (per-device state). This replaces a hand-written
    # `sanitized.pop("asset_ref")` ("hub paths never bind local storage"): the
    # same rule, now stated once on the field instead of per call site, and it
    # covers the CREATE branch below as well as the merge.
    blocked = Task.fields_not_accepted_from_hub()
    sanitized = {k: v for k, v in data.items() if Task.is_api_field(k) and k not in blocked}
    sanitized["id"] = ent_id

    existing = await Task.get_one({"id": ent_id})  # as it is after the request: a change made here meanwhile counts
    if existing is None:
        ent = Task.model_validate(sanitized)
        ent.remote = True
        if ent.desk_id:
            # A ticket's file is kept in its own record folder, never in a project's git tree.
            ent.placement = "instance"
        if data.get("parent_id"):
            ref = _member_asset_ref(parent_ref, ent.title, ent_id)
            if ref:
                ent.asset_ref = ref
        with remote_reflection():
            ent = await ent.save(someone_typeid, notify=notify)
        return ent

    if not Task.is_stale(existing, data):
        return existing
    updates: dict[str, Any] = {}
    # Still empty: the hub has no words, or could not be asked. "" is not None — merging it would
    # blank a body we hold.
    blob_fields = set(Task.get_blob_fields_names() or [])
    # Derived from the field declarations: everything PRIVATE (never accepted
    # from outside) or HUB_WRITE (per-device state). Restating a copy here would
    # go stale the next time a field's policy changes.
    keep_local = {"id"} | blocked
    # A person is an id and an email that travel together: when the id changes, the email is the payload's
    # even when it has none. A hand-over to someone the hub knows by id alone would otherwise leave the
    # previous person's email beside the new id (two-instance run, 2026-12-21).
    cleared = {
        email: None
        for person_id, email in (("assignee_id", "assignee"), ("reporter_id", "reporter"))
        if sanitized.get(person_id)
        and sanitized[person_id] != getattr(existing, person_id, None)
        and sanitized.get(email) is None  # null, or left out of an update that names only what changed
    }
    sanitized |= cleared
    for k, v in sanitized.items():
        if k in keep_local or (v is None and k not in cleared):
            continue
        if k in blob_fields and v == "" and getattr(existing, k, None):
            continue
        if getattr(existing, k, None) != v:
            updates[k] = v
    if updates:
        # Hub projections include typed API metadata such as
        # ``expand={"expansions": ["blobs"]}``.  Assigning those JSON values
        # directly bypasses Pydantic and leaves an invalid dict on the live
        # entity; the next blob save then expects ``EntityExpansion`` and
        # crashes.  Reuse the entity's validated update seam for the whole
        # hub-owned delta.
        existing.apply_field_updates(updates)
    changed = bool(updates)
    if not existing.remote:
        existing.remote = True
        changed = True
    if changed:
        existing.fetched_at = datetime.now(UTC)
        with remote_reflection():
            existing = await existing.save(someone_typeid, notify=notify)
    return existing


async def materialize_accepted_task_invitation(target_id: str, someone_typeid) -> Optional[Task]:
    """Accept-side materialization for a member-task invitation.

    The invitation carries TWO task targets (member task + group parent) and
    the hub resolves an arbitrary one as the stream inbox target — so handle both:

    - handed the CHILD (has ``parent_id``): pull + materialize the parent
      first (its asset_ref anchors the child's deduped folder), then the child;
    - handed the PARENT: materialize it, then pull its hub children — the
      listing is access-filtered, so a member only ever receives their own
      member task — and materialize those.

    A single-assignee assignment has no child at all: it arrives as the parent
    branch with an empty child listing, and the task itself is the result.

    Called from ``handle_invitation_accept``.
    """
    recipient = local_email()
    hub_task = await HubProxy.try_call("GET", BuiltinEntityType.TASK, target_id, params={"expand": "blobs"})
    if not isinstance(hub_task, dict) or str(hub_task.get("id")) != str(target_id):
        return None

    parent_id = hub_task.get("parent_id")
    if parent_id:
        parent: Optional[Task] = None
        hub_parent = await HubProxy.try_call("GET", BuiltinEntityType.TASK, str(parent_id), params={"expand": "blobs"})
        if isinstance(hub_parent, dict) and hub_parent.get("id"):
            parent = await materialize_remote_task(hub_parent, someone_typeid)
        child = await materialize_remote_task(
            hub_task, someone_typeid, parent_ref=(parent.asset_ref if parent else None)
        )
        if child is not None:
            child = await _receive_thread(child, recipient, someone_typeid)
        if parent is not None:
            await _notify_quietly(parent)
        return child

    parent = await materialize_remote_task(hub_task, someone_typeid)
    if parent is None:
        return None
    parent = await _receive_thread(parent, recipient, someone_typeid)
    children = await HubProxy.try_call(
        "GET", BuiltinEntityType.TASK, target_id, action=Task.get_type(), params={"expand": "blobs"}
    )
    child_list = children if isinstance(children, list) else []
    child: Optional[Task] = None
    for raw in child_list:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        materialized = await materialize_remote_task(raw, someone_typeid, parent_ref=parent.asset_ref)
        child = child or materialized
    await _notify_quietly(parent)
    return child or parent


async def _receive_thread(task: Task, recipient: str, someone_typeid) -> Task:
    """Mark only the invitation target, after its older comments arrive. A related
    task fetched for display does not enroll this account in its thread."""
    await _pull_history(task, someone_typeid)
    if not recipient or task.owner or task.kind != TaskKind.STANDARD or recipient != local_email():
        return task
    # A subsequent assignment may have arrived during the history request.
    current = await Task.get_one({"id": task.id})
    if not current or not current.remote or current.received_by == recipient:
        return current or task
    current.received_by = recipient
    current.received_at = current.fetched_at = datetime.now(UTC)
    with remote_reflection():
        return await current.save(someone_typeid)


async def _pull_history(task: Task, someone_typeid) -> None:
    """A task arriving here brings what was said on it before: its comments — the history of who moved and
    handed it, and the conversation on it. The hub only pushes a child to who is a member WHEN it is
    written, so whatever came before this person's invite (the hand-over that made them the assignee)
    would never reach them. Best-effort."""
    from flow_sdk.app.actions.flow_message_action import _sync_remote_children  # noqa: PLC0415

    try:
        await _sync_remote_children(task.typeid, BuiltinEntityType.COMMENT.value, someone_typeid)
    except Exception as e:  # noqa: BLE001
        logger.warning("[task-receive] history pull for %s failed (non-fatal): %s", task.id, e)


async def _notify_quietly(entity: Task) -> None:
    try:
        await entity.notify_updated()
    except Exception as e:  # noqa: BLE001
        logger.warning("[task-receive] notify failed (non-fatal): %s", e)


async def hub_task_row(task_id) -> Optional[dict]:
    """The hub's row of a task, or None when the hub has none or cannot be reached."""
    row = await HubProxy.try_call("GET", BuiltinEntityType.TASK, str(task_id), strict=True)
    return row if isinstance(row, dict) and row.get("id") else None


async def catch_up_open_remote_tasks(someone_typeid) -> int:
    """Refresh every open task this machine shares with the hub; returns how many the hub answered.

    The hub announces a task change once, to whoever is connected at that instant. A machine whose
    socket was down, or being replaced, at that moment never hears it, and a help request then
    shows the wrong turn on one side until someone acts again (seen under a restart, 2026-12-03).
    The reconnect catch-up calls this. A closed task is left alone: nothing more happens to it.
    """
    open_ids = [str(t.id) for t in await Task.get_all({"remote": True}) if t.status not in TERMINAL_STATUSES]
    if not open_ids:
        return 0
    # One paged list, not one GET per task: a reconnect after a slow hub otherwise sends it a request
    # per shared task from every machine at once, which keeps it slow (seen 2026-12-09: 338 per machine).
    walk = await HubProxy.walk(BuiltinEntityType.TASK, match={"op": "$IN", "operands": ["id", open_ids]})
    refreshed = 0
    for row in walk.rows:
        if row.get("id") and await materialize_remote_task(row, someone_typeid) is not None:
            refreshed += 1
    return refreshed



#: Every open desk task this login can read: a ticket I asked, or one on a desk I staff.
_OPEN_DESK_TASKS = {
    "op": "$AND",
    "operands": [
        {"op": "$IS_NOT_NULL", "operands": ["desk_id"]},
        {"op": "$NIN", "operands": ["status", sorted(str(s) for s in TERMINAL_STATUSES)]},
    ],
}


async def _pull_tasks(match: dict, someone_typeid) -> int:
    walk = await HubProxy.walk(BuiltinEntityType.TASK, match=match)
    landed = 0
    for row in walk.rows:
        if row.get("id") and await materialize_remote_task(row, someone_typeid) is not None:
            landed += 1
    return landed


async def catch_up_desk_tasks(someone_typeid) -> int:
    """On reconnect: pull every open desk task (a ticket is a task on the hub); returns how many the hub answered."""
    return await _pull_tasks(_OPEN_DESK_TASKS, someone_typeid)


async def pull_ticket_task(conversation_id: str, someone_typeid) -> int:
    """A ticket's conversation changed: its task (pickup, turn, close) moved with it. Pull that one task."""
    linked = {"op": "$EDGE", "operands": ["context", "shared", "out", f"conversation-{conversation_id}"]}
    return await _pull_tasks(linked, someone_typeid)
