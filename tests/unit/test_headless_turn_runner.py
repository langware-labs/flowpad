"""The shared headless-turn scaffold, and the per-vendor divergences it keeps.

`run_headless_turn` replaced four copies of the prompt-slot ownership protocol.
The copies were not identical, and the differences are not cosmetic:

* claude saves RUNNING *before* registering the worker;
* claude logs a failed `emit_flow_data` at ERROR where the others log DEBUG;
* claude strips a materialised `fork_session_id` in the turn's `finally`;
* every driver's records must stay under its OWN logger name, or per-vendor log
  filters and `caplog` assertions break silently.

Each of those is pinned below. `test_agentic_process_turn_cleanup.py` covers the
slot-leak invariant through the real drivers for all four vendors; the ordering
guarantees inside the turn are exercised here against the runner directly,
because no driver surfaces them.
"""

from __future__ import annotations

import asyncio
import inspect
import logging

import pytest

from flow_sdk.builtin.agentic_process import agentic_process as ap_mod
from flow_sdk.builtin.agentic_process.cli_drivers import headless_turn
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
    WorkerSpawnError,
    get_driver,
)
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.cli_drivers.replay_envelope import status_frame
from flow_sdk.builtin.agentic_process.launch_health import LaunchError
from flow_sdk.builtin.agentic_process.worker_turns import SESSION_STATE_SUBTYPE
from tests.utils.session_status import FakeStatusMixin, set_status

_VENDORS = ("claude", "codex", "copilot", "opencode", "deepagents")
TURN_END_YIELDS = 20


def _driver_cls(vendor: str):
    """The registry is the one place that maps a vendor to its driver class.

    Scanning a module's `vars()` for a name ending in `Driver` would silently
    pick a different class the day a driver module grows a second one.
    """
    return type(get_driver(vendor))


def _headless_prompt_source(vendor: str) -> str:
    return inspect.getsource(_driver_cls(vendor).headless_prompt)


# ── the seam's shape ────────────────────────────────────────────────────────


def test_it_is_a_function_not_a_base_class():
    """A base class would grant attributes two contract tests assert are absent.

    `test_cli_driver_contract.py` checks `not hasattr(CodexDriver,
    "report_event")` and `not hasattr(OpenCodeDriver,
    "preassign_interactive_session_id")`. `WorkerDriver` is a structural
    Protocol on purpose; a free function taking the driver as an argument grants
    nothing.
    """
    assert inspect.isfunction(headless_turn.run_headless_turn)
    assert "driver" in inspect.signature(headless_turn.run_headless_turn).parameters


def test_the_seam_starts_at_registration_not_at_prompt_entry():
    """Env/secret resolution must stay in each driver's own namespace.

    `test_agentic_process_turn_cleanup.py` monkeypatches
    `mod.apply_worker_secret_env` per driver module. If the shared runner
    swallowed that call the patch target would vanish and the slot-leak test
    would stop testing anything.
    """
    # This half stays textual ON PURPOSE. It is a NEGATIVE boundary assertion —
    # "this call must not migrate here" — and a negative has no behavioural
    # form: you cannot observe a function that is never called. It is also
    # edit-tolerant, since it matches a call anywhere in the module rather than
    # the shape of one method.
    source = inspect.getsource(headless_turn)
    # A CALL, not the docstring mention explaining why it stays in the driver.
    assert "apply_worker_secret_env(" not in source


@pytest.mark.asyncio
async def test_the_runner_owns_the_slot_for_the_whole_turn():
    """The positive half of the seam, behaviourally: the runner registers the
    worker itself, and the slot is held for the turn's duration.

    Replaces an assertion on the literal text
    ``register_prompt_worker(process.id, worker)``, which pinned a call's
    spelling rather than its effect.
    """
    calls: list[str] = []
    process = _FakeProcess(calls)
    seen_during_turn: list[bool] = []

    class _ObservingWorker(_FakeWorker):
        async def execute(self, *, prompt, context):  # noqa: ARG002
            seen_during_turn.append(ap_mod.prompt_worker_active(process.id))
            return
            yield  # pragma: no cover

    try:
        await _run(process, _ObservingWorker())
        for _ in range(20):
            if "end_headless_turn" in calls:
                break
            await asyncio.sleep(0)

        assert seen_during_turn == [True], "the slot must be held while the turn runs"
        assert ap_mod.prompt_worker_active(process.id) is False, "and released after"
    finally:
        _cleanup(process.id)


