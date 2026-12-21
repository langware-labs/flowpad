"""0.2.302 — an authored message channel states its capabilities.

Runs once on upgrade: ``migration_2026_12_channel_capabilities``. The loader now refuses a message channel
class with no ``capabilities`` value; without this pass a channel written in a project before this release
stops loading. Approved by the owner on 2026-12-21. Idempotent — a converted instance reports zeros.

Entry point: ``run()``.
"""

from __future__ import annotations


def run() -> dict[str, int]:
    from flow_sdk.migrations import migration_2026_12_channel_capabilities

    report = migration_2026_12_channel_capabilities.migrate(dry_run=False)
    for line in report.lines():
        print(line)  # noqa: T201 — migration output is user-facing
    return {
        "channels_converted": len(report.converted),
        "channels_unconverted": sum(len(p) for p in report.unconverted.values()),
    }
