"""``McpSpec`` — one MCP server, in the ONE shape every harness projects from.

This is deliberately **not** the ``MCP_SERVER`` entity. That row records a
*definition site* (``source_file`` / ``json_path`` / ``format`` / ``scope``) —
the handle a control phase would need to edit a vendor's own config file, and
meaningless to a worker. ``McpSpec`` carries only what a worker needs in order
to launch or dial the server, so it can be attached to a process and rendered
into whichever channel that process's harness accepts.

Attaching takes a SPEC, never a definition site: nothing here ever writes into
Claude's or Codex's config files, and the indexer stays read-only.

``extra="forbid"`` is inherited from ``DataSpec`` and is the point — a
misspelled key must fail loudly rather than boot a worker that silently lacks
its tools. The corollary is that ``from_record`` PROJECTS field by field: a
real-world config entry may carry ``timeout`` / ``disabled`` / ``alwaysAllow``,
and this type is FlowPad's normalized subset, not a passthrough.

Stdlib + pydantic only, like the rest of ``data_spec`` — ``spec.py`` must stay
importable from ``flow_sdk/builtin/*`` with no cycle.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar, Iterable, Mapping

from flow_sdk.schema.data_spec._types import NonBlank
from flow_sdk.schema.data_spec.spec import DataSpec

#: ``stdio`` launches ``command``+``args``; ``http``/``sse`` dial ``url``.
STDIO = "stdio"
REMOTE_TRANSPORTS = ("http", "sse")

#: A ``${VAR}`` (or ``${VAR:-default}``) reference, as Claude/Codex expand them
#: in their MCP configs. A reference is a NAME, never a value.
VAR_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-[^}]*)?\}")


def var_refs(*texts: str) -> set[str]:
    """Every ``${VAR}`` name referenced in ``texts``."""
    out: set[str] = set()
    for text in texts:
        out.update(VAR_REF.findall(text or ""))
    return out


def derive_credential(refs: Iterable[str], credentials: Mapping[str, Iterable[str]]) -> str:
    """The ONE credential whose vars cover every ``${VAR}`` a server references, else ``""``.

    Nothing referenced → no credential; two credentials that both cover the set
    → ambiguous, so none (a guess would inject the wrong key).
    """
    wanted = set(refs)
    if not wanted:
        return ""
    matches = [name for name, names in credentials.items() if wanted <= set(names)]
    return matches[0] if len(matches) == 1 else ""


class McpSpec(DataSpec):
    """The launch payload for one MCP server. Frozen: it is a value."""

    main_file: ClassVar[str | None] = "mcp.json"

    spec_kind: ClassVar[str] = "mcp.server"

    name: NonBlank
    transport: str = STDIO
    command: str = ""
    args: list[str] = []
    env: dict[str, str] = {}
    url: str = ""
    #: Remote servers' HTTP headers, as written — ``${VAR}`` stays a reference.
    headers: dict[str, str] = {}
    #: The project/user credential whose variables this server's ``${VAR}``s
    #: name (same meaning as ``data_driver.json`` ``auth.credential``). At
    #: launch its values are put in the process ENV, never into a config.
    credential: str = ""
    #: A server whose CODE ships inside this asset — a path RELATIVE to the asset
    #: folder (``server.py``). Relative is the whole point: the folder travels
    #: with its agent over git, so an absolute path would be wrong on arrival.
    #: The filesystem utility ``resolve_mcp_spec`` resolves it against the
    #: containing asset, for both Entity and process-attachment callers.
    #: Empty ⇒ this server is a command or a url, not bundled.
    entrypoint: str = ""

    @property
    def is_bundled(self) -> bool:
        """True when the server's code lives in the asset folder."""
        return bool(self.entrypoint)

    @property
    def referenced_vars(self) -> set[str]:
        """Every ``${VAR}`` in url / headers / env / command / args. Not cached: ``model_copy``
        carries a cached value over, so a copy with a new url would report the old refs."""
        return var_refs(self.url, self.command, *self.args, *self.headers.values(), *self.env.values())

    @property
    def is_remote(self) -> bool:
        return self.transport in REMOTE_TRANSPORTS or (bool(self.url) and not self.command)

    @classmethod
    def from_record(cls, rec: Any) -> "McpSpec | None":
        """Project an indexed ``MCP_SERVER`` row, or ``None`` if unprojectable.

        Two deliberate choices:

        * **No ``worker_type`` filter.** That field records which config file
          the row was READ from, not which worker may use it — a server defined
          in ``.cursor/mcp.json`` launches perfectly well under Claude. Only
          projectability is checked here.
        * **A claude.ai cloud connector is unprojectable.** Its on-disk form is
          a name in ``claudeAiMcpEverConnected`` with no command and no url (the
          credentials live in the cloud), so there is nothing to hand a worker.
        """
        fields = ("command", "url", "transport", "args", "env", "headers", "credential")
        return cls.from_body(getattr(rec, "name", ""), {f: getattr(rec, f, None) for f in fields})

    @classmethod
    def from_body(cls, name: Any, body: Any) -> "McpSpec | None":
        """One vendor server entry (an ``mcpServers`` value: ``type``/``transport``, ``command``, ``args``,
        ``env``, ``url``, ``headers``) as an ``McpSpec``, or ``None`` when it has no name or nothing to launch."""
        if not isinstance(body, Mapping):
            return None
        name = str(name or "").strip()
        command = str(body.get("command") or "").strip()
        url = str(body.get("url") or "").strip()
        if not name or (not command and not url):
            return None
        transport = str(body.get("type") or body.get("transport") or "").strip()

        def strings(value: Any) -> dict[str, str]:
            return {str(k): str(v) for k, v in value.items()} if isinstance(value, Mapping) else {}

        return cls(
            name=name,
            transport=transport or ("http" if url and not command else STDIO),
            command=command,
            args=[str(a) for a in body.get("args") or []],
            env=strings(body.get("env")),
            url=url,
            headers=strings(body.get("headers")),
            credential=str(body.get("credential") or "").strip(),
        )
