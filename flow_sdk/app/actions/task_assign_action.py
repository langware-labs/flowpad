"""``assign-task`` — give ONE task to ONE person.

Assignment is a SHARE, not a fan-out. The task itself goes to the hub and the
assignee is granted ``editor`` on it, so they simply have it — the hub grants an
internal invite's roles at invite time, so no Accept step stands between the ask
and their board (measured against the local hub, 2026-07-28).

There is exactly one row: the task. No child "member task", no ``kind=group``
flip, no ``sync-group`` poll. Those exist for the contacts-group fan-out
(``group_task_action``), where N members each need their own status — at N=1
there is one status and one other writer, so the whole construct collapses.

What keeps one shared row safe is ``TypeInfo.assignee_owned_fields``: the
assignee's hub-reflected write carries only ``status``/``completed_at``, so they
move the work along without rewriting the ask (see
``_hub_reflect.scope_body_to_assignee_fields``).

``group_task_action`` imports its request gate and hub helpers from here — the
group flow depends on the primitive, never the reverse.
"""

from __future__ import annotations

import logging
from datetime import datetime
from json import JSONDecodeError
from typing import Any, Iterable

from fastapi import HTTPException

from flow_sdk.actions import action
from flow_sdk.app.actions.share_action import (
    LOCAL_MODE_SHARE_MESSAGE,
    _local_mode_share_blocked,
)
from flow_sdk.builtin.task import Task
from flow_sdk.builtin.user import User, normalize_email, person_name, recipient_user_id
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.flowpad_types.enums.auth_enums import HubRole, roles_cover
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.request_context.request_info import RequestInfo
from flow_sdk.responses.response import ApiResponse, ApiSuccessResponse

logger = logging.getLogger(__name__)


def assignee_invite_body(
    email: str | None,
    task: Task,
    message: str | None = None,
    *,
    user_id: str | None = None,
    notify_by_email: bool = True,
) -> dict:
    """The ``MembershipRequest`` that hands ``task`` to its assignee — by email, or by hub user id
    for a person the hub knows but whose address we do not.

    ONE target, ``editor`` on the task itself. The group flow's two-target form
    (editor-on-child + guest-on-parent) exists only because it has a child; a
    single-target internal invite auto-grants just the same.

    ``notify_by_email=False`` withholds the hub's invitation email when a
    companion share (e.g. a help-request conversation) already notifies the
    recipient.
    """
    body: dict[str, Any] = {
        **({"recipient_user_id": user_id} if user_id else {"recipient_email": email}),
        "invitation_targets": [{"typeid": f"task-{task.id}", "roles": [HubRole.EDITOR.value]}],
        "message": message or f'You have been assigned the task "{task.title}"',
    }
    if not notify_by_email:
        body["notify_by_email"] = False
    return body


async def ensure_task_on_hub(
    task: Task, someone_typeid, *, notify: bool = True, with_create: dict[str, Any] | None = None
) -> bool:
    """Blob-expand + first-share the task so hub writes can follow.

    Returns True when it shared the task on THIS call. That matters to callers:
    ``share()`` POSTs the entity's whole field body (merged with ``with_create``),
    so a caller that supplies stamps beforehand needs neither a second save nor a
    field push — the hub row already has them before any invite delivers it.
    Sharing is once-only (``remote`` latches), so a re-assign returns False and
    the caller pushes the fields itself.

    ``description`` is a blob — expand it or the hub POST body carries an empty
    body.
    """
    try:
        await task.expand_blobs()
    except Exception as e:  # noqa: BLE001
        logger.warning("[task-assign] blob expansion failed (non-fatal): %s", e)
    if task.remote:
        return False
    from flow_sdk.builtin import task_changes  # noqa: PLC0415

    # Measured before the share: the hub's echo of the create can land first and store the new
    # assignee, and the save below would then see no change and write no hand-over line.
    prior = await task_changes.before(task)
    await task.share(with_create=with_create)
    task.remote = True
    with task_changes.measured_from(prior):
        await task.save(someone_typeid, notify=notify)
    return True


