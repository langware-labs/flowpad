"""The messaging guidance has one owner per rule, and every `flow conversation` it names exists.

Where a message goes and how it is sent: flowpad-assistance/message.md; instructions/common.md only names the
skills. Wording: message-formatter.
A live session: live-session-helper. The CLI enforces what it can (`new` from an attached session, `send` on a
channel conversation); the md only names the commands -- so a renamed verb or flag fails here, not in a session."""

import re
from pathlib import Path

import pytest

from flow_sdk.cli.commands.conversation_cmd import conversation_app

ROOT = Path(__file__).resolve().parents[2] / "flow_sdk/system_projects/flowpad_assistant"
SKILLS = ROOT / ".claude/skills"
FILES = {
    "common": ROOT / "instructions/common.md",
    "formatter": SKILLS / "message-formatter/SKILL.md",
    "message": SKILLS / "flowpad-assistance/message.md",
    "live": SKILLS / "live-session-helper/SKILL.md",
    "channels": SKILLS / "channels/SKILL.md",
}


def _commands():
    import typer

    group = typer.main.get_command(conversation_app)
    return {name: {o for p in cmd.params for o in p.opts} for name, cmd in group.commands.items()}


@pytest.mark.parametrize("key", list(FILES))
def test_every_flow_conversation_verb_and_flag_named_exists(key):
    text = FILES[key].read_text()
    commands = _commands()
    for line in text.splitlines():
        for verb, rest in re.findall(r"flow conversation ([a-z-]+)([^`\n]*)", line):
            assert verb in commands, f"{FILES[key].name}: `flow conversation {verb}` is no command"
            for flag in re.findall(r"(--[a-z-]+)", rest):
                assert flag in commands[verb], f"{FILES[key].name}: `flow conversation {verb} {flag}` is no option"


def test_the_wording_skill_holds_no_routing_or_session_mechanics():
    text = FILES["formatter"].read_text()
    for owned_elsewhere in ("conversation new", "conversation live-session", "disconnect", "task status", "--reply-to"):
        assert owned_elsewhere not in text, f"message-formatter repeats {owned_elsewhere!r}: it belongs to its owner"


def test_the_task_outcome_words_are_the_tables_everywhere():
    """One table (``TASK_OUTCOMES``) is the rule the backend applies; the skill carries it word for word, its
    send rules and both commands name exactly its words (2026-12-21: the texts said a reply moves nothing
    while the backend moved it)."""
    from typer.testing import CliRunner

    from flow_sdk.cli.commands.task_cmd import task_app
    from flow_sdk.schema.data_spec.task_spec import TASK_OUTCOMES, render_task_outcomes

    words = " | ".join(TASK_OUTCOMES)
    assert render_task_outcomes() in FILES["message"].read_text()
    assert f"--outcome <{words}>" in FILES["message"].read_text()

    def help_of(app, verb):
        return " ".join(CliRunner().invoke(app, [verb, "--help"]).output.replace("│", " ").split())

    assert words in help_of(task_app, "status")
    send = help_of(conversation_app, "send")
    assert all(f"{name}: {meaning}." in send for name, (_, meaning) in TASK_OUTCOMES.items())


def test_where_a_message_goes_is_stated_once():
    """The rule copies drifted apart before (most recent vs never most recent; send vs reply)."""
    for key in ("common", "formatter", "live", "channels"):
        text = FILES[key].read_text()
        assert "Start a new conversation only" not in text and "never post into another conversation" not in text, key
    assert "fails: tell the user its error as it is" in FILES["message"].read_text()
    assert "--reply-to" not in FILES["common"].read_text(), "common.md names the skills; the send rules are message.md's"


def test_a_wait_on_a_person_is_only_for_a_user_who_asked():
    """2026-12-28: an unconditional rule put `--on-reply` on every send, and a woken session answered a person
    in the user's name."""
    for key in ("common", "formatter", "message"):
        assert "only when the user asked" in " ".join(FILES[key].read_text().lower().split()), key
    assert "answer it briefly" not in FILES["common"].read_text()
