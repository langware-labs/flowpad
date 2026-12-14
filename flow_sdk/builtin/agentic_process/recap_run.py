"""Writing one recap: the session's digest, read by the ``recap`` agent on the small model.

The agent runs in a folder of this instance, outside every project, and is deleted when it
answered — its row, its records and its transcript — so a recap leaves nothing in any list of sessions.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from flow_sdk.builtin.agentic_process.session_status import error_turn
from flow_sdk.schema.data_spec.recap_spec import RecapSpec
from flow_sdk.transcript_analyzer.recap import RECAP_AGENT, recap_digest, recap_from_reply, recap_prompt, timeout_facts

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess

RUNS_DIR = "recap-runs"
#: The status a tail guesses from a quiet transcript: its recap also judges whether the turn is really stuck.
TIMEOUT_STATUS = error_turn("timeout")


class NoRecap(Exception):
    """This session has no recap now; the message says why."""


def runs_root() -> Path:
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    return get_instance_settings().instance_dir / RUNS_DIR


def _failure(process: "AgenticProcess", status: str, launch: dict | None) -> str:
    """What stopped the session, in the product's own words; "" when nothing did."""
    from flow_sdk.builtin.agentic_process import session_status as ss  # noqa: PLC0415

    if ss.family(status) != "error":
        return ""
    launch = launch or process.launch_failure or {}
    parts = [str(launch.get("detail") or ""), str(launch.get("evidence") or "")]
    if not any(parts):
        detail = process._worker_status_detail(process.fetch_worker_status())
        parts = [detail.text if detail else ""]
    return "\n".join(part.strip() for part in parts if part.strip())[:1200]


async def _digest(process: "AgenticProcess") -> str:
    """The digest of the transcript as the FILE stands. The status moves when the turn ends, and the
    live parsed copy can still be one turn behind; then the file is parsed here, off the loop. Never
    by telling the streamer the file changed: that reaches the status while the turn is still closing
    and puts the session back to working."""
    streamer, path = process._transcript_streamer(), process.transcript_path
    try:
        behind = streamer is not None and streamer.transcript._byte_offset < Path(path).stat().st_size
    except (OSError, AttributeError, TypeError):
        behind = False
    if not behind:
        return await process._read_transcript(recap_digest) or ""
    transcript = await asyncio.to_thread(process._load_transcript)
    return recap_digest(transcript) if transcript is not None else ""


async def _require_harness_login() -> None:
    """A recap is spent on Claude's own sign-in, never on a stored key or a hub budget: the person
    never asked for it, and a key it gets refused on is latched as rejected for every session."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_box_llm_endpoint  # noqa: PLC0415
    from flow_sdk.builtin.llm_endpoint import LLMEndpointKind  # noqa: PLC0415

    funded = await resolve_box_llm_endpoint("claude_code")
    if funded is None or funded.endpoint.kind != LLMEndpointKind.DEVICE:
        raise NoRecap("Claude is not signed in on this machine, so no recap is written.")


async def forget_agent(executor: str) -> None:
    """Delete the agent's row, records and transcript — and the folder its harness kept the transcript in."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415 -- cycle
    from flow_sdk.core.compute.it_session import forget_process  # noqa: PLC0415

    agent = await AgenticProcess.get_by_typeid(executor)
    transcript = agent.transcript_path if agent is not None else None
    await forget_process(executor)
    if transcript is not None:
        # Only what is empty goes: another recap may be running beside this one. ``memory`` is the
        # harness's own (empty) folder for a working directory it has seen.
        for folder in (transcript.parent / "memory", transcript.parent):
            try:
                folder.rmdir()
            except OSError:
                break


async def write_recap(process: "AgenticProcess", *, status: str = "", launch_failure: dict | None = None) -> RecapSpec:
    """The recap of *process* as it stands now. Raises :class:`NoRecap` when there is none to give.

    *status* and *launch_failure* are the caller's when it knows them before the row is saved
    (the trigger runs on the status decision itself)."""
    status = status or process.status
    digest = await _digest(process)
    failure = _failure(process, status, launch_failure)
    if not digest and not failure:
        raise NoRecap("This session has no transcript to recap yet.")
    timeout = await asyncio.to_thread(timeout_facts, process.transcript_path) if status == TIMEOUT_STATUS else ""
    reply = await run_recap_agent(
        RECAP_AGENT, recap_prompt(digest, status=status, failure=failure, timeout=timeout), name="Session recap"
    )
    try:
        return recap_from_reply(reply)
    except ValueError as error:
        raise NoRecap(f"The recap agent's answer is not a recap: {error}") from error


async def run_recap_agent(agent: str, prompt: str, *, name: str) -> str:
    """Run a recap *agent* on *prompt* in ONE reply, on the harness's own sign-in, and forget it: its
    row, records and transcript are deleted once it answered. Raises :class:`NoRecap` when it could not."""
    from flow_sdk.core.compute.process_step import launch_step_process  # noqa: PLC0415

    await _require_harness_login()
    # One folder of this instance for every run: outside every project, and the agent opens no file in it.
    workdir = runs_root()
    workdir.mkdir(parents=True, exist_ok=True)
    executors: set[str] = set()
    try:
        said = await launch_step_process(
            agent=agent,
            prompt=prompt,
            name=name,
            workdir=workdir,
            on_status=lambda progress: executors.add(progress.executor) if progress.executor else None,
            # Never the prompt: it carries the session's own words.
            remember_prompt=False,
        )
        if said.executor:
            executors.add(said.executor)
        if not said.ok:
            raise NoRecap(said.detail or "The recap could not be written.")
        return said.text
    finally:
        for executor in executors:
            await forget_agent(executor)
