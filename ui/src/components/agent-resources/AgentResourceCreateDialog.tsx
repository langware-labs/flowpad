import { useState } from 'react';
import { useProject } from '@sdk/react/hooks';
import { useCloudAuthed } from '@src/hooks/use-cloud-authed';
import { QuickCreateDialog } from '@src/components/quick-create/QuickCreateDialog';
import { customDialogFor } from '@src/components/quick-create/registry';

/**
 * Lazy-loaded creation dialog host for the agent-resources sidebar (`+` on MCP
 * servers, Skills, Docs). Keeping this out of `AgentResourcesBody` avoids
 * pulling the QuickCreate panel and every custom create dialog into the agent
 * editor's initial cold load.
 */
export function AgentResourceCreateDialog({ type, onClose }: { type: string; onClose: () => void }) {
  const { project } = useProject();
  const [customSetup, setCustomSetup] = useState(false);
  const typeDialog = customDialogFor(type, useCloudAuthed());
  const CustomDialog = customSetup ? undefined : typeDialog;

  const handleOpenChange = (open: boolean) => {
    if (!open) {
      setCustomSetup(false);
      onClose();
    }
  };

  if (CustomDialog) {
    return (
      <CustomDialog
        open
        onOpenChange={handleOpenChange}
        projectId={project?.id ?? null}
        onCustomSetup={() => setCustomSetup(true)}
      />
    );
  }
  return <QuickCreateDialog open onOpenChange={handleOpenChange} type={type} />;
}
