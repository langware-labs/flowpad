import { type QueryClient, type QueryKey, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';
import { AgentPlugin, type IEntity, type TypeId } from '@sdk';
import { useEntityOps } from '@sdk/react/hooks';

/** What a plugin is made of: a change to one of these can change what its page says. */
const TYPES = [AgentPlugin.type, 'skill', 'subagent', 'command', 'mcp'] as const;

const ofProject = (projectId: string) => ['project-plugins', projectId] as const;
const ofPlugin = (pluginId: string) => ['agent-plugin', pluginId] as const;

/** Everything here is read from the project's files, which change outside the app too: asked again on each visit
 *  and when the person comes back to the window. */
const FRESH = { refetchOnMount: 'always', refetchOnWindowFocus: 'always' } as const;

/** Every page under these keys reads again. A first read still under way may be from before the change, and would
 *  be taken for the answer to it: a release that ended meanwhile stayed "going out". */
async function readAgain(client: QueryClient, ...keys: QueryKey[]): Promise<void> {
  await Promise.all(
    keys.map(async (queryKey) => {
      await client.cancelQueries({ queryKey, predicate: ({ state }) => state.data === undefined });
      await client.invalidateQueries({ queryKey });
    }),
  );
}

/** Ask again when a plugin of the project, or a part it can hold, changes. */
function useLive(projectId: string) {
  const client = useQueryClient();
  const onOp = useCallback(
    (typeId: TypeId, _op: unknown, data: IEntity | undefined) => {
      const from = (data as { project_id?: string | null } | undefined)?.project_id;
      if (typeId.type !== AgentPlugin.type && from && from !== projectId) return;
      void readAgain(client, ofProject(projectId), ['agent-plugin']);
    },
    [client, projectId],
  );
  useEntityOps(TYPES, onOp);
}

/** The plugins a project makes, as rows. */
export function useProjectPlugins(projectId: string) {
  useLive(projectId);
  return useQuery({ queryKey: ofProject(projectId), queryFn: () => AgentPlugin.listForProject(projectId), ...FRESH });
}

/** One plugin's page. */
export function usePluginView(projectId: string, pluginId: string) {
  useLive(projectId);
  return useQuery({
    queryKey: [...ofPlugin(pluginId), 'view'],
    queryFn: () => AgentPlugin.view(pluginId),
    retry: false,
    ...FRESH,
  });
}

export const usePluginChecks = (pluginId: string) =>
  useQuery({ queryKey: [...ofPlugin(pluginId), 'checks'], queryFn: () => AgentPlugin.checks(pluginId), ...FRESH });

export const usePluginTests = (pluginId: string) =>
  useQuery({ queryKey: [...ofPlugin(pluginId), 'tests'], queryFn: () => AgentPlugin.tests(pluginId), ...FRESH });

export const usePluginReleases = (pluginId: string) =>
  useQuery({ queryKey: [...ofPlugin(pluginId), 'releases'], queryFn: () => AgentPlugin.releases(pluginId), ...FRESH });

export const useReleasePlan = (pluginId: string) =>
  useQuery({ queryKey: [...ofPlugin(pluginId), 'plan'], queryFn: () => AgentPlugin.releasePlan(pluginId), ...FRESH });

/** How many people have it in a project; null when nobody can say. */
export const usePeopleUsing = (pluginId: string, enabled: boolean) =>
  useQuery({
    queryKey: [...ofPlugin(pluginId), 'use'],
    queryFn: () => AgentPlugin.peopleUsing(pluginId),
    enabled,
    ...FRESH,
  });

/** After an action: every page of this plugin reads again, without waiting for the news of it. */
export function useRefreshPlugin(projectId: string, pluginId: string) {
  const client = useQueryClient();
  return useCallback(() => readAgain(client, ofPlugin(pluginId), ofProject(projectId)), [client, projectId, pluginId]);
}
