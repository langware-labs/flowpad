import type { TypeId } from '@sdk';
import { resolveProcessDisplayName } from '@src/components/terminal/process-display-name';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { type ContextWorkerStart, useItemSession, useStartWorker } from './context-worker';
import { ContextWorkerToolbar } from './ContextWorkerToolbar';

/**
 * "Work on this with a coding agent": the workers' icons, until the item has a session; then "Open <name>", which
 * brings that session back, running or ended. It says only what it is about: the project and the session are the
 * backend's answer (`start-worker`), and a missing project is asked for.
 */
export function ContextWorkerButton({
  item,
  look = 'icons',
  openTitle,
  testIdPrefix,
  ...start
}: ContextWorkerStart & {
  /** What the work is on; null for something not saved yet. */
  item: TypeId | null;
  look?: 'icons' | 'menu';
  openTitle?: string;
  testIdPrefix?: string;
}) {
  const { navigation } = useDockNavigation();
  const { start: run, starting } = useStartWorker();
  const session = useItemSession(start.fresh ? null : item, start.session?.context_key);
  return (
    <ContextWorkerToolbar
      variant={look === 'menu' ? 'menu-list' : 'icon-row'}
      onLaunch={(worker) => void run(item, { ...start, worker })}
      hasProcess={!!session}
      onOpen={() => void navigation.openShellProcess(session!.id)}
      openTitle={openTitle}
      sessionName={session ? resolveProcessDisplayName(session) : undefined}
      starting={starting}
      testIdPrefix={testIdPrefix}
    />
  );
}
