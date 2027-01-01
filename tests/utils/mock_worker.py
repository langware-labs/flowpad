"""Fast, test-only agentic worker for exercising orchestration data flow.

The harness deliberately is not registered as a Flowpad vendor.  Tests install
``MockDriver`` at the ``AgenticProcess`` driver-resolution seam, so production
schemas, bootstrap payloads, and UI worker lists remain unchanged.

Two ways to say what the worker does on a turn:

* ``response_for(prompt) -> str`` — the reply text, nothing else (the original shape).
* ``behavior(turn) -> str | Awaitable[str]`` — a :class:`MockTurn` that sees what a real worker
  receives (the prompt, the system instructions exactly as this vendor's driver projected them,
  the loaded skills, the native ``--agents`` roster) and can act the way a real worker acts: run
  the real ``flow`` CLI (``turn.flow(...)``) and call a native subagent (``turn.native_subagent``).
  Both actions are recorded in the transcript as real-shaped tool calls.
* File actions — ``turn.read/write/edit/rename/delete/listdir`` on ``turn.input_dir``,
  ``turn.output_dir`` or any path — act on disk and are recorded as the tool call a real worker
  makes (``Read``, ``Write``, ``Edit``, ``Bash mv``, ``Bash rm``, ``Bash ls``). Each one runs through
  ``handlers[name]``: the default does the real disk operation, and a test may pass its own
  (``MockDriver(handlers={"write": ...})``) to fail it, corrupt it or do something else instead.

**Any vendor.** :func:`mock_driver_for` builds the mock on top of a real vendor driver class
(claude, codex, copilot, opencode, deepagents), so the vendor's own instruction projection and
capability traits run — only the model is replaced.

**Fast.** A mock turn is written whole before its worker unregisters, so nothing can land after
the turn's marker: the driver declares ``transcript_settle_seconds = 0`` and a turn takes a poll or
two instead of the 2 s a real CLI needs for its late tool writes.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process.cli_drivers.claude.driver import ClaudeDriver
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
    AgenticContext,
    AgenticWorker,
)
from flow_sdk.builtin.agentic_process.cli_drivers.headless_turn import run_headless_turn
from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData
from flow_sdk.transcript_analyzer import (
    TranscriptDescriptor,
    TranscriptFormat,
    TranscriptSource,
)
from flow_sdk.transcript_analyzer.worker_status import WorkerStatus, _tail_status

logger = logging.getLogger(__name__)

#: ``flow(process, args) -> result`` — how a turn runs the real ``flow`` CLI as this process.
FlowRunner = Callable[[Any, list[str]], Awaitable[dict]]
Behavior = Callable[["MockTurn"], Union[str, Awaitable[str]]]
#: ``handler(turn, *args)`` — one file action; the default does the real disk operation.
FileHandler = Callable[..., Any]


def _default_read(turn: "MockTurn", path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _default_write(turn: "MockTurn", path: Path, content: "str | bytes") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def _default_edit(turn: "MockTurn", path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise MockUsageError(f"edit: {old!r} is not in {path}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _default_rename(turn: "MockTurn", src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dst)


def _default_delete(turn: "MockTurn", path: Path) -> None:
    if path.is_dir():
        import shutil  # noqa: PLC0415

        shutil.rmtree(path)
    else:
        path.unlink()


def _default_listdir(turn: "MockTurn", path: Path) -> list[str]:
    return sorted(str(p.relative_to(path)) for p in path.rglob("*") if p.is_file()) if path.is_dir() else []


DEFAULT_HANDLERS: dict[str, FileHandler] = {
    "read": _default_read,
    "write": _default_write,
    "edit": _default_edit,
    "rename": _default_rename,
    "delete": _default_delete,
    "listdir": _default_listdir,
}


class MockUsageError(AssertionError):
    """A behavior did something a real worker in this position could not do."""


@dataclass
class MockTurn:
    """One turn, as the worker sees it."""

    prompt: str
    process: Any
    vendor: str
    #: The system instructions exactly as this vendor's driver projected them (its CLAUDE.md /
    #: AGENTS.md / instructions file) — what a real worker would read.
    instructions: str = ""
    #: Skills the worker can see (folder names under ``.claude/skills`` of its assets and mounted dirs).
    skills: list[str] = field(default_factory=list)
    #: The native subagent roster (``--agents``) — empty for a vendor that cannot spawn natively.
    agents: dict = field(default_factory=dict)
    spawns_subagents: bool = False
    _flow: Optional[FlowRunner] = None
    #: File-action handlers by name; missing names fall back to :data:`DEFAULT_HANDLERS`.
    handlers: dict = field(default_factory=dict)
    #: Tool calls made this turn, as transcript entries (assistant tool_use + user tool_result).
    entries: list[dict] = field(default_factory=list)
    flow_calls: list[list[str]] = field(default_factory=list)

    @property
    def message(self) -> str:
        """The prompt without the context line a channel turn opens with: what the person wrote."""
        return _CHANNEL_CONTEXT_LINE.sub("", self.prompt or "", count=1)

    @property
    def is_chief_of_staff(self) -> bool:
        from flow_sdk.tasks.cos import COS_MARKER  # noqa: PLC0415

        return COS_MARKER in self.instructions

    @property
    def owned_task_id(self) -> str:
        """The task this process was started to own, or ``""``."""
        if self.process is None or not hasattr(self.process, "first_context_of_type"):
            return ""
        from flow_sdk.tasks.ledger import task_id_of  # noqa: PLC0415

        return task_id_of(self.process)

    async def flow(self, *args: str) -> dict:
        """Run ``flow <args>`` as this process — the real CLI, route and backend."""
        if self._flow is None:
            raise MockUsageError("this mock driver was built without a flow runner")
        argv = [str(a) for a in args]
        result = await self._flow(self.process, argv)
        self.flow_calls.append(argv)
        self._tool("Bash", {"command": "flow " + " ".join(argv)}, json.dumps(result))
        return result

    def native_subagent(self, name: str, prompt: str, result: str) -> str:
        """Call a native subagent (Claude's Agent tool) — only one this worker was given."""
        if not self.spawns_subagents:
            raise MockUsageError(f"{self.vendor} cannot spawn native subagents")
        if name not in self.agents:
            raise MockUsageError(f"{name!r} is not in this worker's --agents roster {sorted(self.agents)}")
        self._tool("Agent", {"subagent_type": name, "prompt": prompt}, result)
        return result

    @property
    def result_path(self) -> Optional[Path]:
        """The result file this turn's prompt asks for, or None when it asks for none."""
        return result_path_in(self.prompt or "")

    def report(self, outcome: str = "Did it.", *, error: str = "") -> None:
        """Write that file: the work was done, or (*error*) it was not."""
        said = {"status": "error", "summary": error, "error": error} if error else {
            "status": "done", "summary": outcome, "data": {"outcome": outcome}}
        self.write(self.result_path, json.dumps(said))

    # ── the process's folders ─────────────────────────────────────────────────────

    @property
    def input_dir(self) -> Path:
        from flow_sdk.builtin.agentic_process.process_io import input_dir  # noqa: PLC0415

        return input_dir(self.process)

    @property
    def output_dir(self) -> Path:
        from flow_sdk.builtin.agentic_process.process_io import output_dir  # noqa: PLC0415

        return output_dir(self.process)

    @property
    def main_document(self) -> str:
        """The output's main document name, as the agent was told it (``cvspec.json``)."""
        for line in self.instructions.splitlines():
            if "JSON with the fields" in line:
                return line.split("`")[1]
        raise MockUsageError("this turn was not told an output layout")

    @property
    def workdir(self) -> Optional[Path]:
        workdir = getattr(self.process, "workdir", None)
        return Path(workdir) if workdir else None

    def _path(self, path: "str | Path") -> Path:
        """An absolute path, or one relative to the process's workdir (the worker's cwd)."""
        path = Path(path)
        if path.is_absolute():
            return path
        base = self.workdir or self.output_dir.parent
        return base / path

    def _handle(self, name: str, *args: Any) -> Any:
        return self.handlers.get(name, DEFAULT_HANDLERS[name])(self, *args)

    # ── file actions: a disk operation + the tool call a real worker would record ─

    def read(self, path: "str | Path") -> str:
        target = self._path(path)
        text = self._handle("read", target)
        self._tool("Read", {"file_path": str(target)}, str(text))
        return text

    def write(self, path: "str | Path", content: "str | bytes") -> Path:
        target = self._path(path)
        self._handle("write", target, content)
        shown = content if isinstance(content, str) else f"<{len(content)} bytes>"
        self._tool("Write", {"file_path": str(target), "content": shown}, f"File written: {target}")
        return target

    def edit(self, path: "str | Path", old: str, new: str) -> Path:
        target = self._path(path)
        self._handle("edit", target, old, new)
        self._tool("Edit", {"file_path": str(target), "old_string": old, "new_string": new}, f"File edited: {target}")
        return target

    def rename(self, src: "str | Path", dst: "str | Path") -> Path:
        source, target = self._path(src), self._path(dst)
        self._handle("rename", source, target)
        self._tool("Bash", {"command": f"mv '{source}' '{target}'"}, "")
        return target

    def delete(self, path: "str | Path") -> None:
        target = self._path(path)
        self._handle("delete", target)
        self._tool("Bash", {"command": f"rm -rf '{target}'"}, "")

    def listdir(self, path: "str | Path") -> list[str]:
        target = self._path(path)
        names = list(self._handle("listdir", target))
        self._tool("Bash", {"command": f"ls -R '{target}'"}, "\n".join(names))
        return names

    def say(self, text: str) -> None:
        """Words in the middle of the turn, before it goes on working."""
        self.entries.append(_assistant(self._session, [{"type": "text", "text": text}], stop_reason="tool_use"))

    @property
    def _session(self) -> str:
        return getattr(self.process, "session_id", "") or ""

    def _tool(self, name: str, tool_input: dict, output: str) -> None:
        tool_id = f"toolu_{mint_uuid().replace('-', '')[:20]}"
        self.entries.append(_assistant(self._session, [{"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}],
                                       stop_reason="tool_use"))
        self.entries.append(_user(self._session, [{"type": "tool_result", "tool_use_id": tool_id, "content": output}]))


def _user(session: str, content: "str | list[dict]") -> dict:
    return {"type": "user", "sessionId": session, "message": {"role": "user", "content": content}}


def _assistant(session: str, content: list[dict], *, stop_reason: str = "end_turn") -> dict:
    return {"type": "assistant", "sessionId": session,
            "message": {"id": mint_uuid(), "role": "assistant", "content": content, "stop_reason": stop_reason}}


async def _reply_of(turn: "Optional[MockTurn]", prompt: str, *, behavior: "Optional[Behavior]",
                    response_for: Callable[[str], str], turns: "Optional[list[MockTurn]]") -> str:
    """What the turn answers: its behavior's reply, or the plain mock's."""
    if behavior is None or turn is None:
        return str(response_for(prompt))
    turn.prompt = prompt
    if turns is not None:
        turns.append(turn)
    reply = behavior(turn)
    return str(await reply if inspect.isawaitable(reply) else reply)


class MockWorker(AgenticWorker):
    """One immediate turn that records a normal Claude-shaped transcript."""

    def __init__(
        self,
        transcript_path: Path,
        *,
        response_for: Callable[[str], str],
        received_prompts: list[str],
        turn: Optional[MockTurn] = None,
        behavior: Optional[Behavior] = None,
        turns: Optional[list[MockTurn]] = None,
    ) -> None:
        self.transcript_path = transcript_path
        self._response_for = response_for
        self._received_prompts = received_prompts
        self._turn = turn
        self._behavior = behavior
        self._turns = turns
        self._session_id: str | None = None

    async def execute(self, prompt: str, context: AgenticContext):
        self._session_id = context.session_id or mint_uuid()
        self._received_prompts.append(prompt)
        reply = await _reply_of(self._turn, prompt, behavior=self._behavior, response_for=self._response_for, turns=self._turns)
        entries = (
            _user(self._session_id, prompt),
            *(self._turn.entries if self._behavior is not None and self._turn is not None else ()),
            _assistant(self._session_id, [{"type": "text", "text": reply}]),
        )
        self.transcript_path.parent.mkdir(parents=True, exist_ok=True)
        with self.transcript_path.open("a", encoding="utf-8") as stream:
            for entry in entries:
                stream.write(json.dumps(entry) + "\n")

        # Keep the real AgenticWorker async-iterator contract without emitting
        # synthetic UI frames.  Agent message processing captures the answer from the
        # transcript, exactly as it does for a real harness.
        if False:  # pragma: no cover - marks this method as an async generator
            yield FlowData()

    def get_session_id(self) -> str | None:
        return self._session_id


class MockStreamWorker(AgenticWorker):
    """The same turn in a chat (the ``prompt`` action): the chat sees each thing it does as it does it, and the
    transcript gets the same lines. Without it a chat message would start the real CLI."""

    def __init__(self, driver: "_MockDriverMixin", process: Any) -> None:
        self._driver = driver
        self._process = process
        self._session_id: str | None = None

    async def execute(self, prompt: str, context: AgenticContext):
        from flow_sdk.builtin.agentic_process.cli_drivers.claude.event_to_flowdata import convert_event  # noqa: PLC0415

        driver, process = self._driver, self._process
        self._session_id = context.session_id or process.session_id or mint_uuid()
        path = driver._transcripts[process.id] = driver.transcript_root / f"{process.id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        driver.received_prompts.append(prompt)
        written: asyncio.Queue = asyncio.Queue()

        async def think() -> str:
            turn = await driver._mock_turn(process)
            if turn is not None:
                turn.entries = _Heard(written)
            return await _reply_of(turn, prompt, behavior=driver.behavior, response_for=driver.response_for, turns=driver.turns)

        def note(entry: dict) -> list[FlowData]:
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(entry) + "\n")
            return convert_event(entry) or []

        note(_user(self._session_id, prompt))
        thinking = asyncio.create_task(think())
        thinking.add_done_callback(lambda _task: written.put_nowait(None))
        try:
            while (entry := await written.get()) is not None:
                for fd in note(entry):
                    yield fd
            reply = await thinking
        finally:
            thinking.cancel()
        for fd in note(_assistant(self._session_id, [{"type": "text", "text": reply}])):
            yield fd
        for fd in convert_event({"type": "result", "subtype": "success", "is_error": False, "result": reply,
                                 "session_id": self._session_id}) or []:
            yield fd

    def get_session_id(self) -> str | None:
        return self._session_id


class _Heard(list):
    """A turn's entries, each also put on ``queue`` the moment it is made."""

    def __init__(self, queue: "asyncio.Queue") -> None:
        super().__init__()
        self._queue = queue

    def append(self, entry: dict) -> None:
        super().append(entry)
        self._queue.put_nowait(entry)


def result_path_in(prompt: str) -> Optional[Path]:
    """The result file a prompt asks for (``receipt.result_contract``), or None."""
    asked = re.search(r"exactly this path:\s*\n\s*(\S[^\n]*)", prompt)
    return Path(asked[1].strip()) if asked else None


#: The context line a channel turn opens with (``agent_serve.turn_body``): where the message came from.
_CHANNEL_CONTEXT_LINE = re.compile(r"\A<flowpad>.*?</flowpad>\n", re.S)


class _MockDriverMixin:
    """The mock half of a driver: the worker is :class:`MockWorker`, the transcript is its JSONL."""

    #: The mock writes its turn whole before unregistering — nothing lands after the marker, and
    #: there is nothing to wait for between looks.
    transcript_settle_seconds = 0.0
    transcript_poll_seconds = 0.01

    def _init_mock(self, transcript_root: Path, *, response_for=None, behavior=None, flow=None, handlers=None) -> None:
        self.transcript_root = transcript_root
        self.response_for = response_for or (lambda prompt: f"Mock reply: {prompt}")
        self.behavior = behavior
        self.flow = flow
        #: File-action overrides for every turn this driver takes (see :class:`MockTurn`).
        self.handlers: dict = dict(handlers or {})
        self.received_prompts: list[str] = []
        #: Every behavior turn taken, in order (what it saw and what it did).
        self.turns: list[MockTurn] = []
        self._transcripts: dict[str, Path] = {}

    @property
    def received_messages(self) -> list[str]:
        """``received_prompts`` without the context line a channel turn opens with: what the person wrote."""
        return [_CHANNEL_CONTEXT_LINE.sub("", prompt, count=1) for prompt in self.received_prompts]

    async def _mock_turn(self, process) -> Optional[MockTurn]:
        if self.behavior is None:
            return None
        prepared = await process.asset_workspace._prepare_system_instruction_assets()
        instructions = ""
        if prepared is not None:
            projected = getattr(prepared, "claude_file", None)
            if projected and Path(projected).is_file():
                instructions = Path(projected).read_text(encoding="utf-8")
            else:
                instructions = getattr(prepared, "instructions", "") or ""
        # Every skill the worker can see: its process assets plus each mounted dir (``--add-dir``: the
        # Flowpad assistant when enabled, the project's context folders).
        assets = getattr(prepared, "assets_dir", None) if prepared is not None else None
        mounted = [*([assets] if assets else []), *(getattr(process, "resolved_add_dirs", None) or [])]
        skills = sorted({
            p.name for d in mounted if (Path(d) / ".claude" / "skills").is_dir()
            for p in (Path(d) / ".claude" / "skills").iterdir() if p.is_dir()
        })
        spawns = bool(getattr(self, "spawns_subagents", False))
        agents = (process.get_agents_json() or {}) if spawns else {}
        return MockTurn(
            prompt="", process=process, vendor=str(getattr(self, "vendor_key", "claude")), instructions=instructions,
            skills=skills, agents=dict(agents), spawns_subagents=spawns, _flow=self.flow,
            handlers=dict(self.handlers),
        )

    async def headless_prompt(self, process, instruction: str):
        # Like every real driver's headless turn: bind the project and load its context
        # (dependencies) first, so ``turn.process.resolved_add_dirs`` is what a worker mounts.
        try:
            await process.get_project()
        except Exception:  # noqa: BLE001 — the real drivers log and continue too
            logger.debug("MockDriver.headless_prompt: get_project failed", exc_info=True)
        if not process.session_id:
            process.session_id = mint_uuid()
        transcript_path = self.transcript_root / f"{process.id}.jsonl"
        self._transcripts[process.id] = transcript_path
        worker = MockWorker(
            transcript_path,
            response_for=self.response_for,
            received_prompts=self.received_prompts,
            turn=await self._mock_turn(process),
            behavior=self.behavior,
            turns=self.turns,
        )
        context = AgenticContext(
            workdir=process.workdir,
            session_id=process.session_id,
        )
        return await run_headless_turn(
            self,
            process,
            worker,
            prompt=instruction,
            context=context,
            logger=logger,
        )

    def stream_worker(self, process) -> MockStreamWorker:
        return MockStreamWorker(self, process)

    def transcript_descriptor(self, process) -> TranscriptDescriptor | None:
        path = self._transcripts.get(process.id)
        if path is None:
            return None
        return TranscriptDescriptor(
            path=path,
            format=TranscriptFormat.CLAUDE_JSONL,
            source=TranscriptSource.PROCESS_LOCAL,
            session_id=process.session_id or "",
        )

    def transcript_path(self, process) -> Path | None:
        descriptor = self.transcript_descriptor(process)
        return descriptor.path if descriptor else None

    def tail_status(self, transcript_path: Path) -> WorkerStatus:
        return _tail_status(transcript_path)

    def load_history(self, process) -> list:
        """The turn's history, read from the transcript this mock wrote — the claude format, parsed by the
        claude driver's own reader, so a caller reads a mock turn exactly as it reads a real one."""
        from flow_sdk.builtin.agentic_process.cli_drivers.claude.session_history import (
            entry_to_flowdata,  # noqa: PLC0415
        )
        from flow_sdk.transcript_analyzer import AgentTranscriptFile  # noqa: PLC0415

        path = self.transcript_path(process)
        if path is None or not path.exists():
            return []
        return [fd for entry in AgentTranscriptFile("claude", path).entries for fd in entry_to_flowdata(entry)]

    def has_resumable_session(self, process) -> bool:
        path = self._transcripts.get(process.id)
        return path is not None and path.exists()


class MockDriver(_MockDriverMixin, ClaudeDriver):
    """Claude-compatible test driver backed by :class:`MockWorker`."""

    name = "mock"
    vendor_key = "claude"

    def __init__(
        self,
        transcript_root: Path,
        *,
        response_for: Callable[[str], str] | None = None,
        behavior: Behavior | None = None,
        flow: FlowRunner | None = None,
        handlers: dict[str, FileHandler] | None = None,
    ) -> None:
        self._init_mock(transcript_root, response_for=response_for, behavior=behavior, flow=flow, handlers=handlers)


#: The vendors a mock can stand in for — every registered worker vendor.
MOCK_VENDORS = ("claude", "codex", "copilot", "opencode", "deepagents")


def mock_driver_for(
    vendor: str,
    transcript_root: Path,
    *,
    response_for: Callable[[str], str] | None = None,
    behavior: Behavior | None = None,
    flow: FlowRunner | None = None,
    handlers: dict[str, FileHandler] | None = None,
):
    """A mock worker on top of ``vendor``'s real driver: its instruction projection and its traits
    (``spawns_subagents`` …) are the vendor's own; only the model is the mock."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import get_driver  # noqa: PLC0415

    real = type(get_driver(vendor))
    cls = type(f"Mock{real.__name__}", (_MockDriverMixin, real), {"vendor_key": vendor})
    driver = cls.__new__(cls)
    try:
        real.__init__(driver)
    except TypeError:
        pass
    driver._init_mock(transcript_root, response_for=response_for, behavior=behavior, flow=flow, handlers=handlers)
    return driver


__all__ = ["MOCK_VENDORS", "MockDriver", "MockTurn", "MockUsageError", "MockWorker", "mock_driver_for"]
