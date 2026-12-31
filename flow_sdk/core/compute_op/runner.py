"""Run a ``ComputeOpSpec``: ask, make ONE call, prove.

PURE — no entity, no DB, no server, no Activity. It takes a spec and injectable
callables, which is what lets the whole block be exercised in a REPL and inside a
container with nothing indexed. The entity layer (``builtin/compute_op.py``) owns
lookup, the Activity node and the trust decision; it calls in here, and receives
progress through ``on_status`` rather than by handing down a node.

The whole of it:

    check   OK              ⇒ return, nothing ran
            NOT_APPLICABLE  ⇒ return, nothing ran
            absent          ⇒ this op is a call, not a goal: make the call
    → the ONE call its subkind names (cli | prompt | agent | ask)
    → check again — the verdict (an ask is the exception: a person verified it)
    → still NOT_YET and there is a next entry in ``attempts`` ⇒ that rung takes
      the SAME goal, and the same check is the verdict again — for as many
      rungs as are named, in order, until one holds
    → an agent whose check still fails gets ``retries`` further turns in its
      own session, told what the check printed, before the next rung is tried

Every answer is the subkind's own ``ReturnedValue`` subclass (``ExeData.ANSWER``),
and nothing here raises for an outcome: refused, busy, never started, timed out
and failed are all returned. What differs by subkind lives on its ``ExeData``
class; the one thing that lives here is the call itself (``_CALLS``).

Three properties the tests pin:

* **The call's own exit code is never the verdict.** Only the re-check is. An
  installer that exits 0 and lands its binary somewhere the shell cannot find
  is a failure here, which is the most common way "it installed fine" is false.
* **Re-running a convergent op is free.** A satisfied op costs one check and
  does nothing. An op with NO check has no such claim — it always runs.
* **The ladder is in the op, and it does not care what kind it is climbing.**
  "Try the command, then the agent" is one op: the cheap call first, then
  ``attempts`` in order, any mix of cli/prompt/agent, while the check still
  fails. The one thing no rung may be is ``ask`` — a person belongs at the
  wizard level, where declining stops only the one step asking, which nothing
  inside an op can express.
* **A rung is not blind to the ones before it.** A fresh agent or prompt rung's
  own prompt is prefixed with what every earlier rung tried and reported — it
  does not have to rediscover by hand what a cheaper rung already found out. A
  within-session retry needs none of this: the process it continues already
  remembers its own turns.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
import time
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

from pydantic import TypeAdapter

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.core.compute.declared_value import (
    MISSING,
    DeclaredShapeError,
    to_declared,
    value_from_reply,
    value_from_stdout,
)
from flow_sdk.core.compute.exec import last_line, run_shell
from flow_sdk.core.compute.process_step import NO_USABLE_LLM_SOURCE, launch_step_process
from flow_sdk.core.compute.receipt import clear_receipt, read_step_result, receipt_path, result_contract
from flow_sdk.core.compute.shared_shell import shell_for
from flow_sdk.core.compute_op.decision import decide_op
from flow_sdk.core.compute_op.endpoint import endpoint_op
from flow_sdk.core.compute_op.python import run_python
from flow_sdk.request_context.navigation_cause import caused_by
from flow_sdk.schema.data_spec.compute_op_spec import (
    CHECK_TIMEOUT,
    AgentOp,
    AskOp,
    CliOp,
    ComputeOpSpec,
    DecisionOp,
    EndpointOp,
    LaunchContext,
    NavigateOp,
    PromptOp,
    PythonOp,
    fields_of_kind,
)
from flow_sdk.schema.data_spec.dock_pointer_spec import DockPointerSpec
from flow_sdk.schema.data_spec.returned_value_spec import (
    AskResult,
    CliResult,
    DecisionVerdict,
    ExitCode,
    NavigateResult,
    PromptResult,
    ReturnedValue,
    TaggedValue,
)
from flow_sdk.schema.data_spec.spec import DataSpec

#: The name an op's returned value is written under, in an agent's receipt.
VALUE_KEY = "value"

Shell = Callable[..., Awaitable[CliResult]]
Launch = Callable[..., Awaitable[PromptResult]]
Navigate = Callable[..., Awaitable[NavigateResult]]

#: The wizard input a target-less ``navigate`` op opens (``input_env``'s name for ``pointer``).
POINTER_INPUT_ENV = "FLOWPAD_WIZARD_INPUT_POINTER"
#: The session whose display a ``navigate`` op shows its place in, when a wizard says so
#: (``input_env``'s name for ``display``) — a wizard step's own subject is the wizard's.
DISPLAY_INPUT_ENV = "FLOWPAD_WIZARD_INPUT_DISPLAY"


async def navigate_for_subject(target: DockPointerSpec, *, subject: str = "", show: bool = True) -> NavigateResult:
    """The default ``navigate`` seam: a session subject (``agentic_process-<id>``) gets
    the place as its display; anything else, the active browser tab."""
    from flow_sdk.core.navigate import navigate  # noqa: PLC0415

    process = None
    if subject.startswith("agentic_process-"):
        from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415

        process = await AgenticProcess.get_by_id(subject.split("-", 1)[1])
    return await navigate(target, process=process, show=show)


@dataclass
class _Seams:
    """The context every call in a run shares, threaded through unchanged —
    everything ``run_op`` was given except the spec and the executor, which
    change per attempt."""

    workdir: Path
    platform: str
    env: Optional[dict]
    subject: str
    ask_timeout: Optional[float]
    shell: Shell
    launch: Launch
    say: Callable[[str], None]
    #: The Wizard entity running this op, when there is one — threaded through
    #: to `_ask` so a question raised mid-wizard can point back to it.
    wizard_id: str = ""
    #: The caller's scope AS VALUES (``env`` is their JSON): what a ``decision`` op
    #: decides about, what an agent op mounts as input. ``None`` when not in a run.
    values: Optional[dict] = None
    #: What the person ALREADY answered, for an ask op — see ``run_op``'s ``answered``.
    answered: Optional[AskResult] = None
    input: Any = MISSING
    context: Any = None


async def check_op(
    spec: ComputeOpSpec,
    *,
    workdir: Optional[Path] = None,
    platform: str = "",
    env: Optional[dict] = None,
    shell: Shell = run_shell,
) -> CliResult:
    """Ask the one question. Cheap and side-effect free — safe on a schedule.

    Answers with the check's own ``CliResult``, its ``exit_code`` the verdict:
    ``OK`` holds, ``NOT_APPLICABLE`` not this machine, ``NOT_YET`` work to do.
    Two absences that must not be confused:

    * **No check at all** ⇒ ``NOT_YET``, ``ran=False``. The op is a call; there
      is nothing to skip and nothing to prove.
    * **A check with no command for this platform** ⇒ ``NOT_APPLICABLE``. It
      could be asked elsewhere, just not here. Silence is not failure.
    """
    said = await _check(spec, workdir=workdir, platform=platform, env=env, shell=shell)
    if said is None:
        return CliResult.not_yet(f"{spec.display_label}: has no completion check, so it always runs.", ran=False)
    return said


async def _check(
    spec: ComputeOpSpec,
    *,
    workdir: Optional[Path],
    platform: str,
    env: Optional[dict],
    shell: Shell,
) -> Optional[CliResult]:
    """The check's run, its ``exit_code`` already the verdict — or ``None`` when
    the op has no check.

    What it printed is kept, not just the code: a check that proves a goal
    usually also knows the answer (`flow secret get` exits 0 and prints the secret).
    """
    if spec.status_check:
        return await _status_check(spec, env)
    if spec.completion_check is None:
        return None
    said = await _in_process(spec.completion_check, env, check=True, platform=platform)
    if said is not None:
        return said.model_copy(update={"exit_code": spec.verdict_of(said)})
    command = spec.completion_check.command_for(platform)
    if not command:
        return CliResult.not_applicable(f"{spec.display_label}: no check for this platform.")
    said = await shell(
        command,
        timeout_seconds=spec.completion_check.timeout(CHECK_TIMEOUT),
        workdir=workdir or Path.cwd(),
        extra_env={"PATH": _machine_path(), **(env or {})},
        platform=platform,
    )
    return said.model_copy(update={"exit_code": spec.verdict_of(said)})


def _machine_path() -> str:
    """PATH without this interpreter's folder: a check asks about the machine, not about this install."""
    own = os.path.normcase(os.path.dirname(sys.executable))
    return os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if os.path.normcase(p) != own)


