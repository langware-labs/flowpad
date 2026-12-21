"""Verify ``handle_invitation_accept`` distinguishes the two 302 shapes.

The hub returns 302 from ``GET /members/accept`` in TWO unrelated cases:

  * Location ``/login.html?target_path=...`` — request was unauthenticated;
    accept did NOT execute server-side. We must NOT run local cleanup or
    we'd write ``accepted=True`` locally for an invitation the hub never
    accepted, causing every downstream conversation-scoped call to fail
    with 401 ("no valid access for role ['member']").

  * Location ``/flow_message/<id>`` or ``/conversation/<id>`` — post-accept
    landing redirect; accept succeeded and the hub is telling us which
    entity got granted. Run local cleanup (mark accepted, join, sync).

Verified against app.flowpad.ai on 2026-05-28: bogus invitation-id with
no auth → 302 to /login.html; real invitation-id with valid auth → 302
to /flow_message/<id>.
"""

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import pytest

from flow_sdk.cloud_client.hub_proxy import HubProxy


@pytest.mark.asyncio
async def test_handle_invitation_accept_302_to_login_fails_and_skips_cleanup(monkeypatch):
    """302 with Location pointing at /login.html → ApiFailResponse, no cleanup."""
    from flow_sdk.app.actions import flow_message_action
    from flow_sdk.responses.response import ApiFailResponse

    monkeypatch.setattr(flow_message_action, "hub_base_url", lambda: "https://hub.test", raising=False)
    monkeypatch.setattr(
        HubProxy,
        "try_call",
        AsyncMock(side_effect=AssertionError("the hub must not be read on a login redirect")),
    )

    location = (
        "https://hub.test/login.html?target_path="
        "https%3A%2F%2Fhub.test%2Fapi%2Fv1%2Fgraph%2Fmembers%2Faccept"
    )
    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 302
    mock_resp.headers = {"location": location}
    mock_resp.text = ""

    send = AsyncMock(return_value=mock_resp)
    call = AsyncMock(side_effect=AssertionError("hub calls must not be made on a login redirect"))

    with patch.object(HubProxy, "send", send), patch.object(HubProxy, "call", call):
        result = await flow_message_action.handle_invitation_accept(
            {"invitation_id": "deadbeef-dead-beef-dead-beefdeadbeef"},
            someone_typeid="user-1",
        )

    assert isinstance(result, ApiFailResponse)
    assert "login" in result.message.lower()
    assert "login.html" in result.message
    call.assert_not_called()


@pytest.mark.asyncio
async def test_handle_invitation_accept_302_to_flow_message_runs_cleanup(monkeypatch):
    """302 with Location pointing at /flow_message/<id> → post-accept landing.

    The accept succeeded server-side; the FM id is in the path. We must
    parse it out and proceed with local cleanup (here we only assert the
    FM id was extracted from Location, not the full cleanup chain).
    """
    from flow_sdk.app.actions import flow_message_action

    monkeypatch.setattr(flow_message_action, "hub_base_url", lambda: "https://hub.test", raising=False)

    # Capture what HubProxy.try_call is called with — confirms Location parsing yielded
    # the right FM id and that the cleanup path proceeded past the rejection.
    fm_lookups = []

    async def fake_hub_get(_method, entity_type, entity_id, *args, **kwargs):
        fm_lookups.append((entity_type, entity_id))
        return {}  # Empty dict; further cleanup will no-op.

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(fake_hub_get))

    fm_id = "c48e18bf-617c-4da9-a5a0-7c517c17fd50"
    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 302
    mock_resp.headers = {"location": f"https://hub.test/flow_message/{fm_id}"}
    mock_resp.text = ""

    with (
        patch.object(HubProxy, "send", AsyncMock(return_value=mock_resp)),
        patch.object(HubProxy, "call", AsyncMock(return_value={})),
    ):
        result = await flow_message_action.handle_invitation_accept(
            {"invitation_id": "deadbeef-dead-beef-dead-beefdeadbeef"},
            someone_typeid="user-1",
        )

    # The Location parser fed the FM id into HubProxy.try_call to resolve the parent conv.
    assert fm_lookups and fm_lookups[0][1] == fm_id
    # Action returned the resolved typeids in its success payload.
    assert getattr(result, "status", None) != "fail"
    assert result.data.get("flow_message_id") == fm_id


