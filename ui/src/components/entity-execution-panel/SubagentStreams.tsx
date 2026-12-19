/**
 * The composer's list of the session's subagents, and one subagent's own stream (FLOWPAD-2352).
 */
import { Trans, useLingui } from '@lingui/react/macro';
import { AgenticProcess, SessionStatus, TypeId, sessionStatusLabel, type Agent, type FlowData, type SpawnedSubagentState } from '@sdk';
import { ArrowLeft, Check, X } from 'lucide-react';
import { useMemo, useRef, useState } from 'react';
import { useTurnGroups } from '@src/components/floating-chat/groupTurnEvents';
import { createSubagentFrames, type ShownSubagent, type SubagentFrames } from '@src/components/floating-chat/subagents';
import { formatClock } from '@src/components/lens-viewer/shared/format-utils';
import { useEntity } from '@src/hooks/entity-hooks';
import { useClock } from '@src/hooks/useActivity';
import { cn } from '@src/lib/utils';
import { ActivityLineView } from './ChatActivityLine';
import { describeCurrentActivity } from './current-activity';
import { TurnGroupsList } from './TurnGroupsList';

/** A dismissal is of one run: a resumed subagent comes back to the list. */
const runKey = (agent: ShownSubagent) => `${agent.id}:${agent.runs}`;

/** Without a word from the CLI, a subagent runs for as long as the turn, or the background work it left, does. */
const stateOf = (agent: ShownSubagent, turnActive: boolean) => agent.state ?? (turnActive ? 'running' : 'stopped');

const NO_SUBAGENTS: SpawnedSubagentState[] = [];

/** The session's subagents, as `process` lists them, the one whose stream is open (`null` = the main chat),
 * and whether the session still works in the background after its turn: a background subagent keeps it so. */
export function useSubagents(items: FlowData[], process: AgenticProcess | null) {
  // The watched instance: only it gets the broadcasts that carry the list.
  const typeId = useMemo(() => (process ? new TypeId(AgenticProcess.type, process.id) : null), [process?.id]);
  const { data: live } = useEntity<AgenticProcess>(typeId, { watch: true });
  const current = live ?? process;
  const listed = current?.subagents ?? NO_SUBAGENTS;
  const frames = useRef<SubagentFrames | null>(null);
  frames.current ??= createSubagentFrames();
  const all = useMemo(() => {
    const byOwner = frames.current!.next(items);
    return listed.map(({ started_at, ...agent }): ShownSubagent => ({
      ...agent,
      events: byOwner.get(agent.id) ?? [],
      startedAt: frames.current!.browserTime(started_at),
    }));
  }, [items, listed]);
  const [dismissed, setDismissed] = useState<ReadonlySet<string>>(() => new Set());
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const subagents = useMemo(() => all.filter((agent) => !dismissed.has(runKey(agent))), [all, dismissed]);
  const selected = subagents.find((agent) => agent.id === selectedId) ?? null;
  /** Take a finished subagent off the list; its open stream closes with it. */
  const dismiss = (agent: ShownSubagent) => setDismissed((keys) => new Set(keys).add(runKey(agent)));
  return { subagents, selected, select: setSelectedId, dismiss, backgroundWork: !!current?.background_work };
}

export function SubagentList({
  subagents,
  selectedId,
  onSelect,
  onDismiss,
  turnActive,
}: {
  subagents: ShownSubagent[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onDismiss: (agent: ShownSubagent) => void;
  turnActive: boolean;
}) {
  const { t } = useLingui();
  const running = subagents.some((agent) => stateOf(agent, turnActive) === 'running');
  const now = useClock(running);

  if (!subagents.length) return null;
  return (
    <div className="mx-3 mt-2 flex max-h-48 flex-shrink-0 flex-col overflow-y-auto rounded-xl border p-1">
      {subagents.map((agent) => (
        <div
          key={agent.id}
          data-testid="subagent-entry"
          className={cn(
            'flex w-full flex-shrink-0 items-center rounded-lg',
            agent.has_output && 'hover:bg-muted/60',
            agent.id === selectedId && 'bg-muted',
          )}
        >
          {/* Nothing to open while its CLI has streamed none of its output. */}
          <button
            type="button"
            aria-pressed={agent.id === selectedId}
            disabled={!agent.has_output}
            onClick={() => onSelect(agent.id)}
            className="flex min-w-0 flex-1 flex-col px-2 py-1 text-start text-xs disabled:cursor-default"
          >
            <span className="w-full truncate font-medium">{agent.name || t`Subagent`}</span>
            {stateOf(agent, turnActive) === 'running' ? (
              <ActivityLineView
                activity={describeCurrentActivity(agent.events, null)}
                label={sessionStatusLabel(SessionStatus.WORKING)}
                elapsed={agent.startedAt != null ? formatClock(now - agent.startedAt) : null}
                className="mt-0 py-0"
              />
            ) : (
              <span className="flex w-full min-w-0 items-center gap-1 text-muted-foreground">
                {agent.state === 'done' && <Check className="h-3.5 w-3.5 flex-shrink-0" />}
                <span className="flex-shrink-0">{agent.state === 'done' ? <Trans>Done</Trans> : <Trans>Stopped</Trans>}</span>
                <span className="min-w-0 truncate">{agent.last_words}</span>
              </span>
            )}
          </button>
          {stateOf(agent, turnActive) !== 'running' && (
            <button
              type="button"
              data-testid="subagent-dismiss"
              aria-label={t`Remove from list`}
              title={t`Remove from list`}
              onClick={() => onDismiss(agent)}
              className="me-1 flex-shrink-0 rounded p-1 text-muted-foreground hover:bg-background hover:text-foreground"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

interface SubagentStreamProps {
  items: FlowData[];
  agent: ShownSubagent;
  onBack: () => void;
  runningAs?: Agent | null;
  process?: AgenticProcess | null;
}

/** One subagent's own output, in place of the main chat. */
export function SubagentStream(props: SubagentStreamProps) {
  // Its grouper is made for one agent: another subagent gets a fresh one.
  return <OneSubagentStream key={props.agent.id} {...props} />;
}

function OneSubagentStream({ items, agent, onBack, runningAs, process }: SubagentStreamProps) {
  const { t } = useLingui();
  const groups = useTurnGroups(items, agent.id);
  return (
    <div className="px-4 py-2">
      <div className="mb-2 flex items-center gap-2 border-b pb-2 text-xs" data-testid="subagent-header">
        <button
          type="button"
          data-testid="subagent-back"
          onClick={onBack}
          className="flex items-center gap-1 rounded px-1 text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          <ArrowLeft className="h-3.5 w-3.5 rtl:rotate-180" />
          <Trans>Main</Trans>
        </button>
        <span className="min-w-0 truncate font-medium">{agent.name || t`Subagent`}</span>
      </div>
      {/* Also after a history reload: history rows do not say which agent wrote them. */}
      {!agent.events.length && (
        <p className="text-xs text-muted-foreground">
          <Trans>Live output is not available for this subagent.</Trans>
        </p>
      )}
      <TurnGroupsList groups={groups} worker={process?.worker_type ?? undefined} agent={runningAs} process={process} />
    </div>
  );
}
