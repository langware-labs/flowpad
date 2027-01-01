"""Static byte-serving for app folders — the one implementation.

Used by a ``static`` ServiceEndpoint (``server/routes/service_endpoint.py``) and
the single-file preview (``fs/serve``). It is also what gives every served page
the runtime API-origin injection, so a served app talks back to the backend that
served it — the same mechanism, local or cloud.
"""

from __future__ import annotations

import hashlib
import mimetypes
import re
from pathlib import Path
from urllib.parse import urlsplit

import anyio
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response, StreamingResponse

from flow_sdk.compute.providers.compute_provider import is_e2b_public_host
from flow_sdk.core.webapp import page_key

# An ES module must be served as JavaScript or the browser refuses to import it -- registered on the
# process-wide table (not an override here), so every static path agrees, `/sdk` included; the OS
# table alone can say text/plain (a Windows registry).
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")

# Set before the app bundle loads; ``||`` so a host that already pinned the
# override (the Electron preload) keeps winning. ``load_config.ts`` honours this
# ABOVE the compile-time ``__API_URL__`` define.
API_ORIGIN_SNIPPET = (
    "<script>globalThis.__FLOWPAD_API_URL__=globalThis.__FLOWPAD_API_URL__||window.location.origin;</script>"
)

_CHUNK_SIZE = 8192


class AppNotBuilt(HTTPException):
    """The app's serving root does not exist yet — it has not been built.

    A distinct 404 rather than a generic one: "you never ran the build" is a
    different user action from "that file isn't in this app", and the display
    shows a build CTA for the former.
    """

    def __init__(self, root: Path | str) -> None:
        super().__init__(status_code=404, detail=f"App is not built yet (no {root})")


_HEAD_OPEN = re.compile(r"<head(?:\s[^>]*)?>", re.IGNORECASE)


def _inject_after_head(html: str, snippet: str) -> str:
    """Insert ``snippet`` right after the opening ``<head …>`` — before any of the
    page's own scripts — or at the very start when there is none. Idempotent.
    Same rule as the MCP App host's ``injectHeadScript`` (ui/src/lib/mcp-app-resources.ts)."""
    if snippet in html:
        return html
    match = _HEAD_OPEN.search(html)
    at = match.end() if match else 0
    return html[:at] + snippet + html[at:]


def inject_api_origin(html: str) -> str:
    """Point the page's SDK at the backend that served it. Idempotent."""
    return _inject_after_head(html, API_ORIGIN_SNIPPET)


def inject_presence(html: str) -> str:
    """The script that keeps the page listed as a live connection of its app (``core/webapp/presence``)."""
    from flow_sdk.core.webapp.presence import script_tag  # noqa: PLC0415

    return _inject_after_head(html, script_tag())


def inject_process_id(html: str, process_id: str | None) -> str:
    """Tell a page which agentic process it is shown beside (``__FLOWPAD_PROCESS_ID__``).

    Only a well-formed UUID is ever written into the document; anything else is
    ignored, so a query string can never inject script. Placed right after
    ``<head>`` like the API origin, so it is set before the page's own scripts.
    """
    from flow_sdk.api.api_types.identifier import is_valid_uuid  # noqa: PLC0415

    if not process_id or not is_valid_uuid(process_id):
        return html
    return _inject_after_head(html, f'<script>globalThis.__FLOWPAD_PROCESS_ID__="{process_id}";</script>')


def inject_state_key(html: str, key: str | None) -> str:
    """Hand a page the state key it was opened with (``__FLOWPAD_STATE_KEY__``), the one its SDK sends on
    every call. Only a well-formed key is ever written into the document, so a query string can never
    inject script. Placed right after ``<head>`` like the API origin."""
    from flow_sdk.core.webapp.page_key import KEY_PATTERN  # noqa: PLC0415

    if not key or not KEY_PATTERN.match(key):
        return html
    return _inject_after_head(html, f'<script>globalThis.__FLOWPAD_STATE_KEY__="{key}";</script>')


