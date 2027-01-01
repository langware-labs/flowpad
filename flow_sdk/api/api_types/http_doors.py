"""The names every HTTP door of this machine agrees on. Stdlib only: the static dev server
(``server/dev_front.py``) needs them before it listens, without the hub client or the specs."""

from __future__ import annotations

# RFC 7230 §6.1 hop-by-hop headers — never forwarded end-to-end, either direction.
HOP_BY_HOP: frozenset[bytes] = frozenset(
    {
        b"connection",
        b"keep-alive",
        b"proxy-authenticate",
        b"proxy-authorization",
        b"te",
        b"trailer",
        b"trailers",
        b"transfer-encoding",
        b"upgrade",
        b"proxy-connection",
    }
)

#: The two audiences a project's web apps are served to. A placement has AT MOST ONE endpoint of each —
#: its proxy for that audience — and every web app of the project is a ROUTE of one of them.
WEB_AUDIENCES: tuple[str, ...] = ("admin", "app")

__all__ = ["HOP_BY_HOP", "WEB_AUDIENCES"]
