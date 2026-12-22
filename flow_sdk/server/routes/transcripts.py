"""Generic transcript route.

``GET /api/v1/transcripts/{worker_type}?path=<absolute_path>``

Loads a worker JSONL transcript via :class:`AgentTranscriptFile` (worker-agnostic
parser) and returns the typed entries plus the extracted session header.
The UI's ``GenericTranscriptViewer`` consumes the response — both claude
and codex paths flow through the same shape.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from pathlib import Path

from fastapi import APIRouter, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from flow_sdk.flowpad_types.vendors import VENDOR_KEYS
from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse
from flow_sdk.transcript_analyzer.assembly import assemble_tree
from flow_sdk.transcript_analyzer.entries import AgentSpawnEntry, MetaEntry
from flow_sdk.transcript_analyzer.resolver import (
    SESSION_TYPE_BY_WORKER,
    TranscriptNotFoundError,
    resolve_session_jsonl,
)
from flow_sdk.transcript_analyzer.transcript import AgentTranscriptFile

logger = logging.getLogger(__name__)


async def _is_received(worker_type: str, session_id: str) -> bool:
    """True when this session arrived via a shared message and never ran here —
    so the UI must not offer resume.

    Reads the entity's own ``received`` flag, stamped at install from the type's
    declared ``receive_row_overrides``. Previously this compared the resolved
    path against a dedicated received-transcripts store; that store is gone now
    that a received transcript is an ordinary installed asset living wherever the
    user chose to install it, so there is no path to compare against."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    entity_type = SESSION_TYPE_BY_WORKER.get(worker_type)
    if not entity_type:
        return False
    cls = SchemaRegistry.get_entity_cls(entity_type)
    if cls is None:
        return False
    try:
        ent = await cls.get_one({"id": session_id})
    except Exception:  # a lookup failure must not fail the transcript read
        logger.debug("transcripts: received lookup failed for %s", session_id, exc_info=True)
        return False
    return bool(getattr(ent, "received", False)) if ent is not None else False


router = APIRouter()


_SUPPORTED_WORKERS: frozenset[str] = VENDOR_KEYS | {"workflow"}


def _error(status_code: int, code: str, message: str) -> JSONResponse:
    """Non-2xx ``ApiFailResponse`` envelope; ``data.error_code`` is the machine code."""
    body = ApiFailResponse(status_code=status_code, message=message, data={"error_code": code})
    return JSONResponse(status_code=status_code, content=body.model_dump())


def _assemble_subagents(transcript: AgentTranscriptFile) -> None:
    """Best-effort: nest spawned sub-agents under their AgentSpawnEntry.

    Static-doc step — stitches each sub-agent's separate transcript onto the
    spawn's ``children`` so the serialized doc carries the whole nested run. A
    sub-agent parse hiccup must never fail the main transcript response, so this
    is swallowed (the doc just renders without nesting).
    """
    try:
        assemble_tree(transcript)
    except Exception:  # noqa: BLE001 — nesting is additive; never 500 over it
        logger.exception("transcripts: sub-agent assembly failed for %s", transcript.path)


def _stamp_workflow_child_paths(transcript: AgentTranscriptFile, journal: Path) -> None:
    """Workflow runs only: stamp each AgentSpawnEntry with the absolute path to
    its spawned agent's own transcript, so the UI can drill into the child.

    The journal lives at ``…/<sid>/workflows/wf_<runId>.json``; a spawned agent's
    transcript is ``…/<sid>/subagents/workflows/<runId>/agent-<agentId>.jsonl``
    (agentId == the spawn's ``tool_use_id``). Stamped only when the child exists,
    so the affordance appears only when openable. Additive + best-effort — a
    failure must never fail the main response.
    """
    if transcript.worker_type != "workflow":
        return
    try:
        run_id = transcript.session_id or journal.stem
        child_dir = journal.parent.parent / "subagents" / "workflows" / run_id
        for e in transcript.entries:
            if isinstance(e, AgentSpawnEntry) and e.tool_use_id:
                child = child_dir / f"agent-{e.tool_use_id}.jsonl"
                if child.exists():
                    e.child_transcript_path = str(child)
    except Exception:  # noqa: BLE001 — drill-in is additive; never 500 over it
        logger.exception("transcripts: workflow child-path stamp failed for %s", journal)


