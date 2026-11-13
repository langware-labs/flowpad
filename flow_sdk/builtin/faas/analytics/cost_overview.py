"""Cost analytics — token usage and cost aggregation by time windows.

Pure aggregation over session dicts. Sources its sessions from the indexer
(``load_recent_sessions_for_cost``), which keeps each transcript's stats in a
per-file cache (``cost_stats_cache.sqlite`` beside the worker-history cache)
validated by ``(mtime_ns, size)`` — an unchanged transcript is never re-parsed.
Relocated from the deleted ``system_profile/_collectors/cost_collector.py``.
"""

from collections import defaultdict
from datetime import datetime, timedelta

from flow_sdk.builtin.faas.analytics._pricing import (
    CACHE_READ_MULTIPLIER,
    CACHE_WRITE_MULTIPLIER,
    get_model_pricing,
)

# Bump when the cached payload's shape or meaning changes; an older row misses.
_PAYLOAD_VERSION = 1

# Exactly the session fields the aggregation in this module reads.
_COST_FIELDS = (
    "id",
    "name",
    "cwd",
    "created_at",
    "modified_at",
    "primary_model",
    "message_count",
    "tool_uses",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
)


def load_recent_sessions_for_cost(limit: int = 100) -> list[dict]:
    """Load the most-recent ``limit`` Claude sessions (with full stats).

    ``discover_claude_session_paths_iter`` yields in directory order, so we
    stat every path and sort by mtime DESC *before* applying ``limit`` — the
    cost overview needs the actually-recent N sessions, not an arbitrary
    alphabetical slice (matches the legacy ``get_recent_sessions`` ordering).

    Each session's stats are served from the per-file cache while the file's
    ``(mtime_ns, size)`` is unchanged; only new or changed transcripts are
    parsed, and all misses are written back in one batch.

    Returns session dicts carrying the fields the aggregation below reads,
    normalized to its names (``cache_read_tokens`` / ``cache_creation_tokens`` /
    ``tool_uses``), which differ from the indexer record's stat field names.
    """
    from flow_sdk.assets.types.claude_sessions import extract_claude_session_from_path
    from flow_sdk.fs_store.indexer.functions import claude_sessions as _cs

    by_mtime = []
    for path in _cs.discover_claude_session_paths_iter():
        try:
            st = path.stat()
        except OSError:
            continue
        by_mtime.append((path, st.st_mtime_ns, st.st_size))
    by_mtime.sort(key=lambda t: t[1], reverse=True)
    if limit and limit > 0:
        by_mtime = by_mtime[:limit]

    cache = _open_cost_cache()
    cached = cache.get_many([(str(p), mns, sz) for p, mns, sz in by_mtime]) if cache is not None else {}

    sessions: list[dict] = []
    misses: list[tuple[str, int, int, str, dict]] = []
    for path, mtime_ns, size in by_mtime:
        payload = cached.get(str(path))
        if payload is None or payload.get("v") != _PAYLOAD_VERSION:
            try:
                # Stats only: the searchable content is a second full parse the
                # aggregation never reads.
                rec = extract_claude_session_from_path(path, include_content=False)
                _cs.ensure_claude_session_stats(rec)
            except Exception:
                continue
            d = _normalize_session(rec.to_dict())
            payload = {"v": _PAYLOAD_VERSION, **{k: d.get(k) for k in _COST_FIELDS}}
            misses.append((str(path), mtime_ns, size, "claude", payload))
        sessions.append({k: v for k, v in payload.items() if k != "v"} | {"content": ""})

    if cache is not None and misses:
        try:
            cache.put_many(misses)
        except Exception:  # noqa: BLE001 — cache is best-effort
            pass
    return sessions


def _open_cost_cache():
    """Instance-scoped stats cache for the cost loader, or None when unavailable.

    A separate db from the worker-history cache: both key rows by ``path`` alone,
    so sharing a file would let each evict the other's payloads. Settings come
    from the same module the discovery reads, so the cache belongs to whichever
    instance the sessions were found under. Never raises.
    """
    try:
        from flow_sdk.builtin.worker_history_cache import WorkerSessionStatsCache  # noqa: PLC0415
        from flow_sdk.fs_store.indexer.functions import claude_sessions as _cs  # noqa: PLC0415

        wh_path = _cs.get_instance_settings().worker_history_cache_path
        return WorkerSessionStatsCache(wh_path.with_name("cost_stats_cache.sqlite"))
    except Exception:  # noqa: BLE001 — no cache, just parse
        return None


