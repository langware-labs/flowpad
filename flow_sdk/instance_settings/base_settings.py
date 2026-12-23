"""BaseInstanceSettings — the prod-mode defaults.

Single source of truth for every per-instance path, name, and setting. Other
modes (dev, test) subclass this and override only what diverges.

Frozen dataclass: callers can't mutate at runtime. Construction goes through
``BaseInstanceSettings.from_env()`` which honors all standard override env
vars (LOCAL_SERVER_PORT, SQLITE_DATABASE_PATH, FS_RECORD_PATH,
FLOWPAD_CLAUDE_HOME, DESKTOP_DB).

Direct construction of ``Path.home() / ".flow" / X`` anywhere else in
``flow_sdk/`` is a violation of the single-source-of-truth contract — read
through ``get_instance_settings()`` instead.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flow_sdk.sod.file_sod import FileSodStorage


# Env var names — duplicated here on purpose to keep this a true leaf module.
ENV_LOCAL_SERVER_PORT = "LOCAL_SERVER_PORT"
ENV_FLOW_HOME = "FLOW_HOME"
ENV_DESKTOP_DB = "DESKTOP_DB"
ENV_SQLITE_DATABASE_PATH = "SQLITE_DATABASE_PATH"
ENV_FS_RECORD_PATH = "FS_RECORD_PATH"
ENV_FLOWPAD_CLAUDE_HOME = "FLOWPAD_CLAUDE_HOME"
ENV_CLAUDE_CONFIG_DIR = "CLAUDE_CONFIG_DIR"
ENV_CODEX_HOME = "CODEX_HOME"
# Copilot publishes no home env var of its own (unlike CLAUDE_CONFIG_DIR /
# CODEX_HOME), so this is Flowpad's own override — used by test sandboxes and
# isolated instances that must not read or write the real ``~/.copilot``.
ENV_FLOWPAD_COPILOT_HOME = "FLOWPAD_COPILOT_HOME"
# OpenCode resolves its data/config roots from the XDG base directories rather
# than from an env var of its own, so these are what redirect it.
ENV_XDG_DATA_HOME = "XDG_DATA_HOME"
ENV_XDG_CONFIG_HOME = "XDG_CONFIG_HOME"
ENV_FLOWPAD_HUB_URL = "FLOWPAD_HUB_URL"
ENV_MINIHUB_HOST = "MINIHUB_HOST"
ENV_MINIHUB_RELOAD = "MINIHUB_RELOAD"
ENV_VITE_PORT = "VITE_PORT"
ENV_FLOWPAD_CLOUD_API_KEY = "FLOWPAD_CLOUD_API_KEY"
ENV_FLOWPAD_CLOUD_API_URL = "FLOWPAD_CLOUD_API_URL"
ENV_FLOWPAD_DOCKER_PUBLIC_URL = "FLOWPAD_DOCKER_PUBLIC_URL"
ENV_FLOWPAD_DESKTOP = "FLOWPAD_DESKTOP"
# Pass-through SOD Fernet key (e.g. supplied by Electron after it read the
# keychain) — when set, the per-instance sodot uses it directly and never
# touches the OS keychain. Same var that binds ServiceConfig.sod_enc_key.
ENV_SOD_ENC_KEY = "SOD_ENC_KEY"

DEFAULT_PROD_PORT = 9007
#: The two audience doors a gated box publishes beside its own UI — fixed, so the hub
#: can address them on any publishing provider without asking. Not 9008/9009: those
#: are the dev and test instances' own ports on a desktop. Same numbers on the hub
#: (``flowpad.config.AUDIENCE_PORTS``); a parity test pins them.
AUDIENCE_PORTS: dict[str, int] = {"admin": 9017, "app": 9027}
#: Per-instance override of a door's port, for several instances on one host (``LOCAL_SERVER_PORT``'s
#: sibling): ``AUDIENCE_PORT_ADMIN`` / ``AUDIENCE_PORT_APP``. A box runs one instance and keeps the defaults.
ENV_AUDIENCE_PORT = "AUDIENCE_PORT_{audience}"
DEFAULT_DB_DRIVER = "sqlite"


def audience_ports() -> dict[str, int]:
    """The port each audience door listens on here: the fixed default, or this instance's override."""
    ports = {}
    for audience, default in AUDIENCE_PORTS.items():
        env = os.environ.get(ENV_AUDIENCE_PORT.format(audience=audience.upper()))
        ports[audience] = int(env) if env and env.isdigit() else default
    return ports


DEFAULT_MINIHUB_HOST = "0.0.0.0"


def _canonical_lexical_path(path: str | os.PathLike[str]) -> Path:
    """Normalize a configured path without touching the filesystem."""
    return Path(os.path.abspath(os.path.expanduser(os.fspath(path))))


