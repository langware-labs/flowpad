import { useLingui } from '@lingui/react/macro';
import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import type { Deployment } from '@sdk';

import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';

/** A deployment read on the hub, which this computer holds no row of. */
export const hubDeploymentKey = (deploymentId: string) => ['hub-deployment', deploymentId];

/** Ask for a deployment's update, and say so when it fails. `update` answers whether it was taken. */
export function useDeploymentUpdate(deployment: Deployment) {
  const { t } = useLingui();
  const queryClient = useQueryClient();
  const [updating, setUpdating] = useState(false);

  const update = useCallback(
    async (source: Parameters<Deployment['update']>[0]): Promise<boolean> => {
      setUpdating(true);
      try {
        await deployment.update(source);
        return true;
      } catch (e) {
        const failure = t`Could not update the deployment`;
        notify.error({ title: failure, message: errorMessage(e, failure), forceToast: true });
        return false;
      } finally {
        setUpdating(false);
        void queryClient.invalidateQueries({ queryKey: hubDeploymentKey(deployment.id) });
      }
    },
    [deployment, queryClient, t],
  );
  return { update, updating };
}
