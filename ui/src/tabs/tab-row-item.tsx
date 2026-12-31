import { i18n } from '@lingui/core';
/**
 * One ordering, one chip shape. `tabItem` maps a backend `Tab` (the single
 * render source) → a `TabStripItem` for EVERY tab kind — terminal (shell /
 * agentic_process) and content (markdown / asset / settings / search / diff / …).
 * The terminal-vs-content split is gone: a chip is keyed by its `dockPointer.tabHash`,
 * so the strip is homogeneous and the active chip is just `currentDock.tabHash`.
 *
 * Display data is backend-resolved on the Tab (`name`, `icon_key`, `worktree`,
 * `status`/`is_disabled`).
 */
import {
  AgentTrace,
  AgenticProcess,
  childrenOfTab,
  dataManager,
  editorForType,
  parentOfTab,
  Shell,
  Tab,
  tabKey,
  TabLifecycleState,
  tabManager,
  TypeId,
  uniqueTabsByDockKey,
  WebApp,
  type TabLifecycleEntry,
} from '@sdk';
import { ConversationIcon } from '@src/components/conversation-app/ConversationIcon';
import { FileOwnIcon, ShownEntityIcon } from '@src/components/graph-view/ui/ShownEntityIcon';
import { favoriteTargetForDock } from '@src/components/favorites/favorite-target';
import type { FavoriteRef } from '@src/hooks/use-favorites';
import { isGuestTab } from '@src/tabs/guest-tab';
import { resumeDock, tabDock } from '@src/tabs/project-entry';
import { type TabLink, type TabStripItem } from '@src/components/tabs/TabStrip';
import { useEntity } from '@src/hooks/entity-hooks';
import { useLaunchingAgent } from '@src/hooks/use-launching-agent';
import { useAppWebappId } from '@src/hooks/flow-hooks/useAppDisplay';
import { AgentAvatar } from '@src/components/agents/AgentAvatar';
import { WebAppIcon } from '@src/components/webapp-display/WebAppIcon';
import { lucideByName } from '@src/lib/lucide-by-name';
import type { NavigationActions } from '@src/navigation/NavigationActions';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useAllTabs, useAncestorActiveTab, useCurrentTabs, useTabLifecycles } from '@src/tabs/use-tab-manager';
import { ContentTabTooltip, humanizeType, ProcessTabCard, PROVIDER_META } from '@src/tabs/provider-meta';
import { DocTabCard } from '@src/tabs/doc-tab-card';
import type { NoteTarget } from '@src/hooks/use-entity-notes';
import { EntityCard, UrlTabCard } from '@src/components/entity-card/EntityCard';
import { offersDocChat } from '@src/navigation/content-asset-dock';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType, VIEWER_REGISTRY, viewerIconName, viewerTitle } from '@src/types/ViewType';
import { FileText, FolderGit2, Sparkles } from 'lucide-react';
import React, { useCallback, useMemo } from 'react';

const TERMINAL_TARGET_TYPES = new Set<string>([Shell.type, AgenticProcess.type]);

function lifecycleStatus(lifecycle: TabLifecycleEntry | null): {
  hasError: boolean;
  isClosing: boolean;
  statusReason: string;
} {
  if (!lifecycle) return { hasError: false, isClosing: false, statusReason: '' };
  if (lifecycle.state === TabLifecycleState.Closing) {
    return { hasError: false, isClosing: true, statusReason: 'Closing...' };
  }
  if (lifecycle.state === TabLifecycleState.OpenFailed) {
    return { hasError: true, isClosing: false, statusReason: lifecycle.error || 'Tab failed to open' };
  }
  if (lifecycle.state === TabLifecycleState.CloseFailed) {
    return { hasError: true, isClosing: false, statusReason: lifecycle.error || 'Tab failed to close' };
  }
  return { hasError: false, isClosing: false, statusReason: '' };
}

/**
 * A session's chip icon: the AGENT's avatar when the session was launched as an
 * agent (its deployment names one — the same resolution the chat panel's intro
 * uses), else the provider glyph. The strip batch-loads chip processes, so the
 * process read is a cache hit; a session without a deployment fetches nothing.
 */
function ProcessTabIcon({
  processId,
  fallback,
  vibe,
}: {
  processId: string;
  fallback: React.ReactNode;
  vibe?: boolean;
}) {
  const typeId = useMemo(() => new TypeId(AgenticProcess.type, processId), [processId]);
  const process = useEntity<AgenticProcess>(typeId).data;
  const agent = useLaunchingAgent(process);
  // A Vibe tab wears its agent's own avatar; an agent without one leaves it to the app shown.
  if (vibe && !agent?.avatar) return <VibeTabIcon process={process} />;
  if (!agent) return <>{fallback}</>;
  return (
    <AgentAvatar
      agent={agent}
      className="h-4 w-4 shrink-0"
      glyphClassName="text-[11px] leading-none"
      data-testid="tab-agent-avatar"
    />
  );
}

