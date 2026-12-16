"""`flow conversation new` takes one or several people in <who>."""

import pytest

from flow_sdk.cli.commands.conversation_cmd import split_people


def test_one_person_stays_one():
    assert split_people("gadi@langware.ai") == ["gadi@langware.ai"]


def test_commas_and_semicolons_both_separate_people():
    assert split_people("gadi@langware.ai, Tzahi Mazuz") == ["gadi@langware.ai", "Tzahi Mazuz"]
    assert split_people("gadi@langware.ai;Tzahi Mazuz; ami@x.io") == ["gadi@langware.ai", "Tzahi Mazuz", "ami@x.io"]


def test_blanks_and_repeats_are_dropped_in_order():
    assert split_people(" a@x.io ,, ;b@x.io, a@x.io ") == ["a@x.io", "b@x.io"]
    assert split_people(" , ; ") == []


def _run_new(monkeypatch, *, signed_in: bool, process: dict | None = None, args: tuple = ()):
    """Enter through the real `flow conversation new`; record every backend URL it posts to."""
    from typer.testing import CliRunner

    from flow_sdk.cli.commands import conversation_cmd as cc

    posted: list[str] = []

    def fake_post(url, body):
        posted.append(url)
        return {"id": "c1"} if url.endswith("/conversation") else {}

    monkeypatch.setattr(cc, "_discover_port", lambda: 1)
    monkeypatch.setattr(cc, "_post_json", fake_post)
    monkeypatch.setattr(cc, "_signed_in", lambda: signed_in)
    monkeypatch.setattr("flow_sdk.cli.commands.contacts_cmd.load_contacts", lambda port: [])
    monkeypatch.setattr(cc, "_calling_process", lambda port: process or {})
    result = CliRunner().invoke(cc.conversation_app, ["new", "nobody@x.io", "hi", *args])
    return result, posted


def test_new_never_lists_conversations_just_to_check_sign_in(monkeypatch):
    # conversation-list runs a full hub sync; `new` only needs the sign-in flag.
    _, posted = _run_new(monkeypatch, signed_in=True)
    assert not any("conversation-list" in u for u in posted)


def test_new_signed_out_fails_auth_required_before_any_call(monkeypatch):
    result, posted = _run_new(monkeypatch, signed_in=False)
    assert result.exit_code != 0
    assert "AUTH_REQUIRED" in result.output
    assert posted == []


def test_a_session_started_from_a_conversation_does_not_open_another(monkeypatch):
    """The ticket session that hit a refusal opened a second conversation with the requester. Now it is told why
    not, and where the message goes."""
    attached = {"target_typeid_str": "conversation-ticket-1"}
    result, posted = _run_new(monkeypatch, signed_in=True, process=attached)
    assert result.exit_code == 7 and "ATTACHED" in result.output
    assert 'flow conversation send ticket-1 "<text>"' in result.output and "--force" in result.output
    assert posted == []


def test_force_starts_it_when_the_user_asked(monkeypatch):
    result, posted = _run_new(
        monkeypatch, signed_in=True, process={"target_typeid_str": "conversation-t"}, args=("--force",)
    )
    assert "ATTACHED" not in result.output
    assert any(u.endswith("/conversation") for u in posted), "the guard let it through: the conversation was made"


def test_a_session_on_a_document_or_a_plain_shell_is_not_attached(monkeypatch):
    for process in ({"target_typeid_str": "markdown-abc"}, {}):
        result, posted = _run_new(monkeypatch, signed_in=True, process=process)
        assert "ATTACHED" not in result.output and any(u.endswith("/conversation") for u in posted)


@pytest.mark.parametrize("command", ["send", "attach", "live-session"])
@pytest.mark.parametrize(
    ("to", "kind", "team", "force", "refused"),
    [
        ("other", "helpdesk", "team-1", False, True),
        ("other", "helpdesk", None, False, True),
        ("other", "helpdesk", "team-1", True, False),
        ("ticket-1", "helpdesk", "team-1", False, False),
        ("team-1", "helpdesk", "team-1", False, False),
        ("other", "direct", None, False, False),
    ],
)
def test_a_ticket_session_acts_only_in_its_ticket(monkeypatch, tmp_path, command, to, kind, team, force, refused):
    """The customer opened one ticket and got a second conversation and a live session beside it."""
    from typer.testing import CliRunner

    from flow_sdk.cli.commands import conversation_cmd as cc

    posted: list[str] = []
    rows = {"ticket-1": {"kind": kind}, "ticket-1/team_conversation": {"id": team} if team else {}}
    monkeypatch.setattr(cc, "_discover_port", lambda: 1)
    monkeypatch.setattr(cc, "_signed_in", lambda: True)
    monkeypatch.setattr(cc, "_calling_process", lambda port: {"target_typeid_str": "conversation-ticket-1"})
    monkeypatch.setattr(cc, "_conversation_row", lambda port, cid, **_: rows.get(cid, {}))
    monkeypatch.setattr(cc, "_post_json", lambda url, *a, **k: posted.append(url) or {})
    note = tmp_path / "note.txt"
    note.write_text("x")
    args = {"send": ["hi"], "attach": [str(note), "hi"], "live-session": []}[command]

    result = CliRunner().invoke(cc.conversation_app, [command, to, *args, *(["--force"] if force else [])])

    assert ("ATTACHED" in result.output) is refused, result.output
    assert bool(posted) is not refused
    if refused:
        assert "flow conversation send ticket-1" in result.output
        assert ("flow conversation send team-1" if team else "flow conversation team ticket-1") in result.output


def test_a_refused_read_is_an_empty_row_only_for_who_asked_for_that(monkeypatch):
    """The team side could not be read, and that error replaced the one saying why nothing was sent."""
    import typer

    from flow_sdk.cli.commands import _common
    from flow_sdk.cli.commands import conversation_cmd as cc

    monkeypatch.setattr(_common, "get_graph_json", lambda url, *, on_error: on_error(403, {"message": "no access"}))

    assert cc._conversation_row(1, "t/team_conversation", refusal_is_none=True) == {}
    with pytest.raises(typer.Exit):
        cc._conversation_row(1, "t")
