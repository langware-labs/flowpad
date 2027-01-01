"""The task ledger: one writer of a delegated task's lifecycle — row, comment and bus event together."""
from __future__ import annotations

import asyncio
import collections
from pathlib import Path

import pytest

from flow_sdk.builtin.task import Task
from flow_sdk.db import get_db_driver
from flow_sdk.schema.data_spec.task_spec import TaskStatus, status_family
from flow_sdk.tags import on_tag
from flow_sdk.tasks import ledger
from flow_sdk.tasks.ledger import TaskEvent, TaskLedgerError

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30), pytest.mark.usefixtures("bootstrapped_client")]  # do not increase timeout without approval

CREATOR = "agent:11111111-1111-4111-8111-111111111111"
OWNER = "subagent:general-worker"


class Heard(list):
    def __init__(self):
        super().__init__()

        async def _seen(event):
            self.append((event.tag, dict(event.data or {})))

        self.unsubscribe = on_tag("task.*", _seen)


@pytest.fixture
async def project(tmp_path):
    from flow_sdk.api.api_types.identifier import mint_uuid  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    root = tmp_path / "proj"
    root.mkdir()
    return await Project(id=mint_uuid(), name=f"ledger-{mint_uuid()[:8]}", fs_storage_mount_path=str(root)).save()


PROJECT: dict = {}


@pytest.fixture(autouse=True)
def _in_project(project):
    PROJECT["id"] = project.id


CONV_1, CONV_2 = "5a0e2b7c-0c1d-4f6e-8a3b-1f2e3d4c5b6a", "6b1f3c8d-1d2e-4a7f-9b4c-2a3f4e5d6c7b"


async def _task(**kw):
    kw.setdefault("creator", CREATOR)
    return await ledger.create(title=kw.pop("title", "Summarise the Q3 notes"), brief=kw.pop("brief", "Read notes/, write summary.md"),
                               owner=OWNER, conversation_id=kw.pop("conversation_id", CONV_1),
                               project_id=PROJECT["id"], **kw)


async def test_a_task_lives_its_whole_life_through_the_ledger_row_comment_and_event_together():
    heard = Heard()
    try:
        task = await _task()
        assert task.status == TaskStatus.SUBMITTED and task.creator == CREATOR and task.owner == OWNER
        assert task.placement == "instance"
        task = await ledger.record(task, TaskEvent.STARTED, author=OWNER)
        task = await ledger.record(task, TaskEvent.NOTE, author=OWNER, text="read 4 of 9 files")
        task = await ledger.record(task, TaskEvent.ASKED, author=OWNER, text="Which quarter — fiscal or calendar?")
        assert task.status == TaskStatus.INPUT_REQUIRED
        task = await ledger.record(task, TaskEvent.REPLIED, author=CREATOR, text="Calendar.")
        assert task.status == TaskStatus.WORKING
        task = await ledger.record(task, TaskEvent.DONE, author=OWNER, result="summary.md written: 3 themes", cost_usd=0.04,
                                   artifacts=["notes/summary.md"])
        assert task.status == TaskStatus.DONE and task.completed_at and task.result.startswith("summary.md")
        assert task.artifacts == ["notes/summary.md"]

        stored = await Task.get_by_id(task.id)
        assert stored.status == TaskStatus.DONE and stored.cost_usd == 0.04
        log = await ledger.comments(task)
        assert [(c.data["task_event"], c.data["author"]) for c in log] == [
            ("created", CREATOR), ("started", OWNER), ("note", OWNER), ("asked", OWNER), ("replied", CREATOR), ("done", OWNER),
        ]
        assert log[3].data["text"] == "Which quarter — fiscal or calendar?"
        assert [tag for tag, _ in heard] == ["task.created", "task.started", "task.note", "task.asked", "task.replied", "task.done"]
        assert heard[-1][1]["conversation_id"] == CONV_1 and heard[-1][1]["owner"] == OWNER
    finally:
        heard.unsubscribe()


