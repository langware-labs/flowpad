/** React binding for the framework-free markdown sync store. */
import { useSyncExternalStore } from 'react';

import type { MdSyncProject } from '../../services/md-sync-service';
import { getMdSync, subscribeToMdSync } from '../../stores/md-sync-store';

/** The current project first, then the packages it uses. */
export function useMdSync(): MdSyncProject[] | null {
  return useSyncExternalStore(subscribeToMdSync, getMdSync, getMdSync);
}
