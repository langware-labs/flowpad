"""A live session opened before any prompt, and run in a temp folder.

The guest's live-session button opens the session at once (the guest lands in
the session view with the cursor waiting for the first prompt): the route makes
the PENDING row and sends the host a ``requested`` line, which is the session's
one line in the conversation. The host may approve it with "No project", which
runs it in the instance's one temp folder.

Real routes and rows; only the worker seam is patched (``fake_worker``).
"""

from __future__ import annotations

import json
import uuid

import pytest

from flow_sdk.app.actions import execute_prompt as ep
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import (
    LIVE_SESSION_EVENT_MARKER_KEY,
    SESSION_START_MARKER_KEY,
    Attachment,
    AttachmentType,
    FlowMessage,
    FlowMessageKind,
)
from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession, scratch_workdir
from flow_sdk.builtin.remote_worker_session import RemoteWorkerSessionStatus as S
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.preferences import live_session_invite_hours
from tests.api._session_helpers import inbound_prompt_fm, make_conversation, make_session
from tests.api.test_run_session_turn import fake_worker  # noqa: F401 — the shared worker seam

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

HOST = {"user_id": "host-remote", "name": "Bob Example"}


async def _two_person_conversation(client) -> str:
    conv_id = await make_conversation(client)
    conv = await Conversation.get_one({"id": conv_id})
    conv.members = [*(conv.members or []), HOST]
    await conv.save()
    return conv_id


def _marker(fm: FlowMessage) -> dict:
    for a in fm.attachment or []:
        if a.attachment_type == AttachmentType.TYPE_ID and (a.data or "").startswith("remote_worker_session-"):
            return json.loads(a.prompt_preview or "{}")
    return {}


async def _start(client, conv_id: str) -> dict:
    resp = await client.post(f"/api/v1/graph/conversation/{conv_id}/live-session", json={})
    assert resp.json().get("status") == "SUCCESS", resp.text
    return resp.json()["data"]


async def test_the_button_opens_a_pending_session_and_asks_the_host(bootstrapped_client, user):
    conv_id = await _two_person_conversation(bootstrapped_client)
    data = await _start(bootstrapped_client, conv_id)

    session = await RemoteWorkerSession.get_one({"id": data["id"]})
    assert session.status == S.PENDING.value
    assert session.host_user_id == "host-remote" and session.host_name == "Bob Example"
    [line] = [m for m in await FlowMessage.get_all({"conversation_id": conv_id}) if m.kind == "session_event"]
    assert line.kind == FlowMessageKind.SESSION_EVENT.value
    assert line.text.endswith("asks Bob Example for a live session")  # reads right on both sides
    assert line.remote_worker_session_id == session.id
    marker = _marker(line)
    assert marker[LIVE_SESSION_EVENT_MARKER_KEY] == "requested"
    # Notifies the host like an opening prompt, and asks for every kind of turn by default.
    assert marker[SESSION_START_MARKER_KEY] == {
        "reply_policy": "auto",
        "turn_kinds": ["prompt", "command", "control"],
        "invite_valid_hours": live_session_invite_hours(),
    }
    assert marker["snapshot"]["requested_turn_kinds"] == ["prompt", "command", "control"]
    assert marker["snapshot"]["status"] == S.PENDING.value  # the host's mirror materializes from it


async def test_the_button_on_an_open_session_opens_that_one(bootstrapped_client, user):
    conv_id = await _two_person_conversation(bootstrapped_client)
    first = await _start(bootstrapped_client, conv_id)
    again = await _start(bootstrapped_client, conv_id)
    assert again["id"] == first["id"]
    lines = [m for m in await FlowMessage.get_all({"conversation_id": conv_id}) if m.kind == "session_event"]
    assert len(lines) == 1  # no second request


async def test_a_member_known_by_email_alone_is_asked_of_the_hub_before_refusing(
    bootstrapped_client, user, monkeypatch
):
    """A conversation opened a moment ago: its other member is an invited email until the roster syncs."""
    from flow_sdk.app.actions import members_action

    conv_id = await _two_person_conversation(bootstrapped_client)
    conv = await Conversation.get_one({"id": conv_id})
    known = list(conv.members)
    conv.members = [m for m in known if m.get("user_id") != "host-remote"] + [{"email": "bob@example.com"}]
    await conv.save()

    async def the_hub_knows(entity):
        entity.members = known
        return known

    monkeypatch.setattr(members_action, "_refresh_roster", the_hub_knows)
    data = await _start(bootstrapped_client, conv_id)
    assert data["host_user_id"] == "host-remote"


