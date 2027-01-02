"""HTTP-action coverage for ``AgenticProcess`` — the actions that had only
DEEP_TESTING or no coverage.

Every test drives the documented action surface
(``docs/interface/agentic-process.md``) through the in-process FastAPI app —
real entity, real dispatch — asserting the README invariants and each action's
envelope + core payload. No mocks of the system under test; the only monkeypatch
is the fake-argv CLI seam used to keep the headless drain cheap (no real claude).

Covered here:
  * ``set-visible`` invariant — flips ``visible`` only, never ``pty_mode`` (both
    directions) — README Rule 1.
  * queue family — ``enqueue`` / ``dequeue`` / ``clear-queue`` / ``set-queue-enabled``.
  * ``input`` / ``submit`` — headless staged-queue vs nothing-staged error.
  * ``fork`` — child gets a fresh id, ``fork_session_id`` baked, workdir inherited.
  * ``self-restart`` — ``{scheduled:true}`` + a ``worker.restarted`` entity event.
  * dark reads — ``input-dir`` / ``os-status`` /
    ``list-embedded-assets`` / ``transcript`` (plan|prompts|full) / ``get-plan`` /
    ``get-history`` / ``restart-info`` / ``cmd-line`` / ``add-dir`` / ``remove-dir``.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.cli_drivers.claude.stream_worker import (
    ClaudeCLIStreamWorker,
)
from flow_sdk.builtin.artifact import Artifact
from flow_sdk.builtin.deployment import Deployment
from flow_sdk.builtin.project import Project
from flow_sdk.responses.response import ApiResponse, ApiResponseStatus
from tests.api.conftest import (
    create_agentic_process,
    default_compute_node_id,
    get_agentic_process,
)
from tests.utils.fake_cli import fake_stream_argv, patch_build_spawn

# do not increase timeout without approval
pytestmark = [pytest.mark.timeout(30), pytest.mark.usefixtures("usable_claude_source")]


# ---------------------------------------------------------------------------
# set-visible invariant (README Rule 1)
# ---------------------------------------------------------------------------



def _shown_without_key(stored: dict) -> dict:
    """A shown page is stored with the state key its opener minted; the caller's copy has none."""
    assert stored.get("state_key"), "a shown page is stored with its state key"
    return {k: v for k, v in stored.items() if k != "state_key"}


@pytest.mark.asyncio
async def test_set_visible_flips_visible_only_both_directions(bootstrapped_client, user):
    """``set-visible`` mutates ``visible`` and NEVER ``pty_mode`` — both ways."""
    # Start headless-and-hidden: visible=False, pty_mode=False.
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    base = f"/api/v1/graph/agentic_process/{pid}"

    # Show the tab. visible → True, pty_mode stays False (transport untouched).
    resp = await bootstrapped_client.post(f"{base}/set-visible", json={"visible": True})
    assert resp.status_code == 200, resp.text
    assert ApiResponse(**resp.json()).data == {"id": pid, "visible": True}
    row = await get_agentic_process(bootstrapped_client, pid)
    assert row["visible"] is True
    assert row["pty_mode"] is False, "set-visible must not touch pty_mode"

    # Hide it again. visible → False, pty_mode STILL False.
    resp = await bootstrapped_client.post(f"{base}/set-visible", json={"visible": False})
    assert resp.status_code == 200, resp.text
    row = await get_agentic_process(bootstrapped_client, pid)
    assert row["visible"] is False
    assert row["pty_mode"] is False


@pytest.mark.asyncio
async def test_set_visible_does_not_touch_pty_mode_true(bootstrapped_client, user):
    """The other quadrant: a PTY-transport process hidden then shown keeps pty_mode=True."""
    pid = await create_agentic_process(bootstrapped_client, visible=True, pty_mode=True)
    base = f"/api/v1/graph/agentic_process/{pid}"

    await bootstrapped_client.post(f"{base}/set-visible", json={"visible": False})
    row = await get_agentic_process(bootstrapped_client, pid)
    assert row["visible"] is False
    assert row["pty_mode"] is True, "set-visible must not touch pty_mode"


@pytest.mark.asyncio
async def test_show_view_resolves_a_screen_and_persists_it(bootstrapped_client, user):
    """`flow show view` — the SCREEN form, the one that needs no entity.

    The address survives onto `last_shown` as the frontend's own dock fields, so
    the client builds its DockPointer without re-parsing a URL.
    """
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    base = f"/api/v1/graph/agentic_process/{pid}"

    resp = await bootstrapped_client.post(f"{base}/show", json={"view": "assets/list/skill"})
    assert resp.status_code == 200, resp.text
    shown = ApiResponse(**resp.json()).data["value"]
    assert shown["kind"] == "dock"
    assert shown["view_type"] == "assets"
    assert shown["pointer"] == "list/skill"
    assert shown["page"] == "desk"

    row = await get_agentic_process(bootstrapped_client, pid)
    assert row["context_data"]["last_shown"] == shown


@pytest.mark.asyncio
async def test_show_url_opens_a_web_page_in_the_display(bootstrapped_client, user):
    """`flow show url` — an agent opens a docs page in a tab beside the chat.

    The display already renders a `url` target (a web-app tab keyed by the URL);
    the show action just never accepted one, so an agent that wanted to open a
    page had to hand-encode a `web-app/url/<base64>` dock address.
    """
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    base = f"/api/v1/graph/agentic_process/{pid}"

    resp = await bootstrapped_client.post(f"{base}/show", json={"url": "https://metallb.io/installation/"})
    assert resp.status_code == 200, resp.text
    shown = ApiResponse(**resp.json()).data["value"]
    assert shown == {"kind": "url", "url": "https://metallb.io/installation/"}
    row = await get_agentic_process(bootstrapped_client, pid)
    assert row["context_data"]["last_shown"] == shown