async def _status_check(spec: ComputeOpSpec, env: Optional[dict] = None) -> CliResult:
    """A ``status_check``, answered by the status layer in this process (``core.status.check_fact``).

    The fact may name a value of the run (``source_step:{{source}}:connected``), filled like a question's words.
    Never raises: a fact the layer cannot answer is a broken document, reported as such.
    """
    from flow_sdk.core.status.check import UnknownStatusFact, check_fact  # noqa: PLC0415

    fact = fill(str(spec.status_check), env)
    if "{{" in fact:
        return CliResult.not_found(f"{spec.display_label}: the run has no value for {fact!r}")
    try:
        held, detail = await check_fact(fact)
    except UnknownStatusFact as exc:
        return CliResult.not_found(f"{spec.display_label}: {exc}")
    return CliResult.satisfied(detail, ran=True) if held else CliResult.not_yet(detail)


def _run_source(env: Optional[dict]) -> str:
    """The data source a run is FOR (the wizard's ``source`` value), bare id; '' when it has none."""
    raw = _run_value(env, "source")
    return raw.split("-", 1)[1] if raw.startswith("data_source-") else raw


def _check_in_process(spec: ComputeOpSpec, platform: str = "") -> bool:
    """The op's check is a step this backend answers itself (a source's, a web app's, the setup's own
    credential check) — its detail is a reason."""
    from flow_sdk.builtin.project_setup import setup_shell_answers  # noqa: PLC0415

    check = spec.completion_check
    if check is None:
        return False
    return bool(check.source_step or check.webapp_step or check.requirement_step) or setup_shell_answers(
        check.command_for(platform) or "")


async def _in_process(op: CliOp, env: Optional[dict], *, check: bool, platform: str) -> Optional[CliResult]:
    """A step of the run's data source or web app, answered in this backend — or ``None`` when ``op`` names
    none (or the run has no such subject: its ``commands`` are the fallback). The one place both kinds are
    dispatched, so a check and a call read alike."""
    if op.source_step and _run_source(env):
        said = await _source_step(op, env, check=check, platform=platform)
        return said if check else said.model_copy(update={"value": value_from_stdout(said.stdout)})
    if op.webapp_step and _run_value(env, "webapp"):
        return await _webapp_step(op, env, check=check)
    if op.requirement_step:  # it names everything it needs (its project included): any run answers it here
        return await _requirement_step(op, env, check=check)
    return None


def _run_value(env: Optional[dict], name: str) -> str:
    """The run's value ``name`` ('' when it has none) — read as the environment every step gets it as."""
    from flow_sdk.core.wizard.state import input_env  # noqa: PLC0415

    (key,) = input_env({name: ""})
    return str((env or {}).get(key) or "")


async def _webapp_step(op: CliOp, env: Optional[dict], *, check: bool) -> CliResult:
    """A web app's setup step (``webapp_setup.step``), in this process — its verdict as a cli answer."""
    from flow_sdk.builtin.webapp_setup import step  # noqa: PLC0415

    webapp = _run_value(env, "webapp")
    which = str(op.webapp_step)
    display = _run_value(env, "display")
    answer = await step(webapp, which, check=check, display=display, service=_run_value(env, "service"),
                        project=_run_value(env, "project"))
    return CliResult(
        exit_code=answer.exit_code, detail=answer.detail, ran=answer.ran, value=answer.value,
        command=f"app step {webapp} {which}" + (" --check" if check else ""),
        returncode=int(answer.exit_code), stdout="", stderr="" if answer.ok else str(answer.detail or ""),
    )


async def _requirement_step(op: CliOp, env: Optional[dict], *, check: bool) -> CliResult:
    """What a setup requirement needs (``project_setup.requirement_step``), in this process."""
    from flow_sdk.builtin.project_setup import requirement_step  # noqa: PLC0415

    which = str(op.requirement_step)
    ok, detail = await requirement_step(_run_value(env, "project"), which, check=check)
    code = ExitCode.OK if ok else ExitCode.NOT_YET
    return CliResult(
        exit_code=code, detail=detail, ran=not check, command=f"requirement step {which}" + (" --check" if check else ""),
        returncode=int(code), stdout="", stderr="" if ok else detail,
    )


async def _source_step(op: CliOp, env: Optional[dict], *, check: bool, platform: str) -> CliResult:
    """``flow source step <source> <step> [--check] [--value]``, in this process: the same exit code, and the
    same stdout -- what the step shows the person (``--value``, the value a wizard binds), else the CLI's full
    ``{"ok": true, "step", "answer"}`` -- as the command it stands for would have printed."""
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

    step = str(op.source_step)
    shows = "--value" in (op.command_for(platform) or "--value")
    source_id = _run_source(env)

    prefix = "FLOWPAD_WIZARD_INPUT_"
    values = {k[len(prefix):].lower(): str(v) for k, v in (env or {}).items() if k.startswith(prefix) and v}
    command = f"source step {source_id} {step}" + (" --check" if check else "")
    source = await DataSource.get_by_id(source_id)
    if source is None:
        return CliResult(exit_code=ExitCode.NOT_FOUND, detail=f"no data source {source_id}", command=command)
    answer = await source.step(step, check=check, values=values)
    value = answer.value
    shown = value.get("shown") if isinstance(value, dict) else getattr(value, "shown", None)
    shown = shown.model_dump(mode="json") if hasattr(shown, "model_dump") else (shown or {})
    if not answer.ok:
        stdout = ""
    elif shows:
        stdout = json.dumps(shown)
    else:
        stdout = json.dumps({"ok": True, "step": step, "answer": answer.model_dump(mode="json")})
    return CliResult(
        # The CLI exits with the step's own code (0 done, 1 not yet, 4 no such step): a check's verdict reads it.
        exit_code=answer.exit_code, detail=answer.detail, ran=answer.ran, command=command,
        returncode=int(answer.exit_code), stdout=stdout, stderr="" if answer.ok else str(answer.detail or ""),
    )


def validate_call_input(spec: ComputeOpSpec, input: Any = MISSING) -> Any:
    """Validate before admission or effects through the same declared-shape seam."""
    if input is not MISSING:
        if spec.input is None:
            raise DeclaredShapeError("input was supplied but this block declares no input")
        input = to_declared(TypeAdapter(TaggedValue).validate_python(input), spec.input)
    elif spec.input is not None:
        raise DeclaredShapeError("this block requires input")
    return input


async def run_op(spec: ComputeOpSpec, *, input: Any = MISSING, asset_folder: Optional[Path] = None,
                 context: Any = None, call_id: str | None = None, **kwargs: Any) -> ReturnedValue:
    """Authorize, validate typed input, then use the existing operation state machine."""
    from flow_sdk.core.compute_op.context import CallContext  # noqa: PLC0415

    if not kwargs.get("trusted", False):
        return refused_for(spec)
    input = validate_call_input(spec, input)
    if context is None and asset_folder is not None:
        context = CallContext(asset_folder=Path(asset_folder), workdir=kwargs.get("workdir"))
    if context is not None:
        workdir = Path(kwargs.get("workdir") or context.workdir or Path.cwd())
        kwargs["workdir"] = workdir
        # The one place a call becomes a call: a context that already names one is its caller's.
        context = replace(context, call_id=call_id or str(mint_uuid()), workdir=workdir,
                          parent_call_id=context.call_id or context.parent_call_id)
        if context.project and not context.shipped:
            # A project's own op is started with the project's own Credentials (never a person's); what the
            # caller hands it wins. One of Flowpad's own ops run for a project gets none.
            from flow_sdk.builtin.credential_resolver import project_own_env  # noqa: PLC0415

            kwargs["env"] = {**await project_own_env(context.project), **(kwargs.get("env") or {})}
    needs_folder = input is not MISSING and spec.exe_data.INPUT_FOLDER
    with tempfile.TemporaryDirectory(prefix="flowcall-input-") if needs_folder else nullcontext(None) as folder:
        if input is not MISSING:
            if folder is not None:
                payload = DataSpec.parse({"input": spec.input})(input=input)
                payload.save(folder)
                kwargs["env"] = {**(kwargs.get("env") or {}), "FLOWPAD_CALL_INPUT_DIR": folder}
            kwargs["values"] = {**(kwargs.get("values") or {}), "input": input}
        started = time.monotonic()
        answer = await _run_op(spec, input=input, context=context, **kwargs)
    if context is not None:
        answer = answer.model_copy(update={"invocation_id": context.invocation_id})
    if spec.log is not None:
        from flow_sdk.core.compute_op.call_log import log_soon  # noqa: PLC0415

        log_soon(spec, input, answer, context, (time.monotonic() - started) * 1000)
    return answer