def pinned_claude_config_dir(claude_home: Path, worker_override: str | None = None) -> Path | None:
    """The ``CLAUDE_CONFIG_DIR`` a Claude worker starts with, or ``None`` to leave it unset.

    Pinned only for a genuinely NON-default Claude root: one set explicitly (``FLOWPAD_CLAUDE_HOME``,
    ``CLAUDE_CONFIG_DIR``, or the worker's own ``worker_override``) that is not the native ``~/.claude``. When the
    root is the native one, even set explicitly, it must stay UNSET: Claude keeps its account and config in
    ``~/.claude.json`` *beside* the default ``~/.claude/`` dir, and ``CLAUDE_CONFIG_DIR=~/.claude`` makes it read
    ``~/.claude/.claude.json`` (a different, usually stale file), lose the OAuth account and fall back to the
    "Select login method" picker, which silently breaks every real-Claude worker turn. So a pinned worker reads
    ``<claude_home>/.claude.json`` and an unpinned one ``~/.claude.json``.
    """
    explicit = bool(
        os.environ.get(ENV_FLOWPAD_CLAUDE_HOME) or os.environ.get(ENV_CLAUDE_CONFIG_DIR) or worker_override is not None
    )
    return claude_home if explicit and claude_home != _canonical_lexical_path(Path.home() / ".claude") else None


# Phase B additions — instance identity + sod accessor.
INSTANCE_NAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
SOD_KEY_KEYCHAIN_SERVICE = "Flowpad.ai.sod_key"
CONSENT_MARKER_FILENAME = ".secrets_enabled"
DESKTOP_MARKER_FILENAME = ".desktop_managed"
SODOT_FILENAME = "sodot"

# Sentinel for the per-instance memoized key/store fields, set on the frozen
# dataclass via ``object.__setattr__`` (see ``sod_key`` / ``sod``). _UNSET means
# "not resolved yet". The memo lives on the (cached) InstanceSettings object, so
# there is no separate module-level key cache — the keychain prompt fires at
# most once per process, the first time a real secret is read or written.
_UNSET = object()


def _user_asset_home(instance_name: str) -> Path | None:
    from flow_sdk.instances.paths import user_asset_home  # noqa: PLC0415

    return user_asset_home(instance_name)


class SecretsNotEnabledError(RuntimeError):
    """Raised when ``instance.sod`` is accessed before ``enable_secrets()``.

    The consent gate is structural — any code path that reaches the sod
    accessor without prior consent fails loudly rather than silently
    triggering an OS keychain prompt.
    """


