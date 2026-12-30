"""Filing a conversation: only a sure answer changes it, once, and a person's own placing stays."""

import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.project import Project
from flow_sdk.schema.data_spec.message_filing_spec import MessageFilingSpec
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.stream_inbox import filing
from flow_sdk.stream_inbox.filing import FilingContext, apply, filing_from_reply
from tests.unit._project_names import unique_project_name


async def _conversation(owner: str, **fields) -> Conversation:
    conversation = Conversation(id=mint_uuid(), title="c", **fields)
    await conversation.save(owner)
    return conversation


async def _stored(conversation) -> Conversation:
    return await Conversation.get_by_id(str(conversation.id))


def test_reply_maps_short_ids_and_drops_what_was_not_offered():
    context = FilingContext("", {"P1": "project-1"}, {"C2": "conversation-2"})
    said = filing_from_reply('{"project": "P1", "duplicate_of": "C9", "confidence": "high", "reason": "a  b"}', context)
    assert (said.project, said.duplicate_of, said.confidence, said.reason) == ("project-1", None, "high", "a b")
    assert filing_from_reply('{"project": null, "confidence": "certain"}', context).confidence == "low"
    with pytest.raises(ValueError):
        filing_from_reply("no idea", context)


async def test_a_sure_answer_files_once_and_an_unsure_one_changes_nothing(owner):
    earlier, unsure, sure = [await _conversation(owner) for _ in range(3)]
    project = mint_uuid()

    low = MessageFilingSpec(project=project, duplicate_of=str(earlier.id), confidence="low")
    await apply(str(unsure.id), low, owner)
    stored = await _stored(unsure)
    assert (stored.project_id, stored.parent_conversation_id) == (None, None) and stored.filing is not None

    high = low.model_copy(update={"confidence": "high"})
    await apply(str(unsure.id), high, owner)   # filed already: a second answer is not applied
    assert (await _stored(unsure)).parent_conversation_id is None

    kept = await apply(str(sure.id), high, owner)
    stored = await _stored(sure)
    assert (stored.project_id, stored.parent_conversation_id) == (project, str(earlier.id))
    assert kept.duplicate_of == str(earlier.id) and stored.filing.by == "agent"


async def test_the_projects_a_message_can_be_about_are_the_ones_in_use_or_shared(tmp_path):
    now = datetime.now(timezone.utc)
    ago = lambda days: int((now - timedelta(days=days)).timestamp() * 1000)  # noqa: E731
    two = [{"email": "a@x.test"}, {"email": "b@x.test", "status": "approved"}]

    async def project(name: str, **fields) -> str:
        (tmp_path / name).mkdir()
        saved = await Project(name=unique_project_name(name), fs_storage_mount_path=str(tmp_path / name), **fields).save()
        return str(saved.id)

    recent, today = await project("recent", last_active_at=ago(3)), await project("today", last_active_at=ago(0))
    shared, asked = await project("shared", last_active_at=ago(90), members=two), await project("asked", last_active_at=ago(91))
    used = await project("used", last_active_at=ago(92))
    left_out = [await project("old", last_active_at=ago(90)), await project("scratch", last_active_at=ago(0), scratch=True)]
    invited = await project("invited", last_active_at=ago(90), members=[two[0], {"email": "c@x.test", "status": "pending"}])

    found = [str(p.id) for p in await filing._current_projects({used}, now)]
    assert [one for one in found if one in (recent, today, shared, used)] == [today, recent, shared, used]
    assert not {asked, invited, *left_out} & set(found)


async def test_a_persons_project_is_kept_and_a_child_target_resolves_to_its_parent(owner):
    parent = await _conversation(owner)
    child = await _conversation(owner, parent_conversation_id=str(parent.id))
    mine = mint_uuid()
    new = await _conversation(owner, project_id=mine)
    await apply(str(new.id), MessageFilingSpec(project=mint_uuid(), duplicate_of=str(child.id), confidence="high"), owner)
    stored = await _stored(new)
    assert (stored.project_id, stored.parent_conversation_id) == (mine, str(parent.id))


async def test_grouping_by_hand_moves_ungroups_and_is_never_undone_by_the_agent(owner):
    first, second, row = [await _conversation(owner) for _ in range(3)]
    await row.set_stream_inbox_parent(str(first.id), owner)
    assert (await _stored(row)).filing.by == "person"
    with pytest.raises(ValueError):   # one level: a parent cannot become a child
        await first.set_stream_inbox_parent(str(second.id), owner)
    with pytest.raises(ValueError):
        await row.set_stream_inbox_parent(str(row.id), owner)
    await row.set_stream_inbox_parent(str(second.id), owner)
    await row.set_stream_inbox_parent(None, owner)
    assert (await _stored(row)).parent_conversation_id is None
    assert not filing.fileable(await _stored(row))
    await apply(str(row.id), MessageFilingSpec(duplicate_of=str(first.id), confidence="high"), owner)
    assert (await _stored(row)).parent_conversation_id is None


async def test_only_a_conversation_that_began_earlier_is_offered_even_on_the_same_day(owner):
    noon = datetime.now(timezone.utc).replace(hour=12, minute=0)
    earlier, new, later = [await _conversation(owner, created_date=noon + timedelta(minutes=m)) for m in (-1, 0, 1)]
    offered = {row["id"] for row in await filing._earlier_conversations(owner, new, noon)}
    assert str(earlier.id) in offered and str(later.id) not in offered


async def test_a_message_that_links_to_one_repository_is_in_its_project(owner, tmp_path):
    host = f"git.{mint_uuid()[:8]}.test"
    names = {}   # look-alike names, and one repository checked out twice
    for name, remote, used in (("app", f"https://{host}/acme/app.git", 1), ("app-hub", f"git@{host}:acme/app-hub.git", 1),
                               ("old", f"https://{host}/acme/site", 1), ("new", f"https://token@{host}/acme/site.git", 2)):
        subprocess.run(["git", "init", "-q", tmp_path / name], check=True)
        subprocess.run(["git", "-C", tmp_path / name, "config", "remote.origin.url", remote], check=True)
        project = Project(name=unique_project_name(name), fs_storage_mount_path=str(tmp_path / name), last_active_at=used)
        await project.save()
        names[str(project.id)] = name

    for text, url, expected in (
        (f"please look at https://{host}/acme/app/pull/7.", "", "app"),
        ("", f"https://{host}/acme/app/pull/7#comment-1", "app"),   # the channel's own address, nothing in the text
        (f"(https://{host}/Acme/App-Hub/pull/7)", "", "app-hub"),
        (f"https://{host}/acme/site", "", "new"),                   # of two checkouts, the one used last
        (f"https://{host}/acme/app/pull/7 and https://{host}/acme/app-hub/pull/9", "", ""),
        (f"https://{host}/acme/application and https://{host}/acme", "", ""),
        ("no link", "", ""),
    ):
        conversation = await _conversation(owner)
        message = FlowMessage(text=text, conversation_id=str(conversation.id),
                              origin=CloudOrigin(kind="chan", namespace="a", key=mint_uuid(), url=url) if url else None)
        assert names.get(await filing.file_by_link(message), "") == expected, text or url
        stored = await _stored(conversation)
        assert names.get(stored.project_id, "") == expected and stored.filing is None   # grouping: still the agent's to say