@pytest.mark.asyncio
@pytest.mark.parametrize("how, keyed", [("url", True), ("link", False)])
async def test_a_page_on_this_computer_gets_a_key_from_the_agent_that_shows_it_not_from_a_click(
    bootstrapped_client, user, how, keyed
):
    process = await AgenticProcess(name="shows a dev server").save(user.typeid)
    url = "http://localhost:59987/"
    await bootstrapped_client.post(f"/api/v1/graph/agentic_process/{process.id}/show", json={how: url})
    shown = (await AgenticProcess.get_by_id(process.id)).context_data["last_shown"]
    assert (shown["url"], bool(shown.get("state_key"))) == (url, keyed)


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["ftp://example.com/x", "/etc/passwd", "https://"])
async def test_show_url_refuses_what_is_not_a_web_page(bootstrapped_client, user, url):
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    resp = await bootstrapped_client.post(f"/api/v1/graph/agentic_process/{pid}/show", json={"url": url})
    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_show_app_addresses_the_artifact_and_derives_the_runtime(bootstrapped_client, user):
    """`flow show app` — the form that had no caller until now.

    The resolver has always accepted `artifact_id`, but only artifact REGISTRATION
    ever passed it, so an agent that built an app in one turn could re-show it in a
    later turn only by its port. That is exactly the stale-port-as-identity failure
    `_app_payload` derives the runtime to avoid: the port belongs to whichever dev
    server happens to be up, the ARTIFACT is the app.

    With no endpoint serving it the app is `unbuilt` — a real answer, and the
    one that proves the runtime is derived rather than supplied.
    """
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    base = f"/api/v1/graph/agentic_process/{pid}"

    created = await bootstrapped_client.post(
        "/api/v1/graph/artifact", json={"name": "vibe app", "kind": "application.web"}
    )
    assert created.status_code == 200, created.text
    artifact_id = ApiResponse(**created.json()).data["id"]

    resp = await bootstrapped_client.post(f"{base}/show", json={"artifact_id": artifact_id})
    assert resp.status_code == 200, resp.text
    shown = ApiResponse(**resp.json()).data["value"]
    assert shown["kind"] == "app"
    assert shown["artifact_id"] == artifact_id
    assert shown["typeid"] == f"artifact-{artifact_id}"
    assert shown["runtime"] == "unbuilt"
    # No port is invented for an app that has no dev server.
    assert "port" not in shown

    row = await get_agentic_process(bootstrapped_client, pid)
    assert _shown_without_key(row["context_data"]["last_shown"]) == shown


@pytest.mark.asyncio
async def test_show_app_rejects_a_bad_artifact_id(bootstrapped_client, user):
    """400 for a malformed id, 404 for a well-formed one naming nothing — the same
    split every other show form uses, so the CLI's exit codes stay meaningful."""
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    base = f"/api/v1/graph/agentic_process/{pid}"

    bad = await bootstrapped_client.post(f"{base}/show", json={"artifact_id": "not-an-id"})
    assert bad.status_code == 400, bad.text

    missing = await bootstrapped_client.post(
        f"{base}/show", json={"artifact_id": "6ba7b810-9dad-41d1-80b4-00c04fd430c8"}
    )
    assert missing.status_code == 200, missing.text
    assert ApiResponse(**missing.json()).data["exit_code"] == 4

    row = await get_agentic_process(bootstrapped_client, pid)
    assert "last_shown" not in (row.get("context_data") or {})


async def test_show_view_carries_query_options(bootstrapped_client, user):
    """Options ride the address, so `search?q=…` reaches the screen intact."""
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    base = f"/api/v1/graph/agentic_process/{pid}"

    resp = await bootstrapped_client.post(f"{base}/show", json={"view": "search?q=dock-address"})
    assert resp.status_code == 200, resp.text
    shown = ApiResponse(**resp.json()).data["value"]
    assert shown["view_type"] == "search"
    assert shown["options"] == {"q": "dock-address"}


@pytest.mark.parametrize(
    "address",
    ["nonsense", "skills", "helpdesk"],
    ids=["unknown-view", "not-addressable", "pointer-required"],
)
async def test_show_view_rejects_a_bad_address_with_400(bootstrapped_client, user, address):
    """Validation happens before anything is emitted — nothing lands on the stack."""
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    base = f"/api/v1/graph/agentic_process/{pid}"

    resp = await bootstrapped_client.post(f"{base}/show", json={"view": address})
    assert resp.status_code == 400, resp.text

    row = await get_agentic_process(bootstrapped_client, pid)
    assert "last_shown" not in (row.get("context_data") or {})


async def test_show_last_shown_survives_stale_process_save(bootstrapped_client, user):
    """A transcript/status save from an older AP object must not wipe display focus."""
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    base = f"/api/v1/graph/agentic_process/{pid}"
    stale = await AgenticProcess.get_by_id(pid)
    assert stale is not None
    assert "last_shown" not in (stale.context_data or {})

    resp = await bootstrapped_client.post(f"{base}/show", json={"port": 3000})
    assert resp.status_code == 200, resp.text
    shown = ApiResponse(**resp.json()).data["value"]
    assert shown["kind"] == "app"

    row = await get_agentic_process(bootstrapped_client, pid)
    assert _shown_without_key(row["context_data"]["last_shown"]) == shown

    stale.status_report = {"kind": "process_status", "status": "ready"}
    await stale.save()

    row = await get_agentic_process(bootstrapped_client, pid)
    assert _shown_without_key(row["context_data"]["last_shown"]) == shown
    assert row["status_report"] == stale.status_report


@pytest.mark.asyncio
async def test_show_appends_display_stack_with_dedupe(bootstrapped_client, user):
    """Each `flow show` APPENDS to ``context_data.display_stack`` (newest last,
    stamped ``shown_at``); ``last_shown`` mirrors the newest TARGET; re-showing a
    target moves it to the end with a fresh timestamp instead of duplicating."""
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    base = f"/api/v1/graph/agentic_process/{pid}"

    r1 = ApiResponse(**(await bootstrapped_client.post(f"{base}/show", json={"port": 3000})).json()).data["value"]
    r2 = ApiResponse(**(await bootstrapped_client.post(f"{base}/show", json={"port": 4000})).json()).data["value"]

    row = await get_agentic_process(bootstrapped_client, pid)
    stack = row["context_data"]["display_stack"]
    assert len(stack) == 2, "two distinct shows → two entries"
    assert all("shown_at" in e for e in stack), "every entry is timestamped"
    # Each entry is the target payload plus shown_at, newest last.
    assert {k: stack[0][k] for k in r1} == r1
    assert {k: stack[1][k] for k in r2} == r2
    # last_shown is the newest TARGET (no shown_at leak).
    assert _shown_without_key(row["context_data"]["last_shown"]) == r2
    assert "shown_at" not in row["context_data"]["last_shown"]
    # The backend decided where it is presented (``tab.show_placement``): this
    # process has no open tab, so there is nothing to pin into or sit beside.
    placement = dict(row["context_data"]["show_placement"])
    cause = placement.pop("cause")
    assert (cause["actor"], cause["trigger"], cause["source"]) == ("session", "show", f"agentic_process-{pid}")
    assert placement == {
        "tab_id": None,
        "host": False,
        "project_id": row.get("project_id"),
    }

    # Re-show the SAME target → dedup: still 2 entries, timestamp refreshed.
    prev = stack[1]["shown_at"]
    await bootstrapped_client.post(f"{base}/show", json={"port": 4000})
    row = await get_agentic_process(bootstrapped_client, pid)
    stack2 = row["context_data"]["display_stack"]
    assert len(stack2) == 2, "consecutive identical target must not duplicate"
    assert stack2[1]["shown_at"] >= prev

    # Re-show an EARLIER target → it moves to the end; still one entry per target.
    await bootstrapped_client.post(f"{base}/show", json={"port": 3000})
    row = await get_agentic_process(bootstrapped_client, pid)
    stack3 = row["context_data"]["display_stack"]
    assert [{k: e[k] for k in r1} for e in stack3] == [r2, r1], "a repeat moves to the end, never duplicates"


