import { useCallback, useEffect, useMemo, useState } from 'react';
import { dataContext, type AgentReadinessItem, type AgentRequirement, type Project } from '@sdk';

/** One connection a machine needs, whatever number of credentials and permissions it settles. */
export interface SignIn {
  connection: string;
  group: string;
  scopes: string[];
  /** Made on this computer. */
  connected: boolean;
  optional: boolean;
}

/** A requirement, and this computer's answer about it: its variables, or the connection it signs in through. */
interface Need {
  need: AgentRequirement;
  here?: AgentReadinessItem;
}

const ANSWERED_HERE = new Set<AgentRequirement['kind']>(['credential', 'permission', 'connection']);

async function readNeeds(project: Project, mainAgentId: string | null): Promise<Need[]> {
  const wanted = (await project.requirements(mainAgentId)).filter((need) => need.kind !== 'funding');
  // The hub page has no readiness: it answers that path with the project itself.
  const ask = dataContext.caps.localFiles && wanted.some((need) => ANSWERED_HERE.has(need.kind));
  const answer = ask ? await project.readiness(undefined, mainAgentId).catch(() => null) : null;
  return wanted.map((need) => ({
    need,
    here: answer?.items.find(({ requirement: r }) => r.kind === need.kind && r.name === need.name && r.on === need.on),
  }));
}

/**
 * What a machine running that main agent needs, for the Environment table: the values (`needs`) and the connections
 * (`signIns`). A credential that signs in through a connection is that connection, never its values — except one the
 * project already holds (`saved`). Read while `active`, and again by `reload` once a connection was made.
 */
export function useEnvironmentNeeds(
  project: Project,
  mainAgentId: string | null,
  active: boolean,
  saved: ReadonlySet<string>,
) {
  const [read, setRead] = useState<Need[]>([]);
  const [reads, setReads] = useState(0);
  const reload = useCallback(() => setReads((n) => n + 1), []);

  useEffect(() => {
    if (!active) return;
    let alive = true;
    // Not needed to publish: without it the refusal still names what is missing.
    void readNeeds(project, mainAgentId)
      .then((next) => alive && setRead(next))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [project, mainAgentId, active, reads]);

  return useMemo(() => {
    const needs = read.map(({ need, here }) => {
      const vars = need.vars.length > 0 ? need.vars : (here?.vars ?? []);
      return { ...need, vars: here?.connection ? vars.filter((name) => saved.has(name)) : vars };
    });
    const signIns: SignIn[] = [];
    for (const { need, here } of read) {
      if (!here?.connection) continue;
      const { connection, group } = here;
      const connected = here.status !== 'missing';
      const same = signIns.find((s) => s.connection === connection && s.group === group);
      if (!same) {
        signIns.push({ connection, group, scopes: here.scopes, connected, optional: need.optional });
        continue;
      }
      same.scopes = [...new Set([...same.scopes, ...here.scopes])];
      same.connected &&= connected;
      same.optional &&= need.optional;
    }
    // Only a permission or a connection is refused at publish. True when each one is a connection the table shows as
    // not made; one made here still waits for the owner to authorize it for that machine, which only the refusal says.
    const refusable = read.filter(({ need }) => !need.optional && ['permission', 'connection'].includes(need.kind));
    const allShown =
      refusable.length > 0 && refusable.every(({ here }) => here?.connection && here.status === 'missing');
    // The credentials those connections stand for: not values anyone still has to set.
    const signedIn = new Set(read.flatMap(({ need, here }) => (here?.connection ? [need.name] : [])));
    return { needs, signIns, signedIn, allShown, reload };
  }, [read, saved, reload]);
}