def _normalize_session(d: dict) -> dict:
    """Map indexer stat field names → the names the cost aggregation reads."""
    if "cache_read_tokens" not in d and "cache_read_input_tokens" in d:
        d["cache_read_tokens"] = d.get("cache_read_input_tokens")
    if "cache_creation_tokens" not in d and "cache_creation_input_tokens" in d:
        d["cache_creation_tokens"] = d.get("cache_creation_input_tokens")
    if "tool_uses" not in d:
        tu = d.get("tools_used")
        d["tool_uses"] = len(tu) if isinstance(tu, list) else (tu or 0)
    return d


# ─────────────────────────────────────────────────────────────────
# Time Window Key Formatters
# ─────────────────────────────────────────────────────────────────


def format_window_key(timestamp: str | None, window_type: str) -> str | None:
    """Format a timestamp into a time window key.

    Args:
        timestamp: ISO format timestamp string
        window_type: One of 'hourly', 'daily', 'weekly', 'monthly'

    Returns:
        Formatted window key string or None if invalid timestamp
    """
    if not timestamp:
        return None

    try:
        dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None

    if window_type == "hourly":
        return dt.strftime("%Y-%m-%d-%H")
    elif window_type == "daily":
        return dt.strftime("%Y-%m-%d")
    elif window_type == "weekly":
        return dt.strftime("%Y-W%W")
    elif window_type == "monthly":
        return dt.strftime("%Y-%m")
    else:
        return dt.strftime("%Y-%m-%d")


def get_window_boundaries(window_key: str, window_type: str) -> tuple[str, str]:
    """Get ISO timestamp boundaries for a time window.

    Args:
        window_key: The window key (e.g., "2026-01-28" for daily)
        window_type: One of 'hourly', 'daily', 'weekly', 'monthly'

    Returns:
        Tuple of (start_iso, end_iso) timestamps
    """
    try:
        if window_type == "hourly":
            dt = datetime.strptime(window_key, "%Y-%m-%d-%H")
            end_dt = dt + timedelta(hours=1)
        elif window_type == "daily":
            dt = datetime.strptime(window_key, "%Y-%m-%d")
            end_dt = dt + timedelta(days=1)
        elif window_type == "weekly":
            dt = datetime.strptime(window_key + "-1", "%Y-W%W-%w")
            end_dt = dt + timedelta(weeks=1)
        elif window_type == "monthly":
            dt = datetime.strptime(window_key + "-01", "%Y-%m-%d")
            # Move to first day of next month
            if dt.month == 12:
                end_dt = dt.replace(year=dt.year + 1, month=1)
            else:
                end_dt = dt.replace(month=dt.month + 1)
        else:
            dt = datetime.strptime(window_key, "%Y-%m-%d")
            end_dt = dt + timedelta(days=1)

        return (dt.isoformat(), end_dt.isoformat())
    except (ValueError, AttributeError):
        return (window_key, window_key)


# ─────────────────────────────────────────────────────────────────
# Cost Time Window Data Structure
# ─────────────────────────────────────────────────────────────────


_TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")
_TOTAL_KEYS = tuple(f"total_{field}" for field in _TOKEN_FIELDS)


def _add_tokens(bucket: dict, session: dict) -> tuple[int, ...]:
    """Add the session's four token counts to ``bucket``'s totals; return them."""
    tokens = tuple(session.get(field, 0) or 0 for field in _TOKEN_FIELDS)
    for key, count in zip(_TOTAL_KEYS, tokens):
        bucket[key] += count
    return tokens


def _add_activity(bucket: dict, session: dict) -> None:
    bucket["session_count"] += 1
    bucket["message_count"] += session.get("message_count", 0) or 0
    bucket["tool_use_count"] += session.get("tool_uses", 0) or 0


def _sum_tokens(bucket: dict) -> int:
    return sum(bucket[key] for key in _TOTAL_KEYS)


def _summary_bucket(label_key: str) -> dict:
    """An empty per-model / per-project summary, keyed by its label field."""
    return {
        label_key: "",
        "session_count": 0,
        "message_count": 0,
        "tool_use_count": 0,
        "total_input_tokens": 0,
        "total_output_tokens": 0,
        "total_cache_read_tokens": 0,
        "total_cache_creation_tokens": 0,
        "total_tokens": 0,
        "total_cost_usd": 0.0,
        "cache_savings_usd": 0.0,
        "avg_cost_per_session": 0.0,
    }


