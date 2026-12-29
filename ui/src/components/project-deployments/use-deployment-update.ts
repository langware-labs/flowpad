import { useLingui } from '@lingui/react/macro';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useState } from 'react';
import { AgentMode, dataContext, type Deployment, type IDeployment, type LocalVersion } from '@sdk';

import { withVersionChoice } from '@src/components/version-choice/version-choice';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';

/** A deployment read on the hub, which this computer holds no row of. */
export const hubDeploymentKey = (deploymentId: string) => ['hub-deployment', deploymentId];

/** Ask for a deployment's update, and say so when it fails. `update` answers the row, null when it failed. */
export function useDeploymentUpdate(deployment: Deployment) {
  const { t } = useLingui();
  const queryClient = useQueryClient();
  const [updating, setUpdating] = useState(false);

  const update = useCallback(
    async (source: Parameters<Deployment['update']>[0]): Promise<Partial<IDeployment> | null> => {
      setUpdating(true);
      try {
        return await withVersionChoice(() => deployment.update(source));
      } catch (e) {
        const failure = t`Could not update the deployment`;
        notify.error({ title: failure, message: errorMessage(e, failure), forceToast: true });
        return null;
      } finally {
        setUpdating(false);
        void queryClient.invalidateQueries({ queryKey: hubDeploymentKey(deployment.id) });
      }
    },
    [deployment, queryClient, t],
  );
  return { update, updating };
}

/** Whether an update has one machine to bring. A private deployment has none: each person's machine starts on the
 *  version published last, so publishing again is what brings a new one. */
export const takesUpdates = (deployment: Deployment): boolean =>
  !deployment.isLocal && deployment.agent_mode !== AgentMode.Private;

/** Every deployment's local-version read: invalidated when the agent's files change. */
export const LOCAL_VERSION_KEY = ['deployment-local-version'];

const localVersionQuery = (deployment: Deployment) => ({
  queryKey: [...LOCAL_VERSION_KEY, deployment.id, deployment.source_revision, deployment.pending_upgrade?.commit],
  queryFn: () => deployment.localVersion(),
  enabled: takesUpdates(deployment) && dataContext.caps.localFiles,
  refetchOnWindowFocus: true,
});

/** What this computer has that the deployment's machine does not run; null until known, and on the hub. */
export function useLocalVersion(deployment: Deployment): LocalVersion | null {
  return useQuery(localVersionQuery(deployment)).data ?? null;
}

export enum UpdateState {
  /** Nothing here that its machine does not run, or not known. */
  Current = 'current',
  /** This computer has a newer version: one press brings it. */
  Behind = 'behind',
  /** A version is on its way. */
  Running = 'running',
}

function updateState(deployment: Deployment, local: LocalVersion | null): UpdateState {
  if (!takesUpdates(deployment)) return UpdateState.Current;
  const upgrade = deployment.pending_upgrade;
  if (upgrade?.now || upgrade?.started_at) return UpdateState.Running;
  // It runs nothing yet (a first deploy on its way): that deploy brings the version.
  if (!deployment.source_revision) return UpdateState.Current;
  return upgrade || (local && (local.newer || local.uncommitted || local.unpushed))
    ? UpdateState.Behind
    : UpdateState.Current;
}

/** Where each deployment stands against this computer, in order. */
export function useUpdateStates(deployments: Deployment[]): UpdateState[] {
  const reads = useQueries({ queries: deployments.map(localVersionQuery) });
  return deployments.map((deployment, i) => updateState(deployment, reads[i].data ?? null));
}

/** Where this computer stands against a deployment's machine, and the one way an update takes what it has. */
export function useUpdateSource(deployment: Deployment) {
  const local = useLocalVersion(deployment);
  const waiting = deployment.pending_upgrade;
  /** Files and commits an update commits and pushes first. */
  const changes = (local?.uncommitted ?? 0) + (local?.unpushed ?? 0);
  const newer = changes > 0 || (!!local?.newer && (!local.commit || local.commit !== waiting?.commit));
  /** What to ask for: this computer's version, else (`now`) the upgrade that already waits. */
  const source = (now: boolean) => ({
    ...(newer ? { publish: true, ...(changes > 0 ? { commitChanges: true } : {}) } : {}),
    ...(now ? { now, ...(newer || !waiting ? {} : { sendId: waiting.send_id }) } : {}),
  });
  return { local, changes, newer, source };
}

/** What an update does beyond updating, said on its button. */
export function useCommitsNotice(deployment: Deployment): string | undefined {
  const { t } = useLingui();
  const { local, changes } = useUpdateSource(deployment);
  return local?.commit && changes > 0 ? t`Also commits and pushes your changes` : undefined;
}

/**
 * Update in one press, with nothing to choose: this computer's version, its uncommitted work too, on the same machine
 * with the same settings, as soon as the agent finishes the answer it is giving.
 */
export function useUpdateInOnePress(deployment: Deployment) {
  const { update, updating } = useDeploymentUpdate(deployment);
  const { newer, source } = useUpdateSource(deployment);
  const [state] = useUpdateStates([deployment]);
  // Taken on, and the row that says so has not come back yet.
  const [asked, setAsked] = useState(false);
  useEffect(() => setAsked(false), [deployment.pending_upgrade, deployment.source_revision]);

  const press = async () => {
    // Behind with nothing known to be newer here and nothing waiting: publish what this computer has.
    const answer = await update({ ...(newer || deployment.pending_upgrade ? {} : { publish: true }), ...source(true) });
    setAsked(!!answer?.pending_upgrade);
  };
  return { state: updating || asked ? UpdateState.Running : state, press };
}
