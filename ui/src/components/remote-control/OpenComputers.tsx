import { useEffect, useMemo, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { ComputeNode, QueryRequest, remoteAccess } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { isUserMachine } from '@src/hooks/use-sandboxes';
import { NODE_PARAM } from '@src/navigation/DockPointer';
import { useCurrentDock } from '@src/navigation/useDockNavigation';
import { displayMachineName } from '@src/pages/hub-home/hand-off-to-app';
import { useOpenRemoteControlConversation } from '@src/pages/hub-home/RemoteAccessLine';
import { ViewType } from '@src/types/ViewType';
import { rememberRemoteControlMachine } from './machine-of-conversation';
import { RemoteControlBanner } from './RemoteControlBanner';
import { useRemoteAccess } from './useRemoteAccess';

const reportsOpen = (node: ComputeNode) =>
  isUserMachine(node) && (node.node_config?.remote_control as { on?: boolean } | undefined)?.on === true;

/**
 * On top of every cloud screen on a phone: one strip per computer this phone can write to now, so it is never
 * forgotten open. What the hub last heard from a computer only picks which ones to ask; the computer itself answers.
 */
export function OpenComputers() {
  const request = useMemo(
    () => new QueryRequest({ type: ComputeNode.type, query: null, scope: [], name: 'open-computers' }),
    [],
  );
  const { data: nodes } = useEntitiesQuery<ComputeNode>(request);
  return (
    <div className="phone-strips" data-testid="open-computers">
      {nodes?.filter(reportsOpen).map((node) => (
        <OpenComputer key={node.id} node={node} />
      ))}
    </div>
  );
}

function OpenComputer({ node }: { node: ComputeNode }) {
  const { t } = useLingui();
  const access = useRemoteAccess(node.id, true);
  const openConversation = useOpenRemoteControlConversation();
  const dock = useCurrentDock();
  const open = access.view.state === 'open';
  const [conversationId, setConversationId] = useState<string | null>(null);
  useEffect(() => {
    if (!open) return;
    let live = true;
    void remoteAccess
      .conversation(node.id)
      .then(({ conversation_id }) => {
        rememberRemoteControlMachine(conversation_id, node.id);
        if (live) setConversationId(conversation_id);
      })
      .catch((error) => console.error('[OpenComputers] no conversation for', node.id, error));
    return () => {
      live = false;
    };
  }, [open, node.id]);

  // Its own conversation says it under the title.
  const typeId = `compute_node-${node.id}`;
  const here =
    dock?.viewType === ViewType.CONVERSATION &&
    (dock.options?.[NODE_PARAM] === typeId || (!!conversationId && dock.pointer?.includes(conversationId)));
  if (!open || here) return null;
  return (
    <RemoteControlBanner
      access={access}
      machine={displayMachineName(node.name) || t`Your computer`}
      onOpen={() => void openConversation(typeId).catch((error) => console.error(error))}
    />
  );
}
