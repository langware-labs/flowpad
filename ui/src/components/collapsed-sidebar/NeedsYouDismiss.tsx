import { useLingui } from '@lingui/react/macro';
import { statusFamily, toplog, type AgenticProcess } from '@sdk';
import { Button } from '@src/components/ui/button';
import { COMPACT } from './NeedsYouRemind';

/** toplog `needs_you`: every click on a session that needs its person, and its outcome when it fails. */
export function traceNeedsYou(process: AgenticProcess, what: string, run: () => Promise<unknown>) {
  const id = String(process.id).slice(0, 8);
  toplog.log('needs_you', `click ${what} process=${id} status=${process.status}`);
  void run().catch((err) => toplog.log('needs_you', `click ${what} failed process=${id} err=${String(err)}`));
}

export type Question = { question?: string; header?: string; options?: { label: string }[] };

/** The session's line on "Needs you": its recap, else the question, the plan's first line, or the failure. */
export function needsYouLine(p: AgenticProcess): string {
  if (p.recap?.summary) return p.recap.summary;
  const pending = p.pending_user_input;
  if (pending?.tool_name === 'AskUserQuestion') {
    const q = (pending.input?.questions as Question[] | undefined)?.[0];
    return q?.question ?? '';
  }
  if (pending?.tool_name === 'ExitPlanMode' && typeof pending.input?.plan === 'string') return pending.input.plan.split('\n')[0];
  // The CLI's own sentence names the failure; on any other status it is an old turn's.
  return statusFamily(p.status) === 'error' ? (p.worker_status_detail ?? '') : '';
}

/** Takes a session off "Needs you": on its menu row, and in the session's own top bar. Its tooltip is the item's line. */
export function DismissButton({ process }: { process: AgenticProcess }) {
  const { t } = useLingui();
  const what = needsYouLine(process);
  return (
    <Button
      size="sm"
      className={`${COMPACT} shrink-0 bg-green-600 text-white hover:bg-green-500 active:bg-green-700`}
      title={what ? t`Dismiss: ${what}` : t`Dismiss: take this off the list`}
      onClick={() => traceNeedsYou(process, 'dismiss', () => process.dismiss())}
      data-testid="needs-you-dismiss"
    >
      {t`Dismiss`}
    </Button>
  );
}
