import { useEffect, useState } from 'react';
import {
  Agent,
  AgentMode,
  Deployment,
  deploymentParticipant as deploymentAsParticipant,
  dataManager,
  hubAction,
  type ConversationParticipant,
} from '@sdk';

/** A deployment the person can add to a conversation: the agent on its machine answers there. */
export interface DeploymentSuggestion {
  /** The deployment's id. */
  id: string;
  /** Its agent's name, with the environment when the agent has several: `helper · staging`. */
  name: string;
}

/** The caller's permissions on a hub row (`expand=permissions`). */
interface HubPermissions {
  roles?: string[] | null;
  allowed_actions?: string[] | null;
}

/** A deployment as the hub lists it with the caller's permissions. */
export interface HubDeploymentRow {
  id?: string | null;
  name?: string | null;
  main_agent_id?: string | null;
  environment?: string | null;
  agent_mode?: string | null;
  template_deployment_id?: string | null;
  identity?: string | null;
  target?: { provider?: string | null } | null;
  expand?: HubPermissions | null;
}

/** An agent as the hub lists it: only its name is read here. */
export interface HubAgentRow {
  id?: string | null;
  name?: string | null;
}

/** Who a box signs in as when the agent on it can call the conversation API: an Identity of its own or its agent's. */
const ANSWERING_IDENTITIES = new Set(['agent', 'deployment']);

/** How the hub names `use` in `allowed_actions`: plainly from a role's allow list (`runner`, `admin`), or by type
 *  when it spells out an owner's `*` (`deployment.use`). */
const USE_ACTIONS = new Set(['use', 'deployment.use', '*']);

/**
 * Whether a person may add this deployment to a conversation and have it answer: the caller may `use` it (what the
 * hub asks of the deployment the conversation is added to), it runs an agent, and its machine signs in as an
 * Identity. A public template or a visitor's machine is never offered, nor a deployment on a person's own computer.
 */
function answersConversations(row: HubDeploymentRow): boolean {
  const actions = row.expand?.allowed_actions ?? [];
  return (
    !!row.id &&
    !!row.main_agent_id &&
    actions.some((action) => USE_ACTIONS.has(action)) &&
    row.agent_mode !== AgentMode.Public &&
    !row.template_deployment_id &&
    ANSWERING_IDENTITIES.has(row.identity ?? '') &&
    row.target?.provider !== 'local'
  );
}

/**
 * The deployments to offer (`answersConversations`), each under its agent's name, with the environment when the agent
 * has several. The hub decides the rest when one is added: which machine answers (a private deployment places the
 * person's own) and whether the caller may use it -- a refusal comes back as the answer.
 */
export function invitableDeployments(agents: HubAgentRow[], deployments: HubDeploymentRow[]): DeploymentSuggestion[] {
  const names = new Map(agents.map((a) => [`agent-${a.id}`, (a.name ?? '').trim()]));
  const offered = deployments.filter(answersConversations);
  return offered.map((d) => {
    const id = d.id as string;
    const name = names.get(d.main_agent_id as string) || (d.name ?? '').trim() || id;
    const several = offered.some((other) => other.id !== id && other.main_agent_id === d.main_agent_id);
    return { id, name: several && d.environment ? `${name} · ${d.environment}` : name };
  });
}

/** Filter deployments by a name query (case-insensitive). Empty → all. */
export function filterDeployments(deployments: DeploymentSuggestion[], query: string): DeploymentSuggestion[] {
  const q = query.trim().toLowerCase();
  if (!q) return deployments;
  return deployments.filter((d) => d.name.toLowerCase().includes(q));
}

/** A picked deployment as a participant: ONE entry keyed `deployment-<id>`. */
export function deploymentParticipant(deployment: DeploymentSuggestion): ConversationParticipant {
  return deploymentAsParticipant(deployment.id, deployment.name);
}

/** The caller's hub rows of *type*, each with the caller's permissions on it. */
async function hubRows<T>(type: string): Promise<T[]> {
  const action = hubAction('', type, null, 'GET');
  action.queryParameters = { expand: 'permissions' };
  const rows = await dataManager.callAction<undefined, T[]>(action);
  return Array.isArray(rows) ? rows : [];
}

/**
 * The deployments the person can pick (`invitableDeployments`), read from the hub. Nothing is read while `enabled`
 * is false; signed out, the list is empty.
 */
export function useDeploymentSuggestions(enabled: boolean): { deployments: DeploymentSuggestion[] } {
  const [deployments, setDeployments] = useState<DeploymentSuggestion[]>([]);
  useEffect(() => {
    if (!enabled) return;
    let current = true;
    void Promise.all([hubRows<HubAgentRow>(Agent.type), hubRows<HubDeploymentRow>(Deployment.type)])
      .then(([agentRows, deploymentRows]) => invitableDeployments(agentRows, deploymentRows))
      .catch(() => [])
      .then((offered) => {
        if (current) setDeployments(offered);
      });
    return () => {
      current = false;
    };
  }, [enabled]);
  return { deployments: enabled ? deployments : [] };
}