/** A Vibe tab's icon when its agent has none: the shown app's own icon, else the Vibe glyph. */
function VibeTabIcon({ process }: { process: AgenticProcess | null | undefined }) {
  const last = process?.displayStack?.at(-1);
  const shown = last?.kind === 'app' ? last : null;
  const { webappId } = useAppWebappId(
    shown?.artifact_id ?? null,
    shown?.micro_app_id ?? null,
    shown?.endpoint_id ?? null,
    shown?.route ?? null,
  );
  const appTypeId = useMemo(() => (webappId ? new TypeId(WebApp.type, webappId) : null), [webappId]);
  const app = useEntity<WebApp>(appTypeId).data;
  if (app?.icon) return <WebAppIcon app={app} className="h-3.5 w-3.5 shrink-0 text-sm leading-none" />;
  return <Sparkles className="h-3.5 w-3.5 shrink-0 text-violet-500" data-testid="tab-vibe-icon" />;
}

/** Tab → chip, with what bookmarking it means (the star in its card) when it has one to offer. */
export function tabItem(tab: Tab, lifecycle: TabLifecycleEntry | null = null): TabStripItem {
  const item = chipFor(tab, lifecycle);
  return { ...item, favorite: tabFavorite(tab, item.title), notes: tabNotes(tab, item.title) };
}

/** Where this tab's sticky notes sit: the entity its dock shows (the key its
 *  star uses), its name, and the dock itself so a note can reopen this view. */
function tabNotes(tab: Tab, title: string): NoteTarget | null {
  const dock = tabDock(tab);
  const typeId = dock?.targetTypeId ?? null;
  return typeId ? { typeId, name: title, dock: dock?.toJSON() ?? null } : null;
}

/** What bookmarking this tab means — the SAME answer the navigation bar's star
 *  gives when the tab is active (`favoriteTargetForDock` over its dock and that
 *  dock's target), so the two stars light together. */
function tabFavorite(tab: Tab, title: string): FavoriteRef | null {
  const dock = tabDock(tab);
  const typeId = dock?.targetTypeId ?? null;
  return favoriteTargetForDock(dock, typeId ? { typeId, entity: null } : null, title);
}

/** The review card for a tab whose dock is ONE document — nothing for any other
 *  tab. A node or `undefined`, never a null-rendering component: the strip
 *  decides which hover card to show by whether this is set. */
function docCard(props: Omit<React.ComponentProps<typeof DocTabCard>, 'dock'> & { dock?: DockPointer | null }) {
  const { dock } = props;
  if (!dock || !offersDocChat(dock)) return undefined;
  return <DocTabCard {...props} dock={dock} />;
}

/** The card for the ONE entity a tab is — a shell, a conversation, an app, a project. */
function entityCard(
  type: string | null | undefined,
  id: string | null | undefined,
  name: string,
  statusReason?: string,
) {
  if (!type || !id) return undefined;
  return <EntityCard type={type} id={id} fallbackName={name} statusReason={statusReason} />;
}

/** A tab's own entity. A scope-keyed tab (the Assets browser) has none: its row
 *  keeps the target of whatever it showed last, while the tab reopens the browser. */
function tabEntityCard(tab: Tab, name: string, statusReason: string) {
  if (tab.dockPointer && new DockPointer(tab.dockPointer).scopeKeyed) return undefined;
  return entityCard(tab.target_type, tab.target_id, name, statusReason || undefined);
}

