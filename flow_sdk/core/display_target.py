"""Display-target resolution — the one policy for "what does this address show".

Shared by the two agent-facing display verbs so they agree by construction:

* ``flow navigate`` (``server/routes/navigate.py``) — steers the browser tab.
* ``flow show`` (``AgenticProcess._http_show``) — sets the process's display
  focus via the ``on_show`` entity event.

Resolution policy (the ``flow navigate file`` behaviour):
  * typeid → the entity, or ``EntityNotFound`` (unknown type collapses too);
  * path   → the indexed asset's entity when one owns it via ``asset_ref``
             (stable editor view), else a raw vfs pointer — this is what makes
             "agent writes hello.md, then shows it" work without indexing;
  * artifact_id → an app, with its live runtime derived from its endpoints;
  * a ``service_endpoint`` / ``micro_app`` typeid → an app, shown through the
             endpoint that serves it (a dev server on a port is registered as
             an endpoint by the caller first — ``register_dev_endpoint``);
  * dock   → a SCREEN, addressed as ``<viewType>[/<pointer>][?<opts>]`` — the
             one address form that reaches a view with no entity behind it
             (Automations, Preferences, Assets, …). Validated against the
             ``flow_sdk.core.dock_address`` table, which is pinned to the
             frontend's own vocabulary by a contract fixture.
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from flow_sdk._compat import StrEnum
from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.fs_store.path_utils import canonical_posix_path
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.file_choices_spec import FileChoices
from flow_sdk.utils.loopback import is_loopback
from flow_sdk.values import title_of


class DisplayTargetKind(StrEnum):
    """Discriminator carried in resolved payloads (and asserted by the TS side)."""

    ENTITY = "entity"
    VFS = "vfs"
    APP = "app"
    SHELL = "shell"
    DOCK = "dock"
    URL = "url"


class InvalidDisplayTarget(ValueError):
    """The address itself is malformed (bad typeid / nothing given)."""


class DisplayTargetNotFound(LookupError):
    """A well-formed typeid that resolves to no entity."""


class SeveralFiles(DisplayTargetNotFound):
    """A file link more than one file answers. Not found, unless the caller can ask which (``choices``)."""

    def __init__(self, name: str, choices: FileChoices):
        super().__init__(f"{len(choices.files)} files are named {name}")
        self.choices = choices


def runs_a_page(target: dict) -> bool:
    """Web editors, apps, HTML files and pages on this computer run with the showing session's state key."""
    path = str(target.get("path") or "").lower()
    kind = target.get("kind")
    if kind == DisplayTargetKind.URL:
        return is_loopback(urlsplit(str(target.get("url") or "")).hostname)
    return bool(target.get("editor_typeid")) or kind == DisplayTargetKind.APP or (
        kind == DisplayTargetKind.VFS and path.endswith((".html", ".htm"))
    )


