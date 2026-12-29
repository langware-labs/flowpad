import { useLingui } from '@lingui/react/macro';
import { Project, TypeId } from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { Loader2 } from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';

import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';

import { chooseVersion } from './version-choice';

/**
 * Someone else published a change to the same lines this computer changed: said beside what it is about until the
 * person chooses whose stays. Nothing waits: `children`.
 */
export function VersionConflictChip({
  projectId,
  commits,
  children,
}: {
  projectId: string | null;
  /** The project's changes here have to be committed before they can be published. */
  commits: boolean;
  children?: ReactNode;
}) {
  const { t } = useLingui();
  const typeId = useMemo(() => (projectId ? new TypeId(Project.type, projectId) : null), [projectId]);
  const { data: project } = useEntity<Project>(typeId);
  const [busy, setBusy] = useState(false);
  if (!project?.version_conflicts.length) return children;

  const choose = async () => {
    setBusy(true);
    try {
      await chooseVersion(project, commits);
    } catch (error) {
      notify.error({ title: t`Your choice was not published`, message: errorMessage(error, t`Try again`) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <button
      type="button"
      disabled={busy}
      onClick={() => void choose()}
      className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-amber-500/15 px-2 py-0.5 text-xs font-medium text-amber-700 hover:bg-amber-500/25 disabled:opacity-60 dark:text-amber-400"
      data-testid="version-conflict"
    >
      {busy && <Loader2 className="h-3 w-3 animate-spin" />}
      {t`Someone else changed the same lines · Choose`}
    </button>
  );
}
