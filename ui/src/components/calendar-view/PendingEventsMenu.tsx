/** The events that wait for the person's answer — the ones the rail's Calendar counts — as one button in the page's bar:
 *  a click lists them, each line as in "Events need you": it opens its event, and is answered in place. Not there when
 *  nothing waits. */
import { useState } from 'react';
import { Plural, useLingui } from '@lingui/react/macro';
import { ChevronDown } from 'lucide-react';
import type { NeedsYouItem } from '@src/components/needs-you/item';
import { NeedsYouRows } from '@src/components/needs-you/NeedsYouList';
import { Button } from '@src/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';

interface Props {
  items: NeedsYouItem[];
  selectedId: string | null;
}

export function PendingEventsMenu({ items, selectedId }: Props) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  if (items.length === 0) return null;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          className="border-amber-500/40 bg-amber-500/10 hover:bg-amber-500/20"
          title={t`Events you have not answered`}
          data-testid="calendar-pending"
        >
          <Plural value={items.length} one="# pending event" other="# pending events" />
          <ChevronDown className="text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className="flex max-h-[60vh] w-[760px] max-w-[calc(100vw-16px)] flex-col p-0"
        // The list, not its first line: a focused line shows its answers.
        onOpenAutoFocus={(e) => {
          e.preventDefault();
          (e.currentTarget as HTMLElement).focus();
        }}
        data-testid="calendar-pending-list"
      >
        <NeedsYouRows items={items} currentKey={selectedId} onLeave={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
}
