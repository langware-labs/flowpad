"""``credential.json`` — the on-disk shape of a ``Credential``.

A credential declares WHAT is needed, never a value:

* ``kind: env`` (the default) — a named set of environment variables. Where their values live is each
  Deployment's (``DeploymentSecretsSpec``).
* ``kind: oauth`` — a grant from ``provider`` covering ``scopes``, given by a person in a browser. The
  token lives with the connection (this instance's encrypted store, or the hub), never in a variable.

See ``credential_contract``.
"""
from __future__ import annotations

import re
from typing import Any, ClassVar, Optional

from pydantic import ConfigDict, Field, SerializationInfo, field_validator, model_serializer, model_validator

from flow_sdk.flowpad_types.enums.lm_provider_enums import LMApiProvider
from flow_sdk.schema.data_spec.compute_op_spec import CliOp
from flow_sdk.schema.data_spec.connection_need_spec import ConnectionNeedSpec
from flow_sdk.schema.data_spec.credential_contract import (
    CredentialKind,
    CredentialRequirement,
    CredentialVarKind,
    Requirement,
    as_requirement,
    assert_value_free,
    is_valid_env_var,
)
from flow_sdk.schema.data_spec.credential_status_spec import CredentialWaySpec, SignInVerdictSpec, ways  # noqa: F401 — SignInVerdictSpec: its old home
from flow_sdk.schema.data_spec.io.native import Text
from flow_sdk.schema.data_spec.secret_vault_spec import SecretRefSpec
from flow_sdk.schema.data_spec.setup_stage_spec import SetupStageSpec, unique_stages
from flow_sdk.schema.data_spec.spec import DataSpec

#: 3: a file whose sign-in methods are its own field. A Flowpad that reads only 2 refuses it rather than
#: misread it (it would ask for every value and ignore a sign-in). A file without methods is still written 2.
CURRENT_SCHEMA = 3
READABLE_SCHEMAS = (2, 3)

LM_PROVIDERS = tuple(p.value for p in LMApiProvider if p is not LMApiProvider.FLOWPAD)

#: The name is the folder name, so it must be a path segment.
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

#: Where-keys a manifest carried before deployments held them (0.2.178). Dropped on read; the boot
#: lift (``migration_2026_09_credential_stores``) moves them onto deployments and off the file.
LEGACY_STORE_KEYS = ("value_store", "environments")