async def test_a_conversation_with_no_one_else_cannot_host_a_session(bootstrapped_client, user):
    conv_id = await make_conversation(bootstrapped_client)
    resp = await bootstrapped_client.post(f"/api/v1/graph/conversation/{conv_id}/live-session", json={})
    assert resp.status_code == 400, resp.text


def _inbound_request(conv_id: str, session_id: str) -> FlowMessage:
    fm = FlowMessage(
        text="Dan asks to start a live session on your machine",
        sender_id="guest-remote",
        sender_name="Dan",
        conversation_id=conv_id,
        remote_worker_session_id=session_id,
        kind=FlowMessageKind.SESSION_EVENT.value,
        attachment=[
            Attachment(
                attachment_type=AttachmentType.TYPE_ID,
                data=f"remote_worker_session-{session_id}",
                prompt_preview=json.dumps(
                    {SESSION_START_MARKER_KEY: {"reply_policy": "auto"}, LIVE_SESSION_EVENT_MARKER_KEY: "requested"}
                ),
            )
        ],
    )
    fm.id = str(uuid.uuid4())
    return fm


async def test_the_host_turns_a_request_into_its_pending_session(bootstrapped_client, user):
    conv_id = await make_conversation(bootstrapped_client)
    sid = str(uuid.uuid4())
    fm = _inbound_request(conv_id, sid)
    await fm.save(notify=False)

    await ep.process_session_request(fm.id, conv_id)

    session = await RemoteWorkerSession.get_one({"id": sid})
    assert session.status == S.PENDING.value  # waits for Approve
    assert session.starting_message_id == fm.id
    assert session.guest_user_id == "guest-remote"
    assert session.host_user_id  # the host's own identity — `isHost` in the UI


async def test_no_project_runs_in_the_instance_temp_folder_always_the_same(
    bootstrapped_client,
    user,
    fake_worker,  # noqa: F811
):
    folder = scratch_workdir()
    assert get_instance_settings().instance_dir in folder.parents  # per instance, never machine-wide
    for _ in range(2):
        conv_id = await make_conversation(bootstrapped_client)
        rws = await make_session(conv_id, S.PENDING.value)
        resp = await bootstrapped_client.post(
            f"/api/v1/graph/remote_worker_session/{rws.id}/approve", json={"skip_project": True}
        )
        assert resp.json().get("status") == "SUCCESS", resp.text
        session = await RemoteWorkerSession.get_one({"id": rws.id})
        assert session.workdir == str(folder)

    fm = inbound_prompt_fm(conv_id, rws.id, fm_id=str(uuid.uuid4()))
    await fm.save(notify=False)
    conv = await Conversation.get_one({"id": conv_id})
    result = await ep.run_session_turn(session, fm, conv, someone_typeid=str(user.typeid))
    assert result.status == "SUCCESS", getattr(result, "message", None)
    ap = await AgenticProcess.get_one({"id": (await RemoteWorkerSession.get_one({"id": rws.id})).host_process_id})
    assert ap.workdir == str(folder)


async def test_a_session_runs_in_its_own_process_never_in_the_hosts_own(bootstrapped_client, user):
    """A guest's prompt used to take over the session the host had open on the conversation."""
    target = f"conversation-{uuid.uuid4()}"
    hosts_own = AgenticProcess(workdir="/tmp/project-a", target_typeid_str=target, visible=False, pty_mode=False)
    await hosts_own.save()
    a1 = await ep._reuse_or_spawn_headless(target, "/tmp/project-a", None)
    a2 = await ep._reuse_or_spawn_headless(target, "/tmp/project-a", a1.id)
    b = await ep._reuse_or_spawn_headless(target, "/tmp/scratch-b", a1.id)
    assert a1.id == a2.id != hosts_own.id
    assert b.id not in (a1.id, hosts_own.id) and b.workdir == "/tmp/scratch-b"


async def test_an_approved_guest_still_waits_for_approval_next_time(bootstrapped_client, user):
    """Approving one session approves nothing else: the same guest's next request,
    in the same project-less chat, waits at PENDING for the host's click."""
    conv_id = await make_conversation(bootstrapped_client)
    rws = await make_session(conv_id, S.PENDING.value, guest_user_id="guest-remote")
    resp = await bootstrapped_client.post(
        f"/api/v1/graph/remote_worker_session/{rws.id}/approve", json={"skip_project": True}
    )
    assert resp.json().get("status") == "SUCCESS", resp.text

    conv = await Conversation.get_one({"id": conv_id})
    conv.project_id = None
    await conv.save()
    sid = str(uuid.uuid4())
    fm = _inbound_request(conv_id, sid)
    await fm.save(notify=False)
    await ep.process_session_request(fm.id, conv_id)

    later = await RemoteWorkerSession.get_one({"id": sid})
    assert later.status == S.PENDING.value and not later.approved_at
