"""``Project.share`` must treat a hub 409 as an idempotent no-op, like the
``Entity.share`` it overrides.

``Project.share`` is a full override — it does not call ``super().share()`` —
and it was posting WITHOUT ``idempotent=True``, so the tolerance proven in
``test_entity_share_idempotent.py`` did not reach it. The result was an
unrecoverable state: the hub keeps a row at this id, the create 409s, the
``remote = True`` on the next line never runs, the local row never learns it is
published, and the only remediation the UI offers ("Link to cloud") is the same
POST that just failed. Deploy stays refused by ``_publish_service``'s
``project.remote is not True`` gate with no way out from inside the app.

A 409 is only adopted once a GET confirms this account can reach the row —
a Project id lives in the folder's ``.flow/id``, so a cloned repo carries the
original author's id and must NOT be silently adopted.

Same shape as its sibling: only the single network hop
(``FlowpadClient.request``) is stubbed, so the real ``post`` / ``get`` /
``_unwrap`` path runs and no credentials, config or env are needed.

Regression for FLOWPAD-2124.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from flow_sdk.app.actions.share_action import ShareInvitee
from flow_sdk.assets import hub_repo_sync
from flow_sdk.assets.git_publish import AssetPublishCode, AssetPublishError
from flow_sdk.builtin.project import Project
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.cloud_client.shared.errors import HubError
from tests.unit._project_names import unique_project_name


class _FakeResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text

    def json(self):
        import json

        return json.loads(self.text)


_OK = '{"status":"success","data":{}}'
_CONFLICT = '{"detail":"A conflicting record already exists"}'
_HIDDEN = '{"detail":"target not found"}'


@pytest.fixture()
def hub(monkeypatch):
    """Stub the hub client's one network method, answering per HTTP method.

    ``post`` is the create; ``get`` is the ownership probe the 409 branch makes.
    Tests set ``hub['post']`` / ``hub['get']`` and read ``hub['calls']``.
    """
    holder = {
        "post": _FakeResponse(200, _OK),
        "get": _FakeResponse(200, _OK),
        "calls": [],
    }

    async def fake_request(self, method, path, **kwargs):
        holder["calls"].append((method, path))
        return holder[method.lower()]

    monkeypatch.setattr(
        "flow_sdk.cli.auth.credentials.load_credentials",
        lambda: SimpleNamespace(api_key="test-key", user={"id": "alice"}, is_expired=lambda *_a: False),
    )
    monkeypatch.setattr("flow_sdk.cloud_client.client.ApiConfig.from_env", staticmethod(lambda: None))
    monkeypatch.setattr("flow_sdk.cloud_client.client.FlowpadClient.request", fake_request)
    # The shared hub transport (``HubProxy.send``) answers from the same fake.

    async def fake_send(method, url, **kwargs):
        path = str(url)
        path = "/graph/" + path.split("/graph/", 1)[1] if "/graph/" in path else path
        fake = await fake_request(None, method, path, **kwargs)
        return httpx.Response(
            fake.status_code,
            text=fake.text,
            headers={"content-type": "application/json"},  # the hub answers every failure in JSON
            request=httpx.Request(method, str(url)),
        )

    monkeypatch.setattr(HubProxy, "send", staticmethod(fake_send))
    return holder


def _project() -> Project:
    """A project with no mount, so ``share`` touches no git and no filesystem."""
    return Project(name="share-idempotent")


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_share_succeeds_on_clean_create(hub):
    """The ordinary path is unchanged: 200 publishes and needs no ownership probe."""
    proj = _project()

    assert await proj.share() is proj
    assert proj.remote is True
    assert proj.hub_published_at, "a successful publish stamps the publication marker"
    assert [m for m, _ in hub["calls"]] == ["POST"], "a clean create must not probe"


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_share_adopts_a_409_row_this_account_can_reach(hub):
    """THE BUG: the hub already holds our row, so publishing is already done.

    Before the fix this raised ``ValueError: API returned status 409`` and left
    ``remote`` False forever — the dead end the whole ticket is about.
    """
    hub["post"] = _FakeResponse(409, _CONFLICT)
    proj = _project()

    assert await proj.share() is proj
    assert proj.remote is True, "a 409 still means this project IS on the hub"
    assert proj.hub_published_at, "an adopted row is published, so the marker must be stamped"
    assert ("GET", f"/graph/project/{proj.id}") in hub["calls"], "the 409 must be confirmed by a GET"


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_share_refuses_a_409_row_this_account_cannot_reach(hub):
    """A cloned repo carries the original author's ``.flow/id`` — never adopt it.

    The message must name what to DO; the hub's "a conflicting record already
    exists" describes a database constraint and leaves the reader stuck.
    """
    hub["post"] = _FakeResponse(409, _CONFLICT)
    hub["get"] = _FakeResponse(404, _HIDDEN)
    proj = _project()

    with pytest.raises(HubError, match="cannot reach it"):
        await proj.share()

    assert proj.remote is not True, "an unreachable row must not be claimed as published"
    assert not proj.hub_published_at, "nor marked as published by this account"


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
@pytest.mark.parametrize("status", [400, 500, 503])
async def test_share_still_raises_on_a_real_failure(hub, status):
    """Only 409 is tolerated. A hub outage must stay an outage, not become
    "already published" — the flip below the POST would be a lie."""
    hub["post"] = _FakeResponse(status, '{"detail":"boom"}')
    proj = _project()

    with pytest.raises(ValueError, match=str(status)):
        await proj.share()

    assert proj.remote is not True
    assert [m for m, _ in hub["calls"]] == ["POST"], "a non-409 must not probe"


_ROSTER = (
    '{"status":"success","data":['
    '{"user_email":"dan@example.com","role":"owner","status":"approved"},'
    '{"user_email":"alice@example.com","role":"member","status":"approved"}]}'
)


def _member_posts(hub) -> list[str]:
    return [p for m, p in hub["calls"] if m == "POST" and p.endswith("/members")]


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_resharing_to_an_existing_member_does_not_reinvite(hub):
    """THE BUG: sharing a project again to someone who already has it failed.

    The hub answers a re-invite with ``400 User has already accepted; use
    change_role…``, which ``Project.share`` raised — so the Share dialog, which
    grants on every share, refused to send the note to someone who already had
    the course. An existing member already holds what this call grants.
    """
    hub["get"] = _FakeResponse(200, _ROSTER)
    proj = _project()

    assert await proj.share(invitees=[ShareInvitee(email="Alice@Example.com")]) is proj
    assert _member_posts(hub) == [], "an existing member must not be re-invited (case-insensitively)"


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_resharing_still_invites_the_people_who_are_new(hub):
    """The roster read skips existing members only — a new person is still invited."""
    hub["get"] = _FakeResponse(200, _ROSTER)
    proj = _project()

    await proj.share(
        invitees=[ShareInvitee(email="alice@example.com"), ShareInvitee(email="grace@example.com")]
    )
    posts = _member_posts(hub)
    # The new person gets one project invite (the hub threads it into the 1:1
    # conversation); the existing member gets nothing.
    assert [p for p in posts if p.startswith("/graph/project/")] == [
        f"/graph/project/{proj.id}/members"
    ], "exactly one project invite: the new person"
    assert not [p for p in posts if p.startswith("/graph/conversation/")]


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_after_an_invite_the_local_roster_is_the_hubs(hub):
    """The sender's own member list used to stay as it was before the invite: the hub counted the
    new person (a repeat answered ``already_member``) while the project page did not list them."""
    hub["get"] = _FakeResponse(200, _ROSTER)
    proj = _project()
    assert not proj.members

    await proj.share(invitees=[ShareInvitee(email="grace@example.com")])

    assert sorted(m.get("email") for m in proj.members) == ["alice@example.com", "dan@example.com"]


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_sharing_a_project_tells_the_hub_where_its_own_repository_is(hub):
    """The hub drops ``git_origin`` from the create body (server-owned), so a project whose files live
    in its own git repository reached the hub with no origin at all. The owner names it through the
    project's ``git_origin`` action instead."""
    from flow_sdk.builtin.git_origin import GitOrigin

    proj = _project()
    proj.origin = GitOrigin(provider="github", owner="acme", name="course", branch="main", rel_path=".")

    await proj.share()

    assert ("POST", f"/graph/project/{proj.id}/git_origin") in hub["calls"]


