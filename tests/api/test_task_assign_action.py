"""``assign-task`` — one task, one assignee, one editor invite (hub faked).

The contract this pins is the whole point of decoupling the task primitive from
the contacts-group fan-out: handing a task to ONE person creates NO second row
and leaves the sender's task a plain task. It used to be implemented as "a group
of one", which minted a child member task and flipped the sender's own task to
``kind=group`` named after the assignee.

Group fan-out lives in ``test_group_task_action.py``; the shared faked-hub
fixtures are in ``conftest.py``.
"""

from __future__ import annotations

import uuid
from collections import namedtuple

import pytest

from flow_sdk.builtin.task import Task
from flow_sdk.schema.data_spec.task_spec import TaskKind

pytestmark = pytest.mark.asyncio

GRAPH = "/api/v1/graph"

_Creds = namedtuple("_Creds", "api_key")


async def _create(client, type_name: str, body: dict) -> dict:
    resp = await client.post(f"{GRAPH}/{type_name}", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


async def _assign(client, task_id: str, **body):
    resp = await client.post(f"{GRAPH}/task/{task_id}/assign-task", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


async def test_assign_shares_the_task_and_grants_the_assignee_editor(bootstrapped_client, hub_faked):
    task = await _create(
        bootstrapped_client,
        "task",
        {"type": "task", "title": "Fix Login Assignment"},
    )

    data = await _assign(
        bootstrapped_client, task["id"], email="Bob@X.com", name="Bob", message="please take a look"
    )
    assert data == {"self": False, "assignee_id": None, "assignee": "bob@x.com"}

    row = await Task.get_one({"id": task["id"]})
    assert row.assignee == "bob@x.com"
    assert row.reporter == "owner@x.com"
    assert row.remote is True, "the task itself goes to the hub — that IS the assignment"

    # THE contract: no second row, and the sender's task is still a plain task.
    assert await Task.get_all({"parent_id": task["id"]}) == []
    assert row.kind == TaskKind.STANDARD.value
    assert row.group_name is None
    # The only hub child is the hand-over's history comment (``task_changes``) — never a member task.
    from flow_sdk.builtin.comment import Comment  # noqa: PLC0415

    children = [cid for _parent, cid in hub_faked["children"]]
    assert all([await Comment.get_one({"id": cid}) for cid in children]), "no member task is created for a single assignee"

    # One invitation, one target: editor on the task itself.
    member_posts = [p for p in hub_faked["posts"] if p[0].endswith("/members")]
    assert len(member_posts) == 1
    path, body = member_posts[0]
    assert path == f"/graph/task/{task['id']}/members"
    assert body["recipient_email"] == "bob@x.com"
    assert body["invitation_targets"] == [{"typeid": f"task-{task['id']}", "roles": ["editor"]}]
    assert body["message"] == "please take a look"

    # First share carries the assignment stamps in the hub CREATE body so the row
    # already names the assignee when POST /members immediately delivers it to them.
    assert len(hub_faked["shares"]) == 1
    shared_id, shared_body = hub_faked["shares"][0]
    assert shared_id == task["id"]
    assert shared_body["assignee"] == "bob@x.com"
    assert shared_body["assignee_id"] is None
    assert shared_body["reporter"] == "owner@x.com"
    assert shared_body["reporter_id"] is None
    assert hub_faked["calls"] == [("POST", "members")]


async def test_assign_is_idempotent(bootstrapped_client, hub_faked):
    task = await _create(
        bootstrapped_client,
        "task",
        {"type": "task", "title": "Fix Login Idempotently"},
    )
    await _assign(bootstrapped_client, task["id"], email="bob@x.com")
    await _assign(bootstrapped_client, task["id"], email="bob@x.com")

    assert await Task.get_all({"parent_id": task["id"]}) == []
    row = await Task.get_one({"id": task["id"]})
    assert row.assignee == "bob@x.com"
    assert row.kind == TaskKind.STANDARD.value


async def test_reassigning_moves_the_task_to_someone_else(bootstrapped_client, hub_faked):
    task = await _create(
        bootstrapped_client,
        "task",
        {"type": "task", "title": "Fix Login Reassignment"},
    )
    await _assign(bootstrapped_client, task["id"], email="bob@x.com")
    await _assign(bootstrapped_client, task["id"], email="carol@x.com")

    row = await Task.get_one({"id": task["id"]})
    assert row.assignee == "carol@x.com"
    assert row.reporter == "owner@x.com", "the reporter is stamped once and stays"
    invited = [b["recipient_email"] for p, b in hub_faked["posts"] if p.endswith("/members")]
    assert invited == ["bob@x.com", "carol@x.com"]

    # A server-side save never hub-reflects. The hub row must carry the handover.
    pushed = [p for p in hub_faked["puts"] if p[0] == f"/graph/task/{task['id']}"]
    assert pushed and pushed[-1][1] == {
        "assignee_id": None, "assignee": "carol@x.com", "reporter_id": None, "reporter": "owner@x.com",
    }
    assert not hub_faked["deletes"]


async def test_assign_existing_participant_promotes_without_reinviting(bootstrapped_client, hub_faked):
    from flow_sdk.api.api_types.identifier import mint_uuid

    task = await _create(bootstrapped_client, "task", {"type": "task", "title": "Discuss and assign"})
    await _assign(bootstrapped_client, task["id"], email="bob@x.com")
    person = mint_uuid()
    hub_faked["members"].append({"user_email": "carol@x.com", "user_id": person,
                                 "status": "approved", "roles": ["reader", "runner"]})
    await _assign(bootstrapped_client, task["id"], email="carol@x.com")
    assert hub_faked["calls"][-3:] == [("GET", "members"), ("PUT", "members"), ("PUT", None)]
    assert hub_faked["puts"][-2][1] == {"user_id": person, "roles": ["editor"]}
    hub_faked["members"].append({"user_email": "bob@x.com", "user_id": mint_uuid(),
                                 "status": "approved", "roles": ["admin"]})
    await _assign(bootstrapped_client, task["id"], email="bob@x.com")
    assert hub_faked["calls"][-2:] == [("GET", "members"), ("PUT", None)], "never demote an admin"


async def test_refused_grant_never_announces_a_handover(bootstrapped_client, hub_faked, monkeypatch):
    from flow_sdk.builtin.comment import Comment
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.cloud_client.shared.errors import HubError

    task = await _create(bootstrapped_client, "task", {"type": "task", "title": "Keep assignment"})
    await _assign(bootstrapped_client, task["id"], email="bob@x.com")
    recorded = HubProxy.call

    async def refuse(method, *args, **kwargs):
        if method == "POST":
            raise HubError(403, "No invite access")
        return await recorded(method, *args, **kwargs)

    monkeypatch.setattr(HubProxy, "call", staticmethod(refuse))
    resp = await bootstrapped_client.post(f"{GRAPH}/task/{task['id']}/assign-task", json={"email": "carol@x.com"})
    assert "No invite access" in resp.text
    assert (await Task.get_one({"id": task["id"]})).assignee == "bob@x.com"
    changes = await Comment.get_all({"parent_type_id": f"task-{task['id']}"})
    assert [c.data["to"] for c in changes] == ["bob@x.com"]
    assert hub_faked["puts"] == []


async def test_assigning_to_yourself_stays_local(bootstrapped_client, hub_faked):
    task = await _create(bootstrapped_client, "task", {"type": "task", "title": "Mine"})

    data = await _assign(bootstrapped_client, task["id"], email="owner@x.com")
    assert data == {"self": True, "assignee_id": None, "assignee": "owner@x.com"}

    row = await Task.get_one({"id": task["id"]})
    assert row.assignee == "owner@x.com"
    assert row.remote is not True, "nothing was shared"
    assert hub_faked["posts"] == [] and hub_faked["puts"] == []


async def test_assign_requires_a_person(bootstrapped_client, hub_faked):
    task = await _create(bootstrapped_client, "task", {"type": "task", "title": "Fix Login Person Requirement"})
    resp = await bootstrapped_client.post(f"{GRAPH}/task/{task['id']}/assign-task", json={"name": "Nobody"})
    assert resp.status_code == 400
    assert "user_id" in resp.text and "email" in resp.text


ME, BOB, CAROL = (str(uuid.uuid4()) for _ in range(3))


@pytest.fixture
def signed_in_as_me(monkeypatch):
    """The signed-in person has a hub user id, as every cloud login does."""
    monkeypatch.setattr("flow_sdk.tasks.identity.local_user_id", lambda: ME)


async def test_assign_by_user_id_alone(bootstrapped_client, hub_faked, signed_in_as_me):
    """The hub names a person by user id and never discloses their email: the id is enough, and it is
    what the task records, what the invitation is addressed to and what the history calls them by name."""
    from flow_sdk.builtin.comment import Comment  # noqa: PLC0415

    task = await _create(bootstrapped_client, "task", {"type": "task", "title": "Known by id"})
    data = await _assign(bootstrapped_client, task["id"], user_id=BOB, name="Bob")
    assert data == {"self": False, "assignee_id": BOB, "assignee": None}

    row = await Task.get_one({"id": task["id"]})
    assert (row.assignee_id, row.assignee) == (BOB, None)
    assert (row.reporter_id, row.reporter) == (ME, "owner@x.com")
    assert row.is_assignee(BOB) and not row.is_assignee(ME, "owner@x.com")
    [(_path, invite)] = [p for p in hub_faked["posts"] if p[0].endswith("/members")]
    assert invite["recipient_user_id"] == BOB and "recipient_email" not in invite
    changes = await Comment.get_all({"parent_type_id": f"task-{task['id']}"})
    assert [c.data["text"] for c in changes] == ["Assigned to Bob"]

    # An existing participant, found by id, is promoted — never invited a second time.
    hub_faked["members"].append({"user_id": CAROL, "status": "approved", "roles": ["reader", "runner"]})
    await _assign(bootstrapped_client, task["id"], user_id=CAROL)
    assert hub_faked["calls"][-3:] == [("GET", "members"), ("PUT", "members"), ("PUT", None)]
    assert hub_faked["puts"][-1][1] == {
        "assignee_id": CAROL, "assignee": None, "reporter_id": ME, "reporter": "owner@x.com",
    }


async def test_my_own_id_is_me_and_a_row_with_only_my_email_is_still_mine(
    bootstrapped_client, hub_faked, signed_in_as_me
):
    task = await _create(bootstrapped_client, "task", {"type": "task", "title": "Mine by id"})
    data = await _assign(bootstrapped_client, task["id"], user_id=ME)
    assert data["self"] is True and hub_faked["posts"] == [], "nothing was shared"

    # A row written before the ids carries emails only: the email still says whose it is.
    old = await _create(bootstrapped_client, "task", {"type": "task", "title": "Old row", "assignee": "owner@x.com"})
    row = await Task.get_one({"id": old["id"]})
    assert row.is_assignee(ME, "owner@x.com") and not row.is_assignee(BOB, "bob@x.com")


async def test_the_assignee_hands_the_task_back_by_id(bootstrapped_client, hub_faked, signed_in_as_me):
    """A task that came from the hub, asked by BOB and assigned to me: giving it back is a field write —
    the person who asked already holds the task, so nobody is invited."""
    task = await _create(bootstrapped_client, "task", {"type": "task", "title": "Asked of me"})
    row = await Task.get_one({"id": task["id"]})
    row.remote, row.reporter_id, row.assignee_id = True, BOB, ME
    await row.save()

    await _assign(bootstrapped_client, task["id"], user_id=BOB)
    assert [p for p in hub_faked["posts"] if p[0].endswith("/members")] == []
    row = await Task.get_one({"id": task["id"]})
    assert (row.assignee_id, row.reporter_id) == (BOB, BOB), "the reporter stays who asked"
    from flow_sdk.builtin.comment import Comment  # noqa: PLC0415

    history = {(c.data or {}).get("text") for c in await Comment.get_all({"parent_type_id": str(row.typeid)})}
    assert f"Assigned to {BOB}" in history, "handing over my own task, known by id, is not a re-assignment"


async def test_a_sub_task_can_be_assigned(bootstrapped_client, hub_faked):
    """A task with a parent is just a task. Only the group fan-out refuses one —
    the old assign-task inherited that guard from the group path for no reason."""
    parent = await _create(bootstrapped_client, "task", {"type": "task", "title": "Epic"})
    child = await _create(
        bootstrapped_client, "task", {"type": "task", "title": "Step", "parent_id": parent["id"]}
    )

    data = await _assign(bootstrapped_client, child["id"], email="bob@x.com")
    assert data == {"self": False, "assignee_id": None, "assignee": "bob@x.com"}


async def test_a_vibe_help_task_stays_one_and_keeps_its_conversation(bootstrapped_client, hub_faked):
    """The Vibe "Ask for help" button lists `kind=vibe` tasks and opens the task's conversation:
    assigning must not rewrite the kind, and the conversation the task was asked in (stored by
    `Task.assign` right after the send) must survive the save — both are the button's state."""
    task = await _create(
        bootstrapped_client, "task", {"type": "task", "title": "Popout button is disabled", "kind": TaskKind.VIBE.value}
    )
    await _assign(bootstrapped_client, task["id"], email="bob@x.com", message="please look")

    # The link is the task's shared context entry: it travels, so the other side finds the same conversation.
    conv = str(uuid.uuid4())
    resp = await bootstrapped_client.post(
        f"{GRAPH}/task/{task['id']}/link-conversation", json={"conversation_id": conv}
    )
    assert resp.status_code == 200, resp.text
    assert [p for p in hub_faked["puts"] if "shared_context_entities" in (p[1] or {})], "sent to the hub"

    row = await Task.get_one({"id": task["id"]})
    assert (row.kind, row.conversation_id, row.assignee) == (TaskKind.VIBE.value, conv, "bob@x.com")
    assert await Task.get_all({"kind": TaskKind.VIBE.value, "id": task["id"]}), "the button's query finds it by kind"


async def test_first_share_assign_never_notifies_cloud_with_old_assignee(bootstrapped_client, hub_faked, monkeypatch):
    """First-share assign persists remote=True before the invite, but must not broadcast it over WS
    until the handover save lands — otherwise the UI shows a cloud chip still attributed to the old owner."""
    task = await _create(
        bootstrapped_client,
        "task",
        {"type": "task", "title": "Atomic handoff", "assignee": "owner@x.com"},
    )
    notified: list[tuple[bool | None, str | None]] = []
    orig_save = Task.save

    async def spy_save(self, owner=None, notify: bool = True):
        if notify and self.id == task["id"]:
            notified.append((self.remote, self.assignee))
        return await orig_save(self, owner, notify=notify)

    monkeypatch.setattr(Task, "save", spy_save)
    await _assign(bootstrapped_client, task["id"], email="bob@x.com")
    assert notified == [(True, "bob@x.com")]


Announced = namedtuple("Announced", "op remote assignee")


async def test_refused_invite_after_first_share_announces_the_shared_task(bootstrapped_client, hub_faked, monkeypatch):
    """The first share stores remote=True silently. When the hub then refuses the invite no handover save
    follows, so the failure itself must announce the shared row — otherwise the UI keeps showing a local task."""
    from flow_sdk.api.api_types.messages import DataOpMessage, OperationType
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.cloud_client.shared.errors import HubError

    task = await _create(
        bootstrapped_client, "task", {"type": "task", "title": "Shared, then refused", "assignee": "owner@x.com"}
    )
    recorded = HubProxy.call
    announced: list[Announced] = []

    async def refuse_invite(method, entity_type, entity_id=None, action=None, *args, **kwargs):
        if method == "POST" and action == "members":
            raise HubError(403, "No invite access")
        return await recorded(method, entity_type, entity_id, action, *args, **kwargs)

    async def capture(message: DataOpMessage) -> None:
        # Read now: ``data`` is the live entity, which the action may still change.
        if str(message.to_entity) == f"task-{task['id']}":
            announced.append(Announced(message.op, message.data.remote, message.data.assignee))

    monkeypatch.setattr(HubProxy, "call", staticmethod(refuse_invite))
    # The last hop before the socket, so every announcement counts, whichever code path sent it.
    monkeypatch.setattr("flow_sdk.core.network.resource_tracker.handle_entity_op", capture)
    resp = await bootstrapped_client.post(f"{GRAPH}/task/{task['id']}/assign-task", json={"email": "bob@x.com"})

    assert resp.status_code == 403, resp.text
    assert "No invite access" in resp.text
    row = await Task.get_one({"id": task["id"]})
    assert (row.remote, row.assignee) == (True, "owner@x.com"), "shared, but never handed over"
    assert announced == [Announced(OperationType.UPDATE.value, True, "owner@x.com")]
    # First share wrote bob@x.com into the hub CREATE body; the refused invite restores owner@x.com on the hub too.
    assert hub_faked["puts"] == [
        (f"/graph/task/{task['id']}", {"assignee_id": None, "assignee": "owner@x.com", "reporter_id": None, "reporter": None})
    ]


async def test_a_share_answered_409_still_puts_the_create_stamps_on_the_row(initialize_test_db, monkeypatch):
    """A retry of a first share whose reply was lost: the hub applies none of the create body."""
    from flow_sdk.cli.auth import credentials
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.cloud_client.shared.errors import HubError

    puts: list[dict] = []

    async def already_there(method, *args, payload=None, **kwargs):
        if method == "POST":
            raise HubError(409, "exists")
        if method == "PUT":
            puts.append(payload)
        return {}

    monkeypatch.setattr(credentials, "load_credentials", lambda *a, **k: _Creds("key"))
    monkeypatch.setattr(HubProxy, "call", staticmethod(already_there))
    task = Task(title="Retried share")

    await task.share(with_create={"assignee": "bob@x.com"})

    assert puts == [{"assignee": "bob@x.com"}]


async def test_a_failed_stamp_rollback_still_answers_the_refused_invite(bootstrapped_client, hub_faked, monkeypatch):
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.cloud_client.shared.errors import HubError

    task = await _create(bootstrapped_client, "task", {"type": "task", "title": "Rollback fails"})
    strictness: list[bool] = []

    async def refuse_everything(method, *args, strict=False, **kwargs):
        if method == "POST":
            raise HubError(403, "No invite access")
        strictness.append(strict)
        raise HubError(503, "hub down")

    monkeypatch.setattr(HubProxy, "call", staticmethod(refuse_everything))
    resp = await bootstrapped_client.post(f"{GRAPH}/task/{task['id']}/assign-task", json={"email": "bob@x.com"})

    assert resp.status_code == 403 and "No invite access" in resp.text
    assert strictness == [True], "a lenient PUT would swallow the refusal and log nothing"
