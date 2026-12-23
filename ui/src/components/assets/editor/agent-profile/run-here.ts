import { Agent, Deployment, Project, type ProjectDeployResult } from '@sdk';

type DeployArgs = Parameters<Project['deploy']>[0];

/** Deploy the agent's project. Asked by id: the agent page does not hold the project's row. */
export function deployAgentProject(agent: Agent, args: DeployArgs): Promise<ProjectDeployResult> {
  const id = agent.project_id!;
  // The cached project when there is one: a bare `new Project({ id })` replaces it in the cache, name and all.
  return (Project.getByIdFromCache<Project>(id) ?? new Project({ id })).deploy(args);
}

/** Run the agent on this computer: its project's one local deployment, with the agent as its main one. */
export async function runAgentHere(agent: Agent): Promise<Deployment | null> {
  const { deployment } = await deployAgentProject(agent, {
    provider: 'local',
    mainAgentId: `${Agent.type}-${agent.id}`,
  });
  return deployment ? new Deployment(deployment) : null;
}
