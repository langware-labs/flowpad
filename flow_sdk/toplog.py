"""Toplog — tag-based runtime logging.

A lightweight debug-logging tool keyed by freeform *tags* (keywords). Sprinkle
``toplog.log([tags], msg)`` lines through the code; they stay silent until one
of their tags is turned on. Tags can be flipped on/off at runtime — from the
backend (this module) or the frontend (which round-trips through the REST route)
— without a restart.

The single source of truth is the per-instance file
``~/.flow/instances/<name>/toplog.json``::

    {"enabled": true, "filter": {"pty": true, "sync": true}}

* ``enabled`` — master switch. When false, every ``log()`` is a no-op.
* ``filter``  — tag→bool. A tag is *on* when present and truthy. Everything
  is off by default (empty filter).
* ``persist`` — optional. Tracing is a per-run debugging state, so a backend
  restart resets the file (empty filter, master switch back to the instance
  default) UNLESS ``persist`` is true. Set it only when a trace has to span a
  restart (recovery bugs) — :func:`persist` / ``POST /api/v1/toplog/persist``.

Design (see toplog.md):

* The **file is authority.** In-memory ``_active_tags`` / ``_enabled`` are
  always *derived* from the file via :func:`_apply_from_file`. ``log()`` is a
  cheap in-memory guard — no file read on the hot path.
* The mutators (:func:`on` / :func:`off` / :func:`enable` / :func:`disable`)
  are **plain sync**: read-modify-**merge**-write the JSON, then re-derive the
  local in-memory state. They never touch the event loop or the WS broadcast.
* Broadcasting to other processes / the frontend is done by the FSOp trigger
  callback (``builtin_toplog_filter_apply``), the single broadcaster, which runs
  in the server's async context. Every writer converges through the file.

Multi-process note: :func:`_apply_from_file` runs once at import, so worker
processes honor the filter as it was at spawn time. Live re-toggling inside an
already-running worker is out of scope — only the main backend process (which
runs the FSOp watcher) picks up live changes.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable, Iterable, Union

_logger = logging.getLogger("toplog")

# In-memory state — ALWAYS derived from the file via _apply_from_file().
_active_tags: set[str] = set()
_enabled: bool = False
_persist: bool = False

Tags = Union[str, Iterable[str]]


# ── helpers ──────────────────────────────────────────────────────────────────


def _normalize(tags: Tags) -> list[str]:
    """Accept a single tag string or any iterable of tag strings."""
    if isinstance(tags, str):
        return [tags]
    return [str(t) for t in tags]


def _config_path() -> Path:
    # Lazy import so this module stays a leaf (importable in CLI/tests without
    # pulling the server in) and so test fixtures that monkeypatch
    # get_instance_settings() get the redirected path.
    from flow_sdk.instance_settings import get_instance_settings

    return get_instance_settings().toplog_config_path


def _read_file() -> dict[str, Any]:
    """Tolerant read of toplog.json. Returns ``{}`` on missing/corrupt file."""
    try:
        path = _config_path()
        if not path.exists():
            return {}
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _apply_from_file(config: dict[str, Any] | None = None) -> None:
    """Re-derive the in-memory state (``_active_tags`` / ``_enabled``) from the
    authoritative JSON. The single place that mutates module state. Called at
    import, by the mutators, and by the FSOp trigger callback. Pass ``config`` to
    re-derive from an already-loaded dict (the mutators do, to avoid re-reading
    the file they just wrote)."""
    global _enabled, _persist
    if config is None:
        config = _read_file()
    flt = config.get("filter") or {}
    if isinstance(flt, dict):
        active = {str(k) for k, v in flt.items() if v}
    else:
        active = set()
    _active_tags.clear()
    _active_tags.update(active)
    _enabled = bool(config.get("enabled", False))
    _persist = bool(config.get("persist", False))


def _merge_write(mutate: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """Read-modify-write the JSON, MERGING (never whole-blob clobber).

    Reads the current file (tolerant), normalizes the ``enabled``/``filter``
    shape, applies ``mutate`` in place, writes it back, and returns the written
    config so the caller can re-derive state without a second read.
    """
    config = _read_file()
    if "enabled" not in config:
        config["enabled"] = False
    flt = config.get("filter")
    if not isinstance(flt, dict):
        flt = {}
    config["filter"] = flt
    mutate(config)
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config) + "\n", encoding="utf-8")
    return config


# ── public API ───────────────────────────────────────────────────────────────


def log(tags: Tags, msg: object, *args: Any, level: int = logging.INFO, **kwargs: Any) -> None:
    """Emit ``msg`` under ``logging.getLogger("toplog")`` iff the master switch is
    on AND at least one of ``tags`` is active (OR semantics). Cheap no-op
    otherwise. ``args``/``kwargs`` pass through to the standard logging call
    (``%``-style formatting), and the active tag(s) are prefixed.
    """
    if not _enabled:
        return
    matched = [t for t in _normalize(tags) if t in _active_tags]
    if not matched:
        return
    _logger.log(level, "[%s] " + str(msg), ",".join(matched), *args, **kwargs)


def is_on(tags: Tags) -> bool:
    """True iff the master switch is on AND any of ``tags`` is active."""
    if not _enabled:
        return False
    return any(t in _active_tags for t in _normalize(tags))


def is_enabled() -> bool:
    """The master switch (file-derived)."""
    return _enabled


def active_tags() -> set[str]:
    """Snapshot of the currently-active tags (file-derived)."""
    return set(_active_tags)


def state() -> dict[str, Any]:
    """The current state as broadcast/serialized: ``{enabled, filter, persist}``."""
    return {
        "enabled": _enabled,
        "filter": {t: True for t in sorted(_active_tags)},
        "persist": _persist,
    }


def _mutate(mutate: Callable[[dict[str, Any]], None]) -> None:
    """Merge-write the file then re-derive local state from what was written —
    the shared body of every sync mutator. Synchronous and event-loop-free;
    broadcasting is the FSOp trigger callback's job."""
    _apply_from_file(_merge_write(mutate))


