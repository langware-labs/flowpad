import { useEffect } from 'react';
import { OpenProjectComponent } from '@src/components/open-project-component/open-project-component';
import { useAllProjects } from '@src/hooks/use-all-projects';
import { useProjectQuestion } from './ask-project';

/** "Which project does this run in?" Mounted once, in `router.tsx`: everything that starts a worker asks it here. */
export function AskProjectHost() {
  const asked = useProjectQuestion((s) => s.payload);
  const mustPick = !!asked && !asked.canSkip;
  const { projects, isLoading } = useAllProjects({ enabled: mustPick });
  // One project, and no way to skip it, is no choice: run there.
  const only = mustPick && projects.length === 1 ? projects[0].id : undefined;
  useEffect(() => {
    if (only) asked?.answer({ project_id: only });
  }, [only, asked]);

  if (!asked || only || (mustPick && isLoading)) return null;
  const { from, canSkip, answer } = asked;
  return (
    <OpenProjectComponent
      open
      onOpenChange={(open) => !open && answer(null)}
      trigger={from.sender_project_id ? 'map' : 'gate'}
      remoteProjectName={from.sender_project_name ?? undefined}
      keepContext
      onPicked={(project) => answer({ project_id: project.id })}
      onSkipProject={canSkip ? () => answer({ skip_project: true }) : undefined}
    />
  );
}