async def _run_op(
    spec: ComputeOpSpec,
    *,
    subject: str = "",
    trusted: bool = False,
    workdir: Optional[Path] = None,
    platform: str = "",
    env: Optional[dict] = None,
    #: Run IN this process instead of spawning one — ``answer.executor`` from
    #: an earlier agent op. The op says WHAT; this says WHERE.
    executor: Optional[str] = None,
    #: How long a person is given — any span, longer or shorter than the product
    #: default. ``None`` leaves it to the op (its own ``timeout_seconds``, else
    #: ``ASK_TIMEOUT_SECONDS``). A wizard is resumable, so a long wait costs nothing.
    ask_timeout: Optional[float] = None,
    shell: Optional[Shell] = None,
    launch: Launch = launch_step_process,
    navigate: Optional[Navigate] = None,
    on_status: Optional[Callable[[str], None]] = None,
    wizard_id: str = "",
    #: The scope's values themselves (``env`` carries their JSON) — see ``_Seams.values``.
    values: Optional[dict] = None,
    #: Report the goal's current state and stop — never ask, never run a
    #: command, never spawn an agent. For a status refresh that must not have
    #: side effects (a person clicking a "what's actually installed right
    #: now" action must not be met with an install prompt).
    check_only: bool = False,
    #: An ask op's answer, given BEFORE the run (a wizard that asked for everything at once): the
    #: op takes it instead of raising its question. Everything else is unchanged — a goal that
    #: already holds still asks nobody, and the value is still held to the declared kind.
    answered: Optional[AskResult] = None,
    input: Any = MISSING,
    context: Any = None,
) -> ReturnedValue:
    """Reach the goal or produce the value, or say precisely why not.

    Expected outcomes are returned; invalid input and execution errors raise.

    ``shell`` is the run's: given none, this op IS the run and opens one for itself
    (``SharedShell``); asked for its own (``isolated_shell``), it opens one for its subtree."""
    async with shell_for(spec.isolated_shell, shell) as shell:
        exe = spec.exe_data
        if not trusted:
            # Refused before anything runs — an unapproved op cannot even ask its question.
            return refused_for(spec)
        workdir = Path(workdir) if workdir else Path.cwd()
        say = _say(on_status)

        if isinstance(exe, NavigateOp):
            seams = _Seams(
                workdir=workdir, platform=platform, env=env, subject=subject, ask_timeout=ask_timeout,
                shell=shell, launch=launch, say=say, wizard_id=wizard_id, values=values,
                input=input, context=context,
            )
            answer = await _run_navigate(
                spec, seams=seams, navigate=navigate or navigate_for_subject, check_only=check_only
            )
            return _with_value(spec, answer) if answer.exit_code is ExitCode.OK and spec.output_shape is not None else answer

        say(f"checking {spec.display_label}")
        before = await _check(spec, workdir=workdir, platform=platform, env=env, shell=shell)
        if before is not None and before.exit_code is ExitCode.OK:
            return _already(spec, before)
        if before is not None and before.exit_code is ExitCode.NOT_APPLICABLE:
            return exe.ANSWER.not_applicable(f"{spec.display_label}: not applicable here.", check=before)
        if check_only:
            # A check answered in this backend says what is missing in its own words ("Received — connect
            # your own account"); "not installed" is only true of something a command installs.
            own = before.detail if before is not None and _check_in_process(spec, platform) else ""
            return exe.ANSWER.not_yet(f"{spec.display_label}: {own or 'not installed yet.'}", check=before, ran=False)

        seams = _Seams(
            workdir=workdir,
            platform=platform,
            env=env,
            subject=subject,
            ask_timeout=ask_timeout,
            shell=shell,
            launch=launch,
            say=say,
            wizard_id=wizard_id,
            values=values,
            answered=answered,
            input=input,
            context=context,
        )
        say(f"{spec.display_label}: {spec.subkind}")
        answer = await _attempt(spec, before, executor=executor, seams=seams)
        tried_as = spec.subkind
        # What every rung so far tried and reported — a FRESH rung (never a retry
        # within one's own session, which already remembers its own turns) is handed
        # this, so it does not re-discover by hand what an earlier, cheaper rung
        # already found out.
        history = [f"{tried_as}: {answer.detail}"]
        for rung in spec.attempts:
            if answer.exit_code is not ExitCode.NOT_YET or _check_ran_out(answer) or _declined(answer):
                # A check that ran out of time gave no verdict: the goal may well hold already, and a
                # costlier rung cannot make a slow machine answer faster — it would change a machine
                # that may be fine. The timeout is the report. A person who declined the Windows permission
                # prompt has answered: an agent that goes on to try the same thing another way is asking again.
                break
            # The rung before this one did not reach the goal: this one takes the SAME
            # goal, with the same check as its verdict — never the caller's executor,
            # which belonged to whichever process just failed.
            say(f"{spec.display_label}: {rung.subkind}")
            exe_data = rung.exe_data
            if isinstance(exe_data, (AgentOp, PromptOp)):
                exe_data = exe_data.model_copy(update={"prompt": _earlier_attempts(history) + exe_data.prompt})
            promoted = spec.model_copy(update={"subkind": rung.subkind, "exe_data": exe_data, "attempts": []})
            rescued = await _attempt(promoted, answer.check or before, executor=None, seams=seams)
            prior_detail = answer.detail
            if not rescued.ran and NO_USABLE_LLM_SOURCE in rescued.detail:
                # The rung that could have tried another way had nobody to run it. "claude_code has no usable
                # LLM source: …" is a fact about the machine, not about what the person can do next.
                detail = (
                    f"{spec.display_label} wasn't installed: the automatic install didn't work, and no assistant is "
                    f"signed in to try another way. Sign in to an assistant, then run setup again. ({prior_detail})"
                )
            else:
                detail = f"{rescued.detail} (after the {tried_as} attempt: {prior_detail})"
            answer = rescued.model_copy(update={"detail": detail})
            tried_as = rung.subkind
            # The RAW detail, not the chain-wrapped one above — history entries stay
            # one line each rather than nesting a "(after ...)" inside a "(after ...)".
            history.append(f"{tried_as}: {rescued.detail}")
        return answer


def _navigate_target(exe: NavigateOp, env: Optional[dict], input: Any = MISSING) -> DockPointerSpec | NavigateResult:
    """The op's own target, else the ``pointer`` a wizard step bound."""
    if exe.target is not None:
        return exe.target
    if input is not MISSING:
        return to_declared(input, DockPointerSpec.spec_kind)
    raw = (env or {}).get(POINTER_INPUT_ENV)
    if not raw:
        return NavigateResult.not_found("This navigate op names no target, and no `pointer` input was given.")
    try:
        return DockPointerSpec.model_validate_json(raw)
    except ValueError as exc:
        return NavigateResult.not_found(f"The `pointer` input is not a dock pointer: {exc}")


def _navigate_bar(target: DockPointerSpec, answer: NavigateResult) -> str:
    """What a repair rung is told: where Flowpad tries to go, what it found, and the bar."""
    from flow_sdk.core.navigate import web_url_from_pointer  # noqa: PLC0415

    place = web_url_from_pointer(target.pointer) or f"{target.viewType}/{target.pointer}".rstrip("/")
    return (
        f"\n\nFlowpad is trying to open {place} and cannot use it yet: {answer.detail or answer.verdict}. "
        f"You are done only when {place} can be opened — Flowpad opens it again after you stop, "
        "and that is the verdict."
    )


def _navigate_still_fails(answer: NavigateResult) -> str:
    """The retry prompt for a navigate op's agent rung: what opening it again found."""
    return (
        f"Flowpad opened it again and it is still not usable: {answer.detail or answer.verdict} "
        f"(verdict: {answer.verdict}). Find out why and fix it, then check it yourself before you stop."
    )


