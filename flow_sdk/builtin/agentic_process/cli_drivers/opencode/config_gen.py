"""The generated per-process ``opencode.json``.

OpenCode has no ``--add-dir``, so this file is how a process's generated
instruction assets and materialized skills reach the worker — AND how the extra
roots every other vendor gets as ``--add-dir`` (the Flowpad Assistant mount, a
project's context folders, ``additional_dirs``) get there. It is written into
the process shadow dir (machine-generated launch config, not user-visible
content) and pointed at with ``OPENCODE_CONFIG``, which opencode merges between
the global and project configs.

Deliberately minimal: opencode resolves OpenRouter from a bare
``OPENROUTER_API_KEY`` in the spawn environment, so **no credential ever goes in
this file**. It also rejects unknown top-level keys with ``ConfigInvalidError``,
so only documented keys appear here.

The one exception is ``provider``, and only to move a base URL: routing opencode
through the hub's ``LLMEndpoint`` cannot be done with environment variables --
its OpenRouter provider is built in and honours no base-URL variable (verified
against 1.18.25: ``OPENROUTER_BASE_URL`` is ignored and the CLI still calls
openrouter.ai). The key still rides the environment; only the endpoint moves.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from pathlib import Path

from flow_sdk.assets.worker_inventory.opencode import SKILLS_SUBDIR as SKILLS_SUBDIR
from flow_sdk.assets.worker_inventory.opencode import add_dir_contributions

logger = logging.getLogger(__name__)

CONFIG_SCHEMA_URL = "https://opencode.ai/config.json"
CONFIG_FILENAME = "opencode.json"

def opencode_config_path_for_process(process_id: str) -> Path:
    """Where this process's generated config lives."""
    from flow_sdk.fs_store.record_paths import shadow_dir_for

    directory = shadow_dir_for("agentic_process", process_id) / "opencode"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / CONFIG_FILENAME


def build_config(
    *,
    instruction_files: list[str] | None = None,
    skill_paths: list[str] | None = None,
    plugin_files: list[str] | None = None,
    mcp: dict | None = None,
    provider: dict | None = None,
    bound_model: str | None = None,
) -> dict:
    """The config body — pure, so it can be asserted on without touching disk."""
    config: dict = {"$schema": CONFIG_SCHEMA_URL}
    instructions = [str(p) for p in (instruction_files or []) if p]
    if instructions:
        config["instructions"] = instructions
    paths = [str(p) for p in (skill_paths or []) if p]
    if paths:
        config["skills"] = {"paths": paths}
    # ``plugin`` entries must be URLs, not bare paths: opencode resolves a bare
    # string as an npm module specifier and fails to load it.
    plugins = [Path(p).as_uri() for p in (plugin_files or []) if p]
    if plugins:
        config["plugin"] = plugins
    # The process's attached MCP servers. opencode's own shape (``type``
    # local/remote, ``command`` as an ARRAY, ``environment``) is built by
    # ``mcp_projection.to_opencode_mcp`` — never the ``mcpServers`` shape the
    # other vendors take.
    if mcp:
        config["mcp"] = dict(mcp)
    # Base-URL redirect only (see the module docstring). Never a credential.
    if provider:
        config["provider"] = dict(provider)
    if bound_model:
        # --model selects the main turn, not the automatic title request. Without this,
        # OpenCode chooses a catalog default (currently Gemini Flash) on the same budget.
        config["small_model"] = bound_model
        config["agent"] = {"title": {"model": bound_model}}
        # A redirected provider serves whatever the endpoint allows, but OpenCode only accepts a
        # model its catalog lists -- and a machine with no cached catalog does not list a new one
        # ("Model not found"). Declaring the bound model makes it valid everywhere.
        name, _, model_id = bound_model.partition("/")
        if model_id and name in config.get("provider", {}):
            redirected = config["provider"][name] = dict(config["provider"][name])
            redirected["models"] = {model_id: {}, **redirected.get("models", {})}
    return config




def write_process_config(
    process_id: str,
    *,
    instruction_files: list[str] | None = None,
    skill_paths: list[str] | None = None,
    plugin_files: list[str] | None = None,
    mcp: dict | None = None,
    provider: dict | None = None,
    bound_model: str | None = None,
) -> Path | None:
    """Write the generated config; return its path, or None when there is
    nothing to say (no instructions, no skills and no MCP — then the CLI's own
    config resolution is left completely alone)."""
    config = build_config(
        instruction_files=instruction_files,
        skill_paths=skill_paths,
        plugin_files=plugin_files,
        mcp=mcp,
        provider=provider,
        bound_model=bound_model,
    )
    if len(config) == 1:  # only the $schema key
        return None
    path = opencode_config_path_for_process(process_id)
    body = json.dumps(config, indent=2) + "\n"
    try:
        # The shared prompt path regenerates this on every turn; rewriting
        # identical bytes only churns the mtime.
        if path.is_file() and path.read_text(encoding="utf-8") == body:
            return path
        path.write_text(body, encoding="utf-8")
    except OSError:
        if bound_model:
            raise  # A bound launch must not fall back to the CLI's unrelated model defaults.
        logger.debug("opencode: failed writing generated config at %s", path, exc_info=True)
        return None
    return path


def config_for_assets_dir(
    process_id: str,
    assets_dir: "Path | str | None",
    mcp: dict | None = None,
    add_dirs: "Sequence[str | Path] | None" = None,
    provider: dict | None = None,
    bound_model: str | None = None,
) -> Path | None:
    """Generate this process's config from a FlowPad instruction-assets dir.

    The ONE generator. Both spawn paths (the driver's headless turn and the
    shared prompt path's instruction context) come through here, so the policy
    for which files get listed lives in exactly one place.

    ``instructions`` entries are read eagerly by opencode, so a listed path that
    is not there aborts the whole turn with ``BadResource: FileSystem.readFile``
    before any model call — hence the existence checks rather than blind listing.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.hook_plugin import plugin_path

    directory = Path(assets_dir) if assets_dir and str(assets_dir) else None
    # The assets dir is just another mounted root to scan — and ``add_dirs``
    # (``resolved_add_dirs``) already contains it, hence the de-dup inside.
    roots: list[str | Path] = [directory] if directory is not None else []
    roots.extend(add_dirs or [])
    instructions, skills = add_dir_contributions(roots)
    hook_plugin = plugin_path(directory) if directory is not None else None
    try:
        return write_process_config(
            process_id,
            instruction_files=instructions,
            skill_paths=skills,
            plugin_files=[str(hook_plugin)] if hook_plugin and hook_plugin.is_file() else [],
            mcp=mcp,
            provider=provider,
            bound_model=bound_model,
        )
    except Exception:
        if bound_model:
            raise
        logger.debug("opencode: config generation failed for %s", process_id, exc_info=True)
        return None
