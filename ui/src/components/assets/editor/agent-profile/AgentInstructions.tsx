import { dataContext, type Agent } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { type ReactNode, useEffect, useState } from 'react';

import { AgentRequestLine } from './AgentRequestLine';

/** The agent's instructions, with the assistant that changes them on request under them. The hub shows the published
 *  text only: there is nothing to write there. */
export function AgentInstructions({ agent, editor }: { agent: Agent; editor: ReactNode }) {
  const { t } = useLingui();
  const hub = !dataContext.caps.localFiles;
  return (
    <section
      className="flex h-[370px] flex-col overflow-hidden rounded-md border border-input"
      aria-label={t`Agent instructions`}
      data-testid="agent-instructions"
    >
      {editor}
      {!hub && <AgentChannelsBlock agent={agent} />}
      {!hub && <AgentRequestLine agent={agent} />}
    </section>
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
