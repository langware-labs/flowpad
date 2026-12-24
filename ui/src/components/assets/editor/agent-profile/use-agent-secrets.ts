import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { dataContext } from '@sdk';
import { credentialsService, Project, type Agent } from '@sdk';

import {
  projectCredentials,
  requiredCredentials,
  secretRows,
  type DeclaredCredential,
  type SecretRow,
} from './project-secrets';

export interface AgentSecrets {
  /** The agent's project, or null for an agent in no project (nothing to set then). */
  project: Project | null;
  /** The agent's required credentials; null until the first read lands. */
  rows: SecretRow[] | null;
  /** Variable names the project's hub store holds a value for. */
  setNames: Set<string>;
  reload: () => Promise<void>;
}

/**
 * The agent's project id. On the hub an agent row carries no `project_id`: its `git_origin` names the hosted repo,
 * resolved to the project the same way the page finds it (`Project.forHostedRepo`, see `load-asset.ts`).
 */
export function useAgentProjectId(agent: Agent | null): string | null {
  const own = agent?.project_id ?? null;
  const origin = (agent as { git_origin?: { kind?: string; repo?: string } | null } | null)?.git_origin;
  const repo = !own && !dataContext.caps.localFiles && origin?.kind === 'hub_repo' ? (origin.repo ?? null) : null;
  const [fromRepo, setFromRepo] = useState<string | null>(null);
  useEffect(() => {
    if (!repo) return;
    let alive = true;
    Project.forHostedRepo(repo)
      .then((p) => alive && setFromRepo(p?.id ?? null))
      .catch(() => alive && setFromRepo(null));
    return () => {
      alive = false;
    };
  }, [repo]);
  return own ?? (repo ? fromRepo : null);
}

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
      setRows([]);
      return;
    }
    const [names, declared] = await Promise.all([
      project.secretNames().catch(() => [] as string[]),
      !dataContext.caps.localFiles || required.length === 0
        ? Promise.resolve<DeclaredCredential[] | null>(null)
        : credentialsService
            .status(project.id)
            .then(projectCredentials)
            .catch(() => null),
    ]);
    if (read !== reads.current) return;
    setSetNames(new Set(names));
    setRows(secretRows(required, declared, names));
  }, []);

  useEffect(() => {
    void reload();
  }, [reload, project, agent?.id, agent?.updated_date, agent?.requirements]);

  return { project, rows, setNames, reload };
}
