"""The Deep Agents runner — ``python -m flow_sdk.builtin.agentic_process.cli_drivers.deepagents.runner``.

``deepagents`` (LangChain) is a harness that ships as a Python package, not a CLI. This module
is the CLI FlowPad spawns around it, so the vendor is a subprocess like every other worker:
cancel is a process-tree kill, the spawn env carries the funding, and the ~4 s import of the
LangChain stack stays out of the backend.

One turn per invocation. The prompt arrives on stdin; every stdout line is one JSON event of
OUR protocol (the engine is a provider mirror, the wire is ours):

    init         model, cwd, resumed, tools[], subagents[], skills[], mcp_servers[], versions
    user         text                                   — the user's own turn
    text         message_id, text, agent                — one whole block per AI message
    reasoning    message_id, text, agent
    tool_call    tool_call_id, name, input, message_id, agent
    tool_result  tool_call_id, name, output, is_error, agent
    usage        message_id, model, input_tokens, output_tokens, cache_read_tokens, reasoning_tokens
    error        message, kind                          — non-terminal; a ``result`` follows.
                 ``kind="incomplete"``: the stream ended but the last message said nothing
    result       subtype, is_error, num_turns, duration_ms, usage   — terminal

Every line also carries ``type``, ``session_id`` and an ISO-8601 UTC ``timestamp``. ``agent`` is
``None`` for the main agent and a label for a subagent's subgraph, whose four block events also
carry ``owned_by_agent``: the ``task`` call running it. The terminal event is spelled
``result`` because the shared ``TranscriptDurabilityGate`` locks on that literal.

Sessions are LangGraph threads checkpointed to ONE SQLite file per session id, so two processes
never share a database and "is this session resumable" is a file check.

Stdlib-only at import: ``--version`` must answer inside the capability probe's budget, so the
LangChain stack is imported inside :func:`run_turn`, never at module scope.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from langgraph.types import TaskPayload, TaskResultPayload

RUNNER_VERSION = "1"
MODULE = "flow_sdk.builtin.agentic_process.cli_drivers.deepagents.runner"
DEFAULT_MODEL_FACTORY = "flow_sdk.builtin.agentic_process.cli_drivers.deepagents.models:openai_wire_model"

BASE_URL_ENV = "FLOWPAD_DEEPAGENTS_BASE_URL"
API_KEY_ENV = "FLOWPAD_DEEPAGENTS_API_KEY"
#: A cap on one reply's length, set by the funding binding; unset sends none.
MAX_OUTPUT_ENV = "FLOWPAD_DEEPAGENTS_MAX_OUTPUT_TOKENS"

#: The one permission mode this harness can honour: its ``execute`` tool sits outside
#: deepagents' filesystem permission model, so anything narrower would be a pretence.
SUPPORTED_PERMISSION_MODES = frozenset({"bypassPermissions"})

#: Tool output kept in an event; the full output already reached the model.
MAX_TOOL_OUTPUT_CHARS = 20_000

#: Label for events from a subagent's subgraph (``task`` tool). The subgraph namespace carries
#: a LangGraph task id, not the subagent's name, so the label is generic.
SUBAGENT_LABEL = "subagent"


def deepagents_version() -> str | None:
    """The installed engine's version from package metadata — never imports the engine."""
    from importlib import metadata

    try:
        return metadata.version("deepagents")
    except metadata.PackageNotFoundError:
        return None