async def _run_navigate(
    spec: ComputeOpSpec,
    *,
    seams: _Seams,
    navigate: Navigate,
    check_only: bool,
) -> NavigateResult:
    """A ``navigate`` op: the fast lane is the navigation itself; while it answers
    ``NOT_YET`` each rung of ``attempts`` gets its turn (an agent repairs what the
    navigation found — a server that is down), and navigating AGAIN after it is the
    check. An agent rung's ``retries`` are further turns in its session, told what the
    last navigation found. Never raises.

    Its own path rather than ``_attempt``'s, because the check here is not a shell
    command: a ``CliResult``-shaped re-check would have to pretend to be one.
    """
    exe = spec.exe_data
    label = spec.display_label or "navigate"
    target = _navigate_target(exe, seams.env, seams.input)
    if isinstance(target, NavigateResult):
        return target

    shown_in = (seams.env or {}).get(DISPLAY_INPUT_ENV) or seams.subject

    async def go() -> NavigateResult:
        with caused_by(actor="system", trigger="navigate", source=label):
            return await navigate(target, subject=shown_in, show=not check_only)

    seams.say(f"{label}: navigate")
    answer = await go()
    if check_only:
        return answer
    history = [f"navigate: {answer.detail or answer.verdict}"]
    for rung in spec.attempts:
        # Only a target that is not usable is a repair's business. Nothing delivered
        # (no browser open: ``ran`` False) is not something an agent can fix.
        if answer.exit_code is not ExitCode.NOT_YET or not answer.ran:
            break
        seams.say(f"{label}: {rung.subkind}")
        rung_exe = rung.exe_data
        if isinstance(rung_exe, (AgentOp, PromptOp)):
            rung_exe = rung_exe.model_copy(
                update={"prompt": _earlier_attempts(history) + rung_exe.prompt + _navigate_bar(target, answer)}
            )
        # Promoted with no check of its own, so the call's word comes back as is: the
        # verdict is the navigation that follows it.
        promoted = spec.model_copy(update={"subkind": rung.subkind, "exe_data": rung_exe, "attempts": []})
        call = await _call_and_check(promoted, None, executor=None, seams=seams)
        answer = await go()
        turns_left = rung_exe.retries if isinstance(rung_exe, AgentOp) else 0
        while turns_left and answer.exit_code is ExitCode.NOT_YET and call.ran and call.executor and not call.timed_out:
            turns_left -= 1
            seams.say(f"{label}: agent, again")
            told = rung_exe.model_copy(update={"prompt": _navigate_still_fails(answer)})
            call = await _call_and_check(
                promoted.model_copy(update={"exe_data": told}), None, executor=call.executor, seams=seams
            )
            answer = await go()
        history.append(f"{rung.subkind}: {call.detail}")
        if answer.exit_code is ExitCode.OK:
            answer = answer.model_copy(
                update={"detail": f"{label}: opened after the {rung.subkind} attempt.", "executor": call.executor}
            )
        else:
            answer = answer.model_copy(
                update={"detail": f"{answer.detail} (after the {rung.subkind} attempt: {call.detail})"}
            )
    return answer


def _adopt_installed_path() -> None:
    """Give everything this process spawns next the PATH a new terminal gets now.

    A call that changed the machine and passed its check usually installed a tool, and installers
    extend the PATH a NEW shell gets (Windows: the registry; Unix: the login dotfiles) — never the
    copy this process read at boot, which every worker, MCP server and shell it spawns inherits.
    The check itself reads a fresh PATH, so without this an install "passes" and the next agent
    still answers `command not found`. Never fails the op: an unreadable PATH leaves this one as is.
    """
    from flow_sdk.core.capabilities.env_probe import adopt_path, read_terminal_path  # noqa: PLC0415

    try:
        terminal, _why = read_terminal_path()
        if terminal:
            adopt_path(terminal)
    except Exception:  # noqa: BLE001 — a PATH refresh is a courtesy to later spawns, never a verdict
        pass


#: What a command's exit code says when the person declined the Windows permission prompt or cancelled the
#: installer (winget answers both the same way): winget's INSTALL_CANCELLED_BY_USER (0x8A15010C) and Windows' own ERROR_CANCELLED (1223, or
#: 0x800704C7 as an HRESULT). A process exit code is a DWORD, so it is compared unsigned.
_DECLINED_EXIT_CODES = frozenset({0x8A15010C, 1223, 0x800704C7})


def _declined(answer: ReturnedValue) -> bool:
    """The call ran and its exit code says the person said no — an answer, not a failure to retry another way."""
    code = getattr(answer, "returncode", None)
    return bool(answer.ran and code is not None and (code & 0xFFFFFFFF) in _DECLINED_EXIT_CODES)


def _check_ran_out(answer: ReturnedValue) -> bool:
    """The call ran, then its re-check was stopped at its budget before it could say anything."""
    return bool(answer.ran and answer.check is not None and answer.check.timed_out)


def _earlier_attempts(history: "list[str]") -> str:
    """What every rung before this one tried and reported, prepended to a fresh
    rung's own prompt — a within-session retry needs none of this, since the
    process it continues already remembers its own turns."""
    lines = "\n".join(f"- {line}" for line in history)
    return f"Earlier attempts at this same goal:\n\n{lines}\n\n"


async def _attempt(
    spec: ComputeOpSpec,
    before: Optional[CliResult],
    *,
    executor: Optional[str],
    seams: _Seams,
) -> ReturnedValue:
    """One call and its re-check — and, for an agent with ``retries``, further
    turns in the same session while the check still fails."""
    exe = spec.exe_data
    answer = await _call_and_check(spec, before, executor=executor, seams=seams)
    turns_left = exe.retries if isinstance(exe, AgentOp) else 0
    while turns_left and answer.exit_code is ExitCode.NOT_YET and answer.ran and answer.executor:
        if answer.timed_out:
            # That process is busy, not finished — prompting it again would stack a turn on a
            # turn it has not ended.
            break
        turns_left -= 1
        seams.say(f"{spec.display_label}: agent, again")
        # The same process, told only what it could not see: what the check said. The task
        # is already in its session.
        told = exe.model_copy(update={"prompt": _check_still_fails(answer.check, answer.detail)})
        again = spec.model_copy(update={"exe_data": told})
        answer = await _call_and_check(again, before, executor=answer.executor, seams=seams)
    return answer


def _check_still_fails(check: Optional[CliResult], detail: str = "") -> str:
    """The retry prompt: the check's command, its exit code, and the tail of what it printed. With no
    check, what failed was the result itself (a value that is not the declared output): ``detail`` says why."""
    if check is None:
        return f"Your result was not taken: {detail}\n\nWrite it again, fixed, as \"Your result\" below says."
    output = ((check.stderr or "").strip() or (check.stdout or "").strip())[-800:]
    return (
        f"The completion check still fails. It ran:\n\n    {check.command}\n\n"
        f"and exited {check.returncode}{' with:' + chr(10) + chr(10) + output if output else ''}.\n\n"
        "Find out why and fix it, then run the check yourself before you stop."
    )


