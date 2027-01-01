"""A person's task moves only by an outcome named for it: on a message (``task_id`` + ``outcome``, carried as a
value both machines apply) or by hand (``flow task status``). A plain message moves nothing, whoever wrote it.

These drive the real send handler and the real arrival path (real entities, real persistence, no mocks).
"""

from __future__ import annotations

import uuid

import pytest

from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message
from flow_sdk.app.actions.notification_action import handle_add_message
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.task import Task
from flow_sdk.builtin.user import User
from flow_sdk.fs_store.record_paths import (
    get_default_records_data_root,
    get_default_records_root,
    set_default_records_data_root,
    set_default_records_root,
)
from flow_sdk.schema.data_spec.task_outcome_spec import TaskOutcome, outcome_attachment
from flow_sdk.schema.data_spec.task_spec import TaskKind, TaskStatus, status_family

pytestmark = [pytest.mark.timeout(30)]  # do not increase timeout without approval


@pytest.fixture
def records_root(tmp_path):
    """Records and blobs under tmp_path (a Task's body is a blob: a storage fallback outside a service)."""
    from flow_sdk.config import default_service_config  # noqa: PLC0415
    from flow_sdk.request_context import methods as _ctx  # noqa: PLC0415
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver  # noqa: PLC0415

    prev_dev = default_service_config.development
    default_service_config.development = True
    _ctx.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path / "blobs")))
    orig_root = get_default_records_root()
    orig_data = get_default_records_data_root()
    set_default_records_root(tmp_path)
    set_default_records_data_root(tmp_path)
    try:
        yield tmp_path
    finally:
        set_default_records_root(orig_root)
        set_default_records_data_root(orig_data)
        _ctx.set_default_test_storage_fallback(None)
        default_service_config.development = prev_dev


ASKER = "asker@example.com"


async def _help_task(
    *, assignee: str, status: str = TaskStatus.TO_DO.value, kind: TaskKind = TaskKind.VIBE, reporter: str | None = ASKER
) -> tuple[str, Task]:
    conv_id = str(uuid.uuid4())
    await Conversation.model_validate({"id": conv_id, "remote": False}).save(None)
    task = Task(
        placement="instance",
        title=f"help {conv_id[:6]}",
        kind=kind,
        assignee=assignee,
        reporter=reporter,
    )
    task.link_conversation(conv_id)
    task.status = status
    return conv_id, await task.save()


async def _me() -> tuple[str, str]:
    """This machine's user — the desktop's local user row, as bootstrap makes it: (email, typeid).
    The email is the help task's assignee; the typeid is who sends."""
    local = await User.get_local()
    if local is None:
        local = await User(uname="local", name="Me", email=f"me-{uuid.uuid4().hex[:6]}@example.com").save()
    return local.email, f"user-{local.id}"


async def _status(task: Task) -> str:
    return str((await Task.get_one({"id": task.id})).status)


async def _their_message(conv_id: str, **extra) -> None:
    await materialize_flow_message(
        {
            "id": str(uuid.uuid4()),
            "conversation_id": conv_id,
            "text": "it happened again",
            "sender_id": "someone-else",
            **extra,
        },
        conv_id,
        someone_typeid=None,
        notify=False,
    )


def test_waiting_reply_is_still_open():
    assert status_family(TaskStatus.WAITING_REPLY.value) == TaskStatus.IN_PROGRESS.value


async def _send(conv_id: str, sender: str, text: str = "", **outcome) -> dict:
    """A message I send; ``task_id`` / ``outcome`` / ``hand_to`` say what it does to a task. The answer's body."""
    response = await handle_add_message({"conversation_id": conv_id, "message": text or "-", **outcome}, sender)
    return response.model_dump(mode="json")


def _carrying(task: Task, outcome: str) -> dict:
    return {"attachment": [outcome_attachment(TaskOutcome(task_id=str(task.id), outcome=outcome))]}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [TaskKind.VIBE, TaskKind.STANDARD])
