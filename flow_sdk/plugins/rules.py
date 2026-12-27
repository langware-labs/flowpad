"""Which part of a plugin reaches which agent, and why not. The ONE table: the page's matrix, the build,
the checks and the install page all ask it.

Each row was tried against the agent's own command line (Claude Code 2.1, Codex 0.179, Copilot 1.0.129).
"""
from __future__ import annotations

from flow_sdk.schema.data_spec.agent_plugin_spec import Carry, CarryReason, PartKind, PluginCellSpec, PluginTarget

_AS_SKILL = (Carry.AS_SKILL, CarryReason.NO_COMMANDS)

#: What is not here goes in as it is.
_TABLE: dict[tuple[PartKind, PluginTarget], tuple[Carry, CarryReason]] = {
    (PartKind.COMMAND, PluginTarget.CODEX): _AS_SKILL,
    (PartKind.COMMAND, PluginTarget.OPENCODE): _AS_SKILL,
    (PartKind.COMMAND, PluginTarget.OTHERS): _AS_SKILL,
    (PartKind.SUBAGENT, PluginTarget.CODEX): (Carry.LEFT_OUT, CarryReason.NO_SUBAGENTS),
    (PartKind.SUBAGENT, PluginTarget.OPENCODE): (Carry.LEFT_OUT, CarryReason.NO_SUBAGENTS),
    (PartKind.SUBAGENT, PluginTarget.OTHERS): (Carry.LEFT_OUT, CarryReason.NO_SUBAGENTS),
    (PartKind.MCP, PluginTarget.OPENCODE): (Carry.LEFT_OUT, CarryReason.SERVERS_IN_SETTINGS),
    # Codex itself runs a plugin's hooks; its public directory refuses the plugin that has any.
    (PartKind.HOOK, PluginTarget.CODEX): (Carry.LEFT_OUT, CarryReason.DIRECTORY_REFUSES_HOOKS),
    (PartKind.HOOK, PluginTarget.OPENCODE): (Carry.LEFT_OUT, CarryReason.HOOKS_ARE_CODE),
    (PartKind.HOOK, PluginTarget.OTHERS): (Carry.LEFT_OUT, CarryReason.HOOK_NAMES_A_TOOL),
}


def cell(kind: PartKind, target: PluginTarget, *, keyless: frozenset[PluginTarget] = frozenset()) -> PluginCellSpec:
    """How a part of ``kind`` reaches ``target``. ``keyless``: the agents that have no way to hand THIS
    server the key it needs (``build.keyless_targets``)."""
    carry, reason = _TABLE.get((kind, target), (Carry.AS_IS, None))
    if carry is Carry.AS_IS and target in keyless:
        carry, reason = Carry.LEFT_OUT, CarryReason.NO_KEYS
    return PluginCellSpec(target=target, carry=carry, reason=reason)