function chipFor(tab: Tab, lifecycle: TabLifecycleEntry | null): TabStripItem {
  const dock = tab.dockPointer;
  const key = tabKey(tab);
  // No char-level clipping: CSS truncation in the strip owns visible clipping
  // at every chip width, and tooltips need the full name.
  const label = tab.name ?? '';
  const viewType = dock?.viewType || '';
  const lifecycleOverlay = lifecycleStatus(lifecycle);
  const isDisabled = lifecycleOverlay.isClosing || tab.is_disabled;
  const statusReason = lifecycleOverlay.statusReason || (tab.is_disabled ? 'Closing...' : '');
  // Projectless ("global") tabs live in the Global scope; mark their title with
  // the same violet the Global chip uses, so a global tab and its scope chip read
  // as one visual language.
  const titleClassName = tab.project_id == null ? 'text-violet-500' : undefined;

  if (TERMINAL_TARGET_TYPES.has(tab.target_type ?? '')) {
    const kind = (tab.icon_key && tab.icon_key in PROVIDER_META ? tab.icon_key : 'shell') as keyof typeof PROVIDER_META;
    const meta = PROVIDER_META[kind];
    const Icon = meta.Icon;
    const processId = tab.target_type === AgenticProcess.type ? tab.target_id : null;
    const providerIcon = (
      <Icon
        className={`h-3.5 w-3.5 shrink-0 ${meta.iconClassName}`}
        data-provider={kind}
        aria-label={i18n._(meta.label)}
      />
    );
    return {
      key,
      title: label || i18n._(meta.label),
      titleClassName,
      icon: processId ? (
        <ProcessTabIcon processId={processId} fallback={providerIcon} vibe={dock?.viewType === ViewType.VIBE} />
      ) : (
        providerIcon
      ),
      // Worktree glyph. What the agent has shown lives on the process's bottom
      // ribbon (the Shown chip beside Open Plan), not on its tab chip.
      badge: tab.worktree ? <FolderGit2 className="h-3 w-3 shrink-0 text-amber-500" /> : undefined,
      isDisabled,
      hasError: lifecycleOverlay.hasError,
      statusReason,
      renameable: true,
      guest: guestOf(tab),
      card: processId ? (
        <ProcessTabCard
          processId={processId}
          fallbackName={label || i18n._(meta.label)}
          statusReason={statusReason || undefined}
        />
      ) : (
        tabEntityCard(tab, label || i18n._(meta.label), statusReason)
      ),
      tooltip: statusReason || undefined,
      testId: `tab-${key}`,
      dataAttributes: { 'data-indicator-key': key },
    };
  }

  // Content tab: per-type icon from the backend TypeInfo registry when the dock
  // has a target entity (CLAUDE.md icon rule), else the viewType registry glyph.
  const meta = VIEWER_REGISTRY[viewType as ViewType];
  const docDock = dock ? new DockPointer(dock) : null;
  if (tab.target_type && tab.target_id) {
    const typeLabel = viewerTitle(viewType) || humanizeType(tab.target_type);
    return {
      key,
      title: label || viewerTitle(viewType) || viewType,
      titleClassName,
      icon: tab.target_type === 'conversation' ? (
        <ConversationIcon id={tab.target_id} className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
      ) : (
        <ShownEntityIcon
          type={tab.target_type}
          id={tab.target_id}
          density="compact"
          showLocationTooltip={false}
          className="h-3.5 w-3.5 shrink-0 text-muted-foreground"
          aria-label={`${tab.target_type} tab`}
        />
      ),
      renameable: true,
      isDisabled,
      hasError: lifecycleOverlay.hasError,
      statusReason,
      guest: guestOf(tab),
      card:
        docCard({
          tab,
          dock: docDock,
          typeLabel,
          statusReason: statusReason || undefined,
          location: tab.target_remote,
        }) ?? tabEntityCard(tab, label || typeLabel, statusReason),
      tooltip: (
        <ContentTabTooltip
          tab={tab}
          typeLabel={typeLabel}
          statusReason={statusReason || undefined}
          location={tab.target_remote}
        />
      ),
      testId: `tab-content-${key}`,
      dataAttributes: { 'data-tab-kind': tab.target_type },
    };
  }
  const Icon = (meta?.iconName && lucideByName(meta.iconName)) || FileText;
  const typeLabel = viewerTitle(viewType) || humanizeType(viewType || 'Tab');
  return {
    key,
    title: label || viewerTitle(viewType) || viewType,
    titleClassName,
    icon: fileTabIcon(docDock, <Icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />),
    renameable: false,
    isDisabled,
    hasError: lifecycleOverlay.hasError,
    statusReason,
    card:
      docCard({ tab, dock: docDock, typeLabel, statusReason: statusReason || undefined }) ??
      (docDock?.webUrl ? <UrlTabCard name={label || typeLabel} url={docDock.webUrl} /> : undefined),
    tooltip: <ContentTabTooltip tab={tab} typeLabel={typeLabel} statusReason={statusReason || undefined} />,
    testId: `tab-content-${key}`,
  };
}

/** The icon of a tab that shows a file: the file's own (a nano-app's), else `icon`. */
function fileTabIcon(dock: DockPointer | null, icon: React.ReactNode): React.ReactNode {
  const path = dock?.resourceVfsPath?.machinePath;
  return path ? (
    <FileOwnIcon path={path} className="h-3.5 w-3.5 shrink-0">
      {icon}
    </FileOwnIcon>
  ) : (
    icon
  );
}