def _add_to_summary(bucket: dict, session: dict) -> None:
    _add_activity(bucket, session)
    _add_tokens(bucket, session)
    costs = calculate_session_costs(session)
    bucket["total_cost_usd"] += costs["total_cost"]
    bucket["cache_savings_usd"] += costs["cache_savings"]


def _finish_summary(bucket: dict) -> None:
    bucket["total_tokens"] = _sum_tokens(bucket)
    if bucket["session_count"] > 0:
        bucket["avg_cost_per_session"] = round(bucket["total_cost_usd"] / bucket["session_count"], 6)
    bucket["total_cost_usd"] = round(bucket["total_cost_usd"], 6)
    bucket["cache_savings_usd"] = round(bucket["cache_savings_usd"], 6)


def _zero_totals() -> dict:
    return {
        "total_input_tokens": 0,
        "total_output_tokens": 0,
        "total_cache_read_tokens": 0,
        "total_cache_creation_tokens": 0,
        "total_tokens": 0,
        "total_cost_usd": 0.0,
        "cache_savings_usd": 0.0,
        "cache_investment_usd": 0.0,
        "net_cache_roi_usd": 0.0,
    }


def create_empty_cost_window(window_key: str, window_type: str) -> dict:
    """Create an empty cost time window structure.

    Args:
        window_key: The window key (e.g., "2026-01-28")
        window_type: One of 'hourly', 'daily', 'weekly', 'monthly'

    Returns:
        Empty CostTimeWindow dict
    """
    start, end = get_window_boundaries(window_key, window_type)

    return {
        # Identity
        "window_key": window_key,
        "window_type": window_type,
        "window_start": start,
        "window_end": end,
        # Token Totals
        "total_input_tokens": 0,
        "total_output_tokens": 0,
        "total_cache_read_tokens": 0,
        "total_cache_creation_tokens": 0,
        "total_tokens": 0,
        # Cost Totals (USD)
        "input_cost_usd": 0.0,
        "output_cost_usd": 0.0,
        "cache_write_cost_usd": 0.0,
        "cache_read_cost_usd": 0.0,
        "total_cost_usd": 0.0,
        # Cache Efficiency
        "cache_hit_rate": 0.0,
        "cache_savings_usd": 0.0,
        "cache_investment_usd": 0.0,
        "net_cache_roi_usd": 0.0,
        # Activity Metrics
        "session_count": 0,
        "message_count": 0,
        "tool_use_count": 0,
        "avg_cost_per_session": 0.0,
        "avg_tokens_per_session": 0.0,
        # Model Breakdown
        "cost_by_model": {},
        "tokens_by_model": {},
        "sessions_by_model": {},
        # Project Breakdown
        "cost_by_project": {},
        "sessions_by_project": {},
    }


def finalize_cost_window(window: dict) -> dict:
    """Calculate derived metrics for a cost window.

    Args:
        window: The cost window dict with raw totals

    Returns:
        The same dict with derived metrics calculated
    """
    # Total tokens
    window["total_tokens"] = _sum_tokens(window)

    # Averages
    if window["session_count"] > 0:
        window["avg_cost_per_session"] = window["total_cost_usd"] / window["session_count"]
        window["avg_tokens_per_session"] = window["total_tokens"] / window["session_count"]

    # Cache efficiency
    total_input_equivalent = window["total_input_tokens"] + window["total_cache_read_tokens"]
    if total_input_equivalent > 0:
        window["cache_hit_rate"] = window["total_cache_read_tokens"] / total_input_equivalent

    # Round floats for cleaner output
    for key in [
        "input_cost_usd",
        "output_cost_usd",
        "cache_write_cost_usd",
        "cache_read_cost_usd",
        "total_cost_usd",
        "cache_savings_usd",
        "cache_investment_usd",
        "net_cache_roi_usd",
        "avg_cost_per_session",
        "cache_hit_rate",
    ]:
        if key in window and isinstance(window[key], float):
            window[key] = round(window[key], 6)

    return window


# ─────────────────────────────────────────────────────────────────
# Session Cost Calculation
# ─────────────────────────────────────────────────────────────────