async def resolve_display_target(
    typeid: str | None = None,
    path: str | None = None,
    artifact_id: str | None = None,
    dock: str | None = None,
    discover: bool = False,
    *,
    link: str | None = None,
    source: Entity | None = None,
) -> dict:
    """Resolve one display address to its payload dict.

    Exactly one of ``typeid`` / ``path`` / ``artifact_id`` / ``dock``
    should be given (checked in that priority order). Returns ``{"kind":
    DisplayTargetKind, ...}``; raises ``InvalidDisplayTarget`` /
    ``DisplayTargetNotFound`` for the caller to map onto its own response shape
    (HTTP error body, exit code, ...).

    Resolution is READ-ONLY by default. ``discover=True`` additionally recovers
    a not-yet-indexed file by parsing it and ``sync_to_db``-ing the result — a
    mini index. That is right for a display verb ("show me the file I just
    wrote") and wrong for a query ("what is this file's URL"), so the mutation
    is opt-in and visible at the call site rather than inherited by omission.
    Without it, an unindexed path answers VFS and the caller can say
    "index it first".
    """
    if link is not None:
        from flow_sdk.core.display_link import resolve_display_link

        return await resolve_display_link(link, source=source, discover=discover)

    if typeid:
        try:
            tid = TypeId(typeid)
        except (ValueError, IndexError) as e:
            raise InvalidDisplayTarget(f"Invalid typeid '{typeid}': {e}") from e
        try:
            entity = await Entity.get_by_typeid(tid)
        except ValueError:
            entity = None  # unknown type collapses to "not found"
        if entity is None:
            raise DisplayTargetNotFound(f"Entity not found: {typeid}")
        if entity.get_type() == "shell":
            # A terminal is not an editable document: it is HOSTED as a tab, so
            # the FE routes this kind to a shell-dock navigation rather than to
            # an editor. Without its own kind it would arrive as a generic
            # entity target, and `editorForType('shell')` is undefined — the
            # display would silently fall back to the empty preview.
            return shell_target(entity)
        if entity.get_type() == "micro_app" and entity.place and not entity.is_file_backed():
            return await resolve_display_target(path=entity.place)  # it is its page (or its folder), wherever that is shown
        if entity.get_type() == "micro_app":
            # An app is not an editable document either: it is RUN. Routed to the
            # app dock so `flow show typeid micro_app-<id>` and a click on the
            # asset land in the same place — the running app, not a manifest view.
            return await _asset_app_payload(entity)
        if entity.get_type() == "service_endpoint":
            return endpoint_target(entity)
        if entity.get_type() == "artifact":
            from flow_sdk.builtin.webapp_placement import artifact_routes  # noqa: PLC0415

            if await artifact_routes(str(entity.id)):
                # A served artifact is RUN, the same as `flow show app <id>`: as an entity it has no
                # editor (no_editor), and its bare URL would load with no page key.
                return await _app_payload(str(entity.id))
        if entity.get_type() == "project":
            # A project has no document editor: it opens on its own page, the
            # one its "Open project home" button and its tab land on.
            return await dock_target(f"project/{entity.id}")
        if entity.get_type() == "agentic_process":
            # A session has no document editor either: it opens as its live
            # session tab, the one its row in the sessions list lands on.
            return await dock_target(f"shell/agentic_process-{entity.id}")
        return await _entity_payload(entity)

    if path:
        resolved = canonical_posix_path(os.path.abspath(os.path.expanduser(path)))
        for lookup in _asset_lookup_paths(resolved):
            entity = await Entity.get_by_asset_ref(lookup)
            if entity is not None and getattr(entity, "id", None):
                return {**await _entity_payload(entity), "path": resolved}
        from flow_sdk.fs_store.schema_registry import SchemaRegistry as _SR  # noqa: PLC0415

        if discover and _SR.type_for(resolved, placed_only=True):
            # Fresh asset (created seconds ago, not yet indexed): resolve and
            # index just this one so the bespoke editor renders instead of a
            # raw file view. Only for a path whose NAME or declared MOUNT says
            # what it is — a scratch ``.md`` in a working directory is a file
            # the walk would never index, and showing it must not mint a row.
            from flow_sdk.fs_store.resolve import NotAnAsset, index_one, resolve_asset  # noqa: PLC0415

            try:
                rec = await index_one(await resolve_asset(resolved, write=True))
            except NotAnAsset:
                rec = None
            if rec is not None and getattr(rec, "id", None):
                return {**await _entity_payload(rec), "path": resolved}
        target = {"kind": DisplayTargetKind.VFS, "path": resolved}
        if os.path.isdir(resolved):
            target["is_dir"] = True  # else it opens as an empty file with its PARENT listed
        elif title := await asyncio.to_thread(title_of, resolved):
            target["name"] = title  # the file's name says nothing of what it shows
        return target

    if artifact_id:
        return await _app_payload(str(artifact_id))

    if dock:
        return await dock_target(dock)

    raise InvalidDisplayTarget("Must include one of: typeid, path, artifact_id, dock")


