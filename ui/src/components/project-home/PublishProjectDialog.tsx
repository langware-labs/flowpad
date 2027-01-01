import { useEffect, useState } from 'react';
import { Trans } from '@lingui/react/macro';
import type { Project } from '@sdk';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@src/components/ui/dialog';
import { useEntity } from '@src/hooks/entity-hooks';
import { ProjectCloudLinkButton } from './ProjectCloudLinkButton';

interface PublishProjectDialogProps {
  project: Project;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The Project is published while the popup is open — the caller carries on
   *  with what the popup stood in front of (the invite). Without it the popup
   *  just closes. */
  onPublished?: () => void;
}

/**
 * Shown INSTEAD of an invite surface while a Project has no hub row.
 *
 * Inviting is a membership grant on that row (`Project.share(users)` → the
 * `members` action), so until the Project is published there is nothing to
 * grant on. Publishing is its own step with its own checks, owned by
 * `ProjectCloudLinkButton`; this only puts it in front of the invite. Closes
 * itself once the Project is published and hands back to the caller (`onPublished`),
 * which opens the invite the person was making. `remote` alone does not say so: it
 * flips before the share has settled, and a failed share leaves the popup open.
 */
export function PublishProjectDialog({ project, open, onOpenChange, onPublished }: PublishProjectDialogProps) {
  // Live row, not the prop: publishing flips `remote` through the store.
  const { data } = useEntity<Project>(project.typeId);
  const live = data ?? project;
  const [unfinished, setUnfinished] = useState(false);
  const published = live.remote === true && !unfinished;
  const name = live.displayName || live.name || 'this project';

  useEffect(() => {
    if (!open || !published) return;
    if (onPublished) onPublished();
    else onOpenChange(false);
  }, [open, published, onOpenChange, onPublished]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="publish-project-dialog">
        <DialogHeader>
          <DialogTitle>
            <Trans>Project not published</Trans>
          </DialogTitle>
          <DialogDescription>
            <Trans>Publish {name} to the cloud before inviting people — invitees get the project from there.</Trans>
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <ProjectCloudLinkButton project={live} onUnfinishedChange={setUnfinished} />
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
