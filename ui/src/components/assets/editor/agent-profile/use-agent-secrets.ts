import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { dataContext } from '@sdk';
import { credentialsService, Project, type Agent, type AgentRequirement } from '@sdk';

import { projectCredentials, requiredCredentials, secretRows, type SecretRow } from './project-secrets';

export interface AgentSecrets {
  /** The agent's project, or null for an agent in no project (nothing to set then). */
  project: Project | null;
  /** The agent's required credentials; null until the first read lands. */
  rows: SecretRow[] | null;
  /** Variable names the project's hub store holds a value for. */
  setNames: Set<string>;
  /** Of those, the ones the agent requires, by a credential or by name: what each of its machines is given. */
  given: string[];
  /** `given` is not all of it: the store, or what a credential needed by name brings, could not be read. */
  unread: boolean;
  reload: () => Promise<void>;
}

/**
 * The agent's project id. On the hub an agent row carries no `project_id`: its `git_origin` names the hosted repo,
 * resolved to the project the same way the page finds it (`Project.forHostedRepo`, see `load-asset.ts`).
 * null: the agent is in no project. undefined: not known, the lookup has not answered or could not.
 */
export function useAgentProjectId(agent: Agent | null): string | null | undefined {
  const own = agent?.project_id ?? null;
  const origin = (agent as { git_origin?: { kind?: string; repo?: string } | null } | null)?.git_origin;
  const repo = !own && !dataContext.caps.localFiles && origin?.kind === 'hub_repo' ? (origin.repo ?? null) : null;
  // Held with the repo it answers for: the next agent's never reads the previous one's project.
  const [found, setFound] = useState<{ repo: string; projectId: string | null } | null>(null);
  useEffect(() => {
    if (!repo) return;
    let alive = true;
    Project.forHostedRepo(repo)
      .then((p) => alive && setFound({ repo, projectId: p?.id ?? null }))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [repo]);
  if (own || !repo) return own;
  return found?.repo === repo ? found.projectId : undefined;
}

/** Every variable the agent requires: its credentials', and each one asked for by name. */
const requiredVars = (needs: AgentRequirement[] | null | undefined): string[] => [
  ...new Set((needs ?? []).flatMap((r) => (r.kind === 'credential' ? r.vars : r.kind === 'variable' ? [r.name] : []))),
];

/**
 * The agent's credentials joined with the project's Credentials and the project's hub store — names only.
 * The project's own declarations are read on this computer; the hub page cannot, so nothing reads as undeclared there.
 */
export function useAgentSecrets(agent: Agent | null): AgentSecrets {
  const projectId = useAgentProjectId(agent);
  // The cached project when there is one: a bare `new Project({ id })` replaces it in the cache, name and all.
  const project = useMemo(
    () => (projectId ? (Project.getByIdFromCache<Project>(projectId) ?? new Project({ id: projectId })) : null),
    [projectId],
  );
  const [rows, setRows] = useState<SecretRow[] | null>(null);
  const [setNames, setSetNames] = useState<Set<string>>(new Set());
  const [given, setGiven] = useState<string[]>([]);
  const [unread, setUnread] = useState(false);

  // Read for the agent as it is NOW, and only the newest read is shown: a caller that just added one holds a `reload`
  // from before it, whose answer would hide the added row.
  const wanted = useRef({ project, agent });
  wanted.current = { project, agent };
  const reads = useRef(0);
  const reload = useCallback(async () => {
    const { project, agent } = wanted.current;
    const read = ++reads.current;
    // The row's own list is from the last publish. On this computer what it needs is worked out now.
    const needs =
      project && agent && dataContext.caps.localFiles
        ? await agent.currentRequirements().catch(() => agent.requirements)
        : agent?.requirements;
    if (read !== reads.current) return;
    const required = requiredCredentials(needs);
    if (!project || !(required.length > 0 || needs?.some((r) => r.kind === 'variable'))) {
      setSetNames(new Set());
      setGiven([]);
      setUnread(false);
      setRows([]);
      return;
    }
    const [held, known] = await Promise.all([
      project.secretNames().catch(() => null),
      !dataContext.caps.localFiles || required.length === 0
        ? null
        : credentialsService
            .status(project.id)
            // A credential needed by its name alone brings the variables it is declared with, here or by the user.
            .then((status) => ({
              declared: projectCredentials(status),
              brought: status.credentials
                .filter((c) => required.some((r) => r.name === c.name))
                .flatMap((c) => c.vars.map((v) => v.env_var)),
            }))
            .catch(() => null),
    ]);
    if (read !== reads.current) return;
    const names = held ?? [];
    setSetNames(new Set(names));
    setGiven([...new Set([...requiredVars(needs), ...(known?.brought ?? [])])].filter((v) => names.includes(v)));
    setUnread(held === null || (!known && required.some((r) => r.vars.length === 0)));
    setRows(secretRows(required, known && known.declared, names));
  }, []);

  useEffect(() => {
    void reload();
  }, [reload, project, agent?.id, agent?.updated_date, agent?.requirements]);

  return { project, rows, setNames, given, unread, reload };
}