class CredentialVarSpec(DataSpec):
    """One environment variable a credential is made of.

    A near-copy of ``FieldHints`` (``data_driver.py``) without
    ``type``/``default``: an env var value is always a string, and a default for
    a secret would write a value nobody typed.
    """

    label: str = ""
    #: What this variable is for — shown under the input.
    hint: str = ""
    placeholder: str = ""
    #: ``MUST`` (the app does not work without it), ``OPTIONAL``, or ``ONE_OF`` (any one of the
    #: credential's ``ONE_OF`` variables is enough). Defaults MUST — an unmarked variable stays
    #: required, the safe direction to be wrong in.
    required: Requirement = CredentialRequirement.MUST
    #: Regex the value must match.
    pattern: str = ""
    advanced: bool = False
    #: Marks the variable that names the remote account (``GMAIL_ADDRESS``).
    account_key: bool = False
    #: Masks the input. Defaults TRUE — the safe direction to be wrong in.
    secret: bool = True
    #: ``text`` (the value), ``file`` (a file's content, kept as a file; the variable holds its path),
    #: ``cli`` (a sign-in a command-line tool holds: no value, ``login`` and ``check`` instead) or
    #: ``oauth`` (a grant from ``provider`` covering ``scopes``: no value, the connection holds it).
    kind: CredentialVarKind = CredentialVarKind.TEXT
    #: cli: the command a person runs to sign in, per OS.
    login: Optional[CliOp] = None
    #: cli: the command that exits 0 when the sign-in is there, per OS.
    check: Optional[CliOp] = None
    #: oauth: the connection provider the grant is from, and the scopes it must cover.
    provider: str = ""
    scopes: list[str] = Field(default_factory=list)
    #: oauth: the provider's scope group the grant is (``gmail``), each with its own token; empty — the default.
    group: str = ""
    #: Where to get this particular value.
    help_url: str = ""
    #: ONE_OF: the way this variable belongs to. ONE_OF variables sharing a ``way`` are given together
    #: (an address and its app password); empty — the variable is a way of its own, named after itself.
    way: str = ""
    #: The secret ref: the project vault (``secret_vaults`` in ``project_manifest.json``) and key
    #: where a teammate's copy of the value is fetched from. None: not published to any vault.
    #: A name, never a value; meaningful only for a variable that holds one.
    secret_ref: Optional[SecretRefSpec] = None

    def store_key(self, env_var: str) -> str:
        """The key this variable's value has in its vault: the ref's key, else its own name."""
        return self.secret_ref.key if self.secret_ref is not None else env_var

    @property
    def is_must(self) -> bool:
        return self.required is CredentialRequirement.MUST

    @property
    def is_one_of(self) -> bool:
        return self.required is CredentialRequirement.ONE_OF

    @property
    def is_cli(self) -> bool:
        return self.kind is CredentialVarKind.CLI

    @property
    def is_oauth(self) -> bool:
        return self.kind is CredentialVarKind.OAUTH

    @property
    def holds_value(self) -> bool:
        """A store keeps a value for it — not a sign-in (``cli``) or a grant (``oauth``), which live elsewhere."""
        return not (self.is_cli or self.is_oauth)

    @property
    def login_command(self) -> str:
        """cli: the sign-in command for this machine's OS; empty when there is none."""
        return (self.login.command_for() or "") if self.login is not None else ""

    @model_validator(mode="after")
    def _cli_rules(self) -> "CredentialVarSpec":
        if self.is_cli and (self.login is None or self.check is None):
            raise ValueError("a cli variable declares its login and its check")
        if not self.is_cli and (self.login is not None or self.check is not None):
            raise ValueError("login and check belong to a cli variable (kind: cli)")
        if self.is_oauth and not self.provider:
            raise ValueError("an oauth variable names its provider")
        if not self.is_oauth and (self.provider or self.scopes or self.group):
            raise ValueError("provider, scopes and group belong to an oauth variable (kind: oauth)")
        if self.is_oauth and not self.is_one_of:
            raise ValueError("an oauth variable is one way of a ONE_OF group (required: ONE_OF)")
        if self.way and not self.is_one_of:
            raise ValueError("a way belongs to a ONE_OF variable (required: ONE_OF)")
        return self

    @field_validator("provider")
    @classmethod
    def _provider_name(cls, value: str) -> str:
        return str(value or "").strip().lower()


