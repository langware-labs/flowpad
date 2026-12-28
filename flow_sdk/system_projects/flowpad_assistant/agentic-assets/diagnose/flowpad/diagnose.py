"""The generic Flowpad diagnose -- the mechanical checks of the flow-diagnose catalog, no LLM.

Each check answers findings; the status is the worst of them. Ids are the catalog's
(``.claude/skills/flow-diagnose/references/catalog.md``) where one matches. It changes nothing:
repairing is the Diagnose button's agent step, which reads this diagnosis as its starting point.
The runner adds the environment and log tails, so this answers only what it found.
"""

from __future__ import annotations

import asyncio
import re
import shutil
from pathlib import Path

from flow_sdk.diagnose import DiagnosisFinding, DiagnosisSpec, DiagnosisStatus, FlowContextSpec, progress
from flow_sdk.diagnose.baseline import LogTail, hide_personal, log_tails, newest_boot_log, redact, tail

#: Below this much free disk under ~/.flow the DB and logs start failing to write.
LOW_DISK_BYTES = 1 << 30
#: Below this much available memory (or this share of it) the machine pages and the window freezes.
#: The amount counts only up to half the machine: a 2 GB cloud box with most of it free is not low.
LOW_MEMORY_BYTES = 1536 << 20
LOW_MEMORY_SHARE = 0.10
#: A page file / swap this full means the machine is already paging hard.
HIGH_SWAP_PERCENT = 90
#: Renderer hangs within one hour that make a restart loop, not a one-off.
HANG_LOOP_PER_HOUR = 3
#: The server log kept around one freeze: from this long before it to this long after, and at most
#: this many lines on each side of it (the ones nearest the freeze).
FREEZE_LOG_BEFORE_S = 120
FREEZE_LOG_AFTER_S = 30
FREEZE_LOG_LINES = (150, 50)
#: How many of the newest freezes get their log window attached.
FREEZE_LOGS = 3
#: The different errors one finding quotes, newest last.
MAX_ERRORS = 5
_ERROR_LINE = re.compile(r"\b(ERROR|CRITICAL)\b|Traceback \(most recent call last\)")


def check_backend(settings) -> list[DiagnosisFinding]:
    from flow_sdk.server.launch import check_server_health

    progress("checking the backend")
    if not settings.server_json_path.exists():
        return [
            DiagnosisFinding(
                id="A3",
                severity="error",
                title=f"Instance '{settings.instance_name}' is not running",
                detail="There is no server.json for this instance. Start Flowpad (or `flow start`).",
                evidence=str(settings.server_json_path),
            )
        ]
    # The monitor's own probe: it carries the cookie-gate header a gated instance requires.
    if check_server_health(settings.port):
        return []
    return [
        DiagnosisFinding(
            id="A2",
            severity="error",
            title="The backend does not answer its health check",
            detail="Flowpad's backend is not responding. Restart Flowpad.",
            evidence=f"http://127.0.0.1:{settings.port}/health/status",
        )
    ]


def check_lock(settings) -> list[DiagnosisFinding]:
    from flow_sdk.pid_probe import pid_is_alive
    from flow_sdk.singleton_lock import is_held, read_pid

    progress("checking the server lock")
    pid = read_pid(settings.server_pid_path)
    # A stop or a crash leaves server.lock and server.pid behind, harmless by contract
    # (``singleton_lock.release``): only a lock still HELD for a process that is gone blocks a start.
    if pid is None or pid_is_alive(pid) or not is_held(settings.server_lock_path):
        return []
    return [
        DiagnosisFinding(
            id="A2.lock",
            severity="error",
            title="A stale server lock is left by a process that is gone",
            detail=f"server.lock belongs to PID {pid}, which is not running; it can block startup.",
            evidence=str(settings.server_lock_path),
        )
    ]


