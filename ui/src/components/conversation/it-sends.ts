import type { FlowMessage } from '@sdk';

/** The agent an IT conversation's newest request asks, and how many machines answered it; null when no request names
 *  its agent (a conversation from before operations). */
export function itOperationOf(fms: readonly FlowMessage[]): { agentId: string; machines: number } | null {
  const at = (fm: FlowMessage) => String(fm.created_date ?? '');
  const latest = fms
    .filter((fm) => fm.it_request?.agent_id)
    .reduce<FlowMessage | null>((held, fm) => (!held || at(fm) > at(held) ? fm : held), null);
  const request = latest?.it_request;
  if (!request?.agent_id) return null;
  // Only its agent answers it: the owner may post into their own thread, but only ever as themselves.
  const answers = fms.filter(
    (fm) => request.send_id && fm.it_reply?.send_id === request.send_id && fm.sender_id === request.agent_id,
  );
  const machines = new Set(answers.map((fm) => fm.it_reply!.node_typeid)).size;
  return { agentId: request.agent_id, machines };
}
