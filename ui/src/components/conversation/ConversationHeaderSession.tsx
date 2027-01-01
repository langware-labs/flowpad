import { useLingui } from '@lingui/react/macro';
import type { Conversation } from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { ContextWorkerButton } from '@src/components/workers/ContextWorkerButton';
import { useLiveSessionNote } from '@src/hooks/useConversationSessions';
import { buildConversationStatusPrompt, withLiveSessionNote } from './prompt-building';

/**
 * The conversation's own session, in its header: start one on the conversation ("read it and report its latest
 * status"), or open the one it has. A surface that starts on something narrower (the live session, on its latest
 * message) passes its own `buildPrompt`.
 */
export function ConversationHeaderSession({
  conversation,
  buildPrompt,
  testIdPrefix = 'conversation',
}: {
  conversation: Conversation | null;
  buildPrompt?: () => string;
  testIdPrefix?: string;
}) {
  const { t } = useLingui();
  // Whatever the surface asks the worker to start on, it is told about the user's open live session.
  const liveSessionNote = useLiveSessionNote(conversation?.id, useAuth().cloudUser?.id);
  if (!conversation?.id) return null;
  const write = buildPrompt ?? (() => buildConversationStatusPrompt(conversation.typeId));
  return (
    <ContextWorkerButton
      item={conversation.typeId}
      prompt={() => withLiveSessionNote(write(), liveSessionNote)}
      openTitle={t`Open the conversation session`}
      testIdPrefix={testIdPrefix}
    />
  );
}
