"""``run_shell`` — the only wizard module that actually spawns a process.

Deliberately no timeout test. Asserting a timeout means waiting for one, which
is a wall-clock test wearing a unit test's clothes; the timeout POLICY (an
unanswered check resolves to EXECUTE, never SATISFIED) is asserted purely in
``test_wizard_check_outcome.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from flow_sdk.core.compute.exec import run_shell

pytestmark = [
    pytest.mark.timeout(5),
    pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell built-ins"),
]


@pytest.mark.asyncio
async def test_exit_code_is_reported_verbatim(tmp_path):
    result = await run_shell("exit 3", timeout_seconds=5, workdir=Path(tmp_path), platform="linux")
    assert result.returncode == 3
    assert not result.ok
    assert not result.timed_out


@pytest.mark.asyncio
async def test_success_is_exit_zero(tmp_path):
    result = await run_shell("exit 0", timeout_seconds=5, workdir=Path(tmp_path), platform="linux")
    assert result.ok


@pytest.mark.asyncio
async def test_stdout_is_captured(tmp_path):
    result = await run_shell("echo hi", timeout_seconds=5, workdir=Path(tmp_path), platform="linux")
    assert "hi" in result.stdout


@pytest.mark.asyncio
async def test_a_step_can_see_its_own_identity(tmp_path):
    result = await run_shell(
        "echo $FLOWPAD_WIZARD_STEP",
        timeout_seconds=5,
        workdir=Path(tmp_path),
        extra_env={"FLOWPAD_WIZARD_STEP": "python3"},
        platform="linux",
    )
    assert "python3" in result.stdout


@pytest.mark.asyncio
async def test_stdin_is_closed_so_a_prompt_cannot_hang_a_headless_run(tmp_path):
    """An installer that decides to ask a question must fail on a closed stdin
    rather than block forever waiting for an answer nobody is there to give."""
    result = await run_shell("read x", timeout_seconds=5, workdir=Path(tmp_path), platform="linux")
    assert not result.timed_out, "a read on closed stdin must return, not wait"


@pytest.mark.asyncio
async def test_the_tail_prefers_stderr_because_that_is_where_the_reason_is(tmp_path):
    result = await run_shell(
        "echo out; echo boom 1>&2; exit 1",
        timeout_seconds=5,
        workdir=Path(tmp_path),
        platform="linux",
    )
    assert "boom" in result.tail()


@pytest.mark.asyncio
async def test_a_command_runs_in_the_wizard_workdir(tmp_path):
    result = await run_shell("pwd", timeout_seconds=5, workdir=Path(tmp_path), platform="linux")
    assert str(tmp_path) in result.stdout


@pytest.mark.asyncio
async def test_on_output_fires_when_the_command_writes_and_not_when_it_is_silent(tmp_path):
    """The one real sign of life a shell step gives: bytes on stdout or stderr. A silent command
    reports none, so a caller can tell a quiet install from one that is still talking."""
    heard = []
    await run_shell(
        "echo hi; echo oops >&2",
        timeout_seconds=5,
        workdir=Path(tmp_path),
        platform="linux",
        on_output=lambda _line: heard.append(1),
    )
    assert len(heard) >= 2  # stdout and stderr each spoke

    quiet = []
    await run_shell(
        "exit 0", timeout_seconds=5, workdir=Path(tmp_path), platform="linux", on_output=lambda: quiet.append(1)
    )
    assert quiet == []


@pytest.mark.asyncio
async def test_an_output_observer_that_raises_never_fails_the_command(tmp_path):
    def boom():
        raise RuntimeError("observer bug")

    result = await run_shell("echo hi", timeout_seconds=5, workdir=Path(tmp_path), platform="linux", on_output=boom)
    assert result.ok and "hi" in result.stdout


def test_flow_env_pins_test_sandbox_only_for_test_instance(monkeypatch, tmp_path):
    """TestInstanceSettings keys its sandbox off os.getpid() when FLOWPAD_TEST_SANDBOX is unset,
    so flow_env() must propagate the parent's sandbox alongside FLOW_INSTANCE=test — and leave
    non-test instances untouched."""
    from flow_sdk.core.compute.exec import flow_env
    from flow_sdk.instance_settings import get_instance_settings, reset_instance_settings

    monkeypatch.setenv("FLOW_INSTANCE", "test")
    monkeypatch.delenv("FLOWPAD_TEST_SANDBOX", raising=False)
    reset_instance_settings()
    try:
        settings = get_instance_settings()
        assert settings.instance_name == "test"
        env = flow_env()
        assert env["FLOW_INSTANCE"] == "test"
        assert env["FLOWPAD_TEST_SANDBOX"] == str(settings.user_home)

        monkeypatch.setenv("FLOW_INSTANCE", "prod")
        monkeypatch.setenv("FLOW_HOME", str(tmp_path / ".flow"))
        reset_instance_settings()
        prod_env = flow_env()
        assert prod_env["FLOW_INSTANCE"] == "prod"
        assert "FLOWPAD_TEST_SANDBOX" not in prod_env
    finally:
        reset_instance_settings()


def test_worker_child_resolves_parent_markdown_index_summaries_dir(monkeypatch):
    """A worker child spawned under the test instance must resolve the parent's per-entity
    file_summaries_dir instead of minting a fresh flowpad-test-<child_pid> sandbox."""
    import os
    import shutil
    import subprocess
    from types import SimpleNamespace

    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import apply_worker_env
    from flow_sdk.fs_store.operations.markdown_index import file_summaries_dir
    from flow_sdk.instance_settings import reset_instance_settings

    monkeypatch.setenv("FLOW_INSTANCE", "test")
    monkeypatch.delenv("FLOWPAD_TEST_SANDBOX", raising=False)
    reset_instance_settings()
    entity_id = "16c40f76-6d9f-4a7d-b875-91282c3db4ee"
    parent_summaries = file_summaries_dir(entity_id)
    try:
        proc = SimpleNamespace(
            id="proc-test-sandbox",
            get_type=lambda: "agentic_process",
            context_data={},
            driver=SimpleNamespace(name="other", session_store_env={}),
        )
        worker_env = dict(os.environ)
        worker_env.pop("PYTEST_CURRENT_TEST", None)
        apply_worker_env(worker_env, proc)

        child_out = subprocess.check_output(
            [
                worker_env["FLOWPAD_PYTHON"],
                "-c",
                (
                    "from flow_sdk.fs_store.operations.markdown_index import file_summaries_dir; "
                    f"d = file_summaries_dir({entity_id!r}); "
                    "d.mkdir(parents=True, exist_ok=True); "
                    "(d / 'overview.summary.md').write_text('summary', encoding='utf-8'); "
                    "print(d)"
                ),
            ],
            env=worker_env,
            text=True,
        ).strip()
        assert Path(child_out) == parent_summaries
        assert parent_summaries.exists(), f"cache dir not populated at {parent_summaries}"
        assert list(parent_summaries.glob("*.summary.md"))
    finally:
        shutil.rmtree(parent_summaries.parent, ignore_errors=True)
        reset_instance_settings()
