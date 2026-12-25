import { useEffect, useState } from 'react';
import { Trans } from '@lingui/react/macro';
import { fsManager } from '@sdk';
import type { HostMessage } from '@sdk/apps/nano-protocol';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { NanoFrame } from './NanoFrame';
import { ProposedReply, proposedText } from './ProposedReply';

/** A received app asks the host to answer the conversation with `text`: `{type, text}`. */
export const NANO_REPLY_MESSAGE = 'flowpad:nano-reply';

/**
 * A nano-app someone ELSE sent (an `app.html` on a message from another person): shown in place, but as foreign
 * HTML. Unlike an app posted on this machine (`NanoAppFrame`), its bytes run LOCKED (`NanoFrame`): no API, no state
 * key, no network. The one thing it may do is PROPOSE a reply (`flowpad:nano-reply`): the host shows the text with
 * its own Send button, and only the person's click sends it, as them, into this conversation.
 */
export function ReceivedNanoAppFrame({
  path,
  conversationId,
  title,
}: {
  path: string;
  conversationId: string;
  title?: string;
}) {
  const [full, setFull] = useState(false);
  const [html, setHtml] = useState<string | null>(null);
  const [proposed, setProposed] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    void fetch(fsManager.getServeUrl(LOCAL_COMPUTE_NODE, path), { credentials: 'include' })
      .then((r) => (r.ok ? r.text() : null))
      .then((text) => current && setHtml(text));
    return () => void (current = false);
  }, [path]);

  const onMessage = ({ type, text }: HostMessage) => {
    if (type === NANO_REPLY_MESSAGE && proposedText(text)) setProposed(proposedText(text));
  };

  // Drawn where the person is looking: inside the full-size dialog while it is open, else under the block.
  const replyBar = proposed && (
    <ProposedReply text={proposed} conversationId={conversationId} onDone={() => setProposed(null)} />
  );

  if (html === null) return null;
  return (
    <div className="flex max-w-[640px] flex-col gap-2">
      <NanoFrame
        source={{ mode: 'locked', html }}
        slot="block"
        height={160}
        title={title ?? 'App'}
        testId="received-nano-app-frame"
        className="rounded-md border border-border"
        onMessage={onMessage}
      />
      <button
        type="button"
        className="self-start text-xs text-muted-foreground hover:text-foreground"
        onClick={() => setFull(true)}
        data-testid="nano-app-open-full"
      >
        <Trans>Open full-size</Trans>
      </button>
      <Dialog open={full} onOpenChange={setFull}>
        <DialogContent className="flex h-[85vh] flex-col sm:max-w-4xl">
          <DialogHeader>
            <DialogTitle>{title ?? 'App'}</DialogTitle>
          </DialogHeader>
          {/* Locked like the block: full-size is a bigger frame, never a tab with this person's API. */}
          <NanoFrame
            source={{ mode: 'locked', html }}
            slot="page"
            title={title ?? 'App'}
            className="min-h-0 flex-1 rounded-md border border-border"
            onMessage={onMessage}
          />
          {full && replyBar}
        </DialogContent>
      </Dialog>
      {!full && replyBar}
    </div>
  );
}
