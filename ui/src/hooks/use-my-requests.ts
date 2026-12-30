import { useEffect, useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Conversation, ConversationKind, dataContext, helpRequests, type HelpRequestRow, settleTicket } from '@sdk';
import { subscribeToEntityOps } from '@sdk/FlowSync/entity-ops';
import { queryClient } from '@sdk/lazy';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { onReconnected } from '@sdk/tags/on-news';
import { connectionManager } from '@sdk/websocket';
import { useMyVibeTasks, waitsOn } from '@src/hooks/use-my-vibe-tasks';

const HELP_REQUESTS = ['help-requests'];
const NONE: HelpRequestRow[] = [];
/** Every list of my requests is read again: one was just asked, changed or closed. */
export const rereadMyRequests = () => queryClient.invalidateQueries({ queryKey: HELP_REQUESTS });

let live = false;
/** One subscription for every list: a ticket changed or went away here, or the connection is back. */
function keepLive() {
  if (live) return;
  live = true;
  subscribeToEntityOps(Conversation.type, (_id, _op, row) => {
    if (!row || (row as Partial<Conversation>).kind === ConversationKind.HELPDESK) void rereadMyRequests();
  });
  onReconnected(connectionManager, () => void rereadMyRequests());
}

/** Closes a help desk ticket of mine. */
export const closeTicket = (conversationId: string) =>
  settleTicket(conversationId, 'close')
    .catch((err) => console.error('[help] close ticket failed', conversationId, err))
    .then(rereadMyRequests);

/**
 * "Needs you" and "Open tasks", listed and counted once for every screen that shows them: the help button's
 * list, and My tasks on a computer and a phone.
 *
 * A desk ticket is a task, so it is in one of the two like any other. `tickets` are my open ones with no task
 * here: not on the hub yet, or from before tickets had one. They wait on the desk, so they count under "Open tasks".
 * The hub sends a request at once, so there every one is a task and there is nothing more to read.
 */
export function useMyRequests() {
  const tasks = useMyVibeTasks();
  const started = useAfterPrimaryContent();
  useEffect(keepLive, []);
  const { data: requests = NONE } = useQuery(
    { queryKey: HELP_REQUESTS, queryFn: () => helpRequests(), enabled: started && dataContext.caps.localFiles, staleTime: 0 },
    queryClient,
  );
  return useMemo(() => {
    const tabs = waitsOn(tasks);
    const tasked = new Set([...tasks.rows, ...tasks.incoming].map((row) => row.conversationId));
    const tickets = requests.filter((row) => row.kind === 'desk' && row.status === 'open' && !tasked.has(row.conversation_id));
    return {
      ...tasks,
      ...tabs,
      tickets,
      openCount: tabs.tracked.length + tickets.length,
    };
  }, [tasks, requests]);
}