@pytest.mark.asyncio
async def test_learn_address_book_accepts_hub_member_keys(monkeypatch):
    """Hub rosters may use user_email/user_name; contacts use email/name. A
    participant with only a ``user_id`` (no email) is now ALSO learned — keyed by
    user_id — instead of being dropped."""
    from flow_sdk.app.actions import flow_message_action

    calls = []

    async def fake_upsert(*, user_id=None, email=None, name=None, picture=None, remote=False):
        calls.append((user_id, email, name))
        return object()  # non-None → counts as upserted

    monkeypatch.setattr(
        flow_message_action.User,
        "upsert_contact",
        fake_upsert,
    )

    upserted = await flow_message_action._learn_address_book([
        {"user_email": "alice@example.com", "user_name": "Alice"},
        {"email": "bob@example.com", "name": "Bob"},
        {"user_id": "no-email", "user_name": "No Email"},
    ])

    assert calls == [
        (None, "alice@example.com", "Alice"),
        (None, "bob@example.com", "Bob"),
        ("no-email", None, "No Email"),
    ]
    assert upserted == 3


@pytest.mark.asyncio
async def test_handle_invitation_accept_learns_conversation_participants(monkeypatch):
    """Accepting a conversation invitation learns every roster email as a contact."""
    import flow_sdk.cloud_client.transport.hub_http as hub_utils
    from flow_sdk.app.actions import flow_message_action
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.invitation import Invitation

    monkeypatch.setattr(hub_utils, "hub_base_url", lambda: "https://hub.test")
    monkeypatch.setattr(flow_message_action, "hub_base_url", lambda: "https://hub.test", raising=False)

    conv_id = "11111111-1111-4111-8111-111111111111"
    embedded_participants = [
        {"user_id": "alice-id", "user_email": "alice@example.com", "user_name": "Alice"},
    ]
    authoritative_members = [
        {"user_id": "alice-id", "user_email": "alice@example.com", "user_name": "Alice"},
        {"user_id": "bob-id", "email": "bob@example.com", "name": "Bob"},
    ]

    accept_resp = MagicMock(spec=httpx.Response)
    accept_resp.status_code = 200
    accept_resp.headers = {}
    accept_resp.text = '{"data": "conversation-11111111-1111-4111-8111-111111111111"}'
    accept_resp.json.return_value = {"data": f"conversation-{conv_id}"}

    hub_gets = [
        {
            "id": conv_id,
            "title": "accepted",
            "members": embedded_participants,
        },
        authoritative_members,
    ]
    get_urls: list[str] = []

    async def fake_call(method, entity_type, entity_id=None, action=None, sub_path=None, **_kwargs):
        if method == "POST":
            return {}
        get_urls.append("/graph/" + "/".join(str(getattr(p, "value", p)) for p in (entity_type, entity_id, action) if p))
        return hub_gets.pop(0)

    learned = AsyncMock()
    monkeypatch.setattr(flow_message_action, "_learn_address_book", learned)
    monkeypatch.setattr(flow_message_action, "_upsert_hub_conversation_metadata", AsyncMock())
    monkeypatch.setattr(flow_message_action, "_sync_conversation_messages", AsyncMock())
    monkeypatch.setattr(
        "flow_sdk.cli.auth.credentials.load_credentials",
        lambda: MagicMock(api_key="test-key"),
    )

    async def fake_get_one(*args, **kwargs):
        return None

    monkeypatch.setattr(Invitation, "get_one", fake_get_one)
    monkeypatch.setattr(Conversation, "get_one", fake_get_one)

    with patch.object(HubProxy, "send", AsyncMock(return_value=accept_resp)), \
            patch.object(HubProxy, "call", staticmethod(fake_call)):
        result = await flow_message_action.handle_invitation_accept(
            {"invitation_id": "deadbeef-dead-beef-dead-beefdeadbeef"},
            someone_typeid="user-1",
        )

    assert getattr(result, "status", None) != "fail"
    assert result.data.get("conversation_id") == conv_id
    learned.assert_any_await(authoritative_members)
    assert any(u.endswith(f"/graph/conversation/{conv_id}/members") for u in get_urls), get_urls


