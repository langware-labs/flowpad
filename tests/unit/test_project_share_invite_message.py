"""``Project.share`` invites people and grants teams.

A PERSON gets one project invite; the hub posts it into the 1:1 conversation
between sharer and person, as it does for every share, so the client opens no
conversation of its own. A TEAM is granted on the hub as ONE group principal — never expanded into
its people — and gets one invite conversation granted to the whole team (KTD1,
R1, R7). The sharer, anyone already on the roster and any team already granted
are skipped (KTD6, R3), and each recipient's outcome is collected rather than one
failure stopping the rest (KTD7, R11). The hub's ``notify_by_message`` is never
sent: the message moved to the client.

Only the network hops are stubbed: ``FlowpadClient.request`` and
``HubProxy`` (the message body upload).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from flow_sdk.builtin.project import Project
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.schema.data_spec.share_request_spec import ShareInvitee
from tests.unit._project_names import unique_project_name

SHARER = "0a0a0a0a-0000-4000-8000-000000000001"
IVAN = "1b1b1b1b-0000-4000-8000-000000000002"
DANA = "2c2c2c2c-0000-4000-8000-000000000003"
MIA = "4e4e4e4e-0000-4000-8000-000000000005"
PENDING = "5f5f5f5f-0000-4000-8000-000000000006"
INITECH = "6a6a6a6a-0000-4000-8000-000000000007"
LOCKED = "8c8c8c8c-0000-4000-8000-000000000009"


class _FakeResponse:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    def json(self):
        return json.loads(self.text)


def _ok(data) -> _FakeResponse:
    return _FakeResponse(200, {"status": "success", "data": data})


def _user(user_id: str, *, email: str | None = None, status: str = "approved", name: str = "Someone") -> dict:
    return {
        "type": "user",
        "user_id": user_id,
        "user_email": email,
        "user_name": name,
        "roles": ["reader"],
        "status": status,
    }


def _team(team_id: str, name: str = "A team") -> dict:
    return {"type": "team", "id": team_id, "user_id": None, "name": name, "roles": ["reader"], "status": "approved"}


class _Hub(list):
    """Every hub call as ``(method, path, json_body)``, plus the per-test answers.

    ``rosters`` maps a members path to its rows (or an int status to refuse);
    ``answers`` maps a recipient key (user id, email or team typeid) to an int
    status for a refused members POST; ``conversation_answers`` does the same for
    conversation members POSTs only; ``refuse`` maps a path suffix to the status
    every call ending in it answers with.
    """

    rosters: dict
    answers: dict
    conversation_answers: dict
    refuse: dict


@pytest.fixture()
def hub(monkeypatch):
    calls = _Hub()
    calls.rosters = {}
    calls.answers = {}
    calls.conversation_answers = {}
    calls.refuse = {}

    async def fake_request(self, method, path, **kwargs):
        # The shared hub client sends full URLs; the rest of these stubs speak graph paths.
        path = "/graph/" + path.split("/graph/", 1)[1] if "/graph/" in path else path
        body = kwargs.get("json")
        calls.append((method, path, body))
        for suffix, status in calls.refuse.items():
            if path.rstrip("/").endswith(suffix):
                return _FakeResponse(status, {"detail": "refused"})
        if method == "GET":
            rows = calls.rosters.get(path, [])
            if isinstance(rows, int):
                return _FakeResponse(rows, {"detail": "Forbidden"})
            return _ok(rows)
        if path.endswith("/members") and isinstance(body, dict):
            key = body.get("recipient_user_id") or body.get("recipient_email") or body.get("principal")
            answer = calls.answers.get(key)
            if path.startswith("/graph/conversation/"):
                answer = calls.conversation_answers.get(key, answer)
            if isinstance(answer, int):
                return _FakeResponse(answer, {"detail": "boom"})
        return _ok({})

    async def fake_hub_upload(entity_type, entity_id=None, action=None, sub_path=None, **_kwargs):
        calls.append(("HUB_POST", f"{action}/{sub_path}", {}))
        return {}

    real_call = HubProxy.call

    async def fake_hub_call(method, entity_type, *args, **kwargs):
        if args[1:2] == ("set_body_status",):  # the body flip, on the message itself; the rest reaches the faked send
            calls.append(("HUB_POST", "set_body_status", kwargs.get("payload")))
            return {}
        return await real_call(method, entity_type, *args, **kwargs)

    monkeypatch.setattr(
        "flow_sdk.cli.auth.credentials.load_credentials",
        lambda *a, **k: SimpleNamespace(
            api_key="test-key", user={"id": SHARER, "email": "sharer@example.com"}, is_expired=lambda *_: False
        ),
    )
    monkeypatch.setattr("flow_sdk.cloud_client.client.FlowpadClient.request", fake_request)
    # The shared hub transport (``HubProxy.send``) answers from the same fake.

    async def fake_send(method, url, **kwargs):
        fake = await fake_request(None, method, str(url), **kwargs)
        return httpx.Response(
            fake.status_code,
            text=fake.text,
            headers={"content-type": "application/json"},
            request=httpx.Request(method, str(url)),
        )

    monkeypatch.setattr(HubProxy, "send", staticmethod(fake_send))
    monkeypatch.setattr(HubProxy, "upload", staticmethod(fake_hub_upload))
    monkeypatch.setattr(HubProxy, "call", staticmethod(fake_hub_call))
    # The invite message takes the generic send, which reaches the hub only for
    # a logged-in sharer — as every sharer is.
    monkeypatch.setattr("flow_sdk.app.actions.notification_action.is_logged_in", lambda: True)
    return calls


def _project(hub: _Hub, name: str, roster: list[dict] | None = None) -> Project:
    proj = Project(name=name)
    hub.rosters[f"/graph/project/{proj.id}/members"] = (
        roster
        if roster is not None
        else [_user(SHARER, email="sharer@example.com", name="Sharer") | {"roles": ["owner"]}]
    )
    return proj


def _project_posts(hub: _Hub, proj: Project) -> list[dict]:
    return [body for method, path, body in hub if method == "POST" and path == f"/graph/project/{proj.id}/members"]


def _person_invites(hub: _Hub, proj: Project) -> list[dict]:
    return [b for b in _project_posts(hub, proj) if "principal" not in b]


def _group_grants(hub: _Hub, proj: Project) -> list[dict]:
    return [b for b in _project_posts(hub, proj) if "principal" in b]


def _invited_keys(hub: _Hub, proj: Project) -> list[str]:
    return sorted(b.get("recipient_user_id") or b.get("recipient_email") for b in _person_invites(hub, proj))


def _conversation_grants(hub: _Hub) -> list[tuple[str, dict]]:
    return [
        (path, body)
        for method, path, body in hub
        if method == "POST" and path.startswith("/graph/conversation/") and path.endswith("/members")
    ]


def _conversation_creates(hub: _Hub) -> list[str]:
    return [path for method, path, _ in hub if method == "POST" and path.rstrip("/").endswith("/graph/conversation")]


def _message_headers(hub: _Hub) -> list[dict]:
    return [body for method, path, body in hub if method == "POST" and path.rstrip("/").endswith("/add_message")]


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_person_invite_carries_the_conversation_and_a_team_is_one_group_grant(hub):
    """A person gets ONE project invitation (emailed, so its link lands on the
    project) and no conversation from this client — the hub threads it. A team is
    ONE group grant plus a conversation granted to it; nobody reads the team's
    member list."""
    proj = _project(hub, "share-person-and-team")

    await proj.share(invitees=[ShareInvitee(user_id=IVAN)], teams=[f"team-{INITECH}"], note="Welcome aboard")

    (person,) = _person_invites(hub, proj)
    assert person["recipient_user_id"] == IVAN
    assert "notify_by_message" not in person
    assert person["message"] == "Welcome aboard"
    assert person["invitation_targets"] == [{"typeid": f"project-{proj.id}", "roles": ["reader"]}]
    assert "notify_by_email" not in person
    assert not [b for _, b in _conversation_grants(hub) if b.get("recipient_user_id") == IVAN]

    # The team's project grant is the one the hub emails to each of its people, so it
    # carries the note and the project landing exactly like the person invite.
    (team_grant,) = _group_grants(hub, proj)
    assert team_grant["principal"] == f"team-{INITECH}"
    assert team_grant["invitation_targets"] == [{"typeid": f"project-{proj.id}", "roles": ["reader"]}]
    assert team_grant["message"] == "Welcome aboard"
    assert team_grant["callback_override"] == person["callback_override"]
    assert "notify_by_email" not in team_grant
    ((path, team_conv_grant),) = [(p, b) for p, b in _conversation_grants(hub) if "principal" in b]
    assert team_conv_grant["principal"] == f"team-{INITECH}"
    assert team_conv_grant["notify_by_email"] is False
    assert (
        path
        == f"/graph/conversation/{team_conv_grant['invitation_targets'][0]['typeid'][len('conversation-') :]}/members"
    )

    assert not [p for m, p, _ in hub if m == "GET" and p.startswith("/graph/team/")]
    assert len(_conversation_creates(hub)) == 1
    assert len(_message_headers(hub)) == 1

    result = proj.last_share_result
    assert [(r.user_id, r.conversation_id) for r in result.invited] == [(IVAN, None)]
    assert [(t.team, t.conversation_id is not None) for t in result.granted_teams] == [(f"team-{INITECH}", True)]
    assert result.skipped_teams == [] and result.failed_teams == [] and result.failed == []


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_the_invite_message_carries_the_project_reference_and_the_note(hub):
    proj = _project(hub, unique_project_name("course"))  # sharing saves it, and the tests share one database

    await proj.share(teams=[f"team-{INITECH}"], note="See you there")
    await _body_uploads_settled()

    (header,) = _message_headers(hub)
    assert header["text"] == f'I invited you to project "{proj.name}".\n\nSee you there'
    assert f"project-{proj.id}" in [a.get("data") for a in header["attachment"]]
    assert [p for m, p, _ in hub if m == "HUB_POST"] == ["fs/upload", "set_body_status"]


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_a_team_already_on_the_roster_is_skipped_without_any_call(hub):
    """R3/KTD6: a team already granted gets no second grant, conversation or message."""
    proj = _project(
        hub,
        "share-team-already-granted",
        roster=[_user(SHARER, email="sharer@example.com") | {"roles": ["owner"]}, _team(INITECH, "initech")],
    )

    await proj.share(teams=[f"team-{INITECH}"])

    assert _group_grants(hub, proj) == [] and _conversation_creates(hub) == []
    result = proj.last_share_result
    assert [(t.team, t.name, t.reason) for t in result.skipped_teams] == [
        (f"team-{INITECH}", "initech", "already_granted")
    ]
    assert result.granted_teams == []


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_a_refused_group_grant_fails_the_team_and_opens_no_conversation(hub):
    proj = _project(hub, "share-team-refused")
    hub.answers[f"team-{LOCKED}"] = 403

    await proj.share(teams=[f"team-{LOCKED}"])

    assert _conversation_creates(hub) == []
    result = proj.last_share_result
    assert [(t.team, t.status) for t in result.failed_teams] == [(f"team-{LOCKED}", 403)]
    assert result.granted_teams == []


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_a_granted_team_whose_conversation_fails_is_granted_without_a_conversation(hub):
    proj = _project(hub, "share-team-no-conversation")
    hub.refuse["/graph/conversation"] = 500

    await proj.share(teams=[f"team-{INITECH}"])

    assert len(_group_grants(hub, proj)) == 1
    result = proj.last_share_result
    assert [(t.team, t.conversation_id) for t in result.granted_teams] == [(f"team-{INITECH}", None)]
    assert result.failed_teams == []


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_a_refused_person_invite_is_failed_and_opens_no_conversation(hub):
    """The project grant comes first; a refused one leaves nothing to discard."""
    proj = _project(hub, "share-person-refused")
    hub.answers[IVAN] = 403

    await proj.share(invitees=[ShareInvitee(user_id=IVAN)])

    result = proj.last_share_result
    assert [(r.user_id, r.status) for r in result.failed] == [(IVAN, 403)]
    assert result.invited == []
    assert _conversation_creates(hub) == []
    assert [p for m, p, _ in hub if m == "DELETE"] == []
    assert _message_headers(hub) == []


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_sharer_member_pending_and_team_covered_people_are_skipped(hub):
    """The sharer, a direct member, a pending invitee and a person who reaches
    the project through a granted team (listed as an ordinary user row) are all
    skipped; only the new person is invited."""
    proj = _project(
        hub,
        "share-skips",
        roster=[
            _user(SHARER, email="sharer@example.com") | {"roles": ["owner"]},
            _user(DANA),
            _user(PENDING, status="pending"),
            _team(INITECH),
            _user(MIA),  # reaches the project through initech
        ],
    )

    await proj.share(
        invitees=[
            ShareInvitee(user_id=SHARER),
            ShareInvitee(user_id=DANA),
            ShareInvitee(user_id=PENDING),
            ShareInvitee(user_id=MIA),
            ShareInvitee(user_id=IVAN),
        ]
    )

    assert _invited_keys(hub, proj) == [IVAN]
    reasons = {r.user_id: r.reason for r in proj.last_share_result.skipped}
    assert reasons == {SHARER: "self", DANA: "already_member", PENDING: "already_invited", MIA: "already_member"}


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_sharer_is_dropped_even_when_the_project_roster_is_unreadable(hub):
    proj = _project(hub, "share-roster-down")
    hub.rosters[f"/graph/project/{proj.id}/members"] = 503

    await proj.share(invitees=[ShareInvitee(user_id=SHARER), ShareInvitee(user_id=IVAN)])

    assert _invited_keys(hub, proj) == [IVAN]
    assert [(r.user_id, r.reason) for r in proj.last_share_result.skipped] == [(SHARER, "self")]


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_one_failure_does_not_stop_the_rest(hub):
    proj = _project(hub, "share-mixed-outcomes")
    hub.answers[DANA] = 500

    await proj.share(invitees=[ShareInvitee(user_id=DANA), ShareInvitee(user_id=IVAN)], teams=[f"team-{INITECH}"])

    result = proj.last_share_result
    assert [r.user_id for r in result.invited] == [IVAN]
    assert [(r.user_id, r.status) for r in result.failed] == [(DANA, 500)]
    assert [t.team for t in result.granted_teams] == [f"team-{INITECH}"]


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_share_without_note_sends_no_message_field(hub):
    proj = _project(hub, "share-no-note")

    await proj.share(invitees=[ShareInvitee(user_id=IVAN)])

    (body,) = _person_invites(hub, proj)
    assert "message" not in body and "notify_by_message" not in body
    assert _message_headers(hub) == []


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_share_with_no_invitees_is_publish_only(hub):
    proj = _project(hub, "share-publish-only")

    assert await proj.share() is proj

    assert [(m, p) for m, p, _ in hub] == [("POST", "/graph/project")]
    assert proj.last_share_result is None


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_share_action_carries_teams_and_note_and_returns_the_result(hub, monkeypatch):
    """``POST project/<id>/share`` with ``teams`` + ``note`` reaches ``Project.share``
    and answers with the per-recipient result beside the entity."""
    from flow_sdk.app.actions import share_action

    proj = _project(hub, "share-action-wiring")

    async def fake_get_one(cls, query):
        return proj

    async def fake_save(self, *args, **kwargs):
        return self

    async def fake_publishable(entity, someone):
        return None

    class _Req:
        target_entity_typeid = SimpleNamespace(type="project", id=proj.id)
        someone_typeid = "user-local"

        async def get_post_data(self):
            return {"recipients": [IVAN], "teams": [f"team-{INITECH}"], "note": "Hi"}

    monkeypatch.setattr(share_action, "_local_mode_share_blocked", lambda: False)
    monkeypatch.setattr(share_action, "get_current_request_info", lambda: _Req())
    monkeypatch.setattr(Project, "get_one", classmethod(fake_get_one))
    monkeypatch.setattr(Project, "save", fake_save)
    monkeypatch.setattr("flow_sdk.app.actions.project_publish.assert_project_publishable", fake_publishable)
    monkeypatch.setattr("flow_sdk.app.actions.flow_message_action._learn_address_book", lambda entries: _noop())

    resp = await share_action.share_entity()

    dumped = resp.model_dump()
    assert dumped["status"] == "SUCCESS", dumped
    assert _invited_keys(hub, proj) == [IVAN]
    assert [b["principal"] for b in _group_grants(hub, proj)] == [f"team-{INITECH}"]
    data = dumped["data"]
    assert data["id"] == proj.id
    assert [r["user_id"] for r in data["share_result"]["invited"]] == [IVAN]
    assert [t["team"] for t in data["share_result"]["granted_teams"]] == [f"team-{INITECH}"]


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_share_action_on_a_published_project_invites_without_publishing(hub, monkeypatch):
    """Inviting into a project that already has its hub row is a membership grant:
    the share action runs no publish gate (a dirty tree still invites), does not
    re-push the row, and does not re-save publication state."""
    from flow_sdk.app.actions import share_action

    proj = _project(hub, "share-action-invite-only")
    proj.remote = True
    saved: list[Project] = []

    async def fake_get_one(cls, query):
        return proj

    async def fake_save(self, *args, **kwargs):
        saved.append(self)
        return self

    async def refuse_publish(entity, someone):
        raise AssertionError("an invite must not run the publish gate")

    class _Req:
        target_entity_typeid = SimpleNamespace(type="project", id=proj.id)
        someone_typeid = "user-local"

        async def get_post_data(self):
            return {"recipients": [IVAN], "note": "Hi"}

    monkeypatch.setattr(share_action, "_local_mode_share_blocked", lambda: False)
    monkeypatch.setattr(share_action, "get_current_request_info", lambda: _Req())
    monkeypatch.setattr(Project, "get_one", classmethod(fake_get_one))
    monkeypatch.setattr(Project, "save", fake_save)
    monkeypatch.setattr("flow_sdk.app.actions.project_publish.assert_project_publishable", refuse_publish)
    monkeypatch.setattr("flow_sdk.app.actions.flow_message_action._learn_address_book", lambda entries: _noop())

    resp = await share_action.share_entity()

    dumped = resp.model_dump()
    assert dumped["status"] == "SUCCESS", dumped
    assert ("POST", "/graph/project") not in [(m, p) for m, p, _ in hub]
    assert _invited_keys(hub, proj) == [IVAN]
    # The one save an invite makes is the roster cache (the new member); publication state is not re-stamped.
    assert proj.hub_published_at is None and all(p is proj for p in saved)
    assert [r["user_id"] for r in dumped["data"]["share_result"]["invited"]] == [IVAN]


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_sharing_through_the_hub_repo_answers_a_version_conflict_as_itself(hub, monkeypatch):
    """``via=hub_repo`` publishes the project's files: what that refuses keeps its code and data, which the version
    choice is offered from, and is not a hub that is down (502)."""
    from flow_sdk.app.actions import share_action
    from flow_sdk.assets.git_publish import AssetPublishCode, AssetPublishError

    proj = _project(hub, "share-action-conflict")
    conflict = {"project_id": proj.id, "files": ["a.md"]}

    async def fake_get_one(cls, query):
        return proj

    async def fake_publishable(entity, someone):
        return None

    async def both_changed(self, **kwargs):
        raise AssetPublishError(AssetPublishCode.ASSET_CONFLICT, "Someone else changed a.md", data=conflict)

    class _Req:
        target_entity_typeid = SimpleNamespace(type="project", id=proj.id)
        someone_typeid = "user-local"

        async def get_post_data(self):
            return {"via": "hub_repo"}

    monkeypatch.setattr(share_action, "_local_mode_share_blocked", lambda: False)
    monkeypatch.setattr(share_action, "get_current_request_info", lambda: _Req())
    monkeypatch.setattr(Project, "get_one", classmethod(fake_get_one))
    monkeypatch.setattr(Project, "publish_files_to_hub", both_changed)
    monkeypatch.setattr("flow_sdk.app.actions.project_publish.assert_project_publishable", fake_publishable)

    resp = await share_action.share_entity()

    assert resp.status_code == 409 and resp.data == {"code": "asset_conflict", **conflict}
    assert "Someone else changed a.md" in resp.message


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_share_action_admits_a_team_to_a_conversation_as_one_principal(monkeypatch):
    """A team shared into a conversation joins as ONE principal, never expanded into its people."""
    from flow_sdk.app.actions import share_action
    from flow_sdk.builtin.conversation import Conversation

    conv = Conversation(id="7a1c2f3e-4d5b-4c6a-8e9f-0a1b2c3d4e5f", title="t")
    shared: list[dict] = []

    async def fake_get_one(cls, query):
        return conv

    async def fake_share(self, recipients=None, recipient_user_ids=None, **kwargs):
        shared.append({"recipients": recipients, "recipient_user_ids": recipient_user_ids, **kwargs})
        return self

    class _Req:
        target_entity_typeid = SimpleNamespace(type="conversation", id=conv.id)
        someone_typeid = "user-local"

        async def get_post_data(self):
            return {"teams": [f"team-{INITECH}"]}

    monkeypatch.setattr(share_action, "_local_mode_share_blocked", lambda: False)
    monkeypatch.setattr(share_action, "get_current_request_info", lambda: _Req())
    monkeypatch.setattr(Conversation, "get_one", classmethod(fake_get_one))
    monkeypatch.setattr(Conversation, "share", fake_share)

    resp = await share_action.share_entity()

    assert resp.model_dump()["status"] == "SUCCESS", resp.model_dump()
    assert shared == [{"recipients": None, "recipient_user_ids": None, "principals": [f"team-{INITECH}"]}]


async def _noop():
    return None


async def _body_uploads_settled() -> None:
    """The generic send uploads a message body in a background task; wait for it."""
    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=10)
