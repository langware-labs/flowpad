import {
  AgentMode,
  clearPublicAccess,
  cloudManager,
  ComputeProviderType,
  getPublicAccess,
  setPublicAccess,
  type Agent,
  type Deployment,
  type PublicDeploymentSettings,
  type PublicDeploymentSetup,
} from '@sdk';
import { useEffect, useRef, useState } from 'react';

/** The visitor stamp `visitor-sandbox` is reached through on the hub. */
const VISITOR_RUNNER_ROLE = 'runner';

const rolesOf = (role: string | null) =>
  (role ?? '')
    .split(',')
    .map((r) => r.trim())
    .filter(Boolean);

/** Whether the visitor stamp lets anyone with the link view the agent: `runner` alone is what link and codes need. */
export const linkCanView = (role: string | null) => rolesOf(role).some((r) => r !== VISITOR_RUNNER_ROLE);

/**
 * Nobody views the agent by its link any more. Answers the visitor stamp as it is now. It is read again first: sharing
 * a deployment writes `runner` into the same stamp, and that stays.
 */
export async function stopLinkView(agent: Agent): Promise<string | null> {
  const { roles } = await getPublicAccess(agent.typeId, 'visitor');
  const access = roles.includes(VISITOR_RUNNER_ROLE)
    ? await setPublicAccess(agent.typeId, 'visitor', [VISITOR_RUNNER_ROLE])
    : await clearPublicAccess(agent.typeId, 'visitor');
  return access.roles.join(', ') || null;
}

/** Whether people let into this deployment join its one machine, rather than each getting a machine of their own. */
export const joinsOneMachine = (deployment: Deployment | undefined): boolean =>
  deployment?.agent_mode === AgentMode.Shared;

/** Whether a link or a code can let people in: a deployment on a computer of its owner is shared by name only. */
export const opensByLink = (deployment: Deployment): boolean =>
  !deployment.isLocal && deployment.target.provider !== (ComputeProviderType.USER_MACHINE as string);

/** What sharing starts on: each person's budget, and how many machines may be open at once. */
export const DEFAULT_CAP_USD = 2;
export const DEFAULT_MAX_DEPLOYMENTS = 5;

/** The launch page's path on the hub app (`/launch?agent=<id>`), for a router navigation inside it. */
export function agentLaunchPath(agent: Pick<Agent, 'id'>): string {
  return `/launch?agent=${encodeURIComponent(agent.id)}`;
}

/**
 * The role the `visitor` audience holds on the agent: the public link and the invite codes write the same one stamp.
 * null until the hub reports one — an unread or unreadable grant (not the owner, or a hub without the API) shows as
 * private.
 * Not read until `published`: the stamp lives on the hub row, which an unpublished agent does not have.
 * The third value is whether the hub reported one: the stamp is written whole, so a change made before that would
 * drop the roles it already holds.
 */
export function useVisitorRole(
  agent: Agent,
  published: boolean,
): [string | null, (role: string | null) => void, boolean] {
  const [role, setRole] = useState<string | null>(null);
  const [known, setKnown] = useState(false);

  // Keyed on the id, not the entity: a re-render may hand over a fresh `Agent` for the same row.
  const agentRef = useRef(agent);
  agentRef.current = agent;
  useEffect(() => {
    let cancelled = false;
    setRole(null);
    setKnown(false);
    if (!published) return;
    getPublicAccess(agentRef.current.typeId, 'visitor')
      // A hub without the public-access API answers this path with the agent row itself — no `audience`.
      .then((access) => {
        if (cancelled || access?.audience !== 'visitor') return;
        setRole(access.roles.join(', ') || null);
        setKnown(true);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [agent.id, published]);

  return [role, setRole, known];
}

/**
 * The link that carries one code. The code rides the fragment: it never reaches a server's log. `join` tells the page,
 * which asks the hub nothing before Open, that the code opens a conversation and not a sandbox.
 */
export const codeLink = (link: string, code: string, joins: boolean): string =>
  `${link}#code=${encodeURIComponent(code)}${joins ? '&join=1' : ''}`;

/** `<hub>/open-pc/<agent id>` — the page visitors open; served by the hub's app origin. */
export function openPcLink(agent: Agent): string | null {
  const hubUrl = cloudManager.cloudAppUrl;
  if (!hubUrl) return null;
  return `${hubUrl.replace(/\/+$/, '')}/open-pc/${encodeURIComponent(agent.id)}`;
}

/**
 * Turn invites on (or update their settings). Visitors reach `visitor-sandbox` only through the `runner` stamp
 * (hub policies.json, agent role `runner`): keep whatever the owner already stamped (e.g. public `reader`) and add
 * `runner`. Answers the visitor stamp as it is now.
 *
 * `stored`: the settings as they were read. The hub replaces them whole, so what these screens do not show (the help
 * desk, the API budget, the wrong-code limit) is sent back as it was.
 */
export async function turnOnPublicDeployments(
  agent: Agent,
  setup: PublicDeploymentSetup,
  stored: PublicDeploymentSettings | null | undefined,
  role: string | null,
): Promise<string | null> {
  const { helpdesk_project_id, api_source, api_limits, wrong_code_limit_per_hour } = stored ?? {};
  const kept = {
    ...(wrong_code_limit_per_hour != null ? { wrong_code_limit_per_hour } : {}),
    ...(helpdesk_project_id ? { helpdesk_project_id } : {}),
    ...(api_source ? { api_source, api_limits } : {}),
  };
  await agent.enablePublicDeployments({ ...kept, ...setup });
  const held = rolesOf(role);
  if (held.includes(VISITOR_RUNNER_ROLE)) return role;
  const access = await setPublicAccess(agent.typeId, 'visitor', [...held, VISITOR_RUNNER_ROLE]);
  return access.roles.join(', ') || null;
}
