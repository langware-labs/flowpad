import type { ReactNode } from 'react';
import { X } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import type { IChatRoom } from '@sdk';
import { SourceChip, useChannelAttribution } from '@src/components/conversation/channel-attribution';

/** A room as a pickable line of a list: logo, name, "<channel> room", then `note` and the caller's tail. */
export function RoomRow({
  room,
  onClick,
  disabled,
  note,
  testId,
  children,
}: {
  room: IChatRoom;
  onClick: () => void;
  disabled?: boolean;
  /** After "<channel> room". */
  note?: ReactNode;
  testId: string;
  children?: ReactNode;
}) {
  const { attributionForChannel } = useChannelAttribution();
  const attribution = attributionForChannel(room.channel);
  const channel = attribution?.label ?? room.channel;
  return (
    <button
      type="button"
      className="flex w-full items-center gap-2 px-3 py-2 text-start text-sm hover:bg-muted disabled:hover:bg-transparent"
      onClick={onClick}
      disabled={disabled}
      data-testid={testId}
    >
      <SourceChip attribution={attribution} iconOnly />
      <span className="flex-1 truncate">{room.name || room.address}</span>
      <span className="truncate text-xs text-muted-foreground">
        <Trans>{channel} room</Trans>
        {note}
      </span>
      {children}
    </button>
  );
}

/** A titled, bordered list: the stakeholder boxes of the People tab and of a card. */
export function Card({ title, count, testId, children }: { title: ReactNode; count?: number; testId: string; children: ReactNode }) {
  return (
    <div className="flex flex-col divide-y rounded-md border" data-testid={testId}>
      <div className="flex items-center gap-2 px-3 py-2 text-xs font-semibold">
        {title}
        {count !== undefined && (
          <span className="rounded-full bg-muted px-1.5 text-[10px] font-medium text-muted-foreground">{count}</span>
        )}
      </div>
      {children}
    </div>
  );
}

export function DetachButton({ onClick, testId, label }: { onClick: () => void; testId: string; label?: string }) {
  const { t } = useLingui();
  const title = label ?? t`Detach from this project`;
  return (
    <button
      type="button"
      className="ms-auto rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
      title={title}
      aria-label={title}
      onClick={onClick}
      data-testid={testId}
    >
      <X className="size-3.5" />
    </button>
  );
}
