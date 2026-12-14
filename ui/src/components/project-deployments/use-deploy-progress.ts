import { useEffect } from 'react';
import { useLingui } from '@lingui/react/macro';
import type { Project } from '@sdk';
import { isTerminal } from '@sdk/activity';
import { useWatch } from '@sdk/react/hooks';
import { notify } from '@src/notifications';
import { useActivitySpec } from '@src/store/activity-store';

/** The deploys seen running whose end is not told yet: one that ends failed is told once. Kept across mounts. */
const runningDeploys = new Set<string>();

/**
 * A cloud deploy runs on after its dialog closed, reporting on the project's `deploy` activity: re-read the list
 * as it moves, and say so when it fails — nothing else on screen would.
 */
export function useDeployProgress(project: Project, reload: () => Promise<void>) {
  const { t } = useLingui();
  useWatch(project.typeId, true);
  const deploy = useActivitySpec('deploy', project.typeId.toString());
  const moved = deploy ? `${deploy.state}:${deploy.children.map((step) => step.state).join()}` : null;
  useEffect(() => {
    if (moved) void reload();
  }, [moved, reload]);
  useEffect(() => {
    if (!deploy) return;
    if (!isTerminal(deploy)) {
      runningDeploys.add(deploy.activity_id);
      return;
    }
    if (!runningDeploys.delete(deploy.activity_id) || deploy.state === 'completed') return;
    notify.error({ title: t`Could not deploy`, message: deploy.message ?? t`Deploy failed.`, forceToast: true });
  }, [deploy, t]);
}
