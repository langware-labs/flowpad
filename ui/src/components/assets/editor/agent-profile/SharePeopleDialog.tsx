/**
 * Share a shared deployment: the people added talk to the same agent, on its one machine. A private one, where each
 * person gets a machine of their own, is shared in `ShareDeploymentDialog`.
 */
import { ComputeProviderType, type Deployment } from '@sdk';
import { Trans } from '@lingui/react/macro';

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@src/components/ui/dialog';

import { SharePeople, SharePeopleDone } from './SharePeople';
import { useSharePeople } from './use-share-people';

export function SharePeopleDialog({ deployment, onClose }: { deployment: Deployment; onClose: () => void }) {
  const people = useSharePeople(deployment);
  const onOwnMachine = deployment.target.provider === (ComputeProviderType.USER_MACHINE as string);

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg" data-testid="share-people-dialog">
        <DialogHeader>
          <DialogTitle>
            <Trans>Share {deployment.name}</Trans>
          </DialogTitle>
          <DialogDescription>
            <Trans>
              Everyone you add works with the same agent, on the same machine. Their invitation opens a conversation
              with it.
            </Trans>
            {onOwnMachine && (
              <>
                {' '}
                <Trans>It runs on your own machine.</Trans>
              </>
            )}
          </DialogDescription>
        </DialogHeader>
        <SharePeople people={people} />
        <DialogFooter>
          <SharePeopleDone people={people} onClose={onClose} />
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
