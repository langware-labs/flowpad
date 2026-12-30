"""Loading data driver assets — a folder becomes a registered ``DataDriver``.

A data source is self-contained in its asset folder (``agentic-assets/data_driver/<name>/``): the
manifest ``data_driver.json``, the ``source.py`` holding exactly one ``flow_sdk.sources.Source``
subclass, and any helper modules beside it (``from .transport import …``). Shipped and authored
sources are the same kind of thing and load the same way.

**Import.** The folder is imported as a package named for its content, ``flowpad_source_<name>_<sha8>``:
two folders with one name never share a module, and a changed ``source.py`` is a new package rather
than a stale one. Loaded once per content hash and cached in ``sys.modules``, so a test that patches a
module attribute patches what the class reads.

**Discovery.** The shipped folders are scanned from the wheel on the registry's first lookup — no
database, deterministic, warm before the first poll. An authored folder registers on a name-scoped
miss (``DataDriver.get``), read off its ``DataDriver`` row; never from the indexer's
per-record sync, which imports under the import lock.

**Collisions.** A shipped name wins; an authored folder claiming it records a load error instead.
"""
from __future__ import annotations

import inspect
import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Iterator, Optional

from flow_sdk._driver_package import driver_package
from flow_sdk.assets.placement import AGENTIC_ASSETS_DIR
from flow_sdk.assets.project_manifest import asset_namespace
from flow_sdk.assets.python_module import forget_package, load_package_module
from flow_sdk.schema.data_spec._namespace import loading as loading_ns
from flow_sdk.schema.data_spec.data_driver_spec import SOURCE_FILE, DataDriverSpec, ReflectMode
from flow_sdk.sources.base import Family, Source
from flow_sdk.sources.families import Channel, MessageChannel, capability_problems
from flow_sdk.sources.protocols import Messaging
from flow_sdk.utils.hashing import folder_code_hash

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.builtin.data_driver import DataDriver
    from flow_sdk.utils.kind_registry import KindRegistry

logger = logging.getLogger(__name__)

SHIPPED_ROOT = Path(__file__).resolve().parents[1] / "system_projects" / "flowpad_assistant" / "agentic-assets" / "data_driver"
MANIFEST_FILE = "data_driver.json"

#: ``{name: why it did not load}`` — read by ``DataDriver.load_error``.
_LOAD_ERRORS: dict[str, str] = {}


class DriverLoadError(Exception):
    """A data source folder that cannot become a source type. The message is shown to its author."""


