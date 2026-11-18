"""The flow document — ``graph.json``, the semantic truth of an GraphWorkflow.

An GraphWorkflow folder holds:

    .claude/graph-workflows/<name>/
        graph.json      # THIS document — nodes + edges + config (+ the entity id)
        display.json    # presentation only (positions/colors) — never parsed here
        scripts/        # function node scripts (subprocess runtime)
        runs/           # execution journals (one JSONL per run)

Model (version 1):

* ``GraphWorkflowNodeDef`` — ``node_type`` is one of:
    - ``trigger``  — entity-ref to a Trigger (``node_data.typeid``);
                     output-only (emits ``fired``), no inputs.
    - ``agent``    — a spawned worker station. Preferably REFERENCES an Agent
                     definition entity (``node_data.typeid = "agent-<id>"`` —
                     model/tools/system prompt live on the definition, like
                     trigger→Trigger); inline fields (``program_kind:
                     skill|instruction``, ``program_ref``, ``prompt``,
                     ``model_size``) act as overrides, or stand alone for an
                     anonymous ad-hoc agent.
    - ``function`` — a GraphWorkflowFunction (``node_data.function`` = registry name or
                     ``scripts/<file>.py``; ``node_data.runtime`` = ``inline`` |
                     ``subprocess``). One contract everywhere:
                     ``on_graph_workflow_event(event_name, data, flow_ctx)``.
* ``GraphWorkflowEdgeDef`` — ``{from: {node, event}, to: {node}}``. Events are LOCAL to
  the flow; ``event == "*"`` is a catch-all matching any emitted key.
* ``config`` — per-flow knobs: run retention + loop budgets.

Routing consumes this document directly (disk is the source of truth); the DB
holds only derived record-keeping rows.
"""
from __future__ import annotations

import json
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.runtime_limits import STORM_CAP_PER_MINUTE

CATCH_ALL_EVENT = "*"
# The virtual source for external injections (mirror of envelope.EXTERNAL_SOURCE
# — kept literal here so the document model stays import-light).
EXTERNAL_SOURCE_NODE = "$external"
TRIGGER_FIRED_EVENT = "fired"
AGENT_DONE_EVENT = "done"

NodeType = Literal["trigger", "agent", "function", "guided_step"]
FunctionRuntime = Literal["inline", "subprocess"]

# guided_step — a human-in-the-loop node (User Journeys). It PRESENTS a place in
# the app (a standard dock pointer + optional wiki-word highlight), then PARKS the
# run waiting for a standard signal (dock reached / entity query / process status)
# that the frontend orchestrator observes; when satisfied the orchestrator injects
# this node's `done`, routed onward by the ordinary edge machinery. No new viewer,
# no DOM interception — pure guidance/orchestration over standard surfaces.

# Retired spellings → the pointed message users get instead of a pydantic enum error.
_RETIRED_NODE_TYPES = {
    "pysdk": 'node_type "pysdk" was retired — use node_type "function" with '
             'node_data {"function": "scripts/<file>.py", "runtime": "subprocess"}',
    "process_runner": 'node_type "process_runner" was renamed — use node_type "agent" '
                      '(callback programs moved to node_type "function", runtime "inline")',
}


def retired_node_shape(node: dict) -> str | None:
    """THE owner of "what is a retired node spelling": the pointed message for a
    raw node dict on a pre-GraphWorkflowFunction shape, or None. The parse validator
    raises it; the seed migration detects with it — one set, two consumers."""
    if not isinstance(node, dict):
        return None
    msg = _RETIRED_NODE_TYPES.get(str(node.get("node_type") or ""))
    if msg:
        return msg
    if str((node.get("node_data") or {}).get("program_kind") or "") == "callback":
        return ('program_kind "callback" was retired — use node_type "function" with '
                'node_data {"function": "<registry name>", "runtime": "inline"}')
    return None


class GraphWorkflowConfig(BaseModel):
    """Per-flow knobs. Defaults mirror the historical module constants."""

    retention_runs: int = 5     # keep the newest N runs' records/journals
    max_hops: int = 16          # per-run event-hop budget (cycle guard)
    max_processes: int = 10     # per-run spawned-process budget
    deadline_s: int = 600       # per-run wall-clock budget
    # Subscription-entry storm cap (runs started by the subscriptions: block,
    # per minute). Bounds cross-flow ping-pong loops the self-brake can't see
    # (A→B→A chains mint fresh envelopes every hop). One warn per window.
    max_entries_per_minute: int = STORM_CAP_PER_MINUTE


class GraphWorkflowNodeDef(BaseModel):
    id: str
    node_type: NodeType
    name: str = ""
    node_data: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _reject_retired_spellings(cls, data: Any) -> Any:
        if isinstance(data, dict):
            retired = retired_node_shape(data)
            if retired:
                raise ValueError(retired)
        return data

    def function_runtime(self) -> str:
        """A function node's effective runtime: explicit, else derived from the
        reference (``.py`` path → subprocess; registry name → inline)."""
        explicit = str(self.node_data.get("runtime") or "")
        if explicit:
            return explicit
        return "subprocess" if str(self.node_data.get("function") or "").endswith(".py") else "inline"


