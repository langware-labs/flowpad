"""A scripted ``claude -p --output-format stream-json``: a main agent, two subagents and a nested one.

The turn holds after the subagents' first steps until the file named by ``release=<path>`` in the
prompt exists, so the spec can look at the running state for as long as it needs.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from itertools import pairwise

SESSION_FLAGS = ("--session-id", "--resume")
DEBUG, DOCS, NESTED = "toolu_debug", "toolu_docs", "toolu_nested"


def session_id(args: list[str]) -> str:
    for flag, value in pairwise(args):
        if flag in SESSION_FLAGS:
            return value
    return str(uuid.uuid4())


SID = session_id(sys.argv[1:])


def emit(event: dict[str, object]) -> None:
    sys.stdout.write(json.dumps({**event, "session_id": SID, "uuid": str(uuid.uuid4())}) + "\n")
    sys.stdout.flush()


def frame(kind: str, parent: str | None, block: dict[str, object]) -> None:
    emit({"type": kind, "parent_tool_use_id": parent, "message": {"role": kind, "content": [block]}})


def say(parent: str | None, text: str) -> None:
    frame("assistant", parent, {"type": "text", "text": text})


def call(parent: str | None, call_id: str, name: str, tool_input: dict[str, str]) -> None:
    frame("assistant", parent, {"type": "tool_use", "id": call_id, "name": name, "input": tool_input})


def result(parent: str | None, call_id: str, content: str) -> None:
    frame("user", parent, {"type": "tool_result", "tool_use_id": call_id, "content": content})


def spawn(parent: str | None, call_id: str, description: str) -> None:
    call(parent, call_id, "Agent", {"description": description, "prompt": f"{description}.", "subagent_type": "general-purpose"})
    task = {"task_id": f"task_{call_id}", "tool_use_id": call_id, "description": description}
    emit({"type": "system", "subtype": "task_started", "task_type": "local_agent", **task})
    frame("user", call_id, {"type": "text", "text": f"PROMPT FOR {description}"})


def finish(parent: str | None, call_id: str, answer: str) -> None:
    """Like the real CLI: the subagent's task_notification, then its answer to the caller."""
    emit({"type": "system", "subtype": "task_notification", "task_id": f"task_{call_id}", "tool_use_id": call_id, "status": "completed"})
    result(parent, call_id, answer)


def run(prompt: str) -> None:
    release = re.search(r"release=(\S+)", prompt)
    if release is None:
        say(None, "ready")
        return
    say(None, "MAIN: sending two subagents")
    spawn(None, DEBUG, "Debug login test")
    spawn(None, DOCS, "Check the docs")
    say(DEBUG, "DEBUG: running the failing test first")
    call(DEBUG, "toolu_pytest", "Bash", {"command": "pytest tests/test_login.py"})
    spawn(DEBUG, NESTED, "Search token usage")
    say(NESTED, "NESTED: looking for every token")
    call(NESTED, "toolu_grep", "Grep", {"pattern": "refresh_token"})
    call(DOCS, "toolu_read", "Read", {"file_path": "auth.md"})
    deadline = time.monotonic() + 90
    while not os.path.exists(release.group(1)) and time.monotonic() < deadline:
        time.sleep(0.2)
    result(NESTED, "toolu_grep", "6 matches")
    say(NESTED, "Six places build the token")
    finish(DEBUG, NESTED, "Six places build the token")
    result(DEBUG, "toolu_pytest", "1 failed")
    say(DEBUG, "Stale token fixture")
    finish(None, DEBUG, "Stale token fixture")
    result(DOCS, "toolu_read", "docs")
    say(DOCS, "Docs are current")
    finish(None, DOCS, "Docs are current")
    say(None, "MAIN: the fixture is stale and the docs are current")


def main() -> None:
    args = sys.argv[1:]
    if "--version" in args or "-v" in args:
        sys.stdout.write("2.1.346 (Claude Code)\n")
        return
    if args[:2] == ["auth", "status"]:
        sys.stdout.write('{"loggedIn": true, "authMethod": "claude.ai", "email": "mock@local.test"}\n')
        return
    if "-p" not in args and "--print" not in args:
        return
    for line in sys.stdin:
        message = json.loads(line)
        if message.get("type") == "control_request":
            emit({"type": "control_response", "response": {"subtype": "success", "request_id": message["request_id"]}})
            continue
        if message.get("type") != "user":
            continue
        emit({"type": "system", "subtype": "init", "model": "fake", "tools": [], "cwd": os.getcwd()})
        run(" ".join(block.get("text", "") for block in message["message"]["content"]))
        emit({"type": "result", "subtype": "success", "is_error": False, "result": "done"})
        return


if __name__ == "__main__":
    main()