def inject_base_tag(html: str, base_url: str) -> str:
    """Inject ``<base href=...>`` into ``<head>``, creating the head if needed."""
    from bs4 import BeautifulSoup  # noqa: PLC0415 — an HTML parser is not startup work

    soup = BeautifulSoup(html, "html.parser")

    head = soup.head
    if not head:
        head = soup.new_tag("head")
        if soup.html:
            soup.html.insert(0, head)
        else:
            html_tag = soup.new_tag("html")
            soup.insert(0, html_tag)
            html_tag.insert(0, head)

    if not head.find("base"):
        head.insert(0, soup.new_tag("base", href=base_url))

    # str(), not prettify(): re-indenting the whole document to insert one tag
    # is work nobody asked for, and its whitespace rewriting reaches inside
    # <pre> and inline <script> where it can change what the page means.
    return str(soup)


def resolve_within(root: Path, sub_path: str) -> Path:
    """Resolve *sub_path* under *root*, refusing anything that escapes it.

    The URL layer decodes ``..%2F..`` into literal ``..`` segments before it
    reaches us, so this resolve-then-compare is the only defense.
    """
    root = root.resolve()
    candidate = (root / Path(sub_path or "")).resolve()
    if candidate != root and root not in candidate.parents:
        raise HTTPException(status_code=403, detail="Invalid file path")
    return candidate


def _etag(file_path: Path) -> str:
    """Validator derived from stat, not content.

    Hashing the bytes meant reading the entire file on every request — including
    the requests we then answer 304, i.e. paying full I/O to say "nothing
    changed". mtime+size is what Starlette's own FileResponse uses.
    """
    stat = file_path.stat()
    return hashlib.md5(f"{stat.st_mtime_ns}-{stat.st_size}".encode()).hexdigest()


def content_version(root: Path) -> str:
    """One validator for a whole served folder (paths + mtime + size of every file).

    Stamped into the app's HTML, so a host showing the app can tell its files
    changed since the frame loaded — an edit to one script included — and reload.
    A built folder is usually gitignored, so only the hardcoded denylist prunes."""
    from flow_sdk.fs_store.indexer.walk import gitignore_walk  # noqa: PLC0415

    digest = hashlib.md5()
    for _folder, _dirs, files in gitignore_walk(root, gitignore=False):
        for path in files:
            try:
                stat = path.stat()
            except OSError:
                continue
            digest.update(f"{path.relative_to(root)}:{stat.st_mtime_ns}:{stat.st_size};".encode())
    return digest.hexdigest()


async def _file_iterator(file_path: Path):
    async with await anyio.open_file(str(file_path), "rb") as f:
        while True:
            chunk = await f.read(_CHUNK_SIZE)
            if not chunk:
                break
            yield chunk


def _browser_scheme(request: Request, api_url_scheme: str | None) -> str:
    """The scheme the BROWSER used to reach us — not the one we speak.

    ``<base>`` is resolved by the browser, so it has to name the origin the
    browser is actually on. Behind any TLS-terminating proxy that is not the
    scheme on our own socket, and getting it wrong is not cosmetic: an https
    page carrying ``<base href="http://…">`` has every relative asset blocked
    as mixed content, and the app renders blank.

    Three sources, most authoritative first:

    1. ``X-Forwarded-Proto`` — the standard announcement, believed when sent.
    2. An E2B public host. Its proxy sends **no** forwarded header at all (the
       request arrives with Host, Via and X-Cloud-Trace-Context and nothing
       else), so the Host is the only surviving evidence — and every url on
       that domain is https by construction (``sandbox_public_url``).
    3. The configured scheme, else our own. The escape hatch for a deployment
       whose proxy this function cannot recognise.

    ``inject_api_origin`` solves the same problem in the browser, where it is
    free (``window.location.origin``). ``<base>`` has to be built server-side,
    which is why it needs this.
    """
    forwarded = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    if forwarded:
        return forwarded
    if is_e2b_public_host(request.headers.get("host") or ""):
        return "https"
    return api_url_scheme or request.url.scheme