@pytest.mark.asyncio
async def test_handle_invitation_accept_project_fetches_payload_and_materializes_the_project(monkeypatch):
    """Accept fetches the hub project and mirrors it locally. It never mints the
    project's context folders: those are ``flow.json`` dependencies, resolved on
    this machine when the project is set up — a stale ``shared_context_origins``
    from an older hub is ignored, not turned into Folder rows."""
    from flow_sdk.app.actions import flow_message_action
    from flow_sdk.builtin.folder import Folder
    from flow_sdk.builtin.invitation import Invitation
    from flow_sdk.builtin.project import Project
    from flow_sdk.fs_store.origin.git_origin import GitOrigin

    monkeypatch.setattr(flow_message_action, "hub_base_url", lambda: "https://hub.test", raising=False)
    monkeypatch.setattr("flow_sdk.cli.auth.credentials.load_credentials", lambda: MagicMock(api_key="test-key"))

    inv_id = str(uuid4())
    project_id = str(uuid4())
    origin = GitOrigin(
        provider="github",
        owner="acme",
        name=f"accepted-{uuid4().hex}",
        branch="main",
        rel_path="ctx",
    )
    folder_tid = f"folder-{origin.key()}"
    inv = Invitation(
        id=inv_id,
        recipient_email="bob@example.com",
        target_type="project",
        target_id=project_id,
        target_name="Shared Project",
    )
    await inv.save()

    accept_resp = MagicMock(spec=httpx.Response)
    accept_resp.status_code = 200
    accept_resp.headers = {}
    accept_resp.text = f'{{"data": "project-{project_id}"}}'
    accept_resp.json.return_value = {"data": f"project-{project_id}"}

    project_get = AsyncMock(return_value={
        "id": project_id,
        "name": "Shared Project",
        "shared_context_entities": [folder_tid],
        "shared_context_origins": {folder_tid: origin.model_dump(mode="json")},
    })

    with patch.object(HubProxy, "send", AsyncMock(return_value=accept_resp)), \
            patch.object(HubProxy, "call", project_get):
        result = await flow_message_action.handle_invitation_accept(
            {"invitation_id": inv_id},
            someone_typeid=f"user-{uuid4()}",
        )

    assert getattr(result, "status", None) != "fail"
    project = await Project.get_by_id(project_id)
    assert project is not None
    assert project.remote is True
    assert project.include_dirs == []
    assert await Folder.get_by_id(origin.key()) is None, "accept must not mint context Folder rows"
    project_get.assert_awaited_once()
    method, entity_type, entity_id = project_get.await_args.args
    assert (method, str(getattr(entity_type, "value", entity_type)), entity_id) == ("GET", "project", project_id)