@pytest.mark.parametrize(("event", "author", "why"), [
    (TaskEvent.DONE, CREATOR, "only its owner"),
    (TaskEvent.CANCELED, OWNER, "only its creator, system"),
    (TaskEvent.STARTED, "agent:someone-else", "only its owner, system"),
    (TaskEvent.ASKED, OWNER, "only a working task can ask"),
])
async def test_the_ledger_refuses_a_change_out_of_turn(event, author, why):
    task = await _task()
    with pytest.raises(TaskLedgerError, match=why):
        await ledger.record(task, event, author=author)


async def test_a_finished_task_takes_no_more_events():
    task = await _task()
    task = await ledger.record(task, TaskEvent.CANCELED, author=CREATOR, text="not needed")
    with pytest.raises(TaskLedgerError, match="nothing more happens"):
        await ledger.record(task, TaskEvent.STARTED, author=OWNER)


async def test_open_tasks_are_a_principals_unfinished_ones_by_conversation():
    mine = await _task(title="a")
    await _task(title="b")
    done = await _task(title="c")
    await ledger.record(done, TaskEvent.FAILED, author="system", text="budget")
    other = await _task(title="d", creator="agent:other", conversation_id=CONV_2)
    ids = {t.id for t in await ledger.open_tasks(principal=CREATOR, conversation_id=CONV_1)}
    assert mine.id in ids and done.id not in ids and other.id not in ids


FINISHED_TASKS = 15


def _count_built_entities(monkeypatch) -> collections.Counter:
    """Every entity the database driver builds from now on, by type: the cost a read pays per row."""
    driver = get_db_driver()
    original = driver._schema_to_entity
    built: collections.Counter = collections.Counter()

    def counting(schema, *args, **kwargs):
        built[schema.type] += 1
        return original(schema, *args, **kwargs)

    monkeypatch.setattr(driver, "_schema_to_entity", counting)
    return built


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.loop_entity_builds.rules: FAILING? read this tag's rules first;
#       leave finished tasks out in SQL
# flowpad:endcapsule tag
async def test_open_tasks_builds_only_the_unfinished_tasks(monkeypatch):
    """Finished tasks stay in the database: building every delegated task and dropping the finished ones
    in Python froze the loop ~3 s on each 60 s stall check (2,643 of 2,699 on the Q box, FLOWPAD-2438).
    Counted, not timed: the tasks built equal the tasks returned, however many have finished."""
    still_open = await _task(title="open")
    finished = []
    for i in range(FINISHED_TASKS):
        task = await _task(title=f"finished-{i}")
        finished.append((await ledger.record(task, TaskEvent.CANCELED, author=CREATOR, text="not needed")).id)

    built = _count_built_entities(monkeypatch)
    tasks = await ledger.open_tasks()

    ids = {t.id for t in tasks}
    assert still_open.id in ids and not ids & set(finished)
    assert built[Task.get_type()] == len(tasks)


def test_every_status_sits_on_the_three_bucket_board():
    assert [status_family(s) for s in ("submitted", "working", "input_required", "failed", "canceled", "to_do", "nonsense")] == [
        "to_do", "in_progress", "in_progress", "done", "done", "to_do", "to_do",
    ]


def _files_under(root) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in Path(root).rglob("*") if p.is_file())


async def test_a_delegated_task_never_touches_the_project_tree(project):
    """Runtime state is not authored configuration: a delegated task's file is in its own record folder,
    not in the project's git tree — through its whole life."""
    task = await _task()
    task = await ledger.record(task, TaskEvent.STARTED, author=OWNER)
    task = await ledger.record(task, TaskEvent.DONE, author=OWNER, result="ok")
    assert _files_under(project.fs_storage_mount_path) == []
    assert "status: done" in (Path(task.asset_ref) / "task.md").read_text()

    stored = await Task.get_by_id(task.id)
    assert stored is not None and stored.placement == "instance" and stored.status == TaskStatus.DONE
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    listed = await Task.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.EQ, operands=["project_id", project.id])))
    assert task.id in {t.id for t in listed}


