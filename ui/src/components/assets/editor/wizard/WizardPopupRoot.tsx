import { lazy, Suspense } from 'react';
import { useLocation } from 'react-router';

import { useLaunchStore } from '@src/components/task-receive/launch-store';
import { useFirstRunAwaited } from '@src/components/setup-incomplete/first-run-gate';
import { useWizardPopupStore } from './wizard-popup-store';

const WizardPopupHost = lazy(() => import('./WizardPopupHost'));

/** The LLM chooser's own address — a screen that asks its question alone, so nothing is drawn over it. */
const LLM_SETUP_PATH = '/dock/llm-setup';

/**
 * The wizard popup, mounted once at the app root like every other global overlay, so it opens over
 * whatever page is showing and leaves that page exactly as it was.
 */
export function WizardPopupRoot() {
  const open = useWizardPopupStore((s) => s.open);
  const typeId = useWizardPopupStore((s) => s.payload);
  const { pathname } = useLocation();
  // A launch the person asked for is on screen: a popup the app opens by itself (first-run setup
  // on a new install) would cover it — and whatever it has to say — so it waits for the launch.
  // Unless that launch's setup is waiting on it: first-run setup comes before project setup.
  const launching = useLaunchStore((s) => s.open);
  const awaited = useFirstRunAwaited();
  // The chooser takes the screen while it asks; the popup waits and returns when the tab leaves it.
  if (!open || !typeId || (launching && !awaited) || pathname.startsWith(LLM_SETUP_PATH)) return null;
  return (
    <Suspense fallback={null}>
      <WizardPopupHost typeIdStr={typeId} />
    </Suspense>
  );
}
