"""The one composer of a worker's system prompt — ordered layers, most general first.

Every turn path (headless driver, inline print-mode, PTY launch) reaches the
worker's system prompt through :func:`compose_layers` + :func:`render`, called
from ``ProcessAssets._prepare_system_instruction_assets``. Nothing else may add
standing text: a new standing instruction is a new :class:`LayerKey`, not a
side channel in a driver. See ``docs/agent/system-prompt-layers.md``.

Order (each layer present only when its scope applies and it has text):

==================  ===============================================================
``COMMON``          ``instructions/common.md`` — every process, SDK/CLI/backend/app
``COMMON_UI``       ``instructions/common_ui.md`` — ``launch_surface == "app"`` only
``INSTRUCTIONS``    ``context_data.instructions`` — agent ``system_prompt`` / caller
``IO``              ``context_data.io_instructions`` — typed run I/O
``ALWAYS_USE_SKILLS`` the project's ``always_use_skills`` directive
``COS_TASKS``       a Chief of Staff's open tasks, rebuilt every turn
``AGENTS``          persona / embedded agents (vibe.md, standard.md, wizards…)
``AUTO_OPEN``       what a vibe session's ``auto_open`` already showed
``LANGUAGE``        the project's ``# Language`` directive (non-English locale)
``BROWSER``         the session's browser: its name and id, the rules for it, what drives it
``CREDENTIALS``     the project's credentials, by name
``SECRET_MANAGER``  the active vault's manager: how that vault behaves
``SUBJECT``         the file an app chat was opened about (``target_typeid_str``)
==================  ===============================================================
"""
from __future__ import annotations

import asyncio
import logging
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from flow_sdk.assets.document import read_document
from flow_sdk.config import flowpad_assistant_project_root
from flow_sdk.schema.data_spec.spec import DataSpec

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.browser_choice import BrowserLaunch

logger = logging.getLogger(__name__)

#: ``context_data[LAUNCH_SURFACE_KEY] == LAUNCH_SURFACE_APP`` marks a process the Flowpad app
#: launched. The UI stamps it through one TS seam (``ts_sdk/src/process/launch-surface.ts``);
#: SDK, CLI and backend launches never set it.
LAUNCH_SURFACE_KEY = "launch_surface"
LAUNCH_SURFACE_APP = "app"

#: Where the shipped layers live — inside the system project, so the wheel's
#: ``system_projects/**/*`` package-data glob ships them.
SHIPPED_INSTRUCTIONS_DIR = flowpad_assistant_project_root() / "instructions"


class LayerKey(StrEnum):
    COMMON = "common"
    COMMON_UI = "common_ui"
    INSTRUCTIONS = "instructions"
    IO = "io"
    ALWAYS_USE_SKILLS = "always_use_skills"
    COS_TASKS = "cos_tasks"
    AGENTS = "agents"
    AUTO_OPEN = "auto_open"
    LANGUAGE = "language"
    BROWSER = "browser"
    CREDENTIALS = "credentials"
    SECRET_MANAGER = "secret_manager"
    SUBJECT = "subject"


class PromptLayer(DataSpec):
    key: LayerKey
    text: str


_shipped_cache: dict[Path, tuple[float, str]] = {}


def shipped_layer(name: str, root: Path | None = None) -> str:
    """``<root>/<name>.md``'s body (frontmatter and capsules stripped); ``""`` when missing or empty.

    Cached by mtime: this resolves on every headless turn.
    """
    path = (root or SHIPPED_INSTRUCTIONS_DIR) / f"{name}.md"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return ""
    cached = _shipped_cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        text = read_document(path).body.strip()
    except OSError:
        logger.warning("system prompt: cannot read %s", path, exc_info=True)
        return ""
    _shipped_cache[path] = (mtime, text)
    return text


def is_app_launch(context_data: dict | None) -> bool:
    return (context_data or {}).get(LAUNCH_SURFACE_KEY) == LAUNCH_SURFACE_APP


def launch_surface_fields(value: object) -> dict:
    """``{"launch_surface": "app"}`` for an app launch, else ``{}`` — to merge into ``context_data``.

    The one place a request's ``launch_surface`` becomes process state; any value
    but ``"app"`` is dropped, so a request can never invent another surface.
    """
    return {LAUNCH_SURFACE_KEY: LAUNCH_SURFACE_APP} if value == LAUNCH_SURFACE_APP else {}


