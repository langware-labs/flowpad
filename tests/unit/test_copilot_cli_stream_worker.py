"""Unit tests for CopilotCLIStreamWorker."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
    STREAM_JSON_LINE_LIMIT_BYTES,
    AgenticContext,
    WorkerSpawnError,
)
from flow_sdk.builtin.agentic_process.cli_drivers.copilot import (
    CANCEL_GRACE_SECONDS,
    CopilotCLIStreamWorker,
)
from flow_sdk.builtin.agentic_process.cli_drivers.jsonl_tee_worker import STDERR_TAIL_BYTES
from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowElementType

from tests.utils.fake_cli import (
    fake_stream_argv,
    make_fake_cli_bin,
    patch_build_spawn,
    seed_harness_capability,
    suppress_on_path_binary,
)

# ``_build_spawn`` takes ``(context, prompt)`` and returns a 3-tuple
# ``(argv, env, stdin)`` — copilot delivers the prompt over the child's stdin
# (commit 85ec7bb6, unified AgentOptions). ``patch_build_spawn(..., stdin="")``
# reproduces that 3-tuple shape; the stdin body is ignored by the bash fake.


async def _collect(worker: CopilotCLIStreamWorker, context: AgenticContext) -> list:
    return [fd async for fd in worker.execute(prompt="hi", context=context)]


RESULT_SUCCESS = {
    "type": "result",
    "timestamp": "2026-06-06T18:45:21.532Z",
    "sessionId": "copilot-session",
    "exitCode": 0,
    "usage": {"premiumRequests": 0.33},
}


@pytest.mark.asyncio
async def test_session_id_captured_from_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    worker = CopilotCLIStreamWorker(transcript_path=tmp_path / "copilot.jsonl")
    patch_build_spawn(monkeypatch, CopilotCLIStreamWorker, fake_stream_argv([RESULT_SUCCESS], delay_ms=5), stdin="")

    await _collect(worker, AgenticContext(workdir=str(tmp_path)))

    assert worker.get_session_id() == "copilot-session"


@pytest.mark.asyncio
async def test_result_yields_result_and_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    worker = CopilotCLIStreamWorker(transcript_path=tmp_path / "copilot.jsonl")
    patch_build_spawn(monkeypatch, CopilotCLIStreamWorker, fake_stream_argv([RESULT_SUCCESS], delay_ms=5), stdin="")

    out = await _collect(worker, AgenticContext(workdir=str(tmp_path)))
    types = [fd.attributes["element-type"] for fd in out]

    assert FlowElementType.RESULT in types
    assert types[-1] == FlowElementType.END


@pytest.mark.asyncio
async def test_single_jsonl_event_larger_than_asyncio_default_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    oversized_result = {**RESULT_SUCCESS, "payload": "x" * (96 * 1024)}
    assert len(json.dumps(oversized_result).encode("utf-8")) > 64 * 1024

    worker = CopilotCLIStreamWorker(transcript_path=tmp_path / "copilot.jsonl")
    patch_build_spawn(
        monkeypatch,
        CopilotCLIStreamWorker,
        fake_stream_argv([oversized_result], delay_ms=5),
        stdin="",
    )

    out = await _collect(worker, AgenticContext(workdir=str(tmp_path)))
    types = [fd.attributes["element-type"] for fd in out]

    assert worker.get_session_id() == "copilot-session"
    assert FlowElementType.RESULT in types
    assert types[-1] == FlowElementType.END


@pytest.mark.asyncio
async def test_nonzero_exit_writes_synthetic_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    transcript = tmp_path / "copilot.jsonl"
    worker = CopilotCLIStreamWorker(transcript_path=transcript)
    patch_build_spawn(monkeypatch, CopilotCLIStreamWorker, ["bash", "-c", "printf 'bad model\\n' >&2; exit 1"], stdin="")

    out = await _collect(worker, AgenticContext(workdir=str(tmp_path)))

    assert any(fd.attributes["element-type"] == FlowElementType.ERROR for fd in out)
    assert '"type":"flowpad.error"' in transcript.read_text(encoding="utf-8")


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["kill -TERM $$", "kill -KILL $$", "exit 143"])
async def test_a_kill_from_outside_is_an_interruption_not_an_error(tmp_path, monkeypatch, ending):
    transcript = tmp_path / "copilot.jsonl"
    worker = CopilotCLIStreamWorker(transcript_path=transcript)
    patch_build_spawn(monkeypatch, CopilotCLIStreamWorker, ["bash", "-c", ending], stdin="")

    out = await _collect(worker, AgenticContext(workdir=str(tmp_path)))

    assert not any(fd.attributes["element-type"] == FlowElementType.ERROR for fd in out)
    assert '"type":"flowpad.interrupted"' in transcript.read_text(encoding="utf-8")


def _stderr_child(*statements: str) -> list[str]:
    """A child that runs ``statements`` (writing to ``sys.stderr``) and exits 1."""
    return [sys.executable, "-c", "import sys\n" + "\n".join(statements) + "\nsys.stderr.flush()\nsys.exit(1)"]


@pytest.mark.asyncio
async def test_failed_turn_reports_only_the_stderr_tail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # The worker used to keep EVERY stderr line of the turn (5 MB per 50k
    # lines, unbounded) and, on a bad exit, join all of them into one transcript
    # line and one chat error frame. Only the end of stderr explains an exit, so
    # the worker keeps a fixed byte tail and the error stays a fixed size.
    transcript = tmp_path / "copilot.jsonl"
    worker = CopilotCLIStreamWorker(transcript_path=transcript)
    patch_build_spawn(
        monkeypatch,
        CopilotCLIStreamWorker,
        _stderr_child(
            "for i in range(20000): sys.stderr.write('warn line %d some stderr noise\\n' % i)",  # ~700 KB
            "sys.stderr.write('MARKER: the real error\\n')",
        ),
        stdin="",
    )

    out = await _collect(worker, AgenticContext(workdir=str(tmp_path)))

    errors = [fd for fd in out if fd.attributes["element-type"] == FlowElementType.ERROR]
    assert len(errors) == 1
    message = str(errors[0].flow_value)
    assert len(message) <= STDERR_TAIL_BYTES
    assert message.splitlines()[-1] == "MARKER: the real error"
    assert message.splitlines()[0].startswith("warn line ")  # a whole line, not the cut fragment
    assert len(worker._stderr_tail) <= STDERR_TAIL_BYTES
    last_line = transcript.read_bytes().splitlines()[-1]
    assert b'"type":"flowpad.error"' in last_line
    # Two copies of the tail ("message" and "stderr") plus JSON escaping — not
    # the ~700 KB the child wrote.
    assert len(last_line) < 3 * STDERR_TAIL_BYTES


@pytest.mark.asyncio
async def test_stderr_line_over_reader_limit_does_not_lose_the_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # One stderr line over the reader's 4 MiB limit used to end the line-based
    # drain silently, so the real error after it was never read (and a longer
    # line left the child blocked on a full pipe: the turn never finished).
    transcript = tmp_path / "copilot.jsonl"
    worker = CopilotCLIStreamWorker(transcript_path=transcript)
    patch_build_spawn(
        monkeypatch,
        CopilotCLIStreamWorker,
        _stderr_child(
            f"sys.stderr.write('x' * {STREAM_JSON_LINE_LIMIT_BYTES + 4096} + '\\n')",
            "sys.stderr.write('MARKER: the real error\\n')",
        ),
        stdin="",
    )

    out = await _collect(worker, AgenticContext(workdir=str(tmp_path)))

    errors = [fd for fd in out if fd.attributes["element-type"] == FlowElementType.ERROR]
    assert len(errors) == 1
    assert str(errors[0].flow_value).splitlines()[-1] == "MARKER: the real error"
    assert '"type":"flowpad.error"' in transcript.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_missing_binary_writes_terminal_error_and_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Discovery recorded a folder without the binary → the transcript gets the
    # flowpad.error terminal event (tail_status → FAILED), the stream carries
    # ERROR + END, and the typed WorkerSpawnError propagates so the turn
    # runner latches status=FAILED + start_failure.
    empty_dir = tmp_path / "empty-bin"
    empty_dir.mkdir()
    monkeypatch.setenv("PATH", os.pathsep.join(["/usr/bin", "/bin"]))
    # The empty discovered folder must be the only place copilot could resolve;
    # suppress any host copilot (this sandbox ships /usr/bin/copilot) so
    # resolve_worker_argv0 can't rescue the spawn off the service PATH.
    suppress_on_path_binary(monkeypatch, "copilot")
    seed_harness_capability(monkeypatch, "copilot", empty_dir)
    transcript = tmp_path / "copilot.jsonl"
    worker = CopilotCLIStreamWorker(transcript_path=transcript)

    out = []
    with pytest.raises(WorkerSpawnError, match="not found on worker PATH"):
        async for fd in worker.execute(
            prompt="hi", context=AgenticContext(workdir=str(tmp_path), session_id="missing-bin")
        ):
            out.append(fd)
    types = [fd.attributes["element-type"] for fd in out]

    assert types == [FlowElementType.ERROR, FlowElementType.END]
    text = transcript.read_text(encoding="utf-8")
    assert '"type":"flowpad.error"' in text
    assert "not found on worker PATH" in text


def test_build_spawn_uses_absolute_discovered_copilot_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """D02 parity with codex: argv[0] resolves to the discovered absolute
    executable even when the context env_vars carry their own PATH pin."""
    bin_dir, copilot = make_fake_cli_bin(tmp_path, "copilot")
    stripped = os.pathsep.join(["/usr/bin", "/bin"])
    monkeypatch.setenv("PATH", stripped)
    seed_harness_capability(monkeypatch, "copilot", bin_dir)
    ctx = AgenticContext(
        workdir=str(tmp_path),
        env_vars={"PATH": f"{tmp_path / 'venv-bin'}{os.pathsep}{stripped}"},
    )

    argv, env, _stdin = CopilotCLIStreamWorker()._build_spawn(ctx, "hi")

    assert argv[0] == str(copilot)
    assert env["PATH"].split(os.pathsep)[0] == str(bin_dir)


@pytest.mark.asyncio
async def test_a_stop_while_the_process_is_spawning_still_ends_the_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Stop before the CLI process exists (it is still being spawned): the turn must still end, not run on."""
    transcript = tmp_path / "copilot.jsonl"
    worker = CopilotCLIStreamWorker(transcript_path=transcript)
    patch_build_spawn(monkeypatch, CopilotCLIStreamWorker, ["bash", "-c", "sleep 60"], stdin="")
    ctx = AgenticContext(workdir=str(tmp_path))

    async def _run():
        async for _ in worker.execute(prompt="hi", context=ctx):
            pass

    task = asyncio.create_task(_run())
    await asyncio.sleep(0)  # the turn has started; its process has not been spawned yet
    assert worker._proc is None
    await worker.close_session()
    await asyncio.wait_for(task, timeout=CANCEL_GRACE_SECONDS + 2)
    assert '"type":"flowpad.interrupted"' in transcript.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_close_session_terminates_and_writes_interrupted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    transcript = tmp_path / "copilot.jsonl"
    worker = CopilotCLIStreamWorker(transcript_path=transcript)
    patch_build_spawn(monkeypatch, CopilotCLIStreamWorker, ["bash", "-c", "sleep 60"], stdin="")
    ctx = AgenticContext(workdir=str(tmp_path))

    out: list = []

    async def _run():
        async for fd in worker.execute(prompt="hi", context=ctx):
            out.append(fd)

    task = asyncio.create_task(_run())
    await asyncio.sleep(0.2)
    await worker.close_session()
    await asyncio.wait_for(task, timeout=CANCEL_GRACE_SECONDS + 2)

    assert '"type":"flowpad.interrupted"' in transcript.read_text(encoding="utf-8")
    # A user-requested cancel renders as the canonical turn-abort STATUS —
    # never an ERROR frame (a stop must not look like a crash in the chat).
    subtypes = [fd.attributes.get("subtype") for fd in out]
    assert "turn_aborted" in subtypes
    assert any(fd.attributes.get("turn-terminated") == "true" for fd in out)
    from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowElementType

    assert not any(fd.attributes.get("element-type") == FlowElementType.ERROR for fd in out)