@pytest.mark.asyncio
async def test_trailing_show_survives_stale_turn_save(bootstrapped_client, user):
    """Regression: a `flow show` with a stale whole-row save AFTER it must survive.

    The real vibe sequence that lost a skill: `flow show` #1 (a dashboard), then
    the worker turn loads the AP (in-memory display_stack=[dashboard]), then
    `flow show` #2 (a skill) appends, then the turn ends and saves the stale
    object. Because show #2 was the LAST show there is no later `on_show` to
    repair it, so the stale save must not clobber it.
    """
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)

    # show 1 — a fresh object (the CLI /show action path)
    s1 = await AgenticProcess.get_by_id(pid)
    await s1.on_show({"kind": "vfs", "path": "/ws/dashboard.html"})

    # worker turn begins — loads the AP AFTER show 1 (holds display_stack=[dashboard])
    turn_obj = await AgenticProcess.get_by_id(pid)
    assert "display_stack" in (turn_obj.context_data or {})

    # show 2 — the skill, via another fresh object
    s2 = await AgenticProcess.get_by_id(pid)
    await s2.on_show({"kind": "entity", "typeid": "skill-abc", "type": "skill", "id": "abc"})

    # worker turn ends — the stale turn object saves status/session bookkeeping
    turn_obj.status = "running"
    await turn_obj.save()

    row = await get_agentic_process(bootstrapped_client, pid)
    entries = [e.get("path") or e.get("type") for e in row["context_data"]["display_stack"]]
    assert "skill" in entries, f"trailing show clobbered by stale turn save: {entries}"
    assert row["context_data"]["last_shown"].get("type") == "skill"


@pytest.mark.asyncio
async def test_show_files_no_bookmark(bootstrapped_client, user):
    """A `flow show` is not a bookmark. Shows used to auto-file into an
    `Auto / <type> / item` favorites tree; that feature is gone (bookmarks are
    only what the user starred), so a show must leave the bookmark table alone."""
    from flow_sdk.builtin.bookmark import Bookmark

    before = {b.id for b in await Bookmark.get_all({})}
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    await (await AgenticProcess.get_by_id(pid)).on_show({
        "kind": "entity", "typeid": "markdown-m1", "type": "markdown", "id": "m1",
        "path": "/ws/proj/docs/release-notes.md",
    })
    after = {b.id for b in await Bookmark.get_all({})}
    assert after == before, f"flow show minted bookmark rows: {after - before}"


@pytest.mark.asyncio
async def test_on_show_unions_concurrent_appends(bootstrapped_client, user):
    """``on_show`` is read-modify-write against the freshest stack, so two
    independent process objects showing different targets don't lose each other."""
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)

    a = await AgenticProcess.get_by_id(pid)
    b = await AgenticProcess.get_by_id(pid)
    assert a is not None and b is not None
    await a.on_show({"kind": "vfs", "path": "/tmp/a.txt"})
    await b.on_show({"kind": "vfs", "path": "/tmp/b.txt"})

    row = await get_agentic_process(bootstrapped_client, pid)
    paths = [e.get("path") for e in row["context_data"]["display_stack"]]
    assert "/tmp/a.txt" in paths and "/tmp/b.txt" in paths, "neither concurrent append is lost"


@pytest.mark.asyncio
async def test_register_webapp_artifact_attaches_to_project_and_shows(bootstrapped_client, user, tmp_path):
    project = Project(name="app-proj", fs_storage_mount_path=str(tmp_path))
    await project.save()
    from flow_sdk.core import app_ports

    # Free ports, not literals: a registration is checked against what really listens on its port.
    first_port, second_port = app_ports.free_port(), app_ports.free_port()
    app_dir = tmp_path / "frontend"
    app_dir.mkdir()
    pid = await create_agentic_process(
        bootstrapped_client,
        visible=False,
        pty_mode=False,
        workdir=str(tmp_path),
        project_id=project.id,
    )
    base = f"/api/v1/graph/agentic_process/{pid}"

    resp = await bootstrapped_client.post(
        f"{base}/register-webapp-artifact",
        json={
            "name": "Frontend",
            "path": str(app_dir),
            "port": str(first_port),
            "start_cmd": "npm run dev",
            "health": "/",
            "show": True,
        },
    )
    assert resp.status_code == 200, resp.text
    data = ApiResponse(**resp.json()).data
    artifact = data["artifact"]
    deployment = data["deployment"]
    assert artifact["kind"] == "application.web"
    assert artifact["origin"] == {
        "kind": "local",
        "base": str(tmp_path),
        "rel_path": "frontend",
    }
    assert "kind" not in deployment, "what a placement places is its parent; no kind is stored"
    assert deployment["artifact_id"] == artifact["id"]
    # The port is a fact about what the placement EXPOSES, not a label on it.
    assert deployment["provider_labels"] == {}
    [dev] = data["endpoints"]
    assert dev["backend"] == {"type": "proxy", "port": first_port, "start_cmd": "npm run dev", "health": "/"}
    assert dev["artifact_id"] == artifact["id"]
    assert dev["parent_type_id"] == f"deployment-{deployment['id']}"
    assert dev["protocol"]["spec_kind"] == "web.app"
    assert dev["subkind"] == "app", "a web app's endpoint is for people to use"
    # A web app is something the run PRODUCED, so it carries the same provenance
    # edge `register-artifact` stamps. Without it the app is invisible to
    # `artifacts` (a match on `generated_by`), and "everything this run
    # produced" silently omitted every app the run built.
    assert artifact["generated_by"] == f"agentic_process-{pid}"
    produced = await bootstrapped_client.get(f"{base}/artifacts")
    assert [row["id"] for row in produced.json()["data"]["artifacts"]] == [artifact["id"]]
    # The pin is the APP, not the port: a port is one of two ways to reach it
    # and changes between runs, while the artifact id stays true. Runtime is
    # derived from the companions — dev here, since there is no build output.
    assert data["shown"] == {
        "kind": "app",
        "artifact_id": artifact["id"],
        "typeid": f"artifact-{artifact['id']}",
        "name": "Frontend",
        "runtime": "dev",
        "endpoint_id": dev["id"],
        "route": dev["route"],
    }
    assert dev["backend"]["type"] == "proxy", "a dev server is loaded at its own origin"
    # No dist/ in this app yet, so nothing to serve statically.

    row = await get_agentic_process(bootstrapped_client, pid)
    shown = row["context_data"]["last_shown"]
    assert shown.pop("state_key"), "the page opens unasked"
    assert shown == data["shown"]

    listed = await bootstrapped_client.post(f"{base}/webapp-artifacts", json={})
    listed_data = ApiResponse(**listed.json()).data
    assert [item["id"] for item in listed_data["artifacts"]] == [artifact["id"]]
    assert [e["id"] for e in listed_data["artifacts"][0]["endpoints"]] == [dev["id"]]

    # Kind filters honor exact-or-descendant ontology semantics (the artifact's kind — a placement has none).
    artifact_entity = await Artifact.get_by_id(artifact["id"])
    assert artifact_entity is not None
    artifact_entity.kind = "application.web.react"
    await artifact_entity.save(notify=False)
    descendant_list = await bootstrapped_client.post(f"{base}/webapp-artifacts", json={})
    descendant_data = ApiResponse(**descendant_list.json()).data
    assert [item["id"] for item in descendant_data["artifacts"]] == [artifact["id"]]
    assert [e["id"] for e in descendant_data["artifacts"][0]["endpoints"]] == [dev["id"]]

    update = await bootstrapped_client.post(
        f"{base}/register-webapp-artifact",
        json={
            "name": "Frontend",
            "path": str(app_dir),
            "port": str(second_port),
            "start_cmd": f"npm run dev -- --port {second_port}",
            "show": False,
        },
    )
    updated_data = ApiResponse(**update.json()).data
    updated = updated_data["artifact"]
    assert updated["id"] == artifact["id"]
    assert updated_data["deployment"]["id"] == deployment["id"]
    # The same endpoint row moves to the new port — updated, never forked.
    [moved] = updated_data["endpoints"]
    assert moved["id"] == dev["id"]
    assert moved["backend"]["port"] == second_port
    # Backfill, never reassign — converging on an existing row leaves the run
    # that actually built the app as its producer.
    assert updated["generated_by"] == artifact["generated_by"]