async def _call_and_check(
    spec: ComputeOpSpec,
    before: Optional[CliResult],
    *,
    executor: Optional[str],
    seams: _Seams,
) -> ReturnedValue:
    """The ONE call the spec's subkind names, then the re-check that is its verdict."""
    exe = spec.exe_data
    started = time.monotonic()
    call = await _CALLS[type(exe)](
        spec,
        workdir=seams.workdir,
        platform=seams.platform,
        env=seams.env,
        executor=executor,
        subject=seams.subject,
        ask_timeout=seams.ask_timeout,
        shell=seams.shell,
        launch=seams.launch,
        say=seams.say,
        wizard_id=seams.wizard_id,
        values=seams.values,
        answered=seams.answered,
        input=seams.input,
        context=seams.context,
    )
    if not call.duration_s:
        call = call.model_copy(update={"duration_s": time.monotonic() - started})

    if not spec.convergent or not exe.RECHECKED:
        # No re-check: an op with no check has only the call's own word, and a
        # person's valid answer IS the verdict of an ask. A call that never ran
        # (NOT_APPLICABLE is `ok` too) produced no value, so there is nothing to
        # hold to the declared kind — doing so would demote "not this machine's
        # problem" to a failure.
        typed = spec.output is not None or isinstance(exe, PythonOp)
        return _with_value(spec, call) if (call.exit_code is ExitCode.OK and (call.ran or typed)) else call

    if not call.ran:
        # The call never happened — no command for this box, no harness to run
        # it. Nothing has changed since ``before``, so there is nothing to
        # re-check: running it again would spend a process (and up to
        # CHECK_TIMEOUT) to learn what we already know. The call's own exit code
        # and sentence stand — NOT_APPLICABLE must not become a failure, and
        # "nothing ran" must not read as "it ran and failed".
        return call.model_copy(update={"value": None, "check": before})

    after = await _check(spec, workdir=seams.workdir, platform=seams.platform, env=seams.env, shell=seams.shell)
    if after.exit_code is ExitCode.OK:
        if isinstance(exe, (CliOp, AgentOp)):
            _adopt_installed_path()
        done = call.model_copy(
            update={
                "exit_code": ExitCode.OK,
                "check": after,
                "detail": f"{spec.display_label}: done.",
            }
        )
        return _with_value(spec, done, said=after)
    reason = _reason(call)
    if _declined(call):
        detail = (
            f"{spec.display_label} wasn't installed: the installation was cancelled (the Windows permission "
            "prompt or the installer was declined). Run setup again when you are ready."
        )
    elif after.timed_out:
        budget = spec.completion_check.timeout(CHECK_TIMEOUT) if spec.completion_check else CHECK_TIMEOUT
        detail = (
            f"{spec.display_label}: the {spec.subkind} call ran, but its check did not answer within "
            f"{budget:g} s, so whether it worked is unknown — this machine is slow to start a process."
        )
    elif reason:
        detail = f"{spec.display_label}: {reason}"
    elif after.detail and _check_in_process(spec):
        # A check answered in this backend says WHY in its own words ("Bridge refused the API key"); a
        # process's exit code cannot, which is all the sentence below has to go on.
        detail = f"{spec.display_label}: {after.detail}"
    else:
        detail = f"{spec.display_label}: the {spec.subkind} call ran, but the check still fails.{_why(call)}"
    return call.model_copy(update={"exit_code": ExitCode.NOT_YET, "value": None, "check": after, "detail": detail})


#: `build_run_result`'s bare boilerplate, with no cause appended — the discriminator between
#: "the agent said nothing more" and "the agent's own detail names the real reason".
_AGENT_BOILERPLATE = {"The agent finished.", "The agent ended error.", "The agent ended interrupted."}


def _why(call: Any) -> str:
    """The call's own last word, for a log line that otherwise says only "failed".

    An installer that exits at once (a refused agreement, an ambiguous package
    id) is indistinguishable from one whose binary landed off the PATH unless
    its exit code and last line of output travel with the verdict.

    A CliResult's exit code/output IS that word; a PromptResult (the agent rung) has neither
    — its own ``detail`` is the equivalent one, when `build_run_result` found a real reason
    (a model an endpoint's chain refused, a budget exceeded) to append past the bare
    boilerplate. Without this, ``the agent call ran, but the check still fails`` says nothing
    a person can act on even when the transcript held the answer all along.
    """
    code = getattr(call, "returncode", None)
    output = (getattr(call, "stderr", "") or "").strip() or (getattr(call, "stdout", "") or "").strip()
    last = output.splitlines()[-1].strip() if output else ""
    if code == 0 and not last:
        # The call itself succeeded and said nothing — its own exit code is not
        # informative (of course it was 0), so there is nothing here that explains
        # why the goal is still unmet.
        return ""
    if code is None and not last:
        detail = (getattr(call, "detail", "") or "").strip()
        return f" ({detail})" if detail and detail not in _AGENT_BOILERPLATE else ""
    return f" (exit {code}{': ' + last[:200] if last else ''})"


def _reason(call: ReturnedValue) -> str:
    """A call that FAILED says why on its last stderr line ("Meta refused that App ID …"): that sentence is
    the person's next step, and the generic "the check still fails" would bury it. A call that succeeded
    but did not reach the goal has no reason of its own to give."""
    if call.exit_code is ExitCode.OK:
        return ""
    lines = [line.strip() for line in str(getattr(call, "stderr", "") or "").splitlines() if line.strip()]
    return lines[-1] if lines else ""


def refused_for(spec: ComputeOpSpec) -> ReturnedValue:
    """The one refusal an op can answer, in the op's own answer type.

    Both gates — the entity's (approved or system) and the runner's own
    ``trusted`` — say this, and a person should not meet two spellings of one
    sentence depending on which way the op was reached.
    """
    return spec.exe_data.ANSWER.refused(f"{spec.display_label} runs on this machine and has not been approved.")


def _say(on_status: Optional[Callable[[str], None]]) -> Callable[[str], None]:
    """Progress reporting is never fatal."""

    def say(text: str) -> None:
        if on_status is None or not text:
            return
        try:
            on_status(text)
        except Exception:  # noqa: BLE001 — reporting must never fail a producer
            pass

    return say


def _already(spec: ComputeOpSpec, said: CliResult) -> ReturnedValue:
    """A satisfied op's answer — including its VALUE, read off what the check printed."""
    answer = spec.exe_data.ANSWER
    done = answer.satisfied(f"{spec.display_label}: already satisfied.", ran=False, check=said)
    if spec.output_shape is None:
        return done
    try:
        if spec.output is not None and not (said.stdout or "").strip():
            raise DeclaredShapeError("the check returned no value")
        value = to_declared(value_from_stdout(said.stdout), spec.output_shape)
    except DeclaredShapeError as error:
        if not spec.exe_data.VALUE_FROM_CHECK:
            # An ask whose check is the GOAL's ("the credential is stored", "the app
            # is known"), not a read of the value: the goal holds, so nobody is asked
            # — and there is no value to hand on, which is not a failure. This is
            # what lets a wizard be run again and resume past answered questions.
            return done
        # The goal holds but the check did not print what the op promises to
        # return — the document disagreeing with itself. Say so.
        return answer.not_yet(
            f"{spec.display_label}: the check holds, but what it printed is not a {spec.output_shape} — {error}",
            ran=False,
            check=said,
        )
    return done.model_copy(update={"value": value, **({"value_present": True} if spec.output is not None else {})})


def _with_value(spec: ComputeOpSpec, answer: ReturnedValue, *, said: Optional[CliResult] = None) -> ReturnedValue:
    """The answer, its value held to ``output_spec_kind``.

    A value that does not satisfy the declared kind is a FAILURE, not a warning:
    a caller binding it into a later step would carry the breakage forward to
    somewhere it cannot be explained. What was produced stays on the result
    (``text``, ``stdout``) so a person can still read it.
    """
    typed = spec.output is not None or isinstance(spec.exe_data, PythonOp)
    if spec.output_shape is None:
        if isinstance(spec.exe_data, PythonOp) and answer.has_value:
            raise TypeError("a Python block that returns a value must declare output")
        return answer if spec.exe_data.PLAIN_VALUE else answer.model_copy(
            update={"value": None, **({"value_present": False} if typed else {})})
    raw = answer.value
    present = answer.has_value
    if said is not None and spec.exe_data.VALUE_FROM_CHECK:
        # The same value a later run reads off the check when nothing has to be done.
        raw = value_from_stdout(said.stdout)
        present = bool((said.stdout or "").strip())
    try:
        if typed and not present:
            raise DeclaredShapeError("call returned no value")
        value = to_declared(raw, spec.output_shape)
    except DeclaredShapeError as error:
        return answer.model_copy(
            update={
                "exit_code": ExitCode.NOT_YET,
                "value": None,
                **({"value_present": False} if typed else {}),
                "detail": f"{spec.display_label}: returned a value that is not a {spec.output_shape} — {error}",
            }
        )
    return answer.model_copy(update={"value": value, **({"value_present": True} if typed else {})})


# ── The calls, one per subkind. Each takes the same context and ignores what it
# does not need, so the dispatch is a table and not a branch. ─────────────────


async def _cli(
    spec: ComputeOpSpec,
    *,
    platform: str,
    workdir: Path,
    env: Optional[dict],
    shell: Shell,
    say: Callable[[str], None],
    **_: Any,
) -> CliResult:
    said = await _in_process(spec.exe_data, env, check=False, platform=platform)
    if said is not None:
        return said
    command = spec.exe_data.command_for(platform)
    if not command:
        return CliResult.not_applicable(f"{spec.display_label}: no command for this platform.")
    running = f"{spec.display_label}: {spec.subkind}"
    command_pid: dict[str, int] = {}
    async with _permission_prompt_watch(spec.display_label, platform, say, running, command_pid) as report:
        async with _install_progress(lambda: report(running)) as temp_env:
            # Each write to stdout/stderr re-says the rung: the one real sign of life a command gives, so a
            # long quiet install is told apart from a hung one by the row's own last update. A silent one
            # shows life by what it writes into its private temp folder (see `_install_progress`).
            # ``fresh``: an installer runs in a process of its own with a closed stdin even when the checks
            # share one shell -- one that asks a question must fail, never read the next command.
            said = await shell(
                command,
                timeout_seconds=spec.exe_data.timeout(),
                workdir=workdir,
                extra_env={**temp_env, **(env or {})},
                platform=platform,
                on_output=lambda line: report(f"{spec.display_label}: {line}" if line else running),
                on_spawn=lambda pid: command_pid.update(pid=pid),
                fresh=True,
            )
    return said.model_copy(update={"value": value_from_stdout(said.stdout),
                                   **({"value_present": bool((said.stdout or "").strip())} if spec.output is not None else {})})


