"""When a message is tagged, its conversation is filed: a project, and the earlier conversation it belongs under.

``note`` is called from the one place a message's classification settles. It only schedules: the
agent takes seconds, and neither the tag write nor the message's automations wait for it. Modelled
on the session recap's trigger (``builtin/agentic_process/recap_trigger``), whose launch rules it
shares: the small model on Claude's own sign-in, a folder outside every project, nothing left behind.
"""

from __future__ import annotations

import asyncio
import logging
import time

from flow_sdk import toplog
from flow_sdk.request_context.detached import create_detached_task

_log = logging.getLogger(__name__)

#: Filing agents running at once: a burst of mail queues, it does not fan out.
MAX_RUNS = 3

#: conversation id -> its run. One run per conversation, however many of its messages are tagged meanwhile.
_RUNS: dict[str, asyncio.Task] = {}
#: None until the server turns filing on (``start``): a script or a test that tags a message launches no agent.
_slots: asyncio.Semaphore | None = None


class NoFiling(Exception):
    """This message is not filed; the message says why."""


def start() -> None:
    global _slots
    _slots = asyncio.Semaphore(MAX_RUNS)


async def stop() -> None:
    global _slots
    _slots = None   # the limiter belongs to the loop that ran it
    runs = list(_RUNS.values())
    for task in runs:
        task.cancel()
    await asyncio.gather(*runs, return_exceptions=True)


def note(message_id: str, conversation_id: str | None) -> None:
    """A message's classification succeeded: file its conversation, unless a run for it is already on."""
    if _slots is None or not conversation_id or conversation_id in _RUNS:
        return
    toplog.log("filing", "filing scheduled message=%s conversation=%s running=%d", message_id, conversation_id, len(_RUNS))
    _RUNS[conversation_id] = create_detached_task(_run(message_id, conversation_id), name=f"filing-{conversation_id[:8]}")


async def _ask(message, conversation, owner: str):
    """One answer from the ``message-filing`` agent. Raises :class:`NoFiling` when there is none to give."""
    from flow_sdk.builtin.agentic_process.recap_run import (  # noqa: PLC0415
        NoRecap,
        _require_harness_login,
        forget_agent,
        runs_root,
    )
    from flow_sdk.core.compute.process_step import launch_step_process  # noqa: PLC0415
    from flow_sdk.stream_inbox.filing import FILING_AGENT, build_context, filing_from_reply  # noqa: PLC0415

    try:
        await _require_harness_login()
    except NoRecap as why:
        raise NoFiling("Claude is not signed in on this machine, so no message is filed.") from why
    context = await build_context(message, conversation, owner)
    if not context.projects and not context.conversations:
        raise NoFiling("There is no project and no earlier conversation to file it under.")
    workdir = runs_root()
    workdir.mkdir(parents=True, exist_ok=True)
    executors: set[str] = set()
    try:
        said = await launch_step_process(
            agent=FILING_AGENT,
            prompt=context.prompt,
            name="Message filing",
            workdir=workdir,
            on_status=lambda progress: executors.add(progress.executor) if progress.executor else None,
            # Never the prompt: it carries other people's words.
            remember_prompt=False,
        )
        if said.executor:
            executors.add(said.executor)
        if not said.ok:
            raise NoFiling(said.detail or "The message could not be filed.")
        try:
            return filing_from_reply(said.text, context)
        except ValueError as error:
            raise NoFiling(f"The filing agent's answer is not a filing: {error}") from error
    finally:
        for executor in executors:
            await forget_agent(executor)


async def _run(message_id: str, conversation_id: str) -> None:
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.stream_inbox.filing import apply, fileable  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import default_owner, owner_of  # noqa: PLC0415

    slots, t0 = _slots, time.monotonic()
    try:
        if slots is None:
            return
        async with slots:
            message, conversation, owner = await asyncio.gather(
                FlowMessage.get_by_id(message_id), Conversation.get_by_id(conversation_id), default_owner())
            # Only the person's own inbox is grouped (an agent's inbox is its own), and a conversation
            # that is already a parent stays one: a group has one level.
            if (
                message is None or owner is None or not fileable(conversation) or conversation.system
                or await owner_of(conversation, local_owner=owner) != owner
                or await Conversation.get_one({"parent_conversation_id": conversation_id}) is not None
            ):
                toplog.log("filing", "filing skip conversation=%s", conversation_id)
                return
            filing = await _ask(message, conversation, str(owner))
            kept = await apply(conversation_id, filing, str(owner))
        toplog.log("filing", "filed conversation=%s ms=%.0f confidence=%s project=%s under=%s",
                   conversation_id, (time.monotonic() - t0) * 1000, kept.confidence, kept.project, kept.duplicate_of)
    except NoFiling as why:
        toplog.log("filing", "filing none conversation=%s why=%s", conversation_id, why)
        _log.info("conversation %s is not filed: %s", conversation_id, why)
    except Exception:
        _log.exception("filing conversation %s failed", conversation_id)
    finally:
        _RUNS.pop(conversation_id, None)