def check_disk(settings) -> list[DiagnosisFinding]:
    progress("checking free disk")
    try:
        free = shutil.disk_usage(settings.flow_home).free
    except OSError:
        return []
    if free >= LOW_DISK_BYTES:
        return []
    return [
        DiagnosisFinding(
            id="A2.disk",
            severity="error",
            title="The disk is almost full",
            detail=f"Only {free // (1 << 20)} MB free where Flowpad keeps its data.",
            evidence=str(settings.flow_home),
        )
    ]


def memory_verdict(available: int, total: int, swap_percent: float = 0.0) -> str | None:
    """The finding severity for this much available memory and swap use, or None when it is enough."""
    if total <= 0:
        return None
    if available < min(LOW_MEMORY_BYTES, total // 2) or available / total < LOW_MEMORY_SHARE:
        return "error"
    if swap_percent >= HIGH_SWAP_PERCENT:
        return "warning"
    return None


def check_resources(_settings) -> list[DiagnosisFinding]:
    """Memory, page file and what holds it: a machine out of memory freezes the window (2026-12-01)."""
    import time

    import psutil

    progress("checking memory")
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()  # on Windows: the page file, not Electron's commit numbers
    severity = memory_verdict(vm.available, vm.total, sw.percent if sw.total else 0.0)
    procs = []
    for p in psutil.process_iter(["name", "memory_info"]):
        mem = p.info.get("memory_info")
        if mem is not None:
            procs.append((mem.rss, p.info.get("name") or "?"))
    procs.sort(reverse=True)
    gb = lambda n: f"{n / (1 << 30):.1f} GB"  # noqa: E731
    top = ", ".join(f"{name} {gb(rss)}" for rss, name in procs[:5])
    uptime_h = (time.time() - psutil.boot_time()) / 3600
    detail = (
        f"Available {gb(vm.available)} of {gb(vm.total)}; page file/swap used {gb(sw.used)} of {gb(sw.total)}; "
        f"machine up {uptime_h:.0f} h. Biggest processes: {top}."
    )
    if severity is None:
        return [
            DiagnosisFinding(id="A5.memory", severity="info", title="Memory is sufficient right now", detail=detail)
        ]
    return [
        DiagnosisFinding(
            id="A5.memory_low",
            severity=severity,
            title="The computer is low on memory",
            detail=detail + " Close apps that are not in use; the Flowpad window freezes when memory runs out.",
        )
    ]


def summarize_renderer_failures(reports: list[dict], now: float, window_s: float = 24 * 3600) -> dict | None:
    """The hang reports of the last ``window_s``: count, worst hour, page visibility, lowest free memory."""
    from datetime import datetime

    hangs = []
    for r in reports:
        if r.get("kind") != "hang":
            continue
        try:
            at = datetime.fromisoformat(str(r["at"]).replace("Z", "+00:00")).timestamp()
        except (KeyError, ValueError):
            continue
        if now - at <= window_s:
            hangs.append((at, r))
    if not hangs:
        return None
    hangs.sort(key=lambda h: h[0])
    times = [at for at, _ in hangs]
    worst_hour = max(sum(1 for t in times if 0 <= t - start < 3600) for start in times)
    free = [r.get("systemMemory", {}).get("free") for _, r in hangs if isinstance(r.get("systemMemory"), dict)]
    free = [f for f in free if isinstance(f, (int, float))]
    pages = [((r.get("visibility") or {}).get("page")) for _, r in hangs]
    return {
        "hangs": hangs,
        "count": len(hangs),
        "worst_hour": worst_hour,
        "first": hangs[0][1]["at"],
        "last": hangs[-1][1]["at"],
        "min_free_mb": round(min(free) / 1024) if free else None,  # systemMemory is in KB
        "hidden_pages": sum(1 for p in pages if p == "hidden"),
        "unknown_visibility": sum(1 for p in pages if p is None),
    }


def freeze_line(report: dict) -> str:
    """One freeze in one line, from what its report holds: where, the window's memory in and out of
    RAM, the terminals loaded, the terminal that printed most, and where the page was stuck."""
    from urllib.parse import urlsplit

    mb = lambda kb: f"{kb / 1024:.0f} MB"  # noqa: E731
    parts = [str(report.get("at")), urlsplit(str(report.get("url") or "")).path or "?"]
    if page := (report.get("visibility") or {}).get("page"):
        parts.append(f"page {page}")
    mem = report.get("rendererMemory") or {}
    if isinstance(mem.get("inRamKB"), (int, float)):
        out = mem.get("outOfRamKB")
        parts.append(f"window {mb(mem['inRamKB'])} in RAM" + (f", {mb(out)} out of RAM" if isinstance(out, (int, float)) else ""))
    seen = (report.get("flowpad") or {}).get("page") or {}
    if "terminals" in seen:
        parts.append(f"{seen['terminals']} terminals loaded (~{seen.get('terminalBufferMB', '?')} MB of buffers)")
    printed = report.get("terminalOutput") or {}
    if printed and "error" not in printed:
        shell, n = max(printed.items(), key=lambda kv: kv[1])
        parts.append(f"terminal {shell[:8]} printed {n / 1024:.0f} KB in the minute before")
    if isinstance(stack := report.get("jsCallStack"), str) and stack.strip():
        parts.append("stuck at " + stack.strip().splitlines()[0].strip())
    return "; ".join(parts)


def mostly_out_of_ram(report: dict) -> bool:
    """The window had more memory out of RAM than in it: it stalls when it runs again."""
    mem = report.get("rendererMemory") or {}
    inside, outside = mem.get("inRamKB"), mem.get("outOfRamKB")
    return isinstance(inside, (int, float)) and isinstance(outside, (int, float)) and outside > inside


def log_around(folder: Path, at: float) -> LogTail | None:
    """The server log lines around ``at`` (local time, as the log writes it), from the boot log that
    was being written then: the newest one started before it (``27Dec2026_19_03_33.log`` is named for
    its start). Read line by line: a boot log can be hundreds of MB."""
    from datetime import datetime

    started: list[tuple[float, Path]] = []
    try:
        for p in folder.iterdir():
            try:
                started.append((datetime.strptime(p.stem, "%d%b%Y_%H_%M_%S").timestamp(), p))
            except ValueError:
                continue  # a side file, not a boot log
    except OSError:
        return None
    log = max(((t, p) for t, p in started if t <= at), default=(0, None))[1]
    if log is None:
        return None
    stamp = lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
    first, moment, last = stamp(at - FREEZE_LOG_BEFORE_S), stamp(at), stamp(at + FREEZE_LOG_AFTER_S)
    before: list[str] = []
    after: list[str] = []
    lines = before
    inside = False
    with log.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            # A line dated the way the logger writes ("2026-12-27 19:03:33"); any other continues the one
            # before -- a traceback, or a boot line with its own UTC stamp ("2026-12-27T17:03:33Z [boot]").
            if line[:4].isdigit() and line[10:11] == " ":
                if line[:19] > last:
                    break
                inside = line[:19] >= first
                lines = before if line[:19] <= moment else after
            if inside:
                lines.append(hide_personal(redact(line.rstrip("\n"))))
    kept = [*before[-FREEZE_LOG_LINES[0] :], *after[: FREEZE_LOG_LINES[1]]]
    return LogTail(file=f"{log} around {stamp(at)}", lines=kept) if kept else None


def freeze_reports(settings) -> tuple[Path, list[dict]]:
    """The desktop's newest window-failure reports (``~/.flow/logs/main_desktop/renderer-failures``) and their folder."""
    import json

    folder = Path(settings.flow_home) / "logs" / "main_desktop" / "renderer-failures"
    reports = []
    for f in sorted(folder.glob("*.json"))[-30:] if folder.is_dir() else []:
        try:
            reports.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return folder, reports


def freeze_logs(settings) -> list[LogTail]:
    """The server log around each of the newest freezes of the last day."""
    import time

    s = summarize_renderer_failures(freeze_reports(settings)[1], time.time())
    tails = [log_around(settings.logs_dir / "server", at) for at, _ in (s["hangs"][-FREEZE_LOGS:] if s else [])]
    return [t for t in tails if t is not None]


def check_renderer_failures(settings) -> list[DiagnosisFinding]:
    """The desktop's hang reports (``~/.flow/logs/main_desktop/renderer-failures``): the window freezing
    and being restarted is invisible to the server log, so read what the shell recorded."""
    import time

    progress("reading window freeze reports")
    folder, reports = freeze_reports(settings)
    s = summarize_renderer_failures(reports, time.time())
    if s is None:
        return []
    detail = f"{s['count']} freeze(s) between {s['first']} and {s['last']}; up to {s['worst_hour']} within one hour."
    if s["min_free_mb"] is not None:
        detail += f" Lowest free memory at a freeze: {s['min_free_mb']} MB."
    if s["hidden_pages"]:
        detail += f" {s['hidden_pages']} happened while the page was hidden (window covered)."
    if swapped := sum(1 for _, r in s["hangs"] if mostly_out_of_ram(r)):
        detail += (
            f" At {swapped} of them most of the window's memory was out of RAM:"
            " free memory at that moment does not rule memory out."
        )
    detail += "".join(f"\n- {freeze_line(r)}" for _, r in s["hangs"])
    return [
        DiagnosisFinding(
            id="G18.renderer_hangs",
            severity="error" if s["worst_hour"] >= HANG_LOOP_PER_HOUR else "warning",
            title=f"The Flowpad window froze and was restarted {s['count']} time(s) in the last day",
            detail=detail,
            evidence=str(folder),
        )
    ]


def check_ui_bundle(_settings) -> list[DiagnosisFinding]:
    import flow_sdk

    progress("checking the UI bundle")
    package = Path(flow_sdk.__file__).parent
    assets = package / "server" / "static" / "assets"
    if not assets.is_dir() or (package.parent / "ui").is_dir():
        # A source checkout serves the UI from Vite; only an installed wheel must carry the bundle.
        return []
    if any(assets.glob("*.js")):
        return []
    return [
        DiagnosisFinding(
            id="B5",
            severity="error",
            title="The installed UI bundle is empty",
            detail="The package was built without its UI; reinstall Flowpad.",
            evidence=str(assets),
        )
    ]


async def check_hub() -> list[DiagnosisFinding]:
    from flow_sdk.cli.auth.hub_login import hub_auth_available
    from flow_sdk.cloud_client.transport.hub_http import get_info, hub_base_url

    progress("checking the hub and sign-in")
    hub = hub_base_url()  # None when no hub is configured, and in Local privacy mode
    if not hub:
        return []
    out: list[DiagnosisFinding] = []
    if await get_info() is None:
        out.append(
            DiagnosisFinding(
                id="C6",
                severity="warning",
                title="The hub is unreachable",
                detail="Sharing, sync and messages wait until it is back; local work is unaffected.",
                evidence=hub,
            )
        )
    if not hub_auth_available():  # keychain-safe: a background sweep never prompts
        out.append(DiagnosisFinding(id="C6.signed_out", severity="warning", title="Not signed in to the hub"))
    return out


def errors_in(lines: list[str]) -> list[str]:
    """The different errors in ``lines``, oldest first; a traceback is said by the exception that ends it."""
    out: list[str] = []
    in_traceback = False
    for line in lines:
        if "Traceback (most recent call last)" in line:
            in_traceback = True
        elif in_traceback:
            if line.strip() and not line[0].isspace():
                in_traceback = False
                out.append(line)
        elif _ERROR_LINE.search(line):
            out.append(line)
    return list(dict.fromkeys(out))


def check_logs(settings) -> list[DiagnosisFinding]:
    progress("reading recent errors")
    newest = newest_boot_log(settings.logs_dir / "server")
    if newest is None:
        return []
    errors = errors_in(tail(newest, 400))  # tail() redacts
    if not errors:
        return []
    return [
        DiagnosisFinding(
            id="log.errors",
            severity="warning",
            title=f"{len(errors)} different error(s) in the recent server log",
            detail="\n".join(e[:500] for e in errors[-MAX_ERRORS:]),
            evidence=str(newest),
        )
    ]


def check_network_errors(settings) -> list[DiagnosisFinding]:
    """The hub calls the running backend saw fail, with how often and when."""
    import json
    import urllib.request

    progress("reading failed hub calls")
    url = f"http://127.0.0.1:{settings.port}/api/v1/network-errors"
    try:
        with urllib.request.urlopen(url, timeout=2.0) as answer:  # noqa: S310 — this instance's own backend
            entries = json.load(answer)["data"]["entries"]
    except Exception:  # noqa: BLE001 — no backend to ask is check_backend's finding, not this one's
        return []
    return failed_calls_finding(entries, url)


def failed_calls_finding(entries: list[dict], url: str) -> list[DiagnosisFinding]:
    """One finding for the failed hub calls: a fact for the reader, and a problem once the rules in
    ``cloud_client/network_error_rules`` showed one to the user -- that call is what they are reporting."""
    import time

    if not entries:
        return []
    shown = next((e for e in reversed(entries) if e.get("shown")), None)
    calls: dict[str, tuple[int, float]] = {}  # the call -> (times, last failed at)
    for e in entries:
        call = f"{e['method']} {e['path']} {e['status']}"
        calls[call] = (calls.get(call, (0, 0.0))[0] + 1, e["at"])
    lines = [
        f"{call} x{count}, last {time.strftime('%Y-%m-%d %H:%M', time.localtime(at))}"
        for call, (count, at) in sorted(calls.items(), key=lambda c: -c[1][0])[:10]
    ]
    return [
        DiagnosisFinding(
            id="hub.failed_calls",
            severity="warning" if shown else "info",
            title=(
                f"A cloud request failed: {shown['method']} {shown['path']} {shown['status']}"
                if shown
                else f"{len(entries)} hub call(s) failed since Flowpad started"
            ),
            detail="\n".join(lines),
            evidence=url,
        )
    ]


def _problems(findings: list[DiagnosisFinding]) -> list[DiagnosisFinding]:
    """An "info" finding is a fact the report carries; it does not make Flowpad unhealthy."""
    return [f for f in findings if f.severity != "info"]


def _status(findings: list[DiagnosisFinding]) -> DiagnosisStatus:
    findings = _problems(findings)
    if any(f.severity == "error" for f in findings):
        return DiagnosisStatus.NEEDS_ACTION
    if findings:
        return DiagnosisStatus.INFORMATIONAL
    return DiagnosisStatus.OK


async def diagnose(ctx: FlowContextSpec) -> DiagnosisSpec:
    from flow_sdk.instance_settings import get_instance_settings

    settings = get_instance_settings()
    local = (
        check_backend,
        check_lock,
        check_disk,
        check_resources,
        check_ui_bundle,
        check_logs,
        check_renderer_failures,
        check_network_errors,
    )
    # The hub's answer and the backend's are both waits on the network: take them together.
    hub, around, *rest = await asyncio.gather(
        check_hub(), asyncio.to_thread(freeze_logs, settings), *(asyncio.to_thread(check, settings) for check in local)
    )
    findings = [f for found in (*rest, hub) for f in found]
    problems = _problems(findings)
    worst = next((f for f in problems if f.severity == "error"), problems[0] if problems else None)
    return DiagnosisSpec(
        status=_status(findings),
        title=worst.title if worst else "Flowpad looks healthy",
        summary=(
            "; ".join(f.title for f in problems)
            if problems
            else "The backend answers, the hub is reachable and the recent logs hold no errors."
        ),
        symptoms=ctx.user_report,
        findings=findings,
        # Beside the usual tails: a freeze from hours ago is long gone from a log's last lines.
        logs=[*log_tails(), *around] if around else [],
    )
