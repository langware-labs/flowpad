"""
Bootstrap prerequisites and deferred runtime information.

Startup establishes local entities. The SDK awaits bootstrap for rendering
prerequisites, then fetches optional discovery through info after initialization.

Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
Key functions brought over:
  - get_email() -- multi-source email detection (git, OS, env)
  - init_desktop_user() logic -> get_or_create_local_user()
  - init_local_project() -> get_or_create_local_project() with owner
  - init_local_workspace() -> get_or_create_local_workspace() with owner
  - init_local_compute_node() -> get_or_create_local_compute_node() with os_root, StorageProvider
  - init_local_agent() -> get_or_create_local_agent() with agent config
  - Standalone getters: get_desktop_user(), get_local_entity(), etc.
  - Agent detection: OS-specific Claude Code / Cursor detection
  - VFS paths: build_app_paths() with proper VFS-relative computation
  - File system setup: .flow/logs, .flow/system_skills, settings.json
  - Cloud token stubs (flow-cli has no cloud auth)
  - detect_available_llm_providers() using LLMProvider enum
  - get_desktop_bootstrap_info() assembling paths and stored identity
"""

import asyncio
import errno
import functools
import json
import logging
import ntpath
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, List, Optional

from fastapi import APIRouter

from flow_sdk._compat import StrEnum
from flow_sdk._version import __version__
from flow_sdk.builtin.faas.compute_node import ComputeNode
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.user import User, normalize_email
from flow_sdk.builtin.workspace import Workspace
from flow_sdk.config import (
    FLOWPAD_ASSISTANT_DIRNAME,
    FLOWPAD_ASSISTANT_PROJECT_NAME,
    FLOWPAD_ASSISTANT_PROJECT_UNAME,
    ComputeProviderType,
    StorageProvider,
    flowpad_assistant_project_root,
    get_os_root_path,
    system_projects_root,
)
from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.core.schema import build_all_type_payloads
from flow_sdk.db.database import init_db
from flow_sdk.external_apis.llm.llm_drivers.definitions import LLMProvider
from flow_sdk.flowpad_types.runtime_environment import OSType, RuntimeEnvironment
from flow_sdk.fs_store.indexer.auto_index import (
    DEFAULT_AUTO_INDEX_ENABLED,
    DEFAULT_AUTO_INDEX_FUNCTION,
    DEFAULT_AUTO_INDEX_TRIGGER,
    DEFAULT_AUTO_INDEX_TYPE,
    PREF_AUTO_INDEX_ENABLED,
    PREF_AUTO_INDEX_FUNCTION,
    PREF_AUTO_INDEX_TRIGGER,
    PREF_AUTO_INDEX_TYPE,
)
from flow_sdk.models import AppPaths, BootstrapInfo, EnvInfo, LmInfo
from flow_sdk.models.bootstrap_models import RuntimeKind
from flow_sdk.models.responses import ApiFailResponse, ApiResponseStatus, ApiSuccessResponse
from flow_sdk.preferences import (
    DEFAULT_SHARE_MESSAGE_STATUS,
    DEFAULT_SMART_NAVIGATION_LOG,
    PREF_SHARE_MESSAGE_STATUS,
    PREF_SMART_NAVIGATION_LOG,
)
from flow_sdk.schema.data_spec.runtime_info_spec import DeferredDesktopInfo, DeferredInfo
from flow_sdk.utils.git_usable import git_usable

router = APIRouter()


# ---------------------------------------------------------------------------
# Constants (migrated from desktop_loader.py)
# ---------------------------------------------------------------------------

# Domain for default desktop user email
DESKTOP_EMAIL_DOMAIN = "desktop.local"

# Cloud token SOD name (stub -- flow-cli does not use SOD cloud tokens)
CLOUD_TOKEN_SOD_NAME = "flowpad_token"


class AgentName(StrEnum):
    """Enum for LLM agent application names.

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """

    CLAUDE_CODE = "Claude Code"
    CURSOR = "Cursor"


# Agents to check for installation
AGENTS_TO_CHECK = [AgentName.CLAUDE_CODE, AgentName.CURSOR]


# ---------------------------------------------------------------------------
# Email detection (migrated from desktop_loader.py:get_email)
# ---------------------------------------------------------------------------


def get_default_desktop_email() -> str:
    """Generate a default email for desktop users when no email is found.

    Returns:
        Default email in format 'hostname@desktop.local'

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    hostname = socket.gethostname()
    return normalize_email(f"{hostname}@{DESKTOP_EMAIL_DOMAIN}") or ""


def get_name() -> Optional[str]:
    """Get user full name from git config user.name."""
    if not git_usable():
        return None
    try:
        result = subprocess.run(["git", "config", "user.name"], capture_output=True, text=True, timeout=2)
        name = result.stdout.strip()
        if name:
            return name
    except Exception:
        pass
    return None


def get_email() -> Optional[str]:
    """Get user email from git config or OS-specific sources.

    Tries multiple sources in order:
    1. git config user.email
    2. OS-specific methods (macOS defaults, Windows registry)
    3. Environment variables (EMAIL, USER_EMAIL)

    Returns:
        User email address or None if not found

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    # Try git config first (not on a Mac without the Command Line Tools: that would open Apple's installer dialog)
    try:
        if not git_usable():
            raise OSError("git is not usable")
        result = subprocess.run(["git", "config", "user.email"], capture_output=True, text=True, timeout=2)
        email = normalize_email(result.stdout)
        if email:
            return email
    except Exception:
        pass

    # Try OS-specific methods
    system = platform.system()

    if system == "Darwin":  # macOS
        try:
            result = subprocess.run(
                ["defaults", "read", "MobileMeAccounts", "Accounts"],
                capture_output=True,
                text=True,
                timeout=2,
            )
            if result.returncode == 0:
                # Parse AccountID from output
                for line in result.stdout.split("\n"):
                    if "AccountID" in line and "@" in line:
                        # Extract email from line like: AccountID = "email@example.com";
                        parts = line.split('"')
                        if len(parts) >= 2:
                            email = normalize_email(parts[1])
                            if email and "@" in email:
                                return email
        except Exception:
            pass

    elif system == "Windows":
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\IdentityCRL\UserExtendedProperties",
            )
            # Enumerate subkeys to find email
            email = normalize_email(winreg.EnumKey(key, 0))
            if email and "@" in email:
                return email
        except Exception:
            pass

    # Fall back to environment variables
    email = normalize_email(os.environ.get("EMAIL") or os.environ.get("USER_EMAIL"))
    if email:
        return email

    return None


# ---------------------------------------------------------------------------
# Agent detection helpers (migrated from desktop_loader.py)
# ---------------------------------------------------------------------------


def _get_current_os_type() -> OSType:
    """Get current operating system type as OSType enum.

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    system = platform.system()
    if system == "Windows":
        return OSType.WINDOWS
    elif system == "Darwin":
        return OSType.MACOS
    elif system == "Linux":
        return OSType.LINUX
    else:
        # Default to Linux for unknown systems
        return OSType.LINUX


def _check_claude_code_installed(os_type: OSType) -> bool:
    """Check if Claude Code is installed on the system.

    Args:
        os_type: Current operating system type

    Returns:
        True if Claude Code is installed, False otherwise

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    # Check PATH first
    claude_path = shutil.which("claude")
    if claude_path:
        return True

    # Check platform-specific paths
    if os_type == OSType.WINDOWS:
        appdata = os.environ.get("APPDATA", "")
        program_files = os.environ.get("ProgramFiles", "")
        program_files_x86 = os.environ.get("ProgramFiles(x86)", "")

        windows_paths = [
            os.path.join(appdata, "npm", "claude.cmd"),
            os.path.join(appdata, "npm", "claude"),
            os.path.join(program_files, "nodejs", "claude.cmd"),
            os.path.join(program_files_x86, "nodejs", "claude.cmd"),
        ]
        for path in windows_paths:
            if os.path.exists(path):
                return True

    elif os_type in (OSType.MACOS, OSType.LINUX):
        home = str(Path.home())
        unix_paths = [
            os.path.join(home, ".npm-global", "bin", "claude"),
            "/usr/local/bin/claude",
            os.path.join(home, ".local", "bin", "claude"),
            os.path.join(home, "node_modules", ".bin", "claude"),
            os.path.join(home, ".yarn", "bin", "claude"),
            os.path.join(home, ".claude", "local", "claude"),
        ]
        for path in unix_paths:
            if os.path.exists(path):
                return True

    return False


def _check_cursor_installed(os_type: OSType) -> bool:
    """Check if Cursor is installed on the system.

    Args:
        os_type: Current operating system type

    Returns:
        True if Cursor is installed, False otherwise

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    # Check PATH first
    cursor_path = shutil.which("cursor")
    if cursor_path:
        return True

    # Check platform-specific paths
    if os_type == OSType.WINDOWS:
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        program_files = os.environ.get("ProgramFiles", "")

        windows_paths = [
            os.path.join(local_appdata, "Programs", "Cursor", "Cursor.exe"),
            os.path.join(program_files, "Cursor", "Cursor.exe"),
        ]
        for path in windows_paths:
            if os.path.exists(path):
                return True
    elif os_type == OSType.MACOS:
        cursor_app_path = os.path.join(os.path.expanduser("~"), "Applications", "Cursor.app")
        if os.path.exists(cursor_app_path):
            return True
    elif os_type == OSType.LINUX:
        linux_paths = [
            os.path.join(os.path.expanduser("~"), ".local", "bin", "cursor"),
            "/usr/local/bin/cursor",
            "/usr/bin/cursor",
        ]
        for path in linux_paths:
            if os.path.exists(path):
                return True

    return False


def _check_agent_installed(agent_name: AgentName, os_type: OSType) -> bool:
    """Generic function to check if an agent is installed.

    Args:
        agent_name: Name of the agent to check
        os_type: Current operating system type

    Returns:
        True if the agent is installed, False otherwise

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    if agent_name == AgentName.CLAUDE_CODE:
        return _check_claude_code_installed(os_type)
    elif agent_name == AgentName.CURSOR:
        return _check_cursor_installed(os_type)
    else:
        return False


def get_installed_agents() -> List[str]:
    """Get list of installed LLM agent applications on the machine.

    Detects installed applications like Claude Code, Cursor, etc. by checking
    for executables in PATH and common installation directories.

    Returns:
        List of agent names (e.g., ["Claude Code", "Cursor"])

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    installed_agents = []
    os_type = _get_current_os_type()

    # Iterate over agents and check if they're installed
    for agent_name in AGENTS_TO_CHECK:
        if _check_agent_installed(agent_name, os_type):
            installed_agents.append(agent_name.value)

    return installed_agents


# ---------------------------------------------------------------------------
# LLM provider detection (migrated from desktop_loader.py)
# ---------------------------------------------------------------------------


def detect_available_llm_providers() -> List[LLMProvider]:
    """Detect available LLM providers by scanning environment variables for API keys.

    Returns:
        List of LLMProvider enum values for providers with available API keys

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    providers = []

    # Check Anthropic
    if os.getenv("ANTHROPIC_API_KEY"):
        providers.append(LLMProvider.Anthropic)

    # Check OpenAI
    if os.getenv("OPENAI_API_KEY"):
        providers.append(LLMProvider.OpenAI)

    # Check Groq
    if os.getenv("GROQ_API_KEY"):
        providers.append(LLMProvider.Groq)

    # Check Perplexity
    if os.getenv("PERPLEXITY_API_KEY"):
        providers.append(LLMProvider.Perplexity)

    # Check VertexAI (requires Google Cloud credentials)
    if os.getenv("GOOGLE_APPLICATION_CREDENTIALS") or os.getenv("GOOGLE_CLOUD_PROJECT_ID"):
        providers.append(LLMProvider.VertexAI)

    return providers


# ---------------------------------------------------------------------------
# VFS path utilities (migrated from desktop_loader.py)
# ---------------------------------------------------------------------------


