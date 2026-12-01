import {
  acceptsPrompt,
  getWorkerMode,
  isEnded,
  isTurnOver,
  isWorking,
  type StatusBearingProcess,
  WorkerMode,
  WorkerStatus,
} from '@sdk';
import { cn } from '@src/lib/utils';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';
import { Terminal } from 'lucide-react';
import { sessionStatusConfig, workerStatusConfig } from './status-indicator';

/**
 * Reusable one-liner status line for an AgenticProcess.
 *
 * Renders (left-to-right):
 *   [Icon] [MainLabel] [<sub>workerSubscript</sub>]  [secondary]  [elapsed]  [Open-in-Terminal button]
 *
 * Label: the session's saved status (``sessionStatusConfig``). While a turn is in flight, the worker's
 * own activity ("Thinking", "Using tool") follows as a smaller subscript.
 * - Open-in-Terminal button is only rendered when ``onOpenInTerminal`` is passed.
 *   For an interactive PTY it is enabled when the session takes a prompt or its turn is over; for a
 *   headless worker it requires a finished turn, or an ended session with a session id to resume.
 *   Tooltip explains why it's disabled.
 * - For processes already in ``WorkerMode.Interactive`` (``pty_mode=true``) the
 *   terminal PTY already exists; we still allow the click — it focuses or
 *   re-opens that terminal dock. Icon tint signals the mode.
 */
interface ProcessStatusLineProps {
  process: StatusBearingProcess;
  /** Optional elapsed / time-ago text shown after the label. */
  elapsed?: string;
  /** Optional secondary line (e.g. "Run 3", last user message). */
  secondary?: string;
  /** When provided, an Open-in-Terminal button is rendered. */
  onOpenInTerminal?: () => void;
  size?: 'sm' | 'md';
  className?: string;
  /** Optional test id on the outer container. */
  'data-testid'?: string;
}

const sizeStyles = {
  sm: {
    text: 'text-xs',
    worker: 'text-[10px]',
    secondary: 'text-[11px]',
    icon: 'h-3 w-3',
    btn: 'h-5 w-5',
    btnIcon: 'h-3 w-3',
    gap: 'gap-1.5',
  },
  md: {
    text: 'text-sm',
    worker: 'text-[11px]',
    secondary: 'text-xs',
    icon: 'h-4 w-4',
    btn: 'h-6 w-6',
    btnIcon: 'h-3.5 w-3.5',
    gap: 'gap-2',
  },
};

export function ProcessStatusLine({
  process,
  elapsed,
  secondary,
  onOpenInTerminal,
  size = 'md',
  className,
  'data-testid': dataTestId,
}: ProcessStatusLineProps) {
  const mainConfig = sessionStatusConfig(process.status, process as { dismissed?: boolean | null });
  const worker = (process.workerStatus ?? process.worker_status) as WorkerStatus | undefined;
  const workerConfig = worker && worker !== WorkerStatus.UNKNOWN ? workerStatusConfig[worker] : undefined;
  // While a turn runs, what the worker is doing right now ("Thinking", "Using tool").
  const subConfig =
    isWorking(process.status) && workerConfig && workerConfig.label !== mainConfig.label ? workerConfig : undefined;

  const MainIcon = mainConfig.icon;
  const mainLabel = mainConfig.label;
  const mainColor = mainConfig.color;
  const tooltipLabel = mainConfig.label;

  const mode = getWorkerMode(process);
  const styles = sizeStyles[size];
  const turnOver = isTurnOver(process.status);
  const canResume = turnOver || (!!process.session_id && isEnded(process.status));
  const canOpenTerminal = mode === WorkerMode.Interactive ? acceptsPrompt(process) || turnOver : canResume;

  const iconSpinning = mainConfig.animate === true;

  return (
    <div className={cn('flex items-center', styles.gap, className)} data-testid={dataTestId ?? 'process-status-line'}>
      <MainIcon className={cn(styles.icon, mainColor, iconSpinning && 'animate-spin', 'shrink-0')} aria-hidden />
      <span className={cn(styles.text, mainColor, 'shrink-0 font-medium')}>{mainLabel}</span>
      {subConfig && (
        <span
          className={cn(styles.worker, subConfig.color, '-ms-0.5 shrink-0 self-end pb-px font-medium')}
          data-testid="process-status-line-worker"
        >
          {subConfig.label}
        </span>
      )}

      {secondary && (
        <span className={cn(styles.secondary, 'min-w-0 flex-1 truncate text-muted-foreground')}>{secondary}</span>
      )}
      {elapsed && (
        <span className={cn(styles.secondary, 'ms-auto shrink-0 tabular-nums text-muted-foreground')}>{elapsed}</span>
      )}

      {onOpenInTerminal && (
        <TooltipProvider delayDuration={300}>
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                disabled={!canOpenTerminal}
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenInTerminal();
                }}
                data-testid="process-status-line-open-terminal"
                className={cn(
                  'flex shrink-0 items-center justify-center rounded',
                  styles.btn,
                  'text-muted-foreground hover:bg-muted hover:text-foreground',
                  'disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-muted-foreground',
                  !elapsed && 'ms-auto',
                )}
                aria-label={
                  canOpenTerminal
                    ? mode === WorkerMode.Interactive
                      ? 'Focus terminal'
                      : canResume && !acceptsPrompt(process)
                        ? 'Resume in terminal'
                        : 'Open in terminal'
                    : `Busy — worker is ${tooltipLabel.toLowerCase()}`
                }
              >
                <Terminal className={styles.btnIcon} />
              </button>
            </TooltipTrigger>
            <TooltipContent side="top" className="text-xs">
              {canOpenTerminal
                ? mode === WorkerMode.Interactive
                  ? 'Focus terminal'
                  : canResume && !acceptsPrompt(process)
                    ? 'Resume in terminal'
                    : 'Open in terminal'
                : `Busy — worker is ${tooltipLabel.toLowerCase()}`}
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      )}
    </div>
  );
}
