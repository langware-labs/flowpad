import { AgenticProcess, SessionStatus, sessionStatusLabel, WORKER_STATUS_LABEL, WorkerStatus } from '@sdk';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { DotPulse } from '@src/components/dot-pulse';
import { formatClock } from '@src/components/lens-viewer/shared/format-utils';
import { ownerOf } from '@src/components/floating-chat/subagents';
import { useHarnessLoginOnAuthError } from '@src/components/harness-login/use-harness-login-on-auth-error';
import { useAgenticProcessStream } from '@src/hooks/use-agentic-process-stream';
import { describeCurrentActivity, type CurrentActivity } from './current-activity';
import { cn } from '@src/lib/utils';
import { useStickyActivity } from './hooks/useStickyActivity';
import { useTurnActivity } from './hooks/useTurnActivity';

/**
 * Worker statuses that describe a FINISHED turn. Seeing one while a turn is
 * actually active (see `useTurnActivity`'s `active`) means we are reading a
 * stale value, not a live phase. `PENDING_USER` belongs here too: the turn has
 * yielded back to the user.
 *
 * Exported so every surface that renders a live worker-status label — not just
 * this one — collapses the same set of stale terminal values to "Working"
 * instead of each reimplementing its own list (see `ChatComposerBar`'s status
 * pill, FLOWPAD-2095: it used to gate this collapse on the server-confirmed
 * `busy` alone, lagging this line by the websocket round trip).
 */
export const TERMINAL_STATUSES = new Set<WorkerStatus>([
  WorkerStatus.COMPLETE,
  WorkerStatus.INTERRUPTED,
  WorkerStatus.INACTIVE,
  WorkerStatus.IDLE,
  WorkerStatus.PENDING_USER,
  WorkerStatus.BACKGROUND_WORK,
  // ERROR and API_TIMEOUT belong here for exactly the reason the others do, and
  // their absence is what put a red "Error" under a live pulse. A turn that
  // failed while LOGGED OUT leaves ``stop_reason: stop_sequence`` as the last
  // assistant entry; ``worker_status`` walks back to it and reports ERROR until
  // the NEW turn writes its first entry — so the message you just sent wore the
  // previous one's failure for a second, then flipped to "Working".
  WorkerStatus.ERROR,
  WorkerStatus.API_TIMEOUT,
]);

export function isTerminalStatus(status: WorkerStatus | null | undefined): boolean {
  return !!status && TERMINAL_STATUSES.has(status);
}

interface ChatActivityLineProps {
  /** The only input. Everything the line shows is derived from this entity. */
  process: AgenticProcess;
  /** Optional content rendered inline right after the elapsed clock. Only
   *  rendered while the line itself is visible (active). */
  trailing?: ReactNode;
}

/**
 * Everything the line needs, sourced from the process itself.
 *
 * The line used to be handed `active` / `startedAt` / `status` / `activity` as
 * props, each computed in whichever pane rendered it. That coupled the readout
 * to the CHAT GROUPER: the panes fed it `splitLiveGroup(useTurnGroups(items))`,
 * and the grouper deliberately drops frames the chat represents elsewhere — a
 * skill call, which `MetaMessageChip` already shows — so those operations could
 * never be named here no matter what `describeEvent` knew about them.
 *
 * Subscribing to `flowDataStream` instead reads what the agent actually did,
 * before any rendering concern has filtered it. Grouping is for the transcript;
 * this line is not the transcript. Nothing below is new logic — it is the exact
 * composition the two panes each performed, moved to the one component that
 * consumes it.
 *
 * Not exported and not in `hooks/`: it has exactly one caller, and a module of
 * its own would be indirection with nothing to justify it.
 */
function useLiveActivity(process: AgenticProcess) {
  const turn = useTurnActivity(process);
  const items = useAgenticProcessStream(process);
  // The main line speaks for the main agent; each subagent has its own in the composer's list.
  const current = useMemo(
    () => describeCurrentActivity(items.filter((item) => !ownerOf(item)), turn.startedAt, turn.status),
    [items, turn.startedAt, turn.status],
  );
  return { ...turn, activity: useStickyActivity(current, turn.startedAt) };
}

