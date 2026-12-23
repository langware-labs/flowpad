import { keepPreviousData, useQuery } from '@tanstack/react-query';
import type { Conversation } from '@sdk';

/**
 * Who the next reply goes to (`to`) and copies (`cc`) on a channel whose people are a message's recipients
 * (email), as the send itself resolves it. Undefined on every other channel, and until it is known.
 * Asked again when the conversation's people change, or the message being answered: the picked one, else the newest.
 */
export function useReplyPeople(conversation: Conversation, answeringId?: string | null) {
  const enabled = conversation.copiesPeople;
  // Reading the newest message walks the whole log: only where it decides the answer.
  const newestId = enabled && !answeringId ? conversation.latestMessagePointer?.id : null;
  const { data } = useQuery({
    queryKey: ['reply-people', conversation.id, answeringId ?? null, conversation.address ?? null, newestId ?? null],
    queryFn: () => conversation.replyPeople(answeringId),
    enabled,
    // The line keeps its people while the next answer is on its way.
    placeholderData: keepPreviousData,
  });
  return data;
}