class Emitter:
    """Writes protocol events to stdout, one JSON object per line, flushed per event."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id

    def emit(self, type_: str, **fields: Any) -> None:
        event = {
            "type": type_,
            "session_id": self.session_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **fields,
        }
        sys.stdout.write(json.dumps(event, separators=(",", ":"), default=str) + "\n")
        sys.stdout.flush()


def load_factory(spec: str):
    module_name, _, attr = spec.partition(":")
    if not module_name or not attr:
        raise ValueError(f"--model-factory must be 'module:callable', got {spec!r}")
    return getattr(importlib.import_module(module_name), attr)


def subagents_from_agents_json(agents_json: dict[str, Any]) -> list[dict[str, Any]]:
    """Claude's ``--agents`` JSON → deepagents ``SubAgent`` dicts.

    ``{name: {description, prompt, ...}}`` maps 1:1 (``prompt`` → ``system_prompt``). ``tools``
    and ``model`` are dropped on purpose: they name Claude tools and Claude model aliases, which
    mean nothing to this harness — a subagent inherits the main agent's tools and model.
    """
    subagents = []
    for name, entry in (agents_json or {}).items():
        if not isinstance(entry, dict):
            continue
        subagents.append(
            {
                "name": name,
                "description": str(entry.get("description") or name),
                "system_prompt": str(entry.get("prompt") or ""),
            }
        )
    return subagents


def mcp_connections(mcp_config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The ``mcpServers`` fragment → ``langchain-mcp-adapters`` connection dicts."""
    servers = mcp_config.get("mcpServers") if "mcpServers" in mcp_config else mcp_config
    connections: dict[str, dict[str, Any]] = {}
    for name, cfg in (servers or {}).items():
        if not isinstance(cfg, dict):
            continue
        if cfg.get("url"):
            transport = "sse" if cfg.get("type") == "sse" else "streamable_http"
            connection: dict[str, Any] = {"transport": transport, "url": cfg["url"]}
            if cfg.get("headers"):
                connection["headers"] = dict(cfg["headers"])
        else:
            connection = {"transport": "stdio", "command": cfg.get("command"), "args": list(cfg.get("args") or [])}
            if cfg.get("env"):
                connection["env"] = dict(cfg["env"])
        connections[name] = connection
    return connections


async def mcp_tools(connections: dict[str, dict[str, Any]]) -> tuple[list[Any], list[str]]:
    """Every tool of the servers that answer, and those servers' names.

    A server that cannot list its tools (one whose own setup is missing on this machine) is left
    out with a line on stderr: the turn runs without it, as it does in the other harnesses, rather
    than dying before the model is asked anything.
    """
    if not connections:
        return [], []
    from langchain_mcp_adapters.client import MultiServerMCPClient  # noqa: PLC0415 — the engine's dependency

    client = MultiServerMCPClient(connections)
    tools: list[Any] = []
    names: list[str] = []
    for name in sorted(connections):
        try:
            tools += await client.get_tools(server_name=name)
        except Exception as error:  # noqa: BLE001 — any failure of one server is that server's alone
            print(f"mcp server {name!r} is unavailable: {error}", file=sys.stderr)  # noqa: T201 — CLI output
            continue
        names.append(name)
    return tools, names


def _json_arg(value: str) -> dict[str, Any]:
    """A JSON argument given inline (``{...}``) or as a path to a JSON file."""
    text = value if value.lstrip().startswith("{") else Path(value).read_text(encoding="utf-8")
    parsed = json.loads(text)
    return parsed if isinstance(parsed, dict) else {}


def _text_of(content: Any) -> tuple[str, str]:
    """``(text, reasoning)`` from a message's content (a string, or a list of content blocks)."""
    if isinstance(content, str):
        return content, ""
    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    for block in content or []:
        if isinstance(block, str):
            text_parts.append(block)
        elif isinstance(block, dict):
            if block.get("type") == "text":
                text_parts.append(str(block.get("text") or ""))
            elif block.get("type") in ("reasoning", "thinking"):
                reasoning_parts.append(str(block.get("reasoning") or block.get("thinking") or block.get("text") or ""))
    return "".join(text_parts), "".join(reasoning_parts)