async def test_a_plain_message_moves_nothing(records_root, kind):
    """The 2026-12-21 case: "fixed, please check" as a plain message is a note. Nobody's message is a guess."""
    me, sender = await _me()
    conv_id, task = await _help_task(assignee=me, kind=kind)
    sent = await _send(conv_id, sender, "fixed, please check")
    assert await _status(task) == "to_do"
    assert [t["id"] for t in sent["data"]["open_tasks"]] == [task.id], "the answer shows what the message left open"
    await _their_message(conv_id)
    assert await _status(task) == "to_do"


@pytest.mark.asyncio
async def test_a_message_with_an_outcome_moves_its_one_task_and_says_who_acts_next(records_root):
    me, sender = await _me()
    conv_id, task = await _help_task(assignee=me)
    _, other = await _help_task(assignee=me)
    other.link_conversation(conv_id)
    other = await other.save()

    sent = await _send(conv_id, sender, "fixed, please check", task_id=task.id, outcome="waiting")
    moved = {t["id"]: t for t in sent["data"]["open_tasks"]}
    waiting, untouched = moved[task.id], moved[other.id]
    assert (waiting["status"], waiting["acts_next"]) == ("waiting_reply", waiting["reporter"])  # the asker's turn
    assert waiting["reporter"] != waiting["assignee"]
    assert (untouched["status"], untouched["acts_next"]) == ("to_do", untouched["assignee"]), "the other task is untouched"

    await _their_message(conv_id, **_carrying(task, "open"))  # "still happening", said for this task
    assert await _status(task) == "to_do"
    await _send(conv_id, sender, "all three are in", task_id=task.id, outcome="done")
    saved = await Task.get_one({"id": task.id})
    assert saved.status == "done" and saved.completed_at is not None
    assert await _status(other) == "to_do"