@dataclass(frozen=True)
class BaseInstanceSettings:
    """Resolved per-instance config. Defaults are prod values."""

    # ---- Identity ----
    instance_name: str  # "prod" | "dev" | "test"
    is_dev: bool

    # ---- Networking ----
    port: int
    server_json_path: Path
    server_pid_path: Path
    server_lock_path: Path
    monitor_pid_path: Path
    monitor_lock_path: Path
    server_log_path: Path

    # ---- Storage roots (per-instance) ----
    flow_home: Path
    records_root: Path
    db_dir: Path
    db_path: Path
    tasks_dir: Path
    skill_rules_dir: Path
    schema_dir: Path
    records_data_dir: Path

    # ---- Logs ----
    logs_dir: Path
    monitor_log_path: Path
    stream_inbox_last_fetch_path: Path
    conversation_last_sync_path: Path
    transcript_cursors_path: Path
    worker_history_cache_path: Path

    # ---- Toplog filter file (watched by the builtin FSOp toplog trigger) ----
    toplog_config_path: Path

    # ---- Database ----
    db_driver: str  # "sqlite" | "neo4j" | "networkx"

    # ---- User-level (intentionally shared across instances unless overridden) ----
    user_home: Path
    claude_home: Path
    claude_skills_dir: Path
    claude_agents_dir: Path
    claude_projects_dir: Path
    claude_commands_dir: Path
    claude_plans_dir: Path
    claude_workflows_dir: Path
    # NOT a Claude Code directory — ``~/.claude/docs`` was flowpad's own
    # invention. Markdown is ``AssetClass.DOCS``, so the user's docs live at
    # ``<user_home>/docs``; kept in this dataclass (rather than derived) so the
    # one owner of the path stays a setting.
    user_docs_dir: Path
    claude_tasks_dir: Path
    claude_history_path: Path
    claude_mcp_json_path: Path
    claude_settings_json_path: Path
    claude_managed_settings_path: Path

    # Codex (~/.codex). User-level — shared across instances unless overridden.
    codex_home: Path
    codex_sessions_dir: Path
    codex_config_path: Path
    codex_history_path: Path
    codex_session_index_path: Path

    # Copilot (~/.copilot). User-level — shared across instances unless overridden.
    copilot_home: Path
    copilot_session_state_dir: Path
    copilot_config_path: Path

    # OpenCode. Unlike the other three it publishes no home env var of its own
    # (``OPENCODE_DATA_DIR`` is not read — verified against 1.18.16); it resolves
    # both roots from the XDG base directories, so those are what redirect it.
    # Sessions live in a SQLite database, not a per-session file tree.
    opencode_data_dir: Path
    opencode_config_dir: Path

    # ---- Defaults / runtime ----
    default_compute_provider: str = "local-machine"
    auth_provider: str = "custom"
    job_runner_type: str = "local"

    # ---- Cloud creds (env-mode auto-login). None when env vars unset. ----
    cloud_user_email: str | None = None
    cloud_user_pass: str | None = None

    # ---- Cloud login: max wait for browser-mode callback. Override via CLOUD_LOGIN_TIMEOUT_SECONDS. ----
    cloud_login_timeout_seconds: float = 300.0

    # ---- Hub & cloud endpoints (env-driven; None when unset). ----
    hub_url: str | None = None
    cloud_api_key: str | None = None
    cloud_api_url: str | None = None
    docker_public_url: str | None = None

    # ---- Dev-server binding / reload — read once from MINIHUB_*/VITE_* env. ----
    host: str = DEFAULT_MINIHUB_HOST
    reload_enabled: bool = False
    vite_port: int | None = None

    # ---- Sniffer: single source of truth for whether the desktop bootstrap
    # auto-installs the Claude-Code hooks into ~/.claude/settings.json.
    # Default off; flip to true to opt in. Frontend reads the resulting
    # bootstrap.sniffer_hook payload (null when disabled). ----
    sniffer_enabled: bool = False

    # ---- Where this instance's USER-scope repo assets (``agentic-assets/<family>``)
    # live. ``None`` means ``user_home`` — prod, and any settings a test builds
    # around a temporary home. Read it through ``user_asset_root``. ----
    user_asset_home: Path | None = None

    # ---- External-worker scan: opt-in gate for the (deferred) OS-cmdline
    # scanner that surfaces workers running outside the app in the footer's
    # advanced "external" execution-mode bucket. Default off; the /workers
    # action returns external=[] while disabled. ----
    external_worker_scan_enabled: bool = False

    # ---- Toplog master switch: the INITIAL value seeded into toplog.json on
    # first boot only. After seeding, toplog.json is the authority (runtime
    # toplog.enable()/disable() mutate the file). Defaults ON in dev, OFF in
    # prod (set to ``is_dev`` in _build_from_env). ----
    toplog_enabled: bool = False

    # ---- Process info (filled at boot, optional) ----
    server_pid: int | None = None

    # -----------------------------------------------------------------
    # Construction
    # -----------------------------------------------------------------

    @classmethod
    def from_env(cls, name: str = "prod") -> BaseInstanceSettings:
        """Build a base instance with the given name (default ``"prod"``).

        ``name`` flows through from the resolver in ``__init__.get_instance_settings``,
        so arbitrary instance names (e.g. ``"oss"``, ``"app"``, ``"stage"``) get
        their own per-instance directory rather than falling back to ``prod``.
        """
        return cls._build_from_env(
            cls=cls,
            instance_name=name,
            is_dev=False,
            default_port=DEFAULT_PROD_PORT,
        )

    @staticmethod
    def _build_from_env(
        *,
        cls: type,
        instance_name: str,
        is_dev: bool,
        default_port: int,
    ) -> "BaseInstanceSettings":
        """Shared from_env body — Phase F consolidation.

        Replaces the per-subclass duplication of ~50 lines of dataclass
        construction with a single implementation that varies only by
        ``instance_name``, ``is_dev``, and ``default_port``. Subclasses
        (DevInstanceSettings / TestInstanceSettings) call this and pass
        their own constants.
        """
        flow_home = cls._resolve_flow_home()
        claude_home = cls._resolve_claude_home()
        codex_home = cls._resolve_codex_home()
        copilot_home = cls._resolve_copilot_home()
        instance_dir = flow_home / "instances" / instance_name
        records_root = cls._resolve_records_root_in(instance_dir)
        db_path = cls._resolve_db_path_in(instance_dir)
        port = cls._resolve_port(default_port=default_port)

        return cls(
            instance_name=instance_name,
            is_dev=is_dev,
            port=port,
            server_json_path=instance_dir / "server.json",
            server_pid_path=instance_dir / "server.pid",
            server_lock_path=instance_dir / "server.lock",
            monitor_pid_path=instance_dir / "server.monitor.pid",
            monitor_lock_path=instance_dir / "server.monitor.lock",
            # server_log_path is dead — launch.py writes timestamped files
            # under logs_dir/server/<ts>.log. Kept as a placeholder so the
            # field still exists for back-compat readers.
            server_log_path=instance_dir / "logs" / "server.log",
            flow_home=flow_home,
            records_root=records_root,
            # db_dir intentionally equals instance_dir under the new layout —
            # the sqlite file lives directly at instance_dir/flowpad.db, not
            # under a separate db/ subdir.
            db_dir=instance_dir,
            db_path=db_path,
            tasks_dir=instance_dir / "tasks",
            skill_rules_dir=instance_dir / "skill_rules",
            schema_dir=instance_dir / "schema",
            records_data_dir=instance_dir / "records_data",
            logs_dir=instance_dir / "logs",
            # monitor_log_path is also dead (see Phase B audit note); kept
            # as a placeholder under the canonical logs dir.
            monitor_log_path=instance_dir / "logs" / "monitor.log",
            stream_inbox_last_fetch_path=instance_dir / "stream_inbox.json",
            conversation_last_sync_path=instance_dir / "conversation_sync.json",
            transcript_cursors_path=instance_dir / "transcript_cursors.json",
            worker_history_cache_path=instance_dir / "worker_history_cache.sqlite",
            toplog_config_path=instance_dir / "toplog.json",
            # On in dev, off in prod/named/test — only the initial seed value.
            toplog_enabled=is_dev,
            db_driver=os.environ.get(ENV_DESKTOP_DB, DEFAULT_DB_DRIVER).lower(),
            user_home=Path.home(),
            claude_home=claude_home,
            claude_skills_dir=claude_home / "skills",
            claude_agents_dir=claude_home / "agents",
            claude_projects_dir=claude_home / "projects",
            claude_commands_dir=claude_home / "commands",
            claude_plans_dir=claude_home / "plans",
            claude_workflows_dir=claude_home / "workflows",
            # ``~/docs`` is prod's. Every other instance sharing the user's home
            # (``oss``, ``dev-1``, an e2e ``test-*``) keeps its user docs in its own
            # instance dir — a test that leaves a document behind otherwise leaves
            # it in the user's real vault, where prod lists it as theirs (906 test
            # files had piled up there by 2026-09-28). Same rule as ``workspace_root``.
            user_docs_dir=(Path.home() / "docs") if instance_name == "prod" else instance_dir / "docs",
            # ``~/agentic-assets`` is prod's, for the same reason as ``~/docs``: the
            # hub tiers run on ``dev-1``/``dev-2`` and saved their user-scope specs,
            # agents and prompts there, and every run that died before teardown
            # left them for prod to list (188 by 2026-10-04, 67 of them unreadable).
            # Not under the instance dir: nothing under ``flow_home`` is user
            # content, so an asset there could never be deleted (``is_protected_path``).
            user_asset_home=_user_asset_home(instance_name),
            claude_tasks_dir=claude_home / "tasks",
            claude_history_path=claude_home / "history.jsonl",
            claude_mcp_json_path=claude_home / "mcp.json",
            claude_settings_json_path=claude_home / "settings.json",
            claude_managed_settings_path=claude_home / "managed-settings.json",
            codex_home=codex_home,
            codex_sessions_dir=codex_home / "sessions",
            codex_config_path=codex_home / "config.toml",
            codex_history_path=codex_home / "history.jsonl",
            codex_session_index_path=codex_home / "session_index.jsonl",
            copilot_home=copilot_home,
            copilot_session_state_dir=copilot_home / "session-state",
            copilot_config_path=copilot_home / "config.json",
            opencode_data_dir=cls._resolve_opencode_data_dir(),
            opencode_config_dir=cls._resolve_opencode_config_dir(),
            cloud_user_email=os.environ.get("FLOWPAD_CLOUD_USER_EMAIL") or None,
            cloud_user_pass=os.environ.get("FLOWPAD_CLOUD_USER_PASSWORD") or None,
            cloud_login_timeout_seconds=cls._resolve_login_timeout(),
            hub_url=os.environ.get(ENV_FLOWPAD_HUB_URL) or None,
            cloud_api_key=os.environ.get(ENV_FLOWPAD_CLOUD_API_KEY) or None,
            cloud_api_url=os.environ.get(ENV_FLOWPAD_CLOUD_API_URL) or None,
            docker_public_url=(os.environ.get(ENV_FLOWPAD_DOCKER_PUBLIC_URL) or "").strip() or None,
            host=cls._resolve_host(),
            reload_enabled=os.environ.get(ENV_MINIHUB_RELOAD, "").lower() == "true",
            vite_port=cls._resolve_vite_port(),
        )

    # -----------------------------------------------------------------
    # Resolver helpers — subclasses can call into these
    # -----------------------------------------------------------------

    @staticmethod
    def _resolve_login_timeout() -> float:
        raw = os.environ.get("CLOUD_LOGIN_TIMEOUT_SECONDS")
        if not raw:
            return 300.0
        try:
            return max(1.0, float(raw))
        except ValueError:
            return 300.0

    @staticmethod
    def _resolve_flow_home() -> Path:
        env = os.environ.get(ENV_FLOW_HOME)
        return Path(env) if env else Path.home() / ".flow"

    @staticmethod
    def _resolve_claude_home() -> Path:
        """Resolve the one transcript/config root shared with Claude Code.

        ``FLOWPAD_CLAUDE_HOME`` is Flowpad's explicit override;
        ``CLAUDE_CONFIG_DIR`` is Claude Code's native override. Letting both
        point at different roots makes Flowpad miss transcripts the worker has
        already materialized, so reject that split before any worker starts.

        Paths are canonicalized lexically (``~`` expansion, absolute path,
        ``.``/``..`` collapse) without resolving symlinks or requiring the
        directory to exist.
        """
        flowpad_raw = os.environ.get(ENV_FLOWPAD_CLAUDE_HOME)
        claude_raw = os.environ.get(ENV_CLAUDE_CONFIG_DIR)
        flowpad_home = _canonical_lexical_path(flowpad_raw) if flowpad_raw else None
        claude_home = _canonical_lexical_path(claude_raw) if claude_raw else None

        if flowpad_home is not None and claude_home is not None and flowpad_home != claude_home:
            raise ValueError(
                f"{ENV_FLOWPAD_CLAUDE_HOME} and {ENV_CLAUDE_CONFIG_DIR} must point to the same directory "
                f"(got {flowpad_home} and {claude_home})"
            )

        return flowpad_home or claude_home or _canonical_lexical_path(Path.home() / ".claude")

    @staticmethod
    def _resolve_codex_home() -> Path:
        env = os.environ.get(ENV_CODEX_HOME)
        return Path(env) if env else Path.home() / ".codex"

    @staticmethod
    def _resolve_copilot_home() -> Path:
        env = os.environ.get(ENV_FLOWPAD_COPILOT_HOME)
        return Path(env) if env else Path.home() / ".copilot"

    @staticmethod
    def _resolve_opencode_data_dir() -> Path:
        """``$XDG_DATA_HOME/opencode``, else ``~/.local/share/opencode``.

        This is the redirect opencode itself honours; there is no
        ``OPENCODE_DATA_DIR``.
        """
        env = os.environ.get(ENV_XDG_DATA_HOME)
        return (Path(env) if env else Path.home() / ".local" / "share") / "opencode"

    @staticmethod
    def _resolve_opencode_config_dir() -> Path:
        """``$XDG_CONFIG_HOME/opencode``, else ``~/.config/opencode``."""
        env = os.environ.get(ENV_XDG_CONFIG_HOME)
        return (Path(env) if env else Path.home() / ".config") / "opencode"

    @staticmethod
    def _resolve_records_root(flow_home: Path, default_subdir: str) -> Path:
        """Legacy resolver: ``<flow_home>/<default_subdir>``. Kept for any
        external caller that still references it. New code uses
        ``_resolve_records_root_in(instance_dir)``."""
        env = os.environ.get(ENV_FS_RECORD_PATH)
        return Path(env) if env else flow_home / default_subdir

    @staticmethod
    def _resolve_records_root_in(instance_dir: Path) -> Path:
        """``<instance_dir>/records`` with FS_RECORD_PATH override."""
        env = os.environ.get(ENV_FS_RECORD_PATH)
        return Path(env) if env else instance_dir / "records"

    @staticmethod
    def _resolve_db_dir(flow_home: Path, default_subdir: str) -> Path:
        """Legacy resolver — kept for back-compat. New code uses
        ``instance_dir`` directly as the db parent."""
        return flow_home / default_subdir

    @staticmethod
    def _resolve_db_path(db_dir: Path) -> Path:
        """Legacy resolver: ``<db_dir>/flowpad_db``. Kept for back-compat.
        New code uses ``_resolve_db_path_in(instance_dir)``."""
        env = os.environ.get(ENV_SQLITE_DATABASE_PATH)
        return Path(env) if env else db_dir / "flowpad_db"

    @staticmethod
    def _resolve_db_path_in(instance_dir: Path) -> Path:
        """``<instance_dir>/flowpad.db`` with SQLITE_DATABASE_PATH override.

        Note the filename change: legacy ``flowpad_db`` (no extension)
        becomes ``flowpad.db`` to match the migration script's flattening of
        ``db/flowpad_db`` → ``flowpad.db``.
        """
        env = os.environ.get(ENV_SQLITE_DATABASE_PATH)
        return Path(env) if env else instance_dir / "flowpad.db"

    @staticmethod
    def _resolve_port(default_port: int) -> int:
        env = os.environ.get(ENV_LOCAL_SERVER_PORT)
        if env and env.isdigit():
            return int(env)
        return default_port

    @staticmethod
    def _resolve_vite_port() -> int | None:
        env = os.environ.get(ENV_VITE_PORT)
        if env and env.isdigit():
            return int(env)
        return None

    @staticmethod
    def _resolve_host() -> str:
        """Return MINIHUB_HOST exactly as the user set it, or the default.

        Uses an explicit ``is None`` check so an intentional
        ``MINIHUB_HOST=""`` (e.g. to defer to uvicorn's default binding
        behavior) is preserved rather than silently coerced to
        ``DEFAULT_MINIHUB_HOST`` by a truthy-or check.
        """
        env = os.environ.get(ENV_MINIHUB_HOST)
        return env if env is not None else DEFAULT_MINIHUB_HOST

    def child_env(self) -> dict[str, str]:
        """What a child process inherits to reach this same instance: without
        ``FLOW_INSTANCE`` it would resolve to ``prod``."""
        return {"FLOW_INSTANCE": self.instance_name}

    # -----------------------------------------------------------------
    # Cross-instance shared paths (computed; not per-instance prefixed)
    # -----------------------------------------------------------------
    # These live directly under ``flow_home`` and are shared across all
    # instances (prod/dev/test) by design — they coordinate state that
    # spans instances, like the migration ledger.

    @property
    def vendor_homes(self) -> dict[str, Path]:
        """Each harness vendor's home directory, by vendor key — wherever it was redirected to.

        A home's own name says nothing: ``CLAUDE_CONFIG_DIR`` may point anywhere. Whoever
        asks which vendor a file belongs to asks here rather than reading a dot-dir off the path.
        """
        from flow_sdk.flowpad_types.vendors import VENDORS  # noqa: PLC0415

        homes = ((v.key, getattr(self, f"{v.key}_home", None)) for v in VENDORS)
        return {key: home for key, home in homes if home is not None}

    @property
    def ui_port(self) -> int:
        """The port a BROWSER should be pointed at to reach this instance's UI.

        Not the same as ``port`` whenever Vite is serving the frontend, which is
        every dev instance — so any deep link built against ``port`` 404s there.
        One owner for that rule: the notification redirect and ``flow record
        url`` both read it here rather than each re-deriving the fallback.
        """
        return self.vite_port if self.vite_port is not None else self.port

    @property
    def global_dir(self) -> Path:
        """``<flow_home>/global`` — cross-instance shared state."""
        return self.flow_home / "global"

    @property
    def migrations_status_dir(self) -> Path:
        """``<flow_home>/global/migrations`` — per-version status JSON files."""
        return self.global_dir / "migrations"

    @property
    def instances_root(self) -> Path:
        """``<flow_home>/instances`` — parent of per-instance canonical
        subdirectories. Contents under each ``instances/<name>/`` are
        out of scope for Phase 1; this exposes the parent path only."""
        return self.flow_home / "instances"

    # -----------------------------------------------------------------
    # Phase B: per-instance canonical directory + sod accessor.
    # Existing path properties (server_json_path, db_path, ...) still
    # point at the legacy locations under flow_home for back-compat;
    # Phase D moves them under instance_dir.
    # -----------------------------------------------------------------

    @property
    def instance_dir(self) -> Path:
        """``<flow_home>/instances/<instance_name>`` — per-instance canonical root."""
        return self.instances_root / self.instance_name

    @property
    def user_asset_root(self) -> Path:
        """The USER scope root for repo assets — ``<it>/agentic-assets/<family>``.
        ``user_home`` for prod; another instance's own folder otherwise. Harness
        dirs (``~/.claude/skills``) stay under ``user_home`` for every instance."""
        return self.user_asset_home or self.user_home

    @property
    def workspace_root(self) -> Path:
        """Where this instance's projects live — the agent mount ROOT.

        ``~/Flowpad workspace`` is prod's. Any other instance (``oss``, ``dev-1``, an e2e
        ``test-*``) keeps its projects in its own instance dir, ``<instance_dir>/workspace``:
        nothing it creates lands among the user's real projects, and deleting the instance
        dir removes them with it. ``is_protected_path`` exempts this subtree's projects from
        the "nothing under ``flow_home`` is a project" rule (``INSTANCE_USER_DIRS``).
        """
        if self.instance_name == "prod":
            return self.user_home / "Flowpad workspace"
        return self.instance_dir / "workspace"

    @property
    def workspaces_home(self) -> Path:
        """Where a NEW user-created workspace's folder goes by default — ``<it>/<name>``.

        ``~/Flowpad`` is prod's. Any other instance gets ``<instance_dir>/workspaces``:
        beside its workspace root, never inside it (a root's top-level folders are projects).
        """
        if self.instance_name == "prod":
            return self.user_home / "Flowpad"
        return self.instance_dir / "workspaces"

    @property
    def deepagents_data_dir(self) -> Path:
        """The Deep Agents worker's session store (one LangGraph checkpoint DB per session).

        Ours, not a vendor's home — so it lives under ``instance_dir`` and is per-instance and
        test-sandboxed by construction, with no redirect env var to invent.
        """
        return self.instance_dir / "deepagents"

    @property
    def sodot_path(self) -> Path:
        """Encrypted secrets file under ``instance_dir``."""
        return self.instance_dir / SODOT_FILENAME

    @property
    def consent_marker_path(self) -> Path:
        """Consent marker file. Presence ⇔ user has approved keychain access.

        Separate from ``sodot_path`` so "consent given" and "sodot has
        content" remain independent facts. Touched by ``enable_secrets()``.
        """
        return self.instance_dir / CONSENT_MARKER_FILENAME

    @property
    def desktop_marker_path(self) -> Path:
        """Desktop-managed marker. Presence ⇔ the Electron app owns this instance.

        Written by the backend at startup when it sees ``FLOWPAD_DESKTOP=1``
        (``server/startup.py::mark_desktop_managed``), which is set only by
        ``electron/uv-manager.js``. It exists because that env var lives in the
        backend process alone: ``flow`` CLI invocations are separate processes
        and cannot see it, so without a persisted fact they cannot tell a
        desktop install from a sandbox. ``cookie_gate.set_cookie`` reads
        this to refuse arming a gate that would lock the desktop app out of its
        own health check.

        Positive evidence rather than the absence of a hub runtime assignment:
        a sandbox has no assignment either until ``/auth/login_callback`` lands,
        so keying on "unassigned" would refuse legitimate arming on a box that
        has not finished starting.

        Holds no secret; the same stat()-only trick as the markers above.
        """
        return self.instance_dir / DESKTOP_MARKER_FILENAME

    @property
    def sod_key(self) -> bytes:
        """Resolve (once, memoized) the per-instance Fernet key.

        Resolution order:
          1. ``SOD_ENC_KEY`` env — a pass-through key (e.g. forwarded by
             Electron after it unlocked the keychain). Used verbatim; the
             keychain AND the consent marker are bypassed (env ⇒ consent).
          2. The OS keychain (``_fetch_or_create_sod_key``), auto-minting on
             first use. We also ensure the ``.secrets_enabled`` marker exists
             so the non-prompting ``is_secrets_enabled()`` sentinel reflects
             reality — decoupled from cloud login: any first secret use sets
             it up, not just login.

        Memoized on this (frozen, process-cached) instance via
        ``object.__setattr__`` — so the keychain prompt fires at most once per
        process. ``dataclasses.replace`` drops this memo (not a dataclass
        field); that's fine, the next access lazily re-resolves.
        """
        cached = getattr(self, "_sod_key_memo", _UNSET)
        if cached is not _UNSET:
            return cached

        env_key = os.environ.get(ENV_SOD_ENC_KEY)
        if env_key:
            key_bytes = env_key.encode()
        else:
            key_bytes = _fetch_or_create_sod_key(self.instance_name)

        # Decoupled-from-login sentinel: record that this instance's local
        # secret store is set up, without ever gating availability on it.
        # Runs in both the env-key and keychain-mint paths so the marker is
        # consistent regardless of how the key was sourced.
        try:
            self.instance_dir.mkdir(parents=True, exist_ok=True)
            if not self.consent_marker_path.exists():
                self.consent_marker_path.touch(mode=0o600)
        except OSError:
            pass

        object.__setattr__(self, "_sod_key_memo", key_bytes)
        return key_bytes

    @property
    def sod(self) -> "FileSodStorage":
        """Per-instance encrypted-secrets store — ALWAYS available.

        The Fernet key is resolved lazily (see ``sod_key``) on the first real
        encrypt/decrypt, so merely obtaining the store — or reading a store
        whose file does not exist yet — never touches the keychain. There is
        no consent gate: the store works regardless of cloud-login state.
        Memoized so every caller shares one ``FileSodStorage`` instance.
        """
        cached = getattr(self, "_sod_store_memo", _UNSET)
        if cached is not _UNSET:
            return cached
        from flow_sdk.sod.file_sod import FileSodStorage

        store = FileSodStorage(key_provider=lambda: self.sod_key, file_path=self.sodot_path)
        object.__setattr__(self, "_sod_store_memo", store)
        return store


