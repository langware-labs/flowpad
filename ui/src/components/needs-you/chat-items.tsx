import { useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';
import {
  type AgenticProcess,
  isInterrupted,
  isSessionError,
  isTurnError,
  NeedsYouMark,
  SessionStatus,
  statusFamily,
  WORKER_STATUS_LABEL,
} from '@sdk';
import { sessionStatusConfig } from '@src/components/agentic-progress/shared/status-indicator';
import { APPROVE_PLAN_PROMPT } from '@src/components/terminal/interactive-terminal/chat-plan-mode-context';
import { cn } from '@src/lib/utils';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { useNeedsYouSessions } from '@src/store/session-queries';
import { formatTimeAgoShort } from '@src/utils/format-time-ago';
import type { NeedsYouAnswer, NeedsYouItem } from './item';
import { needsYouLine, traceNeedsYou, type Question } from './NeedsYouDismiss';

/** Most urgent first: a reminder that just fired, a question, then a session that is down, a failed turn, then finished results. */
function rank(status: string, remindDue?: boolean): number {
  if (remindDue) return -1;
  if (statusFamily(status) === 'waiting') return 0;
  if (isSessionError(status)) return 1;
  if (isTurnError(status)) return 2;
  if (isInterrupted(status)) return 3;
  return 4;
}

export function sortNeedsYou(sessions: AgenticProcess[]): AgenticProcess[] {
  return sessions
    .map((p) => ({ p, rank: rank(p.status, p.remind_due), at: Date.parse(String(p.updated_date)) || 0 }))
    .sort((a, b) => a.rank - b.rank || a.at - b.at)
    .map(({ p }) => p);
}

/**
 * The sessions that wait for their person, from every project (the backend's `needs_you` flag): the actions a
 * session's status allows, then its recap's suggestions. What a session needs, and its recap, are the backend's.
 */
export function useChatItems(now: Date): NeedsYouItem[] {
  const { t } = useLingui();
  const navigation = useNavigationActions();
  const sessions = useNeedsYouSessions();

  return useMemo(() => {
    const itemOf = (process: AgenticProcess): NeedsYouItem => {
      const { status, recap } = process;
      const name = process.displayName || process.name || '';
      const trace = (what: string, run: () => Promise<unknown>) => traceNeedsYou(process, what, run);
      const open = () => void trace('open', () => navigation.openShellProcess(process.id)).catch(() => undefined);
      const send = (text: string) => () => trace(`send "${text.slice(0, 40)}"`, () => process.prompt(text));
      /** A suggestion or a typed reply is a fast prompt: it is sent, and the item leaves the list at once. */
      const leaveWith = (text: string) =>
        trace(`reply "${text.slice(0, 40)}"`, async () => {
          // A crashed session takes no prompt until it is started again; if that fails the item stays.
          if (status === SessionStatus.ERROR_CRASHED) await process.restart();
          await process.dismiss();
          await process.promptOrEnqueue(text);
        });
      const restart = () => trace('restart', () => process.restart());

      const answers: NeedsYouAnswer[] = [];
      const chat = !process.pty_mode;
      if (status === SessionStatus.WAITING_QUESTION && chat) {
        const question = (process.pending_user_input?.input?.questions as Question[] | undefined)?.[0];
        for (const { label } of question?.options ?? []) {
          answers.push({ label, title: t`Answer the question with this option`, run: send(label) });
        }
      } else if (status === SessionStatus.WAITING_PLAN && chat) {
        answers.push({
          label: t`Approve`,
          title: t`Approve the plan: the agent starts carrying it out`,
          run: send(APPROVE_PLAN_PROMPT),
        });
      } else if (status === 'error.turn.refused') {
        // Sent again as it is, it is refused again: the way on is other words.
        answers.push({
          label: t`Rephrase`,
          title: t`The model declined this request: write it another way`,
        });
      } else if (isTurnError(status) || isInterrupted(status)) {
        answers.push({
          label: isInterrupted(status) ? t`Continue` : t`Retry`,
          title: isInterrupted(status) ? t`Tell the agent to pick up where it stopped` : t`Send the turn again`,
          run: send('Continue.'),
        });
        // The recap judged a timed-out turn really stuck: a fresh worker is the way out.
        if (recap?.verdict === 'stuck') {
          answers.push({
            label: t`Restart session`,
            title: t`Start the session again; its conversation is kept`,
            run: restart,
          });
        }
      } else if (status === SessionStatus.ERROR_CRASHED) {
        answers.push({
          label: t`Restart`,
          title: t`Start the session again; its conversation is kept`,
          run: restart,
        });
      } else if (isSessionError(status)) {
        answers.push({
          label: t`Fix`,
          title: t`Open the session to fix what stops it from starting`,
          run: () => Promise.resolve(open()),
        });
      }
      // A suggestion that only repeats an answer already offered as a button adds nothing.
      const offered = new Set(answers.map(({ label }) => label.toLowerCase()));
      for (const { label, description } of recap?.suggestions ?? []) {
        if (!offered.has(label.toLowerCase()))
          answers.push({ label, title: description, run: () => leaveWith(description) });
      }

      const look = sessionStatusConfig(status);
      const Icon = look.icon;
      const worker = process.workerStatus ? (WORKER_STATUS_LABEL[process.workerStatus] ?? process.workerStatus) : '';
      const tip = [look.label, worker && t`Worker: ${worker}`, process.worker_status_detail].filter(Boolean).join('\n');
      return {
        key: String(process.id),
        mark: (
          <span className="flex" title={tip} data-status={status}>
            <Icon className={cn('h-3.5 w-3.5', look.color, look.animate && 'animate-spin')} />
          </span>
        ),
        projectId: process.project_id,
        name,
        line: needsYouLine(process) || look.label,
        when: formatTimeAgoShort(process.updated_date),
        open,
        answers,
        // A permission prompt is answered in its terminal: words sent there would press one of its keys.
        reply: status === SessionStatus.WAITING_PERMISSION ? undefined : leaveWith,
        later: process.hub_route
          ? undefined
          : (at) => trace('later', () => NeedsYouMark.remind({ target: String(process.typeId), name, at })),
        dismiss: () => trace('dismiss', () => process.dismiss()),
      };
    };
    return sortNeedsYou(sessions).map(itemOf);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `now`: the ages are read again every minute
  }, [sessions, navigation, t, now]);
}