@pytest.mark.asyncio
async def test_a_turn_nothing_can_fund_ends_the_process_failed(tmp_path):
    """A driver's funding refusal runs as the turn's failure: the chat hears it, the process
    latches FAILED, the worker never starts, no empty tee is pre-touched, and the slot is
    released like any turn's."""
    from flow_sdk.builtin.agentic_process import session_status as ss
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import WorkerSpawnError

    calls: list[str] = []
    emitted: list[dict] = []
    process = _FakeProcess(calls)
    process.emit_flow_data = lambda payload: _record(emitted, payload)  # type: ignore[method-assign]
    started: list[bool] = []
    tee_path = tmp_path / "refused_transcript.jsonl"

    class _NeverWorker(_FakeWorker):
        async def execute(self, *, prompt, context):  # noqa: ARG002
            started.append(True)
            return
            yield  # pragma: no cover

    worker = _NeverWorker()
    worker.transcript_path = tee_path

    try:
        await _run(process, worker, setup_error=WorkerSpawnError("fakevendor", "no usable LLM source"))
        for _ in range(20):
            if "end_headless_turn" in calls:
                break
            await asyncio.sleep(0)

        assert started == []
        assert not tee_path.exists(), "a refused spawn must not pre-touch a 0-byte transcript tee"
        assert process.status == ss.ERROR_CRASHED
        assert "no usable LLM source" in (process.start_failure or "")
        assert any("no usable LLM source" in str(fd.get("flow_value", "")) for fd in emitted)
        assert ap_mod.prompt_worker_active(process.id) is False
    finally:
        _cleanup(process.id)


async def _record(into: list[dict], payload: dict) -> None:
    into.append(payload)


@pytest.mark.parametrize("vendor", _VENDORS)
def test_every_driver_delegates_and_keeps_its_own_logger(vendor):
    source = _headless_prompt_source(vendor)
    assert "run_headless_turn(" in source, f"{vendor} re-inlined the scaffold"
    # Passing the driver's own logger is what keeps records under
    # `…cli_drivers.<vendor>.driver` instead of the shared module's name.
    assert "logger=logger" in source, f"{vendor} would emit under the shared module's name"
    # The slot protocol now lives in exactly one place.
    assert "unregister_prompt_worker" not in source, f"{vendor} still owns slot teardown"
    # A turn nothing can fund still runs as a failure, so the process latches FAILED.
    assert "setup_error=setup_error" in source, f"{vendor} would raise its funding refusal out of the call"


# ── the divergences, pinned ─────────────────────────────────────────────────


def test_claude_alone_skips_the_running_save():
    """Claude saves RUNNING in its prologue, BEFORE registering the worker."""
    source = _headless_prompt_source("claude")
    assert "save_running_status=False" in source
    # …and the save really is still there, ahead of the delegation.
    assert source.index("StatusEvent.TURN_STARTED") < source.index("run_headless_turn(")


@pytest.mark.parametrize("vendor", ["codex", "copilot", "opencode"])
def test_the_other_three_take_the_running_save_default(vendor):
    assert "save_running_status=" not in _headless_prompt_source(vendor)


def test_pre_touch_is_not_a_vendor_switch():
    """Every worker answers `transcript_path`; claude answers None.

    It was briefly a `pre_touch_transcript=False` flag on claude, which hid the
    fact that `AgenticWorker` never declared the attribute at all — so the
    shared pre-touch would have raised AttributeError (which `except OSError`
    does not catch) rather than skipping. Declaring it on the ABC makes "no tee"
    an answer instead of a missing attribute.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
        AgenticWorker,
    )

    assert AgenticWorker.transcript_path is None
    assert "pre_touch_transcript" not in inspect.getsource(headless_turn)
    for vendor in _VENDORS:
        assert "pre_touch_transcript" not in _headless_prompt_source(vendor)


def test_claude_alone_raises_the_emit_failure_level():
    """Preserved, not endorsed — see run_headless_turn's docstring."""
    assert "emit_failure_level=logging.ERROR" in _headless_prompt_source("claude")
    # The runner's default is the quiet one the other three had.
    assert (
        inspect.signature(headless_turn.run_headless_turn)
        .parameters["emit_failure_level"].default
        == logging.DEBUG
    )


def test_claude_alone_supplies_turn_teardown():
    """The fork-strip block, preserved as an `on_turn_finally` callback."""
    source = _headless_prompt_source("claude")
    assert "on_turn_finally=" in source
    assert "fork_session_id" in source


# ── behaviour: the ordering guarantees the four copies each had to get right ──