/**
 * The bottom-of-chat "agent is working" line: animated dots + what the agent is
 * doing + an elapsed clock for the current turn.
 *
 * The label prefers the CONCRETE operation in flight ("Editing · foo.ts",
 * "Running · npm test") and falls back to the coarse worker phase (Thinking /
 * Using tool / …) between tools, so the line always says something and says the
 * most specific thing it can. Renders nothing when idle.
 *
 * Takes the process and nothing else — see {@link useLiveActivity}.
 */
export function ChatActivityLine({ process, trailing }: ChatActivityLineProps) {
  const { active, startedAt, status, activity } = useLiveActivity(process);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [active]);

  // A signed-out harness is the one failure the user can fix themselves, and
  // the CLI already named it. Called before the visibility branch so the hook
  // order stays stable whether or not the activity line renders.
  useHarnessLoginOnAuthError(process.worker_status_detail, process.worker_type, process.worker_status_detail_id);

  if (!active) return null;

  const workerStatus = status ?? process.workerStatus;
  // This line only renders while a turn is in flight, so it is labelled as busy: a status that
  // cannot be describing THIS turn — the previous turn's terminal one ("Complete" under a live
  // pulse), or none at all (a turn another process runs, e.g. a local deployment's loop, reports
  // nothing here, and the lifecycle fallback read the process at rest: "Idle") — reads Working
  // until the worker says something that can be true right now.
  const label =
    workerStatus && !isTerminalStatus(workerStatus as WorkerStatus)
      ? WORKER_STATUS_LABEL[workerStatus as WorkerStatus]
      : sessionStatusLabel(SessionStatus.WORKING);
  const elapsed = startedAt != null ? formatClock(now - startedAt) : null;

  return <ActivityLineView activity={activity} label={label} elapsed={elapsed} trailing={trailing} />;
}

/** The line itself, for anything that knows what an agent is doing: the chat's, and a subagent's. */
export function ActivityLineView({
  activity,
  label,
  elapsed,
  trailing,
  clockFollows = false,
  className,
}: {
  activity: CurrentActivity | null;
  /** Shown when no concrete operation is in flight. */
  label: string;
  elapsed: string | null;
  trailing?: ReactNode;
  /** The clock right after the words, not at the end of the line. */
  clockFollows?: boolean;
  className?: string;
}) {
  const ActivityIcon = activity?.icon;
  const words = cn('min-w-0 truncate', !clockFollows && 'flex-1');

  // Flex discipline, and the reason the detail is readable at all: every fixed
  // part is `shrink-0` and the detail is the ONE flexible item (`flex-1
  // min-w-0`), so it absorbs whatever width the pane has and truncates instead
  // of pushing the clock and chip out of view. A flex item defaults to
  // `min-width: auto`, so without `min-w-0` a long path or command simply
  // refuses to shrink and overflows the pane — a fixed `max-w` doesn't fix
  // that, it only clips earlier on wide panes.
  return (
    <div
      className={cn('mt-1 flex w-full min-w-0 items-center gap-1.5 overflow-hidden py-2 text-xs text-muted-foreground', className)}
      data-testid="chat-activity-line"
      aria-live="polite"
    >
      <DotPulse className="flex-shrink-0" />
      {activity ? (
        <>
          {ActivityIcon && <ActivityIcon className="h-3.5 w-3.5 flex-shrink-0" />}
          <span data-testid="chat-activity-label" className="flex-shrink-0 whitespace-nowrap">
            {activity.label}
          </span>
          {activity.detail && (
            <span
              data-testid="chat-activity-detail"
              title={activity.title}
              className={cn(words, 'font-mono text-[11px] opacity-80')}
            >
              {activity.detail}
            </span>
          )}
        </>
      ) : (
        <span data-testid="chat-activity-label" className={words}>
          {label}
        </span>
      )}
      {elapsed && <span className="flex-shrink-0 tabular-nums opacity-70">· {elapsed}</span>}
      {trailing && <span className="flex-shrink-0">{trailing}</span>}
    </div>
  );
}
