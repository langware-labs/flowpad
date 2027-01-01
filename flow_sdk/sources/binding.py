"""``SourceBinding`` — everything a source class needs to become one configured source.

The single constructor argument, on every altitude: the runtime builds it from a
``DataSource`` row, a host receives it in its ``open`` frame, a test builds it by hand.
``config`` is the row's provider-opaque configuration, already coerced by the manifest's
field types and never carrying a secret; secrets arrive in ``credentials``.
"""

from __future__ import annotations

from typing import Any, ClassVar, Optional

from pydantic import Field

from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.sources.credentials import ResolvedSecrets


class Persona(DataSpec):
    """The display identity a source posts under, resolved by the application (an agent's name
    and emoji). A provider that cannot honour a field ignores it; empty means say nothing — never
    a placeholder, because a post under a made-up name is worse than one under the app's own."""

    spec_kind: ClassVar[str] = "source.persona"

    name: str = ""
    #: A provider-ready icon name (Slack: ``:speech_balloon:``).
    icon: str = ""


class ActingAgent(DataSpec):
    """An agent a source's requests to the application's hub are made as: its id, and the id of the Identity the hub
    knows it by."""

    agent_id: str
    identity_id: str


class SourceBinding(DataSpec):
    spec_kind: ClassVar[str] = "source.binding"

    source_id: str = ""
    name: str = ""
    account_key: str = ""
    #: Every name the row's own account answers to on this source (``DataSource.account_identities``).
    account_identities: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)
    credentials: ResolvedSecrets = Field(default_factory=ResolvedSecrets)
    #: Who this row posts as, when the application knows.
    persona: Persona = Field(default_factory=Persona)
    #: The agent this row's requests are made as, when the application says (``speaks_as_agent`` drivers).
    acting_as: Optional[ActingAgent] = None
    #: A per-row page size, when the row overrides the class default.
    page_size: Optional[int] = Field(default=None, ge=1)
    #: The ``FLOW_INSTANCE`` a source belongs to; a host resolves its own backend from it.
    instance: str = ""
    #: Pull only: a write to the remote (``ByteStore.write``/``delete``, ``Mutable``) is refused before
    #: any I/O. The row's ``read_only``; a source honours it, the machinery never writes through it.
    read_only: bool = False
    #: The source hosts datasets' rows (``DataSource.datasets()``): a folder of its own it does not find
    #: yet is made on the first write, not a setup problem.
    holds_rows: bool = False
    #: How many times a request waits out a rate limit before failing (``http.request(source=...)``).
    #: The row's ``rate_limit_retries``; 0 = fail at once.
    rate_limit_retries: int = Field(default=0, ge=0)


__all__ = ["ActingAgent", "Persona", "SourceBinding"]
