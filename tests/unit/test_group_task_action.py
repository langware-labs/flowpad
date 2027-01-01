"""Group-task unit coverage: member-folder dedup, member-list normalization,
and the kind/parent_id/assignee frontmatter round-trip."""

from __future__ import annotations

import pytest

from flow_sdk.app.actions.group_task_action import _group_members
from flow_sdk.app.actions.task_receive import _member_asset_ref, _safe_task_folder_name
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.schema_registry import SchemaRegistry
from flow_sdk.schema.type_info import register_all
from tests.fixtures.identity import resolve_id


@pytest.fixture(scope="module", autouse=True)
def _registered():
    register_all()


def _task_md_body_from(entity) -> str:
    return SchemaRegistry.get("task").serializer().render(entity)


# ── member folder dedup ─────────────────────────────────────────────────────


def test_safe_task_folder_name_slugs_like_fs_record():
    assert _safe_task_folder_name("Ship It!") == "ship_it_"
    assert _safe_task_folder_name("  ") == "untitled"
    assert _safe_task_folder_name(None) == "untitled"


def test_member_asset_ref_is_deduped_sibling_of_parent():
    ref = _member_asset_ref("/scope/tasks/ship_it/", "Ship It", "abcdef12-3456-7890-aaaa-bbbbccccdddd")
    assert ref == "/scope/tasks/ship_it--m-abcdef12"
    # A second member gets a distinct folder (dedup by child id prefix).
    ref2 = _member_asset_ref("/scope/tasks/ship_it/", "Ship It", "ffffffff-0000-0000-0000-000000000000")
    assert ref2 != ref


def test_member_asset_ref_requires_parent_ref_and_id():
    assert _member_asset_ref(None, "T", "abc") is None
    assert _member_asset_ref("/scope/tasks/t/", "T", None) is None


# ── member list normalization ───────────────────────────────────────────────


def _group(contacts):
    from flow_sdk.builtin.contacts_group import ContactsGroup

    return ContactsGroup.model_validate({"name": "g", "contacts": contacts})


def _email(address, name=None):
    return {"channel": "email", "address": address, "name": name}


@pytest.mark.asyncio
async def test_group_members_dedupes_normalizes_and_drops_owner():
    members, failed = await _group_members(
        _group(
            [
                _email("Alice@X.com"),
                _email("alice@x.com"),  # dupe after normalize
                _email("owner@x.com"),  # the owner — dropped
                _email("bob@x.com", "Bob"),
            ]
        ),
        owner_email="owner@x.com",
    )
    assert members == ["alice@x.com", "bob@x.com"]
    assert failed == []


@pytest.mark.asyncio
async def test_a_group_member_is_invited_by_their_contacts_email_and_one_without_is_reported():
    from flow_sdk.builtin.user import User
    from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile

    await User.upsert_contact(email="group-a@x.com", profile=ContactProfile(channel="slack", address="UGROUPA"))
    members, failed = await _group_members(
        _group([{"channel": "slack", "address": "UNOBODY", "name": "No Email"}, {"channel": "slack", "address": "UGROUPA"}]), None)
    assert members == ["group-a@x.com"]
    assert len(failed) == 1 and "No Email" in failed[0]["error"]


# ── group resolution (stored group_id vs computed explicit members) ────────


@pytest.mark.asyncio
async def test_resolve_group_builds_transient_group_from_members():
    from flow_sdk.app.actions.group_task_action import _resolve_group

    group = await _resolve_group(
        {
            "members": [
                _email("Alice@X.com", "Alice"),
                "not-a-dict",  # ignored
                _email("bob@x.com"),
            ],
        }
    )
    assert [c.address for c in group.contacts] == ["Alice@X.com", "bob@x.com"]
    # The transient group feeds _group_members exactly like a stored one.
    members, failed = await _group_members(group, owner_email="alice@x.com")
    assert members == ["bob@x.com"]
    assert failed == []


@pytest.mark.asyncio
async def test_resolve_group_requires_group_id_or_members():
    from fastapi import HTTPException

    from flow_sdk.app.actions.group_task_action import _resolve_group

    with pytest.raises(HTTPException) as exc:
        await _resolve_group({})
    assert exc.value.status_code == 400
    assert "'group_id' or 'members'" in exc.value.detail


# ── frontmatter round-trip of the new fields ────────────────────────────────


