import { useEffect, useMemo, useState } from 'react';
import { CircleAlert } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { wakeAgents, type FlowMessage } from '@sdk';
import { ActivityLineView } from '@src/components/entity-execution-panel/ChatActivityLine';
import { describeOperation } from '@src/components/entity-execution-panel/current-activity';
import { formatClock } from '@src/components/lens-viewer/shared/format-utils';
import { Button } from '@src/components/ui/button';

/** A mark that never cleared (a machine that died mid-turn) stops showing after this. */
const WORKING_MAX_MS = 15 * 60 * 1000;

const since = (message: FlowMessage) => (message.handling_at ? Date.parse(message.handling_at) : NaN);

/** Whether an agent starts or works on `message` now. */
export function isBeingHandled(message: FlowMessage | undefined, now = Date.now()): boolean {
  return !!message && now - since(message) < WORKING_MAX_MS;
}

/** The message that says how each agent is doing: its newest one still open; a working agent over a starting one
 *  (a second message sent while it starts), and a failure only while nothing else is going on. */
function openWork(messages: FlowMessage[]): FlowMessage[] {
  const rank = { failed: 0, starting: 1, working: 2 } as const;
  const byAgent = new Map<string, FlowMessage>();
  for (const message of messages) {
    const state = message.handling_state;
    if (!state || (state !== 'failed' && !isBeingHandled(message))) continue;
    const held = byAgent.get(message.handling_by ?? '');
    if (!held?.handling_state || rank[state] >= rank[held.handling_state])
      byAgent.set(message.handling_by ?? '', message);
  }
  return [...byAgent.values()];
}

/** Under the feed: what each agent of this conversation is doing with what was written to it, or that it could not
 *  start. Read from the messages, so a reload shows the same. */
export function AgentWorkLines({ conversationId, messages }: { conversationId: string; messages: FlowMessage[] }) {
  const open = useMemo(() => openWork(messages), [messages]);
  return (
    <>
      {open.map((message) =>
        message.handling_state === 'failed' ? (
          <CouldNotStart key={message.handling_by} conversationId={conversationId} message={message} />
        ) : (
          <WorkLine key={message.handling_by} message={message} />
        ),
      )}
    </>
  );
}

function WorkLine({ message }: { message: FlowMessage }) {
  const { t } = useLingui();
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);
  if (!isBeingHandled(message, now)) return null;
  const agent = message.handling_by || t`the agent`;
  const { handling_doing: doing, handling_detail: detail } = message;
  return (
    <ActivityLineView
      activity={message.handling_state === 'working' && doing ? describeOperation(doing, detail ?? '') : null}
      label={message.handling_state === 'starting' ? t`Starting ${agent}` : t`${agent} is working`}
      elapsed={formatClock(now - since(message))}
      clockFollows
    />
  );
}

function CouldNotStart({ conversationId, message }: { conversationId: string; message: FlowMessage }) {
  const { t } = useLingui();
  const [asking, setAsking] = useState(false);
  const agent = message.handling_by || t`The agent`;
  const again = async () => {
    setAsking(true);
    try {
      await wakeAgents(conversationId, message.id);
    } catch (error) {
      console.error('[AgentWorkLines] could not ask the agent to start again', error);
    } finally {
      setAsking(false);
    }
  };
  return (
    <div
      className="mt-1 flex items-center gap-2 rounded-lg border border-red-500/55 bg-red-500/10 px-3 py-1.5 text-sm text-foreground"
      role="alert"
      data-testid="agent-could-not-start"
    >
      <CircleAlert className="size-4 shrink-0" aria-hidden />
      <span className="min-w-0 flex-1">
        <Trans>{agent} could not start.</Trans>
      </span>
      <Button size="sm" variant="outline" className="shrink-0" onClick={() => void again()} disabled={asking}>
        <Trans>Try again</Trans>
      </Button>
    </div>
  );
}
