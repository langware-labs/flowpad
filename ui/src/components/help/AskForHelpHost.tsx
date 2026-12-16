import { lazy, Suspense } from 'react';
import { dataContext } from '@sdk';
import { ErrorBoundary } from '@src/components/error-boundary/error-boundary';
import { useAskForHelpStore } from './ask-for-help-store';

const AskForHelpDialog = lazy(() =>
  import('./AskForHelpDialog').then((m) => ({ default: m.AskForHelpDialog })),
);

/**
 * Ask for help with a draft: a finished "Check first", or a diagnosis on the feed, the diagnoses
 * table or its viewer. Mounted once in `main.tsx`, beside the Diagnose window it follows.
 */
export function AskForHelpHost() {
  const draft = useAskForHelpStore((s) => s.draft);
  const close = useAskForHelpStore((s) => s.close);
  if (!draft) return null;
  // Mounted outside the router, so a dialog chunk that fails to load (e.g. after an app update)
  // must stay local: without a boundary the throw would blank the whole app.
  return (
    <ErrorBoundary key={draft.diagnosisId ?? 'draft'} fallback={null} label="AskForHelpHost">
      <Suspense fallback={null}>
        <AskForHelpDialog
          open
          onOpenChange={(open) => !open && close()}
          projectId={draft.projectId ?? dataContext.project?.id ?? null}
          sessionTypeId={draft.sessionTypeId ?? null}
          origin={draft.origin ?? 'footer'}
          desk={draft.desk ?? null}
          diagnosisId={draft.diagnosisId ?? null}
          initialTitle={draft.title ?? ''}
          initialNotes={draft.notes ?? ''}
          initialFiles={draft.files}
          initialPerson={draft.person ?? null}
        />
      </Suspense>
    </ErrorBoundary>
  );
}