@pytest.mark.asyncio
async def test_a_refused_outcome_sends_nothing(records_root):
    """Checked whole before anything is written: no id, a task of mine alone told to wait, another
    conversation's task, a delegated one, a finished one."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    me, sender = await _me()
    conv_id, task = await _help_task(assignee=me)
    _, mine_alone = await _help_task(assignee=me, reporter=me)  # "Task it": I asked and I do it
    mine_alone.link_conversation(conv_id)
    mine_alone = await mine_alone.save()
    _, elsewhere = await _help_task(assignee=me)
    _, delegated = await _help_task(assignee=me)
    delegated.link_conversation(conv_id)
    delegated.owner = "subagent:general-worker"
    await delegated.save()
    _, finished = await _help_task(assignee=me, status=TaskStatus.DONE.value)
    finished.link_conversation(conv_id)
    await finished.save()

    for said, why in [
        ({"outcome": "done"}, "by its id"),
        ({"task_id": task.id}, "say what the message does"),
        ({"task_id": task.id, "outcome": "later"}, "no status"),
        ({"task_id": mine_alone.id, "outcome": "waiting"}, "nobody else is on task"),
        ({"task_id": elsewhere.id, "outcome": "done"}, "not a task of conversation"),
        ({"task_id": delegated.id, "outcome": "done"}, "delegated"),
        ({"task_id": finished.id, "outcome": "open"}, "already done"),
        ({"task_id": task.id, "outcome": "done", "hand_to": {"email": ASKER}}, "handed over starts open"),
    ]:
        body = await _send(conv_id, sender, "fixed", **said)
        assert body["status"] != "SUCCESS" and why in body["message"], (said, body)
    assert await FlowMessage.sent_in(conv_id) == []
    assert await _status(task) == "to_do" and await _status(mine_alone) == "to_do"


@pytest.mark.asyncio
async def test_an_older_outcome_does_not_undo_a_newer_one(records_root):
    me, sender = await _me()
    conv_id, task = await _help_task(assignee=me)
    await _send(conv_id, sender, "done on my side", task_id=task.id, outcome="waiting")
    await _their_message(conv_id, sent_at="2020-01-01T00:00:00+00:00", **_carrying(task, "open"))  # a catch-up
    assert await _status(task) == "waiting_reply"


@pytest.mark.asyncio
async def test_an_arriving_outcome_leaves_a_hub_held_task_to_the_hubs_row(records_root):
    """Two people act at the same moment: each machine would end on the other's word. The hub's row decides."""
    me, sender = await _me()
    conv_id, task = await _help_task(assignee=me)
    task.remote = True
    await task.save()
    await _their_message(conv_id, **_carrying(task, "in_progress"))
    assert await _status(task) == "to_do"


async def _said(conv_id: str) -> list[str]:
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    return [fm.text for fm in await FlowMessage.get_all({"conversation_id": conv_id}) or []]


@pytest.mark.asyncio
async def test_a_message_that_moves_a_task_is_the_only_thing_said_in_its_conversation(records_root):
    """The move is history on the task (one comment), and the message that made it is what the
    conversation reads: no second line saying the same."""
    from flow_sdk.builtin.comment import Comment  # noqa: PLC0415

    me, sender = await _me()
    conv_id, task = await _help_task(assignee=me, kind=TaskKind.STANDARD)
    await _send(conv_id, sender, "fixed, please check", task_id=task.id, outcome="waiting")
    saved = await Task.get_one({"id": task.id})
    assert [str(r) for r in saved.shared_context_entities] == [f"conversation-{conv_id}"]  # the link travels
    history = await Comment.get_all({"parent_type_id": str(saved.typeid)})
    assert [(c.data or {}).get("text") for c in history] == ["Status: Waiting reply"]
    assert await _said(conv_id) == ["fixed, please check"]


@pytest.mark.asyncio
async def test_a_status_set_by_hand_is_said_in_the_tasks_conversation(records_root):
    """No message made this move, so the conversation is told: one line, naming the task."""
    me, _ = await _me()
    conv_id, task = await _help_task(assignee=me, kind=TaskKind.STANDARD)

    body = await _post_status({"status": "in_progress", "task_id": task.id})
    assert body["data"]["status"] == "in_progress", body
    assert await _said(conv_id) == [f"{task.title} · Status: In progress"]


@pytest.mark.asyncio
async def test_an_edit_by_hand_changes_the_task_and_is_said_in_its_conversation(records_root):
    me, _ = await _me()
    conv_id, task = await _help_task(assignee=me, kind=TaskKind.STANDARD)

    body = await _post_status({"task_id": task.id, "description": "now with docs"}, "task-edit")
    assert body["status"] == "SUCCESS", body
    stored = await Task.get_one({"id": task.id})
    await stored.expand_blobs()
    assert stored.description == "now with docs"
    assert await _said(conv_id) == [f"{task.title} · Description updated"]

    body = await _post_status({"task_id": task.id, "description": "now with docs"}, "task-edit")
    assert body["status"] != "SUCCESS" and "nothing changed" in body["message"], body


async def _post_status(payload: dict, route: str = "task-status") -> dict:
    """The route ``flow task status`` (or ``flow task edit``) calls, in-process (real router, no server)."""
    from fastapi import FastAPI  # noqa: PLC0415
    from httpx import ASGITransport, AsyncClient  # noqa: PLC0415

    from flow_sdk.server.routes.tasks import router  # noqa: PLC0415

    app = FastAPI()
    app.include_router(router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        return (await client.post(f"/api/v1/{route}", json=payload)).json()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [TaskKind.VIBE, TaskKind.STANDARD])
async def test_status_by_hand_names_the_task_by_its_id(records_root, kind):
    """A conversation names no task: the refusal lists its open ones (a help request's, or one a message
    opened), and only the id moves one."""
    me, _ = await _me()
    conv_id, task = await _help_task(assignee=me, kind=kind)

    body = await _post_status({"status": "done", "conversation_id": conv_id})
    assert body["status"] != "SUCCESS" and task.id in body["message"], body
    assert await _status(task) == "to_do"

    body = await _post_status({"status": "done", "task_id": task.id})
    assert body["data"]["status"] == "done"
    assert (await Task.get_one({"id": task.id})).completed_at is not None


@pytest.mark.asyncio
async def test_status_by_hand_refuses_a_delegated_task_and_an_unknown_status(records_root):
    conv_id, task = await _help_task(assignee="someone@example.com")
    assert "no status" in (await _post_status({"status": "later", "task_id": task.id}))["message"]

    delegated = Task(placement="instance", title="delegated", owner="subagent:general-worker")
    delegated = await delegated.save()
    body = await _post_status({"status": "done", "task_id": delegated.id})
    assert body["status"] != "SUCCESS" and "delegated" in body["message"]


def test_a_pushed_date_is_json():
    """``completed_at`` broke the hub push, so "done" never reached the other side (stress run 2026-12-03)."""
    import datetime as dt
    import json

    from flow_sdk.app.actions.task_assign_action import _wire

    assert json.dumps(_wire(dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc))) == '"2026-12-03T00:00:00+00:00"'


@pytest.mark.asyncio
async def test_a_task_with_someone_else_on_it_is_pushed_even_unmarked(records_root, monkeypatch):
    """A copy that arrived with its message before the hub's create is not marked ``remote``: the asker
    must still see the helper's action (stress run 2026-12-03: 8 minutes late without the push)."""
    import flow_sdk.app.actions.task_assign_action as assign

    pushed: list = []

    async def push(task, fields):
        pushed.append((task.id, list(fields)))

    monkeypatch.setattr(assign, "push_hub_fields", push)
    me, sender = await _me()
    conv_id, task = await _help_task(assignee=me, reporter=None)
    await _send(conv_id, sender, task_id=task.id, outcome="in_progress")
    assert pushed == []  # only me on it: nothing to tell anyone
    task = await Task.get_one({"id": task.id})
    task.reporter = ASKER
    await task.save()
    await _send(conv_id, sender, task_id=task.id, outcome="waiting")
    assert pushed == [(task.id, ["status", "completed_at"])]