def _assembled_entries(transcript: AgentTranscriptFile, path: Path) -> list[dict]:
    """The response's ``entries``, with sub-agents nested. Reads files and grows with the session: run it in a thread."""
    _assemble_subagents(transcript)
    _stamp_workflow_child_paths(transcript, path)
    return [entry.to_dict() for entry in transcript.entries]


def _to_json(content: dict) -> bytes:
    """``content`` in the bytes ``JSONResponse`` writes."""
    text = json.dumps(content, ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=jsonable_encoder)
    return text.encode("utf-8")


def _encode_entry(entry: dict) -> bytes:
    """One entry, already plain JSON values, without FastAPI's Python walk over every value."""
    encoded = _to_json(entry)
    if b'"_sa' in encoded:  # the walk drops ``_sa*`` keys: keep the response the same
        encoded = _to_json(jsonable_encoder(entry))
    return encoded


def _encode_transcript(result: ApiSuccessResponse) -> bytes:
    """The response body FastAPI would build from ``result``, encoded one entry at a time.

    FastAPI walks the whole payload twice in Python, then encodes it in one C call that
    holds the GIL throughout. Entry by entry, the event loop gets its turn in between.
    ``entries`` is the last field of the envelope, so the last ``[]`` is its place.
    """
    envelope = result.model_copy(update={"data": {**result.data, "entries": []}})
    head, _, tail = _to_json(envelope.model_dump()).rpartition(b"[]")
    return b"".join((head, b"[", b",".join([_encode_entry(e) for e in result.data["entries"]]), b"]", tail))


async def _transcript_response(result: ApiSuccessResponse | JSONResponse) -> Response:
    """``result`` as the HTTP response, encoded off the event loop; an error response passes through."""
    response = result
    if isinstance(result, ApiSuccessResponse):
        body = await asyncio.to_thread(_encode_transcript, result)
        response = Response(content=body, media_type="application/json")
    return response


def _build_header(transcript: AgentTranscriptFile) -> dict:
    """Pull session_meta-style fields onto the response header.

    Mirrors the scan that :meth:`AgentTranscriptFile.to_string` does so the UI
    can render a stable header strip (cwd, git, cli_version, originator,
    model_provider) without reaching into MetaEntry payloads.
    """
    out: dict = {}
    for entry in transcript.entries[:5]:
        if isinstance(entry, MetaEntry) and entry.meta_kind == "session_meta":
            payload = entry.payload or {}
            for key in ("cwd", "cli_version", "originator", "model_provider"):
                v = payload.get(key)
                if v:
                    out[key] = v
            git = payload.get("git")
            if isinstance(git, dict):
                out["git"] = {k: git.get(k) for k in ("branch", "commit_hash", "repository_url") if git.get(k)}
            break
    return out


async def _header_with_name(worker_type: str, transcript: AgentTranscriptFile) -> dict:
    """``_build_header`` plus a generic worker-session display ``name`` (the same
    title the ``history_entry`` list shows), so the transcript tab can label
    itself for any worker (claude/codex/copilot). Best-effort: a name-resolve
    failure never blocks the transcript response."""
    header = _build_header(transcript)
    try:
        from flow_sdk.builtin.worker_history import get_worker_session_name

        name = await get_worker_session_name(worker_type, transcript.session_id, jsonl_path=transcript.path)
        if name:
            header["name"] = name
    except Exception:  # noqa: BLE001
        logger.exception("transcripts: session name resolve failed for %s", transcript.session_id)
    return header


