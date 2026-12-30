"""A nano-app: ONE ``.html`` file that is a whole app -- markup, styles, script, and its own manifest.

The file alone is the app, so it can be sent, copied and embedded; it lives anywhere (no asset family,
nothing to index). It reaches Flowpad only through the browser SDK (``sdk.nano.start()``,
``ts_sdk/src/apps/nano.ts``). On this machine it is a ``WebApp`` row (``app_at``), made when somebody opens it.
What makes an ordinary page a nano-app is the manifest it carries::

    <script type="application/json" id="nano-app">{"name": "review", "title": "Review", "input": "crm.lead"}</script>
    <template data-slot="header">{{status}} · {{summary}}</template>
    <template data-slot="block">…</template>
    <main data-slot="page">…</main>

Four slots, one file: ``header`` (one line of text, filled here by ``render_header`` -- never a frame),
``block`` (inside a message or a section), ``panel`` (beside what it is about, as tall as its place: a
conversation app's tab) and ``page`` (a tab; the default, and what a bare browser shows).

An opener hands the app one thing, its state key (``flow_sdk/core/webapp/page_key.py``): the key names the app
message that carries it, or the ``app.html`` an agent shows. Both keep the same files side by side -- the app, the
value it opens on (``<input kind>.value.json``) and what it keeps (``app.saved.json``) -- read and written here.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from flow_sdk.api.api_types.identifier import adopt_entity_id, mint_uuid
from flow_sdk.fs_store.path_utils import canonical_posix_path
from flow_sdk.schema.data_spec.nano_app_spec import NanoAppData, NanoAppSpec
from flow_sdk.schema.data_spec.webapp_spec import WEBAPP_KIND
from flow_sdk.worldview.ontology import kind_matches

if TYPE_CHECKING:
    from flow_sdk.builtin.faas.micro_app import WebApp
    from flow_sdk.schema.data_spec.page_state_spec import PageState

#: A nano-app that opens on something, as it lies in its folder; the value beside it is ``<input kind>.value.json``.
APP_FILE = "app.html"
#: What the app keeps between visits (``sdk.nano``'s ``app.save``): plain JSON the app owns.
APP_SAVED_FILE = "app.saved.json"
#: The manifest's element: ``<script type="application/json" id="nano-app">``.
MANIFEST_ID = "nano-app"
_MANIFEST = re.compile(
    rf"""(<script\b[^>]*\bid\s*=\s*["']?{MANIFEST_ID}["']?[^>]*>)(.*?)(</script\s*>)""", re.IGNORECASE | re.DOTALL
)
_FIELD = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")
#: One page opened many times at once is one row: finding it and making it is one step.
_MAKING = asyncio.Lock()


class _Reader(HTMLParser):
    """One pass over the file: the manifest's text and the header template's text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.manifest: Optional[str] = None
        self.header: Optional[str] = None
        self._into: Optional[str] = None   # "manifest" | "header" while inside that element

    def handle_starttag(self, tag: str, attrs: list) -> None:
        found = dict(attrs)
        if tag == "script" and found.get("id") == MANIFEST_ID:
            self._into, self.manifest = "manifest", ""
        if tag == "template" and found.get("data-slot") == "header":
            self._into, self.header = "header", ""

    def handle_endtag(self, tag: str) -> None:
        if (tag == "script" and self._into == "manifest") or (tag == "template" and self._into == "header"):
            self._into = None

    def handle_data(self, data: str) -> None:
        if self._into == "manifest":
            self.manifest = (self.manifest or "") + data
        elif self._into == "header":
            self.header = (self.header or "") + data


@lru_cache(maxsize=8)   # a post reads the same file as its manifest and as its header
def _read(html: str) -> _Reader:
    reader = _Reader()
    reader.feed(html)
    return reader


def read_nano_app(html: str) -> Optional[NanoAppSpec]:
    """The nano-app ``html`` is, or None for an ordinary page (no manifest). A manifest that is not a JSON
    object with a ``name`` raises ``ValueError``: a nano-app that cannot say what it is must not pass silently."""
    if MANIFEST_ID not in html:   # most pages: not worth reading the markup of
        return None
    reader = _read(html)
    if reader.manifest is None:
        return None
    try:
        said = json.loads(reader.manifest)
    except json.JSONDecodeError as exc:
        raise ValueError(f"the nano-app manifest is not JSON: {exc}") from exc
    if not isinstance(said, dict) or not isinstance(said.get("name"), str) or not said["name"]:
        raise ValueError("the nano-app manifest is an object with a name")
    # Field by field: a key the manifest carries that this schema does not model is dropped, not refused.
    return NanoAppSpec(
        name=said["name"], input=said.get("input") or None, kind=_kind_of(said),
        **{key: str(said.get(key) or "") for key in ("id", "title", "icon", "icon_pack", "description")},
    )


def _kind_of(said: dict) -> str:
    """What the manifest says the app is for; a web app when it says nothing, or no kind of web app."""
    kind = said.get("kind")
    try:
        return kind if isinstance(kind, str) and kind_matches(WEBAPP_KIND, kind) else WEBAPP_KIND
    except ValueError:  # not a kind at all
        return WEBAPP_KIND


def nano_app_at(page: Path) -> Optional[NanoAppSpec]:
    """The nano-app the file at ``page`` is; None for any other file, a page that does not say what it is included."""
    if page.suffix.lower() not in (".html", ".htm") or not page.is_file():
        return None
    try:
        return read_nano_app(page.read_text(encoding="utf-8"))
    except ValueError:  # not text, or a manifest with a mistake
        return None


async def app_at(path: str | Path) -> Optional[tuple["WebApp", NanoAppSpec]]:
    """The app the page at ``path`` is (``row_of``) and what the page says of itself; None for a page with no manifest."""
    page = Path(canonical_posix_path(path))
    said = await asyncio.to_thread(nano_app_at, page)
    return (await row_of(page, said), said) if said is not None else None


async def folder_app_of(page: Path) -> Optional["WebApp"]:
    """The app whose folder the file at ``page`` is in, the innermost one; None for a file that is in no app's."""
    from flow_sdk.builtin.faas.micro_app import WebApp  # noqa: PLC0415
    from flow_sdk.core import QueryFilter  # noqa: PLC0415

    real = os.path.realpath(page)
    apps = await WebApp.get_all(QueryFilter.by_type(WebApp.get_type()))
    homes = [(os.path.realpath(app.asset_ref), app) for app in apps if app.asset_ref]
    return max(((home, app) for home, app in homes if real.startswith(home + os.sep)), default=(None, None), key=lambda one: len(one[0]))[1]


async def row_of(page: Path, said: Optional[NanoAppSpec], *, make: bool = True) -> Optional["WebApp"]:
    """The app the page at ``page`` (a canonical path) is, which says ``said`` of itself; None when there is none and
    ``make`` is off. A page in an app's folder is that app. Any other is an app of one file, made here.

    A valid ``id`` in the file names it, so every copy of the file is one app: its row stays with the first copy that
    is still there, and moves here when that one is gone. A page with no id is found by its path. The file is only
    read: opening a page never writes to it. The row has no ``scope``, which keeps it out of the asset lists."""
    from flow_sdk.builtin.faas.micro_app import WebApp  # noqa: PLC0415
    from flow_sdk.db import get_db_driver  # noqa: PLC0415
    from flow_sdk.fs_store.indexer.roots import owning_project_id  # noqa: PLC0415

    here = str(page)
    async with _MAKING:
        at_path = await WebApp.get_all({"match": {"page": here}})
        if home := await folder_app_of(page):
            for row in at_path:  # what this path was before the folder was an app
                await row.delete()
            return home
        named = adopt_entity_id(said.id) if said is not None else None
        # An id is one row's across every type: a page that says the id of something else does not become it.
        if named and await get_db_driver().type_of(named) not in (None, WebApp.get_type()):
            named = None
        app = await WebApp.get_by_id(named) if named else None
        if app is not None and not app.is_nano:
            app = named = None
        if app is None and not named and at_path:
            app = at_path[0]
        for row in at_path:
            if app is None or row.id != app.id:  # what this path was before its file said an id
                await row.delete()
        if app is not None and app.page != here and app.on_disk():
            return app
        if app is None and not make:
            return None
        app = app or WebApp(id=named or mint_uuid(), name=page.name)
        now = {
            "page": here,
            "name": said.name if said else page.name,
            "title": said.title if said else "",
            "kind": said.kind if said else WEBAPP_KIND,
            "description": said.description if said else "",
            "icon": said.icon if said else "",
            "icon_pack": said.icon_pack if said else "",
            "project_id": await owning_project_id(page),
        }
        if any((getattr(app, key) or None) != (value or None) for key, value in now.items()):
            for key, value in now.items():
                setattr(app, key, value)
            await app.save()
        return app


def read_app_data(page: Path) -> NanoAppData:
    """What the ``app.html`` at ``page`` opens on, from the files beside it."""

    def beside(name: str) -> Any:
        path = page.with_name(name)  # raises on a name that leaves the folder
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    app = read_nano_app(page.read_text(encoding="utf-8")) if page.is_file() else None
    return NanoAppData(input=beside(f"{app.input}.value.json") if app and app.input else None, saved=beside(APP_SAVED_FILE))


def page_in_conversation(conversation: str, app: str) -> Path:
    """The place of ``app`` in ``conversation``: what it keeps there lies beside it, as beside any app's page. No page is
    ever written there; the app is run from its own file."""
    from flow_sdk.fs_store.record_paths import data_dir_for  # noqa: PLC0415

    return data_dir_for("conversation", conversation) / "apps" / app / APP_FILE


def save_app_data(page: Path, saved: Any) -> None:
    """Keep ``saved`` (plain JSON) beside the ``app.html`` at ``page``, for its next visit in any slot."""
    from flow_sdk.capsules.atomic import atomic_write  # noqa: PLC0415

    atomic_write(page.with_name(APP_SAVED_FILE), json.dumps(saved).encode("utf-8"))


def opens_on_a_value(path: str) -> bool:
    """Whether the file at ``path`` is an ``app.html`` with its value beside it: what an agent shows to open an
    app on something. A page whose files cannot be read is an ordinary page, which says so itself."""
    try:
        return Path(path).name == APP_FILE and read_app_data(Path(path)).input is not None
    except (OSError, ValueError):
        return False


def with_manifest_keys(html: str, keys: dict[str, str]) -> str:
    """``html`` with these keys of its manifest set, or removed where empty. Nothing else in the file changes."""
    found = _MANIFEST.search(html)
    if found is None or read_nano_app(html) is None:
        raise ValueError("the page has no nano-app manifest")
    said = {**json.loads(found[2]), **keys}
    text = json.dumps(
        {key: value for key, value in said.items() if value or key not in keys},
        ensure_ascii=False, indent=2 if "\n" in found[2].strip() else None,
    ).replace("</", "<\\/")  # inside a script element, "</" could end it
    before, after = re.match(r"\s*", found[2])[0], re.search(r"\s*$", found[2])[0]
    return html[: found.start(2)] + before + text + after + html[found.end(2):]


def render_header(html: str, data: dict[str, Any]) -> str:
    """The header slot as one line of text: its template with each ``{{field}}`` (``a.b`` reaches inside)
    read from ``data``; a field ``data`` does not have is left out. A file with no header slot answers
    the app's title. Text only -- nothing here is ever run."""
    reader = _read(html)
    if reader.header is None:
        app = read_nano_app(html)
        return (app.title or app.name) if app is not None else ""

    def value(match: re.Match) -> str:
        found: Any = data
        for part in match.group(1).split("."):
            found = found.get(part) if isinstance(found, dict) else None
        return "" if found is None else str(found)

    return " ".join(_FIELD.sub(value, reader.header).split())


def digest(content: bytes) -> str:
    """What tells one content of a page from another."""
    return hashlib.sha256(content).hexdigest()


def write_manifest(page: Path, keys: dict[str, str]) -> tuple[str, str]:
    """Set these keys of the manifest of the nano-app at ``page``, in its file; an empty one is removed. Answers the
    file's ``digest`` before and after."""
    from flow_sdk.capsules.atomic import atomic_write, capsule_lock  # noqa: PLC0415

    with capsule_lock(page):
        before = page.read_bytes()
        after = with_manifest_keys(before.decode("utf-8"), keys).encode("utf-8")
        atomic_write(page, after)
    return digest(before), digest(after)


def opened_on(path: str) -> dict[str, str]:
    """What the page at ``path`` opens on, as its state key says it: the app message that carries it, or itself, an
    agent's ``app.html`` with its value beside it. Empty for any other page."""
    from flow_sdk.builtin.flow_message import app_message_at  # noqa: PLC0415

    if message := app_message_at(path):
        return {"message": message}
    return {"app": path} if opens_on_a_value(path) else {}


async def page_named_by(state: Optional["PageState"]) -> Optional[Path]:
    """The app file a page's key names: the one its message carries, or the ``app.html`` an agent showed. None for a key
    that names neither, so a page never chooses what it reads."""
    named = state.context if state is not None else {}
    if named.get("message"):
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
        from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

        message = await FlowMessage.get_one({"id": TypeId(named["message"]).id})
        return message.app_page() if message is not None else None
    return Path(named["app"]) if named.get("app") else None


def key_for_message(message: str) -> str:
    """The state key a message's nano-app is opened with: it names the message (typeid), so the app reads
    what it was opened on through it. One message, one key -- whoever opens it."""
    from flow_sdk.core.webapp import page_key  # noqa: PLC0415
    from flow_sdk.schema.data_spec.page_state_spec import PageState  # noqa: PLC0415

    return page_key.mint(PageState(context={"message": message}, title=APP_FILE))
