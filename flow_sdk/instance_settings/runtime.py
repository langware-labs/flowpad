"""Per-instance runtime kind — the one place "what am I running on" is decided.

Every surface in the app reads ``BootstrapInfo.runtime.kind``. Nothing anywhere
else sniffs a hostname, a user-agent, an ``env_name`` literal, or the presence
of a bridge object to answer this question. There are exactly two inputs:

    electron   per REQUEST, from the bootstrap query param. The Electron
               preload bridge is the only thing that can know it is Electron,
               so the client tests for it and TELLS us — it does not decide.
    assigned   per INSTANCE, persisted here. The hub sets it over sandbox
               loopback when it launches us (``sandbox`` or ``agent``).

``assigned`` wins whenever it is set: the hub that launched the instance knows
for certain what it launched. Absent an assignment we are a local install, and
the only open question is which client is asking.

(An E2B box CAN in fact learn its own identity from the inside -- see
``own_sandbox_id`` below -- but that answers "which sandbox", not "am I one".
The kind stays the hub's to assign; an instance must not be able to promote
itself.)

Why ``assigned`` is persisted rather than passed as env: the hub's one
guaranteed channel into a running sandbox is the loopback
``/auth/login_callback`` it already curls (see ``cookie_gate``), and that fires
ONCE at launch, while ``bootstrap`` is called on every page load. Env would not
survive either — ``_restart_workspace_app`` on the hub side is skipped entirely
in production, where the app keeps running from the template snapshot.

Stored via ``app_config`` (``<instance_dir>/config.json``) — the same mutable,
plaintext, per-instance store ``privacy_mode`` uses. Deliberately NOT the sod:
this is not a secret. That an instance is a sandbox is something anyone holding
its public URL already knows; ``cookie_gate`` lives in the sod because it is a
pre-shared key, and copying that machinery here would buy nothing and cost a
keychain prompt.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from urllib.request import Request, urlopen

from flow_sdk.api.api_types.identifier import UUID_PATTERN
from flow_sdk.cli import app_config
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.models.bootstrap_models import RuntimeInfo, RuntimeKind

_CONFIG_KEY = "runtime_kind"

# Firecracker's metadata service, which E2B fronts. Link-local: the answer comes
# from the hypervisor on this host, not across any network we share.
_MMDS_TOKEN_URL = "http://169.254.169.254/latest/api/token"
_MMDS_INSTANCE_URL = "http://169.254.169.254/instanceID"
_MMDS_TIMEOUT_S = 2.0

# Only the hub may assign, and only these two: `desktop`/`browser` are decided
# per request from `electron`, and `hub` is what the hub's own bootstrap
# returns — an instance can never be told it is one of those.
_ASSIGNABLE: tuple[RuntimeKind, ...] = (RuntimeKind.SANDBOX, RuntimeKind.AGENT)

# In-process memo of the parsed assignment. ``app_config`` re-reads and re-parses
# config.json on every call and this sits on the bootstrap path, so it is cached.
#
# Keyed by instance_NAME, not instance_dir, so a process that switches
# FLOW_INSTANCE mid-run cannot read another instance's assignment — and for the
# reason ``cookie_gate`` spells out next door: ``instance_dir`` is a @property
# that builds a fresh Path per access, so its hash is never memoized and it
# measured ~34% of that function's cost. This one is on the bootstrap path too.
#
# ``None`` (no assignment — every desktop install, i.e. the common case) is a
# real cached value, so membership is tested with ``in`` rather than
# ``is not None``; otherwise the default case would never cache and would pay a
# file read on every bootstrap.
#
# Each entry carries the config file's stamp it was read at. The hub assigns from
# ANOTHER process (``flow auth set-runtime``, over the box's shell) while this
# server is already up — a box boots from a template snapshot with the server
# running — so a memo that only this process can refresh pins whatever was read
# first: a sandbox that answered one bootstrap before the hub labelled it called
# itself a local browser for the rest of its life. One ``stat`` per call keeps the
# memo honest without the read-and-parse it exists to avoid.
_cache: dict[str, tuple[int | None, RuntimeKind | None]] = {}


def _config_stamp() -> int | None:
    try:
        return (get_instance_settings().instance_dir / "config.json").stat().st_mtime_ns
    except OSError:
        return None


def get_assigned_runtime() -> RuntimeKind | None:
    """What the hub told this instance it is, or ``None`` on a local install."""
    key = get_instance_settings().instance_name
    stamp = _config_stamp()
    cached = _cache.get(key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    raw = app_config.get_config(_CONFIG_KEY)
    try:
        assigned = RuntimeKind(raw) if raw else None
    except ValueError:
        # An unknown value on disk is treated as no assignment rather than an
        # error: a config written by a newer build must not brick bootstrap.
        assigned = None
    if assigned is not None and assigned not in _ASSIGNABLE:
        assigned = None
    _cache[key] = (stamp, assigned)
    return assigned


def set_assigned_runtime(kind: RuntimeKind | str) -> RuntimeKind:
    """Persist the hub's assignment for this instance and return it.

    Raises ``ValueError`` for anything outside ``_ASSIGNABLE``. The sole caller
    is ``/auth/login_callback``, which must call this only AFTER the hub's
    api-key validates — otherwise any anonymous caller who can reach the port
    could relabel the instance.

    Also drops ``own_sandbox_id``'s memo. A caller that asks "which sandbox am
    I" before this function has ever run sees an unassigned runtime and its
    ``lru_cache`` locks that answer in for the rest of the process — this is
    the ONE place the assignment changes, so it is the one place that can undo
    that lock. Proven live on prod compute_node f41f5c42-a8fa-4934-8cda-
    9080f09d24bd: an early caller (before this function's first real run)
    cached ``None``, and every later ``cloud_login()`` kept building a
    ``127.0.0.1`` login url no real browser could reach, until the process was
    restarted by hand.
    """
    assigned = RuntimeKind(kind)
    if assigned not in _ASSIGNABLE:
        raise ValueError(f"Runtime {assigned!r} is not assignable; expected one of {_ASSIGNABLE}")
    app_config.set_config(_CONFIG_KEY, assigned.value)
    _cache.pop(get_instance_settings().instance_name, None)
    own_sandbox_id.cache_clear()
    return assigned


@lru_cache(maxsize=1)
def own_sandbox_id() -> str | None:
    """WHICH sandbox this instance is, or ``None`` when it is not one.

    The companion to :func:`get_assigned_runtime`, which answers *whether*. Both
    live here so "what am I" has one home; the url built from this lives with
    the providers, which own url shapes.

    Deliberately NOT read from ``E2B_SANDBOX_ID``. E2B populates that variable
    only in the interactive shells it spawns; in the long-lived server process
    started at boot it is present and EMPTY. Measured on a live box -- the
    ``flow_sdk.server.run`` process reported ``E2B_SANDBOX_ID=`` while a terminal
    in the same sandbox reported the id. Reading it produced a fix that passed
    its test and changed nothing in production.

    Gated on the hub's assignment rather than on any local sniffing, per this
    module's rule: a desktop never pays for a link-local request that could only
    ever fail, and the sandbox-ness question keeps its single answer.

    Cached for the process lifetime: the id is fixed at boot, and callers sit on
    per-request paths.
    """
    if get_assigned_runtime() not in (RuntimeKind.SANDBOX, RuntimeKind.AGENT):
        return None
    try:
        token_req = Request(_MMDS_TOKEN_URL, method="PUT", headers={"X-metadata-token-ttl-seconds": "60"})
        with urlopen(token_req, timeout=_MMDS_TIMEOUT_S) as resp:
            token = resp.read().decode().strip()
        id_req = Request(_MMDS_INSTANCE_URL, headers={"X-metadata-token": token})
        with urlopen(id_req, timeout=_MMDS_TIMEOUT_S) as resp:
            return resp.read().decode().strip() or None
    except Exception:  # noqa: BLE001
        # Callers fall back to the loopback answer -- what they would have used
        # anyway. Not raised: a preview url is not worth failing bootstrap over.
        return None


_COMPUTE_NODE_KEY = "compute_node_typeid"
_COMPUTE_NODE_RE = re.compile(rf"^compute_node-{UUID_PATTERN}$")


def get_assigned_compute_node() -> str | None:
    """The hub ComputeNode this instance runs as, or ``None`` on a local install.

    Assigned by the hub alongside the runtime kind (``flow auth set-compute-node``)
    and read by the keep-alive loop, which names this node when it tells the hub
    the machine is in use, and on every ``direct-url`` request and endpoint
    registration, which ask the hub only on a box it placed. Not memoized: each
    read is a small config-file read.
    """
    raw = app_config.get_config(_COMPUTE_NODE_KEY)
    return raw if isinstance(raw, str) and _COMPUTE_NODE_RE.match(raw) else None


def set_assigned_compute_node(typeid: str) -> str:
    """Persist which hub ComputeNode this instance is. Raises ``ValueError`` on a malformed id."""
    if not _COMPUTE_NODE_RE.match(typeid):
        raise ValueError(f"not a compute node typeid: {typeid!r}")
    app_config.set_config(_COMPUTE_NODE_KEY, typeid)
    return typeid


_NODE_SIZE_KEY = "node_size"


def get_assigned_node_size() -> str | None:
    """The size the hub created this box at (``sm`` | ``md`` | ``lg``), or ``None`` on a local install.

    The box cannot see its own allocation: the hub sizes the machine from ITS node row and hands the size
    over in the standard box env (``FLOWPAD_NODE_SIZE``), which ``flow auth configure-box`` stores here.
    Not memoized: each read is a small config-file read.
    """
    from flow_sdk.flowpad_types.runtime_environment import ComputeNodeSize  # noqa: PLC0415

    raw = app_config.get_config(_NODE_SIZE_KEY)
    return raw if raw in {s.value for s in ComputeNodeSize} else None


def set_assigned_node_size(size: str) -> str:
    """Persist the size the hub created this box at. Raises ``ValueError`` on an unknown size."""
    from flow_sdk.flowpad_types.runtime_environment import ComputeNodeSize  # noqa: PLC0415

    value = ComputeNodeSize(size).value
    app_config.set_config(_NODE_SIZE_KEY, value)
    return value


_NODE_NAME_KEY = "node_name"


def get_assigned_node_name() -> str | None:
    """What the owner calls this machine on the hub ("Home machine"), or ``None`` on a local install. For display
    only. It comes with the size, in ``FLOWPAD_NODE_NAME``: stored at sign-in, and in the env of an app the hub
    restarted, which is how a machine that was signed in before learns it."""
    raw = os.environ.get("FLOWPAD_NODE_NAME") or app_config.get_config(_NODE_NAME_KEY)
    return raw if isinstance(raw, str) and raw else None


def set_assigned_node_name(name: str) -> str:
    app_config.set_config(_NODE_NAME_KEY, name.strip())
    return name.strip()


_INSTANCE_UID_KEY = "instance_uid"


def instance_uid() -> str:
    """This instance's own id, minted once and kept in ``<instance_dir>/config.json``.

    What the hub addresses when a webhook claim targets ONE desktop (``X-Flowpad-Instance`` on the hub
    socket): the machine id is shared by every instance on a laptop (a dev and a prod side by side), and a
    socket's connection id changes on every reconnect. Not a secret — it names, it does not authorize: the
    hub only delivers to it on a socket the instance's own signed-in user opened."""
    import uuid  # noqa: PLC0415

    raw = app_config.get_config(_INSTANCE_UID_KEY)
    if isinstance(raw, str) and re.fullmatch(r"[0-9a-f-]{36}", raw):
        return raw
    minted = str(uuid.uuid4())
    app_config.set_config(_INSTANCE_UID_KEY, minted)
    return minted


def reset_cache() -> None:
    """Drop the memo. For tests, which move instance dirs under the module's feet."""
    _cache.clear()
    own_sandbox_id.cache_clear()


def resolve_runtime(*, electron: bool = False) -> RuntimeInfo:
    """Build the aggregate for ONE bootstrap request.

    Called per request, never memoized: ``electron`` belongs to the caller, not
    to the server, and the same server answers both kinds of caller.
    """
    assigned = get_assigned_runtime()
    kind = assigned or (RuntimeKind.DESKTOP if electron else RuntimeKind.BROWSER)
    name = get_assigned_node_name() if assigned else None
    return RuntimeInfo(kind=kind, assigned=assigned, electron=electron, host="local", name=name)


#: The key of this machine's own hub principal (hub ``machine_principal``: runner on this node only).
_NODE_KEY_FILENAME = ".node_key"
#: The env var ``flow auth set-node-key`` reads the key from (never an argv word). Hub: ``NODE_KEY_VAR``.
NODE_KEY_ENV = "FLOWPAD_NODE_KEY"


def get_node_key() -> str | None:
    """The key the hub gave this machine for its own principal, or ``None``.

    Read by keep-alive alone. It is NOT a login: the box stays signed out, every other hub call goes out
    as before, and nothing else may present it.
    """
    from flow_sdk.instance_settings import get_instance_settings

    try:
        value = (get_instance_settings().instance_dir / _NODE_KEY_FILENAME).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def set_node_key(value: str) -> None:
    """Store the machine's key (0600), replacing any earlier one. Raises ``ValueError`` on an empty value."""
    import os

    from flow_sdk.instance_settings import get_instance_settings

    value = (value or "").strip()
    if not value:
        raise ValueError("node key must be non-empty")
    path = get_instance_settings().instance_dir / _NODE_KEY_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(value)
