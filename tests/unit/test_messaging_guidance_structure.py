"""The messaging guidance has one owner per rule, and every `flow conversation` it names exists.

Where a message goes: instructions/common.md. Wording: message-formatter. Mechanics: flowpad-assistance/message.md.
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


def test_where_a_message_goes_is_stated_once():
    """The rule copies drifted apart before (most recent vs never most recent; send vs reply)."""
    for key in ("formatter", "live", "channels"):
        text = FILES[key].read_text()
        assert "Start a new conversation only" not in text and "never post into another conversation" not in text, key
    assert "fails: tell the user its error as it is" in FILES["common"].read_text()