async def test_a_machine_only_task_from_before_it_had_a_file_gets_one_when_opened(bootstrapped_client):
    """Opening asks for its main file. The row says what it said before: its dates, its scope, its words."""
    from flow_sdk.api.api_types.identifier import mint_uuid  # noqa: PLC0415
    from flow_sdk.db.db_entity import DBEntity  # noqa: PLC0415
    from flow_sdk.fs_store.record_paths import shadow_dir_for  # noqa: PLC0415

    for kind in ({"remote": True, "desk_id": mint_uuid()}, {"owner": "subagent:general-worker", "project_id": mint_uuid()}):
        task = Task(id=mint_uuid(), title="Before", placement="instance", **kind)
        await DBEntity.save(task)  # the row alone, as those were written
        before = await Task.get_one({"id": task.id})
        assert not before.asset_ref

        answer = await bootstrapped_client.get(f"/api/v1/graph/task/{task.id}/record/refs")
        opened = Path(answer.json()["data"]["main_ref"]["path"])
        assert opened.name == "task.md" and opened.is_file()

        after = await Task.get_one({"id": task.id})
        assert not await after.check_and_refresh_record()  # a re-read would date the row by the new file
        assert Path(after.asset_ref).is_relative_to(shadow_dir_for("task", task.id).resolve())
        changed = {f for f in Task.model_fields if getattr(before, f) != getattr(after, f)}
        assert changed <= {"asset_ref", "record_data_ref", "updated_by"}, changed


async def test_deleting_a_machine_only_task_takes_its_file_too(bootstrapped_client):
    task = await _task()
    folder = Path(task.asset_ref)
    assert (folder / "task.md").is_file()
    assert (await bootstrapped_client.delete(f"/api/v1/graph/task/{task.id}")).status_code == 200
    assert not task.own_file_root().exists() and not folder.exists()


async def test_a_re_read_of_an_edited_machine_only_task_takes_the_words_and_nothing_else():
    """A re-read names a scope from the file's path; the task still belongs in no project's or person's asset list."""
    task = await _task(title="Edited", brief="old words")
    before = await Task.get_one({"id": task.id})
    path = Path(task.asset_ref) / "task.md"
    path.write_text(path.read_text().replace("old words", "new words"))

    assert await before.check_and_refresh_record()

    before, after = task, await Task.get_one({"id": task.id})
    await after.expand_blobs()
    assert after.description.strip() == "new words" and after.scope is None
    changed = {f for f in Task.model_fields if getattr(before, f) != getattr(after, f)}
    assert changed <= {"description", "name", "updated_date", "updated_by", "record_data_ref", "expand"}, changed


async def test_keep_promotes_a_delegated_task_into_the_project(project):
    task = await _task(title="Draft the launch note")
    machine_folder = Path(task.asset_ref)
    (machine_folder / "attachments").mkdir()
    (machine_folder / "attachments" / "notes.txt").write_text("from the run")
    kept = await ledger.keep(task.id)
    assert (kept.placement, kept.scope) == ("repo", "project")
    folder = "agentic-assets/task/draft_the_launch_note"
    assert {f"{folder}/task.md", f"{folder}/attachments/notes.txt"} <= set(_files_under(project.fs_storage_mount_path))
    assert not machine_folder.exists()  # moved, not copied
    assert (await ledger.keep(kept)).asset_ref == kept.asset_ref  # idempotent


async def test_keeping_two_tasks_of_one_title_at_once_moves_one_and_leaves_the_other_whole(project):
    ids = [(await _task(title="Same title")).id for _ in range(2)]
    answers = await asyncio.gather(*(ledger.keep(i) for i in ids * 2), return_exceptions=True)  # each clicked twice
    refused = {i for i, answer in zip(ids * 2, answers) if isinstance(answer, TaskLedgerError)}
    assert len(refused) == 1 and all(isinstance(answer, (Task, TaskLedgerError)) for answer in answers)

    assert [f for f in _files_under(project.fs_storage_mount_path) if "/task/" in f] == ["agentic-assets/task/same_title/task.md"]
    for task_id in ids:
        task = await Task.get_by_id(task_id)
        assert task.placement == ("instance" if task_id in refused else "repo")
        assert task_id in (Path(task.asset_ref) / "task.md").read_text()


async def test_a_delegated_task_cannot_hang_under_a_shared_task(project):
    shared = await Task(title="shared", project_id=project.id, remote=True).save()
    with pytest.raises(TaskLedgerError, match="shared"):
        await _task(parent_id=shared.id)
