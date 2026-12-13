import type { ReactNode } from 'react';
import { colorForIdentityKey } from './avatar-color';

/**
 * A card in the team conversation for what an agent said or did: its avatar (the colour its plain bubbles use),
 * name and time, a line saying what kind of message it is, then the body. Steers and guest messages share it, so
 * every row of the team conversation shows who is speaking.
 */
export function AgentCard({
  senderName,
  senderId,
  timestamp,
  kind,
  children,
  ...attrs
}: {
  senderName: string;
  senderId?: string | null;
  timestamp?: string;
  kind: ReactNode;
  children: ReactNode;
  'data-testid'?: string;
  'data-status'?: string;
}) {
  const time = timestamp ? new Date(timestamp).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : '';
  return (
    <div className="my-1 flex gap-3 rounded-lg border bg-muted/20 px-3 py-2.5" {...attrs}>
      <span
        className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-sm font-semibold text-white ${colorForIdentityKey(senderId)}`}
        aria-hidden
      >
        {senderName.charAt(0).toUpperCase()}
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <span className="flex items-baseline gap-2">
          <span className="text-sm font-semibold">{senderName}</span>
          {time && <span className="text-[11px] text-muted-foreground">{time}</span>}
        </span>
        <span className="text-xs text-muted-foreground">{kind}</span>
        {children}
      </div>
    </div>
  );
}
