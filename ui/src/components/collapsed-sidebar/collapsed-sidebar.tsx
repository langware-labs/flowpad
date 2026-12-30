import { ThemeToggle } from '@src/components/theme-toggle/theme-toggle';
import { requestUiAction } from '@src/navigation/ui-actions';
import { FlowpadAssistantButton } from '@src/components/floating-chat';
import { useIsDev } from '@src/components/view-mode';
import { buildHubRailItems, type HubItem, type RailIcon } from './hub-rail';
import { OrgTeamsButton } from './OrgTeamsButton';
import { RAIL_ITEMS, type RailItemId } from './rail-visibility';
import { Button } from '@src/components/ui/button';
import { UserDropdown } from '@src/pages/flow-page/content-panel/user-dropdown/user-dropdown';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';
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
import { useLingui } from '@lingui/react/macro';

/**
 * The collapsed icon rail's fixed width (Tailwind class). Single source of truth so
 * the Vibe-mode spacer that reserves this footprint (flow-page.tsx) can't drift.
 */
export const RAIL_WIDTH_CLASS = 'w-[50px]';
import { Bug, CalendarDays, Mail } from 'lucide-react';
import React, { useMemo } from 'react';
import type { NeedsYouKind } from '@src/components/needs-you/item';
import { NeedsYouRailItem } from '@src/components/needs-you/NeedsYouRailItem';
import { useNeedsYou } from '@src/components/needs-you/use-needs-you';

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
  /** Its "needs you" list, shown beside it; its badge is how many are on it. */
  needsYou: NeedsYouKind;
  /** Something of it is going on right now (a meeting): the badge is red. */
  urgent?: boolean;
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
  urgent?: boolean;
  needsYou?: NeedsYouKind;
  /** Desk slots are tagged; the hub rail is not. */
  tag?: string;
};

/** The rail's destinations in render order — the ONE list behind the icon rail and the phone menu. */
function useRailItems(): RailEntry[] {
  const { navigation, currentDock } = useDockNavigation();
  const needsYou = useNeedsYou();
  // Hub page has its own minimal rail — Home + the browse entries. It bypasses
  // the desk RAIL_ITEMS entirely (those views don't exist on hub).
  const hubMode = currentDock?.page === PageId.HUB;
  const { t } = useLingui();

  /** Title/icon/target per id. A LOOKUP, not an order — see RAIL_ITEMS. */
  const navMeta: Record<RailItemId, NavItem> = {
    chats: {
      title: t`Chats`,
      icon: iconForType(AgenticProcess.type),
      viewType: ViewType.SHELL,
      open: () => navigation.openTab(ViewType.SHELL),
      needsYou: 'chats',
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
      needsYou: 'messages',
    },
    calendar: {
      title: t`Calendar`,
      icon: CalendarDays,
      viewType: ViewType.CALENDAR,
      open: () => navigation.openDock(DockPointer.forCalendar()),
      needsYou: 'events',
      urgent: needsYou.running.length > 0,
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
        badge: needsYou[navMeta[id].needsYou].length,
        urgent: navMeta[id].urgent,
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
      x.urgent !== y.urgent ||
      x.tag !== y.tag
    ) {
      return false;
    }
  }
  return true;
}

/** Computes the rail's entries ONCE for the shell: the icon rail and the phone menu read the same list,
 *  with the counts of the "needs you" lists. */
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
    if (item.needsYou) return <NeedsYouRailItem key={item.key} item={item} kind={item.needsYou} index={index} />;
    const Icon = item.icon;
    return (
      <SidebarMenuItem key={item.key}>
        <SidebarMenuButton
          tooltip={item.title}
          data-rail-item={item.id}
          isActive={item.active}
          // Called through the entry: its `open` is replaced on every navigation without redrawing the rail.
          onClick={() => item.open()}
          className={`relative w-full justify-center px-2 ${index === 0 ? TAB_LINE_HEIGHT_CLASS : ''}`}
        >
          <Icon className="h-5 w-5" />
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
