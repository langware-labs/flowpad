import { useRef, useState } from 'react';
import type { RailEntry } from '@src/components/collapsed-sidebar/collapsed-sidebar';
import { TAB_LINE_HEIGHT_CLASS } from '@src/components/tabs/TabStrip';
import { NavBadge } from '@src/components/ui/nav-badge';
import { Popover, PopoverAnchor, PopoverContent } from '@src/components/ui/popover';
import { SidebarMenuButton, SidebarMenuItem } from '@src/components/ui/sidebar';
import { DockPointer } from '@src/navigation/DockPointer';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { vibeSessionIdForDock } from '@src/navigation/tab-hosts';
import { tagAttrs } from '@src/tags/tag-attrs';
import { detailsShown, useDetailsShown } from '@src/notifications/error-details-store';
import { cn } from '@src/lib/utils';
import { ViewType } from '@src/types/ViewType';
import type { NeedsYouKind } from './item';
import { NeedsYouList } from './NeedsYouList';
import { useNeedsYou } from './use-needs-you';

const PAGE = { messages: ViewType.STREAM_INBOX, events: ViewType.CALENDAR, tasks: ViewType.MY_TASKS };

/** Whether the page on screen is already `kind`'s own, with nothing of it open. */
function isHere(kind: NeedsYouKind): boolean {
  // On a fast second click React can still be showing the previous address.
  const here = NavigationActions.currentBrowserDock();
  if (kind === 'chats') return DockPointer.isSessionView(here.viewType) || !!vibeSessionIdForDock(here);
  return here.viewType === PAGE[kind] && !here.pointer && Object.keys(here.options ?? {}).length === 0;
}

/**
 * A rail slot with a "needs you" list: its badge counts the list, and hovering it — or clicking it while its page is
 * already open — shows the list beside the rail.
 */
export function NeedsYouRailItem({ item, kind, index }: { item: RailEntry; kind: NeedsYouKind; index: number }) {
  const needsYou = useNeedsYou();
  const items = needsYou[kind];
  const waiting = needsYou.waiting[kind];
  const empty = items.length + waiting.length === 0;
  const [menu, setMenu] = useState<'hover' | 'click' | null>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Where the icon is, read as the menu opens: a long list fills the room below it, never up over the top bar.
  const [top, setTop] = useState(0);
  const covered = useDetailsShown();
  const Icon = item.icon;
  const show = (how: 'hover' | 'click', icon: HTMLElement) => {
    setTop(icon.getBoundingClientRect().top);
    setMenu(how);
  };
  const hold = () => {
    if (closeTimer.current) clearTimeout(closeTimer.current);
  };
  const leave = () => {
    hold();
    if (menu === 'hover') closeTimer.current = setTimeout(() => setMenu(null), 250);
  };
  return (
    <SidebarMenuItem>
      <Popover open={!!menu} onOpenChange={(open) => !open && !detailsShown() && setMenu(null)}>
        <PopoverAnchor asChild>
          <SidebarMenuButton
            data-rail-item={item.id}
            {...(item.tag ? tagAttrs(item.tag, 'button') : {})}
            isActive={item.active}
            aria-label={item.title}
            // With nothing to list there is no menu to say what the slot is.
            tooltip={empty ? item.title : undefined}
            onMouseEnter={(e) => {
              hold();
              if (!menu && !empty) show('hover', e.currentTarget);
            }}
            onMouseLeave={leave}
            aria-expanded={!!menu}
            aria-haspopup="dialog"
            onClick={(e) => {
              hold();
              const here = isHere(kind);
              // Chats' own page is the session on screen: there a click only shows the list.
              if (!here || kind !== 'chats') item.open();
              if (!here || menu === 'click') setMenu(null);
              else show('click', e.currentTarget);
            }}
            className={`relative w-full justify-center px-2 ${index === 0 ? TAB_LINE_HEIGHT_CLASS : ''}`}
          >
            <Icon className="h-5 w-5" />
            <NavBadge count={items.length} urgent={item.urgent} testId={`rail-${item.id}-needs-you`} glowOnIncrease />
          </SidebarMenuButton>
        </PopoverAnchor>
        <PopoverContent
          side="right"
          align="start"
          sideOffset={6}
          collisionPadding={{ top, bottom: 8, left: 8, right: 8 }}
          className={cn(
            'flex w-auto max-w-[var(--radix-popover-content-available-width)] flex-col border-2 border-muted-foreground/60 p-0',
            covered && 'invisible',
          )}
          onMouseEnter={hold}
          // One being written in stays; a press outside closes it.
          onMouseLeave={(e) => !e.currentTarget.querySelector('[data-writing]') && leave()}
          onOpenAutoFocus={(e) => e.preventDefault()}
        >
          <NeedsYouList
            kind={kind}
            icon={<Icon className="h-4 w-4" />}
            items={items}
            waiting={waiting}
            urgent={item.urgent}
            onLeave={() => setMenu(null)}
            onExpand={() => item.open()}
            clicked={menu === 'click'}
          />
        </PopoverContent>
      </Popover>
    </SidebarMenuItem>
  );
}
