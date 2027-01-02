import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { NeedsYouMark, statusFamily, toplog, type AgenticProcess } from '@sdk';
import { describeToolInput } from '@src/components/flowdata-renderer/ToolCallMessageComponent';
import { isOnNeedsYou } from '@src/store/session-queries';
import { RemindButton, RemindForm } from './NeedsYouRemind';
import { ToneButton } from './ToneButton';
import { useReminderOf } from './use-needs-you';

/** toplog `needs_you`: every click on a session that needs its person, and its outcome when it fails. */
export async function traceNeedsYou(process: AgenticProcess, what: string, run: () => Promise<unknown>): Promise<void> {
  const id = String(process.id).slice(0, 8);
  toplog.log('needs_you', `click ${what} process=${id} status=${process.status}`);
  try {
    await run();
  } catch (err) {
    toplog.log('needs_you', `click ${what} failed process=${id} err=${String(err)}`);
    throw err;
  }
}

export type Question = { question?: string; header?: string; options?: { label: string }[] };

/** The session's line on "Needs you": its recap, else the question, what it asks permission for, the plan's first
 *  line, or the failure. */
export function needsYouLine(p: AgenticProcess): string {
  if (p.recap?.summary) return p.recap.summary;
  const pending = p.pending_user_input;
  if (pending?.kind === 'permission') return describeToolInput(pending) || pending.tool_name;
  if (pending?.tool_name === 'AskUserQuestion') {
    const q = (pending.input?.questions as Question[] | undefined)?.[0];
    return q?.question ?? '';
  }
  if (pending?.tool_name === 'ExitPlanMode' && typeof pending.input?.plan === 'string')
    return pending.input.plan.split('\n')[0];
  // The CLI's own sentence names the failure; on any other status it is an old turn's.
  return statusFamily(p.status) === 'error' ? (p.worker_status_detail ?? '') : '';
}

/** Takes a session off "needs you", in its tab's card. It carries the tab's "Needs you" dot; its tooltip is the
 *  item's line. */
function DismissButton({ process }: { process: AgenticProcess }) {
  const { t } = useLingui();
  const what = needsYouLine(process);
  return (
    <ToneButton
      tone="dismiss"
      title={what ? t`Dismiss: ${what}` : t`Dismiss: take this off the list`}
      onClick={() => void traceNeedsYou(process, 'dismiss', () => process.dismiss()).catch(() => undefined)}
      data-testid="needs-you-dismiss"
    >
      <span aria-hidden className="h-2 w-2 rounded-full bg-blue-600 ring-1 ring-white" />
      {t`Dismiss`}
    </ToneButton>
  );
}

/** "Needs you" in the session's tab card: Dismiss, and the clock that opens the reminder form under it. Off the list,
 *  only the clock of a reminder that waits. */
export function NeedsYouCardActions({ process }: { process: AgenticProcess }) {
  const [reminding, setReminding] = useState(false);
  const target = String(process.typeId);
  const reminder = useReminderOf(target);
  const listed = isOnNeedsYou(process);
  if (!listed && !reminder) return null;
  const set = (at: Date, prompt: string) =>
    NeedsYouMark.remind({ target, name: process.displayName || process.name || '', at, prompt });
  const close = () => setReminding(false);
  return (
    <div className="text-xs" data-testid="tab-needs-you-actions">
      <div className="flex items-center gap-2">
        {listed && <DismissButton process={process} />}
        {!process.hub_route && <RemindButton reminder={reminder} onClick={() => setReminding(true)} />}
      </div>
      {reminding && <RemindForm reminder={reminder} onSave={reminder?.change ?? set} onBack={close} onDone={close} />}
    </div>
  );
}
