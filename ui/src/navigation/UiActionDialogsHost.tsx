import { useEffect, useState } from 'react';

import { notify } from '@src/notifications';
import { useProjectOpener } from '@src/components/open-project-component/use-open-project';
import { useQuickCreatePick } from '@src/components/quick-create/QuickCreatePanel';
import { QuickCreateModal } from '@src/components/quick-create/QuickCreateModal';

const QUICK_CREATE_TYPES = [
  'agent',
  'skill',
  'subagent',
  'dynamic_workflow',
  'task',
  'markdown',
  'chart',
  'mcp',
  'credential',
];
const quickCreateId = (type: string) => `quick-create-${type.replace(/_/g, '-')}`;

export interface UiActionDialogsHostProps {
  pendingAction: { id: string; seq: number } | null;
  onConsumed: (seq: number) => void;
}

/**
 * Lazy-loaded dialog host for `UiActionRoot`. Mounted on the first hosted UI
 * action request so quick-create / new-conversation / dependency dialogs stay
 * off the critical boot graph.
 */
export function UiActionDialogsHost({ pendingAction, onConsumed }: UiActionDialogsHostProps) {
  const { panelProps, dialogs, openSource } = useQuickCreatePick();
  const { openProjectFolder } = useProjectOpener({ onError: (message) => notify.error({ title: message }) });
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    if (!pendingAction) return;
    const handlers: Record<string, () => unknown> = {
      ...Object.fromEntries(QUICK_CREATE_TYPES.map((type) => [quickCreateId(type), () => panelProps.onPick(type)])),
      'quick-create-modal': () => setMenuOpen(true),
      'new-project-dialog': panelProps.onNewProject,
      'new-project-from-git': panelProps.onNewProjectFromGit,
      'open-folder': () => openProjectFolder(),
      'add-dependency': openSource,
      'new-conversation-dialog': panelProps.onNewMessage,
      'add-help-desk': panelProps.onAddHelpdesk,
    };
    onConsumed(pendingAction.seq);
    handlers[pendingAction.id]?.();
  }, [pendingAction, onConsumed, panelProps, openProjectFolder, openSource]);

  return (
    <>
      {dialogs}
      <QuickCreateModal open={menuOpen} onOpenChange={setMenuOpen} panelProps={panelProps} />
    </>
  );
}
