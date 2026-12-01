"""``SourceConfig`` — the typed config one data driver takes, declared as ``Config`` on its ``Source``.

A driver's ``source.py`` owns the shape of its config the way it owns everything else about itself::

    class FeedConfig(SourceConfig):
        urls: list[Annotated[str, StringConstraints(pattern=r"^https?://")]] = Field(min_length=1)

    class FeedSource(RecordSource, CollectionSource):
        Config = FeedConfig

The manifest's ``config`` catalog keeps only what a form needs to draw a field (label, hint, widget);
the rules — required, pattern, default, type — are this class, and the loader refuses a driver whose
catalog and ``Config`` disagree. A config is VALUE-FREE: a secret is a credential the driver declares
in ``auth``, never a field here.

Three ways a config is read, because three callers want three different things:

* ``Config.model_validate(raw)`` — a create: every rule, and an error names the field.
* ``Config.draft(raw)`` — a form half filled in: the keys that are there and valid, nothing else.
* ``Config.best_match(raw)`` — a stored row: whatever still validates, a default for what does not.
"""
from __future__ import annotations

from typing import Any, ClassVar, Mapping, Optional, Union, get_args, get_origin

from pydantic import ConfigDict, Field, TypeAdapter, ValidationError, model_validator
from pydantic.fields import FieldInfo, PydanticUndefined

from flow_sdk.api.api_types.api_field import Sharing, is_portable
from flow_sdk.schema.data_spec.spec import DataSpec


def config_field(default: Any = PydanticUndefined, *, sharing: Sharing = Sharing.SHARED, **kwargs: Any) -> Any:
    """A config field that says whether its value may reach another machine — the entity fields' own
    ``Sharing``. ``PRIVATE`` is a fact of ONE machine (whose mailbox, a local path): it stays on the
    source's row and is never written to ``data_source.json``, so a teammate who receives the source
    fills in their own. Undeclared fields are ``SHARED``."""
    extra = {**(kwargs.pop("json_schema_extra", None) or {}), "sharing": str(Sharing(sharing))}
    return Field(default, json_schema_extra=extra, **kwargs)


def _is_list(annotation: Any) -> bool:
    origin = get_origin(annotation)
    if origin is Union:
        return any(_is_list(arg) for arg in get_args(annotation) if arg is not type(None))
    return origin in (list, tuple, set, frozenset)


def _number(annotation: Any) -> type | None:
    for candidate in (annotation, *get_args(annotation)):
        if candidate in (int, float):
            return candidate
    return None


def coerce_value(field: FieldInfo, value: Any) -> Any:
    """A value as a person typed it → the field's shape: a list field splits a string on lines (or
    commas, for one line), a number field parses one. Anything else passes through for the
    validator to accept or name."""
    if not isinstance(value, str):
        return value
    annotation = field.annotation
    if _is_list(annotation):
        sep = "\n" if "\n" in value else ","
        return [part.strip() for part in value.split(sep) if part.strip()]
    kind = _number(annotation)
    if kind is not None and value.strip():
        try:
            number = float(value)
        except ValueError:
            return value
        return int(number) if kind is int and number.is_integer() else number
    return value


