import { Trans } from '@lingui/react/macro';
import type { FlowData } from '@sdk';
import { Bot } from 'lucide-react';

import { subagentName } from './subagents';

/** The chat's only trace of a subagent: that it was started. Its output is in its own stream. */
export function SubagentLaunchRow({ call }: { call: FlowData }) {
  return (
    <div
      className="my-1 flex w-fit max-w-full items-center gap-1.5 rounded-md border bg-muted/40 px-2 py-1 text-xs text-muted-foreground"
      data-testid="subagent-launch"
    >
      <Bot className="h-3.5 w-3.5 flex-shrink-0" />
      <span className="flex-shrink-0 font-medium">
        <Trans>Launched subagent</Trans>
      </span>
      <span className="min-w-0 truncate">{subagentName(call)}</span>
    </div>
  );
}
