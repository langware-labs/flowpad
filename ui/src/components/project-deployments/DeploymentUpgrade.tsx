import { Trans, useLingui } from '@lingui/react/macro';
import type { Deployment, PendingUpgrade } from '@sdk';
import { Loader2 } from 'lucide-react';

import { Button } from '@src/components/ui/button';
import { useDeploymentUpdate } from './use-deployment-update';

/** The update a deployment is waiting for or taking: which version, what it waits for, and Update now. */
export function DeploymentUpgrade({ deployment, upgrade }: { deployment: Deployment; upgrade: PendingUpgrade }) {
  const { t } = useLingui();
  const { update, updating } = useDeploymentUpdate(deployment);
  const number = upgrade.version?.number;
  const commit = upgrade.commit.slice(0, 8);
  const version = number ? t`Version ${number} (${commit})` : t`The new version`;

  return (
    <div
      className="flex flex-wrap items-center gap-3 border-b px-6 py-2 text-sm text-muted-foreground"
      role="status"
      data-testid="deployment-upgrade"
    >
      {upgrade.started_at ? (
        <>
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          <Trans>{version} is being installed and checked. New messages are answered when it ends.</Trans>
        </>
      ) : upgrade.now ? (
        <Trans>{version} runs as soon as the agent finishes its answer.</Trans>
      ) : (
        <>
          <Trans>
            {version} runs once the agent has been quiet for 10 minutes, or sooner if its machine goes to sleep.
          </Trans>
          <Button
            size="sm"
            variant="outline"
            className="h-7"
            disabled={updating}
            onClick={() => void update({ now: true, sendId: upgrade.send_id })}
            data-testid="deployment-update-now"
          >
            {updating && <Loader2 className="me-1 h-3 w-3 animate-spin" />}
            <Trans>Update now</Trans>
          </Button>
        </>
      )}
    </div>
  );
}