/** A guest tab's projects: where its content lives and the strip it sits in. */
function guestOf(tab: Tab): TabStripItem['guest'] {
  if (!isGuestTab(tab)) return undefined;
  return { projectId: tab.target_project_id, homeProjectId: tab.project_id };
}

/** `tab` as another tab's card names it. A child tab opens inside `host`; the parent on its own dock, not
 *  `resumeDock`, which would answer the child the user is on. */
function tabLink(tab: Tab, navigation: NavigationActions, host?: Tab): TabLink {
  const open = () => {
    const dock = tabDock(tab, host);
    if (dock) navigation.openDock(dock, undefined, { topLevel: true });
  };
  return { ...tabItem(tab), open };
}

const openTabs = () => tabManager.lifecycle.excludeClosing(tabManager.getSnapshot());

/** Map the ordered tabs → chips. */
export function useTabStripItems(tabs: Tab[]): TabStripItem[] {
  const lifecycles = useTabLifecycles();
  const { currentDock, navigation } = useDockNavigation();

  // The scope-keyed Assets browser tab is reused verbatim across in-tab
  // navigation, so its stored name/icon (scope: "<project>'s Assets") are frozen
  // at creation and can't track the asset you're viewing. For the ACTIVE Assets
  // tab we overlay the focused asset live from the current dock — its own name +
  // type icon — leaving inactive assets tabs on their stored scope title.
  const focusVfsFilename = currentDock?.viewType === ViewType.ASSETS ? currentDock.vfsPath?.filename || null : null;
  const focusTypeId = currentDock?.viewType === ViewType.ASSETS ? (currentDock.targetTypeId ?? null) : null;
  const focusType = focusTypeId?.type;
  const focusId = focusTypeId?.id;
  const focusEditable = !!(focusType && editorForType(focusType));
  const focusEntity = focusTypeId
    ? (dataManager.getByTypeIdFromCache(focusTypeId) as {
        displayName?: string | null;
        remote?: boolean;
      } | null)
    : null;
  // An agent_trace's chip shows the ORIGINAL analyzed-process name (e.g.
  // "deferred-save-background-sweeper") — the Route icon already reads as
  // "analysis", so the prefixed "SubAgent analysis: …" title (which the header
  // carries) would only waste the narrow tab. Subscribe to that process so the
  // chip upgrades the moment its row loads.
  const focusTrace = focusType === 'agent_trace' ? (focusEntity as AgentTrace | null) : null;
  const procTypeId = focusTrace?.analyzed_process_id
    ? new TypeId(AgenticProcess.type, focusTrace.analyzed_process_id)
    : null;
  const { data: focusProcess } = useEntity<AgenticProcess>(procTypeId, {
    enabled: !!procTypeId,
    watch: true,
  });
  // The displayed name comes from the focused entity, except an agent_trace
  // shows its analyzed process's name instead (resolved reactively above).
  const titleSource = focusType === 'agent_trace' ? focusProcess : focusEntity;
  const activeAssetTitle = focusVfsFilename ?? (focusEditable ? (titleSource?.displayName?.trim() ?? null) : null);

  return useMemo(
    () =>
      tabs.map((tab) => {
        const key = tabKey(tab);
        const item = tabItem(tab, lifecycles.get(key) ?? null);
        // Built on click: only "Open in <project>" needs the re-rooted dock.
        if (item.guest && tab.dockPointer) {
          const { dockPointer } = tab;
          const { projectId } = item.guest;
          // Top-level: carried into the session it is shown in, it would stay in the session's project.
          item.guest.open = () =>
            navigation.openDock(new DockPointer(dockPointer).inOwnProject(projectId), undefined, { topLevel: true });
        }
        // Read when a card opens, not for every chip on every tab change.
        if (tab.parent_tab_id) {
          item.parentTab = () => {
            const parent = parentOfTab(openTabs(), tab);
            return parent && tabLink(parent, navigation);
          };
        } else if (tab.id) {
          item.childTabs = () => childrenOfTab(openTabs(), tab.id).map((child) => tabLink(child, navigation, tab));
        }
        // A file's own tab is named already, a nano-app's by its title: only a tab that shows other files follows them.
        const named = !!focusVfsFilename && tab.dockPointer?.pointer === currentDock?.pointer;
        if (key === currentDock?.tabHash && activeAssetTitle && !named) {
          item.title = activeAssetTitle;
        }
        // A view that folds several screens into one chip is named by the screen on show (the
        // endpoints view: LLM or Cloud APIs). A chip that carries another name (one the user gave) keeps it.
        // Matched by view, not by key: such a view has one chip, and a hub page spells its key differently.
        if (currentDock?.viewType && tab.dockPointer?.viewType === currentDock.viewType) {
          const { viewType, pointer } = currentDock;
          if (item.title === viewerTitle(viewType)) item.title = viewerTitle(viewType, pointer) ?? item.title;
          const iconName = viewerIconName(viewType, pointer);
          if (iconName !== viewerIconName(viewType)) {
            const Icon = lucideByName(iconName);
            item.icon = <Icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />;
          }
        }
        // The ACTIVE Assets tab follows the asset on screen: its icon, tooltip and card.
        if (key === currentDock?.tabHash && currentDock.viewType === ViewType.ASSETS) {
          const remote = focusEntity?.remote ?? tab.target_remote;
          const typeLabel = viewerTitle(ViewType.ASSETS) || humanizeType(focusType ?? '');
          const statusReason = item.statusReason || undefined;
          if (focusType && focusEditable) {
            item.icon = (
              <ShownEntityIcon
                type={focusType}
                id={focusId}
                density="compact"
                showLocationTooltip={false}
                className="h-3.5 w-3.5 shrink-0 text-muted-foreground"
                aria-label={`${focusType} tab`}
              />
            );
            item.tooltip = (
              <ContentTabTooltip tab={tab} typeLabel={typeLabel} statusReason={statusReason} location={remote} />
            );
          }
          if (!focusType) item.icon = fileTabIcon(currentDock, item.icon);
          // A path-addressed document has no `focusType`, and still gets its card.
          item.card =
            docCard({ tab, dock: currentDock, typeLabel, statusReason, location: remote, name: item.title }) ??
            entityCard(focusType, focusId, item.title, statusReason);
        }
        return item;
      }),
    [tabs, lifecycles, currentDock, navigation, focusType, focusId, focusEditable, focusEntity, activeAssetTitle, focusVfsFilename],
  );
}

