"""``VENDORS`` — the one table of facts about the harness vendors (four vendor CLIs, plus the
builtin ``deepagents`` package).

Fifteen sites used to each carry their own vendor→something mapping (driver
aliases, options factory, capability kinds, placement harness, dot-dirs,
pricing predicates, allow-lists in the scan routes), and they drifted: one
still listed three vendors, one comment said "can only be claude/codex/copilot".
Every consumer now reads this table.

Stdlib-only ON PURPOSE. ``fs_store/placement.py`` and ``transcript_analyzer``
must import it at module level and neither may import ``builtin``; so the table
holds strings, and classes (drivers, options, parsers) are reached by the
dotted ``package`` path from the consumer that needs them.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePath

from flow_sdk.utils.kind_registry import KindRegistry


@dataclass(frozen=True)
class Vendor:
    key: str  # driver short-id: what an agent.json writes, the cli_config key, the executable
    worker_type: str  # the persisted ``AgenticProcess.worker_type`` value
    label: str  # the vendor's own spelling — "OpenCode", not ``key.title()``
    account_noun: str  # what you sign in WITH: "Anthropic account"
    aliases: tuple[str, ...]  # every other spelling ``vendor_for`` accepts
    harness: str  # ``fs_store.placement.HarnessType`` value
    capability_kind: str  # ``CapabilityKind.<X>_CLI`` value
    dot_dir: str | None  # the vendor's home dot-dir (``vendor_for_path``); None when it has none
    session_entity_type: str | None  # entity type of a session transcript
    model_prefixes: tuple[str, ...]  # a model id with one of these prefixes is priced by this vendor
    # Declared FACTS generic machinery asks instead of branching on a key:
    hidden: bool = False  # never offered by a picker; still spawnable by ``worker_type``
    bootstrap: bool = False  # the worker of last resort for a BUILTIN process when no harness is installed
    interactive: bool = True  # has a TUI a terminal tab can host; False = headless-only
    python_module: str | None = None  # the harness is ``python -m <module>``, not a binary on PATH
    python_requires: tuple[str, ...] = ()  # DISTRIBUTIONS whose presence makes a ``python_module`` harness "installed"
    # The transcript is FlowPad's own file inside the run's records (the sessions live in a store),
    # deleted with the run: sharing one snapshots it first (AgenticProcess ``session-transcript``).
    transcript_owned_by_run: bool = False
    transcript_stems: tuple[
        str, ...
    ] = ()  # FlowPad-written transcript filename stems, when there is no dot-dir to sniff
    # Where the vendor's own installer puts the binary (``~`` and ``%VAR%`` expanded). Searched
    # after PATH: an installer edits the shell rc, which no running process re-reads, so a CLI
    # installed a moment ago is on disk long before it is on anybody's PATH.
    install_bin_dirs: tuple[str, ...] = ()
    # The tool whose ``<name>-on-path`` op installs the vendor's CLI (``readiness.installable_missing``); None: no
    # op installs it.
    install_tool: str | None = None

    @property
    def package(self) -> str:
        return f"flow_sdk.builtin.agentic_process.cli_drivers.{self.key}"


VENDORS: tuple[Vendor, ...] = (
    Vendor(
        key="claude",
        label="Claude",
        account_noun="Anthropic account",
        worker_type="claude_code",
        aliases=("claude_code_cli", "unsecured_claude"),
        harness="claude",
        capability_kind="harness.claude.cli",
        dot_dir=".claude",
        session_entity_type="claude_session",
        model_prefixes=("claude",),
        install_bin_dirs=("~/.local/bin",),
        install_tool="claude-code",
    ),
    Vendor(
        key="codex",
        label="Codex",
        account_noun="ChatGPT account",
        worker_type="codex",
        aliases=(),
        harness="agents",
        capability_kind="harness.codex.cli",
        dot_dir=".codex",
        session_entity_type="codex_session",
        model_prefixes=("gpt",),
        install_bin_dirs=("~/.local/bin", "%LOCALAPPDATA%/Programs/OpenAI/Codex/bin"),
        install_tool="codex",
    ),
    Vendor(
        key="copilot",
        label="Copilot",
        account_noun="GitHub account",
        worker_type="copilot",
        aliases=(),
        harness="copilot",
        capability_kind="harness.copilot.cli",
        dot_dir=".copilot",
        session_entity_type="copilot_session",
        model_prefixes=(),  # no price table of its own: priced by the claude table (the documented fallback)
        install_bin_dirs=("~/.local/bin",),  # $PREFIX/bin: ~/.local for a non-root user, /usr/local (on PATH) for root
        install_tool="copilot",
    ),
    Vendor(
        key="opencode",
        label="OpenCode",
        account_noun="provider account",
        worker_type="opencode",
        aliases=(),
        harness="agents",
        capability_kind="harness.opencode.cli",
        dot_dir=None,  # sessions live in a SQLite store; the streamer watches a FlowPad-written file
        session_entity_type="opencode_session",
        transcript_owned_by_run=True,
        model_prefixes=("openrouter/",),
        transcript_stems=("opencode_transcript", "session_ses_"),
        install_bin_dirs=("~/.opencode/bin",),
        install_tool="opencode",
    ),
    # LangChain's ``deepagents`` harness behind OUR runner CLI. A Python package, not a binary:
    # the builtin worker a box with nothing but an LLM endpoint still has. Headless-only and
    # never offered by a picker.
    Vendor(
        key="deepagents",
        label="Deep Agents",
        account_noun="LLM endpoint",
        worker_type="deepagents",
        aliases=(),
        harness="agents",
        capability_kind="harness.deepagents.cli",
        dot_dir=None,  # sessions are LangGraph checkpoints under the instance's deepagents_data_dir
        session_entity_type="deepagents_session",
        transcript_owned_by_run=True,
        model_prefixes=(),  # no price table of its own: priced by the claude table (the documented fallback)
        hidden=True,
        bootstrap=True,
        interactive=False,
        python_module="flow_sdk.builtin.agentic_process.cli_drivers.deepagents.runner",
        python_requires=("deepagents", "langchain-openai", "langgraph-checkpoint-sqlite"),
        transcript_stems=("deepagents_transcript",),
    ),
)

_REGISTRY: KindRegistry[Vendor] = KindRegistry(
    "worker vendor",
    aliases={alias: v.key for v in VENDORS for alias in (v.worker_type, *v.aliases)},
)
for _v in VENDORS:
    _REGISTRY.register(_v, _v.key)

VENDOR_KEYS: frozenset[str] = frozenset(_REGISTRY.kinds())


def install_bin_dirs_for(executable: str) -> tuple[str, ...]:
    """The declared install folders of the vendor whose executable this is — ``()`` for any other."""
    vendor = next((v for v in VENDORS if v.key == executable), None)
    return vendor.install_bin_dirs if vendor is not None else ()


def vendor_or_none(name: object) -> Vendor | None:
    """The vendor for any spelling (key, worker_type, alias, enum member), else None."""
    return _REGISTRY.get_or_none(name) if name is not None else None


def vendor_for(name: object) -> Vendor:
    """``vendor_or_none`` that raises ``ValueError`` — the contract every
    dispatcher (``get_driver``, ``factory``, ``driver_key``) always had."""
    try:
        return _REGISTRY.get(name)
    except KeyError as exc:
        raise ValueError(f"Unknown worker vendor: {name!r} (known: {sorted(VENDOR_KEYS)})") from exc


def default_vendor() -> Vendor:
    """The project default — ``FLOWPAD_DEFAULT_WORKER`` (any spelling), else claude.
    The env hook lets the UI vitest run the same suite under both backends."""
    return vendor_for(os.environ.get("FLOWPAD_DEFAULT_WORKER") or "claude")


def vendor_by(attr: str, value: object) -> Vendor | None:
    """Reverse lookup on one table column (``capability_kind``, ``worker_type``, …)."""
    return next((v for v in VENDORS if getattr(v, attr) == value), None)


#: Capability kinds no user-facing list may show (``Vendor.hidden``). The ROW still exists —
#: funding and the install gate are keyed on it — it is only never OFFERED.
HIDDEN_CAPABILITY_KINDS: frozenset[str] = frozenset(v.capability_kind for v in VENDORS if v.hidden)


def vendor_for_path(path: PurePath, homes: Mapping[str, PurePath] | None = None) -> Vendor | None:
    """The vendor a transcript file belongs to: the home it sits under, else a
    declared ``transcript_stems`` match — the files FlowPad itself writes for a
    vendor with no dot-dir to sniff (opencode, deepagents).

    ``homes`` is where each vendor's home really is (vendor key → directory), and it
    wins: a home can be redirected to a directory of any name, so the dot-dir in the
    path is only what is left to go on when nobody says where the homes are."""
    for v in VENDORS:
        home = (homes or {}).get(v.key)
        if home is not None and path.is_relative_to(home):
            return v
    for v in VENDORS:
        if v.dot_dir and v.dot_dir in path.parts:
            return v
    return next((v for v in VENDORS if v.transcript_stems and path.name.startswith(v.transcript_stems)), None)


__all__ = [
    "VENDORS",
    "VENDOR_KEYS",
    "Vendor",
    "HIDDEN_CAPABILITY_KINDS",
    "default_vendor",
    "vendor_by",
    "vendor_for",
    "vendor_for_path",
    "vendor_or_none",
]
