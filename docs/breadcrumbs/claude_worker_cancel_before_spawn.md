---
id: 540e21e1-1d95-4690-b50c-82cbcb7e617c
---
# ClaudeCLIStreamWorker: honour `_cancel_requested` before and after spawn

## Rule
`ClaudeCLIStreamWorker.execute()` must check `self._cancel_requested` both:
1. Immediately before calling `asyncio.create_subprocess_exec()` (after async pre-spawn steps such as `_restored_cron_jobs()` and `ensure_fresh_before_turn()`), aborting cleanly without spawning an orphan subprocess.
2. Immediately after `asyncio.create_subprocess_exec()` assigns `self._proc`, terminating the newly spawned subprocess if `close_session()` raced the spawn.

## Why
`run_headless_turn()` registers the worker in `_PROMPT_WORKERS` before `_run_turn()` finishes spawning `/usr/bin/claude`. If `close_session()` lands while `self._proc` is still `None`, `close_session()` sets `_cancel_requested = True` and returns without a process to signal. Without these two guards, `execute()` launched `/usr/bin/claude` anyway, leaking an uncancelled subprocess (and deadlocking pytest teardown when `_end_the_loop_like_asyncio_run` cancelled `_run_turn` mid-`create_subprocess_exec`, trapping Python's `_make_subprocess_transport` in `await transp._wait()`).

Matches `CodexCLIStreamWorker.execute()` (`flow_sdk/builtin/agentic_process/cli_drivers/codex/stream_worker.py`).

## Guarded by
- `tests/unit/test_claude_cli_stream_worker.py::test_close_session_before_spawn_skips_launching_subprocess`
- `tests/unit/test_claude_cli_stream_worker.py::test_close_session_during_spawn_terminates_subprocess`
- `tests/cli/test_diagnose_cmd.py::test_diagnose_process_prompt_routes_headless_not_pty`
