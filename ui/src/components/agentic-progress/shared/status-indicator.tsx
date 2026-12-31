import {
  forStatus,
  sessionStatusLabel,
  statusFamily,
  type StatusBearingProcess,
  type StatusFlags,
  WorkerStatus,
  WORKER_STATUS_LABEL,
} from '@sdk';
import {
  AlertCircle,
  AlertTriangle,
  Check,
  CircleHelp,
  Circle,
  CircleCheck,
  ClipboardList,
  MessageCircleQuestion,
  PowerOff,
  SquareCheckBig,
  Clock,
  Hourglass,
  Loader2,
  MessageCircle,
  Moon,
  Pause,
  Square,
  Wrench,
  type LucideIcon,
} from 'lucide-react';
import { cn } from '@src/lib/utils';

interface StatusConfig {
  icon: LucideIcon;
  color: string;
  bgColor: string;
  label: string;
  animate?: boolean;
}

const GREY = { color: 'text-gray-400', bgColor: 'bg-gray-100 dark:bg-gray-800' };
const GREEN = { color: 'text-green-500', bgColor: 'bg-green-100 dark:bg-green-900/30' };
const RED = { color: 'text-red-500', bgColor: 'bg-red-100 dark:bg-red-900/30' };
const SKY = { color: 'text-sky-500', bgColor: 'bg-sky-100 dark:bg-sky-900/30' };
const AMBER = { color: 'text-amber-500', bgColor: 'bg-amber-100 dark:bg-amber-900/30' };
const BLUE = { color: 'text-blue-500', bgColor: 'bg-blue-100 dark:bg-blue-900/30' };

/** Icon and colour per session status; a status not listed takes the one above it. */
const SESSION_STATUS_LOOK: Record<string, Omit<StatusConfig, 'label'>> = {
  starting: { icon: Loader2, ...BLUE, animate: true },
  working: { icon: Loader2, ...GREEN, color: 'text-emerald-500', animate: true },
  'waiting.question': { icon: MessageCircleQuestion, ...SKY },
  'waiting.plan': { icon: ClipboardList, ...SKY },
  waiting: { icon: MessageCircle, ...SKY },
  ready: { icon: Circle, ...GREY },
  'ready.done': { icon: Check, ...GREEN },
  'ready.goal': { icon: SquareCheckBig, ...GREEN },
  'ready.interrupted': { icon: Square, ...AMBER },
  'ready.background': { icon: Loader2, ...GREEN, color: 'text-emerald-500', animate: true },
  // Nothing broke: the session waits for a token source, and the chat says which way on.
  'error.signed_out': { icon: Pause, ...AMBER },
  'error.turn.signed_out': { icon: Pause, ...AMBER },
  'error.turn.limit': { icon: Pause, ...AMBER },
  'error.crashed': { icon: AlertCircle, ...RED },
  error: { icon: AlertCircle, ...RED },
  closing: { icon: Loader2, ...GREY, animate: true },
  closed: { icon: PowerOff, ...GREY },
};
/** A result the person reviewed (``dismissed``): the strong green check. */
const REVIEWED_LOOK: Omit<StatusConfig, 'label'> = { icon: CircleCheck, ...GREEN, color: 'text-emerald-500' };

/**
 * The look of a session status — THE one table every status mark resolves through (chat rows, the
 * composer, the "Needs you" menu, the transcript header). The backend owns the value; this owns how it reads.
 */
export function sessionStatusConfig(status: string | null | undefined, opts: StatusFlags = {}): StatusConfig {
  const s = status || 'closed';
  const reviewed = opts.dismissed && statusFamily(s) === 'ready' && s !== 'ready';
  const look = reviewed
    ? REVIEWED_LOOK
    : (forStatus(SESSION_STATUS_LOOK, s) ?? SESSION_STATUS_LOOK.closed);
  return { ...look, label: sessionStatusLabel(s, opts) };
}

/**
 * Config for each WorkerStatus — expert-level state of the worker inside the process.
 *
 * Rendered by surfaces that want the fine-grained "Thinking / Using tool / …"
 * signal (interactive terminal, live workflow, session analysis). Falls back to
 * ``sessionStatusConfig`` on any surface that does not need the raw worker state.
 */
