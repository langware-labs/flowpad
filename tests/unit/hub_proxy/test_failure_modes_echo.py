"""Failure modes the routing suite does not cover: a hub too slow to answer, and a hub 5xx on a
write — through the real desktop server, against the real echo hub."""

from __future__ import annotations

import asyncio

import httpx
import pytest
import pytest_asyncio

REFLECT = {"Hub-Reflect": "true"}


@pytest.fixture
def short_forward_timeout(monkeypatch):
    from flow_sdk.cloud_client import hub_proxy

    monkeypatch.setattr(hub_proxy, "FORWARD_TIMEOUT", httpx.Timeout(1.0))


async def test_a_hub_too_slow_to_answer_is_a_502_not_a_hang(desktop, echo_hub, short_forward_timeout):
    async with httpx.AsyncClient(base_url=desktop, timeout=30) as c:
        r = await c.post(
            "/api/v1/graph/invitation/pending",
            headers={**REFLECT, "x-echo-mode": "slow", "x-echo-delay": "5"},
            json={},
        )
    assert r.status_code == 502, r.text
    assert r.json()["status"] == "FAIL"


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_a_hub_failure_on_a_write_is_sent_once_and_returned_as_is(desktop, echo_hub, status):
    async with httpx.AsyncClient(base_url=desktop, timeout=30) as c:
        r = await c.post(
            "/api/v1/graph/invitation/pending",
            headers={**REFLECT, "x-echo-status": str(status)},
            json={"n": 1},
        )
    assert r.status_code == status
    assert r.json()["status"] == "FAIL"
    writes = [rec for rec in echo_hub.received if rec.method == "POST"]
    assert len(writes) == 1, f"a failed write was retried: {len(writes)} sends"


# ── conversation-list sync: prune on absence only after a COMPLETE walk ─────────────────────

CONVERSATIONS = "/api/v1/graph/conversation"


def _hub_conversations(n: int) -> list[dict]:
    import uuid
    from datetime import datetime, timedelta, timezone

    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for i in range(n):
        stamp = (base + timedelta(seconds=i)).isoformat()
        rows.append(
            {"id": str(uuid.uuid4()), "type": "conversation", "title": f"hub conv {i}", "kind": "direct",
             "created_date": stamp, "updated_date": stamp, "message_count": 0}  # fmt: skip
        )
    return rows


async def _held_remote_conversation():
    import uuid

    from flow_sdk.builtin.conversation import Conversation

    conv = Conversation(id=str(uuid.uuid4()), title="held here, absent from the hub's pages")
    conv.remote = True
    await conv.save(notify=False)
    return conv


async def _conversation_list():
    from flow_sdk.app.actions.flow_message_action import handle_conversation_list
    from flow_sdk.server.routes.bootstrap import get_or_create_local_user

    return (await handle_conversation_list((await get_or_create_local_user()).typeid)).data


@pytest_asyncio.fixture
async def no_invitations(echo_hub):
    echo_hub.scripted[("GET", "/api/v1/graph/invitation/pending")] = []
    yield echo_hub
    # The session DB is shared: remote rows left behind by one test are pruned one by one by the
    # next conversation-list test (which then runs out of time under load). Remove them in one statement.
    from sqlalchemy import text

    from flow_sdk.app.actions import flow_message_action
    from flow_sdk.builtin.conversation import Conversation

    task = flow_message_action._deferred_reconcile
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    flow_message_action._deferred_reconcile = None
    async with Conversation._db.session_factory() as session:
        await session.execute(text("DELETE FROM entities WHERE type = 'conversation'"))
        await session.commit()


@pytest.mark.long
async def test_a_conversation_list_cut_short_prunes_nothing(desktop, no_invitations):
    from flow_sdk.builtin.conversation import Conversation

    echo_hub = no_invitations
    held = await _held_remote_conversation()
    echo_hub.paged[CONVERSATIONS] = _hub_conversations(210)
    echo_hub.paged_fail_at[CONVERSATIONS] = 200  # the second page fails

    data = await _conversation_list()
    assert data["pruned_ids"] == []
    assert await Conversation.get_by_id(held.id) is not None, "a partial walk pruned a row it never saw"
    # The first page's rows were still taken in.
    assert await Conversation.get_by_id(echo_hub.paged[CONVERSATIONS][0]["id"]) is not None

    del echo_hub.paged_fail_at[CONVERSATIONS]
    data = await _conversation_list()
    assert held.id in data["pruned_ids"]
    assert await Conversation.get_by_id(held.id) is None
    assert await Conversation.get_by_id(echo_hub.paged[CONVERSATIONS][-1]["id"]) is not None


