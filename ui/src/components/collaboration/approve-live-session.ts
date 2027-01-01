import type { RemoteWorkerSession, SessionReplyPolicy } from '@sdk';
import { withProject } from '@src/components/workers/ask-project';

/**
 * The host's Approve, in the live-session view and on its card in the conversation. Asks for a project when the
 * conversation has none; closing the question approves nothing. `replyPolicy` is a prompt request's Run & Update (auto)
 * or Run (review), set first: the turn starts on approve. `turnKinds` is what the host left ticked.
 */
export async function approveLiveSession(
  session: RemoteWorkerSession,
  { replyPolicy, turnKinds }: { replyPolicy?: SessionReplyPolicy; turnKinds?: string[] } = {},
): Promise<void> {
  if (replyPolicy && session.effectiveReplyPolicy !== replyPolicy) await session.setReplyPolicy(replyPolicy);
  await withProject((choice) => session.approve(choice, turnKinds));
}
