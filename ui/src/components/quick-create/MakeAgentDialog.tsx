import { Trans } from '@lingui/react/macro';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { type DeskSetup, FirstAgentCard } from '@src/pages/hub-home/first-agent/FirstAgentCard';

/** New → Agent: the "make an agent" wizard, in a dialog. Custom Setup leaves it for the plain agent form. A help desk's
 * Support agent / Team agent row opens the same wizard on that desk (``desk``). */
export function MakeAgentDialog({
  open,
  onOpenChange,
  onCustomSetup,
  desk,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCustomSetup?: () => void;
  desk?: DeskSetup;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-3xl" data-testid="make-agent-dialog">
        <DialogHeader className="sr-only">
          <DialogTitle>
            <Trans>Make an agent</Trans>
          </DialogTitle>
          <DialogDescription>
            <Trans>Pick where you will talk to it, describe it, and launch it.</Trans>
          </DialogDescription>
        </DialogHeader>
        {/* Mounted only while open: leaving before the agent is live removes what the wizard started. */}
        {open && <FirstAgentCard onCustomSetup={desk ? undefined : onCustomSetup} desk={desk} />}
      </DialogContent>
    </Dialog>
  );
}
