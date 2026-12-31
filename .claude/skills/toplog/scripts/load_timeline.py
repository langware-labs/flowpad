#!/usr/bin/env python3
"""Merge front + back toplog lines into one timeline — per new-chat click, or per navigation — and say why
each tab is open.

Frontend lines reach the instance log in once-a-second batches, so their log
timestamp lies; each carries ``(client_ts=<epoch ms>)`` — the moment it was
logged in the page. Backend lines use their own log timestamp. This orders both
on one clock and prints every line as ``+ms`` from an anchor line.

Usage:
    python load_timeline.py <instance log> [nth click, default -1 = last]
        `agentic_process.load` lines, anchored on `openNewChat click` (the original mode).

    python load_timeline.py <instance log> --switch all
        one row per navigation: who, how, target, loader/committed/painted/ready ms, errors.

    python load_timeline.py <instance log> --switch <nav id>|last
        that navigation in full: its lines plus every `pty`, `process_load`,
        `agentic_process.load` and `http` line inside its window (start → next start),
        front and back on one clock.

    python load_timeline.py <instance log> --tabs
        every open tab: who opened it, how, when, and what moved it last. Read from the instance's
        database beside the log, so it also answers for tabs older than the log.

    python load_timeline.py <instance log> --tab <tab id>
        one tab (open or closed): its record, then every log line of the navigations in it.

Read a line's gap to the next one: a big gap between two FE lines with no BE
line inside is the page (main thread, or a hidden tab's throttled timers — the
anchor line's ``visibility=`` says which); a big gap inside BE lines is the
backend step that line closes.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sqlite3
import sys
from pathlib import Path

CLIENT_TS = re.compile(r"client_ts=(\d+)")
CLIENT_TS_SUFFIX = re.compile(r"\s*\(client_ts=\d+\)")
TAGS = re.compile(r"toplog(?:\.client)?: \[([^\]]+)\]\s*")
NAV = re.compile(r"\bnav=(\w+)")
PLUS_MS = re.compile(r" \+(\d+)ms\b")
FIELD = re.compile(r"\b(\w+)=(\S+)")

SWITCH_TAG = "tab_switch"
# The internals a switch's window pulls in next to its own spine.
SWITCH_COMPANIONS = {"pty", "process_load", "agentic_process.load", "http", "navigation"}


def rows(path: str, wanted: set[str]) -> list[tuple[dt.datetime, str, set[str], str]]:
    out = []
    with open(path, errors="replace") as log:
        lines = list(log)
    for line in lines:
        if not line[:4].isdigit():
            continue
        m = TAGS.search(line)
        if not m:
            continue
        tags = {t.strip() for t in m.group(1).split(",")}
        if not tags & wanted:
            continue
        client = CLIENT_TS.search(line)
        if client:
            at = dt.datetime.fromtimestamp(int(client.group(1)) / 1000)
        else:
            at = dt.datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f")
        msg = CLIENT_TS_SUFFIX.sub("", line[m.end():])
        out.append((at, "FE" if client else "BE", tags, msg.strip()))
    return sorted(out, key=lambda r: r[0])


def print_window(all_rows, start: int, anchors: list[int], label) -> None:
    """Every row from `start` up to the next anchor, as `+ms` from `start`."""
    later = [i for i in anchors if i > start]
    t0 = all_rows[start][0]
    # Backend lines can land a few ms before the anchor line's client clock.
    lo = t0 - dt.timedelta(milliseconds=50)
    hi = all_rows[later[0]][0] if later else None
    for at, side, tags, msg in all_rows:
        if lo <= at and (hi is None or at < hi):
            print(f"{(at - t0).total_seconds() * 1000:+7.0f} {side} {label(tags)}{msg[:150]}")  # noqa: T201 — CLI output


def click_mode(path: str, nth: int) -> None:
    tag = "agentic_process.load"
    all_rows = rows(path, {tag})
    clicks = [i for i, r in enumerate(all_rows) if "openNewChat click" in r[3]]
    if not clicks:
        sys.exit(f"no '{tag}' click line in {path} — is the tag on, and the page reloaded?")
    print_window(all_rows, clicks[nth], clicks, lambda _tags: "")


def switch_starts(all_rows) -> list[int]:
    return [i for i, r in enumerate(all_rows) if SWITCH_TAG in r[2] and r[3].startswith("start ")]


def switch_summary(path: str) -> None:
    by_nav: dict[str, list] = {}
    noops, unattributed = 0, []
    for _at, _side, _tags, msg in rows(path, {SWITCH_TAG}):
        event, nav, plus = msg.split(" ", 1)[0], NAV.search(msg), PLUS_MS.search(msg)
        if event == "noop":
            noops += 1
        elif nav:
            by_nav.setdefault(nav.group(1), []).append((event, dict(FIELD.findall(msg)), plus and plus.group(1)))
        else:
            unattributed.append(msg)
    if not by_nav:
        sys.exit(f"no '{SWITCH_TAG}' lines in {path} — is the tag on, and the page reloaded?")
    print(f"{'nav':<8} {'by':<8} {'trigger':<12} {'to':<44} {'loader':>7} {'commit':>7} {'paint':>7} {'ready':>7} {'ready kind/mode':<20} errors")  # noqa: T201
    for nav, events in by_nav.items():
        first: dict[str, tuple] = {}
        for event, fields, plus in events:
            first.setdefault(event, (fields, plus))
        start, ready = first.get("start", ({}, None))[0], first.get("ready", ({}, None))[0]
        errors = [f.get("sink", e) for e, f, _p in events if e in ("error", "uncaught", "loader_error")]
        print(  # noqa: T201
            f"{nav:<8} {start.get('by', '?'):<8} {start.get('trigger', '?'):<12} {start.get('to', '?')[:44]:<44} "
            f"{first.get('loader', ({}, None))[0].get('ms', '-'):>7} "
            f"{first.get('committed', ({}, '-'))[1] or '-':>7} {first.get('painted', ({}, '-'))[1] or '-':>7} "
            f"{first.get('ready', ({}, '-'))[1] or '-':>7} "
            f"{(ready.get('kind', '-') + '/' + ready.get('mode', '-')) if ready else '-':<20} {','.join(errors) or '-'}"
        )
    print(f"\n{len(by_nav)} navigations, {noops} noop clicks, {len(unattributed)} lines without nav=")  # noqa: T201
    for msg in unattributed:
        print(f"  {msg[:160]}")  # noqa: T201


def switch_detail(path: str, which: str) -> None:
    all_rows = rows(path, {SWITCH_TAG} | SWITCH_COMPANIONS)
    starts = switch_starts(all_rows)
    if not starts:
        sys.exit(f"no '{SWITCH_TAG}' start line in {path} — is the tag on, and the page reloaded?")
    if which == "last":
        start = starts[-1]
    else:
        match = [i for i in starts if (m := NAV.search(all_rows[i][3])) and m.group(1) == which[:8]]
        if not match:
            sys.exit(f"no 'start nav={which[:8]}' line in {path}")
        start = match[0]
    print_window(all_rows, start, starts, lambda tags: f"{SWITCH_TAG if SWITCH_TAG in tags else sorted(tags)[0]:<20} ")


def stored_tabs(log: str, where: str, *args: str) -> list[dict]:
    """Tab rows of the instance the log belongs to, read-only: ``<instance>/flowpad.db``."""
    db = next((d / "flowpad.db" for d in Path(log).resolve().parents if (d / "flowpad.db").exists()), None)
    if db is None:
        sys.exit(f"no flowpad.db above {log} — give the log inside the instance's folder")
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        found = conn.execute(f"SELECT id, data FROM entities WHERE type = 'tab' AND {where}", args)
        return [{**json.loads(data), "id": tab} for tab, data in found]


def why(cause: dict | None) -> str:
    if not cause:
        return "opened before tracking"
    at = dt.datetime.fromisoformat(cause["at"].replace("Z", "+00:00")).astimezone()
    said = " ".join(f'{k}="{cause[k]}"' for k in ("source", "why", "window") if cause.get(k))
    return f"{at:%Y-%m-%d %H:%M:%S} by={cause['actor']} trigger={cause['trigger'] or '-'} nav={cause['id'][:8]} {said}".rstrip()


def tabs_report(log: str) -> None:
    rows_ = stored_tabs(log, "json_extract(data, '$.visible') = 1")
    counts: dict[str, int] = {}
    for tab in sorted(rows_, key=lambda t: (t.get("opened_by") or {}).get("at") or ""):
        opened, events = tab.get("opened_by"), tab.get("tab_events") or []
        kind = f"{opened['actor']}/{opened['trigger'] or '-'}" if opened else "before tracking"
        counts[kind] = counts.get(kind, 0) + 1
        seen = tab.get("last_active_at")
        seen_at = f"{dt.datetime.fromtimestamp(seen / 1000):%Y-%m-%d %H:%M}" if seen else "never"
        inside = f" in {tab['parent_tab_id'][:8]}" if tab.get("parent_tab_id") else ""
        print(f"{tab['id'][:8]}{inside}  {(tab.get('name') or tab['pointer'])[:50]}  (last seen {seen_at})")  # noqa: T201
        print(f"    opened   {why(opened)}")  # noqa: T201
        if events:
            print(f"    {events[-1]['event']:<8} {why(events[-1]['cause'])}")  # noqa: T201
    print(f"\n{len(rows_)} open tabs: " + ", ".join(f"{n} {k}" for k, n in sorted(counts.items(), key=lambda i: -i[1])))  # noqa: T201


def tab_history(log: str, tab_id: str) -> None:
    for tab in stored_tabs(log, "id LIKE ?", f"{tab_id}%"):
        causes = [("opened", tab.get("opened_by")), *((e["event"], e["cause"]) for e in tab.get("tab_events") or [])]
        print(f"{tab['id']}  {tab.get('name') or ''}  {tab['pointer']}")  # noqa: T201
        for event, cause in causes:
            print(f"    {event:<9} {why(cause)}")  # noqa: T201
        ids = {cause["id"][:8] for _, cause in causes if cause}
        for at, side, tags, msg in rows(log, {SWITCH_TAG, "navigation"}):
            if (m := NAV.search(msg)) and m.group(1) in ids:
                print(f"{at:%H:%M:%S.%f} {side} {msg[:200]}")  # noqa: T201


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log")
    parser.add_argument("nth", nargs="?", type=int, default=-1, help="nth openNewChat click (click mode)")
    parser.add_argument("--switch", dest="switch", help="'all' for the summary, or a navigation id / 'last' for its window")
    parser.add_argument("--tabs", action="store_true", help="why every open tab is open")
    parser.add_argument("--tab", help="one tab's record and its log lines (id or its first characters)")
    args = parser.parse_args()
    if args.tabs:
        tabs_report(args.log)
    elif args.tab:
        tab_history(args.log, args.tab)
    elif args.switch is None:
        click_mode(args.log, args.nth)
    elif args.switch == "all":
        switch_summary(args.log)
    else:
        switch_detail(args.log, args.switch)


if __name__ == "__main__":
    main()
