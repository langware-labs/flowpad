/** The events of the next 7 days that wait for the person's answer — what the rail's Calendar counts — as one button in
 *  the page's bar: a click lists them, and a line of that list opens its event. Not there when nothing waits. */
import { Plural, useLingui } from '@lingui/react/macro';
import { ChevronDown } from 'lucide-react';
import { cn } from '@src/lib/utils';
import { Button } from '@src/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { MENU_LIST, MENU_ROW, MENU_ROW_NAME } from '@src/components/ui/menu-list';
import { dayAndTime, nearDay, type CalendarEntry } from './calendar-entries';

interface Props {
  entries: CalendarEntry[];
  now: Date;
  selectedId: string | null;
  onOpen: (entry: CalendarEntry) => void;
}

export function PendingEventsMenu({ entries, now, selectedId, onOpen }: Props) {
  const { t, i18n } = useLingui();
  const locale = i18n.locale || undefined;
  if (entries.length === 0) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          className="border-amber-500/40 bg-amber-500/10 hover:bg-amber-500/20"
          title={t`Events of the next 7 days you have not answered`}
          data-testid="calendar-pending"
        >
          <Plural value={entries.length} one="# pending event" other="# pending events" />
          <ChevronDown className="text-muted-foreground" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        className={cn(MENU_LIST, 'max-h-[60vh] w-96')}
        data-testid="calendar-pending-list"
      >
        {entries.map((entry) => (
          <DropdownMenuItem
            key={entry.id}
            onSelect={() => onOpen(entry)}
            className={cn(MENU_ROW, entry.id === selectedId && 'bg-primary/10')}
            data-testid="calendar-pending-row"
            data-entry={entry.id}
          >
            <span className="w-40 shrink-0 truncate tabular-nums text-muted-foreground">
              {entry.data.all_day
                ? `${nearDay(entry.start, now, locale)}, ${t`All day`}`
                : dayAndTime(entry.start, now, locale)}
            </span>
            <span dir="auto" className={MENU_ROW_NAME}>
              {entry.data.title || t`Untitled event`}
            </span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
