/**
 * Share a shared deployment: the people added talk to the same agent, on its one machine. A private one, where each
 * person gets a machine of their own, is shared in `ShareDeploymentDialog`.
 */
import type { Deployment } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { useState } from 'react';

import { Button } from '@src/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@src/components/ui/dialog';

import { SharePeople } from './SharePeople';

export function SharePeopleDialog({ deployment, onClose }: { deployment: Deployment; onClose: () => void }) {
  const { t } = useLingui();
  const [picking, setPicking] = useState(false);

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg" data-testid="share-people-dialog">
        <DialogHeader>
          <DialogTitle>
            <Trans>Share {deployment.name}</Trans>
          </DialogTitle>
          <DialogDescription>
            <Trans>
              Everyone you add works with the same agent, on the same machine. To talk to it, they start a new
              conversation and pick {deployment.name}.
            </Trans>
          </DialogDescription>
        </DialogHeader>
        <SharePeople deployment={deployment} onPicking={setPicking} />
        <DialogFooter>
          <Button
            size="sm"
            disabled={picking}
            title={picking ? t`Add the people you picked, or remove them` : undefined}
            onClick={onClose}
            data-testid="share-people-done"
          >
            <Trans>Done</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
