import { type AgentMode, type CloudDeployProvider, Deployment, type Project } from '@sdk';
import { useEffect, useState } from 'react';

/**
 * The deployment a publish to the cloud goes on with, by the backend's own rule (`_continuable`): the same agent of the
 * same project, mode, provider and environment. Its settings are the ones to show, and one that is not sent stays as it
 * is there. `null`: there is none, a new one is made. `undefined`: not known, still `reading` or it could not be read.
 */
export function useCurrentDeployment(
  project: Project,
  agentId: string | null,
  target: { mode: AgentMode; provider: CloudDeployProvider; environment: string },
): { current: Deployment | null | undefined; reading: boolean } {
  const [read, setRead] = useState<{ agentId: string; rows: Deployment[] | null } | null>(null);
  useEffect(() => {
    if (!agentId) return;
    let alive = true;
    void Deployment.forMainAgent(agentId)
      .then((rows) => alive && setRead({ agentId, rows }))
      .catch(() => alive && setRead({ agentId, rows: null }));
    return () => {
      alive = false;
    };
  }, [agentId]);

  if (!agentId) return { current: null, reading: false };
  if (read?.agentId !== agentId) return { current: undefined, reading: true };
  const rows = read.rows?.filter(
    (d) =>
      d.parent_type_id === project.typeId.toString() &&
      !d.template_deployment_id &&
      d.agent_mode === target.mode &&
      d.target.provider === target.provider &&
      (d.environment ?? target.environment) === target.environment,
  );
  return { current: rows && (rows.find((d) => d.computeNodeId) ?? rows[0] ?? null), reading: false };
}