#: ``{{name}}`` / ``{{name.key}}`` in a question's words — a value the run already has.
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_]+)((?:\.[A-Za-z0-9_]+)*)\s*\}\}")


def fill(text: str, env: Optional[dict]) -> str:
    """``text`` with each ``{{name}}`` (or ``{{name.key}}`` into a JSON value) replaced by the run's value of
    that name — what a question SHOWS (a link to tap, a code to send). Display only: it never reaches a
    command line. A name the run does not have is left as written."""
    from flow_sdk.core.wizard.state import input_env  # noqa: PLC0415 — the one spelling of a value's env name

    if not text or "{{" not in text:
        return text
    env = env or {}

    def one(match: "re.Match[str]") -> str:
        (key,) = input_env({match.group(1): ""})
        if key not in env:
            return match.group(0)
        value: Any = env[key]
        for part in [p for p in match.group(2).split(".") if p]:
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    return match.group(0)
            if not isinstance(value, dict) or part not in value:
                return match.group(0)
            value = value[part]
        return value if isinstance(value, str) else json.dumps(value)

    return _PLACEHOLDER.sub(one, text)


def placeholders(text: str) -> "set[str]":
    """The value names *text* shows through ``{{name}}`` — what :func:`fill` would look up."""
    return {match.group(1) for match in _PLACEHOLDER.finditer(text or "")}


def with_answers(prompt: str, values: Optional[dict]) -> str:
    """An agent's prompt with each ``{{NAME}}`` replaced by the TEXT an earlier step answered under that name. Only a
    text: what started the run (a message's state, an event) is a value, never words of the prompt. Any other name
    stays as written: a rule's are refused before it runs (``automations.then``), and what an earlier attempt printed
    may hold braces of its own."""
    def one(match: "re.Match[str]") -> str:
        answer = (values or {}).get(match.group(1))
        return answer if isinstance(answer, str) and not match.group(2) else match.group(0)

    return _PLACEHOLDER.sub(one, prompt or "")


#: A command at the very start of a prompt (``/pr review``, ``/plugin:skill``) -- not a path (``/tmp/x``).
_COMMAND = re.compile(r"/[A-Za-z][\w-]*(?::[\w-]+)*(?=\s|$)")


#: What stands where a prompt's words would, when it is only a command and something is said before them.
DO_THE_COMMAND = "Do what the command at the top says."


def split_command(prompt: str) -> tuple[str, str]:
    """A prompt's command line and the words after it; ("", the prompt) when it opens with no command."""
    line, _, words = (prompt or "").strip().partition("\n")
    return (line.strip(), words.strip()) if _COMMAND.match(line) else ("", prompt)


#: How often a Windows call checks for an open permission prompt or installer window.
_PERMISSION_PROMPT_POLL_SECONDS = 2.0

#: How often a running call's private temp folder is looked at for growth.
_PROGRESS_POLL_SECONDS = 5.0


def _folder_bytes(folder: str) -> int:
    """Bytes under *folder*. A file that vanishes mid-scan (an installer cleaning up) counts as 0."""
    total = 0
    stack = [folder]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


@asynccontextmanager
async def _install_progress(on_progress: Callable[[], None]) -> AsyncIterator[dict]:
    """A private temp folder for one command, and a sign of life whenever it grows.

    A silent install (winget, an MSI) prints nothing for minutes, yet it is busy downloading and
    unpacking — into the temp folder. Handing the command its OWN folder (``TEMP`` / ``TMP`` /
    ``TMPDIR``) makes that growth the one place to look: no guessing which folders an installer
    uses, and nothing outside the person's own temp folder that could be unreadable to them.
    Growth calls ``on_progress`` (which re-says the rung, as output does); silence says nothing, so
    a hung command still reads as stuck. Yields the environment that points the command at it.

    Never fails the call: when the folder cannot be made the command runs with the machine's own
    temp folder, unwatched.
    """
    try:
        folder = tempfile.mkdtemp(prefix="flowpad-op-")
    except OSError:
        yield {}
        return

    async def watch() -> None:
        last = 0
        while True:
            await asyncio.sleep(_PROGRESS_POLL_SECONDS)
            size = await asyncio.to_thread(_folder_bytes, folder)
            if size != last:
                last = size
                on_progress()

    watcher = asyncio.create_task(watch())
    try:
        yield {"TEMP": folder, "TMP": folder, "TMPDIR": folder}
    finally:
        watcher.cancel()
        shutil.rmtree(folder, ignore_errors=True)


@asynccontextmanager
async def _permission_prompt_watch(
    label: str,
    platform: str,
    say: Callable[[str], None],
    running: str,
    command_pid: Optional[dict] = None,
) -> AsyncIterator[Callable[[str], None]]:
    """While a Windows call runs, say "waiting for you" for as long as it needs the person.

    Two things need them: a permission prompt (UAC), and a window the command itself opened — an
    installer asking something. Both leave the installer blocked and silent, which looks exactly like
    a hang. ``command_pid`` (filled by the caller once the command exists) names the command whose
    windows count; without it only a permission prompt is looked for.

    Yields the call's own reporter: what the call says passes through, except while the person is
    needed — then the row keeps saying so, and goes back to the call's latest line once they have
    answered. Off Windows it is ``say`` itself and nothing is watched.
    """
    if (platform or sys.platform) != "win32":
        yield say
        return
    state: dict = {"cause": None, "last": running}
    waiting = {
        "prompt": f"{label}: waiting for you — approve the Windows permission prompt…",
        "window": f"{label}: waiting for you — a window opened by the installer needs your answer (look for it in the taskbar)…",
    }

    def report(text: str) -> None:
        if text:
            state["last"] = text
        if state["cause"]:
            say(waiting[state["cause"]])
        elif text:
            say(text)

    async def watch() -> None:
        while True:
            cause = None
            if await asyncio.to_thread(_permission_prompt_open):
                cause = "prompt"
            elif command_pid and await asyncio.to_thread(_command_window_open, command_pid.get("pid")):
                cause = "window"
            if cause != state["cause"]:
                state["cause"] = cause
                say(waiting[cause] if cause else state["last"])
            await asyncio.sleep(_PERMISSION_PROMPT_POLL_SECONDS)

    watcher = asyncio.create_task(watch())
    try:
        yield report
    finally:
        watcher.cancel()


def _permission_prompt_open() -> bool:
    """Whether a Windows permission prompt (UAC, drawn by ``consent.exe``) is open.

    A machine-wide installer blocks on it and prints nothing — the same silence as a hang — so
    while it is open the row says the person has to act ("waiting for you"), not that the step
    may be stuck. Any prompt counts: during a setup run it is almost always the install's own.
    """
    import psutil  # noqa: PLC0415

    try:
        return any((p.info.get("name") or "").lower() == "consent.exe" for p in psutil.process_iter(["name"]))
    except Exception:  # noqa: BLE001 — a failed probe is "no prompt", never a failed install
        return False


#: Window classes that are a console, not something a person answers.
_CONSOLE_WINDOW_CLASSES = frozenset({"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"})


def _command_window_open(pid: Optional[int]) -> bool:
    """Whether the command *pid*, or anything it started, has a window on screen that has a title.

    Only the command's own windows: an unrelated program's window is nothing this step waits for.
    The command's own console is not one either. Windows only; anything unexpected is "no window".
    """
    if sys.platform != "win32" or not pid:
        return False
    try:
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        import psutil  # noqa: PLC0415

        tree = {pid, *(child.pid for child in psutil.Process(pid).children(recursive=True))}
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        found: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)  # type: ignore[attr-defined]
        def visit(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value not in tree or user32.GetWindowTextLengthW(hwnd) == 0:
                return True
            window_class = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, window_class, 256)
            if window_class.value in _CONSOLE_WINDOW_CLASSES:
                return True
            found.append(hwnd)
            return False

        user32.EnumWindows(visit, 0)
        return bool(found)
    except Exception:  # noqa: BLE001 — a failed probe is "no window", never a failed install
        return False


