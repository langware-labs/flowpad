"""The per-field filesystem round-trip harness.

For a class with a registered ``asset_spec``: build an instance with EVERY field
set to a non-default value (by annotation, recursing into nested assets),
``DiskSerializer.store`` it, ``load`` it back, and compare field by field — failing on the FIRST field
that does not survive, by name. That is the whole contract: what the class
declares is what the disk holds, and nothing else.

Generic on purpose. A hand-written per-field test asserts what its author
remembered; this asserts ``cls.model_fields``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, get_args, get_origin

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.assets.layout import Folder
from flow_sdk.fs_store.origin.local_origin import LocalOrigin
from flow_sdk.fs_store.serializer.disk import DiskSerializer
from flow_sdk.fs_store.serializer.fields import asset_class as _asset_class
from flow_sdk.fs_store.serializer.fields import unwrap_annotation as _unwrap
from flow_sdk.schema.data_spec import DataSpec
from flow_sdk.schema.data_spec._form import is_shape_form
from flow_sdk.schema.data_spec.dock_pointer_spec import DockPointerSpec
from flow_sdk.schema.data_spec.io.native import Binary, FreeForm, Text
from flow_sdk.schema.data_spec.phone_spec import PhoneNumberSpec
from flow_sdk.schema.data_spec.credential_spec import SignInMethodSpec
from flow_sdk.schema.data_spec.dependency_spec import DependencySpec
from flow_sdk.schema.data_spec.requirement_spec import RequirementSpec


def sample(name: str, annotation: Any, default: Any) -> Any:
    """One non-default value for a field, chosen from its annotation."""
    ann = _unwrap(annotation)
    asset_cls, is_list = _asset_class(annotation)
    if asset_cls is not None:
        built = populate(asset_cls)
        return [built] if is_list else built
    if ann is DataSpec or ann is type:  # a field that HOLDS a shape
        return DataSpec.parse({f"{name}_k": "string", f"{name}_n": ["int"]})
    if is_shape_form(annotation):
        # A ``ShapeForm`` field holds the authoring FORM, not a class.
        return {f"{name}_k": "string", f"{name}_n": ["int"]}
    if ann is PhoneNumberSpec:  # validated digits: a "<name>-v" placeholder is not a number
        return PhoneNumberSpec(country_code="972", number="500000000")
    if ann is DockPointerSpec:  # a real tab: the view must be one, and the file named by its project
        return DockPointerSpec(viewType="project", pointer="p/editor/html/vfs/project-p/a.html")
    if ann is RequirementSpec:  # a closed `kind`: the sampler names one
        return RequirementSpec(kind="variable", name=f"{name.upper()}_V", why=f"{name}-why")
    if ann is SignInMethodSpec:  # exactly one of values or a connection: the sampler names a connection
        return SignInMethodSpec(label=f"{name}-label", connection={"provider": f"{name}-provider"})
    if ann is DependencySpec:  # exactly one target: the sampler names one
        return DependencySpec(kind=f"{name}-kind", match={f"{name}_field": f"{name}-v"}, optional=True, why=f"{name}-why")
    if isinstance(ann, type) and issubclass(ann, DataSpec):  # a field whose VALUE is a shape
        # `OVERRIDES` is keyed by class everywhere else (``populate``'s own top-level
        # loop); a shape reached only THROUGH another field's annotation — never
        # populated directly — needs the same lookup, or a cross-field rule on it
        # (a tagged union like `Rung`) can never be honoured.
        overrides = OVERRIDES.get(ann, {})
        return ann(
            **{
                n: overrides[n] if n in overrides else sample(n, f.annotation, f.default)
                for n, f in ann.model_fields.items()
            }
        )
    if isinstance(ann, type) and issubclass(ann, FreeForm):  # the untyped data half
        return ann({f"{name}_key": f"{name}-v"})
    if isinstance(ann, type) and issubclass(ann, Text):  # a document body
        return ann(f"{name}-v")
    if isinstance(ann, type) and issubclass(ann, Binary):  # a file of bytes
        return ann(f"{name}-v".encode())
    if ann is str:
        return f"{name}-v"
    if ann is bool:
        return not bool(default)
    if ann is int:
        return 7 if default != 7 else 8
    if ann is float:
        return 0.5
    if ann is dict:
        return {f"{name}_key": f"{name}-v"}
    if ann is list:
        return [f"{name}-v"]
    origin = get_origin(ann)
    if origin is list:
        (inner,) = get_args(ann) or (str,)
        return [sample(name, inner, None)]
    if origin is tuple and len(get_args(ann)) == 2 and get_args(ann)[1] is Ellipsis:  # tuple[X, ...]
        return (sample(name, get_args(ann)[0], None),)
    if origin is dict:
        _, v = get_args(ann) or (str, str)
        return {f"{name}_key": sample(name, v, None)}
    if isinstance(ann, type) and hasattr(ann, "__members__"):  # an Enum
        members = list(ann.__members__.values())
        return next((m for m in members if m != default), members[0])
    if get_origin(ann) is Literal:  # a closed subset of an Enum's own members
        args = get_args(ann)
        return next((a for a in args if a != default), args[0])
    if ann is Any:
        return {"free": name}
    if "origin_tag" in str(annotation):
        # A discriminated Origin union. The sampler cannot invent one, and it
        # appears both as a spec field (`task.origin`) and inside nested specs
        # (`project_manifest.entries[].origin`), so it is named here once.
        from flow_sdk.fs_store.origin.local_origin import LocalOrigin  # noqa: PLC0415

        return LocalOrigin(base=f"/{name}-base", rel_path=f"{name}-rel")
    if "AutoOpenOp" in str(annotation):
        # An `auto_open` entry (a place | {op} | {wizard}, chosen by key): the op arm,
        # the shape a place cannot stand in for.
        from flow_sdk.schema.data_spec.auto_open_spec import AutoOpenOp  # noqa: PLC0415

        return AutoOpenOp(op=f"{name}-op")
    if "ProtocolSpec" in str(annotation):
        # A tagged protocol (``webapp.json`` endpoints): restored by its kind, so
        # the sampler names one shipped shape with a non-default field.
        from flow_sdk.schema.data_spec.service_endpoint_spec import ChatOpenAIProtocol  # noqa: PLC0415

        return ChatOpenAIProtocol(base_path=f"/{name}-v", models=[f"{name}-m"])
    if "WebappStaticServing" in str(annotation):
        # How a webapp endpoint is served — the non-default arm of the union.
        from flow_sdk.schema.data_spec.webapp_spec import WebappProxyServing  # noqa: PLC0415

        return WebappProxyServing(
            type="proxy", start_cmd=f"{name}-v --port {{port}}", health=f"/{name}-h",
            ports={"local": {"port": 4321, "required": False}}, install_check=f"{name}-deps",
        )
    if getattr(ann, "__name__", "") == "TypeId":
        return ann(f"skill-{mint_uuid()}")
    if ann is datetime:
        return datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    raise TypeError(f"harness has no sample for field {name!r}: {annotation!r}")


def populate(cls: type) -> Any:
    """An instance of ``cls`` with every on-disk field non-default."""
    values: dict[str, Any] = {}
    overrides = OVERRIDES.get(cls, {})
    skip = NOT_ON_DISK.get(cls, set())
    for name, field in cls.model_fields.items():
        # A field that is not on disk is still REQUIRED in memory — skipping a
        # required one builds nothing at all, so only optional fields are left out.
        if name == "type" or (name in skip and not field.is_required()):
            continue
        if name in overrides:
            values[name] = overrides[name]
            continue
        if name == "id":
            values[name] = mint_uuid()
            continue
        values[name] = sample(name, field.annotation, field.default)
    return cls(**values)


def disk_origin(cls: type, root: Path) -> LocalOrigin:
    """Where a probe of ``cls`` lives under ``root`` — a file or a folder."""
    from flow_sdk.fs_store.serializer.fields import asset_info  # noqa: PLC0415

    shape = asset_info(cls).shape
    if isinstance(shape, Folder):
        return LocalOrigin(base=str(root), rel_path="asset")
    # A File shape may pin FIXED names (``CLAUDE.md``): such a file is claimed
    # by its name, so a probe called ``asset.md`` is not that type at all.
    name = shape.names[0] if getattr(shape, "names", ()) else f"asset{shape.ext}"
    return LocalOrigin(base=str(root), rel_path=name)


def assert_roundtrip(cls: type, root: Path) -> Any:
    serializer = DiskSerializer()
    """``store(origin)`` → ``load(origin)``; every declared field must come back equal."""
    original = populate(cls)
    origin = disk_origin(cls, root)
    committed = serializer.store(original, origin)
    assert committed.id == (original.id or ""), "store must return the origin carrying the committed id"
    back = serializer.load(cls, origin)
    target = serializer.root(origin)
    projections = COMPARE.get(cls, {})
    skip = NOT_ON_DISK.get(cls, set()) | NOT_COMPARED.get(cls, set())
    for name in cls.model_fields:
        if name in skip or name == "type":
            continue
        want, got = getattr(original, name), getattr(back, name)
        if name in projections:
            want, got = projections[name](want), projections[name](got)
        assert got == want, f"{cls.__name__}.{name} did not survive the filesystem: wrote {want!r}, read {got!r}"
    return target


#: Fields a class carries in the DB but never on disk. Asserted ABSENT from the
#: written file — that is the negative half of the contract.
NOT_ON_DISK: dict[type, set[str]] = {}

#: Per-class values the generic sampler cannot invent (a dataset's rows, a
#: layout that must match them). A value here is what the class round-trips.
OVERRIDES: dict[type, dict[str, Any]] = {}

#: Fields that ARE written but do not come back equal — a derived name, a keyed
#: id, a lossy format. Populated and written like any other; simply not
#: compared. Distinct from ``NOT_ON_DISK``, which is never even set.
NOT_COMPARED: dict[type, set[str]] = {}

#: Fields compared by a projection rather than ``==`` — a written example dir
#: is named ``0001``, which re-mints the row ``id``, so rows compare without it.
COMPARE: dict[type, dict[str, Any]] = {}


def spec_fields(cls: type) -> set[str]:
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    return set(SchemaRegistry.get(cls.model_fields["type"].default).asset_spec.model_fields)


def _register_builtin_defaults() -> None:
    """Register the shared non-disk fields, overrides, and comparisons for builtin
    types so every round-trip test file works standalone without import-order
    side effects from another test module."""
    from flow_sdk.builtin.agent import Agent  # noqa: PLC0415
    from flow_sdk.builtin.dataset import Dataset  # noqa: PLC0415
    from flow_sdk.builtin.subagent import SubAgent  # noqa: PLC0415
    from flow_sdk.schema.data_spec.dataset_spec import (  # noqa: PLC0415
        DEFAULT_DATASET_SPEC,
        DataLayoutEnum,
        DatasetSpec,
        FileRef,
        RowKind,
    )

    # Entity plumbing that never reaches disk — DB-side only.
    NOT_ON_DISK[SubAgent] = set(SubAgent.model_fields) - spec_fields(SubAgent) - {"id"}
    NOT_ON_DISK[Agent] = set(Agent.model_fields) - spec_fields(Agent) - {"id", "name"}
    NOT_ON_DISK[Dataset] = set(Dataset.model_fields) - spec_fields(Dataset) - {"id", "rows"}
    row_cls = DEFAULT_DATASET_SPEC.row_type()
    OVERRIDES[Dataset] = {
        "data_layout": DataLayoutEnum.IO_FOLDER,
        "data_source": None,
        "path": None,
        "spec": DatasetSpec.parse({"rows": [{"input": "file_ref", "output": "file_ref"}]}),
        "rows": [row_cls(
            kind=RowKind.EVAL,
            input=FileRef(path="input.txt"),
            output=[FileRef(path="output-1.txt"), FileRef(path="output-2.txt")],
            # `kind` rides in row.json.metadata and is lifted-but-preserved on read
            # (the grammar's reserved-keys rule), so an authored row carries it too.
            metadata={"note": 1, "kind": "eval", "input.json": {"metadata": {"pages": 3}, "data": {}}},
            data={"x": 1},
        )],
    }
    # the written dir is named 0001, which re-mints the row id and sets its key — compare rows without them
    COMPARE[Dataset] = {
        "rows": lambda rows: [r.model_dump(mode="json", exclude={"id", "key", "version"}) for r in rows]
    }


_register_builtin_defaults()