def on(*tags: str) -> None:
    """Turn ``tags`` on."""
    _mutate(lambda cfg: cfg["filter"].update({str(t): True for t in tags}))


def off(*tags: str) -> None:
    """Turn ``tags`` off (removes the keys)."""
    def _mut(cfg: dict[str, Any]) -> None:
        for t in tags:
            cfg["filter"].pop(str(t), None)

    _mutate(_mut)


def enable() -> None:
    """Flip the master switch on."""
    _mutate(lambda cfg: cfg.__setitem__("enabled", True))


def disable() -> None:
    """Flip the master switch off."""
    _mutate(lambda cfg: cfg.__setitem__("enabled", False))


def persist(value: bool = True) -> None:
    """Make the current state survive (``True``) or not survive (``False``) the
    next backend restart. Off by default — see :func:`seed_file`."""
    def _mut(cfg: dict[str, Any]) -> None:
        if value:
            cfg["persist"] = True
        else:
            cfg.pop("persist", None)

    _mutate(_mut)


#: Tags a fresh boot turns on (still gated by the master switch).
DEFAULT_ON_TAGS: tuple[str, ...] = ("flow_show",)

#: Every tag the code logs under, with one line saying what it traces -- what the Preferences
#: "Trace logging" tab lists. ``.claude/skills/toplog/tags.md`` holds the long form; the toplog
#: skill's ``scan`` keeps the two in step.
TAG_CATALOG: dict[str, str] = {
    "agentic_process.load": "Starting a session, from the click to the terminal attached.",
    "chat_delivery": "How each assistant message reaches the chat pane.",
    "claude_debug_session_log": "Claude CLI debug file: one per session instead of one per turn.",
    "conversation.send": "Sending a message into a conversation.",
    "flow_show": "Every flow show: which session showed what, why, and on which page.",
    "http": "Backend HTTP requests and their timing.",
    "hub": "Calls to and from the hub.",
    "loop_stall": "Backend event-loop stalls.",
    "navigation": "Smart navigation decisions.",
    "project_load": "Loading a project: each step of its load, to see where one waits.",
    "process_load": "Opening a session tab: loader steps and replay.",
    "pty": "Terminal processes: spawn, resize, attach, exit.",
    "shell_exec": "Commands run in the user's terminal.",
    "tab_switch": "Switching tabs, from click to painted.",
}


def catalog() -> list[dict[str, Any]]:
    """``[{tag, description, default_on}]`` for every catalogued tag, sorted by tag."""
    return [
        {"tag": tag, "description": what, "default_on": tag in DEFAULT_ON_TAGS}
        for tag, what in sorted(TAG_CATALOG.items())
    ]


def seed_file(enabled: bool) -> None:
    """Boot hook: reset toplog.json to its quiet default (no tags, master switch
    at the instance default ``enabled``) unless the file asks to ``persist``,
    then apply. Tracing turned on while chasing a bug must not silently keep
    logging after a restart. toplog.py owns the on-disk schema, so the reset
    routes through ``_merge_write`` rather than hand-building the JSON."""
    if not _read_file().get("persist"):
        def _reset(cfg: dict[str, Any]) -> None:
            cfg["enabled"] = enabled
            cfg["filter"] = {t: True for t in DEFAULT_ON_TAGS}
            cfg.pop("persist", None)

        _merge_write(_reset)
    _apply_from_file()


# Seed the in-memory state from the file once at import. Safe everywhere: returns
# the off/empty default when the file is missing or get_instance_settings() is
# unavailable.
try:
    _apply_from_file()
except Exception:  # pragma: no cover — never let import fail
    pass
