/**
 * The markdown sync status (`syncmd`) of the current project and the packages it uses. The footer's MD chip and the
 * "syncmd is not installed" warning both read this.
 *
 * Framework-free (a React binding lives in `react/hooks/use-md-sync`), like the readiness store.
 * Read when the project changes and again whenever git status is checked; the last answer is kept
 * per project, so switching back shows it at once while the fresh read runs.
 */
import { mdSyncService, MdSyncState, type MdSyncProject, type MdSyncStatus } from '../services/md-sync-service';

let currentProjectId: string | null = null;
const byProject = new Map<string, MdSyncProject[]>();
const reading = new Map<string, Promise<void>>();
/** Per project: how many times something changed it (a sync, an added source, its packages). */
const changes = new Map<string, number>();
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

export function subscribeToMdSync(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The current project first, then its packages. */
export function getMdSync(): MdSyncProject[] | null {
  return currentProjectId ? (byProject.get(currentProjectId) ?? null) : null;
}

function keep(projectId: string, projects: MdSyncProject[] | null): void {
  // The same answer again (most re-checks) changes nothing and re-renders nobody.
  if (!projects || JSON.stringify(projects) === JSON.stringify(byProject.get(projectId))) return;
  byProject.set(projectId, projects);
  // A slower answer for a project the user already switched away from must not show.
  if (currentProjectId === projectId) emit();
}

/** Something changed in `projectId`: an answer asked for before now is not kept. */
function changed(projectId: string): void {
  changes.set(projectId, (changes.get(projectId) ?? 0) + 1);
}

/** One repository's new status, after a write to it; the others stay as they are. */
function keepOne(projectId: string, root: string, status: MdSyncStatus | null): void {
  changed(projectId);
  const projects = byProject.get(projectId);
  if (status && projects)
    keep(
      projectId,
      projects.map((p) => (p.root === root ? { ...p, status } : p)),
    );
}

/** Ask until an answer is as new as the last change, then keep it. */
async function read(id: string): Promise<void> {
  for (;;) {
    const asked = changes.get(id);
    const projects = await mdSyncService.status(id).catch(() => null);
    if (changes.get(id) === asked) return keep(id, projects);
  }
}

/**
 * Read `projectId`'s status now (background, never throws). A null id clears the answer. `fresh`:
 * something changed, so a read already running asks again before it answers.
 */
export function refreshMdSync(id: string | null, fresh = false): Promise<void> {
  if (id !== currentProjectId) {
    currentProjectId = id;
    emit();
  }
  if (!id) return Promise.resolve();
  if (fresh) changed(id);
  // One read per project at a time: a burst of git status checks asks syncmd once.
  let running = reading.get(id);
  if (!running) {
    running = read(id).finally(() => reading.delete(id));
    reading.set(id, running);
  }
  return running;
}

/** Re-read the project last read — called whenever git status is checked. */
export function recheckMdSync(): Promise<void> {
  return refreshMdSync(currentProjectId);
}

/**
 * Sync the files of one listed repository — only one stale group's when `group` names it; the answer
 * carries `written`. Throws when the call fails.
 */
export async function syncMd(root: string, group?: string): Promise<MdSyncStatus | null> {
  const id = currentProjectId;
  if (!id) return null;
  const status = await mdSyncService.sync(id, root, ...(group ? [group] : []));
  keepOne(id, root, status);
  return status;
}

/**
 * One source's write to one listed repository. Throws when the call fails, and when syncmd refused
 * (delete: a file git cannot bring back): nothing was written, so the list stays as it is.
 */
async function editSource(edit: 'addSource' | 'deleteSource', root: string, name: string): Promise<void> {
  const id = currentProjectId;
  if (!id) return;
  const status = await mdSyncService[edit](id, root, name);
  if (status?.state === MdSyncState.ERROR) throw new Error(status.detail);
  keepOne(id, root, status);
}

/** Start syncing one more source in one listed repository. */
export const addMdSyncSource = (root: string, name: string) => editSource('addSource', root, name);

/** Delete one source's files from one listed repository. */
export const deleteMdSyncSource = (root: string, name: string) => editSource('deleteSource', root, name);