@pytest.fixture
def short_page_timeout(monkeypatch):
    from flow_sdk.cloud_client import hub_proxy

    monkeypatch.setattr(hub_proxy, "DEFAULT_TIMEOUT", httpx.Timeout(1.0))


@pytest.mark.long
async def test_a_hub_too_slow_for_the_conversation_list_answers_local_and_prunes_nothing(
    desktop, no_invitations, short_page_timeout
):
    from flow_sdk.builtin.conversation import Conversation

    echo_hub = no_invitations
    held = await _held_remote_conversation()
    echo_hub.paged[CONVERSATIONS] = []
    echo_hub.paged_delay = 2.0  # past the (shortened) per-page budget

    data = await _conversation_list()
    assert data["hub_reachable"] is False
    assert data["pruned_ids"] == []
    assert held.id in {c["id"] for c in data["conversations"]}
    assert await Conversation.get_by_id(held.id) is not None


async def test_a_list_too_long_for_the_request_finishes_and_prunes_after_the_answer(
    desktop, no_invitations, monkeypatch
):
    """Past the foreground budget the sync answers at once; the rest of the rows, and the prune that
    needs all of them, follow in one background task."""
    from flow_sdk.app.actions import flow_message_action
    from flow_sdk.builtin.conversation import Conversation

    echo_hub = no_invitations
    held = await _held_remote_conversation()
    rows = _hub_conversations(flow_message_action.RECONCILE_BATCH + 1)
    echo_hub.paged[CONVERSATIONS] = rows
    monkeypatch.setattr(flow_message_action, "FOREGROUND_RECONCILE_S", 0.0)

    data = await _conversation_list()
    # Even when the walk spends the budget, the newest batch is ready and the oldest row waits.
    visible = {c["id"] for c in data["conversations"]}
    assert rows[0]["id"] not in visible
    assert {row["id"] for row in rows[1:]} <= visible
    assert data["pruned_ids"] == [], "pruned before every hub row was in"
    assert await Conversation.get_by_id(held.id) is not None
    await flow_message_action._deferred_reconcile
    assert await Conversation.get_by_id(held.id) is None, "the background finish did not prune"
    for row in echo_hub.paged[CONVERSATIONS]:
        assert await Conversation.get_by_id(row["id"]) is not None


# ── a refusal the screen handles itself is not a failed hub request ─────────────────────────


@pytest.mark.parametrize("quiet", [False, True])
async def test_a_quiet_budgets_refusal_raises_no_cloud_request_failed(desktop, echo_hub, quiet):
    """A member's org page reads budgets, the hub refuses (403), and the page shows the member card.
    Sent ``Flowpad-Quiet``, that refusal must not also become a "Cloud Request Failed" warning."""
    from flow_sdk.api.api_types.identifier import mint_uuid
    from flow_sdk.app.actions.membership_sync import materialize_remote_organization
    from flow_sdk.cloud_client.error_reporter import hub_error_reporter

    org = await materialize_remote_organization({"id": mint_uuid(), "name": "Members Only"}, notify=False)
    path = f"/api/v1/graph/organization/{org.id}/budgets"
    hub_error_reporter._failing.clear()
    async with httpx.AsyncClient(base_url=desktop, timeout=30) as c:
        r = await c.get(
            path, headers={**REFLECT, "x-echo-status": "403", **({"Flowpad-Quiet": "true"} if quiet else {})}
        )
    assert r.status_code == 403, r.text
    assert any(rec.raw_path.endswith(f"{org.id}/budgets") for rec in echo_hub.received)
    assert hub_error_reporter.has_failing is not quiet
