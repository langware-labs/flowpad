/**
 * The composer's list of this turn's subagents, and one subagent's own stream (FLOWPAD-2352).
 */
import { Trans, useLingui } from '@lingui/react/macro';
import { FlowElementTypes, SessionStatus, sessionStatusLabel, type Agent, type AgenticProcess, type FlowData } from '@sdk';
import { ArrowLeft, Check, X } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { useTurnGroups } from '@src/components/floating-chat/groupTurnEvents';
import { listSubagents, type Subagent } from '@src/components/floating-chat/subagents';
import { formatClock } from '@src/components/lens-viewer/shared/format-utils';
import { cn } from '@src/lib/utils';
import { ActivityLineView } from './ChatActivityLine';
import { describeCurrentActivity } from './current-activity';
import { TurnGroupsList } from './TurnGroupsList';

/** A dismissal is of one run: a resumed subagent comes back to the list. */
const runKey = (agent: Subagent) => `${agent.id}:${agent.runs}`;

/** Without a word from the CLI, a subagent runs for as long as the turn does. */
const stateOf = (agent: Subagent, turnActive: boolean) => agent.state ?? (turnActive ? 'running' : 'stopped');

/** This turn's subagents, and the one whose stream is open (`null` = the main chat). */
export function useSubagents(items: FlowData[]) {
  const all = useMemo(() => listSubagents(items), [items]);
  const [dismissed, setDismissed] = useState<ReadonlySet<string>>(() => new Set());
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const subagents = useMemo(() => all.filter((agent) => !dismissed.has(runKey(agent))), [all, dismissed]);
  const selected = subagents.find((agent) => agent.id === selectedId) ?? null;
  /** Take a finished subagent off the list; its open stream closes with it. */
  const dismiss = (agent: Subagent) => setDismissed((keys) => new Set(keys).add(runKey(agent)));
  return { subagents, selected, select: setSelectedId, dismiss };
}

const REPLY_TYPES = new Set<string>([FlowElementTypes.CHAT, FlowElementTypes.TEXT]);

function lastReply(agent: Subagent): string {
  const reply = [...agent.events].reverse().find((fd) => REPLY_TYPES.has(fd.elementType));
  return String(reply?.content ?? '').trim();
}

export function SubagentList({
  subagents,
  selectedId,
  onSelect,
  onDismiss,
  turnActive,
}: {
  subagents: Subagent[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onDismiss: (agent: Subagent) => void;
  turnActive: boolean;
}) {
  const { t } = useLingui();
  const running = subagents.some((agent) => stateOf(agent, turnActive) === 'running');
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [running]);

  if (!subagents.length) return null;
  return (
    <div className="mx-3 mt-2 flex max-h-48 flex-shrink-0 flex-col overflow-y-auto rounded-xl border p-1">
      {subagents.map((agent) => (
        <div
          key={agent.id}
          data-testid="subagent-entry"
          className={cn(
            'flex w-full flex-shrink-0 items-center rounded-lg hover:bg-muted/60',
            agent.id === selectedId && 'bg-muted',
          )}
        >
          <button
            type="button"
            aria-pressed={agent.id === selectedId}
            onClick={() => onSelect(agent.id)}
            className="flex min-w-0 flex-1 flex-col px-2 py-1 text-start text-xs"
          >
            <span className="w-full truncate font-medium">{agent.name}</span>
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
                <span className="min-w-0 truncate">{lastReply(agent) || agent.result}</span>
              </span>
            )}
          </button>
          {agent.state === 'done' && (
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

/** One subagent's own output, in place of the main chat. */
export function SubagentStream({
  items,
  agent,
  onBack,
  worker,
  runningAs,
  process,
}: {
  items: FlowData[];
  agent: Subagent;
  onBack: () => void;
  worker?: string;
  runningAs?: Agent | null;
  process?: AgenticProcess | null;
}) {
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
        <span className="min-w-0 truncate font-medium">{agent.name}</span>
      </div>
      {agent.events.length === 0 && (
        <p className="text-xs text-muted-foreground">
          <Trans>Live output is not available for this subagent.</Trans>
        </p>
      )}
      <TurnGroupsList groups={groups} worker={worker} agent={runningAs} process={process} />
    </div>
  );
}
