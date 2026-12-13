import { useEffect, useMemo, useState } from 'react';
import { ComputeNode, QueryRequest, remoteAccess } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { isUserMachine } from '@src/hooks/use-sandboxes';
import { rememberRemoteControlMachine, remoteControlMachineOf } from './machine-of-conversation';

/**
 * The machine a Remote control conversation drives, when neither the conversation nor the address says: each of
 * the person's own connected computers that has Remote control set up is asked for its conversation, and the
 * one with this id is the machine. A machine with no device on its list is not asked: asking makes the
 * conversation. Null until found, and when `conversationId` is null.
 */
export function useRemoteControlMachine(conversationId: string | null): string | null {
  const [found, setFound] = useState<string | null>(() => remoteControlMachineOf(conversationId));
  const request = useMemo(
    () => new QueryRequest({ type: ComputeNode.type, query: null, scope: [], name: 'remote-control-machines' }),
    [],
  );
  const known = !!remoteControlMachineOf(conversationId);
  const { data: nodes } = useEntitiesQuery<ComputeNode>(request, { enabled: !!conversationId && !known });

  useEffect(() => {
    setFound(remoteControlMachineOf(conversationId));
    if (!conversationId || remoteControlMachineOf(conversationId) || !nodes) return;
    let cancelled = false;
    void Promise.all(
      nodes.filter(isUserMachine).map(async (node) => {
        try {
          if ((await remoteAccess.status(node.id)).devices_count === 0) return;
          rememberRemoteControlMachine((await remoteAccess.conversation(node.id)).conversation_id, node.id);
        } catch (error) {
          // Not this person's machine, one that is off, or one that takes no remote control.
          console.debug('[useRemoteControlMachine] no conversation for', node.id, error);
        }
      }),
    ).then(() => {
      if (!cancelled) setFound(remoteControlMachineOf(conversationId));
    });
    return () => {
      cancelled = true;
    };
  }, [conversationId, nodes]);

  return found;
}
