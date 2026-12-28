"""``DataSpec`` — the base of every shape.

A shape declared in *source* is a subclass. A shape that arrives **as data** —
a dataset's contract in ``dataset.json``, an agent's ``input``/``output`` in its
frontmatter — is parsed by ``DataSpec.parse`` into an *anonymous* subclass via
``create_model``. Either way it is a real Pydantic class: validation, error
reporting and JSON Schema are Pydantic's own. One type system, not two, and a
field typed ``DataSpec`` means "any shape."

The authoring form has NO keywords. It mirrors a Python annotation one-to-one,
and those are the only three shapes an annotation can take:

    "string"                      ->  str            (a bare kind)
    {"category": "string", ...}   ->  class X: category: str   (an object)
    ["string"]                    ->  list[str]      (a one-element list)

A dict is ALWAYS an object whose keys are field names, so ``{"kind": "int"}``
is a one-field object called ``kind`` — which is why the registration hook is
named ``spec_kind``, not ``kind``: a user must be free to author a field of
that name.

``spec_kind`` is the connector between a shape and a value: an ordinary
dot-path tag (``flow_sdk/tags/grammar.py``) resolved through the ONE
``SchemaRegistry``. Reserved primitives resolve to Python types; a registered
kind to its class; anything else is **anonymous** — legal, opaque (``Any``),
never minted. A named subclass registers itself; a Pydantic parametrization
(``RowSpec[A, B]``) inherits its origin's kind and deliberately does NOT.

A shape is a CLASS, and a class is not a Pydantic value. A field that DECLARES
one holds the authoring form instead (``_form.ShapeForm``) and compiles it
where a class is actually needed — which is what keeps ``agent.json`` both
human-readable and free of a live class in a data field.
"""

from __future__ import annotations

import hashlib
import json
import threading
import types
from enum import Enum
from pathlib import PurePath
from typing import Annotated, Any, ClassVar, Literal, Optional, Union, get_args, get_origin
from weakref import WeakValueDictionary

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Discriminator,
    PlainSerializer,
    Tag,
    create_model,
    model_validator,
)

from flow_sdk.schema.data_spec._namespace import current as current_ns
from flow_sdk.schema.data_spec._namespace import qualified
from flow_sdk.tags.grammar import normalize_tag

# Compiled anonymous subclasses, keyed by canonical authoring form so two
# identical shapes share one class WHILE one is in use. Weak-valued: an inline
# form edited away in a data schema is a class nobody annotates any more, and
# it must be freed with the declared class that held it.
_COMPILED: "WeakValueDictionary[str, type]" = WeakValueDictionary()
# Two threads compiling one form get ONE class: values of two equal-looking classes never compare equal.
_COMPILED_LOCK = threading.Lock()