class GraphWorkflowSubscriptionDef(BaseModel):
    """A graph-level unified-bus subscription (docs/flow-events.md phase 5):
    a matching FlowEvent starts a FRESH run — entry event ``event`` (default:
    the bus tag string), ``data = {tag, target, data}``, delivered to
    ``node`` directly when set, else edge-routed from ``$external``."""

    id: str = ""
    pattern: str
    target: Optional[str] = None
    scope: list[str] = Field(default_factory=list)
    # Entry event name inside the flow; defaults to the bus tag.
    event: Optional[str] = None
    # Direct-delivery node (bypasses edge routing), like inject's target_node.
    node: Optional[str] = None


class EdgeEndpoint(BaseModel):
    node: str
    event: str = CATCH_ALL_EVENT


class GraphWorkflowEdgeDef(BaseModel):
    id: str
    from_: EdgeEndpoint = Field(alias="from")
    to: dict[str, str]  # {"node": <id>}

    model_config = {"populate_by_name": True}

    @property
    def to_node(self) -> str:
        return self.to.get("node", "")


class GraphWorkflowDoc(DataSpec):
    # Journey extensions and provider-authored metadata travel with the document.
    model_config = {"extra": "allow"}

    version: int = 1
    id: Optional[str] = None  # the GraphWorkflow entity id (adopted by gen_uuid)
    name: str = ""
    description: str = ""
    enabled: bool = True  # the flow's active switch
    config: GraphWorkflowConfig = Field(default_factory=GraphWorkflowConfig)
    subscriptions: list[GraphWorkflowSubscriptionDef] = Field(default_factory=list)
    nodes: list[GraphWorkflowNodeDef] = Field(default_factory=list)
    edges: list[GraphWorkflowEdgeDef] = Field(default_factory=list)

    @field_validator("version")
    @classmethod
    def _version_supported(cls, v: int) -> int:
        if v != 1:
            raise ValueError(f"Unsupported graph.json version: {v}")
        return v

    # ── lookups ───────────────────────────────────────────────────────────────

    def node(self, node_id: str) -> Optional[GraphWorkflowNodeDef]:
        return next((n for n in self.nodes if n.id == node_id), None)

    def targets_for(self, source_node: str, event: str) -> list[GraphWorkflowNodeDef]:
        """Edge routing: exact event match or catch-all, within this flow."""
        out: list[GraphWorkflowNodeDef] = []
        for e in self.edges:
            if e.from_.node != source_node:
                continue
            if e.from_.event != event and e.from_.event != CATCH_ALL_EVENT:
                continue
            target = self.node(e.to_node)
            if target is not None:
                out.append(target)
        return out

    def trigger_nodes(self) -> list[GraphWorkflowNodeDef]:
        return [n for n in self.nodes if n.node_type == "trigger"]

    def trigger_ids(self) -> list[str]:
        """Trigger ENTITY ids referenced by this flow's trigger nodes — parsed
        through the canonical TypeId grammar, never a hand prefix-strip."""
        ids: list[str] = []
        for n in self.trigger_nodes():
            parsed = _parse_trigger_ref(n)
            if parsed:
                ids.append(parsed)
        return ids

    def trigger_nodes_for(self, trigger_id: str) -> list[GraphWorkflowNodeDef]:
        """Trigger nodes referencing the given Trigger ENTITY id — the ONE
        matcher for trigger→node resolution (exact id, never a suffix match)."""
        return [n for n in self.trigger_nodes() if _parse_trigger_ref(n) == trigger_id]

def _parse_entity_ref(node: GraphWorkflowNodeDef, expected_type: str) -> str | None:
    """A node's referenced ENTITY id (``node_data.typeid``), via the canonical
    TypeId grammar — the one matcher for node→entity references (trigger nodes
    → Trigger, agent nodes → Agent). Garbage refs parse to None, never a
    partial match."""
    raw = str(node.node_data.get("typeid") or "")
    if not raw:
        return None
    try:
        from flow_sdk.fs_store.type_id import TypeId

        tid = TypeId(raw)
    except Exception:
        return None
    return tid.id if tid.type == expected_type else None


def _parse_trigger_ref(node: GraphWorkflowNodeDef) -> str | None:
    return _parse_entity_ref(node, "trigger")


def agent_ref(node: GraphWorkflowNodeDef) -> str | None:
    """An agent node's referenced SubAgent ENTITY id (the definition), or None
    for a purely inline agent node."""
    return _parse_entity_ref(node, "subagent")


def parse_graph_workflow_doc(text: str) -> GraphWorkflowDoc:
    """Parse + validate graph.json content. Raises ValueError on bad JSON/schema."""
    try:
        payload = json.loads(text or "{}")
    except json.JSONDecodeError as e:
        raise ValueError(f"graph.json is not valid JSON: {e}") from e
    return GraphWorkflowDoc.model_validate(payload)
