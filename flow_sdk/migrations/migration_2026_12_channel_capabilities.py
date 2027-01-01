"""One-shot migration: an authored message channel states its ``capabilities``.

A message channel now declares one ``ChannelCapabilitiesSpec`` with every field stated
(``docs/message_channels.md``), and ``load_driver`` refuses a channel class without one. The shipped drivers
were rewritten with the change; a channel a person or an agent authored in a project was not, and would stop
loading on upgrade. This pass writes the value its code already implies, so it behaves as it did.

Per ``<root>/agentic-assets/data_driver/<name>/source.py`` (every root the instance indexes), for the ONE
class extending ``MessageSource`` / ``MessageChannel`` with no ``capabilities`` of its own:

* the flags a channel no longer declares itself (``replies``, ``quotes``, ``echoes_sends``, ``files``,
  ``reactions_per_actor``, ``pages_backward``, ``identity_config_key``) are removed and their values kept;
* what the class can do is read from the methods it defines — ``fetch`` (it polls), ``events_from_webhook`` /
  ``events_from_request`` (it is pushed to), ``bus_topics``, ``open``, ``react`` + ``unreact``, ``mark_read``,
  ``verify``, ``choices`` / ``choices_for``, ``permalink``;
* what the code cannot say keeps the old default: a new message may be sent, edits and deletes are never
  seen, a send comes back as a record.

The result must compile before it is written. A file this pass cannot read safely (no such class, two, a
syntax error, a class that takes calls) is reported and left: its author declares the value. Idempotent.

Approved by the owner on 2026-12-21.

Usage (dry-run is the default; ``--apply`` writes):

    uv run -m flow_sdk.migrations.migration_2026_12_channel_capabilities --dry-run
    uv run -m flow_sdk.migrations.migration_2026_12_channel_capabilities --apply
"""

from __future__ import annotations

import argparse
import ast
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("migrate.channel_capabilities")

_CHANNEL_BASES = ("MessageSource", "MessageChannel")
_FOLDED = ("replies", "quotes", "echoes_sends", "files", "reactions_per_actor", "pages_backward", "identity_config_key")
_IMPORTS = (
    "from flow_sdk.sources.capabilities import Arrival, Calls, ChannelCapabilitiesSpec, History, Link, People, Seen, Threads\n",
    "from flow_sdk.sources.files import FileSupport\n",
)


@dataclass
class Report:
    scanned: int = 0
    dry_run: bool = True
    converted: list[str] = field(default_factory=list)
    #: "reason" -> driver paths left as they are
    unconverted: dict[str, list[str]] = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        return bool(self.converted) and not self.dry_run

    def lines(self) -> list[str]:
        verb = "would state" if self.dry_run else "stated"
        out = [f"message channels: {verb} the capabilities of {len(self.converted)} authored channel(s)."
               if self.converted else "message channels: every authored channel already states its capabilities."]
        out += [f"message channels: left {len(paths)} as is ({reason}): {', '.join(paths)}" for reason, paths in self.unconverted.items()]
        return out


def _name(node: ast.expr) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def _targets(stmt: ast.stmt) -> list[str]:
    if isinstance(stmt, ast.Assign):
        return [_name(t) for t in stmt.targets]
    return [_name(stmt.target)] if isinstance(stmt, ast.AnnAssign) and stmt.value is not None else []