class DataSpec(BaseModel):
    """The base of every shape. Subclass it; or let ``parse`` subclass it for you."""

    #: The shape's name in the tag ontology. ``""`` ⇒ anonymous (unregistered).
    spec_kind: ClassVar[str] = ""
    #: The field a value of this kind is called by, where one is shown by itself (``flow_sdk.values.title_of``).
    title_field: ClassVar[str] = ""
    # Optional asset filesystem contract. Values and row-only specs declare none.
    # Class metadata, never document fields or wire payload keys.
    main_file: ClassVar[str | None] = None
    file_ext: ClassVar[str | None] = None
    file_names: ClassVar[tuple[str, ...]] = ()
    file_extensions: ClassVar[tuple[str, ...]] = ()
    manifest_layout: ClassVar[str | None] = None
    #: The authoring form an anonymous subclass was compiled from — what it
    #: dumps back to. ``None`` on hand-written subclasses.
    __authoring__: ClassVar[Any] = None
    #: The name this class is REGISTERED under — ``spec_kind`` qualified by the
    #: namespace that was loading when the class body ran. It is what a dump
    #: writes, so the tag on the wire is the key a read looks up. Ours is the
    #: bare kind (the default is silent), so this differs from ``spec_kind``
    #: only for an externally authored asset. Stamped at registration, below.
    __spec_tag__: ClassVar[str] = ""

    #: ``frozen``: a spec is a VALUE — a launch payload, a file header, an
    #: ingestion envelope. Nothing downstream may edit one in place and hand it
    #: on, because the next reader would have no way to tell what it was handed.
    #: Build a changed one with ``model_copy(update=...)``.
    #:
    #: ``extra="forbid"``: a misspelled key must fail loudly rather than yield a
    #: row with an empty field. The corollary is that a constructor reading a
    #: FOREIGN dict must project field by field rather than splat it — the hop is
    #: deliberately lossy, and that is the contract.
    model_config = ConfigDict(extra="forbid", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def _refuse_bare_generic(cls, value: Any) -> Any:
        """An unparametrized generic silently validates against its TypeVar
        BOUNDS (``DataSpec`` has no required fields, so junk passes). Refuse it.
        A non-generic class has no parameters, so this is a no-op everywhere else."""
        if cls.__pydantic_generic_metadata__["parameters"]:
            raise TypeError(
                f"{cls.__name__} is generic — validate through a parametrization "
                f"({cls.__name__}[...]), not the bare class"
            )
        return value

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        """Register a NAMED subclass under its kind. ``__pydantic_init_subclass__``
        (not ``__init_subclass__``) is the hook that sees the built ``model_fields``."""
        super().__pydantic_init_subclass__(**kwargs)
        assert "spec_kind" not in cls.model_fields, (
            f"{cls.__name__}: `spec_kind` is a ClassVar — annotating it makes it a field"
        )
        # The class's OWN declaration, never an inherited one. A subclass that
        # names no kind inherits the ClassVar, and registering it rebinds the
        # parent's name to the narrower class: ``FileDataPage`` did exactly that
        # to ``DataPage``, so ``source.page`` resolved to the subclass and a
        # plain page no longer validated against its own kind.
        declares_own = "spec_kind" in cls.__dict__
        if declares_own and cls.spec_kind and cls.__pydantic_generic_metadata__["origin"] is None:
            from flow_sdk.fs_store.schema_registry import SchemaRegistry  # lazy: avoid import cycle

            # Whose ontology this kind belongs to. The loader importing an
            # externally authored asset declares it, so such an asset cannot mint
            # into ours even by declaring the same string a shipped asset does.
            # Ours declares nothing and the kind is written bare.
            # ``register_kind`` stamps the name it binds onto the class, so the
            # registry and ``__spec_tag__`` cannot disagree about what this class
            # is called — registering IS naming.
            SchemaRegistry.register_kind(qualified(cls.spec_kind, current_ns()), cls)

    @classmethod
    def parse(cls, data: Any) -> type:
        """The authoring form → a type. Idempotent on a type."""
        if isinstance(data, type) or get_origin(data) is list:
            return data
        return _compile(_normalize_form(data))

    @classmethod
    def authoring_form(cls) -> Any:
        """What this shape looks like, in the authoring form.

        NOT called ``shape``: a spec may legitimately declare a field of that
        name (``ResolvedSecrets.shape``), and a method sharing
        a field's name silently wins — the same collision that once made
        ``ComputeOp.check()`` call a field and drop it from the document.

        The inverse of ``parse``, and a classmethod for the same reason
        ``parse`` is one: a round trip whose two halves live at different
        altitudes — one on the class, one a module function you must import —
        reads as two unrelated facilities rather than one contract.

        This is the ONE accessor. ``model_json_schema()`` is pydantic's
        rendering, for tools; this is ours, and it is what a document holds.
        """
        return to_authoring_form(cls)

    def save(self, root: "Any", *, carrier: "Any" = None) -> str:
        """Write this value into *root*; return the folder's id.

        The folder IS the value: what lands there is enough to move it, copy it
        or hand it to another machine. Where each field goes is read off its
        TYPE (``io/placement.py``) — a value inlines, a document becomes a file,
        a list or dict of shapes becomes a directory.

        A two-line delegate on purpose: ``data_spec`` stays stdlib + pydantic,
        and ``io`` is imported lazily so a process that never saves anything
        never pays for it — the same guard ``parse`` uses for the registry.
        """
        from flow_sdk.schema.data_spec.io import save as _save  # noqa: PLC0415 — cycle-safe: lazy

        return _save(self, root, carrier=carrier)

    @classmethod
    def load(cls, root: "Any") -> "DataSpec":
        """Read a value of this shape back out of *root*. Inverse of ``save``."""
        from flow_sdk.schema.data_spec.io import load as _load  # noqa: PLC0415 — cycle-safe: lazy

        return _load(cls, root)

    def __hash__(self) -> int:
        """A spec is a VALUE, so it is hashable — and ``frozen=True`` alone did
        not deliver that: any ``dict`` or ``list`` field made ``hash()`` raise,
        which is most specs here.

        Hashes the FIELD VALUES, because that is what ``__eq__`` compares. An
        earlier version hashed the JSON dump and memoized it into
        ``__dict__`` — and ``model_copy(update=...)`` copies ``__dict__``
        verbatim, so a copy carried its ORIGINAL hash: ``c == y`` while
        ``hash(c) != hash(y)``, and a dict lookup on an equal value raised
        ``KeyError``. Equality is the contract; the hash follows it or it is
        wrong.
        """
        return hash((type(self), _freeze(self.__dict__)))


#: ``?<shape>`` — the value may be absent. ``enum:a|b`` — one of these strings. ``{"*": <shape>}`` —
#: a map from any key to that shape. Input-side only: ``to_authoring_form`` of a HAND-WRITTEN
#: spec still renders ``Optional[X]`` as ``X`` and a ``Literal`` as ``"string"`` (§ above), so no
#: existing form changes; a class COMPILED from one of these keeps the form it was given.
OPTIONAL_MARK = "?"
#: ``"?[kind]"`` — an optional LIST: the one way to mark a list field optional, since ``?`` only
#: prefixes a string and ``[kind]`` as JSON is a list. Inside the brackets is any string form.
LIST_OPEN, LIST_CLOSE = "[", "]"


def _list_string(form: str) -> str | None:
    """The element form of ``"[kind]"``, or None when ``form`` is not that."""
    if form.startswith(LIST_OPEN) and form.endswith(LIST_CLOSE) and len(form) > 2:
        return form[1:-1]
    return None
ENUM_PREFIX = "enum:"
MAP_KEY = "*"
#: ``a.kind|b.kind`` (no ``enum:``) -- a REFERENCE to one stored value of any of these kinds
#: (``<kind>.id.<uuid>``): a link that may point at rows of several kinds.
KIND_UNION = "|"


def _is_map_form(form: Any) -> bool:
    return isinstance(form, dict) and list(form) == [MAP_KEY]


def _field_def(form: Any) -> tuple:
    """``(annotation, default)`` for one field of an object form: an optional one defaults to None.

    A field whose shape is a registered kind holds a value of it -- or a REFERENCE to one stored
    value, ``<kind>.id.<uuid>`` (``value_ref``): a row points at a shared value instead of copying
    it. A slot or a list element is not a field, so it stays the schema itself.

    Which of the two is decided by the input (a string is a reference), so a value that does not fit
    reports the value's errors alone -- ``icp.value.type: Input should be 'gtm.icp'`` -- not those
    plus "Input should be a valid string" from the branch it was never meant for."""
    optional = isinstance(form, str) and form.startswith(OPTIONAL_MARK)
    inner = form[len(OPTIONAL_MARK):] if optional else form
    annotation = _linkable(inner)
    return (Optional[annotation], None) if optional else (annotation, ...)


def _linkable(form: Any) -> Any:
    """The type of a field or a list element written as ``form``: a kind's value OR a reference to one
    stored value of it (``<kind>.id.<uuid>``) -- one row points at another instead of copying it."""
    annotation = _compile(form)
    if isinstance(form, str) and isinstance(annotation, type) and issubclass(annotation, DataSpec):
        from flow_sdk.schema.data_spec.value_ref import value_ref  # noqa: PLC0415

        annotation = Annotated[  # type: ignore[assignment]
            Union[Annotated[annotation, Tag("value")], Annotated[value_ref(form), Tag("ref")]],
            Discriminator(_value_or_ref),
        ]
    return annotation


def _value_or_ref(held: Any) -> str:
    return "ref" if isinstance(held, str) else "value"


def _compile(form: Any) -> type:
    """A NORMALIZED form → a type. Children are already normalized, so this
    never re-walks them — the top-level ``_normalize_form`` is the one pass."""
    if isinstance(form, str):
        if form.startswith(OPTIONAL_MARK):
            return Optional[_compile(form[len(OPTIONAL_MARK):])]  # type: ignore[return-value]
        element = _list_string(form)
        if element is not None:
            return list[_linkable(element)]  # type: ignore[misc]
        if form.startswith(ENUM_PREFIX):
            return Literal[tuple(form[len(ENUM_PREFIX):].split("|"))]  # type: ignore[return-value]
        if KIND_UNION in form:
            from flow_sdk.schema.data_spec.value_ref import value_ref  # noqa: PLC0415

            return value_ref(form)  # type: ignore[return-value]
        from flow_sdk.schema.data_spec._kinds import resolve_kind  # lazy: registry import

        return resolve_kind(form)
    if isinstance(form, list):
        return list[_linkable(form[0])]  # type: ignore[misc]
    if _is_map_form(form):
        return dict[str, _compile(form[MAP_KEY])]  # type: ignore[misc]
    key = _canonical(form)
    hit = _COMPILED.get(key)
    if hit is None:
        hit = create_model(  # type: ignore[call-overload]
            "Spec_" + hashlib.sha1(key.encode()).hexdigest()[:8],
            __base__=DataSpec,
            spec_kind=(ClassVar[str], ""),
            __authoring__=(ClassVar[Any], form),
            **{name: _field_def(child) for name, child in form.items()},
        )
        with _COMPILED_LOCK:   # around the keeping alone: compiling takes the declared kinds' own lock
            hit = _COMPILED.setdefault(key, hit)
    return hit


def _normalize_form(form: Any) -> Any:
    """Kind strings through the tag grammar, structure untouched. Raises on a
    malformed kind — at the write, where the file is still in hand."""
    if isinstance(form, str):
        if form.startswith(OPTIONAL_MARK):
            return OPTIONAL_MARK + _normalize_form(form[len(OPTIONAL_MARK):])
        element = _list_string(form)
        if element is not None:
            return LIST_OPEN + _normalize_form(element) + LIST_CLOSE
        if form.startswith(ENUM_PREFIX):
            values = form[len(ENUM_PREFIX):].split("|")
            if not all(v.strip() for v in values) or len(set(values)) != len(values):
                raise ValueError(f"an enum is distinct, non-empty values joined by '|'; got {form!r}")
            return form
        if KIND_UNION in form:
            kinds = [normalize_tag(k) for k in form.split(KIND_UNION)]
            if len(kinds) < 2 or len(set(kinds)) != len(kinds):
                raise ValueError(f"a link to several kinds is distinct kinds joined by '|'; got {form!r}")
            return KIND_UNION.join(kinds)
        return normalize_tag(form)
    if isinstance(form, dict):
        return {name: _normalize_form(child) for name, child in form.items()}
    if isinstance(form, list):
        if len(form) != 1:
            raise ValueError(
                "a list shape carries exactly one element — the shape every "
                f"element has; got {len(form)}"
            )
        return [_normalize_form(form[0])]
    raise ValueError(
        f"a shape is a kind string, an object or a one-element list; got {type(form).__name__}"
    )


def _freeze(value: Any) -> Any:
    """A value as something hashable, preserving equality.

    Only the three containers pydantic actually puts in a field need it; a
    nested ``DataSpec`` hashes through ``__hash__`` above, recursively.
    """
    if isinstance(value, dict):
        return tuple(sorted((k, _freeze(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze(v) for v in value)
    return value


def _canonical(form: Any) -> str:
    return json.dumps(form, sort_keys=True, separators=(",", ":"))


class NoAuthoringForm(ValueError):
    """A type the authoring grammar cannot express.

    Names the OUTER class as well as the inner type: the walk recurses into
    fields, and an error that named only the inner type left a reader hunting
    for which spec contained it.
    """

    def __init__(self, inner: Any, owner: Any = None) -> None:
        where = f" (in {getattr(owner, '__name__', owner)})" if owner is not None else ""
        super().__init__(f"no authoring form for {inner!r}{where}")
        self.inner, self.owner = inner, owner


def to_authoring_form(t: Any) -> Any:
    """A type → the authoring form that produces it. Inverse of ``parse``.

    ``Optional[X]`` renders as ``X``. Whether a value may be ABSENT is
    behaviour, not shape: the RENDERED form has three forms and no marks (§2),
    and a missing value simply is not written. (``?X`` exists on the input side
    only -- see ``OPTIONAL_MARK`` -- so no rendered form changes.) Before this,
    any schema with an optional field had NO authoring form at all, which
    quietly excluded 13 of them.
    """
    from flow_sdk.schema.data_spec._kinds import PRIMITIVE_NAMES  # noqa: PLC0415

    # A form is already a form. Callers increasingly hold one (``ShapeForm``
    # stores the form, not a class), and an unhashable dict used to reach the
    # membership test below and raise ``unhashable type`` instead of saying so.
    if isinstance(t, (dict, list, str)):
        return _normalize_form(t)
    if isinstance(t, type) and issubclass(t, dict) and t is not dict:
        # A storage flavour of a builtin (``FreeForm`` is a ``dict``). The
        # rendered form has no map (``{"*": X}`` is input-only), so this has
        # none either — but it must FAIL
        # AS A MAP, naming ``dict``, or the reason reads as "some unknown
        # class" and nobody can tell a grammar gap from a missing registration.
        raise NoAuthoringForm(dict, t)
    origin = get_origin(t)
    if origin is Annotated:
        # ``NonBlank`` is ``Annotated[str, StringConstraints(...)]``: still a
        # string on disk. The constraint is a validation RULE, and the grammar
        # carries no rules — same reason ``Optional`` unwraps.
        return to_authoring_form(get_args(t)[0])
    if origin in (Union, types.UnionType):
        arms = [a for a in get_args(t) if a is not type(None)]
        if len(arms) == 1:          # Optional[X] — the shape is X
            return to_authoring_form(arms[0])
        raise NoAuthoringForm(t)    # a genuine either/or has no single shape
    if get_origin(t) is Literal:
        # A closed set of literals is a string (or int) on disk; WHICH values
        # are allowed is a validation rule, and the grammar carries no rules.
        return "string" if all(isinstance(a, str) for a in get_args(t)) else "int"
    if isinstance(t, type) and issubclass(t, PurePath):
        return "string"          # a path is text on disk, nothing more
    if isinstance(t, type) and issubclass(t, Enum):
        # A closed set of strings is a string on disk; the values are a
        # validation rule, which the grammar deliberately cannot carry.
        return "string" if issubclass(t, str) else "int"
    if t in PRIMITIVE_NAMES:
        return PRIMITIVE_NAMES[t]
    if isinstance(t, type) and issubclass(t, str):
        # A ``str`` subclass that is NOT a registered primitive is still a
        # string on disk — ``Text`` differs only in where ``save`` puts it,
        # which is a placement fact, not a shape one. Asked AFTER the primitive
        # table so a subclass that does claim a kind keeps its own name.
        return "string"
    if get_origin(t) is list:
        (inner,) = get_args(t)
        return [to_authoring_form(inner)]
    if getattr(t, "spec_kind", ""):
        # The REGISTERED name, for the same reason a dumped value carries it: an
        # external's authoring form must name a kind that resolves.
        return spec_tag(t)
    if getattr(t, "__authoring__", None) is not None:
        return t.__authoring__
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    kind = SchemaRegistry.kind_for(t)
    if kind is not None:
        return kind
    fields = getattr(t, "model_fields", None)
    if fields is not None:   # a hand-written, unregistered subclass: describe it
        out = {}
        for name, field in fields.items():
            try:
                out[name] = to_authoring_form(field.annotation)
            except NoAuthoringForm as exc:
                raise NoAuthoringForm(exc.inner, t) from exc
        return out
    raise NoAuthoringForm(t)


def spec_tag(value: Any) -> str:
    """The name a value is WRITTEN under — its class's registered name.

    Every place that puts a kind on the wire goes through here, because the tag
    written has to be the key a read looks up. Ours is bare (the default is silent),
    so this is ``spec_kind`` for everything we ship; an externally authored class
    carries its namespace, and writing the bare name instead left its values
    unreadable by the very class that minted them.

    Takes a value or a class; the stamp is inherited exactly as ``spec_kind`` is, so
    a subclass that declares no kind of its own writes what its parent writes.
    """
    cls = value if isinstance(value, type) else type(value)
    return getattr(cls, "__spec_tag__", "") or getattr(cls, "spec_kind", "")


class Tagged:
    """``Tagged[T]`` — a field holding a VALUE whose concrete class is restored by kind.

    A dump adds ``spec_kind`` beside the value's fields; a load pops it, resolves the class
    through the registry and validates the rest as that class, then Pydantic checks it against
    ``T``. A dict without ``spec_kind`` validates as ``T`` itself, so ``Item(data={...})`` keeps
    reading naturally. An unregistered class dumps without a tag and cannot be restored — that
    is the point of registering.
    """

    def __class_getitem__(cls, item: Any) -> Any:
        return Annotated[item, BeforeValidator(_by_kind), PlainSerializer(_with_kind, return_type=dict)]


def _by_kind(value: Any) -> Any:
    if not isinstance(value, dict) or "spec_kind" not in value:
        return value
    from flow_sdk.schema.data_spec._kinds import resolve_kind  # noqa: PLC0415 — registry import

    rest = dict(value)
    kind = rest.pop("spec_kind")
    shape = resolve_kind(kind)
    if shape is Any:
        raise ValueError(f"unknown spec_kind {kind!r}: the class must be registered before its values are read")
    return shape.model_validate(rest)


def _with_kind(value: DataSpec, info: Any) -> dict:
    """The tag written is the key registered — ``_by_kind`` looks up what this wrote.

    An externally authored asset registers under ``--ns--.<kind>``; writing the bare
    ``spec_kind`` instead left every value it minted unreadable, by the class that
    minted it, in the same process.
    """
    dumped = value.model_dump(mode=info.mode)
    tag = spec_tag(value)
    return {"spec_kind": tag, **dumped} if tag else dumped


def validation_summary(exc: Any) -> str:
    """A ``ValidationError`` as one line a person can read: ``status: Input should be ...; title: ...``."""
    return "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'root'}: {e['msg']}" for e in exc.errors())
