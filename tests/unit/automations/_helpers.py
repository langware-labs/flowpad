"""Shared helpers for the Automations tests: build rules, drain background work, read history."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable

import flow_sdk
from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process import agentic_process as ap_module
from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.cli_drivers.claude.driver import ClaudeDriver
from flow_sdk.builtin.agentic_process.cli_drivers.headless_turn import run_headless_turn
from flow_sdk.builtin.compute_op import ComputeOp
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.trigger import Trigger
from flow_sdk.schema.data_spec.trigger_types import TriggerType
from flow_sdk.stream_inbox import message_tags
from flow_sdk.stream_inbox.message_subject import MESSAGE_PROJECTED

SHIPPED_OPS = Path(flow_sdk.__file__).parent / "system_projects/flowpad_assistant/agentic-assets/compute_op"

#: Drain rounds before we call it a runaway — bounds handler-emits-handler
#: recursion and FAILS when hit; not a time budget.
_MAX_DRAIN_ROUNDS = 50


async def settle() -> None:
    """Await every task the bus, a test run, or a tag fire scheduled — never a sleep."""
    from flow_sdk.automations import run_once
    from flow_sdk.tags.bus import drain

    current = asyncio.current_task()
    for _ in range(_MAX_DRAIN_ROUNDS):
        await drain()  # the bus's own handlers, by the bus's own drain
        pending = [t for t in run_once._inflight if t is not current and not t.done()]
        if not pending:
            return
        await asyncio.gather(*pending, return_exceptions=True)
    raise AssertionError("background work never went quiet")


def rule(kind: TriggerType, **kw: Any) -> Trigger:
    """An unsaved Trigger of ``kind`` with a unique name (history is filed by name)."""
    import uuid

    defaults: dict[str, Any] = dict(name=f"auto-{kind.value}-{uuid.uuid4().hex[:8]}",
                                    trigger_type=kind, scope="user")
    if kind == TriggerType.TAG:
        defaults["tag_pattern"] = "drill.*"
    if kind == TriggerType.SCHEDULE:
        defaults.update(expr="0 9 * * 1-5", sched_trigger_type="cron")
    defaults.update(kw)
    return Trigger(**defaults)


async def tag_rule(**fields: Any) -> Trigger:
    """A saved rule for the messages given a tag of its own."""
    tag = f"qa.{mint_uuid()}"
    return await rule(TriggerType.TAG, name=tag, scope="system", tag_pattern=MESSAGE_PROJECTED, message_tags=[tag], **fields).save()


async def tagged_message(of: Trigger, owner: str, project_id: str, text: str = "please look") -> FlowMessage:
    """A message in a conversation of its own, given *of*'s tag: its queue holds the rule, not yet run."""
    conversation = Conversation(id=mint_uuid(), title="c", project_id=project_id)
    await conversation.save(owner)
    message = await FlowMessage(text=text, conversation_id=str(conversation.id)).save()
    await message_tags.change_tags(message.id, add=of.message_tags)
    return message


def use_shipped_ops(monkeypatch: Any) -> None:
    """The steps Flowpad ships, read from their own folders: the test database indexes none."""
    async def shipped(_cls, name):
        return ComputeOp(name=name, asset_ref=str(SHIPPED_OPS / name))

    monkeypatch.setattr(ComputeOp, "by_name", classmethod(shipped))


def history(trigger: Trigger) -> list[dict[str, Any]]:
    """This rule's log rows, OLDEST first."""
    from flow_sdk.fs_store.operations.trigger_log import discover

    return list(reversed(discover(trigger.name, limit=100)))


class Agent(ClaudeDriver):
    """A session's worker as a Python function: ``play(session, prompt)`` is one turn of the agent.

    Only the model is swapped: the driver is the real one and so is the turn — admission, busy, the
    queue held behind it, the drain at its end. ``heard`` is every prompt a turn took; ``await turn()``
    is the next turn that ENDED, so a test waits for the agent instead of sleeping."""

    def __init__(self, play: Callable[[AgenticProcess, str], Awaitable[None]]) -> None:
        self.play, self.heard, self._ended = play, [], asyncio.Queue()

    async def turn(self) -> str:
        return await self._ended.get()

    async def headless_prompt(self, process: AgenticProcess, instruction: str) -> Any:
        taken = await run_headless_turn(self, process, _Turn(self, process), prompt=instruction, context=None,
                                        logger=logging.getLogger(__name__))
        ap_module._PROMPT_TASKS[str(process.id)].add_done_callback(lambda _: self._ended.put_nowait(instruction))
        return taken


class _Turn:
    transcript_path = None

    def __init__(self, agent: Agent, session: AgenticProcess) -> None:
        self.agent, self.session = agent, session

    def get_session_id(self) -> None:
        return None

    async def execute(self, *, prompt: str, context: Any):  # noqa: ARG002 — a worker's contract
        self.agent.heard.append(prompt)
        await self.agent.play(self.session, prompt)
        return
        yield  # an async generator, as a worker's turn is
