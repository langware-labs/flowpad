import { useState, type ReactNode } from 'react';
import { t } from '@lingui/core/macro';
import * as HoverCard from '@radix-ui/react-hover-card';
import { Paperclip } from 'lucide-react';

/** A message's attachment chips: one is shown as it is; several fold into one chip with their
 *  count, and hovering (or clicking) it opens the strip. Once opened the strip stays mounted,
 *  so a window a chip opened outlives the hover. */
export function MessageAttachmentsChip({ chips }: { chips: ReactNode[] }) {
  const [open, setOpen] = useState(false);
  const [mounted, setMounted] = useState(false);
  const change = (next: boolean) => {
    setOpen(next);
    if (next) setMounted(true);
  };
  if (chips.length === 0) return null;
  if (chips.length === 1) return <div className="flex flex-wrap gap-1">{chips}</div>;
  return (
    <HoverCard.Root open={open} onOpenChange={change} openDelay={100}>
      <HoverCard.Trigger asChild>
        <button
          type="button"
          data-testid="message-attachments-chip"
          aria-label={t`Attachments`}
          onClick={() => change(true)}
          className="inline-flex h-6 items-center gap-1 rounded-full border border-border px-2.5 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <Paperclip className="h-3 w-3" />
          <span className="tabular-nums">{chips.length}</span>
        </button>
      </HoverCard.Trigger>
      <HoverCard.Portal forceMount={mounted || undefined}>
        <HoverCard.Content
          forceMount={mounted || undefined}
          align="start"
          sideOffset={4}
          data-testid="message-attachments-strip"
          className="z-50 flex max-w-md flex-wrap gap-1 rounded-md border bg-popover p-1.5 text-popover-foreground shadow-md outline-none data-[state=closed]:hidden"
        >
          {chips}
        </HoverCard.Content>
      </HoverCard.Portal>
    </HoverCard.Root>
  );
}
