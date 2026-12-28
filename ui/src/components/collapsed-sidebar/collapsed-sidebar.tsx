import { ThemeToggle } from '@src/components/theme-toggle/theme-toggle';
import { requestUiAction } from '@src/navigation/ui-actions';
import { FlowpadAssistantButton } from '@src/components/floating-chat';
import { useIsDev } from '@src/components/view-mode';
import { vibeSessionIdForDock } from '@src/navigation/tab-hosts';
import { buildHubRailItems, type HubItem, type RailIcon } from './hub-rail';
import { OrgTeamsButton } from './OrgTeamsButton';
import { RAIL_ITEMS, type RailItemId } from './rail-visibility';
import { Button } from '@src/components/ui/button';
import { UserDropdown } from '@src/pages/flow-page/content-panel/user-dropdown/user-dropdown';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';
import { useStreamInboxManager } from '@src/hooks/useStreamInboxManager';
import {
  Sidebar,
  SidebarContent,
  SidebarGroup,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
} from '@src/components/ui/sidebar';
import { AgenticProcess, PageId } from '@sdk';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { TAB_LINE_HEIGHT_CLASS } from '@src/components/tabs/TabStrip';
import { JourneyBadge } from '@src/journey/JourneyBadge';
import { AMBIENT_JOURNEYS_ENABLED } from '@src/journey/journeys-enabled';
import { useMeetingsToday } from '@src/components/calendar-view/use-calendar';
import { formatter } from '@src/components/calendar-view/calendar-entries';
import { NavBadge } from '@src/components/ui/nav-badge';
import { useLingui } from '@lingui/react/macro';
import { tagAttrs } from '@src/tags/tag-attrs';

/**
 * The collapsed icon rail's fixed width (Tailwind class). Single source of truth so
 * the Vibe-mode spacer that reserves this footprint (flow-page.tsx) can't drift.
 */
export const RAIL_WIDTH_CLASS = 'w-[50px]';
import { Bug, CalendarDays, Mail, Plug, Zap } from 'lucide-react';
import React, { useMemo, useRef, useState } from 'react';
import { Popover, PopoverAnchor, PopoverContent } from '@src/components/ui/popover';
import { useNeedsYouSessions } from '@src/store/session-queries';
import { NeedsYouMenu } from './NeedsYouMenu';

// Membership AND order both come from RAIL_ITEMS (rail-visibility.ts). This file
// supplies each id's title/icon/target and renders the list in the order
// it arrives — it must never re-sort or filter it.
// RailIcon / HubItem live with the hub-rail builder so it can type its own return.

/** The tag word for a rail slot: `stream_inbox` -> `RailStream_inbox`. Derived rather than
 *  listed, so a new RAIL_ITEMS entry is observable and highlightable the moment
 *  it exists — one less thing to remember. */
export function railTag(id: string): string {
  return `Rail${id
    .split('-')
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join('')}`;
}

/** Stable empty rail for desk renders, so the memo below doesn't hand React a
 *  fresh array every time. */
const NO_HUB_ITEMS: readonly HubItem[] = [];

/** Title/icon/target for a DESK rail id. */
type NavItem = {
  title: string;
  icon: RailIcon;
  viewType: ViewType;
  open: () => void;
  badge?: number;
  /** Set while the badge counts what is going on right now (a meeting in progress): it says which, and the badge is red. */
  hint?: string;
  /** Chats only: the sessions behind its badge, for the "Needs you" menu. */
  needsYou?: AgenticProcess[];
};

/** One rail destination, desk or hub, ready to draw: the rail draws it as an icon, the phone menu as a row. */
export type RailEntry = {
  key: string;
  id: string;
  title: string;
  icon: RailIcon;
  active: boolean;
  open: () => void;
  badge?: number;
  /** Set while the badge counts what is going on right now (a meeting in progress): it says which, and the badge is red. */
  hint?: string;
  /** Chats only: the sessions behind its badge, for the "Needs you" menu. */
  needsYou?: AgenticProcess[];
  /** Desk slots are tagged; the hub rail is not. */
  tag?: string;
};

