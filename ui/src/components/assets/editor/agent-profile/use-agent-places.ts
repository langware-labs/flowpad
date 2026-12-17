import { useMemo } from 'react';
import { Deployment, type Agent, type TypeId, AgentMode } from '@sdk';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';

/** One place an agent answers on: a deployment whose main agent it is. */
export interface AgentPlace {
  deployment: Deployment;
  /** This computer's own deployment. */
  is_local: boolean;
}

/**
 * The deployments an agent is the main agent of — this computer first — for every view that shows where it
 * runs (the Deployments links, the Schedules section, a schedule's "Runs on"). A live query on
 * `main_agent_id`, so a deploy, pause or delete anywhere lands here without a reload.
 */
export function useAgentPlaces(agent: Agent | TypeId | null | undefined): {
  places: AgentPlace[] | null;
  /** The read answered, with the places or with an error: `places` stays `null` after a failed read. */
  settled: boolean;
  reload: () => Promise<void>;
} {
  const agentId = agent?.id ?? null;
  const request = useMemo(() => Deployment.forMainAgentQuery(agentId ?? ''), [agentId]);
  const { data, isError, refetch } = useEntitiesQuery<Deployment>(request, { enabled: !!agentId });
  const places = useMemo(
    () =>
      data
        ? data
            .map((deployment) => ({ deployment, is_local: deployment.isLocal }))
            .sort((a, b) => Number(b.is_local) - Number(a.is_local))
        : null,
    [data],
  );
  return { places, settled: places !== null || isError, reload: refetch };
}

/**
 * An invite (public) deployment: the agent's public template or a visitor's box placed under it. They are shown
 * by the invite section (`AgentAutoLaunchTab`), never as plain places: the template has no machine of its own.
 */
export function isPublicPlace(deployment: { agent_mode?: AgentMode; template_deployment_id?: string | null }): boolean {
  return deployment.agent_mode === AgentMode.Public || !!deployment.template_deployment_id;
}
