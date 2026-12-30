"""Filing a conversation: only a sure answer changes it, once, and a person's own placing stays."""

from datetime import datetime, timedelta, timezone

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.schema.data_spec.message_filing_spec import MessageFilingSpec
from flow_sdk.stream_inbox import filing
from flow_sdk.stream_inbox.filing import FilingContext, apply, filing_from_reply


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
