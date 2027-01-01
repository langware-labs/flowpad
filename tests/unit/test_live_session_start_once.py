"""Two live-session starts at once (a double click) open one session, not two."""
import asyncio

import pytest

pytestmark = pytest.mark.timeout(10)

@pytest.mark.asyncio
async def test_two_quick_starts_open_one_session(monkeypatch):
    import flow_sdk.app.actions.execute_prompt as ep
    from flow_sdk.app.actions import notification_action as na
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession
    from flow_sdk.builtin.user import User

    conv = Conversation(title="repro")
    await conv.save(None)

    async def sender(_):
        return {"user_id": "guest-1", "name": "Eran"}
    async def emit(*a, **k):
        return None
    monkeypatch.setattr(User, "current_sender_participant", staticmethod(sender))
    monkeypatch.setattr(ep, "_peer_of", lambda c, s: ("host-1", "Ron", None))
    monkeypatch.setattr(ep, "emit_session_event", emit)

    body = {"reply_policy": "auto"}
    await asyncio.gather(
        na.handle_start_live_session(conv.id, dict(body), None),
        na.handle_start_live_session(conv.id, dict(body), None),
    )
    rows = await RemoteWorkerSession.get_all({"conversation_id": conv.id})
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_a_live_session_from_a_help_desk_ticket_runs_on_the_requesters_machine(monkeypatch):
    """Staff answering a ticket are not its members, and its roster lists the support account first:
    the session goes to the person who asked for help, never 'none' and never the support account."""
    import flow_sdk.app.actions.execute_prompt as ep
    from flow_sdk.app.actions import notification_action as na
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession
    from flow_sdk.builtin.user import User

    support = {"type": "user", "id": "support-1", "user_id": "support-1", "name": "Flowpad Support"}
    requester = {"type": "user", "id": "ami-1", "user_id": "ami-1", "name": "Ami Levy"}
    async def staff(_):
        return {"user_id": "staff-1", "name": "Eran"}
    async def emit(*a, **k):
        return None
    async def no_roster(_conv):
        return None
    monkeypatch.setattr(User, "current_sender_participant", staticmethod(staff))
    monkeypatch.setattr(ep, "emit_session_event", emit)
    monkeypatch.setattr("flow_sdk.app.actions.members_action._refresh_roster", no_roster)  # the hub's 403

    for members in ([support, requester], []):
        conv = Conversation(title="ticket", kind="helpdesk", initiated_by="ami-1", members=members)
        await conv.save(None)
        res = await na.handle_start_live_session(conv.id, {"reply_policy": "auto"}, None)
        assert res.status == "SUCCESS", res
        (row,) = await RemoteWorkerSession.get_all({"conversation_id": conv.id})
        assert row.host_user_id == "ami-1"
