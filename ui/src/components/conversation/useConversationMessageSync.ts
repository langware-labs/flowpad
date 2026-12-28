import { useEffect, useRef, useState } from 'react';
import { cloudManager, type FlowMessage } from '@sdk';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { syncConversationMessages } from '@src/components/stream-inbox-view/stream-inbox-api';
import { loadedPointers } from './conversation-messages-query';

/**
 * Pull a conversation's hub messages into the local copy: on open and when the hub is back (what was said
 * meanwhile, comments included, is not said again), then only when the conversation lists a message this machine does not
 * have. A message that arrives live is already stored when it is listed, so it asks
 * for nothing — each pull reads the conversation's whole message list from the hub.
 *
 * `messages`: the loaded ones, null until they are read. A listed message older than all of them is not missing: it is
 * past the loaded window ("load older" brings it).
 */
export function useConversationMessageSync(
  conversationId: string,
  agentId: string | undefined,
  pointers: { id: string }[],
  messages: FlowMessage[] | null,
): void {
  // The conversation whose pull on open is over: until then a message may be missing only because it is on its way.
  const [opened, setOpened] = useState<string | null>(null);
  // Asked for already, so a message the hub cannot give is asked for once per open.
  const askedRef = useRef(new Set<string>());

  useEffect(() => {
    // The hub page reads the hub itself; there is no local copy to pull into.
    if (!conversationId || isHubOnly()) return;
    let current = true;
    askedRef.current = new Set();
    setOpened(null);
    const pullAll = () =>
      syncConversationMessages(conversationId, agentId).catch(() => {
        // Hub offline / not configured — the local query still renders what we already have.
      });
    void pullAll().finally(() => {
      if (current) setOpened(conversationId);
    });
    const offHubBack = cloudManager.onHubBack(() => void pullAll());
    return () => {
      current = false;
      offHubBack();
    };
  }, [agentId, conversationId]);

  useEffect(() => {
    if (opened !== conversationId || !messages) return;
    const asked = askedRef.current;
    const loaded = new Set(messages.map((message) => message.id));
    const missing = loadedPointers(pointers, loaded)
      .map((pointer) => pointer.id)
      .filter((id) => !loaded.has(id) && !asked.has(id));
    if (!missing.length) return;
    missing.forEach((id) => asked.add(id));
    void syncConversationMessages(conversationId, agentId, missing).catch(() => {
      missing.forEach((id) => asked.delete(id)); // the hub was away: asked for again with the next change
    });
  }, [agentId, conversationId, messages, opened, pointers]);
}