def endpoint_target(endpoint, *, name: str | None = None) -> dict:
    """An APP payload for what serves it — the one address a display loads.

    *endpoint* is a ``webapp_placement.Placed`` (an app's route on its placement's audience proxy:
    the address is the proxy AND the ``route``) or a ``ServiceEndpoint`` of its own. ``runtime``
    says how: ``dev`` is a server on a port (loaded at its own origin, ``direct-url``), ``served``
    is a folder we serve (``service``).
    """
    payload = {
        "kind": DisplayTargetKind.APP,
        "typeid": f"service_endpoint-{endpoint.id}",
        "endpoint_id": endpoint.id,
        "name": name or endpoint.name,
        "runtime": "dev" if endpoint.backend.type == "proxy" else "served",
    }
    mount = getattr(endpoint, "mount", None)
    if mount is not None:
        payload["route"] = mount
    return payload


async def placed_target(placed) -> dict:
    """The display target for a route shown by its port.

    A route an app owns is shown as that APP (its artifact, else its webapp asset), so the show
    lands on the tab the app already has; a bare server is shown as the route itself.
    """
    from flow_sdk.builtin.faas.micro_app import WebApp  # noqa: PLC0415

    if placed.artifact_id:
        try:
            return await _app_payload(placed.artifact_id)
        except DisplayTargetNotFound:
            pass  # the route outlived its artifact: the server is still what is on the port
    micro_app = await WebApp.get_by_id(placed.webapp_id) if placed.webapp_id else None
    if micro_app is not None:
        # The server already answers on this port: named as the asset, with nothing brought up.
        named = endpoint_target(placed, name=micro_app.title or micro_app.name)
        return {**named, "typeid": str(micro_app.typeid), "micro_app_id": micro_app.id}
    return endpoint_target(placed)


async def _app_payload(artifact_id: str) -> dict:
    """Resolve an app by its Artifact — the source plane — plus what serves it.

    An app is reachable two ways: a dev server on a port (a ``proxy`` route)
    or its built output served by us (a ``static`` route). Both, either, or
    neither may exist at any moment, and which one is live changes without the
    app changing. So the address is the artifact id, and the route shown is
    *derived* here — the dev server when there is one — rather than baked into
    the pin: that is what stops a stale port from becoming the identity of an app.
    """
    from flow_sdk.builtin.artifact import Artifact  # noqa: PLC0415
    from flow_sdk.builtin.webapp_placement import artifact_routes  # noqa: PLC0415

    if not is_valid_entity_id(artifact_id):
        raise InvalidDisplayTarget(f"Invalid artifact_id: {artifact_id!r}")

    artifact, endpoints = await asyncio.gather(Artifact.get_by_id(artifact_id), artifact_routes(artifact_id))
    if artifact is None:
        raise DisplayTargetNotFound(f"Artifact not found: {artifact_id}")

    # This machine's rows only: a cloud placement of the same app is not served here.
    local = [endpoint for endpoint in endpoints if not endpoint.remote]
    shown = next((e for e in local if e.backend.type == "proxy"), None) or next(
        (e for e in local if e.backend.type == "static"), None
    )
    payload: dict = {"kind": DisplayTargetKind.APP, "runtime": "unbuilt"}
    if shown is not None:
        payload = endpoint_target(shown)
    return {
        **payload,
        "artifact_id": artifact_id,
        "typeid": f"{Artifact.get_type()}-{artifact_id}",
        "name": artifact.name,
    }


async def _asset_app_payload(micro_app) -> dict:
    """An app addressed by its DEFINITION — a webapp asset on disk.

    Shown through the ``static`` route indexing gave it; one that is missing
    (an asset indexed before its project existed) is placed now. The frontend
    reads the ``typeid`` as the address, which is also what gives the app a
    breadcrumb — its row has a parent, an endpoint names a placement. Showing
    is LOADING: ``load_run`` is the run bringing the app up, or None.
    """
    from flow_sdk.builtin.webapp_placement import show_webapp_locally  # noqa: PLC0415

    endpoint, lifecycle = await show_webapp_locally(micro_app)
    name = micro_app.title or micro_app.name
    payload = endpoint_target(endpoint, name=name) if endpoint is not None else {"kind": DisplayTargetKind.APP}
    return {
        **payload,
        "typeid": str(micro_app.typeid),
        "micro_app_id": micro_app.id,
        "name": name,
        "runtime": "served" if endpoint is not None else "unbuilt",
        "load_run": lifecycle.run,
        "lifecycle": lifecycle.model_dump(mode="json"),
    }


