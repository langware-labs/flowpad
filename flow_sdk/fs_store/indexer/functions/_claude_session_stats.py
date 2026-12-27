"""Batch JSONL stats PropertyRecord helpers for ClaudeSessionRecord.

All aggregated JSONL stats (message counts, token usage, tools, etc.) are backed
by a single ``_parse_jsonl_stats()`` parse that caches its result in an
instance-level ``_session_batch_stats`` attribute.  Individual stat fields are
``_SessionStatsProp`` descriptors that each read one key from that shared cache.

Backward-compat fallback: when no JSONL path is available (e.g. in unit tests
that construct records directly with keyword arguments), ``_get_session_batch_stats()``
returns ``instance.to_dict()`` so that explicitly-set values are still visible
via the PropertyRecord accessor.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, Optional

from flow_sdk.assets.types.claude_titles import title_from_record
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.utils.serialization import TRANSCRIPT_BUFFER, loads_line

if TYPE_CHECKING:
    from flow_sdk.fs_store.fs_record import FSRecord


# ---------------------------------------------------------------------------
# Token-cost rates (USD per 1 million tokens) — January 2026 pricing
# ---------------------------------------------------------------------------
_CLAUDE_MODEL_RATES: dict[str, dict[str, float]] = {
    "claude-opus-4": {"input": 5.00, "output": 25.00},
    "claude-sonnet-4": {"input": 3.00, "output": 15.00},
    "claude-haiku-4": {"input": 1.00, "output": 5.00},
    "claude-3-5-sonnet": {"input": 3.00, "output": 15.00},
    "claude-3-opus": {"input": 15.00, "output": 75.00},
    "claude-3-haiku": {"input": 0.25, "output": 1.25},
}
_CLAUDE_DEFAULT_RATE: dict[str, float] = {"input": 3.00, "output": 15.00}


def _estimate_cost(
    input_tokens: int,
    output_tokens: int,
    cache_read: int,
    cache_creation: int,
    model: str | None,
) -> float:
    """Estimate session cost in USD from token counts and model name."""
    rates = _CLAUDE_DEFAULT_RATE
    for key, r in _CLAUDE_MODEL_RATES.items():
        if model and key in model:
            rates = r
            break
    ir = rates["input"] / 1_000_000
    out_r = rates["output"] / 1_000_000
    return (
        input_tokens * ir
        + output_tokens * out_r
        + cache_creation * ir * 1.25
        + cache_read * ir * 0.10
    )


# ---------------------------------------------------------------------------
# JSONL batch parser
# ---------------------------------------------------------------------------

def _user_text(raw: dict) -> Optional[str]:
    """What the user typed in a ``user`` record, or None (a tool result, a ``<command>`` wrapper)."""
    msg = raw.get("message") or {}
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, list):
        content = next((b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"), None)
    text = content.strip() if isinstance(content, str) else ""
    return text if text and not text.startswith("<") else None


def _parse_jsonl_stats(path: Path) -> dict:
    """Parse *path* as a Claude transcript JSONL and return aggregated stats dict.

    Reads the entire file once and returns a dict with all session metrics:
    counts, token usage, cost, tools, model, and envelope fields (cwd, slug, …).
    """
    session_id = path.stem
    cwd = ""
    version = ""
    git_branch = ""
    slug = ""
    model: str | None = None
    first_timestamp: str | None = None

    message_count = 0
    user_count = 0
    assistant_count = 0
    input_tokens = 0
    output_tokens = 0
    cache_read = 0
    cache_creation = 0
    duration_ms = 0
    tools: set[str] = set()
    has_plan = False
    last_stop_reason: str | None = None

    models_used_counts: dict[str, int] = {}
    last_user_message: str | None = None
    fts_lines: list[str] = []

    try:
        with open(path, "rb", TRANSCRIPT_BUFFER) as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    raw = loads_line(line)
                except json.JSONDecodeError:
                    continue
                if not first_timestamp and raw.get("timestamp"):
                    first_timestamp = raw["timestamp"]
                if raw.get("sessionId") and (not session_id or session_id == path.stem):
                    session_id = raw["sessionId"]
                if not cwd and raw.get("cwd"):
                    cwd = raw["cwd"]
                if not version and raw.get("version"):
                    version = raw["version"]
                if not git_branch and raw.get("gitBranch"):
                    git_branch = raw["gitBranch"]
                if not slug and raw.get("slug"):
                    slug = raw["slug"]

                entry_type = raw.get("type", "")

                if entry_type == "user":
                    message_count += 1
                    user_count += 1
                    if raw.get("planContent"):
                        has_plan = True
                    text = _user_text(raw)
                    if text:
                        last_user_message = text[:200]
                        fts_lines.append(f"user: {text}")

                elif entry_type == "assistant":
                    message_count += 1
                    assistant_count += 1
                    msg = raw.get("message") or {}
                    last_stop_reason = msg.get("stop_reason")
                    m = msg.get("model")
                    if m:
                        models_used_counts[m] = models_used_counts.get(m, 0) + 1
                    if not model and m:
                        model = m
                    usage = msg.get("usage") or {}
                    input_tokens += usage.get("input_tokens", 0)
                    output_tokens += usage.get("output_tokens", 0)
                    cache_read += usage.get("cache_read_input_tokens", 0)
                    cache_creation += usage.get("cache_creation_input_tokens", 0)
                    for block in msg.get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "tool_use":
                            tools.add(block.get("name", ""))
                        elif isinstance(block, dict) and block.get("type") == "text":
                            text = block.get("text", "").strip()
                            if text:
                                fts_lines.append(f"assistant: {text[:500]}")
                            break

                elif entry_type == "system" and raw.get("subtype") == "turn_duration":
                    duration_ms += raw.get("durationMs", 0)

    except OSError:
        pass

    # Prepend envelope fields to FTS content
    envelope_prefix: list[str] = []
    if slug:
        envelope_prefix.append(slug)
    if cwd:
        envelope_prefix.append(cwd)
    search_content: str | None = "\n".join(envelope_prefix + fts_lines) or None

    primary_model: str | None = (
        max(models_used_counts.items(), key=lambda x: x[1])[0]
        if models_used_counts
        else model
    )
    estimated_cost_usd = _estimate_cost(
        input_tokens, output_tokens, cache_read, cache_creation, primary_model
    )

    try:
        modified_at: str | None = datetime.fromtimestamp(path.stat().st_mtime).isoformat()
    except OSError:
        modified_at = None

    resolved_session_id = session_id or path.stem
    task_path: str | None = None
    tasks_dir = get_instance_settings().claude_tasks_dir / resolved_session_id
    if tasks_dir.exists() and any(tasks_dir.glob("*.json")):
        task_path = str(tasks_dir)

    return {
        "session_id": session_id,
        "cwd": cwd,
        "version": version,
        "git_branch": git_branch,
        "slug": slug,
        "model": model,
        "message_count": message_count,
        "user_message_count": user_count,
        "assistant_message_count": assistant_count,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_creation,
        "duration_ms": duration_ms,
        "tools_used": sorted(tools),
        "has_plan": has_plan,
        "last_stop_reason": last_stop_reason,
        "last_user_message": last_user_message,
        "modified_at": modified_at,
        "task_path": task_path,
        "estimated_cost_usd": estimated_cost_usd,
        "models_used": sorted(models_used_counts.keys()),
        "primary_model": primary_model,
        "created_at": first_timestamp,
        "search_content": search_content,
    }


# ---------------------------------------------------------------------------
# What the chat list shows of a transcript
# ---------------------------------------------------------------------------

_MARK_BYTES = 4096


def _mark(fh: BinaryIO, offset: int) -> str:
    """Digest of the bytes just before *offset*: unchanged means the file only grew since."""
    start = max(0, offset - _MARK_BYTES)
    fh.seek(start)
    return hashlib.sha256(fh.read(offset - start)).hexdigest()


def _fold_chat_line(stats: dict, line: bytes, stem: str) -> None:
    """Add one transcript line to *stats*. Every field is the first, the last or a count of the lines."""
    line, complete = line.strip(), line.endswith(b"\n")
    if not line:
        return
    try:
        raw = loads_line(line)
    except json.JSONDecodeError:
        return
    if raw.get("timestamp"):
        stats["last_timestamp"] = raw["timestamp"]
    found = title_from_record(raw) if complete else None
    # A title the user set beats an automatic one; the last of each wins.
    if found is not None and (found[1] or not stats["title_explicit"]):
        stats["title"], stats["title_explicit"] = found
    if raw.get("sessionId") and stats["session_id"] == stem:
        stats["session_id"] = raw["sessionId"]
    for field, key in (("cwd", "cwd"), ("git_branch", "gitBranch"), ("slug", "slug")):
        if not stats[field] and raw.get(key):
            stats[field] = raw[key]
    if raw.get("type") in ("user", "assistant"):
        stats["message_count"] += 1
        text = _user_text(raw) if raw["type"] == "user" else None
        if text:
            stats["last_user_message"] = text[:200]


def read_chat_stats(path: Path, resume: Optional[dict] = None) -> dict:
    """The few fields the chat list shows, plus ``resume``: pass it back to read only what was appended.

    A running session's transcript (up to ~200 MB) grows between any two lists, and reading it whole each
    time was most of the list's latency. A file that was rewritten or cut short is read from the start.
    """
    stats = {"session_id": path.stem, "cwd": "", "slug": "", "git_branch": "", "title": None,
             "title_explicit": False, "message_count": 0, "last_user_message": None, "last_timestamp": None}
    offset = 0
    with open(path, "rb", TRANSCRIPT_BUFFER) as fh:
        if resume and _mark(fh, resume["offset"]) == resume["mark"]:
            stats, offset = dict(resume["stats"]), resume["offset"]
        fh.seek(offset)
        unfinished = b""
        for line in fh:
            if not line.endswith(b"\n"):
                unfinished = line  # shown now, and read again once it is whole
                break
            _fold_chat_line(stats, line, path.stem)
            offset += len(line)
        resume = {"offset": offset, "mark": _mark(fh, offset), "stats": dict(stats)}
    _fold_chat_line(stats, unfinished, path.stem)
    return {**stats, "resume": resume}


# ---------------------------------------------------------------------------
# Instance-level batch stats cache
# ---------------------------------------------------------------------------

def _get_session_batch_stats(instance: "FSRecord") -> dict:
    """Return cached stats dict for *instance*, parsing JSONL on first call.

    On a cache miss the JSONL transcript at ``jsonl_path`` / ``source_file`` is
    parsed once and all aggregated stats are stored in ``instance._session_batch_stats``.

    Fallback: when no valid JSONL path is found, ``instance.to_dict()`` is
    returned so that records created with explicit constructor kwargs (common in
    unit tests) still work transparently.
    """
    cache = getattr(instance, "_session_batch_stats", None)
    if cache is not None:
        return cache

    path_str: str = (
        getattr(instance, "jsonl_path", None)
        or getattr(instance, "_source_file", None)
        or ""
    )
    p = Path(path_str) if path_str else None
    if p and p.is_file() and p.suffix == ".jsonl":
        stats = _parse_jsonl_stats(p)
    else:
        # No JSONL available — use raw instance __dict__ so constructor kwargs work
        # (avoids to_dict() which would trigger property descriptors → recursion)
        stats = {k: v for k, v in object.__getattribute__(instance, "__dict__").items()
                 if not k.startswith("_")}

    object.__setattr__(instance, "_session_batch_stats", stats)
    return stats
