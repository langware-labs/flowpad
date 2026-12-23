"""Shared fake-CLI scaffolding for the print-mode stream-worker tests.

The workers spawn a real subprocess via ``_build_spawn``; these helpers replace
that seam with a cheap ``bash -c`` script that ``printf``s canned stream-json
lines, so the tests exercise the genuine subprocess/pipe/converter path without
touching a real ``claude`` / ``copilot`` / ``codex`` binary.
"""

from __future__ import annotations

import json
import os

from flow_sdk.schema.data_spec import DataSpec


def fake_stream_argv(lines: list[dict], delay_ms: int = 0) -> list[str]:
    """A ``bash -c`` argv that emits each dict in *lines* as one stream-json
    line, optionally sleeping ``delay_ms`` ms between lines."""
    pieces: list[str] = []
    for obj in lines:
        pieces.append(f"printf '%s\\n' {json.dumps(json.dumps(obj))}")
        if delay_ms > 0:
            pieces.append(f"sleep {delay_ms / 1000:.3f}")
    return ["bash", "-c", "; ".join(pieces)]


def patch_build_spawn(monkeypatch, worker_cls, argv, env=None, stdin=None):
    """Monkeypatch ``worker_cls._build_spawn`` to return a fixed spawn tuple.

    Always returns the 3-tuple ``(argv, env, stdin)`` every worker unpacks.
    ``stdin=None`` means "no stdin payload" (the child gets DEVNULL); a string
    is written to the child's stdin pipe (all three vendors deliver the prompt
    over stdin). The stub ignores the differently-ordered ``prompt``/``context``
    positionals the worker families pass.
    """
    spawn = (argv, env or {}, stdin)

    def _stub(self, *args, **kwargs):  # noqa: ANN001
        return spawn

    monkeypatch.setattr(worker_cls, "_build_spawn", _stub, raising=True)
    return spawn


def seed_harness_capability(monkeypatch, worker_type: str, bin_dir) -> None:
    """Inject a discovered ``harness.<worker>.cli`` capability value (the CLI's
    bin FOLDER) into the discovery store, restored on test teardown."""
    from flow_sdk.core.capabilities import discovery
    from flow_sdk.core.capabilities.models import CapabilityValue

    kind = f"harness.{worker_type}.cli"
    monkeypatch.setitem(
        discovery._VALUES,
        kind,
        CapabilityValue(kind=kind, value={"path": str(bin_dir)}, spec=DataSpec.parse("fs_ref")),
    )


def suppress_on_path_binary(monkeypatch, *names: str) -> None:
    """Make these executables invisible to ``shutil.which`` — and nothing else.

    A "discovery recorded a folder but the binary is gone" test seeds an EMPTY
    bin folder and expects the spawn to fail: there is no ``<name>`` to resolve.
    But ``build_worker_spawn_env`` keeps the rest of PATH so a ``#!/usr/bin/env
    node`` shebang still resolves, and ``resolve_worker_argv0`` then resolves
    argv[0] against that full PATH. On a host that happens to ship the real CLI
    (a dev image, or this sandbox's ``/usr/bin/{codex,copilot}``) that leak
    rescues the spawn and the test stops asserting what it means to — exactly the
    CI-vs-host split these tests hit. Suppressing the executable BY NAME keeps the
    empty-folder scenario intact (the capability value is untouched) and the
    suppression narrow: every other ``which`` lookup still hits the real one.
    """
    import shutil

    targets = set(names)
    inner = shutil.which

    def _which(cmd, mode=os.F_OK | os.X_OK, path=None):
        if cmd in targets:
            return None
        return inner(cmd, mode, path)

    monkeypatch.setattr(shutil, "which", _which)


def clear_harness_capability(monkeypatch, worker_type: str) -> None:
    """Make this CLI *not installed* — no discovered value AND not on PATH.

    Dropping the discovery entry is no longer enough on its own. Resolution falls
    back to ``shutil.which`` when a kind was never swept, so on a developer's own
    machine — where the real CLI usually IS installed — deleting the key alone
    would resolve anyway and a test asserting absence would quietly stop
    asserting it. Suppressing the executable by name keeps this helper's promise
    true whatever the host has, and keeps the suppression narrow: every other
    lookup still goes to the real ``which``.
    """
    import shutil

    from flow_sdk.core.capabilities import discovery

    monkeypatch.delitem(discovery._VALUES, f"harness.{worker_type}.cli", raising=False)

    inner = shutil.which

    def _which(cmd, mode=os.F_OK | os.X_OK, path=None):
        if cmd == worker_type:
            return None
        return inner(cmd, mode, path)

    monkeypatch.setattr(shutil, "which", _which)


def write_fake_cli_stub(bin_dir, name: str, script: str = "#!/bin/sh\n"):
    """Write ``<bin_dir>/<name>`` as an executable stub; returns its path.

    The one place a fake CLI is minted, so "what an installed CLI looks like"
    (shebang, mode) has a single definition. Takes the directory rather than
    naming one, because resolution tests need several (on PATH vs. discovered).
    """
    exe = bin_dir / name
    exe.write_text(script, encoding="utf-8")
    exe.chmod(0o755)
    return exe


def make_fake_cli_bin(tmp_path, name: str):
    """Create ``<tmp_path>/nvm-bin/<name>`` as an executable stub; returns
    ``(bin_dir, exe_path)`` — the shape capability discovery records for a CLI
    that lives outside the backend's service PATH (e.g. under nvm)."""
    bin_dir = tmp_path / "nvm-bin"
    bin_dir.mkdir(exist_ok=True)
    return bin_dir, write_fake_cli_stub(bin_dir, name)
