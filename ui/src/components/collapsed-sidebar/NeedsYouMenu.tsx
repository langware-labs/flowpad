import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ChevronDown, ChevronUp, Pencil, X } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';
import { AgenticProcess, toplog, isSessionError, WORKER_STATUS_LABEL, isInterrupted, isTurnError, SessionStatus, statusFamily } from '@sdk';
import { sessionStatusConfig } from '@src/components/agentic-progress/shared/status-indicator';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { cn } from '@src/lib/utils';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { IconButton } from '@src/components/agent-resources/parts';
import { ProjectChip } from '@src/components/project/ProjectChip';
import { RecapSuggestions, RecapSummary } from '@src/components/session-recap/SessionRecap';
import { APPROVE_PLAN_PROMPT } from '@src/components/terminal/interactive-terminal/chat-plan-mode-context';
import { formatTimeAgoShort } from '@src/utils/format-time-ago';
import { RECENT_SESSIONS, useRecentSessions } from '@src/store/session-queries';
import { COMPACT, RemindButton, RemindForm } from './NeedsYouRemind';

/**
 * "Needs you": every session waiting for its person, from every project (the backend's `needs_you`
 * flag), most urgent first. Each item is its project, status and title, its recap (once the backend
 * wrote one), then the actions that status allows and the recap's suggestions. Renders and calls
 * actions only — what a session needs, and its recap, are decided by the backend.
 */

/** The menu is dense: the shared small button, one row tall. */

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

type Question = { question?: string; header?: string; options?: { label: string }[] };

function detail(p: AgenticProcess): string {
  const pending = p.pending_user_input;
  if (pending?.tool_name === 'AskUserQuestion') {
    const q = (pending.input?.questions as Question[] | undefined)?.[0];
    return q?.question ?? '';
  }
  if (pending?.tool_name === 'ExitPlanMode' && typeof pending.input?.plan === 'string') return pending.input.plan.split('\n')[0];
  // The CLI's own sentence names the failure; on any other status it is an old turn's.
  return statusFamily(p.status) === 'error' ? (p.worker_status_detail ?? '') : '';
}

