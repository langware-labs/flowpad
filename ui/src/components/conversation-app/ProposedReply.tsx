import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { sendReply } from '@sdk';

/** An answer an app proposed: its words, and the person's own Send. Nothing leaves without that press. */
export function ProposedReply({
  text,
  conversationId,
  onDone,
}: {
  text: string;
  conversationId: string;
  /** Sent, or dismissed. */
  onDone: () => void;
}) {
  const { t } = useLingui();
  const [sending, setSending] = useState(false);
  const send = async () => {
    setSending(true);
    try {
      await sendReply({ conversationId }, text);
      onDone();
    } finally {
      setSending(false);
    }
  };
  return (
    <div
      data-testid="nano-reply-bar"
      className="flex items-center gap-2 rounded-md border border-border px-3 py-2 text-sm"
    >
      <span className="min-w-0 flex-1 truncate">
        <Trans>Reply:</Trans> <b>{text}</b>
      </span>
      <button
        type="button"
        className="rounded-md bg-primary px-3 py-1 text-primary-foreground disabled:opacity-60"
        disabled={sending}
        onClick={() => void send()}
      >
        <Trans>Send</Trans>
      </button>
      <button type="button" className="text-muted-foreground" onClick={onDone} aria-label={t`Dismiss`}>
        ✕
      </button>
    </div>
  );
}

/** A proposal as it may be shown: words, and not a page of them. Null when there are none. */
export const proposedText = (text: unknown): string | null =>
  (typeof text === 'string' && text.trim().slice(0, 500)) || null;
