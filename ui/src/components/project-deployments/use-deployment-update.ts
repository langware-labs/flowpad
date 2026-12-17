import { useLingui } from '@lingui/react/macro';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import { dataContext, type Deployment, type IDeployment, type LocalVersion } from '@sdk';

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
        return await deployment.update(source);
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

/** What this computer has that the deployment's machine does not run; null until known, and on the hub. */
export function useLocalVersion(deployment: Deployment): LocalVersion | null {
  const { data } = useQuery({
    queryKey: [
      'deployment-local-version',
      deployment.id,
      deployment.source_revision,
      deployment.pending_upgrade?.commit,
    ],
    queryFn: () => deployment.localVersion(),
    enabled: !deployment.isLocal && dataContext.caps.localFiles,
    refetchOnWindowFocus: true,
  });
  return data ?? null;
}