async def _language_layer(process: "AgenticProcess") -> str:
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
        resolve_worker_language,
    )
    from flow_sdk.i18n.supported_locales import language_prompt_block  # noqa: PLC0415

    name = await resolve_worker_language(process)
    return language_prompt_block(name) if name else ""


async def compose_layers(
    process: "AgenticProcess", agents: dict | None = None, *, browser: "BrowserLaunch | None" = None,
) -> list[PromptLayer]:
    """The process's system-prompt layers, in order, empty ones dropped.

    ``agents`` is the embedded-agents JSON (name → spec) the ``AGENTS`` and
    ``AUTO_OPEN`` layers render from; without it they are empty. ``browser`` is the
    launch's browser (``browser_choice``); without it there is no ``BROWSER`` layer.
    """
    from flow_sdk.builtin.agent_auto_open import auto_open_prompt_block  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process.process_assets import (  # noqa: PLC0415
        VIBE_PERSONA_NAME,
        ProcessAssets,
    )

    data = process.context_data or {}
    agents = agents or {}
    chief = bool(data.get("chief_of_staff"))

    cos_tasks = ""
    if chief:
        from flow_sdk.tasks.cos import open_tasks_block  # noqa: PLC0415

        cos_tasks = await open_tasks_block(process)

    # A Chief of Staff's native roster is its staff, described in CoS.md and spawned with
    # the Agent tool — never the "execute it yourself" catalogue embedded agents get.
    agents_block = "" if chief else ProcessAssets._render_agents_instruction_block(agents, process.process_persona_path)
    auto_open = auto_open_prompt_block(data) if VIBE_PERSONA_NAME in agents else ""

    instructions = str(data.get("instructions") or "")
    if instructions and data.get("launched_by_agent") and (process.cli_config or {}).get("ignore_user_instructions"):
        instructions = (
            "# Your role and reply rules\n"
            "You are answering on behalf of the agent's owner. Follow these instructions for every incoming "
            "message, including greetings. They take precedence over general assistant style and reply defaults.\n\n"
            + instructions
        )
    # Resolve the process's project once before fanning out so _credentials_layer
    # and _secret_manager_layer share the lookup (including negative hits when the
    # process has no project).
    await _process_project_cached(process)
    language_text, credentials_text, secret_manager_text = await asyncio.gather(
        _language_layer(process),
        _credentials_layer(process),
        _secret_manager_layer(process),
    )
    candidates = (
        (LayerKey.COMMON, shipped_layer("common")),
        (LayerKey.COMMON_UI, shipped_layer("common_ui") if is_app_launch(data) else ""),
        (LayerKey.INSTRUCTIONS, instructions),
        (LayerKey.IO, str(data.get("io_instructions") or "")),
        (LayerKey.ALWAYS_USE_SKILLS, process._resolve_always_use_skills_block()),
        (LayerKey.COS_TASKS, cos_tasks),
        (LayerKey.AGENTS, agents_block),
        (LayerKey.AUTO_OPEN, auto_open),
        (LayerKey.LANGUAGE, language_text),
        (LayerKey.BROWSER, browser_layer(browser) if browser is not None else ""),
        (LayerKey.CREDENTIALS, credentials_text),
        (LayerKey.SECRET_MANAGER, secret_manager_text),
        (LayerKey.SUBJECT, subject_layer(process.target_typeid_str) if is_app_launch(data) else ""),
    )
    stripped = ((key, text.strip()) for key, text in candidates)
    return [PromptLayer(key=key, text=text) for key, text in stripped if text]


#: Why a session has the browser it has, by who decided (``BrowserLaunch.source``).
_BROWSER_WHY = {
    "user": "the user chose it for this session",
    "launch": "this launch names it",
    "selected": "the browser selected on this computer",
}
#: Why a session has none (``BrowserLaunch.reason``), and the one thing to hand the user.
_NO_BROWSER = {
    "nothing_selected": (
        "none is selected on this computer",
        "`! flow browser setup` opens the browser they used last so they can name it; naming it selects it.",
    ),
    "not_on_this_computer": (
        "`{asked}` is not a browser on this computer",
        "ask which browser to use (`flow browser list` is this computer's list).",
    ),
    "setup_required": (
        "{name} (`{asked}`) is not set up yet",
        "`! flow browser setup {asked}` opens it so they can finish setting it up.",
    ),
    "worker_cannot_use": (
        "{name} (`{asked}`) cannot be used by this session's worker ({worker})",
        "ask which browser to use (`flow browser list` is this computer's list).",
    ),
}


