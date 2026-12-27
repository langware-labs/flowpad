"""One dependency — the single shape every asset says what it needs in (``docs/connections.md``).

An entry names exactly one target:

* ``ref`` — an asset by id (``<type>-<uuid>`` or ``<kind>.id.<uuid>``);
* ``source`` — a location (``git+…``, ``hub:<id>``, ``file:<path>``), a project's root file only;
* ``kind`` (+ ``match``) — ANY asset of that kind whose fields match: "I need this provider, whichever account";
* ``credential`` — a Credential by name, or one declared inline (a sub-spec of the asset's own spec);
* ``connection`` — a provider's connection with the group and scopes it must cover.

The older shapes — a driver's ``auth`` and ``permissions``, a source's ``required_capabilities``, an
agent's authored ``requirements`` — all read into this one (``flow_sdk/dependencies/declared.py``).
"""

from __future__ import annotations

from typing import Annotated, ClassVar, Optional, Union

from pydantic import BeforeValidator, ConfigDict, Field, field_validator, model_validator

from flow_sdk.schema.data_spec.connection_need_spec import ConnectionNeedSpec
from flow_sdk.schema.data_spec.credential_spec import CredentialSpec
from flow_sdk.schema.data_spec.spec import DataSpec

#: The vault used by a driver's machine-secret shorthand.
MACHINE_VAULT = "machine"

#: The targets an entry names exactly one of.
TARGETS = ("ref", "source", "kind", "credential", "connection")