class ChoiceEntry(DataSpec):
    """One entry a person PICKED from a choosable field: the id the source reads and the name the
    form showed. A typed id beside it stays a plain string."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str = ""


def choice_id(value: Any) -> str:
    """The id a choosable field holds: a typed string as is, a picked entry (``ChoiceEntry`` or its
    stored ``{id, name}``) by its id."""
    entry = value.get("id") if isinstance(value, Mapping) else getattr(value, "id", value)
    return str(entry or "").strip()


class SourceConfig(DataSpec):
    """Base of every driver's ``Config``. Frozen: a config is a value."""

    model_config = ConfigDict(frozen=True)

    #: Fields the application fills (``Source.configure``), never the form: exempt from the catalog.
    derived: ClassVar[tuple[str, ...]] = ()
    #: ``(old list key, single key)`` when this config once read N containers and now reads one: a
    #: stored config still holding the list is split into one source per entry (``split``).
    retired_list: ClassVar[Optional[tuple[str, str]]] = None

    @classmethod
    def validated(cls, data: Mapping[str, Any]) -> "SourceConfig":
        """This config built from ``data``, every rule applied. A failure is a ``ValueError`` naming
        the first field at fault (``config.feed_url is not valid: ftp://x``) — the sentence a create
        route returns as a 400."""
        try:
            return cls.model_validate(data)
        except ValidationError as exc:
            raise ValueError(config_error(exc)) from None

    @classmethod
    def lift(cls, raw: Mapping[str, Any]) -> dict[str, Any]:
        """A config written under older key names, as this class names them. Override to adopt a
        renamed key; every read — create, draft, best match — goes through it."""
        return dict(raw)

    @model_validator(mode="before")
    @classmethod
    def _coerce_strings(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            return data
        fields = cls.model_fields
        return {k: (coerce_value(fields[k], v) if k in fields else v) for k, v in cls.lift(data).items()}

    @classmethod
    def draft(cls, raw: Mapping[str, Any]) -> dict[str, Any]:
        """The keys of ``raw`` this config knows and that validate on their own — a form in
        progress. Unknown and invalid keys are dropped, silently: the form names them."""
        raw = cls.lift(raw or {})
        return {k: v for k, (ok, v) in ((k, _one(cls, k, raw[k])) for k in raw) if ok}

    @classmethod
    def best_match(cls, raw: Mapping[str, Any]) -> dict[str, Any]:
        """A stored config read as well as it can be: every known key that still validates, the
        declared default for one that no longer does. Never raises — a row saved under an older
        rule keeps running on what still makes sense."""
        try:  # the common case: a stored config that is simply valid
            return cls.model_validate(raw or {}).model_dump(mode="json")
        except ValidationError:
            pass
        valid = cls.draft(raw or {})
        out: dict[str, Any] = {}
        for name, field in cls.model_fields.items():
            if name in valid:
                out[name] = valid[name]
            elif not field.is_required():
                default = field.get_default(call_default_factory=True, validated_data=out)
                out[name] = _adapter(cls, name).dump_python(default, mode="json")
        return out

    @classmethod
    def split(cls, raw: Mapping[str, Any]) -> Optional[list[tuple[str, dict[str, Any]]]]:
        """A stored config holding the ``retired_list`` key, as ``(label, config)`` per entry; ``None``
        when there is nothing to split. An entry picked from a choice list keeps its name as the label."""
        if cls.retired_list is None or cls.retired_list[0] not in (raw or {}):
            return None
        old, new = cls.retired_list
        rest = {k: v for k, v in raw.items() if k != old}
        entries = raw[old]
        entries = coerce_value(cls.model_fields[new], entries) if isinstance(entries, str) else entries
        out = []
        for entry in entries if isinstance(entries, (list, tuple)) else [entries]:
            value = entry.get("id") if isinstance(entry, Mapping) and not _one(cls, new, entry)[0] else entry
            label = str((entry.get("name") or entry.get("id")) if isinstance(entry, Mapping) else entry or "")
            if value:
                out.append((label, {**rest, new: value}))
        return out

    @classmethod
    def private_fields(cls) -> frozenset[str]:
        """The fields declared ``Sharing.PRIVATE`` (``config_field``): on the row, never in the file."""
        return frozenset(name for name, field in cls.model_fields.items() if not is_portable(field))

    @classmethod
    def secret_fields(cls) -> list[str]:
        """Fields typed as a secret — which a config must never have."""
        from pydantic import SecretBytes, SecretStr  # noqa: PLC0415

        return [
            name for name, field in cls.model_fields.items()
            if any(arg in (SecretStr, SecretBytes) for arg in (field.annotation, *get_args(field.annotation)))
        ]


def _one(config: type[SourceConfig], name: str, value: Any) -> tuple[bool, Any]:
    field = config.model_fields.get(name)
    if field is None:
        return False, None
    adapter = _adapter(config, name)
    try:
        # Plain JSON values, as a row stores them and a source reads them.
        return True, adapter.dump_python(adapter.validate_python(coerce_value(field, value)), mode="json")
    except ValidationError:
        return False, None


def _adapter(config: type[SourceConfig], name: str) -> TypeAdapter:
    """One field's validator, kept on its class so a reloaded driver's old class takes its cache with it."""
    cache = config.__dict__.get("_field_adapters")
    if cache is None:
        cache = {}
        setattr(config, "_field_adapters", cache)
    if name not in cache:
        from typing import Annotated  # noqa: PLC0415

        field = config.model_fields[name]
        cache[name] = TypeAdapter(Annotated[(field.annotation, *field.metadata)]) if field.metadata else TypeAdapter(field.annotation)
    return cache[name]


def config_error(exc) -> str:
    """A ``Config`` validation failure as the sentence the create route returns: the first field at
    fault, ``config.<field> is required`` or ``config.<field> is not valid: <value>``."""
    first = exc.errors()[0]
    name = ".".join(str(part) for part in first.get("loc", ())[:1]) or "config"
    value = first.get("input")
    if first.get("type") == "missing" or value in ("", [], None) or (isinstance(value, str) and not value.strip()):
        return f"config.{name} is required"
    return f"config.{name} is not valid: {value}"


__all__ = ["ChoiceEntry", "SourceConfig", "choice_id", "coerce_value", "config_error"]
