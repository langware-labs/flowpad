import { useLingui } from '@lingui/react/macro';
import { CalendarDays, ListChecks, Mail, Menu, MessagesSquare, Monitor } from 'lucide-react';
import { PageId } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { cn } from '@src/lib/utils';
import { ViewType } from '@src/types/ViewType';
import { PlaceBadge, placeBar, useOwnPlace } from './PlaceBadge';

export function mobilePanel(dock: DockPointer | null) {
  const panel = dock?.options?.mobilePanel;
  if (panel === 'more' || panel === 'tabs') return 'more';
  if (dock?.page === PageId.DESK && (panel === 'chats' || panel === 'starred')) return 'chats';
  return null;
}

/** A destination of the bar below: it draws its own large title. */
export function hasMobileHeader(view?: string | null) {
  return (
    view === ViewType.STREAM_INBOX ||
    view === ViewType.CALENDAR ||
    view === ViewType.MY_TASKS ||
    view === ViewType.MACHINES
  );
}

/** Panels belong to the current URL and do not replace its tab or its runtime. */
export function MobileNavigation() {
  const { currentDock, navigation } = useDockNavigation();
  const { t } = useLingui();
  const place = useOwnPlace();
  if (!currentDock) return null;
  const { page } = currentDock;
  const active = mobilePanel(currentDock) ?? currentDock.viewType;
  const items = [
    { label: t`Stream Inbox`, icon: Mail, dock: DockPointer.forStreamInbox().withPage(page) },
    ...(page === PageId.DESK
      ? [
          { label: t`Chats`, icon: MessagesSquare, dock: currentDock.withOption('mobilePanel', 'chats') },
          {
            label: t`Calendar`,
            icon: CalendarDays,
            dock: DockPointer.forCalendar(null, { view: 'day' }),
          },
        ]
      : []),
    {
      label: t`Tasks`,
      icon: ListChecks,
      dock: new DockPointer(ViewType.MY_TASKS, 'all').withPage(page),
    },
    // The cloud's list of every machine; a machine's own bar is already full, and its badge leads there.
    ...(page === PageId.HUB
      ? [
          {
            label: t`Machines`,
            icon: Monitor,
            dock: new DockPointer(ViewType.MACHINES, undefined, undefined, undefined, page),
          },
        ]
      : []),
    { label: t`More`, icon: Menu, dock: currentDock.withOption('mobilePanel', 'more') },
  ];
  const bar = placeBar(place);
  return (
    <nav
      {...bar}
      className={cn('mobile-navigation', bar.className)}
      data-dense={items.length > 4 || undefined}
      aria-label={t`Main navigation`}
      data-testid="mobile-navigation"
    >
      <PlaceBadge place={place} />
      {items.map(({ label, icon: Icon, dock }) => {
        const id = mobilePanel(dock) ?? dock.viewType;
        return (
          <button
            key={id}
            type="button"
            aria-current={id === active ? 'page' : undefined}
            onClick={() => navigation.openDock(dock)}
          >
            <Icon size={23} aria-hidden />
            <span className="max-w-full truncate">{label}</span>
          </button>
        );
      })}
    </nav>
  );
}