/** The rail's destinations in render order — the ONE list behind the icon rail and the phone menu. */
function useRailItems(): RailEntry[] {
  const { navigation, currentDock } = useDockNavigation();
  const { unread: unreadCount } = useStreamInboxManager();
  const needsYou = useNeedsYouSessions();
  // Hub page has its own minimal rail — Home + the browse entries. It bypasses
  // the desk RAIL_ITEMS entirely (those views don't exist on hub).
  const hubMode = currentDock?.page === PageId.HUB;
  const { unanswered, running } = useMeetingsToday({ enabled: !hubMode });
  const { t, i18n } = useLingui();
  const first = running[0];
  const firstTitle = first?.data.title || t`Untitled event`;
  const until = first && formatter(i18n.locale, { timeStyle: 'short' }).format(first.end);

  /** Title/icon/target per id. A LOOKUP, not an order — see RAIL_ITEMS. */
  const navMeta: Record<RailItemId, NavItem> = {
    chats: {
      title: t`Chats`,
      icon: iconForType(AgenticProcess.type),
      viewType: ViewType.SHELL,
      open: () => navigation.openTab(ViewType.SHELL),
      badge: needsYou.length,
      needsYou,
    },
    stream_inbox: {
      title: t`Stream Inbox`,
      icon: Mail,
      viewType: ViewType.STREAM_INBOX,
      // The rail always shows every message as is: no channel, view, search or column filter left over.
      open: () => {
        requestUiAction('stream-inbox.reset');
        navigation.openTab(ViewType.STREAM_INBOX);
      },
      badge: unreadCount,
    },
    calendar: {
      title: t`Calendar`,
      icon: CalendarDays,
      viewType: ViewType.CALENDAR,
      open: () => navigation.openDock(DockPointer.forCalendar()),
      // A meeting in progress takes the chip: red, how many are running. The unanswered count is back after.
      badge: running.length || unanswered,
      hint: first ? t`${firstTitle} · now, until ${until}` : undefined,
    },
    automations: {
      title: t`Automations`,
      icon: Zap,
      viewType: ViewType.AUTOMATIONS,
      open: () => navigation.openDock(DockPointer.forAutomations()),
    },
    tags: {
      title: t`Tags`,
      icon: iconForType('tag'),
      viewType: ViewType.TAG,
      open: () => navigation.openDock(DockPointer.forTagBrowser()),
    },
    // `Plug`, not the screen's own `KeyRound` (VIEWER_REGISTRY): a connection is
    // more than a key, and the rail reads better with a glyph per job. A literal is right here —
    // the CLAUDE.md registry rule governs per-ENTITY-TYPE icons, and this slot is
    // a screen, like `stream_inbox` beside it.
    // Not `openTab`: `openCredentials` puts the active project in the URL.
    credentials: {
      title: t`Connections`,
      icon: Plug,
      viewType: ViewType.CREDENTIALS,
      open: () => navigation.openCredentials(),
    },
  };

  // Built only in hub mode (desk is the common case — don't allocate/translate 7
  // unused entries every desk render).
  const hubItems = useMemo(() => (hubMode ? buildHubRailItems(t) : NO_HUB_ITEMS), [hubMode, t]);

  // A Vibe host is a process shown in Vibe: the rail lights Chats for it, as for
  // the same process shown as a chat or terminal.
  const currentView = DockPointer.isSessionView(currentDock?.viewType) ? ViewType.SHELL : currentDock?.viewType;
  const currentPointer = currentDock?.pointer ?? '';
  // Hub-rail active state: pointer-carrying items (WorldView world/organization,
  // records/<type>) match on viewType + pointer; the rest on viewType alone.
  const hubActive = (item: HubItem): boolean =>
    currentView === item.viewType && (!item.pointer || currentPointer === item.pointer);

  return hubMode
    ? hubItems.map((item) => ({
        key: `${item.id}:${item.pointer ?? ''}`,
        id: item.id,
        title: item.title,
        icon: item.icon,
        active: hubActive(item),
        // Under page=hub: desk factories would revert the page.
        open: () => navigation.openPage(PageId.HUB, item.viewType, item.pointer),
      }))
    : RAIL_ITEMS.map((id) => ({
        key: id,
        id,
        title: navMeta[id].title,
        icon: navMeta[id].icon,
        active: currentView === navMeta[id].viewType,
        open: navMeta[id].open,
        badge: navMeta[id].badge,
        hint: navMeta[id].hint,
        needsYou: navMeta[id].needsYou,
        tag: railTag(id),
      }));
}

