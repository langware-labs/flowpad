"""``start-worker``: which project work on an item runs in, and which session the item comes back to.

Sessions are created for real (row, project, folder, links) with no first prompt, so no worker process starts.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.app.actions.materialize_flow_message import ensure_conversation_entity
from flow_sdk.app.actions.process_call_action import _RUNNING
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.annotation import Annotation
from flow_sdk.builtin.claude_memory_entities import ClaudePlan
from flow_sdk.builtin.claude_session import ClaudeSession
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import Attachment, AttachmentType, FlowMessage
from flow_sdk.builtin.flow_message_bundle import pack_bundle, unpack_bundle
from flow_sdk.builtin.flowpad_diagnosis import FlowpadDiagnosis
from flow_sdk.builtin.message_attachment import MessageAttachment
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.remote_worker_session import chat_scratch_workdir
from flow_sdk.builtin.share_target import project_for_sender, remember_project_for_sender
from flow_sdk.builtin.task import Task
from flow_sdk.builtin.work_place import WorkPlace, session_of, sessions_from, work_place
from flow_sdk.flowpad_types.enums import ProcessKind
from flow_sdk.schema.data_spec.compute_op_spec import CliOp
from flow_sdk.schema.data_spec.context_relation_spec import CONTEXT_STARTED_KEY
from flow_sdk.schema.data_spec.process_call_spec import ProcessCall, call_attachment
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode, ReturnedValue
from tests.utils.harness_installed import funding_not_under_test, harness_installed  # noqa: F401 — fixtures
from tests.utils.session_status import set_status

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("harness_installed", "funding_not_under_test")]

@pytest.fixture
async def project(bootstrapped_client, tmp_path) -> Project:
    folder = tmp_path / "app"
    folder.mkdir()
    saved = Project(name=tmp_path.name, fs_storage_mount_path=str(folder))
    await saved.save()
    return saved


async def _saved(entity):
    await entity.save()
    return entity


async def _session(**fields) -> AgenticProcess:
    return await _saved(AgenticProcess(visible=False, pty_mode=False, **fields))


async def _start(client, item, **body) -> dict:
    resp = await client.post(f"/api/v1/graph/{item.get_type()}/{item.id}/start-worker", json={"pty_mode": False, **body})
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


# ── which project ───────────────────────────────────────────────────────────


async def _note_on_a_message(project):
    talk = await _saved(Conversation(title="t", project_id=project.id))
    message = await _saved(FlowMessage(text="hi", conversation_id=talk.id))
    return await _saved(Annotation(target_type="flow_message", target_id=message.id, content="look"))


async def _plan_of_a_session(project):
    path = Path(project.fs_storage_mount_path) / "plan.md"
    await _session(project_id=project.id, workdir=project.fs_storage_mount_path, plan_path=str(path))
    return ClaudePlan(name="plan", asset_ref=str(path))


async def _conversation_of_a_task(project):
    talk = await _saved(Conversation(title="t"))
    task = Task(title="do", project_id=project.id, placement="instance")
    task.link_conversation(talk.id)
    await task.save()
    return talk


async def _sender_matched_before(project):
    theirs = mint_uuid()
    remember_project_for_sender(theirs, project.id)
    return await _saved(Conversation(title="t", remote_project_id=theirs))


async def _diagnosis_recorded_here(project):
    return await _saved(FlowpadDiagnosis(name="d", origin_project_id=project.id))


async def _received_transcript(project):
    talk = await _saved(Conversation(title="t", project_id=project.id))
    session = ClaudeSession(id=mint_uuid(), cwd="/", received=True)
    await _saved(MessageAttachment(conversation_id=talk.id, asset_type=session.type, asset_id=session.id))
    return session


@pytest.mark.parametrize(
    "item_of",
    [_note_on_a_message, _plan_of_a_session, _conversation_of_a_task, _sender_matched_before, _diagnosis_recorded_here,
     _received_transcript],
)
async def test_an_item_runs_in_the_project_it_belongs_to(project, item_of):
    assert await work_place(await item_of(project)) == WorkPlace(project.id, project.fs_storage_mount_path)


async def test_work_on_a_session_runs_in_its_own_folder(project, tmp_path):
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    session = await _session(project_id=project.id, workdir=str(worktree))
    assert await work_place(session) == WorkPlace(project.id, str(worktree))


@pytest.mark.parametrize("project_id", [None, mint_uuid()])
async def test_no_project_or_one_that_is_gone_has_no_place(bootstrapped_client, project_id):
    assert await work_place(await _saved(Conversation(title="t", project_id=project_id))) is None


async def test_a_conversation_from_a_matched_project_arrives_filed(project):
    theirs = mint_uuid()
    remember_project_for_sender(theirs, project.id)
    arrived = await ensure_conversation_entity(mint_uuid(), None, remote_project_id=theirs)
    assert arrived.project_id == project.id


@pytest.mark.parametrize("kind, files", [("direct", True), ("helpdesk", False)])
async def test_a_package_files_the_conversation_its_invitation_left_here(project, tmp_path, kind, files):
    """The header names the sender's project. On a ticket that field is its desk, which only the hub says."""
    theirs = await _saved(Project(name=f"theirs-{kind}", fs_storage_mount_path=str(tmp_path / "theirs")))
    remember_project_for_sender(theirs.id, project.id)
    talk = await ensure_conversation_entity(mint_uuid(), None, project_id=theirs.id)
    carried = Attachment(attachment_type=AttachmentType.TYPE_ID, data=str(talk.typeid))
    message = await _saved(FlowMessage(text="hi", sender_name="Dana", conversation_id=talk.id, attachment=[carried]))
    package = await pack_bundle(message, dest_dir=tmp_path)
    talk.project_id, talk.kind = None, kind  # the receiver's row, from before the package
    await talk.save()
    await unpack_bundle(package, "me", message=message)
    arrived = await Conversation.get_by_id(talk.id)
    assert (arrived.project_id, arrived.remote_project_id) == ((project.id, theirs.id) if files else (None, None))


