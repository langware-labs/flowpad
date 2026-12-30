"""When the Flowpad window froze or crashed, and what the logs said around each time.

The desktop app writes one report per freeze or crash (``electron/hang-report.js``). People restart first and ask
for help later, often the next day, so the tail of the newest logs describes a healthy run: the proof is the report
and the log lines of THAT minute.
"""

from __future__ import annotations

import json
import re
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Optional

from flow_sdk.diagnose.baseline import hide_personal, redact
from flow_sdk.schema.data_spec.logs_spec import LogTail

#: How far back a failure still counts: people ask days later, a weekend in between.
WINDOW_S = 7 * 24 * 3600
#: The newest failures whose report and logs travel with a request.
MAX_FAILURES = 5
#: The log lines that travel: from this long before the window went silent until this long after its report.
BEFORE_S, AFTER_S = 180, 30
AROUND_LINES = 120
#: What a report says about the person rather than the failure: page titles and the names of their other apps.
_PRIVATE = ("title", "history")
_CHUNK = 64 * 1024
_STAMP = re.compile(r"\[?(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)")
#: The desktop asks the page to answer every few minutes and logs whether it did (``startHealthLog``, electron/main.js).
_HEALTH = re.compile(r"\[health\] .*\bvisibility=(visible|hidden)\b.* page=(\S+)")


class WindowFailure(NamedTuple):
    at: float
    path: Path
    report: dict

    @property
    def silent_since(self) -> float:
        """When the page stopped answering: the report is written only once that is certain."""
        silent = (self.report.get("detail") or {}).get("silentMs")
        return self.at - (silent / 1000 if isinstance(silent, (int, float)) else 0)

    @property
    def stuck_in(self) -> Optional[str]:
        """The code the page was stuck in, when the app caught it."""
        stack = self.report.get("jsCallStack")
        return stack if isinstance(stack, str) else None

    @property
    def doubtful(self) -> bool:
        """Closed as frozen while the person was not using it, with nothing that shows the page was stuck: a page in
        the background may simply not get to run."""
        in_use = (self.report.get("visibility") or {}).get("windowFocused")
        return self.report.get("kind") == "hang" and in_use is False and self.stuck_in is None

    @property
    def page_memory(self) -> tuple[Optional[float], Optional[float]]:
        """The page's memory in RAM and out of it, in KB; an older desktop counts only the first."""
        measured = self.report.get("rendererMemory") or {}
        page = self._page.get("workingSetKB")
        return _number(measured.get("inRamKB")) or _number(page), _number(measured.get("outOfRamKB"))

    @property
    def mostly_out_of_ram(self) -> bool:
        """More of the page's memory was out of RAM than in it: it stalls when it runs again, whatever is free."""
        inside, outside = self.page_memory
        return inside is not None and outside is not None and outside > inside

    @property
    def _page(self) -> dict:
        r = self.report
        return next((p for p in _listed(r.get("processes")) if p.get("pid") == r.get("rendererPid")), {})

    @property
    def terminals(self) -> str:
        """How many terminals the page had loaded, and the one that printed most in the minute before."""
        said = []
        loaded = (self.report.get("flowpad") or {}).get("page") or {}
        if "terminals" in loaded:
            said.append(f"{loaded['terminals']} terminals loaded (~{loaded.get('terminalBufferMB', '?')} MB of buffers)")
        printed = {k: v for k, v in (self.report.get("terminalOutput") or {}).items() if _number(v) is not None}
        if printed:
            shell = max(printed, key=printed.__getitem__)
            said.append(f"terminal {shell[:8]} printed {printed[shell] / 1024:.0f} KB in the minute before")
        return ", ".join(said)

    @property
    def memory_users(self) -> str:
        """The usual programs that held the most memory: at the failure, or in the app's sample up to five minutes
        before it, since a computer that is stuck cannot list them."""
        listed = self.report.get("machineProcesses") or {}
        families = listed.get("families") or (listed.get("lastSample") or {}).get("families") or {}
        top = sorted(((f.get("memKB") or 0, name) for name, f in families.items()), reverse=True)[:3]
        return ", ".join(f"{name} {kb / (1 << 20):.1f} GB" for kb, name in top)

    def describe(self) -> str:
        """One line: when (this computer's clock), on which screen, whether it was in use, and what the page was
        doing."""
        r = self.report
        seen = r.get("visibility") or {}
        free = (r.get("systemMemory") or {}).get("free")
        stack = r.get("jsCallStack")
        page = self._page
        in_ram, out_of_ram = self.page_memory
        said = [
            hide_personal(str(r.get("url") or "")),
            {True: "window in use", False: "window not in use"}.get(seen.get("windowFocused"), ""),
            f"page {seen['page']}" if seen.get("page") else "",
            f"{round(free / 1024)} MB free" if isinstance(free, (int, float)) else "",  # systemMemory is in KB
            f"most memory: {self.memory_users}" if self.memory_users else "",
            f"page CPU {round(page['cpuPercent'])}%" if page.get("cpuPercent") else "",
            f"page holds {round(in_ram / 1024)} MB in RAM" if in_ram else "",
            f"{round(out_of_ram / 1024)} MB out of RAM" if out_of_ram else "",
            self.terminals,
        ]
        if r.get("kind") == "crash":  # a crashed page is gone: it has a reason, never a stack
            said.append(f"reason: {(r.get('detail') or {}).get('reason') or 'unknown'}")
        elif self.stuck_in:
            lines = self.stuck_in.strip().splitlines()[:3]
            said.append("stack: " + hide_personal(" | ".join(line.strip() for line in lines)))
        else:
            said.append(f"no stack ({(stack or {}).get('error') or 'the report does not say why'})")
        return f"{_local(self.silent_since)} {r.get('kind')}: " + ", ".join(s for s in said if s)