@pytest.mark.asyncio
async def test_register_webapp_artifact_serves_built_output_as_a_static_endpoint(bootstrapped_client, user, tmp_path):
    """Built output is a `static` endpoint of the project's placement, beside the dev server.

    Artifact (source) → Deployment (placement) → ServiceEndpoints (what it answers
    on) — one app, and re-registering updates the same rows rather than forking.
    """
    from flow_sdk.builtin.service_endpoint import ServiceEndpoint

    project = Project(name="served-proj", fs_storage_mount_path=str(tmp_path))
    await project.save()
    app_dir = tmp_path / "todo"
    (app_dir / "dist").mkdir(parents=True)
    (app_dir / "dist" / "index.html").write_text("<html><body>todo</body></html>")
    pid = await create_agentic_process(
        bootstrapped_client,
        visible=False,
        pty_mode=False,
        workdir=str(tmp_path),
        project_id=project.id,
    )
    base = f"/api/v1/graph/agentic_process/{pid}"

    resp = await bootstrapped_client.post(
        f"{base}/register-webapp-artifact",
        json={"name": "Todo", "path": str(app_dir), "port": "3400", "show": True},
    )
    assert resp.status_code == 200, resp.text
    data = ApiResponse(**resp.json()).data
    artifact = data["artifact"]
    by_type = {e["backend"]["type"]: e for e in data["endpoints"]}

    # dist/ was discovered without being named in the request.
    assert by_type["static"]["backend"]["root"] == str(app_dir / "dist")
    assert by_type["proxy"]["backend"]["port"] == 3400
    assert {e["artifact_id"] for e in data["endpoints"]} == {artifact["id"]}

    # Both runtimes exist; a live port wins for display, and served is still offered.
    assert data["shown"]["runtime"] == "dev"

    # The static endpoint actually serves the build.
    static = by_type["static"]
    assert static["id"] == by_type["proxy"]["id"], "the build and the dev server are two routes of ONE proxy"
    page = await bootstrapped_client.get(f"/api/v1/graph/service_endpoint/{static['id']}/service/{static['route']}/")
    assert page.status_code == 200 and "todo" in page.text

    # Re-registering updates the same rows rather than forking them.
    again = await bootstrapped_client.post(
        f"{base}/register-webapp-artifact",
        json={"name": "Todo", "path": str(app_dir), "port": "3401", "dist": "dist", "show": False},
    )
    address = lambda e: (e["id"], e["route"])  # noqa: E731
    again_at = {e["backend"]["type"]: address(e) for e in ApiResponse(**again.json()).data["endpoints"]}
    assert again_at == {t: address(e) for t, e in by_type.items()}
    assert again_at["static"][1] == "Todo" and again_at["proxy"][1] != "Todo", "each runtime its own mount"
    proxy = await ServiceEndpoint.get_by_id(static["id"])
    assert len(proxy.backend.routes) == 2 and proxy.backend.routes[again_at["proxy"][1]].backend.port == 3401

    # An app named the same as another must still save: name is a label, not an identity.
    other_dir = tmp_path / "todo-two"
    (other_dir / "dist").mkdir(parents=True)
    (other_dir / "dist" / "index.html").write_text("<html><body>two</body></html>")
    twin = await bootstrapped_client.post(
        f"{base}/register-webapp-artifact",
        json={"name": "Todo", "path": str(other_dir), "port": "3402", "show": False},
    )
    assert twin.status_code == 200, twin.text
    twin_at = {address(e) for e in ApiResponse(**twin.json()).data["endpoints"]}
    assert len(twin_at) == 2 and not (twin_at & set(again_at.values())), "the twin mounts beside it, never on it"


@pytest.mark.asyncio
async def test_registering_without_a_port_yields_a_served_app(bootstrapped_client, user, tmp_path):
    """An app Flowpad serves itself has no dev server, so it has no `proxy` endpoint.

    This is the shape that lets a generated app use the SDK: served from our own
    origin, it is handed the API origin and the session cookies. Minting a dev
    endpoint for a port nobody is listening on would make the display derive
    `dev` and point at nothing.
    """

    project = Project(name="served-only-proj", fs_storage_mount_path=str(tmp_path))
    await project.save()
    app_dir = tmp_path / "task-manager"
    app_dir.mkdir()
    (app_dir / "index.html").write_text("<html><body>tasks</body></html>")
    pid = await create_agentic_process(
        bootstrapped_client,
        visible=False,
        pty_mode=False,
        workdir=str(tmp_path),
        project_id=project.id,
    )

    resp = await bootstrapped_client.post(
        f"/api/v1/graph/agentic_process/{pid}/register-webapp-artifact",
        json={"name": "Task Manager", "path": str(app_dir), "show": True},
    )
    assert resp.status_code == 200, resp.text
    data = ApiResponse(**resp.json()).data

    assert data["artifact"]["kind"] == "application.web"
    [served] = data["endpoints"]
    assert served["backend"] == {"type": "static", "root": str(app_dir)}

    # The display resolves to the served runtime, with no port to point at.
    assert data["shown"]["kind"] == "app"
    assert data["shown"]["runtime"] == "served"
    assert "port" not in data["shown"]

    # `flow show entity artifact-<id>` shows the same app, not an entity with no editor.
    from flow_sdk.core.display_target import resolve_display_target

    by_typeid = await resolve_display_target(typeid=data["shown"]["typeid"])
    assert (by_typeid["kind"], by_typeid["runtime"]) == ("app", "served")