function NeedsYouItem({ process, onDone }: { process: AgenticProcess; onDone: () => void }) {
  const { t } = useLingui();
  const navigation = useNavigationActions();
  const status = process.status;
  const chat = !process.pty_mode;
  const question = (process.pending_user_input?.input?.questions as Question[] | undefined)?.[0];
  /** The pencil turns the actions line into a reply box; closing the menu drops the draft. */
  const [replying, setReplying] = useState(false);
  const [reply, setReply] = useState('');
  /** The clock turns the summary and the actions line into the reminder form. */
  const [reminding, setReminding] = useState(false);

  /** toplog `needs_you`: every click on an item, and its outcome when it fails. */
  const trace = (what: string, run: () => Promise<unknown>) => {
    const id = String(process.id).slice(0, 8);
    toplog.log('needs_you', `click ${what} process=${id} status=${status}`);
    void run().catch((err) => toplog.log('needs_you', `click ${what} failed process=${id} err=${String(err)}`));
  };
  const open = () =>
    trace('open', () => {
      onDone();
      return navigation.openShellProcess(process.id);
    });
  const send = (text: string) => trace(`send "${text.slice(0, 40)}"`, () => process.prompt(text));
  const dismiss = () => trace('dismiss', () => process.dismiss());
  /** A suggestion or a typed reply is a fast prompt: it is sent, and the item leaves the list at once. */
  const leaveWith = async (text: string) => {
    // A crashed session takes no prompt until it is started again; if that fails the item stays.
    if (status === SessionStatus.ERROR_CRASHED) await process.restart();
    await process.dismiss();
    await process.promptOrEnqueue(text);
  };

  const actions: React.ReactNode[] = [];
  if (status === SessionStatus.WAITING_QUESTION && chat) {
    for (const option of question?.options ?? []) {
      actions.push(
        <Button key={option.label} variant="outline" size="sm" className={COMPACT} title={t`Answer the question with this option`} onClick={() => send(option.label)}>
          {option.label}
        </Button>,
      );
    }
  } else if (status === SessionStatus.WAITING_PLAN && chat) {
    actions.push(
      <Button key="approve" size="sm" className={COMPACT} title={t`Approve the plan: the agent starts carrying it out`} onClick={() => send(APPROVE_PLAN_PROMPT)}>
        {t`Approve`}
      </Button>,
    );
  } else if (status === 'error.turn.refused') {
    // Sent again as it is, it is refused again: the way on is other words.
    actions.push(
      <Button key="rephrase" size="sm" className={COMPACT} title={t`The model declined this request: write it another way`} onClick={() => setReplying(true)}>
        {t`Rephrase`}
      </Button>,
    );
  } else if (isTurnError(status) || isInterrupted(status)) {
    actions.push(
      <Button
        key="continue"
        size="sm"
        className={COMPACT}
        title={isInterrupted(status) ? t`Tell the agent to pick up where it stopped` : t`Send the turn again`}
        onClick={() => send('Continue.')}
      >
        {isInterrupted(status) ? t`Continue` : t`Retry`}
      </Button>,
    );
    // The recap judged a timed-out turn really stuck: a fresh worker is the way out.
    if (process.recap?.verdict === 'stuck') {
      actions.push(
        <Button key="restart" variant="outline" size="sm" className={COMPACT} title={t`Start the session again; its conversation is kept`} onClick={() => trace('restart', () => process.restart())}>
          {t`Restart session`}
        </Button>,
      );
    }
  } else if (status === SessionStatus.ERROR_CRASHED) {
    actions.push(
      <Button key="restart" size="sm" className={COMPACT} title={t`Start the session again; its conversation is kept`} onClick={() => trace('restart', () => process.restart())}>
        {t`Restart`}
      </Button>,
    );
  } else if (isSessionError(status)) {
    actions.push(
      <Button key="fix" size="sm" className={COMPACT} title={t`Open the session to fix what stops it from starting`} onClick={open}>
        {t`Fix`}
      </Button>,
    );
  }
  // A suggestion that only repeats an answer already offered as a button adds nothing.
  const offered = new Set((status === SessionStatus.WAITING_QUESTION && chat ? (question?.options ?? []) : []).map((o) => o.label.toLowerCase()));
  const recap = process.recap;
  const suggestions = (recap?.suggestions ?? []).filter((s) => !offered.has(s.label.toLowerCase()));
  const what = detail(process);

  return (
    <div className="border-b px-3 py-2 text-xs last:border-b-0" data-testid="needs-you-item" data-status={status}>
      <SessionLine process={process} onOpen={open}>
        {!process.hub_route && <RemindButton process={process} onClick={() => { setReplying(false); setReminding(true); }} />}
        <Button
          size="sm"
          className={`${COMPACT} shrink-0 bg-green-600 text-white hover:bg-green-500 active:bg-green-700`}
          title={t`Dismiss: take this off the list`}
          onClick={dismiss}
          data-testid="needs-you-dismiss"
        >
          {t`Dismiss`}
        </Button>
      </SessionLine>
      {reminding ? (
        <RemindForm process={process} onBack={() => setReminding(false)} onDone={() => setReminding(false)} />
      ) : recap ? (
        <RecapSummary summary={recap.summary} className="mt-1.5" />
      ) : (
        what && <div className="mt-1 truncate text-muted-foreground">{what}</div>
      )}
      {replying ? (
        <form
          className="mt-1.5 flex items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            const text = reply.trim();
            if (text) trace(`reply "${text.slice(0, 40)}"`, () => leaveWith(text));
          }}
        >
          <Input
            autoFocus
            className="h-6 min-w-0 flex-1 px-2 text-xs md:text-xs"
            placeholder={t`Reply…`}
            value={reply}
            onChange={(e) => setReply(e.target.value)}
            data-testid="needs-you-reply-input"
          />
          <Button type="submit" size="sm" className={COMPACT} disabled={!reply.trim()} title={t`Send the reply to the agent`}>
            {t`Send`}
          </Button>
          <button
            type="button"
            className="shrink-0 rounded-md p-0.5 text-muted-foreground hover:text-foreground"
            title={t`Back`}
            aria-label={t`Back`}
            onClick={() => setReplying(false)}
            data-testid="needs-you-reply-back"
          >
            <ArrowLeft className="h-3 w-3 rtl:-scale-x-100" />
          </button>
        </form>
      ) : (
        !reminding && actions.length + suggestions.length > 0 && (
          <div className="mt-1.5 flex flex-wrap items-center gap-2">
            {actions}
            <RecapSuggestions suggestions={suggestions} onPick={(s) => trace(`suggestion "${s.label}"`, () => leaveWith(s.description))} buttonClassName={COMPACT} />
            <button
              type="button"
              className="ms-auto shrink-0 rounded-md p-0.5 text-muted-foreground hover:text-foreground"
              title={t`Write a reply`}
              aria-label={t`Write a reply`}
              onClick={() => setReplying(true)}
              data-testid="needs-you-reply"
            >
              <Pencil className="h-3.5 w-3.5" />
            </button>
          </div>
        )
      )}
    </div>
  );
}