def _fetch_or_create_sod_key(instance_name: str) -> bytes:
    """Return the per-instance Fernet key from the OS keychain, minting a new
    random key on first use under ``Flowpad.ai.sod_key``.

    macOS / Windows (pip-installed): routes through the vendored, separately
    signed ``flow-rs`` binary at the ``<instance>.flow-rs`` slot — the SAME
    ``(service, account)`` the signed Electron launcher uses
    (``electron/flow-rs-keychain.js`` ``sodKeyAccount()``). Going through the
    signed binary binds the entry's ACL trust list to ``flow-rs`` (Langware
    Developer ID / Authenticode) instead of the unsigned ``python3.x`` a direct
    ``keyring`` call would bind, so later reads are prompt-free and the entry is
    interchangeable with the desktop app's. A one-time migration adopts any
    pre-existing python-``keyring``-owned key at the legacy bare ``<instance>``
    slot into the signed slot (re-writing the SAME value) so an existing
    ``sodot`` stays decryptable.

    Linux, or when no signed binary is vendored / it is disabled, falls back to
    the direct ``keyring`` path at the legacy bare slot (unchanged behavior).

    This is the keychain-touching primitive (it can trigger the OS prompt).
    Callers memoize the result on the InstanceSettings instance (see
    ``sod_key``), so it runs at most once per process.
    """
    if os.environ.get(ENV_FLOWPAD_DESKTOP) == "1":
        raise SecretsNotEnabledError(
            "Desktop backend refused Python keychain access for SOD key; "
            "Electron must provide SOD_ENC_KEY or seed the key via signed flow-rs."
        )

    from cryptography.fernet import Fernet

    from flow_sdk.flow_rs_binary import (
        FLOW_RS_ACCOUNT_SUFFIX,
        flow_rs_get_restricted,
        flow_rs_set_restricted,
        vendored_flow_rs_enabled,
    )

    # -- Signed-binary path (macOS / Windows with a vendored flow-rs) --
    if vendored_flow_rs_enabled():
        account = f"{instance_name}{FLOW_RS_ACCOUNT_SUFFIX}"

        existing = flow_rs_get_restricted(SOD_KEY_KEYCHAIN_SERVICE, account)
        if existing:
            return existing.encode()

        # One-time migration: adopt an existing python-keyring-owned key at the
        # legacy bare <instance> slot into the signed slot, preserving the value
        # so the existing sodot stays decryptable. Reading python's OWN prior
        # entry is ACL-silent on macOS.
        legacy = _read_legacy_keyring_key(instance_name)
        if legacy:
            flow_rs_set_restricted(SOD_KEY_KEYCHAIN_SERVICE, account, legacy)
            return legacy.encode()

        key_bytes = Fernet.generate_key()
        flow_rs_set_restricted(SOD_KEY_KEYCHAIN_SERVICE, account, key_bytes.decode())
        return key_bytes

    # -- Fallback: direct keyring at the legacy bare slot (Linux / disabled) --
    import keyring

    stored = keyring.get_password(SOD_KEY_KEYCHAIN_SERVICE, instance_name)
    if stored:
        return stored.encode() if isinstance(stored, str) else stored
    key_bytes = Fernet.generate_key()
    keyring.set_password(SOD_KEY_KEYCHAIN_SERVICE, instance_name, key_bytes.decode())
    return key_bytes


def _read_legacy_keyring_key(instance_name: str) -> str | None:
    """Best-effort read of a pre-existing python-``keyring``-owned Fernet key at
    the legacy bare ``<instance>`` slot. Returns ``None`` if absent or keyring is
    unavailable. Kept local to avoid a circular import with the secrets layer."""
    try:
        import keyring

        return keyring.get_password(SOD_KEY_KEYCHAIN_SERVICE, instance_name)
    except Exception:  # noqa: BLE001
        return None


def _reset_sod_key_cache() -> None:
    """Back-compat no-op. The Fernet key is now memoized per-instance (see
    ``sod_key``); ``reset_instance_settings`` drops the instance cache, which
    drops the memo with it. Kept so existing callers/tests don't break.
    """
    return None


# Public alias — code reads ``InstanceSettings`` for type annotations.
InstanceSettings = BaseInstanceSettings
