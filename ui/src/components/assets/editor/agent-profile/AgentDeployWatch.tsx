import { Project, TypeId, type Agent } from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { useMemo } from 'react';

import { useDeployProgress } from '@src/components/project-deployments/ProjectDeploymentsPage';

/**
 * A deploy launched from the agent page runs on after its dialog closed: refresh *reload*'s list, and say if it
 * fails. The page mounts it outside its tabs, so it listens whichever tab is shown.
 */
export function AgentDeployWatch({ agent, reload }: { agent: Agent; reload: () => Promise<void> }) {
  const projectTypeId = useMemo(
    () => (agent.project_id ? new TypeId(Project.type, agent.project_id) : null),
    [agent.project_id],
  );
  const { data: project } = useEntity<Project>(projectTypeId);
  return project ? <DeployProgress project={project} reload={reload} /> : null;
}

function DeployProgress({ project, reload }: { project: Project; reload: () => Promise<void> }) {
  useDeployProgress(project, reload);
  return null;
}