/** A session's one line: its project, age, status and title (the title opens it), then `children` (row actions). */
function SessionLine({ process, onOpen, children }: { process: AgenticProcess; onOpen: () => void; children?: React.ReactNode }) {
  const { t } = useLingui();
  const look = sessionStatusConfig(process.status);
  const Icon = look.icon;
  const workerLabel = process.workerStatus ? (WORKER_STATUS_LABEL[process.workerStatus] ?? process.workerStatus) : '';
  const workerTip = [workerLabel && t`Worker: ${workerLabel}`, process.worker_status_detail].filter(Boolean).join('\n') || undefined;
  return (
    <div className="flex items-center gap-1.5 text-[13px]">
      <ProjectChip projectId={process.project_id} className="h-5 shrink-0 px-1.5" />
      <span className="shrink-0 text-[11px] font-medium text-foreground">{formatTimeAgoShort(process.updated_date)}</span>
      <button
        type="button"
        className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 text-start"
        title={t`Go to this session`}
        onClick={onOpen}
        data-testid="needs-you-open"
      >
        <span className="flex shrink-0" title={workerTip} data-testid="needs-you-worker-status">
          <Icon className={cn('h-3.5 w-3.5', look.color, look.animate && 'animate-spin')} />
        </span>
        <span className={cn('shrink-0 font-medium', look.color)}>{look.label}</span>
        <span className="min-w-0 truncate font-medium text-primary hover:underline">{process.displayName || process.name}</span>
      </button>
      {children}
    </div>
  );
}

/** The last sessions, newest first, one line each: a way back to what was just worked on. Read only while open. */
function RecentSessions({ onDone, onClose }: { onDone: () => void; onClose: () => void }) {
  const { t } = useLingui();
  const navigation = useNavigationActions();
  const recent = useRecentSessions();
  const open = (p: AgenticProcess) => {
    onDone();
    void navigation.openShellProcess(p.id);
  };
  return (
    <div className="bg-muted/40" data-testid="needs-you-recent">
      <div className="flex items-center justify-between border-b px-3 py-1.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
        {t`Recent · last ${RECENT_SESSIONS}`}
        <IconButton icon={X} label={t`Close`} onClick={onClose} testId="needs-you-recent-close" />
      </div>
      {recent.map((p) => (
        <div key={p.id} className="border-b px-3 py-1.5 text-xs" data-testid="needs-you-recent-item">
          <SessionLine process={p} onOpen={() => open(p)} />
        </div>
      ))}
    </div>
  );
}

/** `clicked`: opened by a click, so keyboard focus moves into the menu. */
export function NeedsYouMenu({ sessions, onDone, clicked = false }: { sessions: AgenticProcess[]; onDone: () => void; clicked?: boolean }) {
  const { t } = useLingui();
  const sorted = sortNeedsYou(sessions);
  const [recentOpen, setRecentOpen] = useState(false);
  const menu = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (clicked) menu.current?.focus();
  }, [clicked]);
  const Chevron = recentOpen ? ChevronUp : ChevronDown;
  useEffect(() => {
    if (!toplog.isOn('needs_you')) return;
    toplog.log('needs_you', `menu opened count=${sorted.length} order=[${sorted.map((p) => `${String(p.id).slice(0, 8)}:${p.status}${p.recap ? '' : ':no-recap'}`).join(' ')}]`);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per open
  }, []);
  return (
    <div ref={menu} tabIndex={-1} className="flex min-h-0 w-[640px] flex-col outline-none" data-testid="needs-you-menu">
      <div className="flex items-center justify-between border-b px-3 py-2 text-xs font-medium">
        <span>{t`Needs you`}</span>
        <span className="flex items-center gap-2">
          <button
            type="button"
            className={cn(
              'flex items-center gap-1 rounded-md px-1.5',
              recentOpen ? 'bg-primary/20 text-primary hover:bg-primary/30' : 'text-muted-foreground hover:bg-accent hover:text-foreground',
            )}
            title={recentOpen ? t`Close` : t`Recent sessions, newest first`}
            aria-expanded={recentOpen}
            onClick={() => setRecentOpen((v) => !v)}
            data-testid="needs-you-recent-toggle"
          >
            {t`Recent`}
            <Chevron className="h-3 w-3" />
          </button>
          <span className="text-muted-foreground">{t`${sorted.length} · all projects`}</span>
        </span>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {recentOpen && <RecentSessions onDone={onDone} onClose={() => setRecentOpen(false)} />}
        {sorted.length === 0 ? (
          <div className="px-3 py-4 text-center text-xs text-muted-foreground">{t`Nothing needs you`}</div>
        ) : (
          sorted.map((p) => <NeedsYouItem key={p.id} process={p} onDone={onDone} />)
        )}
      </div>
    </div>
  );
}
