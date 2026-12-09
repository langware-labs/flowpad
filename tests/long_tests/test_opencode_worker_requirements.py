"""Long test: the worker requirements OpenCode has no other live proof for.

``worker_spec/worker_check_list.md`` is the requirement list. The multi-vendor long tests already
run a real OpenCode through MCP, the transcript cache (two turns on one session, so resume too),
process hooks and the system prompt. What is left has no live row anywhere: a tool turn paired
with its result, usage and cost, cancel, a failing turn, and an approval nobody can give.

Every test is one real turn built to finish well under ten seconds on a fast model.

Funded like every opencode row (``conftest._fund_opencode_rows``): an OpenRouter key, or -- to
prove the requirements over a chosen root -- a public hub endpoint:

    DEEP_TESTING=true FLOWPAD_HUB_URL=http://localhost:<port> \
    OPENCODE_TEST_LLM_ENDPOINT=llm_endpoint-<uuid> \
        uv run pytest tests/long_tests/test_opencode_worker_requirements.py -v

NOTE: this module must stay listed in ``conftest._REAL_HOME_TEST_MODULES`` -- the opencode binary
is found under the real HOME.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_is_installed
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.transcript_analyzer.entry import EntryKind
from flow_sdk.transcript_analyzer.pricing import total_cost_usd
from tests.long_tests._transcript_helpers import assert_prompt_ok, safe_exit
from tests.long_tests.conftest import llm_test_endpoint
from tests.test_settings import test_service_config

pytestmark = [
    pytest.mark.skipif(not test_service_config.deep_testing, reason="needs DEEP_TESTING: a real CLI, real tokens"),
    pytest.mark.skipif(not worker_is_installed("opencode"), reason="opencode is not installed"),
    pytest.mark.asyncio,
    pytest.mark.parametrize("worker", ["opencode"]),  # the id ``_fund_opencode_rows`` funds by
    pytest.mark.timeout(30),  # do not increase timeout without approval
]

#: One turn's budget. A turn that outlives it FAILS: the cap is the requirement, not a wait.
_TURN_GUARD_SECONDS = 10
_DONE = ("complete", "error", "interrupted")


async def _process(tmp_path: Path, **kwargs) -> AgenticProcess:
    return await AgenticProcess(
        worker_type=WorkerType.OPENCODE, workdir=str(tmp_path), pty_mode=False, visible=False, **kwargs
    ).save()


async def _settled(process: AgenticProcess, *, until=_DONE, busy: bool = False) -> tuple[AgenticProcess, dict]:
    """The process row, and its API view, once the turn reached one of ``until`` with that ``busy``."""
    deadline = time.monotonic() + _TURN_GUARD_SECONDS
    view: dict = {}
    while time.monotonic() < deadline:
        fresh = await AgenticProcess.get_by_id(process.id) or process
        view = fresh.model_dump(mode="json")
        if view["worker_status"] in until and bool(view["busy"]) is busy:
            return fresh, view
        await asyncio.sleep(0.2)
    pytest.fail(
        f"opencode: turn not settled within {_TURN_GUARD_SECONDS}s "
        f"(worker_status={view.get('worker_status')!r}, busy={view.get('busy')}, "
        f"detail={view.get('worker_status_detail')!r})"
    )


def _entries(process: AgenticProcess) -> list:
    transcript = process._load_transcript()
    return list(transcript.entries) if transcript else []


async def test_turn_completes_with_usage_and_cost(worker: str, tmp_path: Path):
    process = await _process(tmp_path)
    try:
        assert_prompt_ok(await process.prompt('Reply with exactly the single word "pong" and nothing else.'))
        done, view = await _settled(process)
        assert view["worker_status"] == "complete", view["worker_status_detail"]
        assert done.session_id and done.session_id.startswith("ses_"), done.session_id
        if endpoint := llm_test_endpoint("opencode")[0]:
            assert done.resolved_llm_endpoint_typeid == endpoint

        entries = _entries(done)
        kinds = [entry.kind for entry in entries]
        assert EntryKind.USER_MESSAGE in kinds and EntryKind.ASSISTANT_MESSAGE in kinds, kinds
        usage = [entry for entry in entries if entry.kind is EntryKind.TOKEN_USAGE]
        assert {entry.io for entry in usage} >= {"input", "output"}, [entry.io for entry in usage]
        assert all(entry.count > 0 and entry.model for entry in usage if entry.io in ("input", "output"))
        assert total_cost_usd("opencode", done.transcript_path) > 0
    finally:
        await asyncio.shield(safe_exit(process))


async def test_tool_call_pairs_with_its_result(worker: str, tmp_path: Path):
    nonce = uuid.uuid4().hex[:12]
    process = await _process(tmp_path)
    try:
        assert_prompt_ok(
            await process.prompt(f"Run the shell command `echo {nonce}` once, then reply with exactly: done")
        )
        done, view = await _settled(process)
        assert view["worker_status"] == "complete", view["worker_status_detail"]
        calls = [entry for entry in _entries(done) if entry.kind is EntryKind.SHELL_COMMAND]
        assert len(calls) == 1, [entry.kind for entry in _entries(done)]
        assert calls[0].tool_use_id and nonce in calls[0].command
        assert nonce in (calls[0].stdout_preview or ""), "the tool result did not land on its call"
    finally:
        await asyncio.shield(safe_exit(process))


async def test_cancel_mid_turn_is_interrupted_and_the_session_survives(worker: str, tmp_path: Path):
    process = await _process(tmp_path)
    try:
        assert_prompt_ok(await process.prompt("Run the shell command `sleep 20`, then reply with exactly: late"))
        # The step is in flight; opencode prints nothing more until the tool returns.
        await _settled(process, until=("thinking", "tool_running"), busy=True)
        cancelled = await process._http_cancel_prompt()
        assert cancelled.data["cancelled"] is True
        done, view = await _settled(process)
        assert view["worker_status"] == "interrupted", view
        # Told not to pick the cancelled command up again: a model that does spends the turn in it.
        assert_prompt_ok(
            await process.prompt("Forget the previous request and run no command. Reply with exactly: again")
        )
        resumed, view = await _settled(process, until=("complete",))
        assert resumed.session_id == done.session_id
    finally:
        await asyncio.shield(safe_exit(process))


async def test_a_model_the_endpoint_refuses_ends_in_error(worker: str, tmp_path: Path):
    process = await _process(tmp_path, cli_config={"model": "openrouter/z-ai/no-such-model"})
    try:
        await process.prompt("Reply with exactly the single word: pong")
        _, view = await _settled(process)
        assert view["worker_status"] == "error", view
    finally:
        await asyncio.shield(safe_exit(process))


async def test_without_the_bypass_an_approval_does_not_hang_the_turn(worker: str, tmp_path: Path):
    """No ``--auto``: a write outside the workdir needs an approval nobody is there to give."""
    workdir, outside = tmp_path / "work", tmp_path / "outside"
    workdir.mkdir(), outside.mkdir()
    process = await _process(workdir, cli_config={"permission_mode": "default"})
    try:
        target = outside / "blocked.txt"
        assert_prompt_ok(await process.prompt(f"Write the word x to the file {target}, then reply: done"))
        done, view = await _settled(process)
        assert view["worker_status"] in ("complete", "error"), view
        assert not target.exists(), "an unapproved write outside the workdir went through"
        writes = [entry for entry in _entries(done) if entry.kind is EntryKind.FILE_WRITE]
        assert writes and all(entry.is_error for entry in writes), "the refusal is not on the transcript"
    finally:
        await asyncio.shield(safe_exit(process))