def calculate_session_costs(session: dict) -> dict:
    """Calculate detailed cost breakdown for a session.

    Args:
        session: Session dict with token counts and primary_model

    Returns:
        Dict with cost breakdown
    """
    input_tokens = session.get("input_tokens", 0) or 0
    output_tokens = session.get("output_tokens", 0) or 0
    cache_read_tokens = session.get("cache_read_tokens", 0) or 0
    cache_creation_tokens = session.get("cache_creation_tokens", 0) or 0
    primary_model = session.get("primary_model") or "default"

    pricing = get_model_pricing(primary_model)
    input_rate = pricing["input"] / 1_000_000
    output_rate = pricing["output"] / 1_000_000

    input_cost = input_tokens * input_rate
    output_cost = output_tokens * output_rate
    cache_write_cost = cache_creation_tokens * input_rate * CACHE_WRITE_MULTIPLIER
    cache_read_cost = cache_read_tokens * input_rate * CACHE_READ_MULTIPLIER

    # What we would have paid without cache
    cache_full_cost = cache_read_tokens * input_rate
    cache_savings = cache_full_cost - cache_read_cost

    # Premium paid for cache creation
    cache_investment = cache_creation_tokens * input_rate * (CACHE_WRITE_MULTIPLIER - 1)

    total_cost = input_cost + output_cost + cache_write_cost + cache_read_cost

    return {
        "input_cost": input_cost,
        "output_cost": output_cost,
        "cache_write_cost": cache_write_cost,
        "cache_read_cost": cache_read_cost,
        "total_cost": total_cost,
        "cache_savings": cache_savings,
        "cache_investment": cache_investment,
        "net_cache_roi": cache_savings - cache_investment,
    }


# ─────────────────────────────────────────────────────────────────
# Time Window Aggregation
# ─────────────────────────────────────────────────────────────────


def aggregate_sessions_by_time_window(sessions: list[dict], window_type: str = "daily") -> dict[str, dict]:
    """Aggregate session costs by time window.

    Args:
        sessions: List of session dicts with token data
        window_type: One of 'hourly', 'daily', 'weekly', 'monthly'

    Returns:
        Dict mapping window_key to CostTimeWindow
    """
    windows: dict[str, dict] = {}

    for session in sessions:
        # Use created_at for time bucketing (when session started, not last activity)
        # This gives better historical distribution for cost analysis
        timestamp = session.get("created_at") or session.get("modified_at")
        key = format_window_key(timestamp, window_type)

        if not key:
            continue

        # Initialize window if needed
        if key not in windows:
            windows[key] = create_empty_cost_window(key, window_type)

        w = windows[key]

        session_tokens = sum(_add_tokens(w, session))

        # Calculate costs for this session
        costs = calculate_session_costs(session)

        w["input_cost_usd"] += costs["input_cost"]
        w["output_cost_usd"] += costs["output_cost"]
        w["cache_write_cost_usd"] += costs["cache_write_cost"]
        w["cache_read_cost_usd"] += costs["cache_read_cost"]
        w["total_cost_usd"] += costs["total_cost"]
        w["cache_savings_usd"] += costs["cache_savings"]
        w["cache_investment_usd"] += costs["cache_investment"]
        w["net_cache_roi_usd"] += costs["net_cache_roi"]

        _add_activity(w, session)

        # Model breakdown
        model = session.get("primary_model") or "unknown"
        w["cost_by_model"][model] = w["cost_by_model"].get(model, 0) + costs["total_cost"]
        w["tokens_by_model"][model] = w["tokens_by_model"].get(model, 0) + session_tokens
        w["sessions_by_model"][model] = w["sessions_by_model"].get(model, 0) + 1

        # Project breakdown (keyed by cwd; sessions always have a cwd from the JSONL)
        project = session.get("cwd") or "unknown"
        w["cost_by_project"][project] = w["cost_by_project"].get(project, 0) + costs["total_cost"]
        w["sessions_by_project"][project] = w["sessions_by_project"].get(project, 0) + 1

    # Finalize all windows
    for key in windows:
        windows[key] = finalize_cost_window(windows[key])

    return windows


# ─────────────────────────────────────────────────────────────────
# By-Model Aggregation
# ─────────────────────────────────────────────────────────────────


def aggregate_sessions_by_model(sessions: list[dict]) -> dict[str, dict]:
    """Aggregate session costs by model.

    Args:
        sessions: List of session dicts with token data

    Returns:
        Dict mapping model_name to cost summary
    """
    models: dict[str, dict] = defaultdict(lambda: _summary_bucket("model"))

    for session in sessions:
        model = session.get("primary_model") or "unknown"
        m = models[model]
        m["model"] = model
        _add_to_summary(m, session)

    for m in models.values():
        _finish_summary(m)

    return dict(models)