class DependencySpec(DataSpec):
    """One thing an asset needs. ``label`` is the human name; the key it is declared under is the handle."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)
    spec_kind: ClassVar[str] = "dependency"

    ref: str = ""
    source: str = ""
    #: ``path`` descends into a ``source`` (a folder of a git repo).
    path: str = "."
    kind: str = ""
    #: ``kind`` only: the fields an asset of that kind must have (``{"<field>": "<value>"}``), or a
    #: dot-path prefix of its kind (``"mail"`` matches a capability ``mail.<variant>``).
    match: Union[str, dict[str, str]] = Field(default_factory=dict)
    credential: Union[str, CredentialSpec, None] = None
    connection: Optional[ConnectionNeedSpec] = None
    #: ``credential`` only: ``{value key: variable}`` — the keys the asset's code is handed its values under,
    #: and which variable each is read from (empty: what the credential requires).
    vars: dict[str, str] = Field(default_factory=dict)
    #: The permissions (``permission.<provider>.<...>``) this need grants: the words requirements, consent
    #: and readiness speak. A write permission is asked only by an asset that writes.
    permissions: list[str] = Field(default_factory=list)
    optional: bool = False
    #: The hub makes this credential's value for a deployment at Launch (a read-only cloud key), so the person
    #: need not type one. A credential's only.
    hub_made: bool = False
    label: Optional[str] = Field(default=None, alias="name")
    description: Optional[str] = None
    why: str = ""

    @field_validator("ref")
    @classmethod
    def _an_id(cls, value: str) -> str:
        from flow_sdk.schema.data_spec.flow_json_spec import parse_id  # noqa: PLC0415

        value = value.strip()
        if value and parse_id(value) is None:
            raise ValueError(f"{value!r}: ref is an id (<type>-<uuid> or <kind>.id.<uuid>)")
        return value

    @field_validator("source")
    @classmethod
    def _a_location(cls, value: str) -> str:
        from flow_sdk.schema.data_spec.flow_json_spec import parse_source  # noqa: PLC0415

        value = value.strip()
        if value and parse_source(value).kind == "ref":
            raise ValueError(f"{value!r}: an id is a ref; source is a location (git+, hub: or file:)")
        return value

    @field_validator("path", mode="before")
    @classmethod
    def _inside(cls, value: object) -> str:
        from flow_sdk.fs_store.origin.fs_origin import is_safe_rel_path  # noqa: PLC0415
        from flow_sdk.schema.data_spec.flow_json_spec import _clean_path  # noqa: PLC0415

        path = _clean_path(value)
        if path != "." and not is_safe_rel_path(path):
            raise ValueError(f"path {path!r} must stay inside the source")
        return path

    @model_validator(mode="after")
    def _one_target(self) -> "DependencySpec":
        named = [t for t in TARGETS if getattr(self, t)]
        if len(named) != 1:
            raise ValueError(f"a dependency names exactly one of {', '.join(TARGETS)}; got {named or 'none'}")
        if self.match and not self.kind:
            raise ValueError("match narrows a kind: give kind with it")
        if self.hub_made and not self.credential:
            raise ValueError("hub_made marks a credential the hub makes: give credential with it")
        if self.vars and not self.credential:
            raise ValueError("vars name the variables of a credential: give credential with them")
        if self.path != "." and not self.source:
            raise ValueError("path descends into a source; an id names its asset whole")
        return self

    @property
    def inline_credential(self) -> Optional[CredentialSpec]:
        """A Credential with its own sign-in or variable mapping, beyond plain env or machine-secret shorthand."""
        spec = self.credential
        if not isinstance(spec, CredentialSpec):
            return None
        if spec.signin_methods:
            return spec
        for key, name in self.vars.items():
            if key != name and name in spec.vars:
                ref = spec.vars[name].secret_ref
                if ref is None or ref.vault != MACHINE_VAULT:
                    return spec
        return None

    @property
    def target(self) -> str:
        """Which of :data:`TARGETS` this entry names."""
        return next(t for t in TARGETS if getattr(self, t))

    @property
    def located(self) -> str:
        """The id or location as written — what the asset walk fetches; empty for the other targets."""
        return self.ref or self.source

    @classmethod
    def of(cls, value: Union[str, dict, "DependencySpec"]) -> "DependencySpec":
        """An entry as written: a bare string is an id (``ref``) or a location (``source``)."""
        if isinstance(value, DependencySpec):
            return value
        if isinstance(value, str):
            from flow_sdk.schema.data_spec.flow_json_spec import parse_source  # noqa: PLC0415

            raw = value.strip()
            return cls(ref=raw) if parse_source(raw).kind == "ref" else cls(source=raw)
        return cls.model_validate(value)


def matches_of(dependencies: Optional[dict], kind: str) -> list[str]:
    """The names a ``kind`` dependency matches by (``{"kind": "tool", "match": "gcloud"}`` → ``gcloud``)."""
    return [d.match for d in (dependencies or {}).values() if d.kind == kind and isinstance(d.match, str)]


def sign_in_auth(dependencies: dict) -> Optional[dict]:
    """The ``auth`` a driver's runtime reads (value keys, connector), computed from the FIRST of its
    ``dependencies`` — the one its sources sign in with. ``None`` when that entry is no sign-in."""
    if not dependencies:
        return None
    dep = DependencySpec.of(next(iter(dependencies.values())))
    if (conn := dep.connection) is not None:
        return {"connector": conn.provider, "group": conn.group, "scopes": list(conn.scopes)}
    if isinstance(dep.credential, str):
        return {"credential": dep.credential, "vars": dict(dep.vars)} if dep.vars else None
    if inline := dep.inline_credential:
        return {"credential": inline.name, "vars": dep.vars or {n: n for n in inline.vars}}
    if isinstance(dep.credential, CredentialSpec) and dep.vars:
        variables = dep.credential.vars
        refs = {key: variables[env].secret_ref for key, env in dep.vars.items() if env in variables}
        if all(key == env for key, env in dep.vars.items()) and not any(refs.values()):
            return {"env": list(dep.vars)}
        return {"secrets": {key: (ref.key if ref is not None else "") for key, ref in refs.items()}}
    return None


def _entries(value):
    from flow_sdk.schema.data_spec.flow_json_spec import _dependency_name  # noqa: PLC0415

    return {_dependency_name(name): DependencySpec.of(entry) for name, entry in (value or {}).items()}


#: The one field an asset document declares its needs in, by handle — any spec adds
#: ``dependencies: Dependencies = Field(default_factory=dict)``.
Dependencies = Annotated[dict[str, DependencySpec], BeforeValidator(_entries)]


class DependentSpec(DataSpec):
    """A value whose only job is to declare needs (and the base for one that adds nothing else)."""

    dependencies: Dependencies = Field(default_factory=dict)


__all__ = ["sign_in_auth", "TARGETS", "ConnectionNeedSpec", "Dependencies", "DependencySpec", "DependentSpec"]