@pytest.mark.asyncio
async def test_a_task_the_hub_has_is_adopted_before_it_moves(records_root, monkeypatch):
    """Only the message's copy here (the hub's create was lost across a restart): the hub's row is taken
    first, so the action reaches the asker and her later answers reach this machine."""
    import flow_sdk.app.actions.task_assign_action as assign
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    pushed: list = []

    async def push(task, fields):
        pushed.append(task.id)

    me, sender = await _me()
    conv_id, task = await _help_task(assignee=me, reporter=None)

    async def hub_get(method, entity_type, entity_id=None, *a, **k):
        return {"id": entity_id, "title": task.title, "reporter": "asker@example.com", "assignee": me, "kind": "vibe"}

    monkeypatch.setattr(assign, "push_hub_fields", push)
    monkeypatch.setattr(HubProxy, "call", hub_get)
    await _send(conv_id, sender, task_id=task.id, outcome="in_progress")
    saved = await Task.get_one({"id": task.id})
    assert saved.remote and saved.reporter == "asker@example.com" and saved.status == "in_progress"
    assert pushed == [task.id]


async def test_a_change_missed_while_offline_arrives_on_reconnect(records_root, monkeypatch):
    """The hub announces a task change once; a machine that was not connected takes it at the catch-up."""
    from datetime import datetime, timedelta, timezone

    from flow_sdk.app.actions.task_receive import catch_up_open_remote_tasks
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    me, _ = await _me()
    _, task = await _help_task(assignee=me)
    task.remote = True
    await task.save()
    _, closed = await _help_task(assignee=me)
    closed.remote, closed.status = True, "done"
    await closed.save()
    asked: list = []

    async def hub_walk(entity_type, *, match=None, **k):
        from flow_sdk.cloud_client.hub_proxy import HubWalk

        asked.extend(match["operands"][1])
        later = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()
        out = HubWalk()
        out.rows = [
            {
                "id": i,
                "title": task.title,
                "assignee": me,
                "kind": "vibe",
                "status": "waiting_reply",
                "updated_date": later,
            }
            for i in match["operands"][1]
        ]
        return out

    monkeypatch.setattr(HubProxy, "walk", hub_walk)
    await catch_up_open_remote_tasks(None)

    assert (await Task.get_one({"id": task.id})).status == "waiting_reply"
    assert closed.id not in asked, "a closed task is not asked for"


