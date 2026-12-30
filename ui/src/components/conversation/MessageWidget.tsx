import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Trans } from '@lingui/react/macro';
import { FSRef, fsManager, WebApp } from '@sdk';
import { APP_REPLY } from '@sdk/apps/conversation-app';
import type { NanoOpened } from '@sdk/apps/nano-protocol';
import { withStateKey } from '@sdk/apps/page-key';
import { ProposedReply, proposedText } from '@src/components/conversation-app/ProposedReply';
import { NanoFrame, type NanoSource } from '@src/components/nano-app/NanoFrame';
import { hostSkin } from '@src/components/nano-app/skin';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { valueAt } from '@src/components/value-viewer/value-file';
import { cn } from '@src/lib/utils';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { STATE_KEY_PARAM } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { dockPointerForLocalFile } from './attachment-url';

interface MessageWidgetProps {
  /** The app's file on this computer. */
  path: string;
  messageId: string;
  conversationId: string;
  title?: string;
  /** Somebody else sent it: its bytes are foreign HTML. */
  received: boolean;
  /** The value a received app was sent with (`<kind>.value.json`), on this computer. */
  valuePath?: string | null;
}

/**
 * The nano-app (one `.html` file, `ts_sdk/src/apps/nano.ts`) a message carries, shown in the message: its `block`.
 *
 * - **Posted on this computer:** it runs as an app of this computer, handed ONE thing, the state key of the message
 *   (`WebApp.messageKey`), through which it reads what it was opened on. Its page opens in a tab, with the same key.
 * - **Received:** it runs LOCKED (no API, no key, no network) and is handed the value it was sent with. Its page is
 *   the full-size view here, never a tab with this person's API.
 *
 * Either may propose a reply (`conversation.reply`, as a conversation app does): the person's own Send sends it.
 */
export function MessageWidget({ path, messageId, conversationId, title = 'App', received, valuePath }: MessageWidgetProps) {
  const { navigation } = useDockNavigation();
  const [full, setFull] = useState(false);
  const [proposed, setProposed] = useState<string | null>(null);
  // The theme in the address is for the first paint only; a later change is pushed to the frame, so the address —
  // and with it the loaded app — stays the same.
  const [firstTheme] = useState(() => hostSkin().theme);
  // Neither a message's key nor what it was sent with ever changes: asked once per message, not once per mount.
  const { data: key = null } = useQuery({
    queryKey: ['nano-app-key', messageId],
    queryFn: () => WebApp.messageKey(messageId),
    staleTime: Infinity,
    enabled: !received,
  });
  const { data: sent } = useQuery({
    queryKey: ['received-app', path, valuePath ?? null],
    queryFn: async () => {
      const [html, input] = await Promise.all([new FSRef(path, LOCAL_COMPUTE_NODE).read(), valuePath ? valueAt(valuePath) : null]);
      return { html, input: input as NanoOpened['input'] };
    },
    staleTime: Infinity,
    enabled: received,
  });
  const source = useMemo((): NanoSource | null => {
    if (received) return sent ? { mode: 'locked', html: sent.html } : null;
    const query = new URLSearchParams({ slot: 'block', theme: firstTheme });
    const src = key ? withStateKey(`${fsManager.getServeUrl(LOCAL_COMPUTE_NODE, path)}?${query}`, key) : undefined;
    return { mode: 'own', src };
  }, [received, sent, path, key, firstTheme]);
  if (!source) return null;

  const shown = {
    source,
    title,
    opened: { input: sent?.input },
    onOutput: (name: string, data: unknown) => name === APP_REPLY && setProposed(proposedText((data as { text?: unknown } | null)?.text)),
  };
  const openPage = () =>
    received ? setFull(true) : navigation.openDock(dockPointerForLocalFile(path).withOption(STATE_KEY_PARAM, key));
  // Drawn where the person is looking: inside the full-size dialog while it is open, else under the block.
  const reply = proposed && <ProposedReply text={proposed} conversationId={conversationId} onDone={() => setProposed(null)} />;
  return (
    <div className={cn('flex flex-col gap-2', received && 'max-w-[640px]')}>
      <NanoFrame
        {...shown}
        slot="block"
        fit="content"
        height={160}
        testId={received ? 'received-nano-app-frame' : 'nano-app-frame'}
        className="rounded-md border border-border"
        onOpen={(slot) => slot === 'page' && openPage()}
      />
      {received && (
        <button
          type="button"
          className="self-start text-xs text-muted-foreground hover:text-foreground"
          onClick={openPage}
          data-testid="nano-app-open-full"
        >
          <Trans>Open full-size</Trans>
        </button>
      )}
      <Dialog open={full} onOpenChange={setFull}>
        <DialogContent className="flex h-[85vh] flex-col sm:max-w-4xl">
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
          </DialogHeader>
          <NanoFrame {...shown} slot="page" className="min-h-0 flex-1 rounded-md border border-border" />
          {reply}
        </DialogContent>
      </Dialog>
      {!full && reply}
    </div>
  );
}
