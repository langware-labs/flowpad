import { Trans, useLingui } from '@lingui/react/macro';
import type { PendingUpgrade } from '@sdk';
import { Loader2 } from 'lucide-react';

/** The update a deployment is waiting for or taking: which version, and what it waits for. */
export function DeploymentUpgrade({ upgrade }: { upgrade: PendingUpgrade }) {
  const { t } = useLingui();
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
        <Trans>
          {version} runs once the agent has been quiet for 10 minutes, or sooner if its machine goes to sleep. To run it
          sooner, open Settings, check Update now and press Update.
        </Trans>
      )}
    </div>
  );
}
