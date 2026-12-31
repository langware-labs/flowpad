import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Trans, useLingui } from '@lingui/react/macro';
import { tabKey, tabManager } from '@sdk';
import { MENU_ROW, MENU_ROW_END, MENU_ROW_NAME } from '@src/components/ui/menu-list';
import { useProjects } from '@src/hooks/use-projects';
import { cn } from '@src/lib/utils';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { resumeDock } from '@src/tabs/project-entry';
import { tabItem } from '@src/tabs/tab-row-item';
import { useAncestorActiveTab } from '@src/tabs/use-tab-manager';
import { formatTimeAgoShort } from '@src/utils/format-time-ago';

/** How many tabs the History list shows. */
const TAB_HISTORY_LIMIT = 30;

const NOTE = 'px-2 py-3 text-muted-foreground';

/**
 * The tabs last used, newest first, open and closed alike — the More menu's History. A row opens its tab
 * (a closed one comes back); the tab on screen is left out. Read each time the panel opens.
 */
export function TabHistoryPanel({ onOpened }: { onOpened: () => void }) {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const { projects } = useProjects();
  const { data: tabs, isError } = useQuery({
    queryKey: ['tab-history'],
    // One more than shown: the tab on screen is in the answer and not in the list.
    queryFn: () => tabManager.history(TAB_HISTORY_LIMIT + 1),
    staleTime: 0,
    gcTime: 0,
  });
  // On a tab nested in a workspace, the tab on screen is its parent.
  const ancestor = useAncestorActiveTab(tabs ?? [], currentDock?.tabHash);
  const activeKey = ancestor ? tabKey(ancestor.parent) : currentDock?.tabHash;

  const rows = useMemo(() => {
    const names = new Map((projects ?? []).map((p) => [p.id, p.displayName]));
    return (tabs ?? [])
      .filter((tab) => tabKey(tab) !== activeKey)
      .slice(0, TAB_HISTORY_LIMIT)
      .map((tab) => ({ tab, item: tabItem(tab), project: tab.project_id && names.get(tab.project_id) }));
  }, [tabs, projects, activeKey]);

  if (isError) {
    return (
      <div className={NOTE} data-testid="tab-history-error">
        <Trans>The history could not be read. Close this and open it again.</Trans>
      </div>
    );
  }
  if (!tabs) {
    return (
      <div className={NOTE}>
        <Trans>Loading…</Trans>
      </div>
    );
  }
  if (rows.length === 0) {
    return (
      <div className={NOTE} data-testid="tab-history-empty">
        <Trans>No other tabs yet. A tab you open is listed here, also after you close it.</Trans>
      </div>
    );
  }
  return (
    <ul className="max-h-[70vh] overflow-y-auto" aria-label={t`History`} data-testid="tab-history-list">
      <li className="px-2 pb-1 pt-1.5 text-[11px] font-medium text-muted-foreground" aria-hidden>
        <Trans>History</Trans>
      </li>
      {rows.map(({ tab, item, project }) => (
        <li key={tab.id}>
          <button
            type="button"
            className={cn(MENU_ROW, 'hover:bg-muted focus-visible:outline-none')}
            onClick={() => {
              const dock = resumeDock(tab, tabManager.getSnapshot());
              if (dock) navigation.openDock(dock, undefined, { topLevel: true });
              onOpened();
            }}
            data-testid="tab-history-row"
          >
            {item.icon}
            <span className={MENU_ROW_NAME} title={item.title}>
              {item.title}
            </span>
            {project && <span className={cn(MENU_ROW_END, 'max-w-[9rem] truncate')}>{project}</span>}
            <span className={cn(MENU_ROW_END, 'w-12 text-end')}>{formatTimeAgoShort(tab.last_active_at)}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}