_HOSTED = '{"status":"success","data":{"repo":"git_repo-1a2b3c4d-1111-4111-8111-111111111111"}}'


def _file_origin_project(tmp_path: Path) -> Project:
    """A clean, pushed checkout whose remote is a bare repository on this disk."""
    remote, folder = tmp_path / "remote.git", tmp_path / "course"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(folder)], check=True)
    (folder / "lesson.md").write_text("# Lesson\n")
    for args in (
        ["remote", "add", "origin", remote.as_uri()],
        ["add", "-A"],
        ["-c", "user.name=a", "-c", "user.email=a@x", "commit", "-qm", "first"],
        ["push", "-qu", "origin", "main"],
    ):
        subprocess.run(["git", *args], cwd=folder, check=True)
    return Project(name=unique_project_name("share-file-origin"), fs_storage_mount_path=str(folder))


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_a_project_whose_repository_is_not_on_github_is_published_to_its_hub_repo(hub, tmp_path, monkeypatch):
    """The hub names only GitHub repositories to members, so any other one travels as the project's hub-hosted copy."""
    published: list[Path] = []

    async def fake_sync(*, checkout, **_kwargs):
        published.append(checkout)
        return SimpleNamespace(came_home=[])

    monkeypatch.setattr(hub_repo_sync, "sync_project_with_hub", fake_sync)
    monkeypatch.setattr(Project, "_hub_mirror", staticmethod(lambda *_args: SimpleNamespace()))
    hub["post"] = _FakeResponse(200, _HOSTED)
    proj = _file_origin_project(tmp_path)

    await proj.share()

    assert published == [Path(proj.fs_storage_mount_path)]
    assert proj.remote is True
    assert ("POST", f"/graph/project/{proj.id}/git_origin") not in hub["calls"]


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_a_share_whose_files_did_not_reach_the_hub_invites_nobody_and_stays_unlinked(hub, tmp_path, monkeypatch):
    """The hub announces the new row, which marks it linked here, before the files are pushed."""
    proj = _file_origin_project(tmp_path)
    await proj.save()

    async def announced_then_refused(**_kwargs):
        await Project.mirror_from_hub({"id": proj.id, "name": proj.name})
        assert (await Project.get_one({"id": proj.id})).remote is True
        raise AssetPublishError(AssetPublishCode.HUB_PUBLISH_FAILED, "offline")

    monkeypatch.setattr(hub_repo_sync, "sync_project_with_hub", announced_then_refused)
    monkeypatch.setattr(Project, "_hub_mirror", staticmethod(lambda *_args: SimpleNamespace()))
    hub["post"] = _FakeResponse(200, _HOSTED)

    with pytest.raises(AssetPublishError, match="offline"):
        await proj.share(invitees=[ShareInvitee(email="grace@example.com")])

    assert _member_posts(hub) == []
    assert (await Project.get_one({"id": proj.id})).remote is not True


# do not increase timeout without approval
@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_linking_for_one_asset_publishes_no_project_files(hub, tmp_path, monkeypatch):
    """``flow record share --link-project`` commits and publishes its asset after the link, so work not yet
    committed is no obstacle to it."""
    from flow_sdk.builtin.asset_sharing import _link_project

    async def publishable(_project, _actor):
        return None

    monkeypatch.setattr("flow_sdk.app.actions.project_publish.assert_project_publishable", publishable)
    proj = _file_origin_project(tmp_path)
    (Path(proj.fs_storage_mount_path) / "new.md").write_text("# Not committed\n")

    await _link_project(proj, None)

    assert (await Project.get_one({"id": proj.id})).remote is True
    assert ("POST", f"/graph/project/{proj.id}/hosted_repo") not in hub["calls"]