@pytest.mark.asyncio
async def test_handle_invitation_accept_non_2xx_non_302_returns_failure(monkeypatch):
    """A 500 (or other non-success, non-302) still surfaces as ApiFailResponse."""
    from flow_sdk.app.actions import flow_message_action
    from flow_sdk.responses.response import ApiFailResponse

    monkeypatch.setattr(flow_message_action, "hub_base_url", lambda: "https://hub.test", raising=False)

    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 500
    mock_resp.headers = {}
    mock_resp.text = '{"detail": "boom"}'

    with patch.object(HubProxy, "send", AsyncMock(return_value=mock_resp)):
        result = await flow_message_action.handle_invitation_accept(
            {"invitation_id": "deadbeef-dead-beef-dead-beefdeadbeef"},
            someone_typeid="user-1",
        )

    assert isinstance(result, ApiFailResponse)
    assert "500" in result.message
    assert "login" not in result.message.lower()


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.threaded_invite_accept.rules: FAILING? read this tag's rules before
#       editing handle_invitation_accept
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_handle_invitation_accept_threaded_project_invite_without_local_invitation_sets_up_git_origin(
    monkeypatch,
):
    """Hub-threaded shares arrive as FlowMessage.invite without a local Invitation row.

    Accepting via InviteCard must still resolve the project target from FlowMessage.invite
    (even on a 409 already-accepted response with no Location header), fetch the hub project,
    materialize it locally, and run setup_from_git_origin().
    """
    from flow_sdk.app.actions import flow_message_action
    from flow_sdk.builtin.flow_message import FlowMessage, FlowMessageKind
    from flow_sdk.builtin.invitation import Invitation
    from flow_sdk.builtin.project import Project
    from flow_sdk.fs_store.origin.git_origin import GitOrigin

    monkeypatch.setattr(flow_message_action, "hub_base_url", lambda: "https://hub.test", raising=False)
    monkeypatch.setattr("flow_sdk.cli.auth.credentials.load_credentials", lambda: MagicMock(api_key="test-key"))

    inv_id = str(uuid4())
    project_id = str(uuid4())
    origin = GitOrigin(
        provider="github",
        owner="acme",
        name=f"threaded-{uuid4().hex}",
        branch="main",
        rel_path=".",
    )
    invite_msg = FlowMessage(
        id=str(uuid4()),
        kind=FlowMessageKind.INVITATION,
        text='Shared project "Threaded Project" with you.',
        invite={
            "invitation_id": inv_id,
            "state": "pending",
            "target_type": "project",
            "target_id": project_id,
            "target_name": "Threaded Project",
            "roles": ["admin"],
        },
    )
    await invite_msg.save()
    assert await Invitation.get_one({"id": inv_id}) is None

    # 409 (already accepted, no Location/body) proves resolution comes from FlowMessage.invite.
    accept_resp = MagicMock(spec=httpx.Response)
    accept_resp.status_code = 409
    accept_resp.headers = {}
    accept_resp.text = ""

    project_get = AsyncMock(
        return_value={
            "id": project_id,
            "name": "Threaded Project",
            "origin": origin.model_dump(mode="json"),
        }
    )
    setup_called: list[str] = []

    async def fake_setup(self):
        setup_called.append(self.id)
        return self

    monkeypatch.setattr(Project, "setup_from_git_origin", fake_setup)

    with (
        patch.object(HubProxy, "send", AsyncMock(return_value=accept_resp)),
        patch.object(HubProxy, "call", project_get),
    ):
        result = await flow_message_action.handle_invitation_accept(
            {"invitation_id": inv_id},
            someone_typeid=f"user-{uuid4()}",
        )

    assert getattr(result, "status", None) != "fail"
    project = await Project.get_by_id(project_id)
    assert project is not None
    assert project.remote is True
    assert setup_called == [project_id]


@pytest.mark.asyncio
async def test_handle_invitation_accept_302_project_redirect_without_local_rows_resolves_from_location(monkeypatch):
    """302 Location: /project/<id> with neither local Invitation nor FlowMessage still materializes and clones."""
    from flow_sdk.app.actions import flow_message_action
    from flow_sdk.builtin.project import Project
    from flow_sdk.fs_store.origin.git_origin import GitOrigin

    monkeypatch.setattr(flow_message_action, "hub_base_url", lambda: "https://hub.test", raising=False)
    monkeypatch.setattr("flow_sdk.cli.auth.credentials.load_credentials", lambda: MagicMock(api_key="test-key"))

    inv_id = str(uuid4())
    project_id = str(uuid4())
    origin = GitOrigin(
        provider="github",
        owner="acme",
        name=f"redirected-{uuid4().hex}",
        branch="main",
        rel_path=".",
    )

    accept_resp = MagicMock(spec=httpx.Response)
    accept_resp.status_code = 302
    accept_resp.headers = {"location": f"https://hub.test/project/{project_id}"}
    accept_resp.text = ""

    project_get = AsyncMock(
        return_value={
            "id": project_id,
            "name": "Redirected Project",
            "origin": origin.model_dump(mode="json"),
        }
    )
    setup_called: list[str] = []

    async def fake_setup(self):
        setup_called.append(self.id)
        return self

    monkeypatch.setattr(Project, "setup_from_git_origin", fake_setup)

    with (
        patch.object(HubProxy, "send", AsyncMock(return_value=accept_resp)),
        patch.object(HubProxy, "call", project_get),
    ):
        result = await flow_message_action.handle_invitation_accept(
            {"invitation_id": inv_id},
            someone_typeid=f"user-{uuid4()}",
        )

    assert getattr(result, "status", None) != "fail"
    project = await Project.get_by_id(project_id)
    assert project is not None
    assert project.remote is True
    assert setup_called == [project_id]