async def _post_agent_trace_feed_entry(trace_entity) -> str | None:
    """Best-effort Home Feed entry for a completed session analysis."""
    try:
        from flow_sdk.builtin.feed_entry import FeedEntry, FeedStatus
        from flow_sdk.server.routes.bootstrap import get_or_create_local_user

        user = await get_or_create_local_user()
        feed = FeedEntry(
            feed_status=FeedStatus.NEW.value,
            data={"type_id": str(trace_entity.typeid)},
        )
        feed = await feed.save(user.typeid)
        return feed.id
    except Exception:
        logger.exception("transcripts: failed to post AgentTrace feed entry")
        return None


async def get_transcript(worker_type: str, path: str = ""):
    """Return parsed entries for a transcript JSONL.

    Query params:
        path: absolute filesystem path to the JSONL.

    Response:
        ApiSuccessResponse envelope: data = { worker_type, session_id, path, received, header, entries }
    """
    if worker_type not in _SUPPORTED_WORKERS:
        return _error(400, "INVALID_ARG", f"Unsupported worker_type: {worker_type!r}")
    if not path:
        return _error(400, "INVALID_ARG", "Missing required query param: path")

    p = Path(path)
    if not p.is_absolute():
        return _error(400, "INVALID_ARG", f"Path must be absolute: {path!r}")
    if not p.exists():
        return _error(404, "NOT_FOUND", f"Transcript not found: {path!r}")

    try:
        transcript = await asyncio.to_thread(AgentTranscriptFile, worker_type, p)
    except Exception as exc:  # noqa: BLE001 — surface the parser failure verbatim
        logger.exception("transcripts: parse failed for %s", path)
        return _error(500, "PARSE_FAILED", str(exc))

    entries = await asyncio.to_thread(_assembled_entries, transcript, p)
    return ApiSuccessResponse(data={
        "worker_type": worker_type,
        "session_id": transcript.session_id,
        "path": str(transcript.path),
        "received": await _is_received(worker_type, transcript.session_id),
        "header": await _header_with_name(worker_type, transcript),
        "entries": entries,
    })


@router.get("/api/v1/transcripts/{worker_type}", name="get_transcript", description=inspect.getdoc(get_transcript))
async def _get_transcript_route(worker_type: str, path: str = "") -> Response:
    return await _transcript_response(await get_transcript(worker_type, path))


@router.get("/api/v1/workers/{worker_type}/{session_id}/trace-skeleton")
async def get_trace_skeleton(worker_type: str, session_id: str):
    """Deterministic AgentTrace skeleton for a session (lanes/segments/markers).

    Server-side twin of ``python -m flow_sdk.transcript_analyzer.synthesizers.
    agent_trace`` so the agent-trace skill works from any workdir (no repo
    venv needed). Synthesis runs in a thread — team sessions parse 80+ files.
    """
    import asyncio

    from flow_sdk.transcript_analyzer.synthesizers.agent_trace import synthesize_agent_trace

    if worker_type not in _SUPPORTED_WORKERS:
        return _error(400, "INVALID_ARG", f"Unsupported worker_type: {worker_type!r}")
    try:
        skeleton = await asyncio.to_thread(synthesize_agent_trace, session_id, worker_type)
    except TranscriptNotFoundError as exc:
        return _error(404, "NOT_FOUND", str(exc))
    except ValueError as exc:
        return _error(400, "INVALID_ARG", str(exc))
    return ApiSuccessResponse(data={"skeleton": skeleton})


