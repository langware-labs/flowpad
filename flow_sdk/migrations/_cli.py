"""The command line a report-returning migration shares: ``--apply`` / ``--dry-run`` plus its one scope flag.

``run`` is the migration's own ``lift`` / ``migrate`` (sync or async); it returns a report with
``dry_run`` and ``lines()``. The report comes back so the caller picks its exit code.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import logging
from pathlib import Path
from typing import Any, Callable, Literal


def report_cli(
    argv: list[str] | None,
    description: str,
    logger: logging.Logger,
    run: Callable[..., Any],
    *,
    scope: Literal["force", "root"],
    summary: Callable[[Any], str] = lambda report: "",
) -> Any:
    """Parse, run and log. ``scope`` is ``"force"`` (run even if already run) or ``"root"`` (walk only these)."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--apply", action="store_true", help="Apply changes (default: dry-run).")
    parser.add_argument("--dry-run", action="store_true", help="Report only (the default).")
    if scope == "force":
        parser.add_argument("--force", action="store_true", help="Run even if this instance already ran it.")
        scoped = lambda args: {"force": args.force}  # noqa: E731
    else:
        parser.add_argument("--root", action="append", default=None, help="Walk only this root (repeatable).")
        scoped = lambda args: {"roots": [Path(r) for r in args.root] if args.root else None}  # noqa: E731
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s", force=True)
    report = run(dry_run=not args.apply, **scoped(args))
    if inspect.isawaitable(report):
        report = asyncio.run(report)
    logger.info("%s%s", "DRY-RUN" if report.dry_run else "APPLY", summary(report))
    for line in report.lines():
        logger.info("%s", line)
    return report


__all__ = ["report_cli"]
