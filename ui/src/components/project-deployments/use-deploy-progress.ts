import { useEffect } from 'react';
import type { Project } from '@sdk';
import { useWatch } from '@sdk/react/hooks';
import { useActivitySpec } from '@src/store/activity-store';

/**
 * A cloud deploy runs on after its dialog closed, reporting on the project's `deploy` activity: re-read the list
 * as it moves. A failure is told once, by the backend's own notification — not a second toast here.
 */
export function useDeployProgress(project: Project, reload: () => Promise<void>) {
  useWatch(project.typeId, true);
  const deploy = useActivitySpec('deploy', project.typeId.toString());
  const moved = deploy ? `${deploy.state}:${deploy.children.map((step) => step.state).join()}` : null;
  useEffect(() => {
    if (moved) void reload();
  }, [moved, reload]);
}