def convert_text(text: str) -> tuple[str, bool]:
    """``(new text, converted)`` — ``(text, False)`` when no class here needs a capabilities value.

    Raises ``ValueError`` naming why a file cannot be converted safely."""
    tree = ast.parse(text)
    channels = [
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and any(_name(b) in _CHANNEL_BASES for b in node.bases)
        and not any("capabilities" in _targets(s) for s in node.body)
    ]
    if not channels:
        return text, False
    if len(channels) != 1:
        raise ValueError(f"{len(channels)} classes extend MessageSource without capabilities")
    cls = channels[0]
    methods = {s.name for s in cls.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if "start_call" in methods:
        raise ValueError("the channel takes calls: declare its capabilities by hand")
    lines = text.splitlines(keepends=True)

    kept: dict[str, str] = {}
    assigned: set[str] = set()
    for stmt in cls.body:
        for name in _targets(stmt):
            assigned.add(name)
            if name in _FOLDED:
                kept[name] = ast.get_source_segment(text, stmt.value) or ""
                for n in range(stmt.lineno - 1, stmt.end_lineno):
                    lines[n] = ""

    def flag(name: str, default: bool) -> bool:
        return ast.literal_eval(kept[name]) is True if name in kept else default

    polls = "fetch" in methods
    arrival = [a for a, on in (("POLL", polls), ("PUSH", bool(methods & {"events_from_webhook", "events_from_request"})), ("BUS", "bus_topics" in assigned)) if on]
    reacts = {"react", "unreact"} <= methods
    history = "NONE" if not polls else "BOTH" if flag("pages_backward", False) else "FORWARD"
    values = {
        "arrival": f"frozenset({{{', '.join('Arrival.' + a for a in arrival)}}})" if arrival else "frozenset()",
        "history": f"History.{history}",
        "threads": "Threads.QUOTE" if flag("quotes", False) else "Threads.NONE",
        "thread_read": "False",
        "send_new": "True",
        "reply": str(flag("replies", True)),
        "send_into_thread": "False",
        "recipients_max": "0",
        "people": "People.NONE",
        "files_in": str("open" in methods),
        "files_out": kept.get("files", "FileSupport()"),
        "reactions_in": "False",
        "reactions_out": str(reacts),
        "reactions_per_actor": kept.get("reactions_per_actor", "0") if reacts else "0",
        "read_marking": str({"mark_read", "writes_read_state"} <= methods),
        "edits": "Seen.NEVER",
        "deletes": "Seen.NEVER",
        "echoes_sends": str(flag("echoes_sends", True)),
        "permalink": "Link.FORMULA" if "permalink" in methods else "Link.NONE",
        "verify": str("verify" in methods),
        "picker": str(bool(methods & {"choices", "choices_for"})),
        "calls": "Calls.NONE",
        "account_key": kept.get("identity_config_key", '"address"'),
    }
    block = ["    capabilities = ChannelCapabilitiesSpec(\n", *(f"        {k}={v},\n" for k, v in values.items()), "    )\n"]

    first = cls.body[0]
    docstring = isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant) and isinstance(first.value.value, str)
    at = first.end_lineno if docstring else cls.lineno
    lines[at:at] = block

    imports = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    lines[(imports[-1].end_lineno if imports else 0):(imports[-1].end_lineno if imports else 0)] = list(_IMPORTS)

    new = "".join(lines)
    compile(new, "source.py", "exec")
    return new, True


def migrate(*, dry_run: bool = True, roots: list[Path] | None = None) -> Report:
    """State the capabilities of every authored channel under ``roots`` (the instance's when None)."""
    from flow_sdk.ingest.driver_registry import SHIPPED_ROOT
    from flow_sdk.migrations._roots import instance_roots
    from flow_sdk.migrations.migration_2026_09_source_families import driver_files

    report = Report(dry_run=dry_run)
    shipped = SHIPPED_ROOT.resolve()
    seen: set[str] = set()
    for root in roots if roots is not None else instance_roots():
        for path in driver_files(Path(root), shipped):
            key = str(path.resolve())
            if key in seen:
                continue
            seen.add(key)
            report.scanned += 1
            try:
                new, converted = convert_text(path.read_text(encoding="utf-8"))
            except (OSError, SyntaxError, ValueError) as exc:
                report.unconverted.setdefault(f"{type(exc).__name__}: {exc}", []).append(key)
                continue
            if not converted:
                continue
            report.converted.append(key)
            if not dry_run:
                path.write_text(new, encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="report what would change (the default)")
    group.add_argument("--apply", action="store_true", help="write the changes")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for line in migrate(dry_run=not args.apply).lines():
        logger.info(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
