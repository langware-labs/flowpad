"""forkit's snapshot: every fork starts at the root's answer to its LAST "List the issues to handle" -- whatever the
root said afterwards stays out of the forks (a fork once started at the root's latest chatter and lost its first
message besides, 2026-12-03)."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / (
    "flow_sdk/system_projects/flowpad_assistant/.claude/skills/forkit/scripts/forkit.py"
)
spec = importlib.util.spec_from_file_location("forkit_script", SCRIPT)
forkit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(forkit)


def _user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def _tool_result():
    return {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t"}]}}


def _assistant(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def _write(path: Path, rows) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def test_the_snapshot_ends_at_the_answer_to_the_last_list_prompt(tmp_path):
    root = _write(tmp_path / "root.jsonl", [
        _user("List the issues to handle"), _assistant("old list"),
        _user("list the issues to handle"), _assistant("checking"), _tool_result(), _assistant("1. a  2. b"),
        _user("what is your focus ?"), _assistant("later chatter"),
    ])
    session = forkit.snapshot(root, forkit.LIST_PROMPT)
    rows = [json.loads(line) for line in (tmp_path / f"{session}.jsonl").read_text().splitlines()]
    assert rows[-1] == _assistant("1. a  2. b")  # the turn's tool round-trip stays in; the next prompt does not
    assert len(rows) == 6


def test_no_answer_to_the_list_prompt_refuses(tmp_path):
    root = _write(tmp_path / "root.jsonl", [_user("hello"), _assistant("hi")])
    with pytest.raises(SystemExit):
        forkit.snapshot(root, forkit.LIST_PROMPT)