@pytest.mark.asyncio
async def test_a_malformed_port_is_still_rejected(bootstrapped_client, user, tmp_path):
    """Omitting the port is now legal; sending a bad one is still an error —
    otherwise a typo would silently downgrade an app to served-only."""
    project = Project(name="bad-port-proj", fs_storage_mount_path=str(tmp_path))
    await project.save()
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    pid = await create_agentic_process(
        bootstrapped_client, visible=False, pty_mode=False, workdir=str(tmp_path), project_id=project.id
    )

    resp = await bootstrapped_client.post(
        f"/api/v1/graph/agentic_process/{pid}/register-webapp-artifact",
        json={"name": "App", "path": str(app_dir), "port": "not-a-port", "show": False},
    )
    assert resp.status_code == 400
    assert ApiResponse(**resp.json()).status == ApiResponseStatus.FAIL.value


@pytest.mark.asyncio
async def test_static_app_folder_is_its_own_build_output(bootstrapped_client, user, tmp_path):
    """A static app has no build step: the registered folder IS the deliverable.

    `flow app open` discovers static apps by finding index.html and registers
    that directory, so requiring a nested dist/ would deny a delivery companion
    to exactly the apps that need no work to serve.
    """
    project = Project(name="static-proj", fs_storage_mount_path=str(tmp_path))
    await project.save()
    app_dir = tmp_path / "static-todo"
    app_dir.mkdir()
    (app_dir / "index.html").write_text("<html><body>static todo</body></html>")
    pid = await create_agentic_process(
        bootstrapped_client,
        visible=False,
        pty_mode=False,
        workdir=str(tmp_path),
        project_id=project.id,
    )

    resp = await bootstrapped_client.post(
        f"/api/v1/graph/agentic_process/{pid}/register-webapp-artifact",
        json={"name": "Static Todo", "path": str(app_dir), "port": "8123", "show": False},
    )
    assert resp.status_code == 200, resp.text
    served = [e for e in ApiResponse(**resp.json()).data["endpoints"] if e["backend"]["type"] == "static"]
    assert [e["backend"]["root"] for e in served] == [str(app_dir)]