def read_manifest(folder: Path) -> DataDriverSpec:
    try:
        raw = json.loads((folder / MANIFEST_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DriverLoadError(f"{folder}: {MANIFEST_FILE} is unreadable: {exc}") from exc
    try:
        return DataDriverSpec.model_validate(raw)
    except ValueError as exc:
        raise DriverLoadError(f"{folder}: {MANIFEST_FILE} is invalid: {exc}") from exc


def content_hash(folder: Path) -> str:
    """The folder's code, hashed: every top-level module, by name and bytes."""
    return folder_code_hash(folder)


def load_module(folder: Path, module: str = "source", *, digest: str = "") -> ModuleType:
    """``<folder>/<module>.py``, imported inside the folder's own package (``digest``: the folder's
    ``content_hash`` when the caller already has it)."""
    folder = folder.resolve()
    package = driver_package(folder.name, digest or content_hash(folder))
    try:
        # Only a shipped one keeps compiled files: beside an authored one they would lie in the person's own folder.
        return load_package_module(folder, module, package, fresh_source=not folder.is_relative_to(SHIPPED_ROOT))
    except DriverLoadError:
        raise
    except Exception as exc:  # noqa: BLE001 — an author's import error is a load error, not a crash
        raise DriverLoadError(f"{folder / (module + '.py')} failed to import: {type(exc).__name__}: {exc}") from exc


def driver_class(module: ModuleType) -> type[Source]:
    """The one concrete ``Source`` subclass ``module`` defines."""
    defined = [
        obj for obj in vars(module).values()
        if inspect.isclass(obj) and issubclass(obj, Source) and obj.__module__ == module.__name__ and not inspect.isabstract(obj)
    ]
    if len(defined) != 1:
        names = ", ".join(sorted(c.__name__ for c in defined)) or "none"
        raise DriverLoadError(f"{module.__file__} must define exactly one Source subclass (found: {names})")
    return defined[0]


@contextmanager
def _importing(folder: Path, manifest: DataDriverSpec, *, shipped: bool) -> "Iterator[None]":
    """Declare whose ontology this driver's kinds belong to, for the import that mints them.

    Resolving, refusing and declaring are ONE step on purpose. They must always
    happen together and they must happen BEFORE the import, because importing
    ``source.py`` is what mints the kinds — a driver that has not named its
    ontology has to be refused while its classes are still undefined. Split
    apart, the next reader copies the declaration and forgets the gate, and
    forgetting the gate is silent: an externally authored ``whatsapp`` would
    register ``ingest.message.whatsapp``, the same string the shipped one
    declares, and one of them loses with nothing said anywhere.
    """
    # What we ship is ours. Otherwise the driver's own declaration, else its
    # project's — a project names its namespace once and its assets inherit it.
    ns = asset_namespace(folder, manifest.ns, shipped=shipped)
    if not shipped and not ns:
        raise DriverLoadError(
            f"{folder} declares no `ns`: an externally authored data driver must name the "
            "ontology namespace its kinds belong to, or they land in ours"
        )
    with loading_ns(ns):
        yield


def load_driver(folder: Path) -> "DataDriver":
    """A data source folder as a source type, or ``DriverLoadError`` naming what is wrong."""

    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    manifest = read_manifest(folder)
    if not (folder / SOURCE_FILE).is_file():
        raise DriverLoadError(f"{folder} has no {SOURCE_FILE} — a data source carries its own Source class")
    shipped = folder.resolve().is_relative_to(SHIPPED_ROOT)
    digest = content_hash(folder)
    with _importing(folder, manifest, shipped=shipped):
        cls = driver_class(load_module(folder, digest=digest))
    if cls.provider != manifest.name:
        raise DriverLoadError(f"{cls.__name__}.provider is {cls.provider!r} but the manifest names {manifest.name!r}")
    check_family(cls, manifest)
    check_config(cls, manifest)
    return DataDriver.for_class(cls, manifest, folder=folder, content_hash=digest, shipped=shipped)


def check_family(cls: type[Source], manifest: DataDriverSpec) -> None:
    """A driver extends one family, and its manifest's ``reflect`` modes are that family's.

    The family is the class's base (``ObjectSource`` / ``RecordSource`` / ``EventChannel`` / ``MessageChannel``).
    A file source lands on disk, so its modes are filesystem modes; every other source lands as records, so
    ``record``. A channel's ``capabilities`` agree with its code; a message channel answers on it: it is
    ``Messaging`` and says how a send is addressed.
    """
    family = getattr(cls, "family", None)
    if family is None:
        raise DriverLoadError(
            f"{cls.__name__} extends Source directly: extend ObjectSource (files), RecordSource (records), "
            "EventChannel (a calendar) or MessageChannel (messages) from flow_sdk.sources"
        )
    if family is Family.MESSAGE and not (issubclass(cls, Messaging) and cls.message_for is not MessageChannel.message_for):
        raise DriverLoadError(f"{cls.__name__} is a message channel: it must send and reply (Messaging) and define message_for")
    if issubclass(cls, Channel):
        problems = capability_problems(cls)
        if problems:
            raise DriverLoadError("; ".join(problems))
    modes = set(manifest.reflect)
    if family is Family.OBJECT and ReflectMode.RECORD.value in modes:
        raise DriverLoadError(f"{manifest.name}: a file source (ObjectSource) cannot offer reflect `record`; name its filesystem modes")
    if family is not Family.OBJECT and modes != {ReflectMode.RECORD.value}:
        raise DriverLoadError(f"{manifest.name}: a {family.value} source lands as records; its manifest `reflect` must be [\"record\"]")


def check_config(cls: type[Source], manifest: DataDriverSpec) -> None:
    """A driver's ``Config`` and its manifest's form catalog name the same fields, and none is a secret.

    A catalog field with no ``Config`` field is a form input the source never reads; a ``Config`` field
    with no catalog entry is one the form can never set (``derived`` fields excepted — the application
    fills those). A secret belongs to ``auth``: a config lands in ``data_source.json``.
    """
    config = cls.Config
    if config is None:
        return
    declared = set(config.model_fields) - set(config.derived)
    catalog = set(manifest.config or {})
    if declared != catalog:
        missing, extra = sorted(declared - catalog), sorted(catalog - declared)
        raise DriverLoadError(
            f"{manifest.name}: the config catalog and {config.__name__} disagree"
            + (f" — no form hints for {missing}" if missing else "")
            + (f" — hints for fields {config.__name__} does not have: {extra}" if extra else "")
        )
    auth = manifest.auth
    secret_keys = set(auth.env) | set(auth.secrets) | set(auth.vars) if auth is not None else set()
    secrets = sorted(set(config.secret_fields()) | (set(config.model_fields) & secret_keys))
    if secrets:
        raise DriverLoadError(f"{manifest.name}: {config.__name__} declares secrets {secrets} — a secret is a credential in auth, never config")


def asset_module(name: str, module: str = "source") -> ModuleType:
    """A shipped source's module — what its own tests, and nothing else, import."""
    return load_module(SHIPPED_ROOT / name, module)


def load_driver_value_kinds() -> None:
    """Load the shipped source folders, which registers the payload kinds their classes
    define. The registry builds once; every later call is a flag check.

    ``ensure()`` rather than ``kinds()``: this runs on every bare-kind miss, and
    ``kinds()`` sorted the whole table to produce a list nobody reads.
    """
    from flow_sdk.ingest.driver_runtime import DRIVERS  # noqa: PLC0415

    DRIVERS.ensure()


def driver_folders(root: Path) -> list[Path]:
    """The driver folders directly under ``root`` — each holds a ``data_driver.json`` — sorted."""
    return sorted(p for p in root.iterdir() if (p / MANIFEST_FILE).is_file()) if root.is_dir() else []


def _register_folders(registry: "KindRegistry[DataDriver]", root: Path, label: str) -> None:
    """Every driver folder under ``root``, into ``registry``.

    One definition of "import every driver folder here", because there are two roots
    — what we ship, and a project's own — and only the root differs. A name already
    registered (a test's double, a driver an earlier pass loaded) is left alone, and a
    folder that fails is logged and recorded, never raised: one broken source must not
    take the registry down with it.
    """
    for folder in driver_folders(root):
        name = folder.name
        if registry.get_or_none(name) is not None:
            continue
        try:
            # ``load_driver`` re-derives the namespace from the folder's own manifest,
            # so an authored driver's kinds land under the owner the ASSET declares.
            registry.register(load_driver(folder))
            _LOAD_ERRORS.pop(name, None)
        except DriverLoadError as exc:
            _LOAD_ERRORS[name] = str(exc)
            logger.error("[sources] %s data source %s did not load: %s", label, name, exc)


def load_namespace_value_kinds(ns: str) -> None:
    """Import the data drivers of the project that OWNS ``ns``, registering their kinds.

    Synchronous by contract — it is called from ``SchemaRegistry.kind_type`` while a row
    is being validated, so it may not await and may not touch the database. The project
    is looked up in the namespace map, which the indexing paths keep filled.

    An unknown namespace loads NOTHING. There is deliberately no search of other
    projects for a matching kind: finding it under the wrong owner is exactly the
    collision the namespace exists to prevent (see ``_importing``).
    """
    from flow_sdk.fs_store.operations import namespace_roots  # noqa: PLC0415 — cycle
    from flow_sdk.ingest.driver_runtime import DRIVERS  # noqa: PLC0415

    root = namespace_roots.claim_unloaded(ns)
    if root is not None:
        # ONE claim for the namespace's whole root: the claim is one-shot, so the kinds its
        # data schema FOLDERS define load here too -- first, since a driver's code may name them.
        from flow_sdk.schema.data_spec import declared  # noqa: PLC0415

        declared.load_root(root)
        _register_folders(DRIVERS, root / AGENTIC_ASSETS_DIR / "data_driver", "authored")


def register_shipped(registry: "KindRegistry[DataDriver]") -> None:
    """Every folder this build ships, into ``registry``."""
    _register_folders(registry, SHIPPED_ROOT, "shipped")


def forget_removed() -> None:
    """An authored driver whose folder was deleted is no driver any more: nothing runs its code, and its kinds are
    free for the next one that names them."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415
    from flow_sdk.ingest.driver_runtime import DRIVERS  # noqa: PLC0415

    for name, driver in DRIVERS.items():
        if driver.folder is None or driver.shipped or (driver.folder / MANIFEST_FILE).is_file():
            continue
        DRIVERS.unregister(name)
        package = driver_package(driver.folder.name, driver.content_hash)
        SchemaRegistry.unregister_kinds_of(package)
        forget_package(package)


async def resolve(name: str) -> "Optional[DataDriver]":
    """``DataDriver.get``: registered, or an authored folder loaded now from its indexed row — once a
    person let it run here (``a_person_asked``). An authored folder whose code changed since it loaded
    is loaded again; one that was deleted is gone."""
    from flow_sdk.ingest.driver_runtime import DRIVERS  # noqa: PLC0415

    known = DRIVERS.get_or_none(name or "")
    if known is not None and (known.folder is None or known.shipped):
        return known
    folder = await _authored_folder(name)
    if folder is not None and known is not None and known.folder == folder and known.content_hash == content_hash(folder):
        return known
    forget_removed()
    known = DRIVERS.get_or_none(name or "")
    if folder is None or not await _may_run(name, folder):
        return known
    try:
        loaded = load_driver(folder)
    except DriverLoadError as exc:
        _LOAD_ERRORS[name] = str(exc)
        logger.warning("[sources] %s did not load: %s", name, exc)
        return known
    _LOAD_ERRORS.pop(name, None)
    return DRIVERS.register(loaded)


async def _authored_folder(name: str) -> Optional[Path]:
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    try:
        spec = await DataDriver.get_one({"name": name})
    except Exception:  # noqa: BLE001 — no spec row is "no authored source"
        return None
    ref = str(getattr(spec, "asset_ref", "") or "") if spec is not None else ""
    if not ref:
        return None
    path = Path(ref)
    folder = (path.parent if path.name == MANIFEST_FILE else path).resolve()
    if folder.is_relative_to(SHIPPED_ROOT):
        return None
    return folder if (folder / MANIFEST_FILE).is_file() else None


#: Set while a person's own act (Verify, Install, turning a source on, adding one) reaches the loader.
_ASKED: ContextVar[bool] = ContextVar("driver_first_run_asked", default=False)
#: The driver record's own note, on this machine only, of the folder a person let run here.
RAN_HERE = "ran_here"


@contextmanager
def a_person_asked() -> "Iterator[None]":
    """A project's own driver may run for the first time inside this block: a person asked for it."""
    token = _ASKED.set(True)
    try:
        yield
    finally:
        _ASKED.reset(token)


async def _may_run(name: str, folder: Path) -> bool:
    """Whether the project's driver in ``folder`` may be imported. Importing it runs its author's code
    inside Flowpad, so its first run here takes a person's act; that yes is kept beside the driver's
    record, never in the project, and later loads (a restart, a tick) go by it."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
    from flow_sdk.fs_store.fs_record import FSRecord  # noqa: PLC0415

    row = await DataDriver.get_one({"name": name})
    record = FSRecord.load_or_none(DataDriver.get_type(), str(row.id)) if row is not None else None
    note = record.shadow_dir / "metadata.json" if record is not None else None
    try:
        if note is not None and json.loads(note.read_text(encoding="utf-8")).get(RAN_HERE) == str(folder):
            return True
    except (OSError, ValueError):
        pass
    if _ASKED.get() and record is not None:
        record.save_metadata_field(RAN_HERE, str(folder))
    return _ASKED.get()


async def waits_for_a_person(name: str) -> bool:
    """Whether ``name`` is a project's own driver that is not loaded and that nobody let run here yet."""
    from flow_sdk.ingest.driver_runtime import DRIVERS  # noqa: PLC0415

    folder = None if DRIVERS.get_or_none(name or "") is not None else await _authored_folder(name)
    return folder is not None and not await _may_run(name, folder)


def load_error_for(name: str) -> str:
    return _LOAD_ERRORS.get(name, "")


__all__ = [
    "MANIFEST_FILE",
    "SHIPPED_ROOT",
    "SOURCE_FILE",
    "driver_folders",
    "DriverLoadError",
    "asset_module",
    "content_hash",
    "load_error_for",
    "load_module",
    "load_driver",
    "read_manifest",
    "register_shipped",
    "resolve",
    "driver_class",
]
