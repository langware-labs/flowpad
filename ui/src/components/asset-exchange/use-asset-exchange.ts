/** The asset lines of a conversation: what `conversation.assets` says, read again whenever it changes. */
import { useCallback, useEffect, useMemo } from 'react';
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ASSET_NEED_TYPE,
  ASSET_REQUEST_TYPE,
  ASSET_SHARE_TYPE,
  AssetExchange,
  dataContext,
  isTypeId,
  type AssetExchangeLine,
  type AssetValue,
} from '@sdk';
import { AttachmentType, carriedValue, type FlowMessage } from '@sdk/entities/flow-message';
import { useConversationMessages } from '@src/components/conversation/conversation-messages-query';

const KINDS = [ASSET_NEED_TYPE, ASSET_REQUEST_TYPE, ASSET_SHARE_TYPE] as const;
const NO_LINES: AssetExchangeLine[] = [];
const keyOf = (conversationId: string) => ['asset-exchange', conversationId] as const;

/** What a message says about an asset: this conversation needs it, its sender needs it, or here it is. */
export function assetValueOf(fm: FlowMessage): { kind: (typeof KINDS)[number]; value: AssetValue } | null {
  for (const kind of KINDS) {
    const value = carriedValue<AssetValue>(fm.attachment, kind)?.value;
    if (value && isTypeId(value.asset?.typeid)) return { kind, value };
  }
  return null;
}

interface AssetLines {
  lines: AssetExchangeLine[];
  /** Whether a message is drawn by its asset's line alone: its text is not what the sender wrote. */
  drawnByLine: (fm: FlowMessage | null | undefined) => boolean;
}

/** Without a machine to install on (a page on the hub) only what the messages say is known. */
function linesOfMessages(messages: readonly FlowMessage[]): AssetExchangeLine[] {
  const lines = new Map<string, AssetExchangeLine>();
  const inOrder = [...messages].sort((a, b) => Number(new Date(a.created_date ?? 0)) - Number(new Date(b.created_date ?? 0)));
  for (const fm of inOrder) {
    const said = assetValueOf(fm);
    if (!said || !fm.id) continue;
    const known = lines.get(said.value.asset.typeid);
    const needed = said.kind === ASSET_NEED_TYPE;
    if (known) known.needed ||= needed;
    else
      lines.set(said.value.asset.typeid, {
        asset: said.value.asset,
        needed,
        message_id: fm.id,
        state: 'not_found',
        local: '',
        source: '',
        source_name: '',
        removable: false,
        requesters: [],
        sent_to: [],
        shared_with: [],
        reason: '',
      });
  }
  return [...lines.values()];
}

export function useAssetExchange(conversationId: string | null | undefined): AssetLines {
  const messages = useConversationMessages(conversationId);
  const here = dataContext.caps.localFiles;
  // Nothing is asked for a conversation where nobody spoke of an asset. An asset attached to an ordinary message
  // counts once somebody names it, so every message that carries one says "read again".
  const stamp = useMemo(() => {
    if (!messages.some((fm) => assetValueOf(fm))) return '';
    return messages.flatMap((fm) => ((fm.attachment ?? []).some((a) => a?.attachment_type === AttachmentType.TYPE_ID) ? [fm.id] : [])).join();
  }, [messages]);
  const client = useQueryClient();
  const { data, isPending } = useQuery({
    queryKey: [...keyOf(conversationId ?? ''), stamp],
    queryFn: () => new AssetExchange(conversationId!).list(),
    enabled: here && !!conversationId && !!stamp,
    placeholderData: keepPreviousData,
  });
  useEffect(() => {
    if (!here || !conversationId || !stamp) return undefined;
    return new AssetExchange(conversationId).onChanged(() => void client.invalidateQueries({ queryKey: keyOf(conversationId) }));
  }, [here, client, conversationId, stamp]);
  return useMemo(() => {
    const lines = !stamp ? NO_LINES : here ? (data ?? NO_LINES) : linesOfMessages(messages);
    const named = new Set(lines.map((line) => line.asset.typeid));
    const drawnByLine = (fm: FlowMessage | null | undefined) => {
      const said = fm ? assetValueOf(fm) : null;
      // A value no line was made of (a broken one) leaves its message where it is.
      return !!said && !said.value.said && ((here && isPending) || named.has(said.value.asset.typeid));
    };
    return { lines, drawnByLine };
  }, [here, stamp, data, isPending, messages]);
}

/** Read a conversation's lines again. */
export function useReadLinesAgain(conversationId: string): () => Promise<void> {
  const client = useQueryClient();
  return useCallback(() => client.invalidateQueries({ queryKey: keyOf(conversationId) }), [client, conversationId]);
}

/** Whether a line is also pinned on top: there is something here for this person to do, or to wait for. */
export function isPinned(line: AssetExchangeLine): boolean {
  if (line.state === 'available') return line.requesters.some((who) => !who.me);
  return line.needed || line.requesters.length > 0 || line.state === 'installing' || line.state === 'failed';
}
