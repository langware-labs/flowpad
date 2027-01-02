import { useLingui } from '@lingui/react/macro';
import { FlowMessage, type AgenticProcess, type StatusBearingProcess } from '@sdk';
import {
  ProcessStatusIndicator,
} from '@src/components/agentic-progress/shared/status-indicator';
import { isPromptMessage } from './attachment-actions/prompt-attachment';

/**
 * The per-message run-status one-liner under a prompt message: the live status of
 * the run it ran in and, on click, that run in the drawer's Runs tab (via
 * `onOpenRun`). Purely presentational: the parent ({@link ConversationView})
 * resolves the runs ONCE and passes the message's in, so N bubbles don't each
 * subscribe. Renders nothing until the message carried a prompt and a run exists.
 */
export function MessageRunStatus({
  fm,
  run,
  onOpenRun,
}: {
  fm: FlowMessage | null;
  run: AgenticProcess | null;
  /** Open the run in the conversation drawer's Runs tab, focused on it. */
  onOpenRun?: (processId: string) => void;
}) {
  const { t } = useLingui();
  if (!isPromptMessage(fm) || !run) return null;

  const indicator: StatusBearingProcess = {
    status: run.status,
    workerStatus: run.workerStatus,
    session_id: run.session_id,
  };

  // Live agent-progress counters (backend-computed projection; already a
  // ProcessCounters instance via parseStatusReport). Shown only once there's a
  // non-empty snapshot so the row doesn't flash "0 tok · 0 msgs".
  const counters = run.statusReport?.counters ?? null;
  const countersLabel = counters && counters.totalTokens > 0 ? counters.formatted() : null;

  return (
    <span className="mt-1.5 inline-flex items-center gap-0.5">
      <button
        type="button"
        onClick={() => run.id && onOpenRun?.(run.id)}
        title={t`Already executed — open the run`}
        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-accent hover:text-foreground"
        data-testid="message-run-status"
      >
        <span>{t`Executed`}</span>
        <span className="opacity-70">·</span>
        <ProcessStatusIndicator process={indicator} showLabel size="sm" />
        {countersLabel && (
          <>
            <span className="opacity-70">·</span>
            <span className="tabular-nums opacity-80" data-testid="message-run-counters">
              {countersLabel}
            </span>
          </>
        )}
      </button>
    </span>
  );
}
