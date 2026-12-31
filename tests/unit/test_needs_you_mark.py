"""Dismiss and Later on a "needs you" list: one mark per thing, gone with the thing."""
from datetime import datetime, timezone

import pytest

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.needs_you_mark import NeedsYouMark


async def test_hiding_again_replaces_the_mark_and_forgets_what_is_gone():
    kept, gone = Conversation(title="kept"), Conversation(title="gone")
    await kept.save()
    await gone.save()
    target = f"conversation-{kept.id}"
    until = datetime(2027, 1, 4, 9, tzinfo=timezone.utc)

    await NeedsYouMark.put(f"conversation-{gone.id}", "m1")
    await NeedsYouMark.put(target, "m1")
    await gone.delete()
    await NeedsYouMark.put(target, "m2", until)

    assert [(m.target, m.basis, m.until) for m in await NeedsYouMark.get_all()] == [(target, "m2", until)]


@pytest.mark.parametrize("target", ["", "nonsense", "user-11111111-1111-4111-8111-111111111111"])
async def test_only_what_a_list_holds_can_be_hidden(target):
    with pytest.raises(ValueError):
        await NeedsYouMark.put(target, "x")


async def test_a_dismissed_error_marks_what_fails_and_nothing_else_of_it():
    user = "user-11111111-1111-4111-8111-111111111111"
    mark = await NeedsYouMark.put(f"{user}/error/google/calendar", "refused")
    assert (mark.target, mark.basis) == (f"{user}/error/google/calendar", "refused")
    with pytest.raises(ValueError):
        await NeedsYouMark.put(f"{user}/other", "x")