/**
 * The global strip's tabs, ready to draw and to pick from — the ONE derivation behind the desktop strip
 * and the phone menu's "Open tabs". `scope='project'` is the active project's exact scope, `'all'` every
 * project's and Global's, both in the backend's global order.
 */
export function useStripTabs(scope: 'project' | 'all' = 'project') {
  const { navigation, currentDock } = useDockNavigation();
  const allTabs = useAllTabs();
  const currentTabs = useCurrentTabs();
  const globalTabs = useMemo(() => uniqueTabsByDockKey(allTabs), [allTabs]);
  // Optimistic close: drop `Closing` tabs from the WHOLE working set (not just
  // the rendered items) — `items`, `tabByKey`, and the mod+PgUp/PgDn cycling
  // all derive from `tabs`, so a closing tab can't be re-selected mid-teardown.
  useTabLifecycles();
  const tabs = tabManager.lifecycle.excludeClosing(scope === 'all' ? globalTabs : currentTabs);
  const items = useTabStripItems(tabs);

  // The URL's own key. Only mod+W still uses it directly — everything else wants
  // `activeKey` below, the key of the chip actually ON SCREEN.
  const urlActiveKey = currentDock?.tabHash ?? '';
  // The URL can name a WORKSPACE CHILD, which this strip filters out
  // (`topLevelTabsForProject`). Then the chip on screen is the child's ancestor —
  // the vibe display — and without this the strip renders with nothing lit while
  // a child surface fills the panel. Still exactly one active chip: the resolver
  // returns null whenever the URL key already names a chip here.
  const ancestor = useAncestorActiveTab(tabs, urlActiveKey);
  const activeKey = ancestor ? tabKey(ancestor.parent) : urlActiveKey;

  const tabByKey = useMemo(() => {
    const m = new Map<string, Tab>();
    for (const t of tabs) {
      m.set(tabKey(t), t);
    }
    return m;
  }, [tabs]);

  const select = useCallback(
    (key: string) => {
      const dock = resumeDock(tabByKey.get(key), allTabs);
      if (!dock) return;
      // A chip in the GLOBAL strip is a top-level tab: clicking it from inside a
      // Vibe tab must not adopt it into that Vibe tab's workspace.
      navigation.openDock(dock, undefined, { topLevel: true });
    },
    [tabByKey, navigation, allTabs],
  );

  return { tabs, allTabs, tabByKey, items, urlActiveKey, activeKey, ancestor, select };
}
