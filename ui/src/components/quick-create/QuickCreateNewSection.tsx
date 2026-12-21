import { lazy, Suspense, useState } from 'react';
import { Plus } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Button } from '@src/components/ui/button';

// Keep the quick-create modal and its 15 create-dialog subtrees off the Home
// route's module graph until the user actually clicks "+" (same gate pattern as
// App.tsx's SpotlightGate / AskModalGate).
const LazyQuickCreateModalHost = lazy(() =>
  import('./QuickCreateModal').then((m) => ({ default: m.QuickCreateModalHost })),
);

/** The homes' "New" — one button opening the full create menu; its project chip picks the target. */
export function QuickCreateNewSection({ testId }: { testId: string }) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  const [activated, setActivated] = useState(false);
  return (
    <section className="self-start text-start">
      <h3 className="mb-2 text-sm font-semibold">
        <Trans>New</Trans>
      </h3>
      <Button
        variant="outline"
        size="icon"
        aria-label={t`Create new`}
        data-testid={testId}
        onClick={() => {
          setActivated(true);
          setOpen(true);
        }}
      >
        <Plus className="size-5" />
      </Button>
      {activated && (
        <Suspense fallback={null}>
          <LazyQuickCreateModalHost open={open} onOpenChange={setOpen} showAddExisting allUserTypes />
        </Suspense>
      )}
    </section>
  );
}