def _asset_lookup_paths(resolved: str) -> list[str]:
    """Paths to try against ``asset_ref``, in order.

    Folder-asset awareness: a folder-layout entity's ``asset_ref`` is its
    FOLDER, so showing the main file (``SKILL.md`` / ``CHART.md`` / …)
    must also try the parent directory. The registry says which names are a
    folder type's main document (``SchemaRegistry.main_file_owners``).
    """
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    p = Path(resolved)
    if SchemaRegistry.main_file_owners(p):
        return [resolved, str(p.parent)]
    return [resolved]


def entity_target(type_name: str, entity_id: str, *, name: str | None = None) -> dict:
    """An ENTITY DisplayTarget payload from a bare (type, id) — no entity load.

    The single builder of the entity-target shape; ``_entity_payload`` is the
    entity-in-hand convenience over it. ``name`` rides along so downstream
    consumers (e.g. the display stack) get a human label without a re-fetch."""
    return {
        "kind": DisplayTargetKind.ENTITY,
        "typeid": f"{type_name}-{entity_id}",
        "type": type_name,
        "id": entity_id,
        "name": name or None,
    }


async def dock_target(address: str) -> dict:
    """A DOCK DisplayTarget payload from a ``<viewType>[/<pointer>][?<opts>]``
    address — the screen form.

    This is the only target kind that can name a view with no entity behind it,
    which is what lets an agent open Automations or Preferences at all. Validation is
    entirely ``dock_address``'s table (pinned to the frontend by
    ``tests/fixtures/dock_address_contract.json``), so the rules cannot drift
    from what the UI will actually accept:

    * unknown view, or a historic view that is not a new destination (the
      folded-away ``skills`` / ``session`` / ``atlas``) → ``InvalidDisplayTarget``.
      Those still DECODE — history is forever — but direct navigation rejects them;
    * a directly-addressable RETIRED view forwards first (``environment`` →
      ``credentials/environment``) rather than erroring;
    * a required pointer that is missing → ``InvalidDisplayTarget``;
    * a view asked for on a page whose renderer has no case for it (``organization``
      on ``desk``) → ``InvalidDisplayTarget`` naming the address that works. Without
      it the address parses, the call succeeds, and the content panel falls through
      to the Home landing — a wrong screen reported as a success;
    * a pointer shaped like a TypeId is looked up, so ``conversation/<bogus>``
      fails here instead of opening a dock that renders a load error. A
      grammar-only view (``automations``) never touches the DB.

    The address is carried as the FRONTEND's own field names (``view_type`` /
    ``pointer`` / ``options`` / ``page``) so the client builds its DockPointer
    without re-parsing. Per the module's standing rule the payload carries the
    ADDRESS, never a baked URL.
    """
    from flow_sdk.core import dock_address as da  # noqa: PLC0415

    raw = (address or "").strip()
    if not raw:
        raise InvalidDisplayTarget("Empty dock address")

    # Accept a full path too, so a pasted URL works as well as a bare address.
    parsed = da.parse_dock_url(raw if raw.startswith("/") else f"/dock/{raw.lstrip('/')}")
    if parsed is None:
        # Name the actual problem — an agent reads this string and retries on it.
        head = raw.lstrip("/").split("?", 1)[0].split("/", 1)[0]
        if da.parse_view_type(head) is None:
            # Name candidates, not just the catalogue. An agent that guessed a
            # screen name once will guess again from the same word unless the
            # error hands it a real address to retry on.
            hint = ", ".join(f"{view.value} ({da.VIEW_META[view].label})" for view in da.suggest_views(head))
            raise InvalidDisplayTarget(
                f"Unknown view '{head}'. Did you mean: {hint}?"
                if hint
                else f"Unknown view '{head}'. Run `flow schema views` for the list."
            )
        raise InvalidDisplayTarget(f"Not a dock address: {address!r}")

    retired = da.RETIRED_DOCK_VIEWS.get(parsed.view_type)
    if retired is not None and not retired.accepts_direct_address:
        raise InvalidDisplayTarget(f"View '{parsed.view_type.value}' is not addressable (it decodes for history only)")
    view, pointer = da.normalize_retired(parsed.view_type, parsed.pointer)
    meta = da.VIEW_META[view]
    if not meta.addressable:
        raise InvalidDisplayTarget(f"View '{view.value}' is not addressable (it decodes for history only)")
    if meta.pointer is da.PointerRequirement.REQUIRED and not pointer:
        raise InvalidDisplayTarget(f"View '{view.value}' requires a pointer")
    if meta.pointer_shape and pointer and not re.fullmatch(meta.pointer_shape, pointer):
        raise InvalidDisplayTarget(
            f"View '{view.value}' is addressed as '{view.value}/{meta.pointer_form}'"
            + (" — to show the agent itself, run `flow show entity agent-<id>`" if view is da.ViewType.AGENT else "")
        )
    # A hub-only view asked for on the desk page is the same failure this module's
    # vocabulary exists to prevent: the address parses, the request succeeds, and the
    # content panel falls through to the Home landing because only `renderHubBody`
    # has a case for it. Say which address actually opens it.
    if parsed.page.value not in meta.pages:
        fix = da.dock_address(view, da.PageId(meta.pages[0]))
        raise InvalidDisplayTarget(
            f"View '{view.value}' does not render on page '{parsed.page.value}'. Address it as '{fix}'."
        )

    await _assert_pointer_entity_exists(view, pointer)

    # Empty optionals are OMITTED, not sent as null: persistence drops null
    # values from ``context_data``, so a payload carrying them would not survive
    # the round trip byte-for-byte and `last_shown` would differ from the
    # response the caller just got. Fewer keys, same information.
    payload: dict = {
        "kind": DisplayTargetKind.DOCK,
        "view_type": view.value,
        "page": parsed.page.value,
    }
    if pointer:
        payload["pointer"] = pointer
    if parsed.options:
        payload["options"] = dict(parsed.options)
    return payload


