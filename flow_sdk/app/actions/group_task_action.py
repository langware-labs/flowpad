"""Contacts-group task fan-out: ``create-group-task`` + ``sync-group``.

Groups only. Handing a task to ONE person is not a group of one — it is a share,
and it lives in ``task_assign_action`` (``assign-task``): one row, no child, no
``kind`` flip, no sync. Everything here exists because N members each need their
own status.

A GROUP task is one task instantiated for every member of a contacts group:
the original task becomes the overview (``kind=group``) and each member gets
their own child "member task" (``parent_id`` = the group task, ``assignee`` =
the member). Only the title is cloned; a member task owns nothing but its
``status`` / ``completed_at`` — every display field resolves from the parent at
render time. The member's deliverable is not a field: they record it as a
standard ``Comment`` on their member task, which auto-shares to the hub and is
pulled onto the owner's mirror during ``sync-group`` (see
``_sync_group_owner``).

Transport is the hub + membership invitations (NOT the git/push-notify
shared-task channel): children are created on the hub as real ``is_child``
children of the parent (owner rights cascade through the edge), and each
member receives ONE invitation carrying two targets — ``editor`` on their own
member task and ``guest`` on the parent. The hub marks the guest grant
``is_final`` at accept (see hub ``membership/services.py``) so it stops at the
parent and never cascades to sibling member tasks.

Pull remains the fallback for freshness:
``sync-group`` is fired by the UI when a group row is expanded/opened (owner
side pulls member-owned fields; member side pulls the parent's display
fields). The parent's plan (``spec.md``) is deliberately NOT shared — task and
spec are decoupled; the plan never leaves the owner's machine.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from fastapi import HTTPException

from flow_sdk._compat import UTC
from flow_sdk.actions import action
from flow_sdk.api.api_types.identifier import mint_uuid

# The task primitive's own hub→local reception and assignment — group-agnostic,
# and imported from here rather than owned here (see those modules' docstrings).
# The group flow depends on the primitive; never the reverse.
from flow_sdk.app.actions.task_assign_action import (
    assignee_invite_body,
    ensure_task_on_hub,
    push_hub_fields,
    require_assignable_task,
)
from flow_sdk.app.actions.task_receive import _member_asset_ref, materialize_remote_task
from flow_sdk.builtin.contacts_group import ContactsGroup
from flow_sdk.builtin.task import Task
from flow_sdk.builtin.user import User, normalize_email
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.contacts.identity import key_of, keys_of
from flow_sdk.core.entity.entity_model import remote_reflection
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.flowpad_types.enums.auth_enums import HubRole
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.task_spec import TaskKind, TaskStatus

logger = logging.getLogger(__name__)

# The ONLY fields a member owns; the owner-side sync merges exactly these from
# each member task's hub row. The member's deliverable is no longer a field —
# it rides as a ``Comment`` on the member task (pulled separately below).
_MEMBER_OWNED_FIELDS = ("status",)
# Display fields the member-side sync merges onto the local parent mirror
# (single source of truth: children never store their own copies).
_PARENT_DISPLAY_FIELDS = ("title", "description", "priority")
_PARENT_DISPLAY_DATETIMES = ("due_at", "start_date")
# Owner-authored collection fields pulled onto the parent mirror too, so the
# member's read-only "Files & Folders" shows the owner's attachments (each entry
# carries a ``git_origin`` reference for context/git folders). List-valued, so
# merged separately from the string display fields below.
_PARENT_DISPLAY_COLLECTIONS = ("artifacts",)


async def _group_members(group: ContactsGroup, owner_email: str | None) -> tuple[list[str], list[dict]]:
    """Normalized, deduped member emails minus the owner, a member known by another account reached through their
    contact; one with no email is reported as a failure (invitations are email-keyed)."""
    members: list[str] = []
    failed: list[dict] = []
    seen: set[str] = set()
    known = {key: u for u in await User.holding(keys_of(group.contacts)) for key in u.person_keys}
    for member in group.contacts:
        key = key_of(member.channel, member.address)
        if key.startswith("email:"):
            email = normalize_email(member.address)
        else:
            email = known[key].email if key in known else None
        if not email:
            label = member.name or member.address
            failed.append({"email": None, "error": f"contact '{label}' has no email"})
            continue
        if email == owner_email or email in seen:
            continue
        seen.add(email)
        members.append(email)
    return members, failed


async def _resolve_group(body: dict) -> ContactsGroup:
    """Resolve the contacts group from the action body: an explicit
    ``members`` list (frontend-computed group — membership is never stored,
    so the client sends the members' accounts directly; wins over group_id)
    or a stored group by ``group_id``. The computed branch builds a transient
    group only ``_group_members`` will read — never saved."""
    raw_members = body.get("members")
    if isinstance(raw_members, list):
        return ContactsGroup(contacts=[m for m in raw_members if isinstance(m, dict)])
    group_id = str(body.get("group_id") or "").strip()
    if not group_id:
        raise HTTPException(status_code=400, detail="create-group-task: 'group_id' or 'members' required")
    group = await ContactsGroup.get_one({"id": group_id})
    if group is None:
        raise HTTPException(status_code=404, detail="create-group-task: contacts group not found")
    return group


async def _invite_member(email: str, child: Task, parent: Task, message: str | None = None) -> None:
    """One invitation, two targets — the member task FIRST (the hub renders the
    first non-conversation target as the stream inbox row), then the parent as guest.

    ``message`` rides the invitation email; the default states the assignment.
    """
    # The single-assignee body plus the parent guest target — the group form is
    # the primitive's invite with one extra target, not a second wire literal.
    body = assignee_invite_body(email, child, message or f'You have been assigned the task "{parent.title}"')
    body["invitation_targets"].append({"typeid": f"task-{parent.id}", "roles": [HubRole.READER.value], "is_final": True})
    await HubProxy.call("POST", BuiltinEntityType.TASK, child.id, "members", payload=body)


async def _existing_children_by_assignee(task: Task) -> dict[str, Task]:
    """Member tasks of ``task`` keyed by normalized assignee — the dedupe key
    that makes a re-run (re-invite, retry) converge instead of duplicating."""
    children = await Task.get_all({"parent_id": task.id}) or []
    return {normalize_email(c.assignee): c for c in children if normalize_email(c.assignee)}


async def _fan_out_member(
    task: Task,
    email: str,
    child: Optional[Task],
    someone_typeid,
    *,
    invite_message: str | None = None,
) -> tuple[Task, bool]:
    """Create-or-reuse ``email``'s member task and (re-)invite them.

    ``child`` is their existing member task, or None to mint one. Returns
    ``(child, created)``. The invitation is re-sent even for a pre-existing
    child so a previously failed one can be retried; an already-accepted invite
    is a hub 400 we treat as converged.
    """
    created = False
    if child is None:
        child = Task.model_validate(
            {
                "id": mint_uuid(),  # random v4 — member tasks have no natural key
                "title": task.title,  # ONLY the title is cloned
                "parent_id": task.id,
                "assignee": email,
                "kind": TaskKind.STANDARD,
                "status": TaskStatus.TO_DO,
                "project_id": task.project_id,
            }
        )
        ref = _member_asset_ref(task.asset_ref, task.title, child.id)
        if ref:
            child.asset_ref = ref
        child = await child.save(someone_typeid)
        # Real hub child (is_child edge) — owner rights cascade; the member's
        # guest-on-parent is cut at the parent by the hub's is_final grant, so
        # siblings never leak.
        await task.create_child(child)
        await child.save(someone_typeid)
        created = True
    try:
        await _invite_member(email, child, task, message=invite_message)
    except Exception as invite_err:  # noqa: BLE001
        if "accept" not in str(invite_err).lower():
            raise
    return child, created


def _apply_group_flip(task: Task, group_name: str | None) -> bool:
    """Mark the parent as a group overview in memory. Returns whether it changed
    — the caller owns the single save, so a flip can ride along with other
    parent-side edits instead of costing a second write."""
    if task.kind == TaskKind.GROUP.value and task.group_name == group_name:
        return False
    task.kind = TaskKind.GROUP.value
    # The group's name is what the owner surface renders ("Owner: <name>") —
    # the task itself is the only place it's persisted.
    task.group_name = group_name
    return True


@action.post(action_name="create-group-task", types=["task"])
async def create_group_task() -> ApiResponse:
    """``POST /graph/task/<id>/create-group-task`` — body carries EITHER
    ``{"group_id": ...}`` (a stored contacts group) OR
    ``{"members": [{user_id?, email?, name?}]}`` (a frontend-computed group
    whose roster is never stored; ``members`` wins if both are present).

    Flips the target task into a group task and creates one member task per
    contacts-group member: local child row (title clone only) → hub child
    (``create_child``, is_child edge) → invitation (editor on child + guest on
    parent). Idempotent per member — re-running completes the remainder.
    """
    task, request_info, body, owner_email = await require_assignable_task("create-group-task")
    # Only the fan-out cares: a member task is already someone's copy, and
    # fanning it out again would nest a group under a group. A plain assign has
    # no such constraint — a sub-task is just a task.
    if task.parent_id:
        raise HTTPException(status_code=400, detail="create-group-task: a member task cannot be fanned out")
    group = await _resolve_group(body)

    members, failed = await _group_members(group, owner_email)
    if not members and not failed:
        raise HTTPException(status_code=400, detail="create-group-task: the contacts group has no members")

    await ensure_task_on_hub(task, request_info.someone_typeid)
    by_assignee = await _existing_children_by_assignee(task)

    created: list[str] = []
    skipped: list[str] = []
    # Member-task typeids only — deliberately NO emails in the response (PII
    # stays out of action payloads); the dialog matches recipient → child via
    # the locally-stored ``assignee`` field on each task row.
    children: list[str] = []
    for email in members:
        try:
            child, was_created = await _fan_out_member(
                task, email, by_assignee.get(email), request_info.someone_typeid
            )
            (created if was_created else skipped).append(email)
            children.append(str(child.typeid))
        except Exception as e:  # noqa: BLE001
            logger.warning("[group-task] member %s failed: %s", email, e)
            failed.append({"email": email, "error": str(e)[:200]})

    # Only flip once a member task actually exists — an all-failed run leaves the
    # task as it was rather than advertising a group with no members.
    if (created or by_assignee) and _apply_group_flip(task, group.name):
        await task.save(request_info.someone_typeid)
        await push_hub_fields(task, ("kind", "group_name"))

    return ApiSuccessResponse(data={"created": created, "skipped": skipped, "failed": failed, "children": children})


@action.post(action_name="sync-group", types=["task"])
async def sync_group() -> ApiResponse:
    """``POST /graph/task/<id>/sync-group`` — pull-based group freshness.

    Owner side (``kind=group``): merge each member task's member-owned fields
    from its hub row (LWW). Member side (``parent_id`` set): merge the parent's
    display fields onto the local parent mirror. Quiet no-op when logged out or
    the hub is unreachable — the UI fires this opportunistically.
    """
    from flow_sdk.cli.auth.hub_login import is_logged_in  # noqa: PLC0415

    request_info = get_current_request_info()
    if not request_info or not request_info.target_entity_typeid:
        raise HTTPException(status_code=400, detail="sync-group: target task typeid required")
    target = request_info.target_entity_typeid
    if target.type != Task.get_type():
        raise HTTPException(status_code=400, detail="sync-group: target must be a task")

    task = await Task.get_one({"id": target.id})
    if task is None:
        raise HTTPException(status_code=404, detail="sync-group: task not found")
    if not is_logged_in():
        return ApiSuccessResponse(data={"synced": 0, "reason": "not logged in"})

    synced = 0
    try:
        if task.kind == TaskKind.GROUP.value:
            synced = await _sync_group_owner(task, request_info.someone_typeid)
        elif task.parent_id:
            synced = await _sync_group_member(task, request_info.someone_typeid)
    except Exception as e:  # noqa: BLE001
        logger.warning("[group-task] sync-group %s failed (non-fatal): %s", target.id, e)
        return ApiSuccessResponse(data={"synced": synced, "reason": str(e)[:200]})
    return ApiSuccessResponse(data={"synced": synced})


async def _sync_group_owner(task: Task, someone_typeid) -> int:
    """Merge member-owned fields from each member task's hub row (LWW), and pull
    each member task's comments (the member's "done + submission url" note)."""
    # Lazy import: flow_message_action imports this module's helpers, so a
    # top-level import would be circular.
    from flow_sdk.app.actions.flow_message_action import _sync_remote_children  # noqa: PLC0415

    children = await Task.get_all({"parent_id": task.id}) or []
    synced = 0
    for child in children:
        if not child.remote or not child.id:
            continue
        # Pull the child's comments FIRST, independent of the task-row LWW
        # below: a new comment (the member's submission note) is an is_child of
        # the member task on the hub and does NOT bump the task's own
        # updated_date, so the ``is_stale`` gate would otherwise skip it. The
        # owner is authorized on the child, so this reflects the comment into
        # the local DB for the group analyzer to read.
        try:
            await _sync_remote_children(child.typeid, BuiltinEntityType.COMMENT.value, someone_typeid)
        except Exception as e:  # noqa: BLE001
            logger.warning("[group-task] comment pull for %s failed (non-fatal): %s", child.id, e)
        hub_row = await HubProxy.try_call("GET", BuiltinEntityType.TASK, child.id)
        if not isinstance(hub_row, dict) or not hub_row.get("id"):
            continue
        if not Task.is_stale(child, hub_row):
            continue
        changed = False
        for k in _MEMBER_OWNED_FIELDS:
            v = hub_row.get(k)
            if isinstance(v, str) and v and getattr(child, k, None) != v:
                setattr(child, k, v)
                changed = True
        # Hub is authoritative here (is_stale passed): completed_at follows the
        # member's row even back to None (member un-done).
        completed = Task._as_datetime(hub_row.get("completed_at"))
        if completed != getattr(child, "completed_at", None):
            child.completed_at = completed
            changed = True
        if not changed:
            continue
        # Carry the hub LWW clock so the local save doesn't run ahead of it.
        hub_updated = Task._as_datetime(hub_row.get("updated_date"))
        if hub_updated is not None:
            child.updated_date = hub_updated
        child.fetched_at = datetime.now(UTC)
        with remote_reflection():
            await child.save(someone_typeid, notify=True)
        synced += 1
    return synced


async def _sync_group_member(child: Task, someone_typeid) -> int:
    """Merge the group parent's display fields onto the local parent mirror.

    The member's own child fields are locally authoritative — never touched.
    No plan/spec pull: the plan is deliberately not shared.
    """
    hub_parent = await HubProxy.try_call("GET", BuiltinEntityType.TASK, child.parent_id, params={"expand": "blobs"})
    if not isinstance(hub_parent, dict) or not hub_parent.get("id"):
        return 0
    parent = await Task.get_one({"id": child.parent_id})
    if parent is None:
        parent = await materialize_remote_task(hub_parent, someone_typeid)
        return 1 if parent is not None else 0
    if not Task.is_stale(parent, hub_parent):
        return 0
    changed = False
    for k in _PARENT_DISPLAY_FIELDS:
        v = hub_parent.get(k)
        if isinstance(v, str) and v and getattr(parent, k, None) != v:
            setattr(parent, k, v)
            changed = True
    for k in _PARENT_DISPLAY_DATETIMES:
        v = Task._as_datetime(hub_parent.get(k))
        if v is not None and v != getattr(parent, k, None):
            setattr(parent, k, v)
            changed = True
    for k in _PARENT_DISPLAY_COLLECTIONS:
        # The hub owns the attachment list; reflect it verbatim (including an
        # empty list, so a member sees the owner's removals). Absent key (older
        # hub / never set) → leave the local value untouched.
        v = hub_parent.get(k)
        if isinstance(v, list) and v != getattr(parent, k, None):
            setattr(parent, k, v)
            changed = True
    if not changed:
        return 0
    hub_updated = Task._as_datetime(hub_parent.get("updated_date"))
    if hub_updated is not None:
        parent.updated_date = hub_updated
    parent.fetched_at = datetime.now(UTC)
    with remote_reflection():
        await parent.save(someone_typeid, notify=True)
    return 1