async def test_words_changed_while_offline_arrive_on_reconnect(records_root, monkeypatch):
    """The hub's lists leave a task's description out, so the catch-up asks for it — once, only for a task that changed."""
    from datetime import timedelta

    from flow_sdk.app.actions.task_receive import catch_up_open_remote_tasks
    from flow_sdk.cloud_client.hub_proxy import HubProxy, HubWalk

    me, _ = await _me()
    tasks = {t.id: t for t in [(await _help_task(assignee=me))[1] for _ in range(2)]}
    for task in tasks.values():
        task.remote, task.description = True, "old words"
        await task.save()
    changed, same = tasks
    asked: list = []

    async def hub_walk(entity_type, *, match=None, **k):
        out = HubWalk()
        out.rows = [{"id": i, "title": t.title, "assignee": me, "description": "",
                     "updated_date": (t.updated_date + timedelta(minutes=i == changed)).isoformat()} for i, t in tasks.items()]
        return out

    async def hub_get(method, entity_type, entity_id=None, *a, **k):
        asked.append(entity_id)
        return {"id": entity_id, "description": "new words"}

    monkeypatch.setattr(HubProxy, "walk", hub_walk)
    monkeypatch.setattr(HubProxy, "try_call", hub_get)
    await catch_up_open_remote_tasks(None)

    here = await Task.get_one({"id": changed})
    await here.expand_blobs()
    assert here.description == "new words"
    assert asked == [changed]


@pytest.mark.asyncio
async def test_a_task_deleted_on_the_hub_stops_waiting_here(records_root):
    """The asker deleted the task: the hub's delete must take it off the helper's open list."""
    from flow_sdk.cloud_client.hub_bridge import hub_ws_bridge

    me, _ = await _me()
    _, task = await _help_task(assignee=me)
    task.remote, task.reporter = True, "asker@example.com"
    await task.save()
    await hub_ws_bridge._on_data_op({"op": "delete", "to_entity": f"task-{task.id}", "data": None})

    left = await Task.get_one({"id": task.id})
    assert status_family(str(left.status)) == TaskStatus.DONE.value, f"still open: {left.status}"


@pytest.mark.asyncio
async def test_person_ask_withholds_duplicate_task_invite_email(records_root, monkeypatch):
    """``_open_person_ask`` shares both the task and the conversation to the same helper: the
    conversation share carries the invitation email, so the companion task ``/members`` call
    must send ``notify_by_email: False`` (while standalone ``assignee_invite_body`` keeps emailing)."""
    from flow_sdk.app.actions import ask_for_help_action as afh
    from flow_sdk.app.actions import task_assign_action as assign
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.flow_message import FlowMessage
    from flow_sdk.cloud_client import client_hooks
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    conv_id, task = await _help_task(assignee="bob@local.test")
    assert "notify_by_email" not in assign.assignee_invite_body("bob@local.test", task)
    assert assign.assignee_invite_body("bob@local.test", task, notify_by_email=False)["notify_by_email"] is False

    conv = Conversation(id=conv_id, title="printer", members=[{"email": "bob@local.test"}])
    await conv.save()
    opening = FlowMessage(conversation_id=conv_id, text="printer jammed")

    hub_calls: list[tuple[str, str, str | None, dict | None]] = []
    conv_shares: list[dict] = []

    async def fake_ensure(t, someone_typeid, **kwargs):
        t.remote = True
        return True

    async def fake_hub_call(method, entity_type, entity_id=None, action=None, payload=None, **kwargs):
        hub_calls.append((method, str(entity_type), action, payload))
        return {}

    async def fake_conv_share(self, **kwargs):
        conv_shares.append(kwargs)
        return self

    async def fake_cred():
        return ("http://hub.local", "tok")

    monkeypatch.setattr(assign, "ensure_task_on_hub", fake_ensure)
    monkeypatch.setattr(HubProxy, "call", fake_hub_call)
    monkeypatch.setattr(Conversation, "share", fake_conv_share)
    monkeypatch.setattr(client_hooks, "resolve_hub_credential", fake_cred)

    await afh._open_person_ask(conv, opening)

    assert len(hub_calls) == 1
    method, entity_type, action, payload = hub_calls[0]
    assert (method, entity_type, action) == ("POST", "task", "members")
    assert payload is not None and payload.get("notify_by_email") is False
    assert payload.get("recipient_email") == "bob@local.test"
    assert len(conv_shares) == 1 and conv_shares[0]["recipients"] == ["bob@local.test"]
    assert conv_shares[0].get("notify_by_email", True) is True, "the conversation share still emails"
    assert conv_shares[0]["invitation"] == {"message": "printer jammed"}, "and the email says what was asked"