def get_vfs_home_path() -> str:
    """Get the VFS home path (Linux-style, relative to root).

    Returns:
        VFS path like "Users/username"

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    home_path = os.path.expanduser("~")
    username = os.path.basename(home_path)
    return f"Users/{username}"


def build_app_paths() -> AppPaths:
    """Build all application paths using simple concatenation.

    All paths are VFS-relative (without leading slash) since the storage
    is mounted at the OS root (/ on Unix, C:\\ on Windows).

    Returns:
        AppPaths object with all paths fully resolved and ready to use with fsManager.

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    from flow_sdk.config import agent_workspace_root  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    root = get_os_root_path()

    from flow_sdk.fs_store.path_utils import vfs_relative_path as _vfs_relative  # noqa: PLC0415

    home = _vfs_relative(str(get_instance_settings().user_home))
    # This instance's workspace, not prod's: ``~/Flowpad workspace`` belongs to prod, every other instance has
    # ``<flow_home>/instances/<name>/workspace`` (``workspace_root``). The UI places new projects and session cwds here.
    workspace = _vfs_relative(str(agent_workspace_root()))
    skills = f"{workspace}/.claude/skills"
    user_skills = f"{home}/.claude/skills"
    user_agents = f"{home}/.claude/agents"
    _assistant_root = flowpad_assistant_project_root()
    system_skills = str(_assistant_root / ".claude" / "skills")
    system_agents = str(_assistant_root / ".claude" / "agents")
    logs = f"{home}/.flow/logs"
    # Per-instance preferences. Lives under instance_dir so multiple instances
    # (oss / prod / app / dev) don't clobber each other's UI prefs. The same
    # absolute path on disk, expressed VFS-relative.
    preferences = _vfs_relative(str(get_instance_settings().instance_dir / "preferences.json"))

    return AppPaths(
        root=root,
        home=home,
        workspace=workspace,
        skills=skills,
        user_skills=user_skills,
        user_agents=user_agents,
        system_skills=system_skills,
        system_agents=system_agents,
        logs=logs,
        preferences=preferences,
        workspaces_home=_vfs_relative(str(get_instance_settings().workspaces_home)),
    )


# ---------------------------------------------------------------------------
# Cloud token management stubs (flow-cli has no cloud auth)
# ---------------------------------------------------------------------------


async def get_cloud_token() -> Optional[str]:
    """Get the cloud token from SOD storage.

    Stub: flow-cli does not use cloud tokens. Always returns None.

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py (stubbed)
    """
    return None


async def store_cloud_token(token: str) -> bool:
    """Store the cloud token in SOD storage.

    Stub: flow-cli does not use cloud tokens. Always returns False.

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py (stubbed)
    """
    return False


async def delete_cloud_token() -> bool:
    """Delete the cloud token from SOD storage.

    Stub: flow-cli does not use cloud tokens. Always returns False.

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py (stubbed)
    """
    return False


async def validate_cloud_token(token: Optional[str] = None) -> bool:
    """Validate the cloud token by checking if it's a valid JWT.

    Stub: flow-cli does not use cloud tokens. Always returns False.

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py (stubbed)
    """
    return False


async def is_cloud_login_available() -> bool:
    """Check if cloud login is available.

    Validates the stored API key against the Flowpad cloud (real HTTP call).
    To avoid triggering a macOS keychain prompt at startup for unrecognized
    binaries, we gate the keychain read on the non-prompting sentinel probe
    (``is_secrets_enabled``). If the user has not yet approved keychain
    access, we treat them as logged-out and the UI's SecretApprovalDialog
    will prompt before any subsequent login attempt.

    Returns False on any failure (no sentinel, no key, network error, invalid
    token). Credential invalidation belongs to the hub client auth seam, which
    can distinguish a real auth-failure envelope/local expiry from an outage or
    an authorization denial. Bootstrap only reports current availability.
    """
    api_key = None
    try:
        from flow_sdk.cli.auth.hub_login import get_api_key, validate_api_key_async
        from flow_sdk.cli.auth.secrets import is_secrets_enabled

        # Non-prompting probe in normal cases, but macOS Keychain can still
        # block an unsigned Python process. Bootstrap must remain bounded.
        try:
            secrets_enabled = await asyncio.wait_for(asyncio.to_thread(is_secrets_enabled), timeout=1.0)
        except asyncio.TimeoutError:
            return False
        if not secrets_enabled:
            return False

        # Read the API key with a short cap. On macOS subprocesses inheriting
        # an unconfigured python-keyring backend, the OS keychain prompt can
        # block forever; bootstrap must not stall on that. A timeout here lands
        # in the outer except with api_key still None → returns False without
        # touching stored creds; the UI re-validates on first user action.
        api_key = await asyncio.wait_for(asyncio.to_thread(get_api_key), timeout=2.0)
        if not api_key:
            return False

        # Real cloud validation — succeeds only when the token is still valid.
        # Cap at a few seconds for the same reason (CI / offline / blip).
        await asyncio.wait_for(validate_api_key_async(api_key), timeout=3.0)
        return True
    except Exception:
        # Never erase credentials on a generic validation exception. The hub
        # client hooks already invalidate on the only authoritative signals:
        # local expiry and a 2xx auth-failure envelope. A connection failure,
        # 5xx, or bare 401/403 may be transient or an authorization denial.
        return False


# ---------------------------------------------------------------------------
# Desktop entity getters (migrated from desktop_loader.py)
# ---------------------------------------------------------------------------


async def get_desktop_user() -> Optional[Entity]:
    """Get the desktop user by querying for users with desktop label.

    Queries all users and filters by --user-type--.desktop label.

    Returns:
        Desktop User entity if found, None otherwise

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    try:
        all_users = await User.get_all(entities_filter=None)
        desktop_users = [user for user in all_users if user.desktop]

        if len(desktop_users) == 0:
            return None

        if len(desktop_users) > 1:
            logging.warning(f"Expected 1 desktop user, found {len(desktop_users)} - using first one")

        return desktop_users[0]

    except Exception as e:
        logging.error(f"Failed to get desktop user: {e}")
        return None


async def get_local_entity(entity_class) -> Optional[Entity]:
    """Get a local entity by querying for entity with uname='local'.

    Args:
        entity_class: The entity class to query (must have get_by_uname method)

    Returns:
        Entity with uname='local' if found, None otherwise

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    entity_name = entity_class.__name__ if hasattr(entity_class, "__name__") else str(entity_class)
    try:
        local_entity = await entity_class.get_by_uname("local")
        return local_entity
    except Exception as e:
        if "Multiple rows were found" in str(e):
            try:
                local_entities = await entity_class.get_all({"match": {"uname": "local"}})
                if local_entities:
                    logging.warning(
                        f"Found {len(local_entities)} @local {entity_name} rows, using the first one: {local_entities[0].id}"
                    )
                    return local_entities[0]
            except Exception as list_error:
                logging.error(f"Failed to resolve duplicate @local {entity_name} rows: {list_error}")
        logging.error(f"Failed to get local {entity_name}: {e}")
        return None


async def get_desktop_compute_node() -> Optional[Entity]:
    """Get the desktop compute node by querying for compute node with uname='local'.

    Returns:
        Desktop ComputeNode entity if found, None otherwise

    Delegates to the single source of truth (read-only, no self-heal mint).
    """
    return await ComputeNode.get_local(create=False)


