import { useMemo } from 'react';
import type { Conversation, FlowMessage } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { conversationMessagesRequest } from './conversation-messages-query';

/** Whether the Context tab has anything in it: something linked to the conversation, or carried by a message. The
 *  messages are the view's own request, so this asks for nothing more. */
export function useHasContext(conversationId: string, conversation: Conversation | null | undefined): boolean {
  const request = useMemo(() => conversationMessagesRequest(conversationId), [conversationId]);
  const { data: messages = [] } = useEntitiesQuery<FlowMessage>(request, { enabled: !!conversationId });
  return (
    !!conversation?.sharedContextEntities.length ||
    !!conversation?.privateContextEntities.length ||
    messages.some((m) => !!m.attachment?.length || !!m.sharedContextEntities.length)
  );
}