async def _assert_pointer_entity_exists(view, pointer: str | None) -> None:
    """Raise ``DisplayTargetNotFound`` when an entity-backed pointer names nothing.

    Only the FIRST pointer segment is considered, and only in the two shapes
    that actually carry an entity:

    * a BARE id on a view whose name IS an entity type — ``conversation/<id>``,
      ``spec/<id>``, ``plan/<id>``. This is the common case, and note the type
      comes from the VIEW, not from the pointer;
    * an explicit ``<type>-<id>`` TypeId — ``agentic_process-<id>``.

    Every other pointer shape is grammar the view owns (``list/skill``,
    ``graph/eng.db``, ``editor/markdown/typeid/...``, a file path) and is left
    alone rather than guessed at. Guessing wrong would turn a working address
    into a spurious 404, which is worse than letting the view render its own
    not-found state.
    """
    if not pointer:
        return
    head = pointer.split("/", 1)[0]
    if not head:
        return

    tid = None
    if is_valid_entity_id(head):
        # Bare id: the VIEW names the type, when it names one at all.
        from flow_sdk.schema.types import EntityType  # noqa: PLC0415

        try:
            EntityType(view.value)
        except ValueError:
            return  # a bare id on a non-entity view — not ours to resolve
        tid = TypeId(f"{view.value}-{head}")
    else:
        try:
            candidate = TypeId(head)
        except (ValueError, IndexError):
            return
        if candidate.id and is_valid_entity_id(candidate.id):
            tid = candidate
    if tid is None:
        return

    try:
        entity = await Entity.get_by_typeid(tid)
    except ValueError:
        entity = None  # unknown type collapses to "not found", as elsewhere here
    if entity is None:
        raise DisplayTargetNotFound(f"Entity not found: {tid}")