@router.post("/api/v1/workers/{worker_type}/{session_id}/agent-trace")
async def create_agent_trace(worker_type: str, session_id: str, request: Request):
    """Create an AgentTrace record for a session from skill annotations.

    Body: ``{"annotations": {...}}`` (the agent-trace skill's judgment layer —
    goals/divergences/issues/verdict). The server re-synthesizes the skeleton,
    merges, and creates a NEW AgentTrace entity every call (analyses are
    history, never overwritten); names are ``trace-<sid8>-<utc compact>``.
    """
    import asyncio
    from datetime import datetime, timezone

    from flow_sdk.builtin.agent_trace import AgentTrace
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.transcript_analyzer.synthesizers.agent_trace import (
        merge_annotations,
        synthesize_agent_trace,
    )

    if worker_type not in _SUPPORTED_WORKERS:
        return _error(400, "INVALID_ARG", f"Unsupported worker_type: {worker_type!r}")
    try:
        body = await request.json()
    except Exception:
        body = {}
    annotations = (body or {}).get("annotations") or {}
    if not isinstance(annotations, dict):
        return _error(400, "INVALID_ARG", "annotations must be an object")

    try:
        skeleton = await asyncio.to_thread(synthesize_agent_trace, session_id, worker_type)
    except TranscriptNotFoundError as exc:
        return _error(404, "NOT_FOUND", str(exc))
    except ValueError as exc:
        return _error(400, "INVALID_ARG", str(exc))

    trace = merge_annotations(skeleton, annotations)
    try:
        analyzed_process = await AgenticProcess.get_by_session_id(session_id)
    except Exception:
        logger.exception("transcripts: failed to resolve analyzed process for %s", session_id)
        analyzed_process = None
    if analyzed_process:
        trace["analyzed_process_id"] = analyzed_process.id
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    trace["name"] = f"trace-{session_id[:8]}-{stamp}"
    entity = AgentTrace.from_trace(trace)
    await entity.save()
    feed_entry_id = await _post_agent_trace_feed_entry(entity)
    return ApiSuccessResponse(data={
        "id": entity.id,
        "asset_ref": entity.asset_ref,
        "summary": trace["summary"],
        "feed_entry_id": feed_entry_id,
    })


async def get_worker_session_transcript(worker_type: str, session_id: str):
    """Return parsed entries for a worker's session, resolved by session id.

    Server resolves the on-disk JSONL path via ``resolve_session_jsonl``
    (Claude: globs ``~/.claude/projects/*/<sid>.jsonl``; Codex: globs
    ``~/.codex/sessions/**/rollout-*-<sid>.jsonl``; Copilot:
    ``~/.copilot/session-state/<sid>/events.jsonl``). Callers never need to
    know the encoded directory layout — pass ``(worker_type, session_id)``
    and get the transcript.

    Response shape matches ``GET /api/v1/transcripts/{worker_type}?path=``.
    """
    if worker_type not in _SUPPORTED_WORKERS:
        return _error(400, "INVALID_ARG", f"Unsupported worker_type: {worker_type!r}")
    if not session_id:
        return _error(400, "INVALID_ARG", "Missing session_id")
    try:
        path = resolve_session_jsonl(worker_type, session_id)
    except TranscriptNotFoundError as exc:
        return _error(404, "NOT_FOUND", str(exc))
    except ValueError as exc:
        return _error(400, "INVALID_ARG", str(exc))

    try:
        transcript = await asyncio.to_thread(AgentTranscriptFile, worker_type, path)
    except Exception as exc:  # noqa: BLE001
        logger.exception("transcripts: parse failed for %s", path)
        return _error(500, "PARSE_FAILED", str(exc))

    entries = await asyncio.to_thread(_assembled_entries, transcript, path)
    return ApiSuccessResponse(data={
        "worker_type": worker_type,
        "session_id": transcript.session_id,
        "path": str(transcript.path),
        "received": await _is_received(worker_type, transcript.session_id),
        "header": await _header_with_name(worker_type, transcript),
        "entries": entries,
    })


@router.get(
    "/api/v1/workers/{worker_type}/{session_id}/transcript",
    name="get_worker_session_transcript",
    description=inspect.getdoc(get_worker_session_transcript),
)
async def _get_worker_session_transcript_route(worker_type: str, session_id: str) -> Response:
    return await _transcript_response(await get_worker_session_transcript(worker_type, session_id))
