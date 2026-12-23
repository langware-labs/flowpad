---
title: Headless spawn refusal reports ran=False and the spawn cause
tags: [breadcrumb.test.headless_spawn_refusal.rules]
description: build_run_result must return PromptResult.not_yet(..., ran=False) with the latched spawn failure detail whenever a headless turn failed before spawning a worker.
---
# Headless spawn refusal reports ran=False and the spawn cause

> Ground truth. Proven by RCA on 2026-12-23. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.headless_spawn_refusal.rules
sites:
  - rel_path: "tests/unit/test_agentic_process_api.py"
    line: 519
    note: "FAILING? read this tag's rules before editing build_run_result or headless spawn-refusal handling"
```

## Expected behavior

When `AgenticProcess.run()` runs a headless turn (`pty_mode=False`) and the worker cannot spawn (for example, no usable LLM source, missing/unfunded pinned endpoint, or missing CLI binary), the returned `PromptResult` must have:

* `exit_code == ExitCode.NOT_YET` (`ok is False`)
* `ran is False` — distinguishing "worker never started" from "worker ran and failed"
* `detail` carrying the spawn failure reason (not the generic `"The agent ended error."`)

This matches the contract already upheld by `AgenticProcess.run()` on `pty_mode=True` (`agentic_process.py:1603`) and by `AgenticProcess.send_turn()` (`agentic_process.py:4254`).

## Internals

* `AgenticProcess.run()` (`flow_sdk/builtin/agentic_process/agentic_process.py:1561`) calls `take_turn(proc, instruction, spec)` (`flow_sdk/builtin/agentic_process/process_io.py:195`) on the headless path.
* `take_turn()` calls `proc.send_turn(prompt)` → `proc.prompt(prompt)` → `driver.headless_prompt(proc, prompt)` → `run_headless_turn(..., setup_error=setup_error)` (`flow_sdk/builtin/agentic_process/cli_drivers/headless_turn.py:56`).
* By design, `run_headless_turn()` admits the turn (`ApiSuccessResponse`) and raises `setup_error` (a `WorkerSpawnError`) inside `_run_turn()`, where `except WorkerSpawnError` calls `latch_spawn_failure(process, e)` (`flow_sdk/builtin/agentic_process/cli_drivers/cli_worker_base_driver.py:1630`).
* `latch_spawn_failure()` calls `process.latch_launch_failure(LaunchError.classify(error, error.worker_type), evidence=str(error))` (`agentic_process.py:1734`), setting `process.launch_failure` with `phase="spawn"`, `detail`, and `evidence`, and transitioning `process.status` to `error.<code>`.
* Once `await process.wait()` settles, `take_turn()` calls `build_run_result(process)` (`agentic_process.py:759`) and passes its answer to `finish_io(process, answer, output_spec)` (`process_io.py:207`).
* `build_run_result()` must check `proc.launch_failure` when `status_enum in (WorkerStatus.ERROR, WorkerStatus.INTERRUPTED)`: if `launch_failure.get("phase") == "spawn"`, return `PromptResult.not_yet(reason, ran=False, text=text, executor=executor)` using `launch_failure["detail"]` (falling back to `evidence`, `proc.start_failure`, or `"The agent could not start."`).

## Invariants

* `PromptResult.ran` is `False` whenever `proc.launch_failure` has `phase == "spawn"` on an error/interrupted run result.
* `detail` carries the spawn failure explanation so callers (including `compute_op/runner.py:_why` and live tests checking `if not answer.ran:`) can distinguish a refused launch from a turn that actually ran and produced bad output.
* Only error/interrupted runs inspect `launch_failure`; a completed turn (`WorkerStatus.COMPLETE` / `IDLE`) continues to return `PromptResult.satisfied`.

## Failure modes

* **Before the fix:** `build_run_result()` ignored `proc.launch_failure` and returned `PromptResult.not_yet("The agent ended error.", text="", executor=...)` with default `ran=True`. Callers like `tests/long_tests/test_process_typed_io_live.py` (checking `if not answer.ran: pytest.skip(...)`) could never detect that the worker failed to start.
