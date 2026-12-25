import { useLingui } from '@lingui/react/macro';
import { toplog, type AgenticProcess } from '@sdk';
import { Button } from '@src/components/ui/button';
import { COMPACT } from './NeedsYouRemind';

/** toplog `needs_you`: every click on a session that needs its person, and its outcome when it fails. */
export function traceNeedsYou(process: AgenticProcess, what: string, run: () => Promise<unknown>) {
  const id = String(process.id).slice(0, 8);
  toplog.log('needs_you', `click ${what} process=${id} status=${process.status}`);
  void run().catch((err) => toplog.log('needs_you', `click ${what} failed process=${id} err=${String(err)}`));
}

/** Takes a session off "Needs you": on its menu row, and on its tab's card. */
export function DismissButton({ process }: { process: AgenticProcess }) {
  const { t } = useLingui();
  return (
    <Button
      size="sm"
      className={`${COMPACT} shrink-0 bg-green-600 text-white hover:bg-green-500 active:bg-green-700`}
      title={t`Dismiss: take this off the list`}
      onClick={() => traceNeedsYou(process, 'dismiss', () => process.dismiss())}
      data-testid="needs-you-dismiss"
    >
      {t`Dismiss`}
    </Button>
  );
}
