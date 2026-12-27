"""End-to-end tests for the ``flow conversation`` CLI group.

These drive the CLI exactly as a user would (Typer ``CliRunner`` → blocking
``requests``) against a REAL server (the threaded ``local_server`` fixture) so
the genuine REST actions + DB run — no server mocks. Effects are validated back
over REST (``conversation-summary`` / ``conversation-list``).

The send gate is pinned deterministic via monkeypatch: not Local mode, not
cloud-logged-in — so non-draft sends land as ``pending_send`` (same process, so
the server thread sees the patched module globals at call time).
"""

from __future__ import annotations

import json
import socket
import threading
import time

import pytest
import requests
from typer.testing import CliRunner

from flow_sdk.cli.commands import conversation_cmd
from flow_sdk.cli.flow_cli import app

runner = CliRunner()


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def conv_server():
    """Start the real server (current code) once on a free port for this module.

    A dedicated free port avoids colliding with any stale/other server on the
    default test port. Daemon thread — torn down with the process.
    """
    from flow_sdk.server.app import start_server
    from tests.adjustable_timeout import adjusted

    port = _free_port()
    threading.Thread(target=start_server, args=(port,), daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    # Readiness: poll the bootstrap endpoint until the server answers.
    deadline = time.time() + adjusted(15)
    while time.time() < deadline:
        try:
            if requests.get(f"{base}/api/v1/graph/bootstrap", timeout=2).status_code == 200:
                break
        except requests.exceptions.RequestException:
            time.sleep(0.2)
    else:  # pragma: no cover
        pytest.fail("conv_server did not become ready")
    return type("Srv", (), {"base_url": base, "port": port})()


@pytest.fixture
def conv_cli(conv_server, monkeypatch):
    base = conv_server.base_url

    monkeypatch.setattr(conversation_cmd, "_discover_port", lambda: conv_server.port)
    monkeypatch.setattr("flow_sdk.instance_settings.privacy_mode.is_local_mode", lambda: False)
    monkeypatch.setattr("flow_sdk.cli.auth.hub_login.is_logged_in", lambda: False)
    monkeypatch.setattr("flow_sdk.app.actions.notification_action.is_logged_in", lambda: False)
    # The seeded conversation stands for a hub one (no hub here); the local-only refusal has its own test.
    refuse_local_only = conversation_cmd._refuse_local_only
    monkeypatch.setattr(conversation_cmd, "_refuse_local_only", lambda port, cid: None)

    projects = requests.get(f"{base}/api/v1/graph/project", timeout=10).json()["data"]
    project_id = next(p for p in projects if p.get("uname") == "local")["id"]
    created = requests.post(
        f"{base}/api/v1/graph/conversation-create",
        json={"project_id": project_id, "members": [{"email": "frank@example.com", "name": "Frank"}]},
        timeout=10,
    )
    conv_id = created.json()["data"]["conversation_id"]

    class Helper:
        def __init__(self):
            self.base = base
            self.conv_id = conv_id
            self.project_id = project_id
            self.refuse_local_only = refuse_local_only

        def invoke(self, args):
            return runner.invoke(app, args)

        def ok_payload(self, result):
            assert result.exit_code == 0, result.output
            return json.loads(result.stdout.strip().splitlines()[-1])

        def summary_text(self):
            r = requests.post(
                f"{base}/api/v1/graph/conversation-summary",
                json={"conversation_id": conv_id},
                timeout=10,
            )
            return r.json()["data"]["summary"]

    return Helper()


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_list_reports_the_conversation(conv_cli):
    payload = conv_cli.ok_payload(conv_cli.invoke(["conversation", "list"]))
    ids = [c["id"] for c in payload["conversations"]]
    assert conv_cli.conv_id in ids
    row = next(c for c in payload["conversations"] if c["id"] == conv_cli.conv_id)
    assert any((p.get("name") == "Frank") for p in row["members"])


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_send_lands_message_and_is_pending_when_logged_out(conv_cli):
    payload = conv_cli.ok_payload(conv_cli.invoke(["conversation", "send", conv_cli.conv_id, "hello from cli"]))
    assert payload["pending"] is True
    assert payload["delivery_status"] == "pending_send"
    summary = conv_cli.summary_text()
    assert "hello from cli" in summary
    assert "Messages: 1" in summary


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_send_into_a_conversation_that_is_only_here_is_an_error(conv_cli, monkeypatch):
    monkeypatch.setattr(conversation_cmd, "_refuse_local_only", conv_cli.refuse_local_only)

    result = conv_cli.invoke(["conversation", "send", conv_cli.conv_id, "never leaves"])

    assert result.exit_code != 0 and "LOCAL_ONLY" in result.output
    assert "never leaves" not in conv_cli.summary_text()


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_send_prompt_rides_inline_and_saves_nothing_to_the_library(conv_cli):
    """`send --prompt` must not mint a library Prompt: each one writes a file under the
    project's agentic-assets/prompt/, private chat text one `git add` from a push."""

    def prompt_ids():
        rows = requests.get(f"{conv_cli.base}/api/v1/graph/prompt", timeout=10).json().get("data") or []
        return {r["id"] for r in rows}

    before = prompt_ids()
    payload = conv_cli.ok_payload(
        conv_cli.invoke(["conversation", "send", conv_cli.conv_id, "please run this", "--prompt", "echo hi from cli"])
    )
    inline = [a["data"] for a in payload["attachment"] if a.get("attachment_type") == "prompt"]
    assert inline == ["echo hi from cli"]
    assert not [a for a in payload["attachment"] if str(a.get("data", "")).startswith("prompt-")]
    assert prompt_ids() == before


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_summary_command_returns_text(conv_cli):
    conv_cli.invoke(["conversation", "send", conv_cli.conv_id, "one"])
    conv_cli.invoke(["conversation", "send", conv_cli.conv_id, "two"])
    payload = conv_cli.ok_payload(conv_cli.invoke(["conversation", "summary", conv_cli.conv_id]))
    assert "Conversation:" in payload["summary"]
    assert "one" in payload["summary"] and "two" in payload["summary"]


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_attach_file_uploads_and_references_it(conv_cli, tmp_path):
    doc = tmp_path / "FLOWPAD-1431.md"
    doc.write_text("# research finding\nthe ticket was a dup", encoding="utf-8")
    payload = conv_cli.ok_payload(
        conv_cli.invoke(["conversation", "attach", conv_cli.conv_id, str(doc), "see attached"])
    )
    files = [a for a in payload["attachment"] if a.get("attachment_type") == "file"]
    assert files, payload["attachment"]
    assert files[0]["data"] == "data/FLOWPAD-1431.md"
    assert "see attached" in conv_cli.summary_text()


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_attach_entity_references_existing_entity(conv_cli):
    target = f"project-{conv_cli.project_id}"
    payload = conv_cli.ok_payload(
        conv_cli.invoke(["conversation", "attach", conv_cli.conv_id, target, "look at this project"])
    )
    type_ids = [a["data"] for a in payload["attachment"] if a.get("attachment_type") == "type_id"]
    assert target in type_ids


def _create_prompt(conv_cli, text, **extra):
    r = requests.post(
        f"{conv_cli.base}/api/v1/graph/prompt", json={"name": text[:20], "text": text, **extra}, timeout=10
    )
    return r.json()["data"]["id"]


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_attach_refuses_a_prompt_created_just_to_send_it(conv_cli):
    """A prompt minted moments before the send is a project file made only to ride the
    message: the send is refused and points at `send --prompt`."""
    pid = _create_prompt(conv_cli, "run this fresh thing")
    result = conv_cli.invoke(["conversation", "attach", conv_cli.conv_id, f"prompt-{pid}", "run it"])
    assert result.exit_code != 0
    assert "--prompt" in result.output
    assert "Messages: 0" in conv_cli.summary_text() or "run it" not in conv_cli.summary_text()


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_attach_shares_a_prompt_the_user_already_uses(conv_cli):
    pid = _create_prompt(conv_cli, "a library prompt in use", use_count=3)
    payload = conv_cli.ok_payload(
        conv_cli.invoke(["conversation", "attach", conv_cli.conv_id, f"prompt-{pid}", "try mine"])
    )
    assert f"prompt-{pid}" in [a["data"] for a in payload["attachment"]]


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_attach_missing_entity_fails_not_found(conv_cli):
    bogus = "skill-00000000-0000-4000-8000-000000000000"
    result = conv_cli.invoke(["conversation", "attach", conv_cli.conv_id, bogus, "nope"])
    assert result.exit_code == 4  # EXIT_NOT_FOUND


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_attach_missing_file_fails_invalid_arg(conv_cli):
    result = conv_cli.invoke(["conversation", "attach", conv_cli.conv_id, "/no/such/file-here.md", "nope"])
    assert result.exit_code == 2  # EXIT_INVALID_ARG


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_send_requires_nonempty_message(conv_cli):
    result = conv_cli.invoke(["conversation", "send", conv_cli.conv_id, "   "])
    assert result.exit_code == 2  # EXIT_INVALID_ARG


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_reply_with_a_missing_file_fails_before_sending(conv_cli):
    result = conv_cli.invoke(["conversation", "reply", conv_cli.conv_id, "see this", "--file", "/no/such/shot.png"])
    assert result.exit_code == 2 and "no such file" in result.output  # EXIT_INVALID_ARG


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_reply_with_only_a_file_reaches_the_channel_check(conv_cli, tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"\x89PNG")
    result = conv_cli.invoke(["conversation", "reply", conv_cli.conv_id, "--file", str(shot), "--reply-to", "m-1"])
    # A native conversation has no channel to send a file through: refused by the server, not the CLI.
    assert result.exit_code == 7 and "channel" in result.output


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_react_on_an_unknown_message_is_refused(conv_cli):
    result = conv_cli.invoke(["conversation", "react", "00000000-0000-4000-8000-000000000000", "👍"])
    assert result.exit_code == 7 and "not found" in result.output.lower()


_LONG = "Please add the home founding number to this screen as well, next to the address and the device count."


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_show_prints_every_message_in_full_oldest_first(conv_cli):
    conv_cli.invoke(["conversation", "send", conv_cli.conv_id, "first"])
    conv_cli.invoke(["conversation", "send", conv_cli.conv_id, _LONG])
    result = conv_cli.invoke(["conversation", "show", conv_cli.conv_id])
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert _LONG in out  # not cut at 80 chars like `summary`
    assert out.index("first") < out.index(_LONG)
    assert "(you)" in out and "msg " in out
    assert "showing 2 of 2" in out


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_show_accepts_the_typeid_forms_the_ui_pastes(conv_cli):
    conv_cli.invoke(["conversation", "send", conv_cli.conv_id, "hi"])
    for form in (f"conversation-{conv_cli.conv_id}", f"conversation/{conv_cli.conv_id}"):
        payload = conv_cli.ok_payload(conv_cli.invoke(["conversation", "show", form, "--json"]))
        assert payload["id"] == conv_cli.conv_id
        assert [m["text"] for m in payload["messages"]] == ["hi"]


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_show_last_keeps_the_newest(conv_cli):
    for text in ("one", "two", "three"):
        conv_cli.invoke(["conversation", "send", conv_cli.conv_id, text])
    payload = conv_cli.ok_payload(conv_cli.invoke(["conversation", "show", conv_cli.conv_id, "--last", "2", "--json"]))
    assert [m["text"] for m in payload["messages"]] == ["two", "three"]
    assert payload["message_count"] == 3


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_show_refuses_a_typeid_of_another_type(conv_cli):
    result = conv_cli.invoke(["conversation", "show", "task-6f1c2b0e-7a51-4c3e-9d0e-2b8f4a1c9e77"])
    assert result.exit_code == 2
    assert "must be a conversation" in result.output


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_message_reads_one_message_in_full(conv_cli):
    sent = conv_cli.ok_payload(conv_cli.invoke(["conversation", "send", conv_cli.conv_id, _LONG]))
    mid = sent["flow_message_id"]
    result = conv_cli.invoke(["conversation", "message", f"flow_message-{mid}"])
    assert result.exit_code == 0, result.output
    assert _LONG in result.stdout
    assert f"conversation-{conv_cli.conv_id}" in result.stdout
    payload = conv_cli.ok_payload(conv_cli.invoke(["conversation", "message", mid, "--json"]))
    assert payload["text"] == _LONG and payload["from"] == "you"


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_message_unknown_id_is_not_found(conv_cli):
    result = conv_cli.invoke(["conversation", "message", "6f1c2b0e-7a51-4c3e-9d0e-2b8f4a1c9e77"])
    assert result.exit_code == 4


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_send_reply_to_threads_and_show_reads_one_thread(conv_cli):
    root = conv_cli.ok_payload(conv_cli.invoke(["conversation", "send", conv_cli.conv_id, "snapshot request"]))
    conv_cli.invoke(["conversation", "send", conv_cli.conv_id, "unrelated"])
    # A plain --reply-to quotes the target without opening a new native thread.
    quote = conv_cli.ok_payload(
        conv_cli.invoke(
            ["conversation", "send", conv_cli.conv_id, "on it", "--reply-to", f"flow_message-{root['flow_message_id']}"]
        )
    )
    assert quote["reply_to_id"] == root["flow_message_id"] and not quote["thread_id"]

    # Writing into a thread with --thread opens/joins the native thread rooted at the message.
    reply = conv_cli.ok_payload(
        conv_cli.invoke(
            [
                "conversation",
                "send",
                conv_cli.conv_id,
                "done",
                "--reply-to",
                f"flow_message-{root['flow_message_id']}",
                "--thread",
                f"flow_message-{root['flow_message_id']}",
            ]
        )
    )
    assert reply["reply_to_id"] == root["flow_message_id"] and reply["thread_id"]

    result = conv_cli.invoke(["conversation", "show", conv_cli.conv_id, "--thread", root["flow_message_id"]])
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "snapshot request" in out and "done" in out and "unrelated" not in out
    assert "🧵 snapshot request" in out and "in this thread" in out

    by_thread_id = conv_cli.ok_payload(
        conv_cli.invoke(["conversation", "show", conv_cli.conv_id, "--thread", reply["thread_id"], "--json"])
    )
    assert [m["text"] for m in by_thread_id["messages"]] == ["snapshot request", "done"]


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_show_unknown_thread_fails(conv_cli):
    result = conv_cli.invoke(
        ["conversation", "show", conv_cli.conv_id, "--thread", "6f1c2b0e-7a51-4c3e-9d0e-2b8f4a1c9e77"]
    )
    assert result.exit_code != 0
    assert "no thread" in result.output


# ── flow contacts + flow conversation new ─────────────────────────────────────


@pytest.fixture
def contacts(conv_cli, monkeypatch):
    """One person learned twice (a roster: hub id only; then hub id + email), plus two namesakes."""
    from flow_sdk.cli.commands import contacts_cmd

    monkeypatch.setattr(contacts_cmd, "discover_port", lambda: conv_cli_port(conv_cli))
    tag = str(time.time_ns())
    rows = [
        {"name": f"Gadi {tag}", "user_id": f"hub-gadi-{tag}"},
        {"name": f"Gadi {tag}", "email": f"gadi-{tag}@example.com", "user_id": f"hub-gadi-{tag}"},
        {"name": f"Nir {tag}", "email": f"nir-{tag}@example.com", "user_id": f"hub-nir-{tag}"},
        {"name": f"Nir {tag}", "email": f"nir2-{tag}@example.com", "user_id": f"hub-nir2-{tag}"},
    ]
    for r in rows:
        assert requests.post(f"{conv_cli.base}/api/v1/graph/contact-add", json=r, timeout=10).ok
    return tag


def conv_cli_port(conv_cli) -> int:
    return int(conv_cli.base.rsplit(":", 1)[1])


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_contacts_find_merges_one_persons_rows(conv_cli, contacts):
    payload = conv_cli.ok_payload(conv_cli.invoke(["contacts", "find", f"gadi {contacts}"]))
    assert payload["total"] == 1
    assert payload["contacts"][0]["email"] == f"gadi-{contacts}@example.com"
    assert payload["contacts"][0]["user_id"] == f"hub-gadi-{contacts}"


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_contacts_find_nobody_is_not_found(conv_cli, contacts):
    result = conv_cli.invoke(["contacts", "find", f"nobody-{contacts}"])
    assert result.exit_code == 4


@pytest.fixture
def signed_in(monkeypatch):
    monkeypatch.setattr(conversation_cmd, "_signed_in", lambda: True)


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_new_refuses_an_ambiguous_name_before_creating(conv_cli, contacts, signed_in):
    result = conv_cli.invoke(["conversation", "new", f"Nir {contacts}", "hi"])
    assert result.exit_code == 2 and "AMBIGUOUS" in result.output


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_new_refuses_when_signed_out(conv_cli, contacts, monkeypatch):
    # The gate is the local sign-in check (``_signed_in``), before anything is posted.
    monkeypatch.setattr(conversation_cmd, "_signed_in", lambda: False)
    monkeypatch.setattr(
        conversation_cmd, "_post_json", lambda url, payload, **kw: pytest.fail(f"posted {url} while signed out")
    )
    result = conv_cli.invoke(["conversation", "new", f"gadi-{contacts}@example.com", "hi"])
    assert result.exit_code == 7 and "AUTH_REQUIRED" in result.output


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_new_creates_with_the_contact_and_reports_the_id_when_invite_fails(conv_cli, contacts, signed_in):
    """No hub in the test server, so the invite fails: the conversation must exist,
    carry the contact as member, and the error must name its id for a retry."""
    result = conv_cli.invoke(
        ["conversation", "new", f"gadi {contacts}", "hello", "--parent", f"conversation-{conv_cli.conv_id}"]
    )
    assert result.exit_code == 7 and "SHARE_FAILED" in result.output, result.output
    cid = result.output.split("conversation ", 1)[1].split(" was created", 1)[0]
    conv = requests.get(f"{conv_cli.base}/api/v1/graph/conversation/{cid}", timeout=10).json()["data"]
    assert [m.get("email") for m in conv["members"]] == [f"gadi-{contacts}@example.com"]
    assert conv["parent_conversation_id"] == conv_cli.conv_id


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_new_takes_an_email_nobody_knows_yet(conv_cli, contacts, signed_in):
    """Not in the address book: the email itself is the member and the invitee."""
    stranger = f"stranger-{contacts}@example.com"
    result = conv_cli.invoke(["conversation", "new", stranger, "hello"])
    assert "SHARE_FAILED" in result.output and stranger in result.output, result.output
    cid = result.output.split("conversation ", 1)[1].split(" was created", 1)[0]
    conv = requests.get(f"{conv_cli.base}/api/v1/graph/conversation/{cid}", timeout=10).json()["data"]
    assert [m.get("email") for m in conv["members"]] == [stranger]


def _conversation_with_a_host(conv_cli, host_user_id: str) -> str:
    """A conversation whose other member has a hub user id -- someone who can host a live session."""
    created = requests.post(
        f"{conv_cli.base}/api/v1/graph/conversation-create",
        json={
            "project_id": conv_cli.project_id,
            "members": [{"email": f"{host_user_id}@example.com", "name": "Bob Example", "user_id": host_user_id}],
        },
        timeout=10,
    )
    return created.json()["data"]["conversation_id"]


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_live_session_asks_the_host_and_a_rerun_answers_the_same_session(conv_cli, signed_in):
    cid = _conversation_with_a_host(conv_cli, "host-cli-live")
    first = conv_cli.ok_payload(conv_cli.invoke(["conversation", "live-session", f"conversation-{cid}"]))
    assert first["status"] == "pending" and first["host_user_id"] == "host-cli-live", first
    assert first["reply_policy"] == "auto" and first["session_id"]
    again = conv_cli.ok_payload(conv_cli.invoke(["conversation", "live-session", cid]))
    assert again["session_id"] == first["session_id"]
    row = requests.get(f"{conv_cli.base}/api/v1/graph/remote_worker_session/{first['session_id']}", timeout=10)
    assert row.json()["data"]["conversation_id"] == cid


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_live_session_passes_the_review_policy(conv_cli, signed_in):
    cid = _conversation_with_a_host(conv_cli, "host-cli-review")
    result = conv_cli.invoke(["conversation", "live-session", cid, "--reply-policy", "review"])
    assert conv_cli.ok_payload(result)["reply_policy"] == "review"


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_live_session_refuses_when_signed_out(conv_cli):
    cid = _conversation_with_a_host(conv_cli, "host-cli-signed-out")
    result = conv_cli.invoke(["conversation", "live-session", cid])
    assert result.exit_code == 7 and "AUTH_REQUIRED" in result.output, result.output
    rows = requests.get(f"{conv_cli.base}/api/v1/graph/remote_worker_session", timeout=10).json()["data"]
    assert not [r for r in rows if r.get("conversation_id") == cid]


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_live_session_refuses_an_unknown_reply_policy(conv_cli):
    result = conv_cli.invoke(["conversation", "live-session", conv_cli.conv_id, "--reply-policy", "later"])
    assert result.exit_code == 2 and "reply-policy" in result.output


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_live_session_needs_someone_else_to_host_it(conv_cli, signed_in):
    result = conv_cli.invoke(["conversation", "live-session", conv_cli.conv_id])
    assert result.exit_code == 7 and "other participant" in result.output, result.output


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_send_into_a_session_refuses_text_without_a_prompt(conv_cli):
    before = conv_cli.summary_text()
    result = conv_cli.invoke(["conversation", "send", conv_cli.conv_id, "run this", "--session", "any-session"])
    assert result.exit_code == 2 and "--prompt" in result.output, result.output
    assert conv_cli.summary_text() == before


@pytest.mark.timeout(30)  # do not increase timeout without approval
def test_live_session_status_asks_nothing_and_end_closes_it(conv_cli, signed_in):
    cid = _conversation_with_a_host(conv_cli, "host-cli-status")

    def rows():
        data = requests.get(f"{conv_cli.base}/api/v1/graph/remote_worker_session", timeout=10).json()["data"]
        return [r for r in data if r.get("conversation_id") == cid]

    assert conv_cli.ok_payload(conv_cli.invoke(["conversation", "live-session", cid, "--status"]))["status"] == "none"
    assert rows() == [], "a status read requested a session"
    asked = conv_cli.ok_payload(conv_cli.invoke(["conversation", "live-session", cid]))
    seen = conv_cli.ok_payload(conv_cli.invoke(["conversation", "live-session", cid, "--status"]))
    assert seen["session_id"] == asked["session_id"] and seen["status"] == "pending"
    ended = conv_cli.ok_payload(conv_cli.invoke(["conversation", "live-session", cid, "--end"]))
    assert ended["status"] == "ended"
    after = conv_cli.ok_payload(conv_cli.invoke(["conversation", "live-session", cid, "--status"]))
    assert after["status"] == "ended" and len(rows()) == 1
    again = conv_cli.invoke(["conversation", "live-session", cid, "--end"])
    assert again.exit_code == 4 and "no open live session" in again.output


def test_a_task_goes_to_a_member_known_by_hub_user_id_alone():
    """The hub names a conversation's members by user id and never discloses their email (0.2.294: `--task`
    failed in every such conversation with "nobody with an email is in this conversation")."""
    from flow_sdk.cli.commands.conversation_cmd import _task_owner

    ami = {"user_id": "49420c72-09d3-4a7d-beca-3707ff569890", "name": "Ami Levy"}
    tzahi = {"user_id": "7d17df11-da57-4649-9e66-a67677d95319", "name": "Tzahi Mazuz", "email": "tzahi@x.test"}
    assert _task_owner([ami], None) == ami
    assert _task_owner([ami, tzahi], "Ami") == ami
    assert _task_owner([ami, tzahi], ami["user_id"]) == ami
    assert _task_owner([ami, tzahi], "tzahi@x.test") == tzahi
