"""No driver times itself. A read's and a send's limit, the Stop and the cap on how many run at once are
the engine's (``ingest/read_run.py``), declared by the driver as ``limits`` in its manifest. A driver's own
``wait_for`` or a semaphore shared across calls is a second clock the Stop cannot see — the agent driver's
were, until they moved into the manifest. A fan-out gate made inside one call stays a transport detail."""
from __future__ import annotations

import ast
from pathlib import Path

import flow_sdk

DRIVERS = Path(flow_sdk.__file__).parent / "system_projects/flowpad_assistant/agentic-assets/data_driver"


def _clocks(tree: ast.Module) -> list[str]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name in {"wait_for", "timeout"} and "asyncio" in ast.unparse(node.func):
                found.append(f"{ast.unparse(node.func)} at line {node.lineno}")
    # A semaphore made at module or class level outlives the call: it is a pool of the driver's own.
    for scope in [tree, *(n for n in tree.body if isinstance(n, ast.ClassDef))]:
        for stmt in scope.body:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and "Semaphore(" in ast.unparse(stmt):
                found.append(f"a shared semaphore at line {stmt.lineno}")
    return found


def test_no_driver_holds_its_own_deadline_or_pool():
    offenders = {
        str(path.relative_to(DRIVERS)): clocks
        for path in DRIVERS.rglob("*.py")
        if "tests" not in path.parts and (clocks := _clocks(ast.parse(path.read_text())))
    }
    assert not offenders, f"declare `limits` in data_driver.json instead: {offenders}"
