"""Dismiss and Remind me on a "needs you" list: one mark per thing, gone with the thing."""
from datetime import datetime, timedelta, timezone

import pytest

from flow_sdk.builtin import reminder
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.needs_you_mark import NeedsYouMark
from flow_sdk.builtin.trigger import run_schedule_fire


async def test_hiding_again_replaces_the_mark_and_forgets_what_is_gone():
    kept, gone = Conversation(title="kept"), Conversation(title="gone")
    await kept.save()
    await gone.save()
    target = f"conversation-{kept.id}"

    await NeedsYouMark.put(f"conversation-{gone.id}", "m1")
    await NeedsYouMark.put(target, "m1")
    await gone.delete()
    await NeedsYouMark.put(target, "m2")

    assert [(m.target, m.basis) for m in await NeedsYouMark.get_all()] == [(target, "m2")]


async def test_a_reminder_brings_it_back_until_it_is_dismissed_and_goes_with_what_it_is_about():
    """One waits per thing, a new one in place of the old; its mark says which, then that it fired."""
    asked, gone = Conversation(title="asked"), Conversation(title="gone")
    await asked.save()
    await gone.save()
    target = f"conversation-{asked.id}"
    at = datetime.now(timezone.utc) + timedelta(hours=1)

    await reminder.remind(target, at, name="Dana", basis="m1")
    rule = await reminder.remind(target, at + timedelta(hours=1), name="Dana", basis="m1")
    lost = await reminder.remind(f"conversation-{gone.id}", at, name="Yossi", basis="m9")
    assert {(t.reminds, t.name) for t in await reminder.waiting()} == {
        (f"conversation-{gone.id}", "Yossi"), (target, "Dana")}

    await NeedsYouMark.put(target, "m2")  # it came back with something new and was dismissed: still to come
    assert (await NeedsYouMark.of(target)).reminder == str(rule.id)
    await run_schedule_fire(rule, None, is_test=False)
    assert ((mark := await NeedsYouMark.of(target)).due, mark.basis, mark.reminder) == (True, "m2", None)

    await gone.delete()
    await NeedsYouMark.put(target, "m2")
    assert (await NeedsYouMark.of(target)).due is False
    assert str(lost.id) not in {str(t.id) for t in await reminder.waiting()}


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
