import { cloudManager, getPublicAccess, type Agent } from '@sdk';
import { useEffect, useRef, useState } from 'react';

/** The visitor stamp `visitor-sandbox` is reached through on the hub. */
export const VISITOR_RUNNER_ROLE = 'runner';

/**
 * The "launch a new sandbox running this agent" link (`<hub>/launch?agent=<id>`).
 *
 * `/launch` is served by the hub's app origin, not this computer's local backend, so the
 * origin is `cloudAppUrl` — the account's hub (dev/staging/prod), read off `cloud/status`.
 */
export function agentLaunchLink(agent: Agent): string | null {
  const hubUrl = cloudManager.cloudAppUrl;
  if (!hubUrl) return null;
  return `${hubUrl.replace(/\/+$/, '')}${agentLaunchPath(agent)}`;
}

/** The launch page's path on the hub app, for a router navigation inside it. */
export function agentLaunchPath(agent: Pick<Agent, 'id'>): string {
  return `/launch?agent=${encodeURIComponent(agent.id)}`;
}

/**
 * The role the `visitor` audience holds on the agent: the Share dialog's two switches and the invite codes
 * write the same one stamp. null until the hub
 * reports one — an unread or unreadable grant (not the owner, or a hub without the API) shows as private.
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