async def test_a_prompt_card_asks_then_runs_where_the_person_said(bootstrapped_client, project, monkeypatch):
    ran_in: list[tuple[str, Path]] = []

    async def run(call, *, workdir, project_id):
        ran_in.append((project_id, workdir))
        return ReturnedValue(exit_code=ExitCode.OK)

    monkeypatch.setattr("flow_sdk.core.compute.process_call.run_process_call", run)
    talk = await _saved(Conversation(title="t"))
    call = ProcessCall(call_id=mint_uuid(), exe=CliOp(commands={"darwin": "ls"}))
    message = await _saved(FlowMessage(text="run", sender_id="them", conversation_id=talk.id,
                                       attachment=[call_attachment(call)]))

    async def approve(**choice) -> dict:
        resp = await bootstrapped_client.post(
            f"/api/v1/graph/conversation/{talk.id}/process-call",
            json={"message_id": message.id, "decision": "approve", **choice},
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["data"]

    assert (await approve())["status"] == "needs_project" and ran_in == []
    assert (await approve(project_id=project.id))["status"] == "running"
    await asyncio.gather(*(run for _, run in _RUNNING.values()))
    assert ran_in == [(project.id, Path(project.fs_storage_mount_path))]


# ── which session ───────────────────────────────────────────────────────────


async def test_a_pick_is_kept_and_the_next_click_opens_the_same_session(bootstrapped_client, project):
    theirs = mint_uuid()
    talk = await _saved(Conversation(title="Hello", remote_project_id=theirs))
    asked = await _start(bootstrapped_client, talk)
    assert (asked["status"], asked["sender_project_id"]) == ("needs_project", theirs)
    assert await sessions_from(talk) == []

    started = await _start(bootstrapped_client, talk, project_id=project.id)
    session = await AgenticProcess.get_by_id(started["process_id"])
    assert (session.project_id, session.workdir) == (project.id, project.fs_storage_mount_path)
    talk = await Conversation.get_by_id(talk.id)
    assert talk.project_id == project.id and project_for_sender(theirs) == project.id
    assert talk.get_context_entry_data(session.typeid) == {"role": "session"}

    session.session_id = "ended-session"
    set_status(session, "closed")
    await session.save()
    assert await _start(bootstrapped_client, talk) == {**started, "status": "exists"}


async def test_skip_project_is_for_one_run_only(bootstrapped_client):
    talk = await _saved(Conversation(title="t"))
    started = await _start(bootstrapped_client, talk, skip_project=True)
    session = await AgenticProcess.get_by_id(started["process_id"])
    assert (session.project_id, session.workdir) == (None, str(chat_scratch_workdir()))
    assert (await Conversation.get_by_id(talk.id)).project_id is None
    await session.get_project()  # its first turn files it under the default project
    await session.save()
    assert session.project_id
    assert (await _start(bootstrapped_client, talk, fresh=True))["status"] == "needs_project"


async def test_forwarding_a_session_to_another_project_leaves_its_conversation_where_it_is(bootstrapped_client, project, tmp_path):
    (other := tmp_path / "other").mkdir()
    elsewhere = await _saved(Project(name="other", fs_storage_mount_path=str(other)))
    talk = await _saved(Conversation(title="t", project_id=project.id))
    own = await AgenticProcess.get_by_id((await _start(bootstrapped_client, talk))["process_id"])
    relation = {str(own.typeid): {"relation": "forwarded_from"}}
    forwarded = await _start(bootstrapped_client, own, fresh=True, project_id=elsewhere.id, target="",
                             session={"shared_context_entity_data": relation})
    session = await AgenticProcess.get_by_id(forwarded["process_id"])
    assert (session.project_id, session.workdir) == (elsewhere.id, str(other))
    assert session.get_context_entry_data(own.typeid)["relation"] == "forwarded_from"
    assert (await Conversation.get_by_id(talk.id)).project_id == project.id


async def test_work_on_a_folder_runs_in_it(bootstrapped_client, tmp_path):
    resp = await bootstrapped_client.post("/api/v1/graph/start-worker", json={"pty_mode": False, "folder": str(tmp_path)})
    session = await AgenticProcess.get_by_id(resp.json()["data"]["process_id"])
    assert (session.project_id, session.workdir) == (None, str(tmp_path))


async def test_a_double_click_starts_one_session(bootstrapped_client, project):
    talk = await _saved(Conversation(title="t", project_id=project.id))
    one, two = await asyncio.gather(_start(bootstrapped_client, talk), _start(bootstrapped_client, talk))
    assert one["process_id"] == two["process_id"]
    assert {one["status"], two["status"]} == {"started", "exists"}


async def test_a_failed_session_is_replaced_in_the_same_project(bootstrapped_client, project):
    """A note on nothing: only the session started from it knows the project."""
    note = await _saved(Annotation(content="n"))
    first = await _start(bootstrapped_client, note, project_id=project.id)
    session = await AgenticProcess.get_by_id(first["process_id"])
    set_status(session, "error.crashed")
    await session.save()
    again = await _start(bootstrapped_client, note)
    assert again["status"] == "started" and again["process_id"] != first["process_id"]
    assert (await AgenticProcess.get_by_id(again["process_id"])).project_id == project.id


async def test_a_chat_of_a_shipped_agent_is_remembered_from_its_first_save(bootstrapped_client, project, tmp_path, monkeypatch):
    """What goes on to open it saves the row it already holds: a mark added later was lost, and the next click asked again."""
    diagnosis = await _saved(FlowpadDiagnosis(title="slow"))
    bundle = tmp_path / "flow_sdk/system_projects/assistant/agentic-assets/agent/drawer"
    bundle.mkdir(parents=True)
    await _saved(Agent(name="drawer", asset_ref=str(bundle)))
    saved: list[dict] = []
    opened = Agent._open_auto_tabs

    async def open_tabs(agent, process):
        saved.append((await AgenticProcess.get_by_id(process.id)).shared_context_entity_data)
        return await opened(agent, process)

    monkeypatch.setattr(Agent, "_open_auto_tabs", open_tabs)
    await _start(bootstrapped_client, diagnosis, agent="drawer", kind="chat", project_id=project.id)
    assert [data[str(diagnosis.typeid)][CONTEXT_STARTED_KEY] for data in saved] == [True]
    assert (await work_place(diagnosis)).project_id == project.id


async def test_a_run_and_a_keyed_session_are_not_what_the_item_comes_back_to(bootstrapped_client, project):
    note = await _saved(Annotation(content="n"))
    await _start(bootstrapped_client, note, project_id=project.id, kind="execution", fresh=True)
    keyed = await _start(bootstrapped_client, note, session={"context_key": "icon:x"})
    assert await session_of(note) is None
    assert str((await session_of(note, "icon:x")).id) == keyed["process_id"]
    assert len(await sessions_from(note)) == 2


async def test_the_link_outlives_another_write_of_the_same_entry(bootstrapped_client, project):
    note = await _saved(Annotation(content="n"))
    started = await _start(bootstrapped_client, note, project_id=project.id)
    session = await AgenticProcess.get_by_id(started["process_id"])
    session.add_shared_context_entities(note.typeid, data={"role": "sent"})
    await session.save()
    assert str((await session_of(note)).id) == started["process_id"]


async def test_sessions_from_before_the_link_are_found(bootstrapped_client, project):
    talk = await _saved(Conversation(title="t", project_id=project.id))
    message = await _saved(FlowMessage(text="hi", conversation_id=talk.id))
    note = await _saved(Annotation(content="n"))
    transcript = ClaudeSession()
    on_message = await _session(process_type=ProcessKind.CONVERSATION, target_typeid_str=str(talk.typeid),
                                shared_context_entities=[talk.typeid, message.typeid])
    on_note = await _session(process_type=ProcessKind.ANALYSIS, target_typeid_str=str(note.typeid))
    on_transcript = await _session(process_type=ProcessKind.ANALYSIS, target_typeid_str=f"claude_session/{transcript.id}")
    await _session(process_type=ProcessKind.CONVERSATION, target_typeid_str=str(talk.typeid),
                   shared_context_entities=[talk.typeid, message.typeid], context_data={"automation": {"name": "rule"}})
    await _session(process_type=ProcessKind.ANALYSIS, target_typeid_str=str(talk.typeid))
    for item, session in ((message, on_message), (note, on_note), (transcript, on_transcript)):
        assert (await session_of(item)).id == session.id
    assert await session_of(talk) is None  # the one on its message is the message's, an automation's is nobody's


async def test_a_conversation_tells_its_own_session_from_its_plan_and_from_one_shared_in_it(project):
    talk = await _saved(Conversation(title="t", project_id=project.id))
    own = await _session(process_type=ProcessKind.CONVERSATION)
    plan, shared = await _session(), await _session()
    for session, data in ((own, None), (plan, {"role": "plan", "message_id": mint_uuid()}), (shared, None)):
        talk.add_shared_context_entities(session.typeid, data=data)
    await talk.save()
    assert [s.id for s in await sessions_from(talk)] == [own.id]
    assert (await session_of(talk)).id == own.id
    assert (await session_of(talk, f"plan:{talk.id}")).id == plan.id


async def test_a_plan_session_is_kept_apart_from_the_conversations_own(bootstrapped_client, project):
    talk = await _saved(Conversation(title="t", project_id=project.id))
    key = {"session": {"context_key": f"plan:{talk.id}"}}
    plan = await _start(bootstrapped_client, talk, **key)
    own = await _start(bootstrapped_client, talk)
    assert own["status"] == "started"
    assert await _start(bootstrapped_client, talk, **key) == {**plan, "status": "exists"}
    talk = await Conversation.get_by_id(talk.id)
    roles = {str(t.id): talk.get_context_entry_data(t)["role"] for t in talk.context_of_type("agentic_process", bucket="shared")}
    assert roles == {plan["process_id"]: "plan", own["process_id"]: "session"}