def _listed(value) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _number(value) -> Optional[float]:
    return value if isinstance(value, (int, float)) else None


def _local(at: float) -> str:
    return datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M:%S")


def desktop_logs(settings) -> Path:
    return Path(settings.flow_home) / "logs" / "main_desktop"


def window_failures(settings) -> list[WindowFailure]:
    """The freezes and crashes of the last ``WINDOW_S``, oldest first."""
    found = []
    for path in (desktop_logs(settings) / "renderer-failures").glob("*.json"):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            at = datetime.fromisoformat(str(report["at"]).replace("Z", "+00:00")).timestamp()
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if time.time() - at <= WINDOW_S:
            found.append(WindowFailure(at, path, report))
    return sorted(found, key=lambda f: f.at)


def unanswered(settings) -> dict[str, tuple[int, int]]:
    """In the last ``WINDOW_S``, how many of the app's regular questions the page left unanswered, out of how many, for
    a visible page and for a hidden one: what is normal on this computer, to hold a freeze against."""
    since = time.time() - WINDOW_S
    counts: dict[str, tuple[int, int]] = {}
    for path in desktop_logs(settings).glob("[0-9]*"):
        try:
            if path.stat().st_mtime < since:
                continue
            with path.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    sample = _HEALTH.search(line)
                    if sample and (_time_of(line) or 0) >= since:
                        silent, asked = counts.get(sample[1], (0, 0))
                        counts[sample[1]] = (silent + (sample[2] == "no-answer"), asked + 1)
        except OSError:
            continue
    return counts


def failure_logs(settings) -> list[LogTail]:
    """The newest failures' reports, and the desktop's and the backend's log lines around each."""
    failures = window_failures(settings)[-MAX_FAILURES:]
    out = [LogTail(file=hide_personal(str(f.path)), lines=_report_lines(f)) for f in failures]
    spans: list[tuple[float, float]] = []
    for f in failures:
        start, end = f.silent_since - BEFORE_S, f.at + AFTER_S
        if spans and start <= spans[-1][1]:  # a restart loop: one stretch of log, not the same lines twice
            start, end = spans.pop()[0], end
        spans.append((start, end))
    for start, end in spans:
        for folder in (desktop_logs(settings), settings.logs_dir / "server"):
            for path in sorted(folder.glob("[0-9]*")):
                if lines := lines_between(path, start, end):
                    name = f"{hide_personal(str(path))} ({_local(start)} to {_local(end)})"
                    out.append(LogTail(file=name, lines=lines))
    return out


def _report_lines(failure: WindowFailure) -> list[str]:
    lines = [failure.describe()]
    for key, value in failure.report.items():
        if key in _PRIVATE:
            continue
        if key == "machineProcesses" and isinstance(value, dict):
            value = {k: v for k, v in value.items() if k not in ("top", "lastSample")}
        if key == "jsCallStack" and isinstance(value, str):
            lines += [f"{key}:", *value.strip().splitlines()]
        else:
            lines.append(f"{key}: {json.dumps(value)}")
    return [hide_personal(redact(line)) for line in lines]


def lines_between(path: Path, start: float, end: float) -> list[str]:
    """The last ``AROUND_LINES`` lines of ``path`` written from ``start`` to ``end``, without secrets or personal
    details. A log can be hundreds of MB: only the part around that time is read."""
    kept: deque[str] = deque(maxlen=AROUND_LINES)
    try:
        if path.stat().st_mtime < start:
            return []
        with path.open("rb") as fh:
            fh.seek(_before(fh, start))
            at = None
            for raw in fh:
                line = raw.decode("utf-8", errors="replace").rstrip()
                if not line or line[0].isspace():  # a traceback's frames would push out what came before it
                    continue
                at = _time_of(line) or at  # a traceback's last line carries no time of its own
                if at is not None and at > end:
                    break
                if at is not None and at >= start:
                    kept.append(line)
    except OSError:
        return []
    return [hide_personal(redact(line)) for line in kept]


def _before(fh, start: float) -> int:
    """A place in the log shortly before its first line of ``start`` or later: its lines are in time order."""
    lo, hi = 0, fh.seek(0, 2)
    while hi - lo > _CHUNK:
        mid = (lo + hi) // 2
        fh.seek(mid)
        times = (_time_of(line) for line in fh.read(_CHUNK).decode("utf-8", errors="replace").splitlines()[1:])
        at = next((t for t in times if t is not None), None)
        if at is None or at >= start:
            hi = mid
        else:
            lo = mid
    return lo


def _time_of(line: str) -> Optional[float]:
    stamp = _STAMP.match(line)
    try:
        return datetime.strptime(stamp.group(1), "%Y-%m-%d %H:%M:%S").timestamp() if stamp else None
    except ValueError:
        return None
