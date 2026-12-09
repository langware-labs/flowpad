import { useEffect, useRef, useState } from 'react';
import { Trans } from '@lingui/react/macro';
import { fsManager, NANO_SIZE_MESSAGE, sendReply } from '@sdk';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { NANO_BLOCK_MAX_HEIGHT } from './NanoAppFrame';

/** A received app asks the host to answer the conversation with `text`: `{type, text}`. */
export const NANO_REPLY_MESSAGE = 'flowpad:nano-reply';
/** Scripts only: no same origin, so the page reaches no Flowpad API, cookie or storage of this person's. */
const FOREIGN_SANDBOX = 'allow-scripts';

/**
 * A nano-app someone ELSE sent (an `app.html` on a message from another person): shown in place, but as foreign
 * HTML. Unlike an app posted on this machine (`NanoAppFrame`, tier 1), it runs with no API and no state key —
 * its bytes are loaded as `srcdoc` in a scripts-only sandbox. The one thing it may do is PROPOSE a reply
 * (`flowpad:nano-reply`): the host shows the text with its own Send button, and only the person's click sends it,
 * as them, into this conversation.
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
  const frame = useRef<HTMLIFrameElement>(null);
  const bigFrame = useRef<HTMLIFrameElement>(null);
  const [full, setFull] = useState(false);
  const [html, setHtml] = useState<string | null>(null);
  const [height, setHeight] = useState(0);
  const [proposed, setProposed] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  useEffect(() => {
    let current = true;
    void fetch(fsManager.getServeUrl(LOCAL_COMPUTE_NODE, path), { credentials: 'include' })
      .then((r) => (r.ok ? r.text() : null))
      .then((text) => current && setHtml(text));
    return () => void (current = false);
  }, [path]);

  useEffect(() => {
    const onGuest = (event: MessageEvent) => {
      const from = event.source;
      if (!from || (from !== frame.current?.contentWindow && from !== bigFrame.current?.contentWindow)) return;
      const data = event.data as { type?: string; height?: unknown; text?: unknown } | null;
      if (data?.type === NANO_SIZE_MESSAGE && typeof data.height === 'number') setHeight(data.height);
      else if (data?.type === NANO_REPLY_MESSAGE && typeof data.text === 'string' && data.text.trim())
        setProposed(data.text.trim().slice(0, 500));
    };
    window.addEventListener('message', onGuest);
    return () => window.removeEventListener('message', onGuest);
  }, []);

  const send = async () => {
    if (!proposed) return;
    setSending(true);
    try {
      await sendReply({ conversationId }, proposed);
      setProposed(null);
    } finally {
      setSending(false);
    }
  };

  // Drawn where the person is looking: inside the full-size dialog while it is open, else under the block.
  const replyBar = proposed && (
    <div
      data-testid="nano-reply-bar"
      className="flex items-center gap-2 rounded-md border border-border px-3 py-2 text-sm"
    >
      <span className="min-w-0 flex-1 truncate">
        <Trans>Reply:</Trans> <b>{proposed}</b>
      </span>
      <button
        type="button"
        className="rounded-md bg-primary px-3 py-1 text-primary-foreground disabled:opacity-60"
        disabled={sending}
        onClick={() => void send()}
      >
        <Trans>Send</Trans>
      </button>
      <button type="button" className="text-muted-foreground" onClick={() => setProposed(null)} aria-label="Dismiss">
        ✕
      </button>
    </div>
  );

  if (html === null) return null;
  return (
    <div className="flex max-w-[640px] flex-col gap-2">
      <iframe
        ref={frame}
        srcDoc={html}
        title={title ?? 'App'}
        sandbox={FOREIGN_SANDBOX}
        data-testid="received-nano-app-frame"
        className="block w-full rounded-md border border-border bg-background"
        style={{ height: Math.min(height || 160, NANO_BLOCK_MAX_HEIGHT) }}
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
          {/* The same foreign sandbox as the block: full-size is a bigger frame, never a tab with this person's API. */}
          <iframe
            ref={bigFrame}
            srcDoc={html}
            title={title ?? 'App'}
            sandbox={FOREIGN_SANDBOX}
            className="min-h-0 w-full flex-1 rounded-md border border-border bg-background"
          />
          {full && replyBar}
        </DialogContent>
      </Dialog>
      {!full && replyBar}
    </div>
  );
}
