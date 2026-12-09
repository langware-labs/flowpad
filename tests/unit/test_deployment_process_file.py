"""A local deployment is a Python file run in a terminal; who runs it is a lock.

The file is plain Python the person can read and edit — by default two lines running the stock loop
for this deployment. The loop holds the deployment's lock while it runs, so a second copy (typed
twice, run by hand) leaves at once, and "is it running" never mistakes a recycled pid for it.
"""
from __future__ import annotations

import pathlib
import subprocess
import sys
import textwrap
import time
import types
import uuid

import pytest

from flow_sdk.builtin import deployment_process

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    monkeypatch.setattr(deployment_process, "_home", lambda: tmp_path)
    return types.SimpleNamespace(id=str(uuid.uuid4()), snippet=None, name="Mix (local)", provider_labels={})


def _holder(deployment) -> subprocess.Popen:
    """Another process holding the deployment's lock, as a running loop does."""
    code = textwrap.dedent(f"""
        import sys, time
        from flow_sdk.builtin import deployment_process
        deployment_process._home = lambda: __import__("pathlib").Path({str(deployment_process._home())!r})
        lock = deployment_process.hold({deployment.id!r})
        print("held" if lock else "refused", flush=True)
        time.sleep(30)
    """)
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "held"
    return proc


def test_the_stock_file_is_the_agent_loop_as_a_snippet_run_for_this_deployment(deployment):
    from flow_sdk.builtin import deployment_loop
    from flow_sdk.core.snippet import SnippetDoc

    path = deployment_process.file_of(deployment)
    doc = SnippetDoc.parse(path.read_text())

    shown = "".join(r.body for r in doc.regions if r.kind == "snippet")
    assert "async def answer_every_message(" in shown, "the loop itself is what the snippet shows"
    assert shown.rstrip() in pathlib.Path(deployment_loop.__file__).read_text(), "the very loop the app runs by default"
    assert f'main("{deployment.id}", loop=answer_every_message)' in "".join(r.body for r in doc.regions if r.kind == "init")
    path.write_text("# edited\n")
    assert deployment_process.file_of(deployment).read_text() == "# edited\n", "an edited file is never rewritten"
    assert deployment_process.command_of(deployment).endswith(f"{path} {deployment.id}")


def test_a_deployment_of_its_own_runs_its_own_file(deployment, tmp_path):
    deployment.snippet = str(tmp_path / "mine.py")

    assert deployment_process.file_of(deployment) == tmp_path / "mine.py"


def test_the_lock_says_who_runs_it_and_refuses_a_second_copy(deployment):
    assert not deployment_process.alive(deployment)
    holder = _holder(deployment)
    try:
        assert deployment_process.pid_of(deployment) == holder.pid
        assert deployment_process.hold(deployment.id) is None, "a second copy is refused"

        assert deployment_process.stop(deployment)
        holder.wait(timeout=5)
        assert not deployment_process.alive(deployment), "a stopped loop frees the lock"
    finally:
        holder.kill()

    mine = deployment_process.hold(deployment.id)
    assert mine is not None, "and the next one takes it"
    mine.close()


def test_a_bystander_naming_the_deployment_is_not_its_loop(deployment):
    """A process that merely names the deployment (a script driving it, a grep) is not its loop."""
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", deployment.id, "out-dir"])
    try:
        time.sleep(0.2)
        assert deployment_process.pid_of(deployment) is None
    finally:
        bystander.kill()


def test_a_loop_still_importing_is_found_by_its_command_line(deployment):
    starter = deployment_process.file_of(deployment).parent / "starting.py"
    starter.write_text("import time; time.sleep(30)\n")
    deployment.snippet = str(starter)
    starting = subprocess.Popen([sys.executable, str(starter), deployment.id])
    try:
        for _ in range(100):
            if deployment_process.pid_of(deployment) is not None:
                break
            time.sleep(0.01)
        assert deployment_process.pid_of(deployment) == starting.pid
    finally:
        starting.kill()


@pytest.mark.asyncio
async def test_a_pass_over_many_deployments_reads_the_process_list_once_and_off_the_loop(deployment, monkeypatch):
    """Prod held its loop 2.9s every 10s: ``reconcile`` read every process's command line once per deployment."""
    import threading

    import psutil

    running = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)", str(deployment_process.file_of(deployment)), deployment.id]
    )
    others = [types.SimpleNamespace(id=str(uuid.uuid4())) for _ in range(20)]
    reads: list[int] = []
    real = psutil.process_iter

    def counted(*a, **k):
        reads.append(threading.get_ident())
        return real(*a, **k)

    monkeypatch.setattr(psutil, "process_iter", counted)
    try:
        async with deployment_process.process_table():
            assert deployment_process.pid_of(deployment) == running.pid
            assert not any(deployment_process.alive(d) for d in others)
            async with deployment_process.process_table():  # a nested pass shares the read
                assert deployment_process.alive(deployment)
    finally:
        running.kill()
    assert len(reads) == 1, "one read for the whole pass, not one per deployment"
    assert reads[0] != threading.get_ident(), "the read ran on the event loop's thread"


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.process_table_scope.rules: FAILING? read this tag's rules before
#       editing — process_table() must not leak across tasks
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_a_detached_task_spawned_inside_process_table_scans_fresh_processes(deployment):
    """A detached task scheduled inside ``process_table()`` (as ``AgentServer._touch`` is from
    ``current.save()`` inside ``reconcile()``) must not inherit the caller's pre-start snapshot;
    reusing that stale table made the next reconcile think a just-started loop was dead and type
    a second copy into the PTY, which then launched as soon as ``pause()`` stopped the first."""
    import asyncio

    from flow_sdk.request_context.detached import create_detached_task

    outer_done = asyncio.Event()
    seen_alive: list[bool] = []

    async def _follow_up():
        await outer_done.wait()
        async with deployment_process.process_table():
            seen_alive.append(deployment_process.alive(deployment))

    running = None
    try:
        async with deployment_process.process_table():
            assert not deployment_process.alive(deployment)
            running = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)", str(deployment_process.file_of(deployment)), deployment.id]
            )
            # Wait for the kernel to expose the child's cmdline before the follow-up pass runs.
            for _ in range(100):
                if deployment_process._scan().get((str(deployment_process.file_of(deployment)), deployment.id)):
                    break
                await asyncio.sleep(0.01)
            follow_up = create_detached_task(_follow_up(), name="test-process-table-follow-up")
        outer_done.set()
        await follow_up
    finally:
        if running is not None:
            running.kill()
            running.wait(timeout=5)

    assert seen_alive == [True], "detached follow-up pass reused the outer pass's stale process table"