async def _ask(
    spec: ComputeOpSpec,
    *,
    ask_timeout: Optional[float],
    say: Callable[[str], None],
    workdir: Path,
    wizard_id: str = "",
    env: Optional[dict] = None,
    platform: str = "",
    shell: Shell = run_shell,
    answered: Optional[AskResult] = None,
    input: Any = MISSING,
    **_: Any,
) -> AskResult:
    """Put the op's declared output to a person and wait for the answer.

    A bounded time, unless the op is ``until_answered``. Asked here when this
    process is the backend the answer reaches; handed to the backend otherwise
    (``ask.ask_through_backend``). ``answered``: the person was asked before the
    run, and this is what they said.
    """
    if answered is not None:
        return answered
    from flow_sdk.core.compute_op.ask import ask_person, ask_through_backend, served_here  # noqa: PLC0415

    if input is not MISSING:
        from flow_sdk.core.wizard.state import input_env  # noqa: PLC0415

        env = {**(env or {}), **input_env({"input": input})}

    # The caller's span when it gives one, else the op's own, else the product
    # default. An override may be longer than the default: a person working in
    # another application (a provider's dashboard) takes minutes, and a wizard
    # that runs out of time is simply resumed. An `until_answered` op has no
    # deadline unless a caller imposes one.
    timeout: Optional[float]
    if ask_timeout is not None:
        timeout = ask_timeout
    elif spec.exe_data.until_answered:
        timeout = None
    else:
        timeout = spec.exe_data.timeout()
    say(f"{spec.display_label}: waiting for you…")
    ask = ask_person if served_here() else ask_through_backend
    detail = fill(spec.exe_data.detail, env)
    while True:
        asking = _ask_once(ask, spec, env, timeout=timeout, detail=detail, wizard_id=wizard_id,
                           workdir=workdir, say=say)
        if spec.exe_data.auto_continue and _has_check(spec):
            answered = await _ask_until_held(asking, spec, workdir=workdir, platform=platform, env=env, shell=shell)
        else:
            answered = await asking
        if not (spec.exe_data.recheck and _has_check(spec)) or not answered.ok:
            return answered
        # The gate: the answer is not the proof. Check the goal; while it does not hold, ask again with
        # the check's own reason under the question.
        said = await _check(spec, workdir=workdir, platform=platform, env=env, shell=shell)
        if said is not None and said.exit_code is ExitCode.OK:
            return answered
        reason = last_line(said.stderr if said is not None else "") or "Not done yet."
        detail = f"{fill(spec.exe_data.detail, env)}\n\n**{reason}**".strip()


#: How long an ``auto_continue`` question waits between looks at its goal (the next look starts only after
#: the last one ended, so a slow check never overlaps itself).
AUTO_CONTINUE_EVERY_SECONDS = 3.0


def _has_check(spec: ComputeOpSpec) -> bool:
    return spec.completion_check is not None or bool(spec.status_check)


async def _ask_until_held(asking: Awaitable[AskResult], spec: ComputeOpSpec, *, workdir: Path, platform: str,
                          env: Optional[dict], shell: Shell) -> AskResult:
    """The question, closed by itself the moment the op's goal holds (``auto_continue``) -- or the person's answer,
    whichever comes first. Cancelling the ask withdraws the question from the person's screen."""
    task = asyncio.ensure_future(asking)
    try:
        while not task.done():
            said = await _check(spec, workdir=workdir, platform=platform, env=env, shell=shell)
            if said is not None and said.exit_code is ExitCode.OK:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                # The goal holding IS the answer -- the same one an op whose goal held before anyone was asked
                # gives (``_already``): a confirm's ``{}``, a value read off the check, or none. A fixed ``{}``
                # failed every question whose answer is a string ("choose one way", once signed in).
                return _already(spec, said)
            await asyncio.wait({task}, timeout=AUTO_CONTINUE_EVERY_SECONDS)
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def _ask_once(ask, spec: ComputeOpSpec, env: Optional[dict], *, timeout, detail: str, wizard_id: str,
                    workdir: Path, say: Callable[[str], None]) -> AskResult:
    return await ask(
        spec.name or "op",
        fill(spec.exe_data.prompt or spec.display_label, env),
        spec.output_shape,
        timeout=timeout,
        label=spec.display_label,
        detail=detail,
        submit_label=spec.exe_data.submit_label,
        cancel_label=spec.exe_data.cancel_label,
        labels=dict(spec.exe_data.labels),
        stage=spec.exe_data.stage.model_dump(mode="json") if spec.exe_data.stage is not None else None,
        verify=spec.exe_data.verify.model_dump(mode="json") if spec.exe_data.verify is not None else None,
        origin=spec.exe_data.origin.model_dump(mode="json") if spec.exe_data.origin is not None else None,
        secret=spec.exe_data.secret,
        file=spec.exe_data.file,
        auto=spec.exe_data.auto_continue,
        choices=spec.exe_data.choices,
        wizard_id=wizard_id,
        guide=fill(spec.setup or "", env),
        # AI Assist: the agent follows the same guide, for the setup's own span once started.
        assist_agent=spec.exe_data.assist_agent,
        setup_timeout=spec.setup_timeout(),
        workdir=str(workdir),
        say=say,
    )


def _output_form(spec: ComputeOpSpec) -> Any:
    shape = spec.output_shape
    return fields_of_kind(shape) if isinstance(shape, str) else shape


async def _prompt(spec: ComputeOpSpec, *, input: Any = MISSING, **_: Any) -> PromptResult:
    """One model call with no tools, through the box's default LLM source."""
    endpoint = await _box_llm()
    if endpoint is None:
        return PromptResult.not_yet(
            f"{spec.display_label}: this box has no LLM source that can answer a prompt.",
            ran=False,
        )
    system = "\n\n".join(p.strip() for p in (spec.description, spec.setup) if p and p.strip())
    user = spec.exe_data.prompt
    if input is not MISSING:
        user += "\n\nInput JSON:\n" + TypeAdapter(Any).dump_json(input).decode()
    if spec.output_shape is not None:
        user += f"\n\nAnswer with JSON shaped like: {_output_form(spec)}"
    try:
        text = await endpoint.create_completion(system, user, timeout=spec.exe_data.timeout())
    except TimeoutError:
        return PromptResult.not_yet(f"{spec.display_label}: the model did not answer in time.", timed_out=True)
    except Exception as error:  # noqa: BLE001 — an upstream failure is an answer, not a crash
        return PromptResult.not_yet(f"{spec.display_label}: the model call failed — {error}")
    text = text if isinstance(text, str) else str(text)
    return PromptResult.satisfied(f"{spec.display_label}: answered.", value=value_from_reply(text), text=text,
                                  endpoint=str(endpoint.typeid),
                                  **({"value_present": bool(text.strip())} if spec.output is not None else {}))


async def _box_llm() -> Any:
    """The box's default LLM source, when it can answer an API call — else None.

    The box's own ranking (``pick_llm_candidate``) over the sources that can: a
    device login (a vendor CLI signed in) funds a harness, not an API call, and
    must not shadow a stored key here.
    """
    try:
        from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import (  # noqa: PLC0415
            list_llm_candidates,
            pick_llm_candidate,
        )
        from flow_sdk.builtin.llm_endpoint import LLMEndpointKind  # noqa: PLC0415
        from flow_sdk.core.capabilities.registry import resolve_default_worker_type  # noqa: PLC0415

        candidates = await list_llm_candidates(str(await resolve_default_worker_type()))
    except Exception:  # noqa: BLE001 — no source is an answer, not a crash
        return None
    def _can_answer_api(candidate: Any) -> bool:
        endpoint = candidate.endpoint
        if endpoint.kind == LLMEndpointKind.DEVICE or endpoint.dialect is None:
            return False
        # ``list_llm_candidates`` marks hub endpoints eligible from the plaintext user record
        # (``hub_auth_available``) so UI status polls stay keychain-safe. Before choosing a hub
        # endpoint for a real API call, verify this process can actually resolve a credential
        # (public bindings resolve ``PUBLIC_ENDPOINT_TOKEN`` and need no hub login).
        if (
            endpoint.kind == LLMEndpointKind.HUB
            and getattr(candidate, "source", None) is not None
            and (not endpoint.resolve_api_key() or not endpoint._hub_invoke_url())
        ):
            return False
        return True

    chosen = pick_llm_candidate([c for c in candidates if _can_answer_api(c)])
    return chosen.endpoint if chosen is not None else None