def browser_layer(launch: "BrowserLaunch") -> str:
    """The ``BROWSER`` layer: the session's browser by name and id, the rules for it, then its
    driver's own lines — or, with no browser, why and the one thing to hand the user."""
    from flow_sdk.core import browser_drivers  # noqa: PLC0415
    from flow_sdk.utils.templates import fill  # noqa: PLC0415

    if not launch.browser:
        why, way = _NO_BROWSER.get(launch.reason, _NO_BROWSER["nothing_selected"])
        values = {"asked": launch.asked, "name": launch.name or launch.asked, "worker": launch.worker}
        return fill(shipped_layer("browser_none"), {"why": fill(why, values), "way": fill(way, values)})
    rules = fill(shipped_layer("browser"), {"name": launch.name or launch.browser, "id": launch.browser,
                                             "why": _BROWSER_WHY.get(launch.source, _BROWSER_WHY["selected"])})
    return "\n\n".join(part for part in (rules, browser_drivers.instructions_for(launch.kind)) if part)


def subject_layer(target: str | None) -> str:
    """Name the file a chat is about ("Chat about this file"), so "this doc" resolves —
    whether or not the file has an entity row (most project files have none)."""
    from flow_sdk.api.api_types.vfs_path import VFSPath  # noqa: PLC0415
    from flow_sdk.builtin.agent_auto_open import LOCAL_COMPUTE_NODE  # noqa: PLC0415

    vfs = VFSPath(target) if target else None
    if not vfs or vfs.typeid != LOCAL_COMPUTE_NODE:
        return ""
    return (
        f"# The file this chat is about\n\nThe user opened this chat from the file `/{vfs.entity_subpath.lstrip('/')}`. "
        '"This doc", "this file" or "the page" means that file unless they say otherwise.'
    )


async def _process_project_cached(process: "AgenticProcess"):
    """Reuse the project ``get_project()`` just fetched when it still matches ``process.project_id``."""
    from flow_sdk.request_context.foreground import get_scoped_read_cache  # noqa: PLC0415

    project_id = getattr(process, "project_id", None)
    cached = getattr(process, "__dict__", {}).get("_project_entity")
    if cached is not None and getattr(cached, "id", None) == project_id:
        return cached
    _cache = get_scoped_read_cache()
    _cache_key = ("_process_project", str(getattr(process, "id", "") or ""), str(project_id or ""))
    if _cache is not None and _cache_key in _cache:
        return _cache[_cache_key]
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import _process_project  # noqa: PLC0415

    resolved = await _process_project(process)
    if _cache is not None:
        _cache[_cache_key] = resolved
    return resolved


async def _credentials_layer(process: "AgenticProcess") -> str:
    """The project's credentials by name (``flow credentials list``) — the values are in the worker's env."""
    from flow_sdk.builtin.credential_listing import listing, prompt_block  # noqa: PLC0415
    from flow_sdk.builtin.credential_resolver import credentials_in_scope  # noqa: PLC0415
    from flow_sdk.builtin.credential_status import credentials_status  # noqa: PLC0415

    project = await _process_project_cached(process)
    if project is None:
        return ""
    try:
        pairs = await credentials_in_scope(project)
        # ``listing(..., scope="project")`` emits only project-scoped credentials.
        # Skip vault/git/deployment probing when the project declares none.
        if not any(scope.scope == "project" for _, scope in pairs):
            return ""
        status = await credentials_status(
            project, str(getattr(process, "deployment_id", "") or ""), sign_ins=False, pairs=pairs
        )
    except Exception:
        logger.exception("AgenticProcess %s: could not list the project's credentials", process.id)
        return ""
    return prompt_block(listing(status.model_dump(mode="json"), scope="project")) or ""


async def _secret_manager_layer(process: "AgenticProcess") -> str:
    """The active vault's manager, speaking for itself (its ``instructions.md``, the vault's config filled
    in). Names and places only: composing a prompt never runs a manager, so it never raises an unlock."""
    from flow_sdk.secrets import managers  # noqa: PLC0415
    from flow_sdk.secrets.active import active_vault_of  # noqa: PLC0415

    try:
        active = await active_vault_of(await _process_project_cached(process))
        return managers.instructions_for(active.vault, name=active.name) if active is not None else ""
    except Exception:  # noqa: BLE001 — a vault that cannot be described is no layer, never a failed launch
        logger.exception("AgenticProcess %s: could not describe the active secret vault", process.id)
        return ""


def render(layers: list[PromptLayer]) -> str:
    return "\n\n".join(layer.text for layer in layers)