class _FakeWorker:
    """Yields nothing by default; `boom` makes `execute` raise."""

    def __init__(self, *, boom: BaseException | None = None) -> None:
        self.boom = boom
        self.transcript_path = None

    async def execute(self, *, prompt, context):  # noqa: ARG002
        if self.boom is not None:
            raise self.boom
        return
        yield  # pragma: no cover - makes this an async generator

    def get_session_id(self):
        return None


class _FakeProcess(FakeStatusMixin):
    """Records the lifecycle calls the runner makes, in order."""

    def __init__(self, calls: list[str], *, adopter_boom: bool = False) -> None:
        self.id = "proc-headless-turn"
        set_status(self, ss.READY)
        self.calls = calls
        self._adopter_boom = adopter_boom

    async def save(self):
        self.calls.append("save")

    def latch_launch_failure(self, error, **_):  # AgenticProcess's latch: legacy text + FAILED
        set_status(self, ss.ERROR_CRASHED)
        self.start_failure = error.detail

    async def notify_updated(self):
        self.calls.append("notify")

    def make_turn_session_adopter(self, _log_prefix):
        if self._adopter_boom:
            raise RuntimeError("adopter boom")

        async def _adopt(_session_id):
            return None

        return _adopt

    async def emit_flow_data(self, _payload):
        self.calls.append("emit")

    async def end_headless_turn(self, _log_prefix):
        self.calls.append("end_headless_turn")


class _FakeDriver:
    name = "fakevendor"


def _cleanup(process_id: str) -> None:
    ap_mod._PROMPT_WORKERS.pop(process_id, None)
    ap_mod._PROMPT_ADMISSIONS.pop(process_id, None)


async def _run(process, worker, **kwargs):
    return await headless_turn.run_headless_turn(
        _FakeDriver(),
        process,
        worker,
        prompt="hi",
        context=None,
        logger=logging.getLogger(__name__),
        **kwargs,
    )


@pytest.mark.asyncio
async def test_teardown_runs_after_unregister_and_before_end_of_turn():
    """Ordering is the whole point: the slot is freed first, the turn ends last."""
    calls: list[str] = []
    process = _FakeProcess(calls)
    worker = _FakeWorker()

    async def _teardown():
        # Observed from inside the callback: the slot is already released.
        calls.append(f"teardown(slot_active={ap_mod.prompt_worker_active(process.id)})")

    try:
        await _run(process, worker, on_turn_finally=_teardown)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    finally:
        _cleanup(process.id)

    assert "teardown(slot_active=False)" in calls
    assert calls.index("teardown(slot_active=False)") < calls.index("end_headless_turn")


@pytest.mark.asyncio
async def test_teardown_failure_cannot_strand_the_turn():
    """A raise in vendor teardown must not skip `end_headless_turn`."""
    calls: list[str] = []
    process = _FakeProcess(calls)

    async def _boom():
        raise RuntimeError("teardown boom")

    try:
        await _run(process, _FakeWorker(), on_turn_finally=_boom)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    finally:
        _cleanup(process.id)

    assert "end_headless_turn" in calls


class _ParkingWorker(_FakeWorker):
    """Answers two turns, parked after each, then exits."""

    session_state = "running"
    parked = False

    def __init__(self, calls: list[str]) -> None:
        super().__init__()
        self.calls = calls

    async def execute(self, *, prompt, context):  # noqa: ARG002
        for _ in range(2):
            self.session_state, self.parked = "running", False
            yield status_frame(SESSION_STATE_SUBTYPE, "{}")
            self.session_state, self.parked = "idle", True
            yield status_frame(SESSION_STATE_SUBTYPE, "{}")
        self.parked = False
        self.calls.append("exit")


class _StoredProcess(_FakeProcess):
    @classmethod
    async def get_by_id(cls, _process_id):
        return None  # the end of the worker then falls back to the process it holds

    async def end_headless_turn(self, log_prefix: str) -> None:
        self._turn_in_flight = False
        await super().end_headless_turn(log_prefix)


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.parked_turn_teardown_before_idle.rules: FAILING? read this tag's rules before
#       editing - a parked turn is torn down before it reads idle, and once more at the exit
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_a_parked_turn_is_torn_down_before_it_reads_idle():
    calls: list[str] = []
    process = _StoredProcess(calls)

    async def _teardown():
        calls.append(f"teardown(busy={process._turn_in_flight})")
        raise RuntimeError("teardown boom")  # must not keep the turn open

    try:
        await _run(process, _ParkingWorker(calls), on_turn_finally=_teardown)
        await ap_mod._PROMPT_TASKS[process.id]
    finally:
        _cleanup(process.id)

    turn = ["teardown(busy=True)", "end_headless_turn"]
    assert [c for c in calls if c not in ("notify", "save")] == [
        *turn, *turn, "exit", "teardown(busy=False)", "end_headless_turn",
    ]