async def push_hub_fields(task: Task, fields: Iterable[str]) -> None:
    """Push named fields to the task's hub row.

    A SERVER-side save never hub-reflects (that's the ``Hub-Reflect`` header the
    client sends), so a field an action writes locally would otherwise never
    reach the hub — the assignee would fetch a row with no ``assignee`` on it.
    Non-fatal: the local write already succeeded.
    """
    names = list(fields)
    if not names:
        return
    try:
        await HubProxy.call(
            "PUT",
            BuiltinEntityType.TASK,
            str(task.id),
            payload={name: _wire(getattr(task, name, None)) for name in names},
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("[task-assign] hub field push %s failed (non-fatal): %s", names, e)


def _wire(value: Any) -> Any:
    """A field value as JSON: a list of TypeIds (``shared_context_entities``) goes as their strings, a
    datetime (``completed_at``) as ISO — else the whole push fails and the other side never sees "done"."""
    if isinstance(value, list):
        return [str(v) for v in value]
    return value.isoformat() if isinstance(value, datetime) else value


async def require_assignable_task(action_name: str) -> tuple[Task, RequestInfo, dict, str | None]:
    """Shared entry gate for the assignment actions.

    Enforces local-mode + cloud login and resolves the target task, returning
    everything both actions need from the request: ``(task, request_info, body,
    owner_email)`` — the owner email comes from the same credentials read as the
    login check rather than a second one.

    Note it does NOT reject a task that has a parent: a sub-task is just a task
    and can be handed to someone. Only the group fan-out cares, and it enforces
    that itself.
    """
    if _local_mode_share_blocked():
        raise HTTPException(status_code=403, detail=LOCAL_MODE_SHARE_MESSAGE)
    from flow_sdk.cli.auth.credentials import load_credentials  # noqa: PLC0415

    creds = load_credentials()
    if not creds or not creds.api_key:
        raise HTTPException(status_code=403, detail=f"Cloud login required to {action_name}")

    task, request_info, body = await _target_task(action_name)
    return task, request_info, body, _signed_in_email(creds)


def _signed_in_email(creds=None) -> str | None:
    """The signed-in hub user's email, from the stored credentials."""
    from flow_sdk.cli.auth.credentials import load_credentials  # noqa: PLC0415

    creds = creds or load_credentials()
    return normalize_email(((creds.user if creds else None) or {}).get("email"))


async def _target_task(action_name: str) -> tuple[Task, RequestInfo, dict]:
    """The task a ``/task/<id>/<action>`` call targets, and its request body."""
    request_info = get_current_request_info()
    if not request_info or not request_info.target_entity_typeid:
        raise HTTPException(status_code=400, detail=f"{action_name}: target task typeid required")
    target = request_info.target_entity_typeid
    if target.type != Task.get_type():
        raise HTTPException(status_code=400, detail=f"{action_name}: target must be a task")

    task = await Task.get_one({"id": target.id})
    if task is None:
        raise HTTPException(status_code=404, detail=f"{action_name}: task not found")

    try:
        body = await request_info.get_post_data() or {}
    except JSONDecodeError:
        body = {}
    return task, request_info, body


async def _invite_assignee(
    task: Task,
    email: str | None,
    message: str | None,
    *,
    user_id: str | None = None,
    notify_by_email: bool = True,
) -> None:
    await HubProxy.call(
        "POST",
        BuiltinEntityType.TASK,
        task.id,
        "members",
        payload=assignee_invite_body(email, task, message, user_id=user_id, notify_by_email=notify_by_email),
        strict=True,
    )


async def _grant_assignee(
    task: Task,
    email: str | None,
    message: str | None,
    someone_typeid,
    *,
    user_id: str | None = None,
    notify: bool = True,
    with_create: dict[str, Any] | None = None,
) -> None:
    """An existing participant changes role through membership, never a second invitation."""
    first_share = await ensure_task_on_hub(task, someone_typeid, notify=notify, with_create=with_create)
    members = [] if first_share else await HubProxy.call("GET", BuiltinEntityType.TASK, task.id, "members", strict=True)
    for member in members:
        if member.get("type", "user") != "user" or member.get("status") != "approved":
            continue
        member_id = member.get("user_id") or member.get("id")
        if not Task.same_person(member_id, member.get("user_email") or member.get("email"), user_id, email):
            continue
        if roles_cover(member.get("roles"), HubRole.EDITOR):
            return
        await HubProxy.call(
            "PUT", BuiltinEntityType.TASK, task.id, "members",
            payload={"user_id": member_id, "roles": [HubRole.EDITOR.value]},
            strict=True,
        )
        return
    await _invite_assignee(task, email, message, user_id=user_id)


async def _known_name(user_id: str | None) -> str:
    """What this computer calls the person with that hub user id, or '' when it knows no such contact."""
    row = await User.get_by_identity(user_id=user_id) if user_id else None
    return person_name(row.name, row.email, user_id) if row and (row.name or row.email) else ""


@action.post(action_name="assign-task", types=["task"])
async def assign_task() -> ApiResponse:
    """``POST /graph/task/<id>/assign-task`` — give this task to ONE person.

    Body: ``{"user_id"?: ..., "email"?: ..., "name"?: ..., "message"?: ...}`` — the person by their hub
    user id, by email, or both. The user id is the identity; an email alone is for a person we know
    only by address.

    Stamps the assignee and the reporter (id and email), puts the task on the hub, and grants the
    assignee ``editor`` on it. Their status changes reflect back automatically
    (the hub pushes the row to every role-holder), so there is nothing to sync
    and nothing to accept.

    A private task assigned to yourself stays local. On a shared task, changing
    responsibility leaves the participants' existing access intact.
    """
    task, request_info, body, owner_email = await require_assignable_task("assign-task")

    email = normalize_email(body.get("email"))
    user_id = recipient_user_id(body.get("user_id"))
    if not email and not user_id:
        raise HTTPException(status_code=400, detail="assign-task: 'user_id' or 'email' required")
    try:
        data = await hand_over(
            task,
            user_id=user_id,
            email=email,
            name=str(body.get("name") or "").strip(),
            message=str(body.get("message") or "").strip() or None,
            someone_typeid=request_info.someone_typeid,
            owner_email=owner_email,
        )
    except HubError as e:
        return e.fail_response("Could not assign the task")
    return ApiSuccessResponse(data=data)


async def hand_over(
    task: Task,
    *,
    user_id: str | None,
    email: str | None,
    name: str = "",
    message: str | None = None,
    someone_typeid,
    owner_email: str | None = None,
) -> dict:
    """Make that person ``task``'s assignee: on the hub first (a refusal there raises ``HubError`` and
    leaves the task as it was), then here. The one hand-over, for ``assign-task`` and for a message that
    hands its task over (``add_message``'s ``hand_to``)."""
    from flow_sdk.builtin import task_changes  # noqa: PLC0415
    from flow_sdk.tasks.identity import local_user_id  # noqa: PLC0415

    prior = await task_changes.before(task)
    if prior is not None:
        prior[task_changes.ASSIGNEE_NAME] = name or (await _known_name(user_id) if not email else "")
    my_id = local_user_id() or None
    owner_email = owner_email or _signed_in_email()
    reporter_id, reporter = task.reporter_as(my_id, owner_email)
    mine = Task.same_person(user_id, email, my_id, owner_email)
    hand_back = task.remote and task.is_reporter(user_id, email)
    stamps = {"assignee_id": user_id, "assignee": email, "reporter_id": reporter_id, "reporter": reporter}
    prior_stamps = {field: getattr(task, field, None) for field in stamps}
    was_remote = bool(task.remote)
    try:
        # On first share, carry ``stamps`` in the hub CREATE body so the row already
        # names the assignee when POST /members immediately delivers it to them —
        # without mutating the local task (which would emit a speculative history
        # comment or a cloud chip still attributed to the old assignee). On an
        # already-shared task, grant access before PUT so a refused invite never
        # announces a handover to existing participants.
        if not mine and not hand_back:
            await _grant_assignee(
                task,
                email,
                message,
                someone_typeid,
                user_id=user_id,
                notify=False,
                with_create=stamps,
            )
        if was_remote:
            await HubProxy.call("PUT", BuiltinEntityType.TASK, task.id, payload=stamps, strict=True)
    except HubError:
        if not was_remote and task.remote:
            # First share created the hub row with ``stamps`` before the invite failed;
            # restore the prior stamps (nobody else holds access yet) and announce the
            # latched ``remote=True`` locally so the UI does not keep showing a local task.
            try:
                await HubProxy.call("PUT", BuiltinEntityType.TASK, task.id, payload=prior_stamps)
            except Exception as revert_err:  # noqa: BLE001
                logger.warning("[task-assign] could not revert hub stamps after refused invite: %s", revert_err)
            await task.notify_updated()
        raise

    for field, value in stamps.items():
        setattr(task, field, value)
    with task_changes.measured_from(prior):
        await task.save(someone_typeid)
    return {"self": mine, "assignee_id": user_id, "assignee": email}


async def assign_on_hub(
    task: Task,
    *,
    email: str | None,
    someone_typeid,
    message: str | None = None,
    user_id: str | None = None,
    notify_by_email: bool = True,
) -> None:
    """Put ``task`` on the hub and give it to its assignee. Safe to repeat: the share is once-only,
    and the hub answers an invite the assignee already holds as done (hub f9ff57ace) — so a retry
    after any failure goes through instead of 400ing forever. Raises ``HubError``."""
    # A first share POSTs the full field body (stamps included) and persists the
    # row, so only a RE-assign needs the extra save + field push — a server-side
    # save never hub-reflects.
    if not await ensure_task_on_hub(task, someone_typeid):
        await task.save(someone_typeid)
        await push_hub_fields(task, ("assignee_id", "assignee", "reporter_id", "reporter"))
    await _invite_assignee(task, email, message, user_id=user_id, notify_by_email=notify_by_email)


@action.post(action_name="link-conversation", types=["task"])
async def link_conversation() -> ApiResponse:
    """``POST /graph/task/<id>/link-conversation`` — the conversation this task was asked in.

    Body: ``{"conversation_id": ...}``. The link is the task's ``conversation-<id>`` shared context entry
    (one per task), mirrored as a context edge here and travelling with the task to the other side.
    """
    task, request_info, body = await _target_task("link-conversation")
    conversation_id = str(body.get("conversation_id") or "").strip()
    if not conversation_id:
        raise HTTPException(status_code=400, detail="link-conversation: 'conversation_id' required")
    task.link_conversation(conversation_id)
    await task.save(request_info.someone_typeid)
    if task.remote:
        await push_hub_fields(task, ["shared_context_entities"])  # the other side finds the same conversation
    return ApiSuccessResponse(data={"conversation_id": conversation_id})
