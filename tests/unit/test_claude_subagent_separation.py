"""Live frames from the Claude worker say which agent produced them. FLOWPAD-2352.

``parent-tool-use-id`` is the ``tool-use-id`` of the call that started the subagent;
main-agent frames do not have it. The mocked stream has two subagents running at
once and one nested inside the first.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process.cli_drivers.claude import ClaudeCLIStreamWorker
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import AgenticContext
from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData
from tests.utils.fake_cli import patch_build_spawn

Block = dict[str, object]
Event = dict[str, object]

MAIN = None
FIRST = "toolu_first"
SECOND = "toolu_second"
NESTED = "toolu_nested"


def event(kind: str, parent: str | None, block: Block) -> Event:
    return {"type": kind, "parent_tool_use_id": parent, "message": {"content": [block]}}


def text(value: str) -> Block:
    return {"type": "text", "text": value}


def call(call_id: str, name: str) -> Block:
    return {"type": "tool_use", "id": call_id, "name": name, "input": {}}


def result(call_id: str) -> Block:
    return {"type": "tool_result", "tool_use_id": call_id, "content": "ok"}


STREAM: list[Event] = [
    {"type": "system", "subtype": "init", "session_id": "session-1"},
    event("assistant", MAIN, text("main: delegating")),
    event("assistant", MAIN, call(FIRST, "Agent")),
    event("assistant", MAIN, call(SECOND, "Agent")),
    event("user", FIRST, text("first: prompt")),
    event("user", SECOND, text("second: prompt")),
    event("assistant", FIRST, {"type": "thinking", "thinking": "first: thinking"}),
    event("assistant", SECOND, text("second: reading")),
    event("assistant", FIRST, call(NESTED, "Agent")),
    event("assistant", SECOND, call("toolu_read", "Read")),
    event("assistant", NESTED, text("nested: working")),
    event("user", SECOND, result("toolu_read")),
    event("user", FIRST, result(NESTED)),
    event("assistant", FIRST, text("first: finished")),
    event("user", MAIN, result(FIRST)),
    event("user", MAIN, result(SECOND)),
    event("assistant", MAIN, text("main: done")),
    {"type": "result", "subtype": "success"},
]

CONVERSATION = {"chat", "reasoning", "user-message", "tool-call", "tool-result"}


def label(frame: FlowData) -> str:
    kind = str(frame.attributes["element-type"])
    if kind in ("tool-call", "tool-result"):
        return f"{kind} {frame.attributes['tool-use-id']}"
    return str(frame.flow_value)


async def frames_of(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[FlowData]:
    # A Python stand-in for the CLI, not ``fake_stream_argv``: ``bash -c`` does not run on Windows.
    lines = tmp_path / "stream.jsonl"
    lines.write_text("".join(json.dumps(row) + "\n" for row in STREAM), encoding="utf-8")
    emit = "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())"
    patch_build_spawn(monkeypatch, ClaudeCLIStreamWorker, [sys.executable, "-c", emit, str(lines)], env=dict(os.environ))
    context = AgenticContext(workdir=str(tmp_path))
    frames = [fd async for fd in ClaudeCLIStreamWorker().execute(prompt="hi", context=context)]
    return [fd for fd in frames if str(fd.attributes["element-type"]) in CONVERSATION]


@pytest.mark.asyncio
async def test_each_agent_gets_only_its_own_frames(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    by_agent: dict[str | None, list[str]] = {}
    for frame in await frames_of(tmp_path, monkeypatch):
        by_agent.setdefault(frame.attributes.get("parent-tool-use-id"), []).append(label(frame))

    assert by_agent == {
        MAIN: [
            "main: delegating",
            f"tool-call {FIRST}",
            f"tool-call {SECOND}",
            f"tool-result {FIRST}",
            f"tool-result {SECOND}",
            "main: done",
        ],
        FIRST: [
            "first: prompt",
            "first: thinking",
            f"tool-call {NESTED}",
            f"tool-result {NESTED}",
            "first: finished",
        ],
        SECOND: ["second: prompt", "second: reading", "tool-call toolu_read", "tool-result toolu_read"],
        NESTED: ["nested: working"],
    }


@pytest.mark.asyncio
async def test_main_frames_do_not_carry_the_attribute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    frames = await frames_of(tmp_path, monkeypatch)
    main = [fd for fd in frames if label(fd).startswith("main:")]
    assert main and all("parent-tool-use-id" not in fd.attributes for fd in main)


@pytest.mark.asyncio
async def test_attribute_survives_the_xml_form(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    frames = await frames_of(tmp_path, monkeypatch)
    nested = next(fd for fd in frames if label(fd) == "nested: working")
    assert f'parent-tool-use-id="{NESTED}"' in nested.to_xml