class SignInMethodSpec(DataSpec):
    """One way a person satisfies a Credential: values they give (``vars``, names of its variables), or a
    connection (provider, group, scopes) they sign in to, whose login fills the one variable it lists (none
    listed: a name made from the Credential's and the method's). Any one method satisfied is enough."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "credential.signin_method"

    label: str = ""
    hint: str = ""
    vars: list[str] = Field(default_factory=list)
    connection: Optional[ConnectionNeedSpec] = None

    @model_validator(mode="after")
    def _values_or_connection(self) -> "SignInMethodSpec":
        if self.connection is None and not self.vars:
            raise ValueError("a sign-in method lists the variables it gives, or the connection a person signs in to")
        if self.connection is not None and len(self.vars) > 1:
            raise ValueError("a connection's login fills one variable: list at most one")
        return self


def env_name(text: str) -> str:
    """``text`` as an environment variable name (``slack channel`` → ``SLACK_CHANNEL``)."""
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").upper()


def _plain(value: Any) -> dict:
    """A spec or a dict, as a dict of what it sets."""
    return value.model_dump(exclude_defaults=True) if isinstance(value, DataSpec) else dict(value or {})


def _is_oauth(var: dict) -> bool:
    return str(var.get("kind", "")).lower() == CredentialKind.OAUTH.value


def _is_one_of(var: dict) -> bool:
    return as_requirement(var.get("required")) is CredentialRequirement.ONE_OF


def _expand_methods(data: dict) -> dict:
    """``signin_methods`` → the per-variable view every reader holds (each member ``required: ONE_OF`` with its
    ``way``; a connection as an ``oauth`` variable), the recommended method first."""
    methods = {name: _plain(method) for name, method in data["signin_methods"].items()}
    recommended = str(data.get("recommended") or "")
    order = ([recommended] if recommended in methods else []) + [m for m in methods if m != recommended]
    given = {name: _plain(var) for name, var in (data.get("vars") or {}).items()}
    members: dict = {}
    for method in order:
        raw = methods[method]
        if conn := raw.get("connection"):
            conn = _plain(conn)
            kept = next((v for v, spec in given.items() if _is_oauth(spec) and (spec.get("way") or v) == method), None)
            named = (raw.get("vars") or [None])[0]
            members[named or kept or env_name(f"{data.get('name', '')}_{method}")] = {
                "label": raw.get("label", ""), "hint": raw.get("hint", ""), "secret": False,
                "required": "ONE_OF", "way": method, "kind": "oauth", "provider": conn.get("provider", ""),
                "group": conn.get("group", ""), "scopes": list(conn.get("scopes") or []),
            }
            continue
        for var in raw.get("vars") or []:
            if var not in given:
                raise ValueError(f"sign-in method {method!r} names {var!r}, which is not one of the variables")
            members[var] = {**given[var], "required": "ONE_OF", "way": method}
    rest = {k: v for k, v in given.items() if k not in members}
    ways_ = {m: {"label": methods[m].get("label", ""), "hint": methods[m].get("hint", "")} for m in order}
    return {**data, "vars": {**members, **rest}, "ways": ways_, "recommended": recommended or (order[0] if order else "")}


#: What a file in the older shape is refused with (``flow credentials rewrite`` writes it as it is written today).
OLD_SHAPE = "lists its sign-in the older way (ONE_OF variables) — rewrite it: flow credentials rewrite <name>"


def is_old_shape(data: Any) -> bool:
    """A manifest from before ``signin_methods``: its either-or is marked on the variables themselves."""
    return (
        isinstance(data, dict)
        and not data.get("signin_methods")
        and any(_is_one_of(_plain(var)) for var in (data.get("vars") or {}).values())
    )


def rewritten(data: dict) -> dict:
    """An older manifest as it is written today: its ONE_OF variables as ``signin_methods``, schema
    ``CURRENT_SCHEMA``, and none of the per-variable view. A current one comes back as it is."""
    if not is_old_shape(data):
        return data
    return authored({**_methods_of_ways(data), "schema": CURRENT_SCHEMA})


def _methods_of_ways(data: dict) -> dict:
    """An older file's ONE_OF variables, each tagged with its ``way``, as ``signin_methods``. The first way is
    the recommended one."""
    labels = {way: _plain(label) for way, label in (data.get("ways") or {}).items()}
    methods: dict = {}
    for var, spec in (data.get("vars") or {}).items():
        spec = _plain(spec)
        if not _is_one_of(spec):
            continue
        way = str(spec.get("way") or var)
        label = labels.get(way, {})
        method = methods.setdefault(way, {"label": label.get("label", ""), "hint": label.get("hint", ""), "vars": []})
        if _is_oauth(spec):
            method["vars"] = [var]  # the variable keeps its name
            method["connection"] = {"provider": spec.get("provider", ""), "group": spec.get("group", ""),
                                    "scopes": list(spec.get("scopes") or [])}
        else:
            method["vars"].append(var)
    if not methods:
        return data
    return {**data, "signin_methods": methods, "recommended": data.get("recommended") or next(iter(methods))}


def authored(manifest: dict) -> dict:
    """The manifest as it is written: ``signin_methods`` and the variables that hold values — never the
    per-variable view computed from them (the ONE_OF marks, ``way``, a connection's stand-in variable, ``ways``)."""
    if not manifest.get("signin_methods"):
        return manifest
    given = {name: _plain(var) for name, var in (manifest.get("vars") or {}).items()}
    held = {
        name: {k: v for k, v in var.items() if k not in ("required", "way")} if _is_one_of(var) else var
        for name, var in given.items() if not _is_oauth(var)
    }
    return {**{k: v for k, v in manifest.items() if k != "ways"}, "vars": held}


def satisfied_method(
    spec: "CredentialSpec", held: Any, covered: Any, choice: str = ""
) -> SignInVerdictSpec:
    """The ONE answer to "is this Credential's sign-in met": ``held`` — the variable names holding a value;
    ``covered(connection)`` — whether that connection is connected with its scopes. A method chosen here is the
    only one that counts; else any one met is enough, the recommended one first. Pure: the caller asks."""
    methods = spec.signin_methods
    if choice in methods:
        order = [choice]
    else:
        order = sorted(methods, key=lambda m: m != spec.recommended)
    verdicts = []
    for name in order:
        method = methods[name]
        if method.connection is not None:
            met = bool(covered(method.connection))
            verdict = SignInVerdictSpec(method=name, met=met, connection=None if met else method.connection)
        else:
            missing = [v for v in method.vars if v not in held]
            verdict = SignInVerdictSpec(method=name, met=not missing, missing=missing)
        if verdict.met:
            return verdict
        verdicts.append(verdict)
    return verdicts[0] if verdicts else SignInVerdictSpec(met=True)


class CredentialSpec(DataSpec):
    """``credential.json`` — the shape, with every authoring rule as a validator."""

    main_file: ClassVar[str | None] = "credential.json"
    #: The read-only check that the values work lives beside it, in its own file (``Credential.declared_test``):
    #: a Flowpad that predates tests never reads it, so adding one never breaks an older app.
    TEST_FILE: ClassVar[str] = "test.json"

    #: ``extra="ignore"``: a key a NEWER Flowpad wrote must not stop this one loading the credential — an asset
    #: document is read by every version that opens the project (``AssetDocumentSpec``'s rule).
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    #: The folder name.
    name: str
    title: str = ""
    description: str = ""
    #: One line: what the project uses this credential FOR — shown beside its name when a person is asked
    #: for it. ``description`` says what the credential is; this says why it is wanted here.
    needed_for: str = ""
    #: The full reason, when one line is not enough — shown behind the info icon next to ``needed_for``.
    justification: str = ""
    #: A lucide glyph name. Not ``icon``: ``APIEntity.icon`` is a getter.
    icon_name: str = ""
    #: The file says ``schema``; the row says ``manifest_schema`` because the
    #: base Entity already owns ``schema_version``.
    manifest_schema: int = Field(default=0, alias="schema", validate_default=True)
    help_url: str = ""
    setup_wiki: str = ""
    #: How to obtain the values and store them — the file ``setup.md`` beside ``credential.json``,
    #: markdown a person follows by hand (the setup dialog and the credential page show it) and an agent
    #: follows too: where each value is created, what to click, and the
    #: ``flow credentials set <name> --stdin`` it is piped into. Authoring requires it
    #: (``credential_service.save_credential``); a pack read from disk without it still loads —
    #: ``flow project setup`` reports it, and offers no AI Assist for it.
    setup: Text = ""
    #: How long following ``setup`` may take once an agent runs it (the ask's AI Assist): the question
    #: waits this long from the moment the agent starts, and the agent is stopped at it. Unset: the
    #: default ``SETUP_TIMEOUT`` (``compute_op_spec``). A slow console (a key that takes minutes to
    #: issue) declares its own.
    setup_timeout_seconds: Optional[float] = Field(default=None, gt=0)
    #: The LLM provider this credential's single key funds. Its value always lives in the vault
    #: entry the funding resolver reads (``lm_api.<provider>``), whatever a deployment says.
    lm_provider: str = ""
    #: ``env``: values are variables. ``oauth``: the value is a grant (``provider``, ``scopes``).
    kind: CredentialKind = CredentialKind.ENV
    #: oauth: the connection provider the grant is from (the OAuth registry's or the hub's name).
    provider: str = ""
    #: oauth: the scopes the grant must cover — the union of what the project's sources need.
    scopes: list[str] = Field(default_factory=list)
    #: oauth: scopes that turn an extra feature on; never needed for the credential to count as connected.
    optional_scopes: list[str] = Field(default_factory=list)
    #: The variables, keyed by env var NAME. Required for ``env``; an ``oauth`` credential needs none.
    vars: dict[str, CredentialVarSpec] = Field(default_factory=dict)
    #: ONE_OF: how each way of several variables is offered (its title and one line under it), by way name.
    #: A way of one variable is offered by that variable's own label and hint.
    ways: dict[str, CredentialWaySpec] = Field(default_factory=dict)
    #: The ways a person satisfies this credential, any one being enough: values they give, or a connection
    #: they sign in to — THE authored shape. ``vars``' ONE_OF marks and ``ways`` are its per-variable view.
    signin_methods: dict[str, SignInMethodSpec] = Field(default_factory=dict)
    #: The sign-in method setup offers first.
    recommended: str = ""
    #: The wizards this credential's values are obtained with, in order (``setup_stage_spec.py``).
    #: Empty: the default ask-store-check wizard ``flow project setup`` compiles from ``vars``.
    setup_wizards: list[SetupStageSpec] = Field(default_factory=list)
    #: An installed asset (a data source, an agent) declared this credential from a template for a need of its
    #: own. Which ones is derived on every read (``project_setup``): it is needed while a root needs it, and goes
    #: with the last. ``False``: the project authored it itself — it is its own root.
    derived: bool = False

    @field_validator("setup_wizards")
    @classmethod
    def _stages_unique(cls, value: list[SetupStageSpec]) -> list[SetupStageSpec]:
        return unique_stages(value)

    @field_validator("name")
    @classmethod
    def _named(cls, value: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise ValueError("manifest has no name")
        if not _NAME_RE.fullmatch(value):
            raise ValueError(f"{value!r} is not a valid credential name (letters, digits, '.', '_', '-')")
        return value

    @field_validator("manifest_schema")
    @classmethod
    def _current_schema(cls, value: int) -> int:
        if value not in READABLE_SCHEMAS:
            raise ValueError(f"unsupported schema {value}; this build reads {', '.join(map(str, READABLE_SCHEMAS))}")
        return value

    @field_validator("lm_provider")
    @classmethod
    def _known_lm_provider(cls, value: str) -> str:
        value = str(value or "").strip()
        if value and value not in LM_PROVIDERS:
            raise ValueError(f"unknown lm_provider {value!r}; expected one of {sorted(LM_PROVIDERS)}")
        return value

    @field_validator("vars")
    @classmethod
    def _usable_vars(cls, value: dict[str, CredentialVarSpec]) -> dict[str, CredentialVarSpec]:
        for name in value:
            if not is_valid_env_var(name):
                raise ValueError(f"{name!r} is not a valid environment variable name")
        return value

    @field_validator("provider")
    @classmethod
    def _provider_name(cls, value: str) -> str:
        return str(value or "").strip().lower()

    @model_validator(mode="after")
    def _kind_rules(self) -> "CredentialSpec":
        """An ``env`` credential IS its variables; an ``oauth`` one IS its provider's grant."""
        if self.kind is CredentialKind.OAUTH:
            if not self.provider:
                raise ValueError("an oauth credential names its provider")
            if self.lm_provider:
                raise ValueError("an oauth credential cannot fund an LLM provider (lm_provider is a key)")
        else:
            if not self.vars:
                raise ValueError("a credential declares at least one variable")
            if self.provider or self.scopes or self.optional_scopes:
                raise ValueError("provider and scopes belong to an oauth credential (kind: oauth)")
            grouped = ways(self.vars)
            for way, members in grouped.items():
                if len(members) > 1 and any(not self.vars[m].holds_value for m in members):
                    raise ValueError(f"way {way!r}: a sign-in (cli or oauth) variable is alone in its way")
            if unknown := sorted(set(self.ways) - set(grouped)):
                raise ValueError(f"ways {unknown} name no ONE_OF way of this credential")
            if self.lm_provider and any(v.is_one_of or not v.holds_value for v in self.vars.values()):
                raise ValueError("an lm_provider credential is one stored key (no ONE_OF, no cli variable)")
        return self

    @model_validator(mode="before")
    @classmethod
    def _one_shape_of_methods(cls, data: Any) -> Any:
        """``signin_methods`` is the authored shape; the per-variable view is computed from it. A file in the
        older shape (ONE_OF variables tagged with a ``way``) is refused: ``rewritten`` is its way forward."""
        if not isinstance(data, dict):
            return data
        if data.get("signin_methods"):
            return _expand_methods(data)
        if is_old_shape(data):
            raise ValueError(OLD_SHAPE)
        return data

    @model_serializer(mode="wrap")
    def _file_holds_what_was_authored(self, nxt: Any, info: SerializationInfo) -> Any:
        """The computed view is for readers: the FILE (``sectioned``, ``assets/serialization.py``) never holds it."""
        data = nxt(self)
        if not (info.context and info.context.get("sectioned")) or not isinstance(data, dict):
            return data
        key = "schema" if "schema" in data else "manifest_schema"
        return {**authored(data), key: CURRENT_SCHEMA if self.signin_methods else 2}

    @model_validator(mode="after")
    def _recommended_is_a_method(self) -> "CredentialSpec":
        if self.recommended and self.recommended not in self.signin_methods:
            raise ValueError(f"recommended {self.recommended!r} is not one of the sign-in methods")
        return self

    @model_validator(mode="before")
    @classmethod
    def _title_defaults_to_name(cls, data: Any) -> Any:
        """A manifest that omits ``title`` is titled by its name."""
        if isinstance(data, dict) and not data.get("title"):
            name = str(data.get("name") or "").strip()
            if name:
                return {**data, "title": name}
        return data

    @model_validator(mode="before")
    @classmethod
    def _lm_provider_rules(cls, data: Any) -> Any:
        """An LLM provider credential is exactly one key."""
        if not isinstance(data, dict):
            return data
        provider = str(data.get("lm_provider") or "").strip()
        raw_vars = data.get("vars")
        if provider and isinstance(raw_vars, dict) and len(raw_vars) != 1:
            raise ValueError(f"an lm_provider credential is one key; {provider!r} declares {len(raw_vars)} variables")
        return data

    @model_validator(mode="before")
    @classmethod
    def _drop_legacy_store_keys(cls, data: Any) -> Any:
        """A manifest written before 0.2.178 still says where its values live; that is a deployment's
        now. The keys are dropped here and moved by the boot lift — never an error on read."""
        if isinstance(data, dict) and any(key in data for key in LEGACY_STORE_KEYS):
            return {k: v for k, v in data.items() if k not in LEGACY_STORE_KEYS}
        return data

    @model_validator(mode="before")
    @classmethod
    def _value_free(cls, data: Any) -> Any:
        """A definition names variables; it never carries one's value."""
        if isinstance(data, dict):
            assert_value_free(data, where="credential manifest")
        return data
