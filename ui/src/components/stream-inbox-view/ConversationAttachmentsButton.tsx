import { useState } from 'react';
import { Trans } from '@lingui/react/macro';
import { Loader2, Paperclip } from 'lucide-react';
import { Conversation } from '@sdk/entities/conversation';
import type { ListedFile } from '@sdk/entities/flow-message';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { dockPointerForLocalFile } from '@src/components/conversation/attachment-url';
import { attachmentFileName } from '@src/components/conversation/ChannelMessageExtras';

/** The StreamInbox row's paperclip (mounted only when the count is above 0); opening it lists the files.
 *  Clicking a file does what clicking its chip in the message does — open it when it is
 *  on this machine — otherwise opens the conversation at that message, where it downloads. */
export function ConversationAttachmentsButton({
  conversationId,
  count,
  label,
}: {
  conversationId: string;
  count: number;
  label?: string;
}) {
  const { navigation } = useDockNavigation();
  const [items, setItems] = useState<ListedFile[] | null>(null);
  const onOpenChange = (open: boolean) => {
    if (open) Conversation.attachments(conversationId).then(setItems, () => setItems([]));
  };
  const openItem = (item: ListedFile) => {
    const local = item.attachment.local_path;
    navigation.openDock(
      local
        ? dockPointerForLocalFile(local)
        : DockPointer.forConversation(conversationId, { messageId: item.message_id }),
    );
  };

  return (
    <Popover onOpenChange={onOpenChange}>
      <PopoverTrigger asChild>
        <button
          type="button"
          data-testid="stream-inbox-row-attachments"
          onClick={(e) => e.stopPropagation()}
          className={
            label
              ? 'inline-flex min-h-11 items-center gap-2 text-sm font-medium'
              : 'ms-1 inline-flex shrink-0 items-center gap-0.5 font-normal text-muted-foreground hover:text-foreground'
          }
        >
          <Paperclip className="h-3.5 w-3.5" />
          {label}
          <span className="tabular-nums">{count}</span>
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className={label ? 'w-72 p-1 [&_button]:min-h-11' : 'w-72 p-1'}
        onClick={(e) => e.stopPropagation()}
      >
        {items === null ? (
          <div className="flex justify-center p-2">
            <Loader2 className="h-4 w-4 animate-spin" />
          </div>
        ) : items.length === 0 ? (
          <div className="p-2 text-xs text-muted-foreground">
            <Trans>No attachments</Trans>
          </div>
        ) : (
          items.map((item) => (
            <button
              key={`${item.message_id}:${item.attachment.data}`}
              type="button"
              data-testid="stream-inbox-attachment-item"
              onClick={() => openItem(item)}
              className="flex w-full items-center gap-2 rounded px-2 py-1 text-start text-xs hover:bg-accent"
            >
              <Paperclip className="h-3 w-3 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate">{attachmentFileName(item.attachment)}</span>
              {item.ts && (
                <span className="shrink-0 text-muted-foreground">{new Date(item.ts).toLocaleDateString()}</span>
              )}
            </button>
          ))
        )}
      </PopoverContent>
    </Popover>
  );
}
