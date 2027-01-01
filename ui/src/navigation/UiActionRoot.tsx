/**
 * The app-level half of the UI actions (`ui-actions.ts`): it hands the handlers what only the
 * React tree has (navigation, the theme), and hosts the dialogs that are not tied to one screen --
 * create an asset, a project, a conversation, add a dependency or a help desk, the quick create
 * menu -- so a request for one opens over whatever page is showing. Mounted once, in `App`.
 */

import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { useTheme } from 'next-themes';

import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { setUiActionHost, useUiActionRequest } from '@src/navigation/ui-actions';

const UiActionDialogsHost = lazy(() =>
  import('./UiActionDialogsHost').then((m) => ({ default: m.UiActionDialogsHost })),
);

/** The asset types a `quick-create-<type>` action opens the create dialog for (`dynamic-workflow`
 *  in the id is `dynamic_workflow` here). */
const QUICK_CREATE_TYPES = ['agent', 'skill', 'subagent', 'dynamic_workflow', 'task', 'markdown', 'chart', 'mcp', 'credential'];
const quickCreateId = (type: string) => `quick-create-${type.replace(/_/g, '-')}`;

const HOSTED = [
  ...QUICK_CREATE_TYPES.map(quickCreateId),
  'quick-create-modal',
  'new-project-dialog',
  'new-project-from-git',
  'open-folder',
  'add-dependency',
  'new-conversation-dialog',
  'add-help-desk',
];

export function UiActionRoot() {
  const { navigation } = useDockNavigation();
  const { resolvedTheme, setTheme } = useTheme();
  const [activated, setActivated] = useState(false);
  const [pendingAction, setPendingAction] = useState<{ id: string; seq: number } | null>(null);
  const seqRef = useRef(0);

  useEffect(() => {
    setUiActionHost({ navigation, toggleTheme: () => setTheme(resolvedTheme === 'dark' ? 'light' : 'dark') });
    return () => setUiActionHost(null);
  }, [navigation, resolvedTheme, setTheme]);

  useUiActionRequest(HOSTED, (id) => {
    setActivated(true);
    setPendingAction({ id, seq: ++seqRef.current });
  });

  const handleConsumed = useCallback((seq: number) => {
    setPendingAction((cur) => (cur?.seq === seq ? null : cur));
  }, []);

  if (!activated) return null;

  return (
    <Suspense fallback={null}>
      <UiActionDialogsHost pendingAction={pendingAction} onConsumed={handleConsumed} />
    </Suspense>
  );
}