export const workerStatusConfig: Record<WorkerStatus, StatusConfig> = {
  [WorkerStatus.INITIALIZING]: {
    icon: Loader2,
    color: 'text-blue-500',
    bgColor: 'bg-blue-100 dark:bg-blue-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.INITIALIZING],
    animate: true,
  },
  [WorkerStatus.IDLE]: {
    icon: Circle,
    color: 'text-gray-400',
    bgColor: 'bg-gray-100 dark:bg-gray-800',
    label: WORKER_STATUS_LABEL[WorkerStatus.IDLE],
  },
  [WorkerStatus.WORKING]: {
    icon: Hourglass,
    color: 'text-blue-400',
    bgColor: 'bg-blue-100 dark:bg-blue-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.WORKING],
    animate: true,
  },
  [WorkerStatus.THINKING]: {
    icon: Loader2,
    color: 'text-blue-500',
    bgColor: 'bg-blue-100 dark:bg-blue-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.THINKING],
    animate: true,
  },
  [WorkerStatus.TOOL_CALL]: {
    icon: Wrench,
    color: 'text-purple-500',
    bgColor: 'bg-purple-100 dark:bg-purple-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.TOOL_CALL],
    animate: true,
  },
  [WorkerStatus.TOOL_RUNNING]: {
    icon: Loader2,
    color: 'text-purple-500',
    bgColor: 'bg-purple-100 dark:bg-purple-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.TOOL_RUNNING],
    animate: true,
  },
  [WorkerStatus.COMPLETE]: {
    icon: Check,
    color: 'text-green-500',
    bgColor: 'bg-green-100 dark:bg-green-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.COMPLETE],
  },
  [WorkerStatus.INTERRUPTED]: {
    icon: Square,
    color: 'text-amber-500',
    bgColor: 'bg-amber-100 dark:bg-amber-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.INTERRUPTED],
  },
  [WorkerStatus.INACTIVE]: {
    icon: Moon,
    color: 'text-gray-400',
    bgColor: 'bg-gray-100 dark:bg-gray-800',
    label: WORKER_STATUS_LABEL[WorkerStatus.INACTIVE],
  },
  [WorkerStatus.PENDING_USER]: {
    icon: MessageCircle,
    color: 'text-sky-500',
    bgColor: 'bg-sky-100 dark:bg-sky-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.PENDING_USER],
  },
  [WorkerStatus.BACKGROUND_WORK]: {
    icon: Hourglass,
    color: 'text-amber-500',
    bgColor: 'bg-amber-100 dark:bg-amber-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.BACKGROUND_WORK],
    // Not animated: every animated status draws as the one "working" spinner in a
    // list row, and this must not read as a turn in flight.
  },
  [WorkerStatus.ERROR]: {
    icon: AlertCircle,
    color: 'text-red-500',
    bgColor: 'bg-red-100 dark:bg-red-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.ERROR],
  },
  [WorkerStatus.API_ERROR]: {
    icon: AlertTriangle,
    color: 'text-amber-500',
    bgColor: 'bg-amber-100 dark:bg-amber-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.API_ERROR],
    animate: true,
  },
  [WorkerStatus.API_TIMEOUT]: {
    icon: Clock,
    color: 'text-red-500',
    bgColor: 'bg-red-100 dark:bg-red-900/30',
    label: WORKER_STATUS_LABEL[WorkerStatus.API_TIMEOUT],
  },
  [WorkerStatus.UNKNOWN]: {
    icon: CircleHelp,
    color: 'text-muted-foreground',
    bgColor: 'bg-muted',
    label: WORKER_STATUS_LABEL[WorkerStatus.UNKNOWN],
  },
};

type StatusProcess = StatusBearingProcess & { dismissed?: boolean | null };

/** Label for a process's session status. */
export function getStatusLabel(p: StatusProcess): string {
  return sessionStatusConfig(p.status, p).label;
}

const sizeConfig = {
  sm: { icon: 'h-3 w-3', text: 'text-xs', gap: 'gap-1' },
  md: { icon: 'h-4 w-4', text: 'text-sm', gap: 'gap-1.5' },
  lg: { icon: 'h-5 w-5', text: 'text-base', gap: 'gap-2' },
};

/** A process's status mark (and label), from its saved session status. */
interface ProcessStatusIndicatorProps {
  process: StatusProcess;
  showLabel?: boolean;
  size?: 'sm' | 'md' | 'lg';
  className?: string;
}

export function ProcessStatusIndicator({ process, showLabel = false, size = 'md', className }: ProcessStatusIndicatorProps) {
  const config = sessionStatusConfig(process.status, process);
  const sizes = sizeConfig[size];
  const Icon = config.icon;

  return (
    <div className={cn('flex items-center', sizes.gap, className)}>
      <Icon className={cn(sizes.icon, config.color, config.animate && 'animate-spin')} />
      {showLabel && <span className={cn(sizes.text, config.color, 'font-medium')}>{config.label}</span>}
    </div>
  );
}
