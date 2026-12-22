import { AgenticProcess, isWorking, SessionStatus, TypeId, type StatusBearingProcess } from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { ProcessStatusIndicator, getStatusLabel } from '@src/components/agentic-progress/shared/status-indicator';
import {
  CompactExecutionInput,
  type CompactExecutionInputHandle,
} from '@src/components/entity-execution-panel/CompactExecutionInput';
import { BackgroundWorkChip } from '@src/components/entity-execution-panel/BackgroundWorkChip';
import { QueueChip } from '@src/components/entity-execution-panel/QueueChip';
import { useTurnActivity } from '@src/components/entity-execution-panel/hooks/useTurnActivity';
import { cn } from '@src/lib/utils';
import { notify } from '@src/notifications/notify';
import { ScrollText } from 'lucide-react';
import { useCallback, useMemo, type Ref } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { useChatPlanMode } from './chat-plan-mode-context';
import { ChatToolsMenu } from './ChatToolsMenu';
import { COMPOSER_PILL_CLASS } from './composer-pill';

interface ChatComposerBarProps {
  /** The interactive tab's live PTY AgenticProcess. */
  process: AgenticProcess;
  /**
   * Handle images pasted and files dropped into the chat — upload to the process
   * input dir and open the Files side tab, returning a reference line per file.
   * Supplied by InteractiveTerminal so chat paste reuses the exact PTY paste behaviour.
   */
  onAttachFiles?: (files: File[]) => Promise<string[] | void> | string[] | void;
  /** Forwarded to the composer so the owner can insert text at its caret. */
  composerRef?: Ref<CompactExecutionInputHandle>;
}

/**
 * The chat composer for an interactive agent tab, lifted out of SimpleChatPane so
 * it can live inside the shared TerminalBottomRibbon (one unified bottom ribbon
 * instead of two stacked rows). Sends through the standard `prompt()` (routed to
 * the PTY for a visible process), enqueues mid-turn sends onto the backend prompt
 * queue, and interrupts the in-flight turn via `interruptTurn()`. Status + busy
 * come from the gold entity, reflected live.
 */
export function ChatComposerBar({ process, onAttachFiles, composerRef }: ChatComposerBarProps) {
  const { t } = useLingui();
  const plan = useChatPlanMode();

  // Reflect the gold entity reactively — the prop comes from the loader context
  // and may not re-render on data_op patches (worker_status flips on transcript
  // transitions). Same pattern as EntityExecutionPanel / SimpleChatPane. Read
  // before the handlers because the send path branches on live `busy`.
  const processTypeId = useMemo(() => new TypeId(AgenticProcess.type, process.id), [process.id]);
  const { data: liveProcess } = useEntity<AgenticProcess>(processTypeId, { watch: true });
  const reflected = liveProcess ?? process;

  // The saved status says whether a turn is in flight; it drives the Stop button. Routing mid-turn
  // sends to the queue is `promptOrEnqueue`'s job (called below), so the composer stays usable.
  const busy = isWorking(reflected.status);

  // The pill reads "working" from the moment a send is admitted (`turn.active`, the same optimistic
  // signal the activity line uses), before the backend's status write arrives over the socket.
  const turn = useTurnActivity(reflected);
  const displayStatusSource: StatusBearingProcess & { dismissed?: boolean | null } = turn.active
    ? { status: SessionStatus.WORKING }
    : reflected;

  const handleSend = useCallback(
    async (text: string) => {
      // `promptOrEnqueue` enqueues mid-turn sends instead of racing a second
      // turn, so the composer stays usable while busy (queue chip shows count).
      try {
        // Plan toggle on → send this turn read-only (`--permission-mode plan`).
        await reflected.promptOrEnqueue(text, undefined, plan.planPending ? { permissionMode: 'plan' } : undefined);
      } catch (err) {
        console.error('[ChatComposerBar] send failed', err);
        notify.error({ title: t`Message not sent`, message: err instanceof Error ? err.message : String(err) });
      }
    },
    [reflected, plan.planPending, t],
  );

  const handleStop = useCallback(async () => {
    try {
      await process.interruptTurn();
    } catch (err) {
      console.error('[ChatComposerBar] interrupt failed', err);
      notify.error({ title: t`Could not stop`, message: err instanceof Error ? err.message : String(err) });
    }
  }, [process, t]);

  return (
    <CompactExecutionInput
      bare
      onSend={handleSend}
      running={busy}
      onStop={handleStop}
      onAttachFiles={onAttachFiles}
      handleRef={composerRef}
      animateEnqueue
      draftScope={process.id}
      placeholder={plan.planPending ? t`Plan mode — describe what to plan…` : t`Message the agent…`}
      onShiftTab={plan.planToggleEnabled ? plan.togglePlan : undefined}
      leadingSlot={
        <div className="flex items-center gap-2">
          <ChatToolsMenu />
          <QueueChip process={reflected} />
          <BackgroundWorkChip process={reflected} />
          {plan.planToggleEnabled ? (
            <button
              type="button"
              onClick={plan.togglePlan}
              title={t`Toggle plan mode (Shift+Tab)`}
              data-testid="plan-mode-pill"
              aria-pressed={plan.planPending}
              className={cn(
                COMPOSER_PILL_CLASS,
                plan.planPending
                  ? 'border-blue-400 bg-blue-400/15 text-blue-300'
                  : 'border-border/60 text-muted-foreground hover:border-blue-400/50 hover:text-foreground',
              )}
            >
              <ScrollText className="h-3.5 w-3.5" />
              <Trans>Plan</Trans>
            </button>
          ) : null}
        </div>
      }
      statusSlot={
        <span
          title={getStatusLabel(displayStatusSource)}
          className="flex items-center"
          data-testid="simple-chat-status"
        >
          <ProcessStatusIndicator
            process={displayStatusSource}
            showLabel
            size="sm"
            className="px-1 text-muted-foreground"
          />
        </span>
      }
    />
  );
}
