"""A shell's worker sweep kills only its own instance's workers for the session.

2026-11-07: a prodit copy shares prod's session ids, and every terminal it opened SIGTERMed
prod's live worker for that session (13 kills, one mid-turn) because the sweep matched argv
alone. Two real processes carry the same ``--resume <sid>``; only the one pinned to this
instance's ``FLOW_INSTANCE`` is a victim.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.shell import Shell
from flow_sdk.instance_settings import get_instance_settings


def _worker(session_id: str, instance: str) -> subprocess.Popen:
    env = {**os.environ, "FLOW_INSTANCE": instance}
    cmd = [sys.executable, "-c", "import time; time.sleep(30)", "--resume", session_id]
    return subprocess.Popen(cmd, env=env)


def test_sweep_matches_only_this_instances_worker():
    sid = str(mint_uuid())
    ours = _worker(sid, get_instance_settings().instance_name)
    theirs = _worker(sid, "some-other-copy")
    try:
        victims = {p.pid for p in Shell(name="t")._session_worker_procs(sid, set())}
        assert victims == {ours.pid}
    finally:
        ours.kill()
        theirs.kill()
        ours.wait()
        theirs.wait()


async def test_a_worker_claude_moved_to_the_background_ends_with_its_terminal(initialize_test_db):
    """2026-12-30: the left arrow leaves the session running outside its terminal, under an argv that does
    not name it and another session's environment. Left running, Claude refused the restart's ``--resume``."""
    sid, new_sid, home = str(mint_uuid()), str(mint_uuid()), get_instance_settings().claude_home
    process = AgenticProcess(id=str(mint_uuid()), session_id=sid)
    await process.save(notify=False)
    shell = Shell(id=str(mint_uuid()), agentic_process_id=process.id, last_launch_cmd={"session_id": str(mint_uuid())})
    (home / "sessions").mkdir(exist_ok=True)

    def moved(instance: str) -> subprocess.Popen:
        worker = _worker(str(mint_uuid()), "whoever-started-the-supervisor")
        job = home / "jobs" / f"job-{worker.pid}"
        job.mkdir(parents=True)
        flags = ["--settings", json.dumps({"env": {"FLOW_INSTANCE": instance, "FLOWPAD_WORKER_OF": process.id}})]
        state = {"respawnFlags": flags, "sessionId": new_sid, "movedFromSessionId": sid}
        (job / "state.json").write_text(json.dumps(state))
        reported = {"kind": "bg", "sessionId": new_sid, "jobId": job.name}
        (home / "sessions" / f"{worker.pid}.json").write_text(json.dumps(reported))
        return worker

    ours, theirs = moved(get_instance_settings().instance_name), moved("some-other-copy")
    try:
        assert [worker.pid for worker in await shell.detached_workers()] == [ours.pid]
        await shell.terminate_worker()
        assert (ours.poll() is not None, theirs.poll()) == (True, None)
    finally:
        for worker in (ours, theirs):
            worker.kill()
            worker.wait()
