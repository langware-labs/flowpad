import { Trans } from '@lingui/react/macro';
import { FlowDataEvents, type FlowData } from '@sdk';
import { Bot } from 'lucide-react';
import { useCallback, useSyncExternalStore } from 'react';

import { subagentName } from './subagents';

/** The chat's only trace of a subagent: that it was started. Its output is in its own stream. */
export function SubagentLaunchRow({ call }: { call: FlowData }) {
  // A live frame is drawn when its tag opens, before its content (the name) has arrived.
  const subscribe = useCallback(
    (changed: () => void) => {
      call.on(FlowDataEvents.READY, changed);
      return () => void call.off(FlowDataEvents.READY, changed);
    },
    [call],
  );
  const name = useSyncExternalStore(subscribe, () => subagentName(call));
  return (
    <div
      className="my-1 flex w-fit max-w-full items-center gap-1.5 rounded-md border bg-muted/40 px-2 py-1 text-xs text-muted-foreground"
      data-testid="subagent-launch"
    >
      <Bot className="h-3.5 w-3.5 flex-shrink-0" />
      <span className="flex-shrink-0 font-medium">
        <Trans>Launched subagent</Trans>
      </span>
      <span className="min-w-0 truncate">{name}</span>
    </div>
  );
}
