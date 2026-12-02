import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { AgenticProcess, isSessionError, WORKER_STATUS_LABEL, WorkerStatus, isTurnError, Project, SessionStatus, statusFamily, tabManager } from '@sdk';
import { sessionStatusConfig } from '@src/components/agentic-progress/shared/status-indicator';
import { openAgenticProcess } from '@src/navigation/agentic-process-open';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { cn } from '@src/lib/utils';
import { Button } from '@src/components/ui/button';
import { APPROVE_PLAN_PROMPT } from '@src/components/terminal/interactive-terminal/chat-plan-mode-context';
import { formatTimeAgoShort } from '@src/utils/format-time-ago';

/**
 * "Needs you": every session waiting for its person, from every project (the backend's `needs_you`
 * flag), most urgent first. Each item is its status, title and project, then the actions that status
 * allows. Renders and calls actions only — what a session needs is decided by the backend.
 */

/** The menu is dense: the shared small button, one row tall. */
const COMPACT = 'h-6 px-2';
const LINK = 'text-xs text-muted-foreground hover:text-foreground';

/** Most urgent first: a question, then a session that is down, a failed turn, then finished results. */
function rank(status: string): number {
  if (statusFamily(status) === 'waiting') return 0;
  if (isSessionError(status)) return 1;
  if (isTurnError(status)) return 2;
  if (status === SessionStatus.READY_INTERRUPTED) return 3;
  return 4;
}

export function sortNeedsYou(sessions: AgenticProcess[]): AgenticProcess[] {
  return sessions
    .map((p) => ({ p, rank: rank(p.status), at: Date.parse(String(p.updated_date)) || 0 }))
    .sort((a, b) => a.rank - b.rank || a.at - b.at)
    .map(({ p }) => p);
}

/** A project keeps one tint everywhere in the menu: picked from its id, light and dark readable. */
const PROJECT_TINTS = [
  'border-sky-500/40 bg-sky-500/15 text-sky-700 dark:text-sky-300',
  'border-violet-500/40 bg-violet-500/15 text-violet-700 dark:text-violet-300',
  'border-emerald-500/40 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
  'border-amber-500/40 bg-amber-500/15 text-amber-700 dark:text-amber-300',
  'border-rose-500/40 bg-rose-500/15 text-rose-700 dark:text-rose-300',
  'border-teal-500/40 bg-teal-500/15 text-teal-700 dark:text-teal-300',
  'border-indigo-500/40 bg-indigo-500/15 text-indigo-700 dark:text-indigo-300',
  'border-orange-500/40 bg-orange-500/15 text-orange-700 dark:text-orange-300',
];

function projectTint(id: string): string {
  let h = 0;
  for (const ch of id) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return PROJECT_TINTS[h % PROJECT_TINTS.length];
}

type Question = { question?: string; header?: string; options?: { label: string }[] };

function detail(p: AgenticProcess): string {
  const pending = p.pending_user_input;
  if (pending?.tool_name === 'AskUserQuestion') {
    const q = (pending.input?.questions as Question[] | undefined)?.[0];
    return q?.question ?? '';
  }
  if (pending?.tool_name === 'ExitPlanMode') return String(pending.input?.plan ?? '').split('\n')[0];
  // The CLI's own sentence names the failure; on any other status it is an old turn's.
  return statusFamily(p.status) === 'error' ? (p.worker_status_detail ?? '') : '';
}