@pytest.mark.asyncio
async def test_a_worker_error_still_ends_the_turn_and_frees_the_slot():
    calls: list[str] = []
    process = _FakeProcess(calls)

    try:
        await _run(process, _FakeWorker(boom=RuntimeError("worker boom")))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert "end_headless_turn" in calls
        assert ap_mod.prompt_worker_active(process.id) is False
    finally:
        _cleanup(process.id)


@pytest.mark.asyncio
async def test_the_slot_is_released_when_scheduling_never_happens():
    """The 409-forever guard: a raise before `create_task` must free the slot."""
    calls: list[str] = []
    process = _FakeProcess(calls, adopter_boom=True)

    try:
        with pytest.raises(RuntimeError, match="adopter boom"):
            await _run(process, _FakeWorker())
        assert ap_mod.prompt_worker_active(process.id) is False
        # And a fresh turn can be admitted — no lingering 409.
        token = ap_mod.try_admit_prompt(process.id)
        assert token is not None
        ap_mod.release_prompt_admission(process.id, token)
    finally:
        _cleanup(process.id)


@pytest.mark.asyncio
async def test_spawn_failure_latches_and_still_ends_the_turn():
    """A worker that cannot spawn must FAIL the process and still free the slot.

    Previously asserted via ``inspect.getsource`` (that the text contained
    ``latch_spawn_failure`` and ``except WorkerSpawnError``), which proves
    neither that the latch runs nor that the turn reaches its finally — and
    breaks on any edit to the body. Driving a spawn failure proves both.
    """
    calls: list[str] = []
    process = _FakeProcess(calls)
    process.start_failure = None
    worker = _FakeWorker(boom=WorkerSpawnError("fakevendor", "no binary on PATH"))
    try:
        await _run(process, worker)
        await asyncio.sleep(0)
        for _ in range(20):
            if "end_headless_turn" in calls:
                break
            await asyncio.sleep(0)

        # Latched: the UI surfaces the message and auto-recovery stops.
        assert process.status == "error.crashed"
        assert "no binary on PATH" in (process.start_failure or "")
        # Caught, not propagated — the turn still reached its finally.
        assert "end_headless_turn" in calls
        assert ap_mod.prompt_worker_active(process.id) is False
    finally:
        _cleanup(process.id)


@pytest.mark.asyncio
async def test_a_refused_spawn_answers_that_nothing_ran():
    """``ran=False`` with the refusal's own words; a CLI that started and crashed did run."""
    refused = ap_mod.AgenticProcess(pty_mode=False)
    refused.latch_launch_failure(LaunchError.of("unknown", "no usable LLM source"))
    crashed = ap_mod.AgenticProcess(pty_mode=False)
    crashed.latch_launch_failure(LaunchError.of("cli_crashed", "segfault"))

    answer = await ap_mod.build_run_result(refused)
    assert (answer.ran, answer.detail) == (False, "no usable LLM source")
    assert (await ap_mod.build_run_result(crashed)).ran is True


@pytest.mark.asyncio
async def test_the_next_turn_drops_the_earlier_spawn_refusal():
    """Else a later turn that ran and failed would answer ``ran=False`` with the old cause."""
    calls: list[str] = []
    process = _FakeProcess(calls)
    process.launch_failure = {"phase": "spawn", "code": "unknown", "detail": "no usable LLM source"}
    process.clear_launch_failure = lambda: setattr(process, "launch_failure", None)
    try:
        await _run(process, _FakeWorker())
        for _ in range(TURN_END_YIELDS):
            if "end_headless_turn" in calls:
                break
            await asyncio.sleep(0)

        assert process.launch_failure is None
    finally:
        _cleanup(process.id)


@pytest.mark.asyncio
async def test_the_turn_task_is_named_for_the_vendor_and_process():
    """Task names carry the vendor prefix so a hung turn is attributable.

    Derived from the driver rather than passed in — the four call sites used to
    spell it out, and a fifth vendor could have spelled it wrong.
    """
    calls: list[str] = []
    process = _FakeProcess(calls)
    before = {t.get_name() for t in asyncio.all_tasks()}
    try:
        response = await _run(process, _FakeWorker())
        names = {t.get_name() for t in asyncio.all_tasks()} - before
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    finally:
        _cleanup(process.id)

    assert f"fakevendor-{process.id[:8]}" in names
    # The response carries the driver's name too, from the same one source.
    assert response.data["worker"] == "fakevendor"