def test_group_fields_round_trip_task_md(tmp_path):
    from flow_sdk.builtin.task import Task
    from flow_sdk.schema.data_spec.task_spec import TaskKind

    child = Task(
        title="Ship It",
        parent_id="11111111-2222-4333-8444-555566667777",
        assignee="bob@x.com",
        kind=TaskKind.STANDARD,
    )
    folder = tmp_path / "tasks" / "ship_it--m-deadbeef"
    folder.mkdir(parents=True)
    (folder / "task.md").write_text(_task_md_body_from(child), encoding="utf-8")

    ref = FSRef(folder)
    rec = SchemaRegistry.get("task").from_disk_fn(ref, resolve_id(SchemaRegistry.get("task"), ref))[0]
    assert rec.parent_id == "11111111-2222-4333-8444-555566667777"
    assert rec.assignee == "bob@x.com"
    assert rec.kind == "standard"


def test_group_kind_round_trips(tmp_path):
    from flow_sdk.builtin.task import Task
    from flow_sdk.schema.data_spec.task_spec import TaskKind

    parent = Task(title="Overview", kind=TaskKind.GROUP)
    folder = tmp_path / "tasks" / "overview"
    folder.mkdir(parents=True)
    (folder / "task.md").write_text(_task_md_body_from(parent), encoding="utf-8")

    ref = FSRef(folder)
    rec = SchemaRegistry.get("task").from_disk_fn(ref, resolve_id(SchemaRegistry.get("task"), ref))[0]
    assert rec.kind == "group"
    # Empty parent_id is dropped from frontmatter (not a leak, just clean yaml).
    assert "parent_id" not in (folder / "task.md").read_text(encoding="utf-8")


# ── member-side sync of the owner-authored attachment list ──────────────────


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_sync_group_member_pulls_parent_artifacts(monkeypatch):
    """A member's ``sync-group`` merges the group parent's owner-authored
    ``artifacts`` (files & folders, incl. git_origin refs) onto the local parent
    mirror — so the member's read-only "Files & Folders" reflects the owner's
    attachments even though it materialized from hub metadata with no bundle."""
    import flow_sdk.app.actions.group_task_action as mod
    from flow_sdk.builtin.task import Task

    arts = [
        {
            "path": "/owner/machine/repo",
            "label": "repo",
            "git_origin": {
                "kind": "git",
                "provider": "github",
                "owner": "o",
                "name": "n",
                "branch": "main",
                "rel_path": "",
            },
        }
    ]
    hub_parent = {"id": "parent-1", "title": "Ship it", "artifacts": arts}

    parent = Task(id="parent-1", title="Ship it", remote=True)
    parent.artifacts = None
    saved = {}

    async def fake_hub_get(*args, **kwargs):
        return hub_parent

    async def fake_get_one(cls, query):
        return parent

    async def fake_save(self, *args, **kwargs):
        saved["artifacts"] = self.artifacts
        return self

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(fake_hub_get))
    monkeypatch.setattr(Task, "get_one", classmethod(fake_get_one))
    monkeypatch.setattr(Task, "is_stale", staticmethod(lambda existing, data: True))
    monkeypatch.setattr(Task, "save", fake_save)

    child = Task(id="child-1", title="Ship it", parent_id="parent-1", remote=True)
    synced = await mod._sync_group_member(child, someone_typeid=None)

    assert synced == 1
    assert parent.artifacts == arts  # owner's attachment list reflected onto the mirror
    assert saved["artifacts"] == arts  # ...and persisted


# ── bundle packing of loose attachments ─────────────────────────────────────

@pytest.mark.asyncio
async def test_group_invitation_parent_is_final_reader_and_own_task_editor(monkeypatch):
    from types import SimpleNamespace

    from flow_sdk.app.actions.group_task_action import _invite_member
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    calls = []
    async def call(*args, **kwargs):
        calls.append(kwargs["payload"])
    monkeypatch.setattr(HubProxy, "call", call)
    await _invite_member("person@example.com", SimpleNamespace(id="child", title="Task"), SimpleNamespace(id="parent", title="Task"))
    assert calls[0]["invitation_targets"] == [
        {"typeid": "task-child", "roles": ["editor"]},
        {"typeid": "task-parent", "roles": ["reader"], "is_final": True},
    ]