function NeedsYouItem({ process, onDone }: { process: AgenticProcess; onDone: () => void }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const [reply, setReply] = useState('');
  const status = process.status;
  const look = sessionStatusConfig(status);
  const Icon = look.icon;
  const workerLabel = process.workerStatus ? (WORKER_STATUS_LABEL[process.workerStatus as WorkerStatus] ?? process.workerStatus) : '';
  const workerTip = [workerLabel && t`Worker: ${workerLabel}`, process.worker_status_detail].filter(Boolean).join('\n') || undefined;
  const chat = !process.pty_mode;
  const project = process.project_id ? Project.getByIdFromCache<Project>(process.project_id) : null;
  const question = (process.pending_user_input?.input?.questions as Question[] | undefined)?.[0];

  const open = () => {
    onDone();
    void openAgenticProcess(process.id, navigation, process.pty_mode === true);
  };
  const send = (text: string) => void process.prompt(text);
  const dismiss = () => void process.dismiss();
  const close = () => {
    void process.dismiss();
    void tabManager.closeTarget(process.typeId);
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
  } else if (isTurnError(status) || status === SessionStatus.READY_INTERRUPTED) {
    actions.push(
      <Button
        key="continue"
        size="sm"
        className={COMPACT}
        title={status === SessionStatus.READY_INTERRUPTED ? t`Tell the agent to pick up where it stopped` : t`Send the turn again`}
        onClick={() => send('Continue.')}
      >
        {status === SessionStatus.READY_INTERRUPTED ? t`Continue` : t`Retry`}
      </Button>,
    );
  } else if (status === SessionStatus.ERROR_CRASHED) {
    actions.push(
      <Button key="restart" size="sm" className={COMPACT} title={t`Start the session again; its conversation is kept`} onClick={() => void process.restart()}>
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
  const what = detail(process);
  const canReply = (statusFamily(status) === 'waiting' && chat) || statusFamily(status) === 'ready';

  return (
    <div className="border-b px-3 py-2 text-xs last:border-b-0" data-testid="needs-you-item" data-status={status}>
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 text-start"
          title={t`Go to this session`}
          onClick={open}
          data-testid="needs-you-open"
        >
          <span className="flex shrink-0" title={workerTip} data-testid="needs-you-worker-status">
            <Icon className={cn('h-3 w-3', look.color, look.animate && 'animate-spin')} />
          </span>
          <span className={cn('shrink-0 font-medium', look.color)}>{look.label}</span>
          <span className="min-w-0 truncate font-medium text-primary hover:underline">
            {process.displayName || process.name}
          </span>
        </button>
        {project && (
          <span
            className={cn('inline-flex shrink-0 items-center rounded-full border px-1.5 text-[10px] font-medium', projectTint(project.id))}
          >
            {project.getDisplayName?.() ?? project.name}
          </span>
        )}
        <span className="shrink-0 text-[10px] font-medium text-foreground">{formatTimeAgoShort(process.updated_date)}</span>
      </div>
      {what && <div className="mt-1 truncate text-muted-foreground" style={{ paddingInlineStart: 18 }}>{what}</div>}
      <div className="mt-1.5 flex items-center gap-2" style={{ paddingInlineStart: 18 }}>
        {actions}
        {canReply && (
          <input
            className="h-6 min-w-0 flex-1 rounded-md border border-input bg-transparent px-2 text-xs placeholder:text-muted-foreground"
            placeholder={t`Reply…`}
            title={t`Send the agent a message; Enter sends`}
            value={reply}
            onChange={(e) => setReply(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && reply.trim()) {
                send(reply.trim());
                setReply('');
              }
            }}
          />
        )}
        {!canReply && <span className="flex-1" />}
        <button
          type="button"
          className={LINK}
          title={t`Mark it seen: it leaves this list; the session stays as it is`}
          onClick={dismiss}
          data-testid="needs-you-dismiss"
        >
          {t`Dismiss`}
        </button>
        <button type="button" className={LINK} title={t`Mark it seen and close its tab; it stays in your chats`} onClick={close}>
          {t`Close`}
        </button>
      </div>
    </div>
  );
}

export function NeedsYouMenu({ sessions, onDone }: { sessions: AgenticProcess[]; onDone: () => void }) {
  const { t } = useLingui();
  const sorted = sortNeedsYou(sessions);
  return (
    <div className="flex max-h-[70vh] w-[440px] flex-col" data-testid="needs-you-menu">
      <div className="flex items-center justify-between border-b px-3 py-2 text-xs font-medium">
        <span>{t`Needs you`}</span>
        <span className="text-muted-foreground">{t`${sorted.length} · all projects`}</span>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {sorted.length === 0 ? (
          <div className="px-3 py-4 text-center text-xs text-muted-foreground">{t`Nothing needs you`}</div>
        ) : (
          sorted.map((p) => <NeedsYouItem key={p.id} process={p} onDone={onDone} />)
        )}
      </div>
    </div>
  );
}