async def get_desktop_project() -> Optional[Entity]:
    """Get the @local project by querying for project with uname='local'.

    Returns:
        @local Project entity if found, None otherwise

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    return await get_local_entity(Project)


async def get_desktop_workspace() -> Optional[Entity]:
    """Get the @local workspace by querying for workspace with uname='local'.

    Returns:
        @local Workspace entity if found, None otherwise

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    """
    return await get_local_entity(Workspace)


# ---------------------------------------------------------------------------
# Entity initialization (migrated from desktop_loader.py)
# ---------------------------------------------------------------------------


async def get_or_create_local_user() -> User:
    """Get or create the @local desktop user.

    Uses get_email() to try multiple sources for the user's email:
    1. git config user.email
    2. OS-specific methods (macOS MobileMeAccounts, Windows registry)
    3. Environment variables (EMAIL, USER_EMAIL)
    4. Falls back to hostname@desktop.local

    Derives user display name from email: email.split("@")[0].replace(".", " ").title()

    Handles email conflict with delete-and-retry logic from FlowPad.

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py (init_desktop_user)
    """
    local_id = _local_entity_id("user")

    # Stable-id lookup first so wipes recover without changing the @local user's
    # id. Falls through to label/uname paths for legacy random-id rows.
    existing_by_id = await User.get_by_id(local_id)
    if existing_by_id:
        logging.info(f"@local user already exists (by stable id): {existing_by_id.id}")
        return existing_by_id

    # Check if desktop user already exists (by label)
    desktop_user = await get_desktop_user()
    if desktop_user:
        if desktop_user.id != local_id:
            logging.warning(
                "@local user has legacy random id %s; expected stable %s. "
                "Keeping existing row to preserve references — wipe the DB to migrate.",
                desktop_user.id,
                local_id,
            )
        # Handle existing desktop user with no email - update with default email
        if not desktop_user.email:
            default_email = get_default_desktop_email()
            logging.info(f"Desktop user {desktop_user.id} has no email, setting default: {default_email}")
            desktop_user.email = default_email
            await desktop_user.save()
        # Refresh name from git config user.name unless the user manually overrode it
        manually_overridden = desktop_user.name_overridden
        git_name = await asyncio.to_thread(get_name)
        if not manually_overridden and git_name and desktop_user.name != git_name:
            old_name = desktop_user.name
            desktop_user.name = git_name
            await desktop_user.save()
            logging.info(f"Updated desktop user {desktop_user.id} name: {old_name} -> {git_name}")
        logging.info(f"Desktop user already exists: {desktop_user.id} ({desktop_user.email}, {desktop_user.name})")
        return desktop_user

    # Also check by uname for backward compatibility with pre-migration entities
    existing_by_uname = await get_local_entity(User)
    if existing_by_uname:
        if existing_by_uname.id != local_id:
            logging.warning(
                "@local user (uname='local') has legacy random id %s; expected stable %s. "
                "Keeping existing row to preserve references — wipe the DB to migrate.",
                existing_by_uname.id,
                local_id,
            )
        if not existing_by_uname.desktop:
            existing_by_uname.desktop = True
            await existing_by_uname.save()
        # Update email/name: prefer git config user.name unless manually overridden
        email = await asyncio.to_thread(get_email) or get_default_desktop_email()
        git_name = await asyncio.to_thread(get_name)
        name_from_email = email.split("@")[0].replace(".", " ").title()
        manually_overridden = existing_by_uname.name_overridden
        needs_email_update = not existing_by_uname.email
        needs_name_update = not manually_overridden and (
            existing_by_uname.name == "Local Desktop User" or (git_name and existing_by_uname.name != git_name)
        )
        if needs_email_update or needs_name_update:
            if needs_email_update:
                existing_by_uname.email = email
            if needs_name_update:
                existing_by_uname.name = git_name or name_from_email
            await existing_by_uname.save()
            logging.info(f"Updated @local user with email: {existing_by_uname.email}, name: {existing_by_uname.name}")
        return existing_by_uname

    # Create new desktop user
    email = await asyncio.to_thread(get_email)
    if not email:
        email = get_default_desktop_email()
        logging.info(f"No email found for desktop user, using default: {email}")

    # Prefer git config user.name; fall back to email-derived name
    git_name = await asyncio.to_thread(get_name)
    name = git_name or email.split("@")[0].replace(".", " ").title()

    user = User(
        id=local_id,
        type="user",
        uname="local",
        name=name,
        email=email,
        visitor_roles=["owner"],
        desktop=True,
    )

    # Try to save - if it fails due to existing email, delete the old user and retry
    try:
        await user.save()
    except Exception as save_error:
        if "already exist" in str(save_error) and email in str(save_error):
            logging.info(f"Deleting pre-existing user with email {email} and recreating with desktop label")
            existing_user = await User.get_user_by_email(email)
            if existing_user:
                await existing_user.delete()
                await user.save()
            else:
                raise save_error
        else:
            raise save_error

    logging.info(f"Created desktop user: {user.id} ({email})")
    return user


async def _get_or_create_local(cls, *, name: str, owner: Optional[Entity]):
    """Get or create the singleton ``@local`` row of *cls* (Project / Workspace).

    Both are the same recipe: a stable per-machine id, a ``uname="local"``
    fallback lookup for rows minted before that id existed, and a create with
    ``visitor_roles=["owner"]`` that tolerates a concurrent creator.

    Migrated from FlowPad: flowpad/hub/core/desktop_loader.py
    (init_local_project / init_local_workspace).
    """
    entity_type = cls.__name__.lower()
    local_id = _local_entity_id(entity_type)

    entity = await cls.get_by_id(local_id)
    if entity:
        logging.info("@local %s already exists (by stable id): %s", entity_type, entity.id)
        return entity
    entity = await get_local_entity(cls)
    if entity:
        if entity.id != local_id:
            logging.warning(
                "@local %s has legacy random id %s; expected stable %s. "
                "Keeping existing row to preserve references — wipe the DB to migrate.",
                entity_type,
                entity.id,
                local_id,
            )
        logging.info("@local %s already exists: %s", entity_type, entity.id)
        return entity

    logging.info("Creating @local %s for desktop environment", entity_type)
    entity = cls(
        id=local_id,
        type=entity_type,
        uname="local",
        name=name,
        visitor_roles=["owner"],
    )
    try:
        await entity.save(owner=owner)
    except Exception as save_error:
        if "already exist" in str(save_error):
            logging.info("@local %s already exists (race/cache miss), fetching it", entity_type)
            # Bypass uname_cache in case it has a stale entry
            existing = await cls.get_by_prop("uname", "local", entity_type)
            if existing:
                return existing
        raise save_error
    await entity.set_visitor_roles(["owner"])
    logging.info("Created @local %s: %s with owner: %s", entity_type, entity.id, owner.id if owner else "None")
    return entity


async def get_or_create_local_project(desktop_user: Optional[Entity] = None) -> Project:
    """Get or create the @local project (uname="local", visitor_roles=["owner"])."""
    return await _get_or_create_local(Project, name="my_first_project", owner=desktop_user)


async def get_or_create_local_workspace(desktop_user: Optional[Entity] = None) -> Workspace:
    """Get or create the @local workspace (uname="local", visitor_roles=["owner"])."""
    return await _get_or_create_local(Workspace, name="Local Desktop Workspace", owner=desktop_user)


@functools.lru_cache(maxsize=8)
def _local_entity_id(entity_type: str) -> str:
    """Deterministic per-machine id for the @local entities — see the single
    source of truth ``flow_sdk.utils.machine_id.local_entity_id``."""
    from flow_sdk.utils.machine_id import local_entity_id  # noqa: PLC0415

    return local_entity_id(entity_type)


async def get_or_create_local_compute_node(
    local_project: Optional[Entity] = None,
    desktop_user: Optional[Entity] = None,
) -> ComputeNode:
    """Get or create the @local compute node with filesystem storage mounted at root.

    Thin bootstrap wrapper over the single source of truth,
    ``ComputeNode.get_local()`` / ``ComputeNode.create_local()`` (in
    flow_sdk/builtin/faas/compute_node.py). This function additionally
    normalizes storage settings on a pre-existing (possibly legacy) row, which
    is a one-time bootstrap concern rather than something every ``get_local()``
    caller should pay for on the hot path.

    ``local_project`` is accepted for backward compatibility but intentionally
    ignored: the @local compute node is a machine-level singleton, NOT a
    project-owned child. It used to be attached as a child here, which let a
    project-delete cascade destroy it out from under every live session.

    Args:
        local_project: Deprecated/ignored — see above.
        desktop_user: The desktop User entity to set as owner on first creation.
    """
    os_root = get_os_root_path()

    # Resolve without minting so we can normalize storage on a pre-existing row;
    # create_local() (via get_local) handles the deterministic id + race below.
    compute_node = await ComputeNode.get_local(create=False)
    if compute_node is None:
        compute_node = await ComputeNode.create_local(owner=desktop_user)
        logging.info(
            "Created @local compute node: %s with owner: %s, mount_path: %s",
            compute_node.id,
            desktop_user.id if desktop_user else "None",
            os_root,
        )
        return compute_node

    logging.info(f"@local compute node already exists: {compute_node.id}")
    # Ensure storage settings are correct for an existing (possibly legacy) row.
    needs_update = False
    if compute_node.fs_storage_provider != StorageProvider.SANDBOX:
        compute_node.fs_storage_provider = StorageProvider.SANDBOX
        needs_update = True
    if compute_node.fs_storage_mount_path != os_root:
        compute_node.fs_storage_mount_path = os_root
        needs_update = True
    if needs_update:
        await compute_node.save()
        logging.info(f"Updated @local compute node storage settings: provider=SANDBOX, mount_path={os_root}")

    # Generate provider_id if not set (needed for PTY operations)
    if not compute_node.node_provider_id:
        try:
            compute_node.node_provider_id = _new_provider_id("name")
            await compute_node.save()
            logging.info(f"@local compute node initialized with provider_id: {compute_node.node_provider_id}")
        except Exception as e:
            logging.warning(f"Failed to initialize @local compute node provider_id: {e}")

    return compute_node


def _new_provider_id(prefix: str) -> str:
    """Stable per-process id used by PTY session manager & provider caches."""
    return f"{prefix}_{uuid.uuid4()}"


def is_sandbox_available() -> bool:
    """True iff the E2B SDK is installed and an E2B_KEY is configured.

    Drives both the bootstrap `sandbox_available` flag and whether the
    @sandbox compute node is created.
    """
    if not os.getenv("E2B_KEY"):
        return False
    try:
        from flow_sdk.compute.providers.e2b.provider import E2B_AVAILABLE  # noqa: PLC0415

        return E2B_AVAILABLE
    except Exception:
        return False


async def get_or_create_sandbox_compute_node(
    local_project: Optional[Entity] = None,
    desktop_user: Optional[Entity] = None,
) -> ComputeNode:
    """Get or create the @sandbox compute node backed by E2B.

    Mirrors get_or_create_local_compute_node but uses ComputeProviderType.E2B
    and a sandbox-scoped mount path (/home/user). The actual E2B Sandbox
    boots lazily on first PTY attach.
    """
    sandbox_mount_path = "/home/user"

    compute_node: Optional[ComputeNode] = None
    try:
        compute_node = await ComputeNode.get_by_prop("uname", "sandbox", "compute_node")
    except Exception as e:
        if "Multiple rows were found" in str(e):
            try:
                rows = await ComputeNode.get_all({"match": {"uname": "sandbox"}})
                if rows:
                    compute_node = rows[0]
            except Exception as list_error:
                logging.error(f"Failed to resolve duplicate @sandbox rows: {list_error}")

    already_existed = compute_node is not None
    if compute_node is None:
        logging.info("Creating @sandbox compute node for E2B environment")
        compute_node = ComputeNode(
            type="compute_node",
            uname="sandbox",
            name="@sandbox",
            runtime=RuntimeEnvironment(name="e2b_sandbox_runtime", os_type=OSType.LINUX),
            node_provider_type=ComputeProviderType.E2B,
            fs_storage_provider=StorageProvider.SANDBOX,
            fs_storage_mount_path=sandbox_mount_path,
            visitor_roles=["owner"],
        )
        try:
            await compute_node.save(owner=desktop_user)
        except Exception as save_error:
            if "already exist" in str(save_error):
                existing = await ComputeNode.get_by_prop("uname", "sandbox", "compute_node")
                if existing:
                    compute_node = existing
                    already_existed = True
                else:
                    raise save_error
            else:
                raise save_error
        logging.info(
            f"Created @sandbox compute node: {compute_node.id} with owner: "
            f"{desktop_user.id if desktop_user else 'None'}"
        )

    if not already_existed:
        if local_project:
            await local_project.add_child(compute_node)
        await compute_node.set_visitor_roles(["owner"])

    if not compute_node.node_provider_id:
        try:
            compute_node.node_provider_id = _new_provider_id("sandbox")
            await compute_node.save()
            logging.info(f"@sandbox compute node initialized with provider_id: {compute_node.node_provider_id}")
        except Exception as e:
            logging.warning(f"Failed to initialize @sandbox provider_id: {e}")

    return compute_node


# ---------------------------------------------------------------------------
# System projects — Project records mounted at SDK-shipped asset folders.
# ---------------------------------------------------------------------------


async def _ensure_system_projects(desktop_user: Optional[Entity] = None) -> list[Project]:
    """Upsert one Project per subdirectory of flow_sdk/system_projects/.

    Idempotent: queried by uname. Updates fs_storage_mount_path when the SDK
    install path moves (e.g. editable → wheel). Currently only the Flowpad
    Assistant is shipped, but the loop accommodates future system projects.
    """
    root = system_projects_root()
    if not root.is_dir():
        logging.info(f"[bootstrap] No system_projects/ at {root}, skipping")
        return []

    ensured: list[Project] = []
    for sub in sorted(root.iterdir()):
        if not sub.is_dir() or sub.name.startswith("."):
            continue
        if sub.name == FLOWPAD_ASSISTANT_DIRNAME:
            uname = FLOWPAD_ASSISTANT_PROJECT_UNAME
            display_name = FLOWPAD_ASSISTANT_PROJECT_NAME
        else:
            uname = sub.name
            display_name = sub.name.replace("_", " ").title()

        mount_path = str(sub)
        existing = await Project.get_by_prop("uname", uname, "project")
        if existing:
            dirty = False
            if existing.fs_storage_mount_path != mount_path:
                existing.fs_storage_mount_path = mount_path
                dirty = True
            if not getattr(existing, "system", False):
                existing.system = True
                dirty = True
            if dirty:
                await existing.save()
                logging.info(f"[bootstrap] Updated system project '{uname}' → mount={mount_path} system=True")
            ensured.append(existing)
            continue

        project = Project(
            type="project",
            uname=uname,
            name=display_name,
            fs_storage_mount_path=mount_path,
            fs_storage_provider=StorageProvider.LOCAL.value,
            visitor_roles=["owner"],
            system=True,
        )
        try:
            await project.save(owner=desktop_user)
        except Exception as save_error:
            if "already exist" in str(save_error):
                retry = await Project.get_by_prop("uname", uname, "project")
                if retry:
                    ensured.append(retry)
                    continue
            raise
        await project.set_visitor_roles(["owner"])
        ensured.append(project)
        logging.info(f"[bootstrap] Created system project '{uname}' at {mount_path}")

    return ensured


async def _seed_project_namespaces() -> None:
    """Give every already-known project its ontology namespace, and build the map.

    New projects are seeded when they are materialized; this covers the ones that
    existed before. Seeding is idempotent and never overwrites a declaration, so this
    converges — after the first boot it writes nothing and only fills the map, which
    is what a synchronous kind loader reads.
    """
    from flow_sdk.assets.project_manifest import manifest_path  # noqa: PLC0415
    from flow_sdk.builtin.project_manifest import ensure_project_namespace  # noqa: PLC0415
    from flow_sdk.fs_store.operations.all_projects import get_cached_projects, is_inside_any  # noqa: PLC0415
    from flow_sdk.fs_store.path_utils import canonical_posix_path  # noqa: PLC0415

    projects = await get_cached_projects()
    # A project inside another project is never GIVEN a manifest here: rows the
    # picker once minted per session folder would otherwise write one into the outer
    # project on every boot, and a deleted one would come back. One that already
    # declares its namespace is still read, so a deliberate nested project keeps it.
    mounts = {canonical_posix_path(p.fs_storage_mount_path) for p in projects if p.fs_storage_mount_path}
    projects = [
        p
        for p in projects
        if not (
            p.fs_storage_mount_path
            and is_inside_any(canonical_posix_path(p.fs_storage_mount_path), mounts)
            and not manifest_path(Path(p.fs_storage_mount_path)).exists()
        )
    ]

    def _sweep() -> None:
        for project in projects:
            try:
                # Reads the project's manifest, and tells the namespace map what it read —
                # which is why no separate "load every manifest row" query is needed.
                ensure_project_namespace(project)
            except Exception as exc:  # noqa: BLE001 — one bad checkout must not stop the sweep
                logging.warning("[namespace] %s could not be seeded (non-fatal): %s", project.id, exc)

    # ONE thread for the whole sweep. Per project this is a ~40µs file read; a thread
    # hop each costs several times that, and the projects are independent.
    await asyncio.to_thread(_sweep)


async def _reap_protected_path_projects() -> None:
    """Remove stale protected-path Project rows and exact Project shadows.

    Source content and relationship targets are deliberately untouched:
    ``Project.destroy`` / ``FSRecord.destroy`` cascade through entity children,
    while project delete-with-children can remove source folders.
    """
    from flow_sdk.builtin.tab import delete_tabs_for_missing_project  # noqa: PLC0415
    from flow_sdk.core.cache.entity_cache import uname_cache  # noqa: PLC0415
    from flow_sdk.db import get_db_driver  # noqa: PLC0415
    from flow_sdk.fs_store.operations.all_projects import (  # noqa: PLC0415
        invalidate_projects_cache,
    )
    from flow_sdk.fs_store.path_utils import is_protected_path  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    settings = get_instance_settings()
    project_shadows = settings.records_root / "project"
    projects = await Project._db.get_entity_locations(Project.get_type())
    # Legacy rows can carry a location only in their name. Resolve those through
    # the existing Project validator, rather than duplicating its path rules.
    for index, row in enumerate(projects):
        if row.fs_storage_mount_path is None and row.name:
            entity = await Project.get_by_id(row.id)
            if entity is not None:
                projects[index] = row.model_copy(update={"fs_storage_mount_path": entity.fs_storage_mount_path})
    rows_by_id = {project.id: project for project in projects}

    def inspect_locations():
        # Shipped projects live inside the protected install directory. Their
        # explicit system flag keeps the reaper from deleting the rows that
        # _ensure_system_projects just created.
        protected_row_ids = {
            str(project.id)
            for project in projects
            if project.fs_storage_mount_path and is_protected_path(project.fs_storage_mount_path) and not project.system
        }

        # Shadows are the exception: their ``metadata.json`` carries no ``system``
        # key, so the flag above is unavailable and the shape of the path is the only
        # evidence. Resolved once here, outside the per-shadow loop below.
        shipped_system_root = system_projects_root().resolve()

        def _is_shipped_system_project(mount: str | None) -> bool:
            """True for ``<running-install>/flow_sdk/system_projects/<name>``.

            Deliberately the RUNNING install only: a copy under some OTHER install is
            genuinely stale and must still be reaped. (``config.is_system_project_path``
            answers the any-install question and is the wrong one here.)
            """
            if not mount:
                return False
            try:
                return Path(mount).resolve().parent == shipped_system_root
            except OSError:
                return False

        # Orphan shadows are independent evidence: their DB row may already be
        # gone, but protected-path metadata must not survive to be re-adopted.
        shadow_by_id: dict[str, Path] = {}
        protected_shadow_ids: set[str] = set()
        if project_shadows.is_dir():
            for shadow in project_shadows.iterdir():
                metadata = shadow / "metadata.json"
                if not shadow.is_dir() or not metadata.is_file():
                    continue
                try:
                    data = json.loads(metadata.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                project_id = str(data.get("id") or shadow.name)
                mount = data.get("fs_storage_mount_path") or data.get("cwd") or data.get("real_path")
                name = data.get("name")
                if not mount and isinstance(name, str) and (os.path.isabs(name) or ntpath.isabs(name)):
                    mount = name
                if mount and is_protected_path(mount) and not _is_shipped_system_project(mount):
                    protected_shadow_ids.add(project_id)
                    shadow_by_id[project_id] = shadow

        return protected_row_ids, protected_shadow_ids, shadow_by_id

    protected_row_ids, protected_shadow_ids, shadow_by_id = await asyncio.to_thread(inspect_locations)
    protected_ids = protected_row_ids | protected_shadow_ids
    if not protected_ids:
        return

    driver = get_db_driver()
    for project_id in sorted(protected_ids):
        project = rows_by_id.get(project_id)
        if project_id in protected_row_ids and project is not None:
            if hasattr(driver, "fts_delete"):
                await driver.fts_delete(project_id)
            if project.uname:
                uname_cache.invalidate("project", project.uname)
            await Project.delete_by_id(project_id)

        shadow = shadow_by_id.get(project_id) or project_shadows / project_id
        try:
            if shadow.parent.resolve() == project_shadows.resolve():
                shutil.rmtree(shadow)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logging.warning(
                "[bootstrap] Failed to remove protected-path project shadow %s: %s",
                shadow,
                exc,
            )

        if project_id in protected_row_ids or project is None:
            await delete_tabs_for_missing_project(project_id)
        logging.info("[bootstrap] Reaped protected-path project %s", project_id)

    if protected_row_ids:
        invalidate_projects_cache()


async def _tidy_project_rows() -> None:
    """Two repairs of stored project rows, run once per boot (approved 2026-12-13).

    * A project in a temp folder whose folder is gone is deleted, with its sessions and
      the worker history kept for that folder (its ``~/.claude/projects`` folder among
      them). A session in a temp folder needs a project, the folder is then removed by
      whoever made it, and nothing else ever deletes the row: one eval left 2,444 of them.
      This is the delete the cleanup screen runs for a project whose folder is gone.
    * A mount stored in a form other than its canonical one is re-saved canonical, which
      is what lets ``Project.find_by_cwd`` be a query and never a scan.

    Never touched: a project whose folder exists, a project outside the temp folders, a
    shipped or shared project, a folder on a drive that is not connected.
    """
    from flow_sdk.fs_store.operations.all_projects import invalidate_projects_cache  # noqa: PLC0415
    from flow_sdk.fs_store.operations.project_cleanup import HarnessIndex, classify  # noqa: PLC0415
    from flow_sdk.fs_store.path_utils import (  # noqa: PLC0415
        canonical_posix_path,
        is_indexable_project_folder,
        is_valid_project_folder,
    )
    from flow_sdk.schema.data_spec.project_cleanup_spec import CleanupVerdict  # noqa: PLC0415

    rows = await Project.get_all_rows(["fs_storage_mount_path", "system", "remote"])

    def inspect() -> tuple[list[str], dict[str, str]]:
        dead: list[str] = []
        moved: dict[str, str] = {}
        for row in rows:
            mount = row.get("fs_storage_mount_path")
            if not mount or row.get("system") or row.get("remote") or not is_valid_project_folder(mount):
                continue
            try:
                canonical = canonical_posix_path(mount)
            except (OSError, ValueError):
                continue
            # The cleanup screen's own verdict for "the folder is gone" (not: on a drive that is away).
            if not is_indexable_project_folder(canonical) and classify({"cwd": canonical}) is CleanupVerdict.ORPHANED:
                dead.append(str(row["id"]))
            elif canonical != mount:
                moved[str(row["id"])] = canonical
        return dead, moved

    dead, moved = await asyncio.to_thread(inspect)

    for project_id, canonical in moved.items():
        try:
            project = await Project.get_by_id(project_id)
            if project is None or await Project._mount_owners(canonical):
                continue  # the canonical folder already has its project: that one is found
            project.fs_storage_mount_path = canonical
            await project.save()
        except Exception as exc:  # noqa: BLE001 -- one bad row must not stop the rest
            logging.warning("[bootstrap] could not re-save the folder of project %s: %s", project_id, exc)

    if not dead:
        return
    index = await asyncio.to_thread(HarnessIndex.build)
    removed: set[str] = set()
    for project_id in dead:
        try:
            project = await Project.get_by_id(project_id)
            if project is not None:
                await project._delete_with_children(
                    folder="keep", delete_chats=True, harness_index=index, sweep_orphans=False
                )
                removed.add(project_id)
        except Exception as exc:  # noqa: BLE001 -- one bad row must not stop the rest
            logging.warning("[bootstrap] could not remove dead temp project %s: %s", project_id, exc)
    if removed:
        await Project._sweep_shadow_orphans(removed, set())
        invalidate_projects_cache()
        logging.info("[bootstrap] removed %d projects whose temp folder is gone", len(removed))


async def _index_system_project_markdowns(projects: list[Project]) -> None:
    """Seed Markdown entities for every .md file under each system project's
    ``docs/`` subtree.

    The async indexer is the canonical path, but it runs out-of-band — and
    several scenarios (welcome favorite seed, Flowpad Assistant docs panel,
    hello-flowpad spec) need the entities present on the very first bootstrap.
    Walking a handful of system-shipped folders synchronously is cheap.
    Idempotent: ``Entity.save()`` deduplicates by uuid5-derived id.
    """
    from pathlib import Path  # noqa: PLC0415

    from flow_sdk.core.entity import Entity  # noqa: PLC0415
    from flow_sdk.db import get_db_driver  # noqa: PLC0415
    from flow_sdk.db.drivers.sqlite.sqlite_driver import FtsEntry  # noqa: PLC0415
    from flow_sdk.fs_store.fs_ref import FSRef as _FSRef  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    fts_entries: list[FtsEntry] = []
    for proj in projects:
        mount = proj.fs_storage_mount_path
        if not mount:
            continue
        root = Path(mount)
        base = root / "docs"
        if base.is_dir():
            from flow_sdk.request_context.foreground import yield_to_foreground  # noqa: PLC0415

            for md_path in base.rglob("*.md"):
                await yield_to_foreground()
                try:
                    # Resolve id READ-ONLY (frontmatter id, else stable
                    # uuid5(path)) — extract_markdown requires it since capsule
                    # refactor 4f94fb92, and bootstrap must not stamp identity
                    # capsules into tracked repo/system docs. Deterministic id
                    # also makes this seeding idempotent across bootstraps.
                    from flow_sdk.fs_store.indexer.reconcile import reconcile  # noqa: PLC0415

                    info = SchemaRegistry.get("markdown")
                    ref = _FSRef(md_path, read_only=True)
                    rec = info.record_for(ref, reconcile(info, info.layout_for(ref), None, None, write=False, ref=ref))
                    if rec is None:
                        continue
                    # System-project ownership is authoritative at seed time.
                    # A desktop clear recreates the project with a fresh id,
                    # while the shipped record metadata may still carry the
                    # previous id. Never preserve that stale foreign key:
                    # search scope and every project-derived view must point at
                    # the project row created by this bootstrap.
                    if proj.id:
                        object.__setattr__(rec, "project_id", proj.id)
                    # Stamp `system` on the record so from_record persists it in
                    # the single upsert — avoids a redundant second save() per
                    # file just to flip the flag (include_system filters rely on it).
                    object.__setattr__(rec, "system", True)
                    await yield_to_foreground()
                    entity = await Entity.from_record(rec, notify=False)
                    # ``from_record`` deliberately suppresses the DB→disk store
                    # path, including its normal FTS upsert. System markdowns
                    # are read directly from their shipped files (not record
                    # shadows), so collect their already-parsed search content
                    # and index the whole walk in ONE batch below — this runs on
                    # startup and again on every clear, so per-file upserts would
                    # be a session open/close cycle per shipped doc.
                    search_content = rec.search_content
                    if search_content is not None:
                        fts_entries.append(
                            FtsEntry.from_record(
                                entity.id,
                                str(rec.type or rec._record_type),
                                getattr(entity, "name", None),
                                rec,
                            )
                        )
                except Exception as e:
                    logging.debug(f"[bootstrap] failed to index system markdown {md_path}: {e}")

    if fts_entries:
        try:
            from flow_sdk.request_context.foreground import yield_to_foreground  # noqa: PLC0415

            driver = get_db_driver()
            if hasattr(driver, "fts_upsert"):
                # Chunk FTS writes so background startup indexing never holds
                # SQLite's writer lock across all shipped docs in one shot.
                _fts_chunk = 8
                for start in range(0, len(fts_entries), _fts_chunk):
                    await yield_to_foreground()
                    await driver.fts_upsert(fts_entries[start : start + _fts_chunk])
        except Exception as e:
            logging.debug(f"[bootstrap] failed to index system markdown search content: {e}")


async def index_system_content() -> None:
    """Once-per-process system content indexing: system projects, their
    markdown docs, and the SDK-shipped assistant assets (hash-gated).

    Spawned as a detached task from server startup
    (``app._on_server_startup``) — NEVER inline in the bootstrap request
    path. The markdown walk's per-file DB upserts and the asset index are
    exactly the work that used to push cold bootstraps past the slowness
    threshold. Every step is idempotent; each is best-effort so one failure
    doesn't abort the rest.
    """
    from flow_sdk.request_context.foreground import mark_background_task, yield_to_foreground  # noqa: PLC0415

    mark_background_task()
    try:
        await init_db()
        user = await get_or_create_local_user()
        project = await get_or_create_local_project(desktop_user=user)
    except Exception:
        logging.exception("[startup-index] base entities unavailable; skipping system content index")
        return

    system_projects: list[Project] = []
    try:
        await yield_to_foreground()
        system_projects = await _ensure_system_projects(desktop_user=user)
    except Exception as e:
        logging.warning(f"[startup-index] Failed to ensure system projects (non-fatal): {e}")
    try:
        await yield_to_foreground()
        await _reap_protected_path_projects()
    except Exception as e:
        logging.warning(f"[startup-index] Failed to reap mount-root project (non-fatal): {e}")
    try:
        await yield_to_foreground()
        await _seed_project_namespaces()
    except Exception as e:
        logging.warning(f"[startup-index] Failed to seed project namespaces (non-fatal): {e}")
    try:
        await yield_to_foreground()
        await _index_system_project_markdowns(system_projects)
    except Exception as e:
        logging.warning(f"[startup-index] Failed to index system markdowns (non-fatal): {e}")
    try:
        await yield_to_foreground()
        compute_node = await get_or_create_local_compute_node(local_project=project, desktop_user=user)
        await compute_node._index_system_assets()
    except Exception as e:
        logging.warning(f"[startup-index] Failed to index system assets (non-fatal): {e}")
    # Seed the one-shot onboarding assets now that the markdown index has
    # landed. This used to run inline in the bootstrap request, where it polled
    # the not-yet-ready index for up to 2.5s — the single biggest cold-bootstrap
    # cost. Here the Welcome doc is already indexed, so it's a cheap lookup.
    try:
        await yield_to_foreground()
        await create_onboarding_assets(user)
    except Exception as e:
        logging.warning(f"[startup-index] Failed to seed onboarding assets (non-fatal): {e}")
    # Last: it can have thousands of rows to remove, and nothing above waits for it.
    try:
        await yield_to_foreground()
        await _tidy_project_rows()
    except Exception as e:
        logging.warning(f"[startup-index] Failed to tidy project rows (non-fatal): {e}")


# Bookmark.source value tagging the onboarding favorite (used to find/delete it
# on reset). The Welcome FeedEntry is tagged by ``data.category`` below.
_ONBOARDING_SOURCE = "onboarding"
# data.category on the Welcome feed entry — the stable id used to find/dedup/delete
# it (robust vs the old ``data.kind == "wiki_tip"`` match).
_ONBOARDING_FEED_CATEGORY = "onboarding.feed_welcome"
# Preference gate (a dotted PrefKey in preferences.json, mirrored to the frontend
# registry as PrefKey.ONBOARDING_WELCOME). true|missing → seed on start, then false.
# This is the ONE key both the backend (this seeder) and the frontend (a surfaced
# toggle) write; both merge into preferences.json so they don't clobber other keys,
# but this key itself is last-writer-wins by design (the backend writes it at most
# once per boot, so a concurrent UI toggle losing is benign: re-seed or don't).
_ONBOARDING_WELCOME_KEY = "preferences.onboarding.welcome"
# Default when the key is absent: true ⇒ a fresh instance seeds on first start.
_ONBOARDING_WELCOME_DEFAULT = True


def _preferences_path() -> Path:
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    return get_instance_settings().instance_dir / "preferences.json"


def _read_pref(key: str, default: Any) -> Any:
    """Read a single key from the instance preferences.json. Thin wrapper over
    the shared, import-light reader (``flow_sdk.preferences``)."""
    from flow_sdk.preferences import read_instance_pref  # noqa: PLC0415

    return read_instance_pref(key, default)


def _write_pref(key: str, value: Any) -> None:
    """Merge a single key into preferences.json (read-modify-write), preserving
    every other key the frontend owns. Thin wrapper over the shared writer.

    Writing ``index_function`` also drops the cached shared indexer, because
    ``build_default_indexer`` picks the scan mode once and ``get_shared_indexer``
    caches the instance for the process lifetime — without this the new mode would
    only apply after a restart.
    """
    from flow_sdk.preferences import write_instance_pref  # noqa: PLC0415

    if not write_instance_pref(key, value):
        logging.warning(f"[onboarding] failed to write {key} to preferences.json")
        return
    if key == PREF_AUTO_INDEX_FUNCTION:
        try:
            from flow_sdk.fs_store.indexer import reset_shared_indexer  # noqa: PLC0415

            reset_shared_indexer()
        except Exception:
            logging.debug("[preferences] shared-indexer reset skipped", exc_info=True)


def _resolve_supported_pages() -> list[str]:
    """Which SPA page(s) this local server advertises in bootstrap.

    The same OSS bundle renders either the desktop (`desk`) or the hub (`hub`)
    page, selected by `supported_pages`. The local desktop server serves BOTH:
    `desk` stays first so it remains the default landing home (an unqualified
    dock never redirects away from desktop), while `hub` is also advertised so
    the hub page's dock URLs (`/dock/hub/...`) are reachable in the same build
    without the version-modal toggle.

    Because `desk` is present, the frontend's `isHubOnly()` stays false, so the
    app keeps calling the desktop-only endpoints (`tab`, `capability`,
    `bookmark`, ...) as normal.
    """
    return ["desk", "hub"]


async def create_onboarding_assets(user: User) -> None:
    """One-shot onboarding seed for the user's home view:

    1. a favorite **bookmark** to the Welcome markdown (already a fixture), and
    2. a Welcome **feed entry** tagged ``data.category == "onboarding.feed_welcome"``
       (kept ``kind == "wiki_tip"`` so WikiTipFeedEntryCard renders it and a click
       opens the Welcome wiki; see docs/wikitip.md).

    Gated by the ``preferences.onboarding.welcome`` preference (true|missing → seed,
    then flip it to false). Each asset is created idempotently so a stray true with
    assets already present can't duplicate them. Runs at the tail of
    ``index_system_content`` (after the markdown index has landed), so the Welcome
    doc is a plain lookup. If it's still not found, leave the gate on so the next
    process restart retries. Flip the gate back on (or ``/onboarding/reset``) to
    re-seed.
    """
    if not _read_pref(_ONBOARDING_WELCOME_KEY, _ONBOARDING_WELCOME_DEFAULT):
        return

    from flow_sdk.builtin.bookmark import Bookmark, BookmarkType  # noqa: PLC0415
    from flow_sdk.builtin.claude_memory_entities import Docs  # noqa: PLC0415
    from flow_sdk.builtin.feed_entry import FeedEntry, FeedStatus  # noqa: PLC0415

    candidates = await Docs.get_all({"name": "Welcome"})
    if not candidates:
        logging.info("[bootstrap] Welcome markdown not indexed; skipping onboarding seed for now")
        return
    welcome = candidates[0]

    # 1) Favorite bookmark to the Welcome page on the home view (skip if present).
    has_bookmark = any(
        getattr(bm, "source", None) == _ONBOARDING_SOURCE for bm in await Bookmark.get_all(source_entity=user.typeid)
    )
    if not has_bookmark:
        favorite = Bookmark(
            bookmark_type=BookmarkType.FAVORITE.value,
            title="Welcome",
            source=_ONBOARDING_SOURCE,
            data={
                "entity_type": "markdown",
                "entity_id": str(welcome.typeid),
                "icon": "BookOpen",
                # The favorite click handler reads asset_ref from data.nav and
                # routes directly, bypassing a name-resolution hop on click.
                "nav": {"asset_ref": welcome.asset_ref or ""},
            },
        )
        await favorite.save(owner=user)

    # 2) Welcome Home Feed entry pointing at the Welcome wiki page (skip if present).
    has_feed = any(
        (fe.data or {}).get("category") == _ONBOARDING_FEED_CATEGORY
        for fe in await FeedEntry.get_all(source_entity=user.typeid)
    )
    if not has_feed:
        feed_entry = FeedEntry(
            feed_status=FeedStatus.NEW.value,
            data={
                "category": _ONBOARDING_FEED_CATEGORY,
                "kind": "wiki_tip",
                "wiki": "Welcome",
                "type_id": str(welcome.typeid),
            },
        )
        await feed_entry.save(user.typeid)

    # Done — flip the gate off. The pref is the sole onboarding SSOT (nothing reads
    # the legacy User.onboarded field anymore).
    _write_pref(_ONBOARDING_WELCOME_KEY, False)
    logging.info(f"[bootstrap] Seeded onboarding assets (favorite + Welcome feed) for user {user.typeid}")


async def _delete_onboarding_assets(user: User) -> int:
    """Remove the seeded onboarding assets (favorite bookmark + WikiTip feed
    entry) for ``user``. Returns the count removed."""
    from flow_sdk.builtin.bookmark import Bookmark  # noqa: PLC0415
    from flow_sdk.builtin.feed_entry import FeedEntry  # noqa: PLC0415

    removed = 0
    for bm in await Bookmark.get_all(source_entity=user.typeid):
        if getattr(bm, "source", None) == _ONBOARDING_SOURCE:
            await bm.delete()
            removed += 1
    for fe in await FeedEntry.get_all(source_entity=user.typeid):
        data = fe.data or {}
        # Match the Welcome feed entry by its category tag; also clean up entries
        # seeded by the older kind-only tagging so reset stays effective.
        if data.get("category") == _ONBOARDING_FEED_CATEGORY or data.get("kind") == "wiki_tip":
            await fe.delete()
            removed += 1
    return removed


@router.get("/api/v1/onboarding/status")
async def onboarding_status() -> ApiSuccessResponse[dict]:
    """Whether onboarding assets have been seeded. Onboarded ≡ the
    ``preferences.onboarding.welcome`` gate is off. Surfaced in profile settings."""
    return ApiSuccessResponse[dict](
        data={"onboarded": not _read_pref(_ONBOARDING_WELCOME_KEY, _ONBOARDING_WELCOME_DEFAULT)}
    )


def _flowpad_git_state() -> dict:
    from flow_sdk.utils.flowpad_git import hub_git_origin, is_flowpad_git_configured  # noqa: PLC0415

    return {"hub": hub_git_origin(), "configured": is_flowpad_git_configured()}


@router.get("/api/v1/flowpad-git/status")
async def flowpad_git_status() -> ApiSuccessResponse[dict]:
    """Is plain git signed in to the hub (the credential helper in ~/.gitconfig)? Shown in settings."""
    return ApiSuccessResponse[dict](data=await asyncio.to_thread(_flowpad_git_state))


@router.post("/api/v1/flowpad-git/{action}")
async def flowpad_git_change(action: str) -> ApiSuccessResponse[dict] | ApiFailResponse:
    """``configure`` installs the hub credential helper (idempotent); ``clear`` removes it. Answers the new state."""
    from flow_sdk.utils.flowpad_git import clear_flowpad_git, configure_flowpad_git  # noqa: PLC0415

    change = {"configure": configure_flowpad_git, "clear": clear_flowpad_git}.get(action)
    if change is None:
        return ApiFailResponse(message="action is configure or clear", status_code=400)

    def run() -> dict:
        change()
        return _flowpad_git_state()

    return ApiSuccessResponse[dict](data=await asyncio.to_thread(run))


@router.post("/api/v1/onboarding/reset")
async def onboarding_reset() -> ApiSuccessResponse[dict]:
    """Reset onboarding: delete the seeded assets, turn the
    ``preferences.onboarding.welcome`` gate back on, and re-seed fresh (which flips
    the gate off again). A dev/testing affordance surfaced in profile settings."""
    user = await get_or_create_local_user()
    removed = await _delete_onboarding_assets(user)
    _write_pref(_ONBOARDING_WELCOME_KEY, True)
    await create_onboarding_assets(user)
    logging.info(f"[onboarding/reset] removed {removed} asset(s), re-seeded for user {user.typeid}")
    return ApiSuccessResponse[dict](
        data={"onboarded": not _read_pref(_ONBOARDING_WELCOME_KEY, _ONBOARDING_WELCOME_DEFAULT)}
    )


#: The `llm-setup` wizard's own 4 tools, by the binary name each one's
#: `completion_check` actually looks for on PATH — never the wizard step id,
#: which is a different spelling (``claude-code`` the step, ``claude`` the
#: binary; ``python`` the step, ``python3``/``python`` the two names its check
#: tries either of).
_DEBUG_TOOL_BINARIES = ["claude", "python3", "python", "git", "node"]

#: The winget ids the wizard installs these with on Windows (`git-on-path`, `node-on-path`). Those
#: installs are machine-wide, under Program Files, where only the package's own uninstaller —
#: run as administrator — can remove them; deleting the file is refused (WinError 5).
_WINGET_IDS = {"git": ("Git.Git",), "node": ("OpenJS.NodeJS.LTS", "OpenJS.NodeJS")}


def _all_users_winget_ids(name: str, found: Path) -> tuple[str, ...]:
    """The winget ids to uninstall *found* with when it is a Windows all-users install, else ``()``."""
    if sys.platform != "win32" or name not in _WINGET_IDS:
        return ()
    roots = [os.environ.get(var) for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData")]
    resolved = found.resolve()
    if any(root and resolved.is_relative_to(Path(root).resolve()) for root in roots):
        return _WINGET_IDS[name]
    return ()


def _find_winget() -> Optional[str]:
    windows_apps = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps"
    return shutil.which("winget", path=os.environ.get("PATH", "") + os.pathsep + str(windows_apps))


async def _winget_uninstall(ids: tuple[str, ...]) -> tuple[Optional[str], str]:
    """Uninstall whichever of *ids* winget lists as installed, as ``(package, "")``, or ``(None, why)``.

    The uninstall runs ELEVATED, behind Windows' admin prompt on this machine's screen, and waits
    for the answer. Unelevated, a silent MSI uninstaller (Node.js) cannot raise that prompt itself
    and fails at once with Error 1730 "You must be an Administrator" (exit 1603); Git's own
    uninstaller happens to elevate itself, which is why only Node failed.
    """
    winget = _find_winget()
    if not winget:
        return None, "winget not found"
    package = await _winget_installed_id(winget, ids)
    if package is None:
        return None, f"winget lists none of {', '.join(ids)} as installed"
    code, why = await _run_elevated(winget, ["uninstall", "--id", package, "-e", "--silent", *_WINGET_QUIET])
    if code == 0:
        return package, ""
    return None, f"winget uninstall {package}: {why or f'exit 0x{code & 0xFFFFFFFF:08X}'}"


_WINGET_QUIET = ("--accept-source-agreements", "--disable-interactivity")


async def _winget_installed_id(winget: str, ids: tuple[str, ...]) -> Optional[str]:
    """The first of *ids* that ``winget list`` finds installed — a read, so no admin prompt."""
    for package in ids:
        proc = await asyncio.create_subprocess_exec(
            winget,
            "list",
            "--id",
            package,
            "-e",
            *_WINGET_QUIET,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        if await proc.wait() == 0:
            return package
    return None


async def _run_elevated(exe: str, args: List[str]) -> tuple[int, str]:
    """Run *exe* as administrator through Windows' admin prompt and wait: ``(exit code, why)``.

    An elevated child's output cannot be piped back, so only its exit code returns; *why* is set
    when the prompt itself was declined.
    """
    quoted = ", ".join("'" + arg.replace("'", "''") + "'" for arg in args)
    script = (
        f"try {{ $p = Start-Process -FilePath '{exe}' -ArgumentList @({quoted}) -Verb RunAs -Wait -PassThru "
        "-WindowStyle Hidden -ErrorAction Stop; exit $p.ExitCode } "
        "catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1223 }"
    )
    proc = await asyncio.create_subprocess_exec(
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        script,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _stdout, stderr = await proc.communicate()
    code = proc.returncode or 0
    if code == 1223:
        return code, f"admin prompt declined ({stderr.decode(errors='replace').strip()[:160]})"
    return code, ""


#: What the wizard installs on Windows WITHOUT administrator rights (`git-on-path`, `python-on-path`,
#: `node-on-path`): portable MinGit and per-user Python through winget, Node as a zip unpacked under the
#: user's profile. Deleting the file leaves winget's record (and MinGit's `Links` alias) behind, so the
#: tool reads as installed to winget and as missing to everything else.
_USER_WINGET_IDS = {
    "git": ("Git.MinGit",),
    "python": ("Python.Python.3.12",),
    "python3": ("Python.Python.3.12",),
    "py": ("Python.Python.3.12",),
}


def _under(path: Path, root: Path) -> bool:
    """Whether *path* (as found, or with symlinks resolved) is inside *root*."""
    for candidate in (path, path.resolve()):
        if Path(os.path.normcase(candidate)).is_relative_to(Path(os.path.normcase(root))):
            return True
    return False


def _per_user_winget_ids(name: str, found: Path) -> tuple[str, ...]:
    """The winget ids to uninstall *found* with when it is one of the wizard's per-user installs, else ``()``."""
    local = os.environ.get("LOCALAPPDATA")
    if sys.platform != "win32" or name not in _USER_WINGET_IDS or not local:
        return ()
    roots = (Path(local) / "Microsoft" / "WinGet", Path(local) / "Programs" / "Python")
    return _USER_WINGET_IDS[name] if any(_under(found, root) for root in roots) else ()


