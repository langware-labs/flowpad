import { useEffect, useState } from 'react';
import {
  Agent,
  AgentMode,
  agentParticipant as agentAsParticipant,
  dataManager,
  Deployment,
  hubAction,
  type ConversationParticipant,
} from '@sdk';
import { isPublicPlace } from '@src/components/assets/editor/agent-profile/use-agent-places';

/** An agent the person can add to a conversation, as one of its deployments. */
export interface AgentSuggestion {
  /** The deployment's id. */
  id: string;
  name: string;
}

/** A row as the hub lists it with the caller's permissions (`expand=permissions`). */
interface HubRow {
  id?: string | null;
  name?: string | null;
  expand?: { roles?: string[] | null; allowed_actions?: string[] | null } | null;
}

export type HubAgentRow = HubRow;

export interface HubDeploymentRow extends HubRow {
  main_agent_id?: string | null;
  environment?: string | null;
  agent_mode?: AgentMode;
  template_deployment_id?: string | null;
}

/**
 * The agents to offer: one entry per deployment of an agent on which the caller holds a role, named by its agent,
 * with the environment when the agent has several. The hub decides the rest when it is added: whether the caller
 * may use it -- a refusal comes back as the answer. A row read without its permissions is never offered.
 */
export function invitableAgents(agents: HubAgentRow[], deployments: HubDeploymentRow[]): AgentSuggestion[] {
  const names = new Map(agents.map((a) => [`agent-${a.id}`, (a.name ?? '').trim()]));
  const usable = deployments.filter(
    (d): d is HubDeploymentRow & { id: string; main_agent_id: string } =>
      !!d.id && !!d.main_agent_id?.startsWith('agent-') && !!d.expand?.roles?.length && !isPublicPlace(d),
  );
  return usable.map((d) => {
    const name = names.get(d.main_agent_id) || (d.name ?? '').trim() || d.id;
    const several = usable.some((other) => other.id !== d.id && other.main_agent_id === d.main_agent_id);
    return { id: d.id, name: several && d.environment ? `${name} · ${d.environment}` : name };
  });
}

/** Filter agents by a name query (case-insensitive). Empty → all. */
export function filterAgents(agents: AgentSuggestion[], query: string): AgentSuggestion[] {
  const q = query.trim().toLowerCase();
  if (!q) return agents;
  return agents.filter((a) => a.name.toLowerCase().includes(q));
}

/** A picked agent as a participant: ONE entry keyed `deployment-<id>`. */
export function agentParticipant(agent: AgentSuggestion): ConversationParticipant {
  return agentAsParticipant(agent.id, agent.name);
}

/** The caller's rows of a type on the hub, each with the caller's permissions on it. */
async function hubRows<T extends HubRow>(type: string): Promise<T[]> {
  const action = hubAction('', type, null, 'GET');
  action.queryParameters = { expand: 'permissions' };
  const rows = await dataManager.callAction<undefined, T[]>(action);
  return Array.isArray(rows) ? rows : [];
}

/**
 * The agents the person can pick (`invitableAgents`), read from the hub. Nothing is read while `enabled`
 * is false; signed out, the list is empty.
 */
export function useAgentSuggestions(enabled: boolean): { agents: AgentSuggestion[] } {
  const [agents, setAgents] = useState<AgentSuggestion[]>([]);
  useEffect(() => {
    if (!enabled) return;
    let current = true;
    void Promise.all([hubRows<HubAgentRow>(Agent.type), hubRows<HubDeploymentRow>(Deployment.type)])
      .then(([agentRows, deploymentRows]) => invitableAgents(agentRows, deploymentRows))
      .catch(() => [])
      .then((suggestions) => {
        if (current) setAgents(suggestions);
      });
    return () => {
      current = false;
    };
  }, [enabled]);
  return { agents: enabled ? agents : [] };
}
