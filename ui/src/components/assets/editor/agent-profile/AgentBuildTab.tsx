/**
 * Where an agent is made: its instructions, with the assistant that changes them on request, and a chat that tries
 * the agent on this computer. The hub page shows the published instructions only: there is nothing to run there.
 */
import type { Agent, Deployment } from '@sdk';
import { isHubOnly } from '@sdk/utils/hub-runtime';
import { Trans, useLingui } from '@lingui/react/macro';
import { type ReactNode, useEffect, useState } from 'react';

import { useAgentLauncher } from '@src/components/agents/use-agent-launcher';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import { AgentRequestLine } from './AgentRequestLine';
import { DeployedAgentChatPanel } from './DeployedAgentChatPanel';
import { runAgentHere } from './run-here';

const CARD = 'flex min-h-72 flex-col overflow-hidden rounded-md border border-input lg:min-h-0';

export function AgentBuildTab({
  agent,
  instructions,
  built,
  local,
  settled,
  onStarted,
}: {
  agent: Agent;
  /** The instructions editor. */
  instructions: ReactNode;
  /** The agent has instructions: there is something to run. */
  built: boolean;
  /** The agent's deployment on this computer, when it runs here. */
  local: Deployment | null;
  /** `local` is known: until then the chat would open without the conversation it remembers. */
  settled: boolean;
  onStarted: () => void | Promise<void>;
}) {
  const { t } = useLingui();
  const hub = isHubOnly();
  const { currentDock } = useDockNavigation();
  const { launch, busyId } = useAgentLauncher();

  /** The project's one local deployment, with this agent as its main one. */
  const start = async () => {
    const deployment = await runAgentHere(agent);
    if (!deployment) throw new Error(t`It did not start on this computer.`);
    await onStarted();
    return deployment;
  };

  return (
    <div
      className={
        hub ? 'flex min-h-0 flex-1 flex-col' : 'grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]'
      }
      data-testid="agent-build"
    >
      <section className={hub ? `${CARD} flex-1` : CARD} aria-label={t`Instructions`}>
        <div className="flex h-10 shrink-0 items-center border-b border-input px-4 text-sm font-medium">
          <Trans>Instructions</Trans>
        </div>
        {instructions}
        {!hub && <AgentChannelsBlock agent={agent} />}
        {!hub && <AgentRequestLine agent={agent} />}
      </section>
      {!hub && (
        <section className={CARD} aria-label={t`Try it`} data-testid="agent-try">
          {settled && (
            <DeployedAgentChatPanel
              agent={agent}
              deployment={local}
              trying={{
                start,
                openFull: () => void launch(agent, currentDock?.scopeProjectId ?? null),
                openingFull: busyId === agent.id,
                notYet: !built
                  ? t`Nothing to talk to yet. Write its instructions first.`
                  : !agent.project_id
                    ? t`Move the agent into a project to try it here.`
                    : null,
              }}
            />
          )}
        </section>
      )}
    </div>
  );
}

/** What Flowpad adds to the agent's instructions about its channels — read-only, so a person sees exactly
 *  what the agent is told (its address, how it sends, who it hears from). Nothing without a built-in email. */
function AgentChannelsBlock({ agent }: { agent: Agent }) {
  const [text, setText] = useState('');
  useEffect(() => {
    let live = true;
    void agent
      .channelsBlock()
      .then((next) => live && setText(next))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [agent]);
  if (!text) return null;
  return (
    <details className="shrink-0 border-t border-input px-4 py-2 text-xs" data-testid="agent-channels-block">
      <summary className="cursor-pointer font-medium text-muted-foreground">
        <Trans>Channels: added by Flowpad, read-only</Trans>
      </summary>
      <pre className="mt-1 max-h-40 overflow-y-auto whitespace-pre-wrap font-sans">{text.replace(/^## .*\n/, '')}</pre>
    </details>
  );
}
