"""A task recap: what the agent reads (the digest) and what survives of its answer (the parse)."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from flow_sdk.schema.data_spec.task_recap_spec import TaskRecapAction
from flow_sdk.tasks.recap import MAX_MESSAGES, task_digest, task_recap_from_reply

PEOPLE = ["eran@x.com", "ami@x.com"]


def reply(*actions, summary="Ami waits on you — nudge or close?"):
    return json.dumps({"summary": summary, "actions": list(actions)})


def test_an_action_keeps_only_what_it_may_do():
    recap = task_recap_from_reply(
        reply(
            {"label": "Hand to Ami", "message": "Ami, yours now.", "assignee": "AMI@x.com", "status": "in_progress"},
            {"label": "Hand to Bob", "message": "Bob, yours.", "assignee": "bob@x.com"},  # Bob is not on the task
            {"label": "Park it", "status": "someday"},  # no such status, and nothing else: gone
        ),
        PEOPLE,
    )
    assert [a.label for a in recap.actions] == ["Hand to Ami", "Hand to Bob"]
    assert recap.actions[0].assignee == "ami@x.com"  # as the people list writes it
    assert recap.actions[1].assignee is None and recap.actions[1].message == "Bob, yours."


def test_a_bad_status_costs_only_the_status():
    recap = task_recap_from_reply(reply({"label": "Nudge Ami", "message": "Ami?", "status": "later"}), PEOPLE)
    assert recap.actions[0].status is None and recap.actions[0].message == "Ami?"


def test_no_conversation_no_message_action():
    recap = task_recap_from_reply(
        reply({"label": "Ask Ami", "message": "Ami?", "status": "waiting_reply"}, {"label": "Cancel task", "status": "canceled"}),
        PEOPLE,
        has_conversation=False,
    )
    assert [a.label for a in recap.actions] == ["Cancel task"]


def test_a_four_word_label_or_an_empty_action_is_refused():
    with pytest.raises(ValueError):
        TaskRecapAction(label="Nudge Ami to retry", status="waiting_reply")
    with pytest.raises(ValueError):
        TaskRecapAction(label="Do nothing")


def test_no_summary_no_recap():
    with pytest.raises(ValueError):
        task_recap_from_reply(json.dumps({"actions": []}), PEOPLE)


def test_digest_carries_the_task_and_the_last_messages():
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    messages = [(now - timedelta(hours=i), "Ami", f"message {i}") for i in range(30, 0, -1)]
    digest = task_digest(title="Fix it", status="to_do", opened_by="ami@x.com", owner="eran@x.com",
                         created=now - timedelta(days=3), messages=messages, now=now)
    assert "title: Fix it" in digest and "age: 3d" in digest and "owner: eran@x.com" in digest
    assert digest.count("- [") == MAX_MESSAGES and "message 1" in digest and "message 30" not in digest
    assert "no conversation" in task_digest(title="t", status="to_do", now=now)
