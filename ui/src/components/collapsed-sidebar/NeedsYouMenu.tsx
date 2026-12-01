import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { AgenticProcess, isSessionError, isTurnError, Project, SessionStatus, statusFamily, tabManager } from '@sdk';
import { sessionStatusConfig } from '@src/components/agentic-progress/shared/status-indicator';
import { openAgenticProcess } from '@src/navigation/agentic-process-open';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { cn } from '@src/lib/utils';
import { formatTimeAgo } from '@src/store/session-queries';

/**
 * "Needs you": every session waiting for its person, from every project (the backend's `needs_you`
 * flag), most urgent first. Each item is its status, title and project, then the actions that status
 * allows. Renders and calls actions only — what a session needs is decided by the backend.
 */

const BTN =
  'inline-flex h-6 items-center justify-center whitespace-nowrap rounded-md border border-input bg-background px-2 text-xs font-medium shadow-sm hover:bg-accent hover:text-accent-foreground';
const PRIMARY =
  'inline-flex h-6 items-center justify-center whitespace-nowrap rounded-md bg-primary px-2 text-xs font-medium text-primary-foreground shadow hover:bg-primary/90';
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
  return [...sessions].sort(
    (a, b) => rank(a.status) - rank(b.status) || Date.parse(String(a.updated_date)) - Date.parse(String(b.updated_date)),
  );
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
    void tabManager.closeTarget(`${AgenticProcess.type}-${process.id}`);
  };

  const actions: React.ReactNode[] = [];
  if (status === SessionStatus.WAITING_QUESTION && chat) {
    for (const option of question?.options ?? []) {
      actions.push(
        <button key={option.label} type="button" className={BTN} onClick={() => send(option.label)}>
          {option.label}
        </button>,
      );
    }
  } else if (status === SessionStatus.WAITING_PLAN && chat) {
    actions.push(
      <button key="approve" type="button" className={PRIMARY} onClick={() => send('Implement the approved plan.')}>
        {t`Approve`}
      </button>,
    );
  } else if (isTurnError(status) || status === SessionStatus.READY_INTERRUPTED) {
    actions.push(
      <button key="continue" type="button" className={PRIMARY} onClick={() => send('Continue.')}>
        {status === SessionStatus.READY_INTERRUPTED ? t`Continue` : t`Retry`}
      </button>,
    );
  } else if (status === SessionStatus.ERROR_CRASHED) {
    actions.push(
      <button key="restart" type="button" className={PRIMARY} onClick={() => void process.restart()}>
        {t`Restart`}
      </button>,
    );
  } else if (isSessionError(status)) {
    actions.push(
      <button key="fix" type="button" className={PRIMARY} onClick={open}>
        {t`Fix`}
      </button>,
    );
  }
  const canReply = (statusFamily(status) === 'waiting' && chat) || statusFamily(status) === 'ready';

  return (
    <div className="border-b px-3 py-2 text-xs last:border-b-0" data-testid="needs-you-item" data-status={status}>
      <div className="flex items-center gap-1.5">
        <Icon className={cn('h-3 w-3 shrink-0', look.color, look.animate && 'animate-spin')} />
        <span className={cn('shrink-0 font-medium', look.color)}>{look.label}</span>
        <span className="min-w-0 flex-1 truncate font-medium text-foreground">{process.displayName || process.name}</span>
        {project && (
          <span className="inline-flex shrink-0 items-center rounded border border-border px-1.5 text-[10px] text-muted-foreground">
            {project.getDisplayName?.() ?? project.name}
          </span>
        )}
        <span className="shrink-0 text-[10px] text-muted-foreground">
          {formatTimeAgo(Date.parse(String(process.updated_date ?? '')) || Date.now())}
        </span>
      </div>
      {detail(process) && <div className="mt-1 truncate ps-[18px] text-muted-foreground">{detail(process)}</div>}
      <div className="mt-1.5 flex items-center gap-2" style={{ paddingInlineStart: 18 }}>
        {actions}
        {canReply && (
          <input
            className="h-6 min-w-0 flex-1 rounded-md border border-input bg-transparent px-2 text-xs placeholder:text-muted-foreground"
            placeholder={t`Reply…`}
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
        <button type="button" className={LINK} onClick={open}>
          {t`Open`}
        </button>
        <button type="button" className={LINK} onClick={dismiss} data-testid="needs-you-dismiss">
          {t`Dismiss`}
        </button>
        <button type="button" className={LINK} onClick={close}>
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