const RailEntriesContext = React.createContext<RailEntry[] | null>(null);
const RailHubModeContext = React.createContext<boolean>(false);

function railEntriesEqual(a: RailEntry[] | null, b: RailEntry[]): boolean {
  if (!a || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    const x = a[i];
    const y = b[i];
    if (
      x.key !== y.key ||
      x.id !== y.id ||
      x.title !== y.title ||
      x.icon !== y.icon ||
      x.active !== y.active ||
      x.badge !== y.badge ||
      x.hint !== y.hint ||
      x.tag !== y.tag ||
      x.needsYou !== y.needsYou
    ) {
      return false;
    }
  }
  return true;
}

/** Computes the rail's entries ONCE for the shell: the icon rail and the phone menu read the same list,
 *  so there is one stream-inbox subscription and one unread count. */
export function RailEntriesProvider({ children }: { children: React.ReactNode }) {
  const { currentDock } = useDockNavigation();
  const hubMode = currentDock?.page === PageId.HUB;
  const fresh = useRailItems();
  const stableRef = React.useRef<RailEntry[] | null>(null);
  if (!railEntriesEqual(stableRef.current, fresh)) {
    stableRef.current = fresh;
  } else if (stableRef.current) {
    // Keep click handlers fresh without invalidating context identity for visual consumers.
    for (let i = 0; i < fresh.length; i++) stableRef.current[i].open = fresh[i].open;
  }
  return (
    <RailHubModeContext.Provider value={hubMode}>
      <RailEntriesContext.Provider value={stableRef.current}>{children}</RailEntriesContext.Provider>
    </RailHubModeContext.Provider>
  );
}

export function useRailEntries(): RailEntry[] {
  const entries = React.useContext(RailEntriesContext);
  if (!entries) throw new Error('useRailEntries must be used within a RailEntriesProvider.');
  return entries;
}

