import { useCallback } from 'react';
import { sendReply, sendToChannel } from '@sdk';
import { useCloudLoginGate } from '@src/hooks/use-cloud-login-gate';

/** Says something in a conversation, the way its own composer does: on its outside channel, or on Flowpad. */
export function useSay() {
  const ensureCloudLogin = useCloudLoginGate();
  return useCallback(
    async (conversationId: string, text: string, onChannel = false) => {
      if (onChannel) return sendToChannel(conversationId, text);
      const gate = await ensureCloudLogin();
      if (!gate.ok) throw new Error(gate.error);
      await sendReply({ conversationId }, text);
    },
    [ensureCloudLogin],
  );
}