def _usage_fields(usage: dict[str, Any]) -> dict[str, int]:
    return {
        "input_tokens": int(usage.get("input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "cache_read_tokens": int((usage.get("input_token_details") or {}).get("cache_read") or 0),
        "reasoning_tokens": int((usage.get("output_token_details") or {}).get("reasoning") or 0),
    }


class TurnTranslator:
    """LangGraph ``updates`` → protocol events. Holds the turn's running totals."""

    def __init__(self, emitter: Emitter, model: str) -> None:
        self._emit = emitter.emit
        self._model = model
        self._tool_names: dict[str, str] = {}
        #: Subgraph namespace segment (``tools:<task id>``) to the ``task`` call running in it.
        self._subagent_calls: dict[str, str] = {}
        self.num_turns = 0
        #: Whether the MAIN agent's last message called a tool or answered in text. A completed
        #: turn always ends on one that does; one that does neither was cut short — an upstream
        #: failure delivered inside a 200 (empty content, no tool calls; ``finish_reason`` may say
        #: ``error`` or even ``stop``) that ends the graph normally, so nothing raises.
        self.answered = False
        self.finish_reason: str | None = None
        self.totals = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "reasoning_tokens": 0}

    def feed_task(self, task: TaskPayload | TaskResultPayload) -> None:
        """A LangGraph ``tasks`` event: remembers which ``task`` call each tools task runs, which
        is the only thing that ties a subgraph's namespace to the call that started it. Only a
        task's start names its calls (``input``); its result does not."""
        calls = task["input"] if "input" in task and task["name"] == "tools" else None
        for call in calls if isinstance(calls, list) else []:
            if isinstance(call, dict) and call.get("name") == "task":
                self._subagent_calls[f"tools:{task['id']}"] = str(call.get("id") or "")

    def feed(self, namespace: tuple, update: Any) -> None:
        # Who said it: ``agent`` names a subagent, ``owned_by_agent`` the ``task`` call running it.
        owner: dict[str, str | None] = {"agent": SUBAGENT_LABEL if namespace else None}
        parent_call = self._subagent_calls.get(str(namespace[-1])) if namespace else None
        if parent_call:
            owner["owned_by_agent"] = parent_call
        if not isinstance(update, dict):
            return
        for node_update in update.values():
            if not isinstance(node_update, dict):
                continue
            messages = node_update.get("messages")
            # A reducer-wrapped update (``Overwrite``) carries its list on ``.value``.
            messages = getattr(messages, "value", messages)
            for message in messages or []:
                self._message(message, owner)

    def _message(self, message: Any, owner: dict[str, str | None]) -> None:
        kind = type(message).__name__
        if kind in ("AIMessage", "AIMessageChunk"):
            self._ai_message(message, owner)
        elif kind == "ToolMessage":
            self._tool_message(message, owner)

    def _ai_message(self, message: Any, owner: dict[str, str | None]) -> None:
        message_id = getattr(message, "id", None)
        text, reasoning = _text_of(getattr(message, "content", ""))
        if owner["agent"] is None:
            self.num_turns += 1
            self.answered = bool(text.strip() or getattr(message, "tool_calls", None))
            self.finish_reason = (getattr(message, "response_metadata", None) or {}).get("finish_reason")
        if reasoning.strip():
            self._emit("reasoning", message_id=message_id, text=reasoning, **owner)
        for call in getattr(message, "tool_calls", None) or []:
            call_id = call.get("id")
            self._tool_names[str(call_id)] = str(call.get("name") or "")
            self._emit(
                "tool_call",
                tool_call_id=call_id,
                name=call.get("name"),
                input=call.get("args") or {},
                message_id=message_id,
                **owner,
            )
        if text.strip():
            self._emit("text", message_id=message_id, text=text, **owner)
        usage = getattr(message, "usage_metadata", None)
        if usage:
            fields = _usage_fields(dict(usage))
            for key, value in fields.items():
                self.totals[key] += value
            self._emit("usage", message_id=message_id, model=self._model, **fields)

    def _tool_message(self, message: Any, owner: dict[str, str | None]) -> None:
        call_id = str(getattr(message, "tool_call_id", "") or "")
        output, _ = _text_of(getattr(message, "content", ""))
        self._emit(
            "tool_result",
            tool_call_id=call_id,
            name=getattr(message, "name", None) or self._tool_names.get(call_id),
            output=output[:MAX_TOOL_OUTPUT_CHARS],
            is_error=getattr(message, "status", "success") == "error",
            **owner,
        )


def system_prompt_for(workdir: Path, instructions: str) -> str:
    """The cwd has to be said: with real host paths the model otherwise starts at ``/``."""
    base = (
        f"Your working directory is {workdir}. File tools take absolute paths — create and edit "
        f"files under that directory unless told otherwise. Shell commands already run there."
    )
    return f"{base}\n\n{instructions.strip()}" if instructions.strip() else base


async def run_turn(args: argparse.Namespace, prompt: str, emitter: Emitter) -> int:
    started = time.monotonic()
    # A user's shell may have tracing switched on; this worker never phones home.
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"

    from deepagents import create_deep_agent
    from deepagents.backends.local_shell import LocalShellBackend
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    workdir = Path(args.workdir).resolve()
    model = load_factory(args.model_factory)(args.model)
    # Captured before the pop below: a model-rejected retry needs both to ask the hub what its
    # chain actually allows, and to rebuild the model against the fallback slug. Never written
    # back to the environment except for that one rebuild, immediately followed by another pop.
    deepagents_base_url = os.environ.get(BASE_URL_ENV, "").strip()
    deepagents_api_key = os.environ.get(API_KEY_ENV, "").strip()
    # The funding token is the MODEL's, not the shell's: what the agent executes must not see it.
    os.environ.pop(API_KEY_ENV, None)

    instructions = "\n\n".join(
        part.strip()
        for part in (
            Path(args.system_prompt_file).read_text(encoding="utf-8") if args.system_prompt_file else "",
            args.system_prompt or "",
        )
        if part.strip()
    )
    agents_json = _json_arg(args.agents_json) if args.agents_json else {}
    subagents = subagents_from_agents_json(agents_json)
    skills = [str(Path(p)) for p in args.skills_dir if Path(p).is_dir()]
    memory = [str(Path(p)) for p in args.memory_file if Path(p).is_file()]

    tools: list[Any] = []
    mcp_names: list[str] = []
    if args.mcp_config:
        tools, mcp_names = await mcp_tools(mcp_connections(_json_arg(args.mcp_config)))

    # inherit_env: the spawn env (incl. the FLOWPAD_CLI_RUN_ID stamp the cancel sweep looks for)
    # reaches what the agent executes; commands run in their own session, so the stamp is the
    # only thing tying them back to this turn.
    from flow_sdk.builtin.agentic_process.cli_drivers.deepagents.bans import banned_backend  # noqa: PLC0415

    backend = banned_backend(
        LocalShellBackend,
        json.loads(args.disallowed_tools) if args.disallowed_tools else [],
        root_dir=str(workdir),
        virtual_mode=False,
        inherit_env=True,
    )
    checkpoint_db = Path(args.checkpoint_db)
    resumed = checkpoint_db.is_file()
    checkpoint_db.parent.mkdir(parents=True, exist_ok=True)

    async with AsyncSqliteSaver.from_conn_string(str(checkpoint_db)) as saver:
        current_model = args.model
        current_llm = model
        # One retry, only for the one failure a fallback can fix: the endpoint's chain (not the
        # leaf row a spawn resolves against) rejected THIS model. Anything else — auth, a real
        # network failure, an empty completion — reports exactly as it always did.
        tried_fallback = False
        while True:
            agent = create_deep_agent(
                current_llm,
                tools=tools or None,
                system_prompt=system_prompt_for(workdir, instructions),
                subagents=subagents or None,
                skills=skills or None,
                memory=memory or None,
                backend=backend,
                checkpointer=saver,
            )
            emitter.emit(
                "init",
                model=current_model,
                cwd=str(workdir),
                resumed=resumed,
                tools=[getattr(t, "name", str(t)) for t in tools],
                subagents=[s["name"] for s in subagents],
                skills=skills,
                mcp_servers=mcp_names,
                runner_version=RUNNER_VERSION,
                deepagents_version=deepagents_version(),
            )
            emitter.emit("user", text=prompt)

            translator = TurnTranslator(emitter, current_model)
            config = {"configurable": {"thread_id": args.session_id}}
            is_error = False
            rejection: Exception | None = None
            try:
                async for namespace, mode, data in agent.astream(
                    {"messages": [{"role": "user", "content": prompt}]},
                    config,
                    stream_mode=["updates", "tasks"],
                    subgraphs=True,
                ):
                    if mode == "tasks":
                        translator.feed_task(data)
                    else:
                        translator.feed(namespace, data)
            except Exception as exc:  # noqa: BLE001 — ANY failure must still end the turn with a ``result``
                is_error = True
                rejection = exc
                emitter.emit("error", message=f"{type(exc).__name__}: {exc}", kind=_error_kind(exc))
            if not is_error and translator.num_turns and not translator.answered:
                # Checked on the SHAPE, not a finish_reason whitelist: an empty completion has been
                # seen arriving with ``finish_reason=stop``.
                is_error = True
                emitter.emit(
                    "error",
                    message=(
                        "The model's last message neither called a tool nor answered "
                        f"(finish_reason={translator.finish_reason!r}): the turn was cut short upstream."
                    ),
                    kind="incomplete",
                )

            if tried_fallback or rejection is None or not _model_rejected(rejection):
                break
            fallback = await _fallback_model(current_model, deepagents_base_url, deepagents_api_key, emitter)
            if not fallback:
                break
            tried_fallback = True
            current_model = fallback
            os.environ[API_KEY_ENV] = deepagents_api_key
            try:
                current_llm = load_factory(args.model_factory)(fallback)
            finally:
                os.environ.pop(API_KEY_ENV, None)

    emitter.emit(
        "result",
        subtype="error" if is_error else "success",
        is_error=is_error,
        num_turns=translator.num_turns,
        duration_ms=int((time.monotonic() - started) * 1000),
        usage=translator.totals,
    )
    return 1 if is_error else 0


#: The hub gateway's own wording when a model is rejected by an endpoint's
#: (or one of its ancestors') ``models_allow``/``models_deny`` — never a code, so this is the
#: only thing a caller can match on. See ``_fallback_model``.
_MODEL_NOT_ALLOWED_MARKER = "not allowed by endpoint"


def _model_rejected(exc: Exception) -> bool:
    return _MODEL_NOT_ALLOWED_MARKER in str(exc)


def _chain_url(invoke_base_url: str) -> str | None:
    """``{hub}/api/v1/graph/llm_endpoint/<id>/invoke/v1`` (``FLOWPAD_DEEPAGENTS_BASE_URL``) →
    ``{hub}/api/v1/graph/llm_endpoint/<id>/chain``, or ``None`` for a non-hub base URL (a raw
    OpenRouter key has no chain to ask about — the rejection there is a real "unknown model",
    not a budget restriction)."""
    import re

    m = re.match(r"^(https?://[^/]+/api/v1/graph/llm_endpoint/[0-9a-fA-F-]+)/invoke/v1/?$", invoke_base_url.strip())
    return f"{m.group(1)}/chain" if m else None


def _hop_allows(model: str, hop: dict) -> bool:
    """Whether *hop*'s OWN ``models_allow`` lets *model* through — an empty list means this
    ONE hop imposes no restriction (not "nothing is allowed"), so it passes everything."""
    import fnmatch

    filters = hop.get("effective_filters") if isinstance(hop, dict) else None
    allow = filters.get("models_allow") if isinstance(filters, dict) else None
    if not isinstance(allow, list) or not allow:
        return True
    return any(isinstance(p, str) and fnmatch.fnmatch(model, p) for p in allow)


def _chain_allowed_literal(hops: list, rejected_model: str) -> str | None:
    """A model literal every hop in the chain actually allows, or ``None``.

    A call is paid for by EVERY hop from the leaf to the root, and each may narrow it
    independently (a team pool, then the org root it draws from) — the invoke a spawn makes
    fails the moment ANY one hop refuses the model, so "allowed" means allowed by all of them,
    not just the one nearest the leaf. Candidates come from every hop's own ``models_allow``
    (a parent is where a restriction usually lives; the leaf's own row is often unrestricted
    and would otherwise look like permission to use anything) — a glob (``anthropic/claude-*``)
    names a family, not a callable slug, so only literal entries are candidates at all.
    """
    candidates: list[str] = []
    seen: set[str] = set()
    for hop in hops:
        filters = hop.get("effective_filters") if isinstance(hop, dict) else None
        allow = filters.get("models_allow") if isinstance(filters, dict) else None
        for m in allow or []:
            if isinstance(m, str) and "*" not in m and m not in seen:
                seen.add(m)
                candidates.append(m)
    return next((m for m in candidates if m != rejected_model and all(_hop_allows(m, hop) for hop in hops)), None)


async def _fallback_model(rejected_model: str, base_url: str, api_key: str, emitter: Emitter) -> str | None:
    """A model the endpoint's CHAIN actually allows, or ``None`` when there is nothing to try.

    ``base_url``'s own row can show no restriction at all (``filters.models_allow: []``) while
    still drawing from a parent pool (a team, an org) that has one — the hub enforces the whole
    chain at invoke time, but a spawn only ever fetches the leaf row, so the tier default can
    name a model that was never going to work and nothing local could have caught. The hub's
    ``chain`` action is the one place that names every hop the call actually travels — this
    asks it directly with the same bearer a spawn already uses to invoke, rather than
    re-deriving something only the hub actually knows.

    Best-effort: any failure (network, shape, no hub, no literal entry to fall back to) returns
    ``None`` and the caller reports the original rejection — this is a second chance, not a
    dependency the turn should die on. Every ``None`` exit is explained through *emitter* first
    (non-terminal, ``kind="chain"``) — silent here just relocates the same mystery from "the
    model was rejected" to "and the retry did nothing, for a reason nobody can see".
    """

    def give_up(reason: str) -> None:
        emitter.emit("error", message=f"could not fall back off a rejected model: {reason}", kind="chain")

    url = _chain_url(base_url)
    if not url:
        give_up(f"{base_url!r} is not a hub endpoint invoke URL — nothing to ask for a chain")
        return None
    if not api_key:
        give_up("no API key available to ask the hub's chain action")
        return None
    try:
        import httpx

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
        resp.raise_for_status()
        body = resp.json()
    except Exception as exc:  # noqa: BLE001 — best-effort; see docstring
        give_up(f"GET {url} failed: {type(exc).__name__}: {exc}")
        return None
    data = body.get("data") if isinstance(body, dict) and "data" in body else body
    hops = data.get("hops") if isinstance(data, dict) else None
    if not isinstance(hops, list) or not hops:
        give_up(f"chain response carried no hops to check (body={data!r})")
        return None
    literal = _chain_allowed_literal(hops, rejected_model)
    if not literal:
        give_up(f"no model every hop in the chain allows (hops={hops!r})")
        return None
    return literal


def _error_kind(exc: Exception) -> str:
    name = type(exc).__name__.lower()
    if "auth" in name or "permission" in name:
        return "auth"
    # The gateway refused the REQUEST (an unknown model slug, a bad parameter, a quota): that is
    # a fact about the model configuration, not a bug in this worker.
    if any(marker in name for marker in ("notfound", "badrequest", "invalidrequest", "ratelimit", "unprocessable")):
        return "model"
    return "internal"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="deepagents-runner", description=__doc__.splitlines()[0])
    parser.add_argument("--version", action="store_true")
    parser.add_argument("--session-id")
    parser.add_argument("--workdir")
    parser.add_argument("--model")
    parser.add_argument("--checkpoint-db")
    parser.add_argument("--system-prompt-file")
    parser.add_argument("--system-prompt")
    parser.add_argument("--agents-json", help="Claude-shaped --agents JSON: inline or a file path")
    parser.add_argument("--mcp-config", help="an mcpServers JSON body: inline or a file path")
    parser.add_argument("--skills-dir", action="append", default=[])
    parser.add_argument("--memory-file", action="append", default=[])
    parser.add_argument("--permission-mode", default="bypassPermissions")
    parser.add_argument("--disallowed-tools", help="Claude-shaped deny rules, a JSON list: Write, Bash(rm -rf:*)")
    parser.add_argument("--model-factory", default=DEFAULT_MODEL_FACTORY)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.version:
        engine = deepagents_version()
        if engine is None:
            print("deepagents is not installed", file=sys.stderr)  # noqa: T201 — CLI output
            return 1
        print(f"deepagents {engine} (flowpad runner {RUNNER_VERSION})")  # noqa: T201 — CLI output
        return 0

    missing = [flag for flag in ("session_id", "workdir", "model", "checkpoint_db") if not getattr(args, flag)]
    if missing:
        print(f"missing required arguments: {', '.join('--' + m.replace('_', '-') for m in missing)}", file=sys.stderr)  # noqa: T201 — CLI output
        return 2
    emitter = Emitter(args.session_id)
    if args.permission_mode not in SUPPORTED_PERMISSION_MODES:
        emitter.emit(
            "error",
            kind="internal",
            message=f"permission mode {args.permission_mode!r} is not supported by the deepagents worker "
            f"(supported: {', '.join(sorted(SUPPORTED_PERMISSION_MODES))})",
        )
        emitter.emit("result", subtype="error", is_error=True, num_turns=0, duration_ms=0, usage={})
        return 1
    prompt = sys.stdin.read().strip()
    if not prompt:
        emitter.emit("error", kind="internal", message="empty prompt on stdin")
        emitter.emit("result", subtype="error", is_error=True, num_turns=0, duration_ms=0, usage={})
        return 1
    return asyncio.run(run_turn(args, prompt, emitter))


if __name__ == "__main__":
    sys.exit(main())