def _node_zip_dirs() -> list[Path]:
    """The folders the zip route unpacked Node into (``%LOCALAPPDATA%\\Programs\\node-v*-win-*``)."""
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return []
    return sorted(path for path in (Path(local) / "Programs").glob("node-v*-win-*") if path.is_dir())


async def _drop_from_user_path(folders: list[Path]) -> None:
    """Take *folders* out of the user's PATH (registry). The folders are passed in the environment, not the script."""
    script = (
        "$drop = @($env:FLOWPAD_DROP -split '[|]' | Where-Object { $_ }); "
        "$user = [Environment]::GetEnvironmentVariable('Path', 'User'); "
        "$keep = @(($user -split ';') | Where-Object { $_ -and ($drop -inotcontains $_.TrimEnd('\\')) }); "
        "[Environment]::SetEnvironmentVariable('Path', ($keep -join ';'), 'User')"
    )
    proc = await asyncio.create_subprocess_exec(
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        script,
        env={**os.environ, "FLOWPAD_DROP": "|".join(str(folder).rstrip("\\") for folder in folders)},
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await proc.wait()


async def _winget_uninstall_user(ids: tuple[str, ...]) -> tuple[Optional[str], str]:
    """Uninstall whichever of *ids* winget lists, as ``(package, "")``, or ``(None, why)``.

    No elevation: these are per-user packages, so there is no administrator prompt to wait behind.
    """
    winget = _find_winget()
    if not winget:
        return None, "winget not found"
    package = await _winget_installed_id(winget, ids)
    if package is None:
        return None, f"winget lists none of {', '.join(ids)} as installed"
    proc = await asyncio.create_subprocess_exec(
        winget,
        "uninstall",
        "--id",
        package,
        "-e",
        "--silent",
        *_WINGET_QUIET,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await proc.communicate()
    code = proc.returncode or 0
    if code == 0:
        return package, ""
    last = (output.decode(errors="replace").strip().splitlines() or [""])[-1][:160]
    return None, f"winget uninstall {package}: exit 0x{code & 0xFFFFFFFF:08X} {last}".rstrip()


async def _remove_windows_user_install(name: str, found: Path) -> Optional[tuple[bool, str]]:
    """Remove *found* when it is one of the wizard's per-user Windows installs: ``(ok, what)``, else ``None``.

    Uninstalls through winget (Git, Python) so its record and alias go too, and deletes the Node zip's folders and
    their PATH entries — every one of them, since an x64 and an ARM64 copy can sit side by side.
    """
    if sys.platform != "win32":
        return None
    node_dirs = _node_zip_dirs()
    if name == "node" and any(_under(found, folder) for folder in node_dirs):
        try:
            for folder in node_dirs:
                shutil.rmtree(folder)
        except OSError as exc:
            return False, f"node ({exc})"
        await _drop_from_user_path(node_dirs)
        return True, f"node ({', '.join(folder.name for folder in node_dirs)})"
    ids = _per_user_winget_ids(name, found)
    if ids:
        package, why = await _winget_uninstall_user(ids)
        return (True, f"{name} (winget: {package})") if package else (False, f"{name} ({why})")
    return None


def _brew_formula_of(resolved: Path) -> Optional[str]:
    """The Homebrew formula that owns *resolved*, when it is a Homebrew symlink
    into a Cellar — parsed from the REALPATH rather than a hardcoded name table,
    since a versioned formula's name does not match the binary it installs
    (``python@3.12`` -> ``python3``). ``None`` means: not Homebrew's, remove
    the file itself.
    """
    parts = resolved.parts
    if "Cellar" in parts:
        i = parts.index("Cellar")
        if i + 1 < len(parts):
            return parts[i + 1]
    return None


def _is_flowpads_own(found: Path) -> bool:
    """Whether *found* is Flowpad's own install — its venv (``sys.prefix``) or the interpreter it
    runs on. The server puts its own interpreter folder FIRST on PATH, so a plain ``which python3``
    answers Flowpad's venv python; removing that leaves the built-in harness with no executable,
    every LLM source refused ``not_installed``, and the wizard asking for a source forever.
    """
    if found.parent.resolve().is_relative_to(Path(sys.prefix).resolve()):
        return True
    return found.resolve() == Path(sys.executable).resolve()


def _which_users_tool(name: str, search_path: str) -> tuple[Optional[str], bool]:
    """The first *name* on *search_path* that is NOT Flowpad's own, and whether a Flowpad-own copy
    was passed over on the way — searched folder by folder, so the user's copy further down PATH
    is still found (``shutil.which`` alone stops at the first hit)."""
    kept_own = False
    for folder in search_path.split(os.pathsep):
        found = shutil.which(name, path=folder) if folder else None
        if not found:
            continue
        if _is_flowpads_own(Path(found)):
            kept_own = True
            continue
        return found, kept_own
    return None, kept_own


async def remove_debug_tools() -> dict:
    """DEBUG ONLY — temporary, for testing the `llm-setup` wizard end to end. Served as
    ``POST /api/v1/graph/compute_node/@local/remove-tools`` (``ComputeNode.remove_tools_action``).

    ACTUALLY UNINSTALLS every one of its 4 tools found on this box — `brew
    uninstall --force` for anything Homebrew manages, `winget uninstall` for
    the Windows all-users git/node an older wizard installed (behind Windows'
    admin prompt), `winget uninstall` (no prompt) for the per-user Git and Python
    the wizard installs now, the Node zip's folders and PATH entries, and deleting
    the file directly for anything else (e.g. Claude Code's own curl-installed
    binary).

    Flowpad's own install is never touched: its venv's ``python``/``python3``
    and the interpreter it runs on are skipped, and the search goes on down
    PATH to the user's copy (see ``_is_flowpads_own``).

    The answer sorts every tool into one of four lists, so nothing reads as an error that is
    not one: ``removed``; ``absent`` (not on this box); ``kept`` (Flowpad's own interpreter, or
    a copy on a read-only system volume such as Apple's ``/usr/bin/git``, which cannot be
    removed at all); ``failed`` (a removal that should have worked and did not, with why).

    Then runs the wizard CHECK-ONLY right here — the icons in the wizard's own
    page are its LAST COMPLETED run's record (`run_state`), never a live
    filesystem check, so removing a binary alone would leave them exactly as
    green as before until something re-runs the wizard. Check-only is that
    something: it reports what is genuinely true right now, WITHOUT asking to
    install anything — the actual install flow, with its live per-step
    progress, is still `Run setup again`'s job, one click away.

    Remove this route and its button once the wizard work is done — see
    FLOWPAD-2171.
    """
    combined_path = os.environ.get("PATH", "") + os.pathsep + str(Path.home() / ".local" / "bin")
    removed: List[str] = []
    absent: List[str] = []
    kept: List[str] = []
    failed: List[str] = []
    # On Windows the wizard's Python check also accepts the `py` launcher, and a per-user Python can be on the
    # machine with only that on PATH — so it is looked for too, but never reported as absent.
    for name in (*_DEBUG_TOOL_BINARIES, *(("py",) if sys.platform == "win32" else ())):
        found, kept_own = _which_users_tool(name, combined_path)
        if name == "py" and not found:
            continue
        if not found:
            (kept if kept_own else absent).append(f"{name} (Flowpad's own)" if kept_own else name)
            continue
        path = Path(found)
        winget_ids = _all_users_winget_ids(name, path)
        if winget_ids:
            package, why = await _winget_uninstall(winget_ids)
            if package:
                removed.append(f"{name} (winget: {package}, all users)")
            else:
                failed.append(f"{name} ({why})")
            continue
        user_install = await _remove_windows_user_install(name, path)
        if name == "py" and user_install is None:
            continue  # a system-wide launcher (C:\Windows\py.exe) is not something the wizard installed
        if user_install is not None:
            ok, what = user_install
            (removed if ok else failed).append(what)
            continue
        formula = _brew_formula_of(path.resolve())
        try:
            if formula:
                proc = await asyncio.create_subprocess_exec(
                    "brew",
                    "uninstall",
                    "--force",
                    formula,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                _stdout, stderr = await proc.communicate()
                if proc.returncode != 0:
                    failed.append(f"{name} (brew uninstall {formula}: {stderr.decode().strip()[:200]})")
                    continue
                removed.append(f"{name} (brew: {formula})")
            else:
                path.unlink()
                removed.append(name)
        except OSError as exc:
            if exc.errno == errno.EROFS:
                kept.append(f"{name} (system copy, read-only)")
            else:
                failed.append(f"{name} ({exc})")

    # Re-sweep, or the in-memory capability values still point at the binaries just
    # removed: `resolve_builtin_worker_type` would keep picking Claude Code, and the
    # wizard's agent rung would spawn a `claude` that is gone instead of falling back
    # to the bootstrap worker (deepagents). A swept "absent" is authoritative.
    from flow_sdk.core.capabilities.discovery import run_discovery  # noqa: PLC0415

    await run_discovery()

    from flow_sdk.builtin.wizard import Wizard  # noqa: PLC0415
    from flow_sdk.server.builtin_triggers import LLM_SETUP_WIZARD  # noqa: PLC0415

    wizard = await Wizard.by_name(LLM_SETUP_WIZARD)
    wizard_result = None
    if wizard is not None:
        result = await wizard.run(check_only=True)
        wizard_result = result.model_dump(mode="json")
    return {"removed": removed, "absent": absent, "kept": kept, "failed": failed, "wizard": wizard_result}


# ---------------------------------------------------------------------------
# File system setup (migrated from desktop_loader.py:init_desktop_entities)
# ---------------------------------------------------------------------------


def setup_desktop_filesystem() -> None:
    """Create desktop filesystem structure.

    Workspace directory tree at ~/Flowpad workspace/:
      - .claude/skills/         (skills folder)

    Per-instance logs under instance_settings.logs_dir:
      - server/, monitor/, main_desktop/

    Per-instance UI preferences:
      - <instance_dir>/preferences.json  (defaults written if missing;
        legacy ~/Flowpad workspace/.flow/settings.json migrated on first run)
    """
    from flow_sdk.config import agent_workspace_root  # noqa: PLC0415

    workspace_path = agent_workspace_root()

    # Create skills folder structure if it doesn't exist
    skills_path = workspace_path / ".claude" / "skills"
    try:
        skills_path.mkdir(parents=True, exist_ok=True)
        logging.info(f"Skills folder ensured at: {skills_path}")
    except Exception as e:
        logging.warning(f"Failed to create skills folder: {e}")

    # Create logs folder structure under the per-instance logs dir.
    from flow_sdk.instance_settings import get_instance_settings

    logs_base = get_instance_settings().logs_dir
    for subdir in ("server", "monitor", "main_desktop"):
        try:
            (logs_base / subdir).mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logging.warning(f"Failed to create logs subdirectory {subdir}: {e}")
    logging.info(f"Logs folder ensured at: {logs_base}")

    # Per-instance UI preferences. Defaults must stay in sync with the
    # PREF_REGISTRY in ts_sdk/src/preferences/prefRegistry.ts. Keys are the dotted
    # tag ids `preferences.<category>.<name>`; the frontend store migrates any
    # legacy flat-keyed preferences.json on load.
    # Legacy location: <workspace>/.flow/settings.json — migrated below.
    prefs_path = _preferences_path()
    legacy_settings_path = workspace_path / ".flow" / "settings.json"

    # Single source of truth for the default-stub shape, keyed by dotted PrefKey.
    default_prefs = {
        "preferences.general.show_system_skills": True,
        "preferences.general.default_terminal": "builtin_xterm",
        "preferences.general.it_sessions": False,
        "preferences.terminal.buffer_sync_updates": False,
        "preferences.notifications.sound_enabled": False,
        "preferences.notifications.sound_key": "supershort-ping",
        PREF_SHARE_MESSAGE_STATUS: DEFAULT_SHARE_MESSAGE_STATUS,
        PREF_SMART_NAVIGATION_LOG: DEFAULT_SMART_NAVIGATION_LOG,
        "preferences.advanced.scrollback_lines": 10000,
        "preferences.advanced.experimental_flags": {},
        # Disk I/O engine: "python" | "rust" (the vendored flowpad-diskio-scan binary;
        # falls back to python when unavailable). Read per scan — no restart needed.
        "preferences.advanced.diskio_backend": "python",
        # Per-folder indexing consent (macOS-TCC / cross-OS special folders).
        # "ask" (default) → surface an in-app consent request before walking;
        # "skip" → never walk; "allow" → walk (one expected OS prompt); "denied"
        # → OS refused post-allow, don't re-ask. See special_folders.py.
        "preferences.indexing.folders.documents": "ask",
        "preferences.indexing.folders.desktop": "ask",
        "preferences.indexing.folders.downloads": "ask",
        # Auto-index a project on selection. Constants come from auto_index.py so
        # this stub and the backend read sites cannot disagree. NOTE this dict is
        # only written for a MISSING or stub preferences.json — existing installs
        # never gain these keys, so read sites must always pass the same default.
        PREF_AUTO_INDEX_ENABLED: DEFAULT_AUTO_INDEX_ENABLED,
        PREF_AUTO_INDEX_TYPE: DEFAULT_AUTO_INDEX_TYPE,
        PREF_AUTO_INDEX_TRIGGER: DEFAULT_AUTO_INDEX_TRIGGER,
        PREF_AUTO_INDEX_FUNCTION: DEFAULT_AUTO_INDEX_FUNCTION,
        # Onboarding gate: true (or missing) → seed onboarding assets on start, then
        # the seeder flips it to false. Flip back on to re-seed on the next start.
        _ONBOARDING_WELCOME_KEY: _ONBOARDING_WELCOME_DEFAULT,
    }
    known_pref_keys = set(default_prefs.keys())

    # Old flat field name → dotted PrefKey. Bounds what we migrate from a legacy
    # settings.json (anything else is dropped) and re-keys it to the new shape.
    legacy_key_map = {
        "show_system_skills": "preferences.general.show_system_skills",
        "default_terminal": "preferences.general.default_terminal",
        "buffer_sync_updates": "preferences.terminal.buffer_sync_updates",
        "notification_sound_enabled": "preferences.notifications.sound_enabled",
        "notification_sound_key": "preferences.notifications.sound_key",
    }

    def _read_existing_prefs(path: Path) -> Optional[dict]:
        """Return the parsed dict, or None if file is missing/malformed/non-object."""
        if not path.exists():
            return None
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def _migrated_from_legacy() -> Optional[dict]:
        """Parse legacy settings.json and project onto the new preferences shape.

        Returns the merged dict or None when legacy is missing/malformed —
        callers fall back to defaults rather than copy garbage.
        """
        if not legacy_settings_path.exists():
            return None
        legacy = _read_existing_prefs(legacy_settings_path)
        if legacy is None:
            logging.warning(
                f"Legacy settings at {legacy_settings_path} is not valid JSON or not a dict; falling back to defaults"
            )
            return None
        # Legacy settings.json uses old flat field names — re-key to dotted PrefKeys.
        migrated_pairs = {legacy_key_map[k]: v for k, v in legacy.items() if k in legacy_key_map}
        return {**default_prefs, **migrated_pairs}

    try:
        prefs_path.parent.mkdir(parents=True, exist_ok=True)

        existing = _read_existing_prefs(prefs_path)
        # Treat a previously-written default stub as "no user edits yet" so the
        # legacy migration still runs if it became available after a stub was
        # written by an earlier bootstrap.
        existing_is_stub = existing == default_prefs

        if existing is None or existing_is_stub:
            migrated = _migrated_from_legacy()
            payload = migrated if migrated is not None else default_prefs
            prefs_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            if migrated is not None:
                logging.info(
                    f"Migrated preferences {legacy_settings_path} → {prefs_path} "
                    f"(filtered to {len(known_pref_keys)} known keys)"
                )
            elif existing is None:
                logging.info(f"Preferences file created at: {prefs_path}")
            else:
                logging.info(f"Preferences file refreshed (was default stub): {prefs_path}")
        else:
            logging.info(f"Preferences file already exists at: {prefs_path}")
    except Exception as e:
        logging.warning(f"Failed to create preferences file: {e}")


# ---------------------------------------------------------------------------
# Desktop rendering prerequisites
# ---------------------------------------------------------------------------


def get_desktop_bootstrap_info() -> LmInfo:
    """Cheap paths and stored identity needed before the first render."""
    from flow_sdk.cloud_client import ApiConfig
    from flow_sdk.cloud_client.auth_state import login_block
    from flow_sdk.cloud_client.ws_client import hub_ws_manager

    cloud_config = ApiConfig.from_env()
    return LmInfo(
        login=login_block(),
        # Same builder as /cloud/status, and an in-memory read. Without it the
        # client seeded no connection slot, so a fresh load painted a signed-in
        # hub account "Not connected" until a websocket push happened to arrive.
        connection=hub_ws_manager.connection_payload(),
        cloud_url=cloud_config.api_base_url,
        cloud_app_url=cloud_config.app_base_url,
        paths=build_app_paths(),
        home=get_vfs_home_path(),
        workspace="Flowpad workspace",
        skills=".claude/skills",
        logs=".flow/logs",
    )


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------


def entity_to_dict(entity) -> dict:
    """Convert entity to dict for JSON response.

    ``name`` keeps its historic fallback to ``title`` so display sites that read
    only ``name`` still get a label. But ``title`` is ALSO sent on its own:
    collapsing the two made a real title unreachable, which is why the user menu
    could never show one under the name. Both are base-``Entity`` fields, so
    every type carries them; ``email`` is likewise absent on most and simply
    serializes as null there.
    """
    return {
        "id": entity.id,
        "type": entity.type,
        "uname": entity.uname,
        "name": getattr(entity, "name", None) or getattr(entity, "title", None),
        "title": getattr(entity, "title", None),
        "email": getattr(entity, "email", None),
        "visitor_roles": entity.visitor_roles,
    }


def workspace_to_dict(workspace) -> dict:
    """``entity_to_dict`` plus the fields the client places and filters projects by:
    the folder (``root_path``, and ``root`` in the VFS-relative form of
    ``paths.workspace``) and whether this is the default workspace."""
    return {
        **entity_to_dict(workspace),
        "root_path": workspace.root_path,
        "root": workspace.root,
        "is_default": workspace.is_default,
    }


def project_to_dict(project) -> dict:
    """``entity_to_dict`` plus the project fields the client boots ON.

    The generic dict above is the identity projection every entity shares, so a
    project-only field must not be added to it. But a Project handed out at
    bootstrap is not just a label to display: `initSdk` makes it CURRENT before
    any route runs, and the app then reads properties off it.

    ``locale`` is one of those, and its absence was a real bug: a provisioned
    sandbox adopts `default_project` on its very first load, so the app saw a
    project with no language and correctly opened in English — while the row in
    the database said Hebrew. It only came right on a refresh, when the full
    entity was fetched. "Correctly, from what it could see" is exactly how a
    missing field fails: silently, and looking like a timing bug.

    ``hidden`` is another: a sandbox adopts `default_project` before any route
    runs, so a project that must never become CURRENT has to say so here —
    without it, the compact dict looks like an ordinary project and the app
    opens in it.

    ``fs_storage_mount_path`` is the third: the SDK caches this dict as the
    expanded project, so a "start a session in this project" that resolves the
    workdir off the cached row got nothing until some later list/activate call
    happened to overwrite it — a launch clicked in that window silently did
    nothing (no request, no error).

    Hence the base is the FULL API serialization (``model_dump(mode="json")`` is
    what the GET route returns), not a hand-picked list: ``context_roots`` was the
    fourth field found missing this way — the home's agent tiles are gated on it
    and stayed hidden until an unrelated refetch replaced the cached row.
    """
    return {
        **project.model_dump(mode="json"),
        **entity_to_dict(project),
        "locale": getattr(project, "locale", None),
        "hidden": bool(getattr(project, "hidden", False)),
        "fs_storage_mount_path": getattr(project, "fs_storage_mount_path", None),
    }


# ---------------------------------------------------------------------------
# Bootstrap endpoint
# ---------------------------------------------------------------------------

# Serializes concurrent bootstrap calls: only one runs at a time; others wait
# and return the cached result. TTL of 30s allows a fresh bootstrap if the
# server has been running a while (e.g. after a plugin install).
_bootstrap_lock = asyncio.Lock()
# Holds SERVER-owned fields only. Per-caller fields (today: `runtime`, which
# depends on the request's `electron` flag) are left unset here and stamped on
# the way out by `_with_runtime` — a new per-caller field belongs there, not in
# the payload builder below.
_bootstrap_cache: BootstrapInfo | None = None
_bootstrap_cache_ts: float = 0.0
_BOOTSTRAP_CACHE_TTL = 30.0  # seconds

# Set once the first full bootstrap has been built+served. Heavy, low-priority
# background backfills (notably the transcript catch-up walk, which re-parses
# the entire ~/.claude history on a fresh instance) await this so they don't
# steal CPU/GIL from the critical cold-start bootstrap request. The desktop
# app and instance launcher both call bootstrap immediately at startup, so this
# fires within a few hundred ms; the deferral only reorders background work.
first_bootstrap_served: asyncio.Event = asyncio.Event()

#: Set once the system-content index has landed and the wizard triggers are
#: reconciled — i.e. once a tag emitted NOW would find its subscribers armed.
#: `app.ready` waits for the same thing (`_app_ready_signal`); `app.tab.ready`
#: waits on this event directly, because it is emitted per TAB, long after that
#: coroutine has finished. The bus has no durability: an unarmed subscriber at
#: emit time never hears the event at all.
system_content_ready: asyncio.Event = asyncio.Event()


def invalidate_bootstrap_cache(*, reset_local_entities: bool = False) -> None:
    """Refresh responses; only a database replacement resets lifecycle identity."""
    global _bootstrap_cache, _bootstrap_cache_ts, _local_entities
    global _info_cache, _info_cache_ts, _info_task, _secret_recovery_task
    _bootstrap_cache = None
    _bootstrap_cache_ts = 0.0
    _info_cache = None
    _info_cache_ts = 0.0
    if _info_task is not None and not _info_task.done():
        _info_task.cancel()
    _info_task = None
    if reset_local_entities:
        _local_entities = None
        if _secret_recovery_task is not None and not _secret_recovery_task.done():
            _secret_recovery_task.cancel()
        _secret_recovery_task = None
        first_bootstrap_served.clear()
        from flow_sdk.server.middleware import request_transaction_middleware

        request_transaction_middleware._LOCAL_USER_CACHE = None


async def _with_runtime(info: BootstrapInfo, electron: bool) -> ApiSuccessResponse[BootstrapInfo]:
    """Stamp the per-request fields onto a (possibly cached) payload.

    ``runtime`` belongs to the CALLER rather than to the server: the same
    instance answers ``desktop`` to the Electron shell and ``browser`` to a
    localhost tab, concurrently. Baking it into ``_bootstrap_cache`` would serve
    whichever client happened to miss the cache first to everyone else for the
    next 30 seconds.

    ``default_project`` is per-caller for a different reason: a provisioned box
    carries a one-shot instruction to open the project the hub just set up, and
    it must reach exactly one bootstrap. Through the cached payload it would
    either be served repeatedly for 30s or skipped entirely. (A shared box's
    second reader gets their own turn because the hub re-arms the instruction
    before handing them the machine — not because anything here counts people.)

    Once that instruction is spent, ``default_project`` is the project the
    machine was last used in (``_last_active_project``). It has to be stamped
    here too, and for the same cache reason: baked into the payload builder, one
    caller's project would be handed to everyone who bootstrapped within the
    next 30 seconds.

    ``model_copy`` leaves the cached object untouched — mutating ``info`` in
    place would write through to the cache, which is the same bug wearing a
    different hat.
    """
    from flow_sdk.instance_settings.runtime import resolve_runtime  # noqa: PLC0415
    from flow_sdk.instance_settings.sentry_info import get_sentry_info  # noqa: PLC0415

    runtime = resolve_runtime(electron=electron)
    # ``sentry_info`` is stamped here rather than built into the cached payload so a value the hub
    # just pushed (or one that just went stale) is never served from the 30s cache. Only a
    # SANDBOX reports; a desktop, a local browser and an agent box always get an explicit null --
    # set explicitly so ``response_model_exclude_unset`` still sends the key.
    update: dict = {
        "runtime": runtime,
        "sentry_info": get_sentry_info() if runtime.kind == RuntimeKind.SANDBOX else None,
    }
    # Two sources, in priority order, and the order is the whole point: a box the
    # hub has just set up opens on the project it was BUILT for, and every load
    # after that opens where the user actually left off. Both are per-caller for
    # the same reason as ``runtime`` — through the 30s cache the first would be
    # served repeatedly or skipped, and the second would pin one caller's project
    # onto everyone else who bootstrapped in the same half-minute.
    opening_project = await _take_opening_project() or await _last_active_project()
    if opening_project is not None:
        update["default_project"] = opening_project
    return ApiSuccessResponse[BootstrapInfo](status=ApiResponseStatus.SUCCESS, data=info.model_copy(update=update))


async def _take_opening_project() -> Optional[dict]:
    """The one-shot "open this project" instruction, resolved to an entity dict.

    A pending id that no longer resolves (project deleted between provisioning
    and first load) is dropped rather than raised: it has already been consumed,
    and failing bootstrap over it would make the box unusable instead of merely
    landing on the ordinary default.
    """
    from flow_sdk.server.state import take_pending_default_project  # noqa: PLC0415

    project_id = take_pending_default_project()
    if not project_id:
        return None
    try:
        project = await Project.get_by_id(project_id)
    except Exception as e:  # noqa: BLE001
        logging.warning(f"[bootstrap] pending default project {project_id} could not be loaded: {e}")
        return None
    if project is None:
        logging.warning(f"[bootstrap] pending default project {project_id} no longer exists")
        return None
    return project_to_dict(project)


async def _last_active_project() -> Optional[dict]:
    """The project this machine was last used in, resolved to an entity dict.

    THE RETURNING USER, which nothing else covered. The one-shot instruction
    above is spent by the first load it reaches, and `initSdk` only remembers a
    project in the browser's localStorage — per-origin, per-profile. So someone
    coming back to a box days later, in a browser that has never seen it, had no
    source at all and fell through to the `@local` starter project. That is the
    ordinary way a shared sandbox is opened: a link from the hub, often on a
    different machine from the one that opened it last.

    `last_active_at` is the answer and it was already being recorded — stamped
    server-side by the `activate` action on every project switch, which is the
    single choke point every "user is now in this project" path funnels through.
    The boot path simply never read it. Nothing new is stored here.

    Deliberately NOT `get_cached_projects()`, the cached sibling used by the
    scope resolver: that cache is invalidated when a project is CREATED, not
    when one is activated, so it can hand back an entity carrying a stale
    `last_active_at` — and a stale recency stamp is precisely the value this
    decision turns on. Bootstrap runs at app start rather than per request, so
    it can afford the fresh read.
    """
    try:
        project = await Project.get_last_active()
        return project_to_dict(project) if project is not None else None
    except Exception as e:  # noqa: BLE001
        logging.warning(f"[bootstrap] could not resolve the last active project: {e}")
        return None


_local_entities: tuple[User, Project, Workspace, ComputeNode] | None = None
_local_entities_lock = asyncio.Lock()
_info_cache: DeferredInfo | None = None
_info_cache_ts = 0.0
_info_task: asyncio.Task[DeferredInfo] | None = None
_secret_recovery_task: asyncio.Task[dict | None] | None = None


async def _ensure_local_entities() -> tuple[User, Project, Workspace, ComputeNode]:
    """Mandatory instance setup, once per server lifecycle (or factory reset)."""
    global _local_entities
    if _local_entities is not None:
        return _local_entities
    async with _local_entities_lock:
        if _local_entities is None:
            await init_db()
            await asyncio.to_thread(setup_desktop_filesystem)
            user = await get_or_create_local_user()
            project = await get_or_create_local_project(desktop_user=user)
            workspace = await get_or_create_local_workspace(desktop_user=user)
            # The user-created workspaces' roots, before anything scans for projects.
            await Workspace.load_roots()
            compute_node = await get_or_create_local_compute_node(local_project=project, desktop_user=user)
            _local_entities = user, project, workspace, compute_node
            from flow_sdk.server.middleware import request_transaction_middleware

            request_transaction_middleware._LOCAL_USER_CACHE = user
    return _local_entities


async def initialize_bootstrap() -> BootstrapInfo:
    """Prepare rendering prerequisites before the server accepts requests."""
    global _bootstrap_cache, _bootstrap_cache_ts, _local_entities
    entities = await _ensure_local_entities()
    async with _bootstrap_lock:
        if _bootstrap_cache is not None and time.monotonic() - _bootstrap_cache_ts < _BOOTSTRAP_CACHE_TTL:
            return _bootstrap_cache
        # Creation/normalization is lifecycle-only; names/locales remain live.
        refreshed = await asyncio.gather(*(type(entity).get_by_id(entity.id) for entity in entities))
        if all(entity is not None for entity in refreshed):
            _local_entities = tuple(refreshed)
        else:
            _local_entities = None
            await _ensure_local_entities()
        user, project, workspace, compute_node = _local_entities
        from flow_sdk.i18n import get_os_languages, get_supported_locales, get_translation_targets
        from flow_sdk.icons import icons as icon_registry
        from flow_sdk.instance_settings import get_instance_settings
        from flow_sdk.instance_settings.privacy_mode import get_privacy_mode

        settings = get_instance_settings()
        await icon_registry.sync_indexed()  # icon pack ASSETS of every scope, not just the shipped ones
        _bootstrap_cache = BootstrapInfo(
            info_available=True,
            types=build_all_type_payloads(),
            icon_packs=icon_registry.payload(),
            user=entity_to_dict(user),
            domain=None,
            visitor=None,
            default_project=project_to_dict(project),
            default_workspace=workspace_to_dict(workspace),
            workspaces=[workspace_to_dict(w) for w in await Workspace.all_workspaces(default=workspace)],
            default_compute_node=entity_to_dict(compute_node),
            env=EnvInfo(
                env_name="desktop",
                cloud_api_url=settings.cloud_api_url,
                version=__version__,
                instance_name=settings.instance_name,
            ),
            desktop_info=get_desktop_bootstrap_info(),
            records_root=str(settings.records_root),
            supported_locales=get_supported_locales(),
            # Off the loop: the Linux probe shells out to gsettings (cached after).
            user_languages=await asyncio.to_thread(get_os_languages),
            translation_targets=get_translation_targets(),
            supported_pages=_resolve_supported_pages(),
            privacy_mode=get_privacy_mode(),
        )
        _bootstrap_cache_ts = time.monotonic()
        return _bootstrap_cache


@router.get("/api/v1/graph/bootstrap", response_model_exclude_unset=True)
async def bootstrap(electron: bool = False) -> ApiSuccessResponse[BootstrapInfo]:
    """Return rendering prerequisites; optional work is owned by ``info``."""
    cached = _bootstrap_cache
    if cached is None or time.monotonic() - _bootstrap_cache_ts >= _BOOTSTRAP_CACHE_TTL:
        cached = await initialize_bootstrap()
    return await _with_runtime(cached, electron)


async def _recover_secrets() -> dict | None:
    from flow_sdk.cli.auth.secrets import clear_app_secret_metadata, recover_orphaned_sodot

    try:
        notice = await asyncio.to_thread(recover_orphaned_sodot)
    except Exception as e:
        logging.warning("[info] sodot recovery probe failed (non-fatal): %s", e)
        return None
    if notice is not None:
        try:
            await clear_app_secret_metadata()
        except Exception as e:
            logging.warning("[info] Failed to clear app-secret metadata (non-fatal): %s", e)
    return notice


async def ensure_secret_recovery() -> dict | None:
    """Share recovery across optional startup tasks and the later info request."""
    global _secret_recovery_task
    if _secret_recovery_task is None:
        _secret_recovery_task = asyncio.create_task(_recover_secrets(), name="secret-recovery")
    return await asyncio.shield(_secret_recovery_task)


async def _optional_info(label: str, operation):
    try:
        return await operation
    except Exception as e:
        logging.warning("[info] %s failed (non-fatal): %s", label, e)
        return None


async def _desktop_status() -> DeferredDesktopInfo:
    installed, cloud_available = await asyncio.gather(
        _optional_info("installed agents", asyncio.to_thread(get_installed_agents)),
        _optional_info("cloud validation", is_cloud_login_available()),
    )
    fields = {"llm_providers": detect_available_llm_providers()}
    if installed is not None:
        fields["installed_agents"] = installed
    if cloud_available is not None:
        fields["cloud_login_available"] = cloud_available
    return DeferredDesktopInfo(**fields)


async def _sandbox_status(user: User, project: Project) -> tuple[bool, ComputeNode | None]:
    available = await asyncio.to_thread(is_sandbox_available)
    node = await get_or_create_sandbox_compute_node(local_project=project, desktop_user=user) if available else None
    return available, node


async def _sniffer_status(user: User) -> tuple[Entity | None, bool]:
    from flow_sdk.app.actions.hooks_sniffer import (
        _create_or_update_sniffer_hook,
        _get_sniffer_hook,
        sniffer_installed,
    )
    from flow_sdk.builtin.agent_hook import HookScope
    from flow_sdk.builtin.claude_settings_sync import purge_sniffer_entries_from_settings
    from flow_sdk.instance_settings import get_instance_settings

    hook = await _get_sniffer_hook()
    active = bool(hook and hook.enabled)
    installed = await asyncio.to_thread(sniffer_installed)
    if get_instance_settings().sniffer_enabled and not active:
        hook = await _create_or_update_sniffer_hook(user)
        await hook.apply()
        installed = await asyncio.to_thread(sniffer_installed)
    elif not active and installed:
        await asyncio.to_thread(purge_sniffer_entries_from_settings, HookScope.USER)
        installed = False
    return hook, installed


async def _build_info() -> DeferredInfo:
    global _info_cache, _info_cache_ts
    user, project, _, _ = await _ensure_local_entities()
    from flow_sdk.core.capabilities.summary import compute_capabilities_summary
    from flow_sdk.stream_inbox import recompute_unread
    from flow_sdk.system_tools import get_scan_info

    notice, desktop, scan, capabilities, sandbox, sniffer, _ = await asyncio.gather(
        _optional_info("secret recovery", ensure_secret_recovery()),
        _optional_info("desktop status", _desktop_status()),
        _optional_info("index status", get_scan_info()),
        _optional_info("capability summary", compute_capabilities_summary(wait_for_discovery=False)),
        _optional_info("sandbox", _sandbox_status(user, project)),
        _optional_info("sniffer", _sniffer_status(user)),
        _optional_info("stream inbox repair", recompute_unread("info", user.typeid)),
    )
    fields = dict(
        desktop_info=desktop,
        scan_info=scan,
        capabilities_summary=capabilities.model_dump(mode="json") if capabilities is not None else None,
        notice=notice,
    )
    if sandbox is not None:
        available, node = sandbox
        fields.update(sandbox_available=available, sandbox_compute_node=entity_to_dict(node) if node else None)
    if sniffer is not None:
        hook, installed = sniffer
        fields.update(sniffer_hook=entity_to_dict(hook) if hook else None, sniffer_installed=installed)
    result = DeferredInfo(**fields)
    _info_cache = result
    _info_cache_ts = time.monotonic()
    return result


@router.get("/api/v1/graph/info", response_model_exclude_unset=True)
async def info() -> ApiSuccessResponse[DeferredInfo]:
    """Optional status, independently cached and shared by concurrent callers."""
    global _info_task
    if _info_cache is not None and time.monotonic() - _info_cache_ts < _BOOTSTRAP_CACHE_TTL:
        return ApiSuccessResponse[DeferredInfo](status=ApiResponseStatus.SUCCESS, data=_info_cache)
    # Task creation has no await: concurrent callers share this single computation.
    # Shield it so closing one browser cannot cancel another caller's request.
    if _info_task is None or _info_task.done():
        _info_task = asyncio.create_task(_build_info(), name="runtime-info")
        _info_task.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)
    return ApiSuccessResponse[DeferredInfo](status=ApiResponseStatus.SUCCESS, data=await asyncio.shield(_info_task))