#: What a built app's assets are allowed to sit in a browser cache for. An app
#: is a release; a file being iterated on is not, which is why the caller picks.
ASSET_CACHE_CONTROL = "public, max-age=3600"


async def serve_app_bytes(
    root: Path | str,
    sub_path: str | None,
    request: Request,
    *,
    fallback_index: bool = True,
    cache_control: str = ASSET_CACHE_CONTROL,
    process_id: str | None = None,
    base_url: str | None = None,
) -> Response:
    """Serve one file out of *root*, falling back to its ``index.html``.

    ``base_url``: an app served under a path needs ``<base>`` at its ROOT so its
    relative asset URLs resolve (a deep link `…/about` is a route, not a folder);
    a caller whose url already mirrors the file passes none. The API-origin
    injection is unconditional — it is what makes the page's SDK reach the
    right backend.

    ``fallback_index`` and ``cache_control`` exist for the same reason: they are
    the two places where serving ONE FILE differs from serving an APP, and both
    defaults describe the app.

    * The index fallback is what makes a client-routed app work — ``/about`` is
      not a file, it is a route the JS inside ``index.html`` handles, so an
      unknown path must still return that document. A single served file has no
      router to hand over to, so the fallback would answer a missing file with
      an unrelated page: a 404 wearing a working page's clothes.
    * An hour of caching is right for a release and wrong for a file being
      edited, where the whole point is seeing the next version.
    """
    root_path = Path(root)
    if not root_path.exists() or not root_path.is_dir():
        raise AppNotBuilt(root_path)

    requested_file = resolve_within(root_path, sub_path or "index.html")

    if not (requested_file.exists() and requested_file.is_file()):
        index_file = root_path / "index.html"
        if not fallback_index or not index_file.exists():
            return Response(status_code=404, content=f"File not found: {requested_file}")
        requested_file = index_file

    if requested_file.suffix == ".html":
        # Async read to match the asset path below: every SPA deep link lands
        # here on index.html, so a blocking read would stall the loop routinely.
        # encoding= is not optional: app HTML is UTF-8, while the default here is
        # the host's locale codepage — cp1252 on a Windows box, where a UTF-8
        # Hebrew page decodes to mojibake or dies outright on an undefined byte.
        async with await anyio.open_file(str(requested_file), "r", encoding="utf-8") as f:
            html = await f.read()
        if base_url:
            # Fragment links resolve against <base>, not the document URL.
            # Keep the app's launch context on hash navigation; relative assets
            # still resolve against the same root without inheriting its query.
            base = urlsplit(base_url)
            html = inject_base_tag(html, base._replace(query=request.url.query).geturl())
        # The document carries the same policy as its assets; without a header a
        # browser caches it heuristically and a cross-origin iframe never refetches.
        # The key this page was opened with — the one the state-key gate accepted (its own URL, or the Referer of
        # the page beside it, so a relative link keeps it) — is handed to its SDK.
        state_key = page_key.key_of(request) or request.query_params.get("state")
        html = inject_state_key(inject_process_id(inject_api_origin(inject_presence(html)), process_id), state_key)
        version = await anyio.to_thread.run_sync(content_version, root_path)
        html += f"\n<!-- flowpad-content-version: {version} -->\n"
        return HTMLResponse(content=html, headers={"Cache-Control": cache_control})

    etag = _etag(requested_file)
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304)

    mime_type, _ = mimetypes.guess_type(str(requested_file))
    response = StreamingResponse(
        content=_file_iterator(requested_file),
        media_type=mime_type or "application/octet-stream",
    )
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = cache_control
    return response


# `inject_base_tag` and `resolve_within` are deliberately absent: they are steps
# of `serve_app_bytes`, and exporting them invites a second caller to assemble
# its own serving path out of the pieces — the exact divergence this module was
# written to end.
__all__ = [
    "API_ORIGIN_SNIPPET",
    "AppNotBuilt",
    "inject_api_origin",
    "inject_process_id",
    "inject_state_key",
    "serve_app_bytes",
]