@pytest.mark.asyncio
async def test_register_webapp_artifact_stamps_git_origin(bootstrapped_client, user, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True, capture_output=True)
    repo = tmp_path / "repo"
    subprocess.run(["git", "clone", "-q", remote.resolve().as_uri(), str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "checkout", "-q", "-b", "feature/webapp"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.test"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    app_dir = repo / "frontend"
    app_dir.mkdir()
    (app_dir / "index.html").write_text("hello from git webapp\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "webapp"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "feature/webapp"], cwd=repo, check=True, capture_output=True)

    project = Project(name="git-webapp", fs_storage_mount_path=str(repo))
    await project.save()
    pid = await create_agentic_process(
        bootstrapped_client,
        visible=False,
        pty_mode=False,
        workdir=str(repo),
        project_id=project.id,
    )

    resp = await bootstrapped_client.post(
        f"/api/v1/graph/agentic_process/{pid}/register-webapp-artifact",
        json={
            "name": "Git Frontend",
            "path": str(app_dir),
            "port": "3302",
            "show": False,
        },
    )
    assert resp.status_code == 200, resp.text
    artifact = ApiResponse(**resp.json()).data["artifact"]
    assert artifact["origin"]["kind"] == "git"
    assert artifact["origin"]["provider"] == "file"
    assert artifact["origin"]["branch"] == "feature/webapp"
    assert artifact["origin"]["rel_path"] == "frontend"


# ---------------------------------------------------------------------------
# Prompt queue family
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_queue_enqueue_dequeue_clear_and_enabled(bootstrapped_client, user):
    pid = await create_agentic_process(bootstrapped_client, pty_mode=False)
    base = f"/api/v1/graph/agentic_process/{pid}"

    # Disable the queue up front so the auto-drain (scheduled by enqueue) can't
    # pop + run entries out from under the assertions — we're testing the queue
    # mechanics, not the drain.
    re = await bootstrapped_client.post(f"{base}/set-queue-enabled", json={"enabled": False})
    assert ApiResponse(**re.json()).data["enabled"] is False

    # enqueue — prompt is required.
    bad = await bootstrapped_client.post(f"{base}/enqueue", json={})
    assert ApiResponse(**bad.json()).status == ApiResponseStatus.FAIL.value

    # enqueue two entries; both persist (queue disabled → no drain).
    r1 = await bootstrapped_client.post(f"{base}/enqueue", json={"prompt": "one"})
    assert r1.status_code == 200, r1.text
    assert [e["prompt"] for e in ApiResponse(**r1.json()).data["entries"]] == ["one"]
    r2 = await bootstrapped_client.post(f"{base}/enqueue", json={"prompt": "two"})
    q2 = ApiResponse(**r2.json()).data
    assert [e["prompt"] for e in q2["entries"]] == ["one", "two"]
    first_id = q2["entries"][0]["id"]

    # dequeue by id removes exactly that entry.
    rd = await bootstrapped_client.post(f"{base}/dequeue", json={"id": first_id})
    assert rd.status_code == 200, rd.text
    assert [e["prompt"] for e in ApiResponse(**rd.json()).data["entries"]] == ["two"]

    # dequeue with neither id nor index → error.
    bad_dq = await bootstrapped_client.post(f"{base}/dequeue", json={})
    assert ApiResponse(**bad_dq.json()).status == ApiResponseStatus.FAIL.value

    # clear-queue empties entries (enabled flag preserved).
    rc = await bootstrapped_client.post(f"{base}/clear-queue")
    cleared = ApiResponse(**rc.json()).data
    assert cleared["entries"] == []
    assert cleared["enabled"] is False


@pytest.mark.asyncio
async def test_multi_entry_queue_drains_every_headless_entry(
    bootstrapped_client, user, tmp_path, monkeypatch
):
    """VIBE-005: stage 3 entries with draining OFF, then turn draining ON — all
    three must dequeue, not just the first.

    Only the ``claude`` binary is faked (the real ``ClaudeCLIStreamWorker`` /
    ``_run_turn`` / ``_turn_in_flight`` lifecycle runs); the queue-drain logic
    under test is untouched. The bug: headless ``prompt()`` returns after
    *scheduling* ``_run_turn`` (driver.py: ``asyncio.create_task``), not after
    completion, so the chained drain in ``_maybe_drain_queue``'s ``finally``
    fires while the first turn is still in flight, bails ``not_ready``, and
    nothing re-triggers a drain once the turn completes.
    """
    # A brief turn so the chain drain genuinely races an in-flight worker.
    patch_build_spawn(
        monkeypatch,
        ClaudeCLIStreamWorker,
        fake_stream_argv(
            [{"type": "result", "subtype": "success", "is_error": False, "session_id": "sid"}],
            delay_ms=50,
        ),
    )
    pid = await create_agentic_process(
        bootstrapped_client, pty_mode=False, workdir=str(tmp_path)
    )
    base = f"/api/v1/graph/agentic_process/{pid}"

    # Stage three ordered entries with draining OFF (no drain yet).
    await bootstrapped_client.post(f"{base}/set-queue-enabled", json={"enabled": False})
    staged = ["one", "two", "three"]
    for prompt in staged:
        await bootstrapped_client.post(f"{base}/enqueue", json={"prompt": prompt})

    ap = await AgenticProcess.get_one({"id": pid})
    assert [e["prompt"] for e in ap.queue.entries] == staged, "staging order lost"

    # Turn draining ON and drive the drain deterministically. Each headless
    # turn is a background ``_run_turn`` task that, on completion, schedules the
    # next drain — so await the whole cascade (worker turns + drain tasks) until
    # the queue settles. No sleeps/timeouts: this only awaits real tasks the
    # drain machinery spawns, which is finite for a finite queue.
    ap.queue.set_enabled(True)

    def _related(t: asyncio.Task) -> bool:
        if t is asyncio.current_task() or t.done():
            return False
        qual = getattr(t.get_coro(), "__qualname__", "")
        return (t.get_name() or "").startswith("claude-") or "_maybe_drain_queue" in qual

    await ap._maybe_drain_queue("enable")
    for _ in range(30):
        pending = [t for t in asyncio.all_tasks() if _related(t)]
        if not pending:
            break
        await asyncio.gather(*pending, return_exceptions=True)

    # Every staged entry should have become a turn exactly once, in order.
    assert ap.queue.entries == [], (
        "queue stranded after the first headless turn: "
        f"{[e['prompt'] for e in ap.queue.entries]}"
    )


# ---------------------------------------------------------------------------
# input / submit — headless staged-queue vs nothing-staged
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_input_stages_onto_queue_headless(bootstrapped_client, user):
    """``input`` on a cold/headless process stages onto the PERSISTED queue."""
    pid = await create_agentic_process(bootstrapped_client, pty_mode=False)
    base = f"/api/v1/graph/agentic_process/{pid}"
    await bootstrapped_client.post(f"{base}/set-queue-enabled", json={"enabled": False})

    resp = await bootstrapped_client.post(f"{base}/input", json={"text": "staged line"})
    assert resp.status_code == 200, resp.text
    data = ApiResponse(**resp.json()).data
    assert data["staged"] is True
    assert data["status"] == "queued"

    # The staged line is durable on the queue (survives a separate request).
    q = await bootstrapped_client.post(f"{base}/enqueue", json={"prompt": "second"})
    pending_drains = [
        task
        for task in asyncio.all_tasks()
        if task is not asyncio.current_task()
        and "_maybe_drain_queue" in getattr(task.get_coro(), "__qualname__", "")
    ]
    await asyncio.gather(*pending_drains, return_exceptions=True)
    prompts = [e["prompt"] for e in ApiResponse(**q.json()).data["entries"]]
    assert prompts == ["staged line", "second"]


@pytest.mark.asyncio
async def test_submit_nothing_staged_headless_fails(bootstrapped_client, user):
    """``submit`` on a headless process with an empty queue is a documented error."""
    pid = await create_agentic_process(bootstrapped_client, pty_mode=False)
    resp = await bootstrapped_client.post(
        f"/api/v1/graph/agentic_process/{pid}/submit", json={}
    )
    res = ApiResponse(**resp.json())
    assert res.status == ApiResponseStatus.FAIL.value
    assert "nothing to submit" in (res.message or "").lower()


@pytest.mark.asyncio
async def test_submit_with_staged_head_schedules_drain(
    bootstrapped_client, user, tmp_path, monkeypatch
):
    """``submit`` with a staged head commits the turn (schedules the drain)."""
    # Cheap CLI seam: emit a terminal ``result`` line then exit (no real claude).
    patch_build_spawn(
        monkeypatch,
        ClaudeCLIStreamWorker,
        fake_stream_argv(
            [{"type": "result", "subtype": "success", "is_error": False, "session_id": "fake-sid"}]
        ),
    )
    pid = await create_agentic_process(bootstrapped_client, pty_mode=False, workdir=str(tmp_path))
    base = f"/api/v1/graph/agentic_process/{pid}"

    await bootstrapped_client.post(f"{base}/input", json={"text": "go"})
    resp = await bootstrapped_client.post(f"{base}/submit", json={})
    assert resp.status_code == 200, resp.text
    assert ApiResponse(**resp.json()).data["status"] == "submitted"


# ---------------------------------------------------------------------------
# fork
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fork_creates_sibling_with_new_id_and_fork_source(bootstrapped_client, user, tmp_path):
    """``fork`` mints a NEW process id, bakes ``fork_session_id=<parent>`` into
    cli_config, and inherits the parent's workdir (README fork contract)."""
    parent_sid = str(uuid.uuid4())
    parent_id = await create_agentic_process(
        bootstrapped_client,
        session_id=parent_sid,
        workdir=str(tmp_path),
    )

    resp = await bootstrapped_client.post(
        f"/api/v1/graph/agentic_process/{parent_id}/fork", json={"visible": False}
    )
    assert resp.status_code == 200, resp.text
    child_ref = ApiResponse(**resp.json()).data
    child_id = child_ref["id"]
    assert child_id != parent_id, "fork must mint a new entity id"
    assert child_ref["type"] == "agentic_process"

    child = await get_agentic_process(bootstrapped_client, child_id)
    assert child["workdir"] == str(tmp_path), "fork inherits the parent workdir"
    assert child["session_id"] != parent_sid, "fork gets its own fresh session id"
    cli = child["cli_config"] or {}
    assert cli.get("fork_session_id") == parent_sid, "fork source baked into cli_config"
    assert cli.get("session_id") == child["session_id"]
    assert cli.get("resume") is True


# ---------------------------------------------------------------------------
# self-restart — {scheduled:true} + worker.restarted entity event
# ---------------------------------------------------------------------------


def _make_fake_claude_jsonl(session_id: str) -> Path:
    from flow_sdk.instance_settings import get_instance_settings

    projects_dir = get_instance_settings().claude_projects_dir / "test-self-restart"
    projects_dir.mkdir(parents=True, exist_ok=True)
    path = projects_dir / f"{session_id}.jsonl"
    path.write_text(
        json.dumps(
            {
                "type": "user",
                "sessionId": session_id,
                "cwd": "/tmp",
                "version": "1.0",
                "uuid": str(uuid.uuid4()),
                "timestamp": "2024-01-01T00:00:00.000Z",
                "message": {"role": "user", "content": "hi"},
            }
        )
    )
    return path


@pytest.mark.asyncio
async def test_self_restart_schedules_and_emits_worker_restarted(
    bootstrapped_client, user, bootstrap_payload, monkeypatch
):
    """``self-restart`` returns ``{scheduled:true}`` immediately and, once the
    detached restart completes, emits a ``worker.restarted`` entity event."""
    cn_id = default_compute_node_id(bootstrap_payload)
    session_id = str(uuid.uuid4())
    jsonl = _make_fake_claude_jsonl(session_id)

    # Capture the outbound entity-event boundary (the WS notification the UI
    # bridges to a terminal re-attach). We still run the real exit()+start_pty().
    emitted: list[str] = []
    orig_emit = AgenticProcess.emit_entity_event

    async def _spy(self, event, payload=None):
        emitted.append(event)
        return await orig_emit(self, event, payload)

    monkeypatch.setattr(AgenticProcess, "emit_entity_event", _spy, raising=True)

    try:
        # Post-restart state: a running shell + running process bound to the session.
        shell_resp = await bootstrapped_client.post(
            "/api/v1/graph/shell",
            json={
                "name": f"Claude - {session_id[:8]}",
                "status": "running",
                "compute_node_id": cn_id,
                "compute_node_uname": "local",
            },
        )
        shell_id = ApiResponse(**shell_resp.json()).data["id"]
        pid = await create_agentic_process(
            bootstrapped_client,
            shell_id=shell_id,
            session_id=session_id,
            status="running",
        )
        base = f"/api/v1/graph/agentic_process/{pid}"

        resp = await bootstrapped_client.post(f"{base}/self-restart", json={})
        assert resp.status_code == 200, resp.text
        sched = ApiResponse(**resp.json()).data
        assert sched["scheduled"] is True
        assert sched["id"] == pid

        # The detached restart runs out-of-band (grace + exit + start_pty). Wait
        # for the worker.restarted event it emits on success.
        deadline = time.monotonic() + 20
        while "worker.restarted" not in emitted and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        assert "worker.restarted" in emitted, (
            "self-restart must emit worker.restarted after the detached restart"
        )
    finally:
        jsonl.unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_wizard_close_entity_event_action_returns_typed_result(bootstrapped_client, user):
    pid = await create_agentic_process(
        bootstrapped_client,
        status="running",
        visible=False,
        pty_mode=False,
    )
    resp = await bootstrapped_client.post(
        f"/api/v1/graph/agentic_process/{pid}/entity-event",
        json={
            "event": "wizard.close",
            "payload": {"status": "done", "data": {"localPath": "/tmp/app"}},
        },
    )

    assert resp.status_code == 200, resp.text
    data = ApiResponse(**resp.json()).data
    assert data["status"] == "ok"
    result = data["result"]
    assert result["status"] == "done"
    assert result["data"] == {"localPath": "/tmp/app"}
    assert result["wizardId"] == pid


# ---------------------------------------------------------------------------
# Dark read actions — one envelope + core-payload assertion each
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_showing_a_port_registers_its_dev_endpoint_once(bootstrapped_client, user):
    """`flow show webapp --port N` — the port becomes an endpoint the display can hold."""
    pid = await create_agentic_process(bootstrapped_client)
    base = f"/api/v1/graph/agentic_process/{pid}"

    first = ApiResponse(**(await bootstrapped_client.post(f"{base}/show", json={"port": 5173})).json()).data["value"]
    again = ApiResponse(**(await bootstrapped_client.post(f"{base}/show", json={"port": 5173})).json()).data["value"]

    assert first["kind"] == "app" and first["runtime"] == "dev"
    assert first["typeid"] == f"service_endpoint-{first['endpoint_id']}"
    assert again["endpoint_id"] == first["endpoint_id"], "the same server is the same endpoint"
    assert (first["route"], again["route"]) == ("port-5173", "port-5173")
    direct = await bootstrapped_client.get(
        f"/api/v1/graph/service_endpoint/{first['endpoint_id']}/direct-url", params={"route": first["route"]}
    )
    assert ApiResponse(**direct.json()).data["url"] == "http://localhost:5173"


@pytest.mark.asyncio
async def test_a_dev_endpoint_is_probed_where_it_runs(bootstrapped_client, user):
    """Nothing listens on the port: the probe says so, where the browser only sees `onload`."""
    pid = await create_agentic_process(bootstrapped_client)
    answer = ApiResponse(
        **(await bootstrapped_client.post(f"/api/v1/graph/agentic_process/{pid}/show", json={"port": 1})).json()
    ).data
    # `flow show` now SAYS so: shown, but nothing answers there yet (exit 1).
    assert answer["exit_code"] == 1 and answer["verdict"] == "not_running", answer
    shown = answer["value"]

    resp = await bootstrapped_client.post(
        f"/api/v1/graph/service_endpoint/{shown['endpoint_id']}/probe", params={"route": shown["route"]}
    )

    assert resp.status_code == 200, resp.text
    probe = ApiResponse(**resp.json()).data
    assert probe["port"] == 1 and probe["reachable"] is False


@pytest.mark.asyncio
async def test_showing_a_bad_port_is_rejected(bootstrapped_client, user):
    pid = await create_agentic_process(bootstrapped_client)
    resp = await bootstrapped_client.post(f"/api/v1/graph/agentic_process/{pid}/show", json={"port": 70000})
    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_input_dir_returns_abs_path_and_compute_node(bootstrapped_client, user):
    pid = await create_agentic_process(bootstrapped_client)
    resp = await bootstrapped_client.get(
        f"/api/v1/graph/agentic_process/{pid}/input-dir"
    )
    assert resp.status_code == 200, resp.text
    data = ApiResponse(**resp.json()).data
    assert Path(data["abs_path"]).is_dir()
    assert Path(data["abs_path"]).parts[-2:] == ("execution", "input"), "ONE input folder: the run's execution/input"
    assert data["compute_node_id"].startswith("compute_node-")


@pytest.mark.asyncio
async def test_os_status_headline_ready_false_no_shell(bootstrapped_client, user):
    pid = await create_agentic_process(bootstrapped_client)
    resp = await bootstrapped_client.get(
        f"/api/v1/graph/agentic_process/{pid}/os-status"
    )
    assert resp.status_code == 200, resp.text
    data = ApiResponse(**resp.json()).data
    assert data["process_id"] == pid
    assert data["ready"] is False
    assert data["reason"] == "no shell linked to process"


@pytest.mark.asyncio
async def test_list_embedded_assets_empty(bootstrapped_client, user):
    pid = await create_agentic_process(bootstrapped_client)
    resp = await bootstrapped_client.get(
        f"/api/v1/graph/agentic_process/{pid}/list-embedded-assets"
    )
    assert resp.status_code == 200, resp.text
    assert ApiResponse(**resp.json()).data == {"refs": []}


@pytest.mark.asyncio
async def test_transcript_prompts_full_and_plan_no_session(bootstrapped_client, user):
    """With no session/transcript the three transcript sub-paths return their
    documented empty envelopes (never a 404)."""
    pid = await create_agentic_process(bootstrapped_client)
    base = f"/api/v1/graph/agentic_process/{pid}"

    rp = await bootstrapped_client.post(f"{base}/transcript/prompts")
    assert rp.status_code == 200, rp.text
    assert ApiResponse(**rp.json()).data == {"prompts": []}

    rf = await bootstrapped_client.post(f"{base}/transcript/full")
    assert rf.status_code == 200, rf.text
    full = ApiResponse(**rf.json()).data
    assert full["entries"] == []
    assert full["session_id"] is None
    assert "worker_type" in full

    rplan = await bootstrapped_client.post(f"{base}/transcript/plan")
    assert rplan.status_code == 200, rplan.text
    assert ApiResponse(**rplan.json()).data == {"markdown": None, "plan_path": None}


@pytest.mark.asyncio
async def test_transcript_unknown_subpath_fails(bootstrapped_client, user):
    pid = await create_agentic_process(bootstrapped_client)
    resp = await bootstrapped_client.post(
        f"/api/v1/graph/agentic_process/{pid}/transcript/bogus"
    )
    assert ApiResponse(**resp.json()).status == ApiResponseStatus.FAIL.value


@pytest.mark.asyncio
async def test_get_plan_alias_no_session(bootstrapped_client, user):
    pid = await create_agentic_process(bootstrapped_client)
    resp = await bootstrapped_client.post(
        f"/api/v1/graph/agentic_process/{pid}/get-plan"
    )
    assert resp.status_code == 200, resp.text
    assert ApiResponse(**resp.json()).data == {"markdown": None, "plan_path": None}


@pytest.mark.asyncio
async def test_get_history_empty_is_success(bootstrapped_client, user):
    pid = await create_agentic_process(bootstrapped_client)
    resp = await bootstrapped_client.get(
        f"/api/v1/graph/agentic_process/{pid}/get-history"
    )
    assert resp.status_code == 200, resp.text
    data = ApiResponse(**resp.json()).data
    assert data["history"] == []
    assert data["count"] == 0
    assert data["use_worker_history"] is True


@pytest.mark.asyncio
async def test_restart_info_no_baseline(bootstrapped_client, user):
    pid = await create_agentic_process(bootstrapped_client)
    resp = await bootstrapped_client.get(
        f"/api/v1/graph/agentic_process/{pid}/restart-info"
    )
    assert resp.status_code == 200, resp.text
    data = ApiResponse(**resp.json()).data
    assert data["restart_required"] is False
    assert data["running"] is False
    # No successful start yet → no baseline snapshot, nothing has drifted.
    assert data["loaded"] is None
    assert data["changed"] == []


@pytest.mark.asyncio
async def test_cmd_line_action_returns_key(bootstrapped_client, user):
    pid = await create_agentic_process(bootstrapped_client)
    resp = await bootstrapped_client.get(
        f"/api/v1/graph/agentic_process/{pid}/cmd-line"
    )
    assert resp.status_code == 200, resp.text
    # Failure-tolerant: always carries the ``cmd_line`` key (str or None).
    assert "cmd_line" in ApiResponse(**resp.json()).data


@pytest.mark.asyncio
async def test_add_dir_then_remove_dir(bootstrapped_client, user, tmp_path):
    pid = await create_agentic_process(bootstrapped_client)
    base = f"/api/v1/graph/agentic_process/{pid}"
    extra = str(tmp_path)

    ra = await bootstrapped_client.post(f"{base}/add-dir", json={"path": extra})
    assert ra.status_code == 200, ra.text
    assert extra in (await get_agentic_process(bootstrapped_client, pid))["additional_dirs"]

    rr = await bootstrapped_client.post(f"{base}/remove-dir", json={"path": extra})
    assert rr.status_code == 200, rr.text
    assert extra not in ((await get_agentic_process(bootstrapped_client, pid))["additional_dirs"] or [])


@pytest.mark.asyncio
async def test_show_view_refuses_an_agent_address_the_ui_cannot_open(bootstrapped_client, user):
    """`agent/<id>` validated, then the UI's only agent route read it as a malformed
    stream-inbox URL. The shape is enforced here, and the error names the right verb."""
    pid = await create_agentic_process(bootstrapped_client, visible=False, pty_mode=False)
    resp = await bootstrapped_client.post(
        f"/api/v1/graph/agentic_process/{pid}/show", json={"view": "agent/6ba7b810-9dad-41d1-80b4-00c04fd430c8"}
    )
    assert resp.status_code == 400, resp.text
    assert "flow show entity agent-" in resp.text


@pytest.mark.asyncio
async def test_registering_an_app_on_a_port_another_program_holds_is_refused(bootstrapped_client, user, tmp_path):
    """The port in the body is the caller's claim. Another program listening on it is not the app at
    that path, and a route written for it would show that program as the app."""
    import socket

    project = Project(name="held-port-proj", fs_storage_mount_path=str(tmp_path))
    await project.save()
    app_dir = tmp_path / "frontend"
    app_dir.mkdir()
    pid = await create_agentic_process(
        bootstrapped_client, visible=False, pty_mode=False, workdir=str(tmp_path), project_id=project.id,
    )
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen()
    port = held.getsockname()[1]
    try:
        resp = await bootstrapped_client.post(
            f"/api/v1/graph/agentic_process/{pid}/register-webapp-artifact",
            json={"name": "Frontend", "path": str(app_dir), "port": str(port), "start_cmd": "npm run dev"},
        )
    finally:
        held.close()
    assert resp.status_code == 400
    assert f"port {port} is held by another program" in resp.json()["message"]