# ─────────────────────────────────────────────────────────────────
# By-Project Aggregation
# ─────────────────────────────────────────────────────────────────


def aggregate_sessions_by_project(sessions: list[dict]) -> dict[str, dict]:
    """Aggregate session costs by project.

    Args:
        sessions: List of session dicts with token data

    Returns:
        Dict mapping cwd to cost summary
    """
    projects: dict[str, dict] = defaultdict(
        lambda: _summary_bucket("cwd") | {"models_used": {}, "first_session_date": None, "last_session_date": None}
    )

    for session in sessions:
        project = session.get("cwd") or "unknown"
        p = projects[project]
        p["cwd"] = project
        _add_to_summary(p, session)

        # Track models used
        model = session.get("primary_model") or "unknown"
        p["models_used"][model] = p["models_used"].get(model, 0) + 1

        # Track date range
        created = session.get("created_at")
        if created:
            if not p["first_session_date"] or created < p["first_session_date"]:
                p["first_session_date"] = created
            if not p["last_session_date"] or created > p["last_session_date"]:
                p["last_session_date"] = created

    for p in projects.values():
        _finish_summary(p)

    return dict(projects)


# ─────────────────────────────────────────────────────────────────
# Cost Overview (Main Entry Point)
# ─────────────────────────────────────────────────────────────────


def get_cost_overview(sessions: list[dict]) -> dict:
    """Generate comprehensive cost overview from sessions.

    Args:
        sessions: List of session dicts with full token data

    Returns:
        Complete cost overview with all aggregations
    """
    if not sessions:
        return {
            "generated_at": datetime.now().isoformat(),
            "session_count": 0,
            "totals": _zero_totals(),
            "by_day": {},
            "by_week": {},
            "by_month": {},
            "by_model": {},
            "by_project": {},
            "top_sessions_by_cost": [],
        }

    totals = _zero_totals()

    sessions_with_costs = []
    for session in sessions:
        input_tokens, output_tokens, _, _ = _add_tokens(totals, session)

        costs = calculate_session_costs(session)
        totals["total_cost_usd"] += costs["total_cost"]
        totals["cache_savings_usd"] += costs["cache_savings"]
        totals["cache_investment_usd"] += costs["cache_investment"]
        totals["net_cache_roi_usd"] += costs["net_cache_roi"]

        # Track for top sessions
        sessions_with_costs.append(
            {
                "session_id": session.get("name") or session.get("id"),
                "cwd": session.get("cwd"),
                "cost_usd": costs["total_cost"],
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "model": session.get("primary_model"),
                "modified_at": session.get("modified_at"),
            }
        )

    totals["total_tokens"] = _sum_tokens(totals)

    # Round totals
    for key in ["total_cost_usd", "cache_savings_usd", "cache_investment_usd", "net_cache_roi_usd"]:
        totals[key] = round(totals[key], 6)

    # Get top sessions by cost
    sessions_with_costs.sort(key=lambda x: x["cost_usd"], reverse=True)
    top_sessions = sessions_with_costs[:10]
    for s in top_sessions:
        s["cost_usd"] = round(s["cost_usd"], 6)

    # Aggregate by time windows
    by_day = aggregate_sessions_by_time_window(sessions, "daily")
    by_week = aggregate_sessions_by_time_window(sessions, "weekly")
    by_month = aggregate_sessions_by_time_window(sessions, "monthly")

    # Sort time windows by key (most recent first)
    by_day = dict(sorted(by_day.items(), key=lambda x: x[0], reverse=True))
    by_week = dict(sorted(by_week.items(), key=lambda x: x[0], reverse=True))
    by_month = dict(sorted(by_month.items(), key=lambda x: x[0], reverse=True))

    # Aggregate by model and project
    by_model = aggregate_sessions_by_model(sessions)
    by_project = aggregate_sessions_by_project(sessions)

    # Sort by_model by cost DESC
    by_model = dict(sorted(by_model.items(), key=lambda x: x[1]["total_cost_usd"], reverse=True))

    # Sort by_project by cost DESC
    by_project = dict(sorted(by_project.items(), key=lambda x: x[1]["total_cost_usd"], reverse=True))

    return {
        "generated_at": datetime.now().isoformat(),
        "session_count": len(sessions),
        "totals": totals,
        "by_day": by_day,
        "by_week": by_week,
        "by_month": by_month,
        "by_model": by_model,
        "by_project": by_project,
        "top_sessions_by_cost": top_sessions,
    }