async def _agent(spec: ComputeOpSpec, *, workdir: Path, **kwargs: Any) -> PromptResult:
    """An agent call. One that only answers a value (a declared output, no check) changes nothing
    where it runs: it runs in a folder of its own, gone once its result is read — never the
    caller's folder, which would collect a ``steps/<op>-<call>/result.json`` per call."""
    if spec.output_shape is None or spec.convergent:
        return await _agent_in(spec, workdir=workdir, **kwargs)
    scratch = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix=f"flowpad-{spec.name or 'op'}-"))
    try:
        return await _agent_in(spec, workdir=scratch, **kwargs)
    finally:
        await asyncio.to_thread(shutil.rmtree, scratch, True)


async def _agent_in(
    spec: ComputeOpSpec,
    *,
    workdir: Path,
    platform: str,
    executor: Optional[str],
    subject: str,
    launch: Launch,
    say: Callable[[str], None],
    values: Optional[dict] = None,
    input: Any = MISSING,
    context: Any = None,
    **_: Any,
) -> PromptResult:
    """A spawned harness with tools. Its value comes through a receipt it writes.

    With ``executor``, the SAME process gets a further turn in its session —
    the caller's prompt is all it is told; the task is already in the session.
    """
    receipt_name = f"{spec.name or 'op'}-{context.call_id}" if context else spec.name or "op"
    path = receipt_path(workdir, receipt_name)
    # BEFORE the launch, always: a previous run's receipt read as this run's
    # result reports the last run's success for a call that did nothing.
    clear_receipt(path)
    prompt = spec.exe_data.prompt if executor else _prompt_for(spec, values, platform=platform, workdir=workdir)
    if spec.output_shape is not None:
        prompt += result_contract(path, VALUE_KEY, _output_form(spec))
    mounted, agent_context = _agent_scope(spec.exe_data, values, input=input)
    if isinstance(mounted, PromptResult):
        return mounted
    if input is not MISSING:
        mounted = input if isinstance(input, DataSpec) else DataSpec.parse({"input": spec.input})(input=input)
    def progress_update(progress):
        if context is not None and getattr(progress, "executor", None):
            context.attach_executor(progress.executor)
        report(getattr(progress, "text", "") or "")

    # An agent that runs a machine-wide installer blocks on the same permission prompt a command does.
    async with _permission_prompt_watch(spec.display_label, platform, say, f"{spec.display_label}: agent") as report:
        said = await launch(
            agent=spec.exe_data.agent,
            prompt=prompt,
            name=spec.display_label,
            workdir=workdir,
            context_data={"compute_op": spec.name, **agent_context.context_data,
                          **({"invocation_id": context.invocation_id, "call_id": context.call_id} if context else {})},
            target_typeid_str=agent_context.target_typeid_str or subject,
            timeout_seconds=spec.exe_data.timeout(),
            on_status=progress_update,
            executor=executor,
            input=mounted,
            shared_context_entities=agent_context.shared_context_entities,
        )
    if spec.output_shape is None or not said.ok:
        return said
    receipt = read_step_result(path, output=VALUE_KEY)
    if not receipt.ok:
        return said.model_copy(
            update={
                "exit_code": ExitCode.NOT_YET,
                "detail": f"{spec.display_label}: {receipt.error or 'the agent reported a failure'}",
                "reported": receipt.reported,
            }
        )
    return said.model_copy(update={"value": receipt.value, "text": said.text or receipt.summary, "reported": True,
                                   **({"value_present": True} if spec.output is not None else {})})


def _agent_scope(exe: AgentOp, values: Optional[dict], *, input: Any = MISSING) -> "tuple[Any, LaunchContext]":
    """What the scope hands this launch: the value to mount as input (``None`` for workdir
    mode), and the launch context to stamp. A named value that is not what the op said
    is an answer, not a crash: the ``PromptResult`` that says so comes back in its place."""
    scope = values or {}
    mounted: Any = None
    if exe.input and input is MISSING:
        mounted = scope.get(exe.input)
        if mounted is None:
            return PromptResult.not_applicable(f"nothing named {exe.input!r} is in scope to give the agent"), LaunchContext()
        if not isinstance(mounted, DataSpec):
            return (
                PromptResult.not_applicable(f"{exe.input!r} is a {type(mounted).__name__}, not a value an agent can be given"),
                LaunchContext(),
            )
    context = LaunchContext()
    if exe.launch_context:
        given = scope.get(exe.launch_context)
        if isinstance(given, LaunchContext):
            context = given
        elif isinstance(given, dict):
            context = LaunchContext.model_validate(given)
        elif given is not None:
            return PromptResult.not_applicable(f"{exe.launch_context!r} is not a launch context"), LaunchContext()
    return mounted, context


async def _decision(
    spec: ComputeOpSpec,
    *,
    values: Optional[dict] = None,
    input: Any = MISSING,
    say: Callable[[str], None],
    **_: Any,
) -> DecisionVerdict:
    """A closed question about one value in scope. The verdict IS the answer; nothing re-checks it."""
    exe = spec.exe_data
    state = input if input is not MISSING else (values or {}).get(exe.input)
    if state is None and input is MISSING:
        return DecisionVerdict.not_applicable(f"{spec.display_label}: nothing named {exe.input!r} is in scope to decide about")
    say(f"{spec.display_label}: deciding")
    return await decide_op(exe, state)


async def _endpoint(
    spec: ComputeOpSpec,
    *,
    workdir: Optional[Path] = None,
    values: Optional[dict] = None,
    input: Any = MISSING,
    say: Callable[[str], None],
    **_: Any,
) -> ReturnedValue:
    """One capability of a hub API endpoint, run on the request in scope. The result IS the answer."""
    exe = spec.exe_data
    request = input if input is not MISSING else (values or {}).get(exe.input)
    if request is None:
        return ReturnedValue.not_applicable(f"{spec.display_label}: nothing named {exe.input!r} is in scope to send")
    say(f"{spec.display_label}: {exe.kind}")
    return await endpoint_op(exe, request, out_dir=workdir)


def _prompt_for(spec: ComputeOpSpec, values: Optional[dict], *, platform: str, workdir: Path) -> str:
    """The goal, how a person does it by hand, what is asked, and the bar.

    The bar names the directory it is judged in. Every launched agent is also
    told to write the files it produces to its run's output folder, and an agent
    that read "here" as that folder made its own copy of the check pass there
    while the re-check, run in ``workdir``, still failed.
    """
    # ``$FLOWPAD_FLOW``, never a bare ``flow``: an agent's PATH is scrubbed of Flowpad's own
    # environment, so on a pip-installed box the bare name resolves to nothing.
    flow = "& $env:FLOWPAD_FLOW" if (platform or sys.platform) == "win32" else '"$FLOWPAD_FLOW"'
    check = (
        f"{flow} status --refresh --check {spec.status_check}"
        if spec.status_check
        else spec.completion_check.command_for(platform)
        if spec.completion_check is not None
        else None
    )
    bar = (
        f"You are done only when this exits 0, run from `{workdir}` — the caller "
        f"runs it there after you stop, so the goal lands there, not in your output folder:\n\n    {check}"
    )
    command, words = split_command(with_answers(spec.exe_data.prompt, values))
    parts = [
        command,  # first, or the worker reads it as words and not as a command
        f"Goal: {spec.display_label}." if spec.display_label else "",
        spec.description,
        words or (DO_THE_COMMAND if command and spec.description else ""),
        f"How this is done by hand:\n\n{spec.setup}" if spec.setup else "",
        bar if check else "",
    ]
    return "\n\n".join(part.strip() for part in parts if part and part.strip())


#: The one call each subkind makes — keyed by its ``exe_data`` class.
_CALLS: "dict[type, Callable[..., Awaitable[ReturnedValue]]]" = {
    PythonOp: run_python,
    CliOp: _cli,
    DecisionOp: _decision,
    EndpointOp: _endpoint,
    AskOp: _ask,
    PromptOp: _prompt,
    AgentOp: _agent,
}