export const CollapsedSidebar = React.memo(function CollapsedSidebar() {
  const devMode = useIsDev();
  const { t } = useLingui();
  const hubMode = React.useContext(RailHubModeContext);
  const items = useRailEntries();

  /** One rail entry, wrapped in its menu item. The entry at index 0 sits
   *  on the tab strip's line, so it carries the strip's own height — rail and
   *  tabs start AND end together under the nav bar. */
  const renderItem = (item: RailEntry, index: number) => {
    if (item.id === 'chats' && item.needsYou)
      return <ChatsRailItem key={item.key} item={item} needsYou={item.needsYou} index={index} />;
    const Icon = item.icon;
    return (
      <SidebarMenuItem key={item.key}>
        <SidebarMenuButton
          tooltip={item.hint ?? item.title}
          data-rail-item={item.id}
          {...(item.tag ? tagAttrs(item.tag, 'button') : {})}
          isActive={item.active}
          // Called through the entry: its `open` is replaced on every navigation without redrawing the rail.
          onClick={() => item.open()}
          className={`relative w-full justify-center px-2 ${index === 0 ? TAB_LINE_HEIGHT_CLASS : ''}`}
        >
          <Icon className="h-5 w-5" />
          <NavBadge count={item.badge ?? 0} urgent={!!item.hint} />
        </SidebarMenuButton>
      </SidebarMenuItem>
    );
  };

  return (
    <>
      {/* z-40 keeps the rail above the content column, yet under a full-screen display:
          that is z-40 too and later in the DOM, below the menus and tooltips (z-50). */}
      <Sidebar collapsible="none" className={`relative z-40 flex ${RAIL_WIDTH_CLASS} flex-col border-e`}>
        <SidebarContent className="flex-1">
          <SidebarGroup className="px-0 pb-2 pt-0">
            <SidebarMenu>{items.map(renderItem)}</SidebarMenu>
          </SidebarGroup>
        </SidebarContent>

        <div className="flex flex-col items-center gap-1 p-2">
          {devMode && (
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8 animate-pulse text-orange-500 shadow-[0_0_8px_2px_rgba(249,115,22,0.6)] ring-1 ring-orange-500"
              onClick={() => window.setDev(false)}
              title={t`Dev mode ON — click to disable`}
            >
              <Bug className="h-4 w-4" />
            </Button>
          )}
          {AMBIENT_JOURNEYS_ENABLED && <JourneyBadge />}
          {/* Desk only: the hub rail already carries an `organization` entry to the
              same ViewType, and two buttons for one destination lights both. */}
          {!hubMode && <OrgTeamsButton />}
          <FlowpadAssistantButton />
          <ThemeToggle />
          <UserDropdown />
        </div>
      </Sidebar>
    </>
  );
});

/**
 * The Chats slot: its badge counts the sessions that need you, and hovering it — or clicking it while
 * Chats is already open — shows the "Needs you" menu beside the rail.
 */
function ChatsRailItem({
  item,
  needsYou: sessions,
  index,
}: {
  item: RailEntry;
  needsYou: AgenticProcess[];
  index: number;
}) {
  const [menu, setMenu] = useState<'hover' | 'click' | null>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Where the icon is, read as the menu opens: a long list fills the room below it, never up over the top bar.
  const [top, setTop] = useState(0);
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
      <Popover open={!!menu} onOpenChange={(open) => !open && setMenu(null)}>
        <PopoverAnchor asChild>
          <SidebarMenuButton
            data-rail-item={item.id}
            {...(item.tag ? tagAttrs(item.tag, 'button') : {})}
            isActive={item.active}
            onMouseEnter={(e) => {
              hold();
              if (!menu && sessions.length > 0) show('hover', e.currentTarget);
            }}
            onMouseLeave={leave}
            aria-expanded={!!menu}
            aria-haspopup="dialog"
            onClick={(e) => {
              hold();
              // On a fast second click React can still be showing the previous address.
              const here = NavigationActions.currentBrowserDock();
              if (DockPointer.isSessionView(here.viewType) || vibeSessionIdForDock(here)) {
                if (menu === 'click') setMenu(null);
                else show('click', e.currentTarget);
              } else {
                setMenu(null);
                item.open();
              }
            }}
            className={`relative w-full justify-center px-2 ${index === 0 ? TAB_LINE_HEIGHT_CLASS : ''}`}
          >
            <Icon className="h-5 w-5" />
            <NavBadge count={item.badge ?? 0} testId="rail-chats-needs-you" glowOnIncrease />
          </SidebarMenuButton>
        </PopoverAnchor>
        <PopoverContent
          side="right"
          align="start"
          sideOffset={6}
          collisionPadding={{ top, bottom: 8, left: 8, right: 8 }}
          className="flex w-auto flex-col border-2 border-muted-foreground/60 p-0"
          onMouseEnter={hold}
          onMouseLeave={leave}
          onOpenAutoFocus={(e) => e.preventDefault()}
        >
          <NeedsYouMenu sessions={sessions} onDone={() => setMenu(null)} clicked={menu === 'click'} />
        </PopoverContent>
      </Popover>
    </SidebarMenuItem>
  );
}
