import type { Tab } from '@sdk';

/** A guest tab shows content owned by another project than the tab's own. Both
 *  ids must be known — a projectless tab or target is never a guest. */
export function isGuestTab<T extends Pick<Tab, 'project_id' | 'target_project_id'>>(
  tab: T,
): tab is T & { project_id: string; target_project_id: string } {
  return !!tab.project_id && !!tab.target_project_id && tab.project_id !== tab.target_project_id;
}

/** "Open in <project>": the URL names the content's own project (`named`), which takes a guest tab home. */
export function goesHome<T extends Pick<Tab, 'project_id' | 'target_project_id'>>(
  tab: T,
  named: string | null,
): tab is T & { project_id: string; target_project_id: string } {
  return isGuestTab(tab) && tab.target_project_id === named;
}