def shell_target(shell: Entity) -> dict:
    """A SHELL DisplayTarget payload — an address for a live terminal.

    Unlike every other kind this is not something the display *renders*: the FE
    opens the shell's dock, which a mounted vibe workspace adopts as a child tab
    (see ``isAdoptableChildDock``). One hosting mechanism, shared with the
    terminal a guided journey opens. ``workdir`` rides along so a caller can
    label the terminal without re-fetching it."""
    return {
        "kind": DisplayTargetKind.SHELL,
        "typeid": f"shell-{shell.id}",
        "type": "shell",
        "id": str(shell.id),
        "name": getattr(shell, "name", None) or None,
        "workdir": getattr(shell, "workdir", None) or None,
    }


async def _entity_payload(entity) -> dict:
    """Use the same ranked editor as a click on the subject, unless it has a native editor."""
    from flow_sdk.builtin.faas.editors import editors_for  # noqa: PLC0415
    from flow_sdk.core.asset_editor import editor_for_type  # noqa: PLC0415

    target = entity_target(
        str(entity.type), str(entity.id), name=getattr(entity, "name", None) or getattr(entity, "title", None) or None,
    )
    if not editor_for_type(target["type"]):
        # Discovery may have returned a filesystem record rather than the indexed entity.
        subject = entity if isinstance(entity, Entity) else await Entity.get_by_typeid(target["typeid"])
        if subject and (editors := await editors_for(subject)):
            target["editor_typeid"] = editors[0]["typeid"]
    return target


def dock_url(target: dict, *, port: int, host: str = "localhost") -> str | None:
    """The absolute asset-editor deep link for a resolved display target.

    The one Python owner of the URL grammar
    ``/dock/assets/editor/<editor>/typeid/<type>-<id>``, whose other owner is
    ``assetEditorPointer`` in ts_sdk/src/APIEntity.ts (the two editor maps are
    pinned by tests/fixtures/asset_editor_contract.json).

    ``None`` — not an exception — for every address this grammar does not
    cover: an entity whose type has no asset editor, and the SHELL / APP /
    VFS kinds, which have their own pointer forms owned elsewhere.
    Inventing a segment for those would put a second, wrong owner of each
    grammar on the backend.

    ``port`` is a parameter rather than read from instance settings so this
    stays a pure function — and so its caller is forced to decide *which* port,
    which matters: the UI is served by Vite on a different port than the API in
    every dev instance.
    """
    from flow_sdk.core.asset_editor import editor_for_type  # noqa: PLC0415

    if target.get("kind") != DisplayTargetKind.ENTITY:
        return None
    typeid = target.get("typeid")
    editor = editor_for_type(str(target.get("type") or ""))
    if not typeid or editor is None:
        return None
    return f"http://{host}:{port}/dock/assets/editor/{editor.value}/typeid/{typeid}"


def hub_asset_url(target: dict, *, hub_origin: str, project_id: str) -> str | None:
    """The HUB's project-rebased asset-editor URL for a resolved display target.

    ``<hub_origin>/dock/hub/project/<project_id>/editor/<editor>/typeid/<type>-<id>``

    Its other owner is ``hubProjectAssetDock`` in ui/src/lib/hub-page-url.ts
    (``rebaseAssetsOntoProject ∘ forAssetEditorByTypeId ∘ withPage(HUB)``); the
    two are pinned by the ``hub_url_cases`` rows in
    tests/fixtures/asset_editor_contract.json.

    **The project rebase is mandatory, not cosmetic.** A bare
    ``/dock/assets/editor/...`` on a hub-only server is redirected to
    ``/dock/hub/home`` (ui/src/navigation/supported-pages.ts), because the hub
    does not serve the ``desk`` page — so the un-rebased form silently lands the
    reviewer on a home screen instead of the document.

    ``None`` for the same reasons as :func:`dock_url`, plus a missing origin or
    project id. Callers must treat that as "there is no reviewer link", never
    as a URL to guess at.
    """
    from flow_sdk.core.asset_editor import editor_for_type  # noqa: PLC0415

    if not hub_origin or not project_id:
        return None
    if target.get("kind") != DisplayTargetKind.ENTITY:
        return None
    typeid = target.get("typeid")
    editor = editor_for_type(str(target.get("type") or ""))
    if not typeid or editor is None:
        return None
    origin = hub_origin.rstrip("/")
    return f"{origin}/dock/hub/project/{project_id}/editor/{editor.value}/typeid/{typeid}"
